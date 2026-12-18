"""落池后的 AI 元数据补全：难度 / 模块 / 知识点。

批量识别路线里，MinerU 整卷解析只做 OCR 不做学科判定（难度全是默认 L3，模块与
知识点全空）；云端 OCR 若模型没给某项也会留下空缺。这里在题目落池之后，对仍缺
模块或知识点的真题逐题做一次轻量文本判定（不带图、只读题干与选项），候选来自
题库引擎 ``ai_meta_catalog``（模块 + 按题干挑出的 top12 知识点），难度按字典的
完整 ``description + ai_prompt`` 口径判定。
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from jzo_plugin_sdk import wire

from ...ai.platform import center as ai_center
from ...ai.platform.client import OpenAICompatibleProvider
from ...ai.recognition import catalog as meta_catalog
from ...ai.recognition import fields as ai_fields
from ...ingest import answer_extract
from ...questions import store as questions
from ..batch.batches import batch_row
from ..db import BATCH_ID_RE, connect

logger = logging.getLogger(__name__)

CONCURRENCY = 3
ATTEMPTS = 2
CALL_TIMEOUT = 120
# 不再硬编码 max_tokens：与单题识别/解题同口径，输出上限交给模型/厂商默认，
# 避免思考耗尽预算导致知识点补问被截断（B-069 Q2/Q4 曾因此只落了模块）。
TRUNCATED_FINISH_REASONS = frozenset({"length", "max_tokens", "truncated"})
TRUNCATION_RETRY_SUFFIX = (
    "\n注意：上一轮输出被截断了。这次只输出一个 JSON 对象："
    "difficulty_reason 控制在一句话内，knowledge_points 最多选 2 个。"
)
PLACEHOLDER_MARKS = ("正在解析", "待识别", "待切题", "【待", "待补", "自动切题")

_SYSTEM_TEMPLATE = r"""你是数学题目元数据标注助手。负责判定一道题的难度、模块与知识点；解答/证明题答案空白时，顺带从解析里提炼最终答案。
只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。字段：
- "property_count": 整数，标准解法真正调用/串联的性质或模型数量
- "cross_section": true | false，是否实质跨两个及以上章节的核心方法（前置知识不算）
- "new_definition": "none" | "symbolic" | "structural"
- "difficulty": "L1" | "L2" | "L3" | "L4" | "L5"（先填上面三项，再严格按下面「难度分档标准」与定档校准判定）
- "difficulty_reason": "一句话写出判定依据（用到几个性质/是否跨节/是否分类讨论或构造）"
- "module_code": 从输入 module_candidates 中选最贴切的一个 code；都不合适就留空串
- "knowledge_points": 从输入 knowledge_candidates 中选 1–4 个最贴切的末级知识点（写候选的 id/code/名称）；只选与本题考点真正对应的条目，不要选二级标签/章节名，也不要为了凑数选只沾字的无关项；候选都不贴切就给空数组
- "answer": 输入里的 answer 已有内容时原样照抄（或留空串）；当题型是 solution / proof 且 answer 为空、solution 有完整解析时，从 solution 的推导中提炼最终结论/结果（多小问用分号或换行分开，公式用 $...$，只写结论，不照抄推导过程；无法确定就留空串）
输入里的 solution（参考答案解析）只用于判断实际解法步骤与提炼最终答案，不要整段照抄或复述。
__DIFFICULTY_RULES__
"""


def _system_prompt(catalog_data: dict[str, Any]) -> str:
    return _SYSTEM_TEMPLATE.replace(
        "__DIFFICULTY_RULES__", meta_catalog.difficulty_block(catalog_data))


def _usable(doc: Any) -> bool:
    if not isinstance(doc, dict):
        return False
    stem = str(doc.get("stem") or "").strip()
    if not stem or any(mark in stem for mark in PLACEHOLDER_MARKS):
        return False
    return len(stem) >= 4


def _module_code_of(doc: dict[str, Any]) -> str:
    extensions = doc.get("extensions")
    editor = extensions.get("org.jiuzhang.editor") if isinstance(extensions, dict) else {}
    editor = editor if isinstance(editor, dict) else {}
    return str(doc.get("module_code") or editor.get("module_code") or "").strip()


def _knowledge_ids_of(doc: dict[str, Any]) -> list[str]:
    taxonomy = doc.get("taxonomy") if isinstance(doc.get("taxonomy"), dict) else {}
    raw = taxonomy.get("knowledge_point_ids")
    return [str(item).strip() for item in (raw if isinstance(raw, list) else [])
            if str(item or "").strip()]


def _answer_missing(doc: dict[str, Any]) -> bool:
    """解答/证明题答案空白但解析有内容：需要 AI 从解析里提炼最终答案。"""
    if not isinstance(doc, dict):
        return False
    kind = str(doc.get("type") or "").strip()
    if kind not in ("solution", "proof"):
        return False
    return answer_extract.answer_is_empty(doc) and bool(answer_extract.solution_text(doc))


def _needs_fill(doc: dict[str, Any], force: bool = False) -> bool:
    if not _usable(doc):
        return False
    if force:
        return True
    return (not _module_code_of(doc) or not _knowledge_ids_of(doc)
            or _answer_missing(doc))


def _resolve_binding() -> Any | None:
    """元数据判定优先走「元数据」座位；没指派就借用已配置的 OCR / 解题座位。"""
    for task in ("meta", "ocr", "solve"):
        try:
            binding = ai_center.resolve_task(task)
        except Exception:  # noqa: BLE001
            continue
        if getattr(binding, "is_configured", False):
            return binding
    return None


def _parse_json(content: Any) -> dict[str, Any] | None:
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z]*\s*|\s*```$", "", text).strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for item in candidates:
        try:
            parsed = wire.loads(item)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _clean_extracted_answer(value: Any) -> str:
    """模型提炼的最终答案：只收短结论，去掉「答案：」前缀，防整段照抄。"""
    if isinstance(value, dict):
        value = value.get("final") or value.get("content") or ""
    text = str(value or "").strip()
    text = re.sub(r"^[\s>*#_\-]*答案\s*[:：]\s*", "", text).strip()
    if not text or text in ("无", "空", "null", "None"):
        return ""
    return text[:1000]


def _apply_fields(doc: dict[str, Any], data: dict[str, Any],
                  context: dict[str, Any], warnings: list[str]) -> bool:
    normalized = ai_fields.normalize_ai_fields(data, context, warnings)
    changed = False
    answer_text = _clean_extracted_answer(data.get("answer"))
    if answer_text and _answer_missing(doc):
        current = doc.get("answer") if isinstance(doc.get("answer"), dict) else {}
        kind = str(current.get("kind") or "").strip()
        if kind not in ("text", "expression"):
            kind = "text"
        doc["answer"] = {"kind": kind, "content": answer_text, "final": answer_text}
        answer_extract.mark_answer_source(doc, answer_extract.ANSWER_FROM_AI)
        changed = True
    raw_difficulty = ai_fields.valid_difficulty(data.get("difficulty"))
    if raw_difficulty and doc.get("difficulty") != raw_difficulty:
        doc["difficulty"] = raw_difficulty
        changed = True
    module_code = str(normalized.get("module_code") or "").strip()
    if module_code and module_code != _module_code_of(doc):
        extensions = doc.setdefault("extensions", {})
        if not isinstance(extensions, dict):
            doc["extensions"] = extensions = {}
        editor = extensions.get("org.jiuzhang.editor")
        if not isinstance(editor, dict):
            editor = {}
        editor["module_code"] = module_code
        editor["module_source"] = "ai"
        extensions["org.jiuzhang.editor"] = editor
        changed = True
    point_ids = list(normalized.get("knowledge_point_ids") or [])
    if point_ids:
        taxonomy = doc.get("taxonomy")
        if not isinstance(taxonomy, dict):
            taxonomy = {}
        current = _knowledge_ids_of(doc)
        names = dict(taxonomy.get("knowledge_names") or {}) \
            if isinstance(taxonomy.get("knowledge_names"), dict) else {}
        if point_ids != current:
            taxonomy["knowledge_point_ids"] = point_ids
            changed = True
        merged_names = dict(names)
        merged_names.update(normalized.get("knowledge_names") or {})
        if merged_names != names:
            taxonomy["knowledge_names"] = merged_names
            changed = True
        doc["taxonomy"] = taxonomy
    if changed:
        meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
        meta = dict(meta)
        meta["updated_at"] = questions.now_iso()
        try:
            meta["revision"] = max(1, int(meta.get("revision") or 1)) + 1
        except (TypeError, ValueError):
            meta["revision"] = 2
        doc["meta"] = meta
    return changed


def _save_doc(pending_id: str, doc: dict[str, Any]) -> None:
    now = questions.now_iso()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "UPDATE pending_questions SET doc_json = ?, updated_at = ? WHERE id = ?",
            (wire.dumps(doc, ensure_ascii=False, separators=(",", ":")), now, pending_id),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


async def _classify_one(semaphore: asyncio.Semaphore, client: OpenAICompatibleProvider,
                        binding: Any, system_prompt: str,
                        catalog_data: dict[str, Any], pending_id: str,
                        doc: dict[str, Any]) -> bool:
    modules = [row for row in (catalog_data.get("modules") or []) if isinstance(row, dict)]
    points = catalog_data.get("knowledge_points") or []
    stem = str(doc.get("stem") or "")
    solution = str(doc.get("solution") or "")
    # 解析文本里常出现方法名（基本不等式、一元二次不等式等），一起参与候选排序。
    candidates = meta_catalog.select_knowledge(
        stem + "\n" + solution[:1500], points, meta_catalog.KNOWLEDGE_SEND_LIMIT)
    payload: dict[str, Any] = {
        "stem": stem[:6000],
        "options": [{"key": str(item.get("key") or ""), "content": str(item.get("content") or "")}
                    for item in (doc.get("options") or []) if isinstance(item, dict)][:12],
        "question_type": str(doc.get("type") or ""),
    }
    if solution.strip():
        # 解答题答案可能藏在解析末尾，给足长度让模型能提炼最终结论。
        payload["solution"] = solution[:5000]
    if modules:
        payload["module_candidates"] = [{"code": str(row.get("code") or ""),
                                         "name": str(row.get("name") or "")}
                                        for row in modules if row.get("code")]
    if candidates:
        payload["knowledge_candidates"] = [
            {"id": row["id"], "code": row["code"], "name": row["name"]}
            for row in candidates
        ]
    difficulty = ai_fields.valid_difficulty(doc.get("difficulty")) or "L3"
    reasoning_effort = str(getattr(binding, "reasoning_effort", "") or "")
    data: dict[str, Any] | None = None
    last_problem = ""
    used_candidates = candidates
    async with semaphore:
        retry_suffix = ""
        for attempt in range(ATTEMPTS):
            try:
                result = await client.chat_completion(
                    system_prompt=system_prompt,
                    user_message="题目如下（JSON）：\n"
                        + wire.dumps(payload, ensure_ascii=False) + retry_suffix,
                    temperature=0.1,
                    task=binding.task,
                    reasoning_difficulty=difficulty,
                    reasoning_effort=reasoning_effort,
                )
            except Exception as exc:  # noqa: BLE001
                last_problem = repr(exc)
                if attempt + 1 < ATTEMPTS:
                    await asyncio.sleep(1.0)
                    continue
                break
            finish_reason = str(result.get("finish_reason") or "").strip().lower()
            if finish_reason in TRUNCATED_FINISH_REASONS:
                last_problem = "返回被截断（finish_reason=%s）" % finish_reason
                if attempt + 1 < ATTEMPTS:
                    retry_suffix = TRUNCATION_RETRY_SUFFIX
                    await asyncio.sleep(0.5)
                    continue
                break
            data = _parse_json(result.get("content"))
            if data is not None:
                break
            last_problem = "返回非 JSON：" + str(result.get("content") or "")[:200]
            if attempt + 1 < ATTEMPTS:
                await asyncio.sleep(0.5)
        # 短题干/无解析的题按字面挑出来的 top30 候选可能全是无关知识点，模型会
        # 只给模块、把知识点留空；此时退回「选定模块下的全部知识点」再问一次。
        if data is not None:
            try:
                probe = ai_fields.normalize_ai_fields(
                    data, {"modules": modules, "knowledge_points": candidates}, [])
            except Exception:  # noqa: BLE001 - 探测失败不影响主流程
                probe = {}
            picked = str(probe.get("module_code") or "").strip()
            selected = list(probe.get("knowledge_point_ids") or [])
            if selected and not meta_catalog.points_match_module(selected, candidates, picked):
                selected = []
            if not selected:
                scoped = [row for row in points if isinstance(row, dict)
                          and picked in (row.get("module_codes") or [])] if picked else []
                scoped = meta_catalog.prefer_leaf(scoped)
                if len(scoped) > 80:
                    # 模块下末级点很多时按题干/解析相关度取前 80，不按字典顺序硬截。
                    scoped = meta_catalog.select_knowledge(
                        stem + "\n" + solution[:1500], scoped, 80)
                if not scoped:
                    # 模块也没选中时把全部末级知识点交给模型重选一次，短题干也不留空；
                    # 二级标签/章节点只是展示胶囊，不借它凑知识点。
                    scoped = meta_catalog.prefer_leaf(
                        [row for row in points if isinstance(row, dict)])[:300]
                if scoped and (picked or len(scoped) != len(candidates)):
                    retry_payload = dict(payload)
                    retry_payload["knowledge_candidates"] = [
                        {"id": row.get("id"), "code": row.get("code"),
                         "name": row.get("name")} for row in scoped]
                    try:
                        retry = await client.chat_completion(
                            system_prompt=system_prompt,
                            user_message="题目如下（JSON）：\n"
                                + wire.dumps(retry_payload, ensure_ascii=False),
                            temperature=0.1,
                            task=binding.task,
                            reasoning_difficulty=difficulty,
                            reasoning_effort=reasoning_effort,
                        )
                        retry_finish = str(retry.get("finish_reason") or "").strip().lower()
                        retry_data = _parse_json(retry.get("content"))
                        if retry_finish in TRUNCATED_FINISH_REASONS:
                            logger.warning("元数据知识点补问被截断 %s：finish_reason=%s",
                                           pending_id, retry_finish)
                            retry_data = None
                        elif retry_data is None:
                            logger.warning("元数据知识点补问未得到 JSON %s：finish_reason=%s",
                                           pending_id, retry_finish or "-")
                        if retry_data is not None:
                            if not str(retry_data.get("module_code") or "").strip():
                                retry_data["module_code"] = picked
                            if not str(retry_data.get("answer") or "").strip() \
                                    and str((data or {}).get("answer") or "").strip():
                                retry_data["answer"] = data.get("answer")
                            retry_norm = ai_fields.normalize_ai_fields(
                                retry_data,
                                {"modules": modules, "knowledge_points": scoped}, [])
                            if retry_norm.get("knowledge_point_ids"):
                                data = retry_data
                                used_candidates = scoped
                    except Exception:  # noqa: BLE001 - 补问失败保留第一轮结果
                        pass
    if data is None:
        logger.warning("元数据补全失败 %s：%s", pending_id, last_problem)
        return False
    warnings_list: list[str] = []
    context = {"modules": modules, "knowledge_points": used_candidates}
    try:
        changed = _apply_fields(doc, data, context, warnings_list)
    except Exception as exc:  # noqa: BLE001
        logger.warning("元数据补全归一失败 %s：%r", pending_id, exc)
        return False
    if warnings_list:
        logger.info("元数据补全提示 %s：%s", pending_id, "；".join(warnings_list[:4]))
    if changed:
        _save_doc(pending_id, doc)
    return changed


async def classify_batch_metadata(batch_id: Any, *, force: bool = False) -> dict[str, Any]:
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return {"batch_id": text, "filled": 0, "failed": 0, "scanned": 0}
    con = connect()
    try:
        row = batch_row(con, text)
        if row is None:
            return {"batch_id": text, "filled": 0, "failed": 0, "scanned": 0}
        rows = con.execute(
            "SELECT id, doc_json FROM pending_questions WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (text,),
        ).fetchall()
    finally:
        con.close()
    targets: list[tuple[str, dict[str, Any]]] = []
    for item in rows:
        try:
            doc = wire.loads(item["doc_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(doc, dict) and _needs_fill(doc, force=force):
            targets.append((str(item["id"]), doc))
    if not targets:
        return {"batch_id": text, "filled": 0, "failed": 0, "scanned": len(rows)}
    binding = _resolve_binding()
    if binding is None:
        logger.info("元数据补全跳过批次 %s：没有已配置的模型座位", text)
        return {"batch_id": text, "filled": 0, "failed": 0, "scanned": len(rows),
                "skipped": "no_model"}
    catalog_data = meta_catalog.catalog(force=True)
    if not catalog_data:
        catalog_data = {"modules": [], "knowledge_points": [],
                        "difficulties": meta_catalog.FALLBACK_DIFFICULTIES}
    system_prompt = _system_prompt(catalog_data)
    client = OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=CALL_TIMEOUT, label=binding.name)
    semaphore = asyncio.Semaphore(CONCURRENCY)
    results = await asyncio.gather(*(
        _classify_one(semaphore, client, binding, system_prompt, catalog_data, pid, doc)
        for pid, doc in targets
    ), return_exceptions=True)
    filled = sum(1 for item in results if item is True)
    failed = sum(1 for item in results if item is not True)
    logger.info("元数据补全完成 批次 %s：待补 %d，已补 %d，失败/无变化 %d",
                text, len(targets), filled, failed)
    return {"batch_id": text, "scanned": len(rows), "targeted": len(targets),
            "filled": filled, "failed": failed}


__all__ = ["classify_batch_metadata"]
