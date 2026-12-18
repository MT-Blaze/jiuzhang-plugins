"""答案页回填：内容只取 MinerU 返回的整卷 Markdown 答案区，AI 只判段落归属。

MinerU 整卷结果（``route["whole_markdown"]``）已经包含整份试卷含答案页的原文。
本模块不再看页图、不调用视觉模型：答案区原文先按题号规则解析（intake/solutions），
规则漏掉/拒收的题，才把答案区段落带 id 交给文本模型，只让它判断「哪一段属于
哪一道题的答案或解析」；模型只回 ``id → 题号/角色``，正文一律逐字取 MinerU
原文，绝不接受模型改写、补写或推导。没有 MinerU 返回结果的批次不做答案页回填。

回填与校验在 answer_join：题目清单是唯一锚点，对不上就丢、缺答案就留空并记
体检问题；已有合法答案不覆盖。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk import wire

from ..ai.platform import center as ai_center
from ..ai.platform.client import OpenAICompatibleProvider
from ..pending import service
from . import answer_join
from .intake import solutions

__all__ = ["backfill", "detect_answer_pages"]

REQUEST_TIMEOUT = 120
ATTRIBUTION_MAX_TOKENS = 8000

_TITLE_WORDS = ("参考答案", "答案与解析", "答案及解析", "参考答案与试题解析",
                "试题解析", "答案详解", "数学答案")
_SKIP_WORDS = ("疑似答案", "疑似解析", "题号链没命中")
_PAIR_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[.．、:：]?\s*([A-H])(?![A-Za-z])")
_SINGLE_NO_RE = re.compile(r"\d{1,2}")
_SINGLE_LETTER_RE = re.compile(r"[A-H]")
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MARKER_RE = re.compile(r"【(?:答案|分析|解析|解答|点评|详解)】")

ATTRIBUTION_PROMPT = r"""你是试卷答案区归属判定助手。给你题目清单与 MinerU 从原卷答案区
返回的原文段落（每段有 id）。你只做一件事：判断每个段落属于哪一道题的答案或解析。
只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。格式：
{"assignments":[{"id":3,"no":12,"role":"answer"},{"id":4,"no":12,"role":"solution"}]}
规则：
- role 只能是 answer（答案）、solution（解析/详解）或 ignore（重复印出的题干、
  选项、标题、图片、表格、页眉页脚、速查表以及与答案解析无关的内容）。
- 答案区常把题干重复印一遍：以题号开头重复题目内容的段落，role 必须写 ignore。
- 段落里同时有【答案】和【解析】的，按所在题号输出一条，role 写 solution。
- 严禁改写、补写、推导或输出任何正文内容；你只输出 id、no、role。
- 不确定的段落输出 ignore，不要硬配题号。"""


def _page_no(entry: dict[str, Any]) -> int:
    try:
        return int(entry.get("page") or 0)
    except (TypeError, ValueError):
        return 0


def _region_text(entry: dict[str, Any]) -> str:
    parts: list[str] = []
    for region in entry.get("regions") or []:
        if not isinstance(region, dict):
            continue
        text = str(region.get("text") or "").strip()
        if text:
            parts.append(text)
    return "\n".join(parts)


def _line_texts(value: Any) -> list[str]:
    lines = value if isinstance(value, list) else []
    texts: list[str] = []
    for line in lines:
        if isinstance(line, dict):
            text = str(line.get("text") or "").strip()
        else:
            text = str(line or "").strip()
        if text:
            texts.append(text)
    return texts


def _page_text(entry: dict[str, Any],
               lines_by_page: dict[Any, Any] | None) -> str:
    parts = [_region_text(entry)]
    if lines_by_page:
        page_no = _page_no(entry)
        lines = (lines_by_page.get(page_no)
                 or lines_by_page.get(str(page_no)) or [])
        parts.extend(_line_texts(lines))
    return "\n".join(part for part in parts if part)


def _has_title(text: str) -> bool:
    for line in text.splitlines():
        raw = line.strip(" \t#*")
        if not raw or len(raw) > 40:
            continue
        if any(word in raw for word in _TITLE_WORDS):
            return True
        if raw in ("答案", "答案：", "答案:") or raw.startswith("答案："):
            return True
    return False


def _table_score(text: str) -> int:
    """密集答案表的机械分：成对题号+字母，或大量单行题号/单行字母。"""
    pairs = len(_PAIR_RE.findall(text))
    singles = 0
    for line in text.splitlines():
        raw = line.strip()
        if _SINGLE_NO_RE.fullmatch(raw) or _SINGLE_LETTER_RE.fullmatch(raw):
            singles += 1
    return max(pairs, singles // 2)


def _density(text: str, entry: dict[str, Any]) -> float:
    try:
        width = float(entry.get("width") or 0)
        height = float(entry.get("height") or 0)
    except (TypeError, ValueError):
        return 0.0
    if width <= 0 or height <= 0:
        return 0.0
    chars = len(re.sub(r"\s+", "", text))
    return chars / (width * height) * 1_000_000.0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _skipped_pages(route: dict[str, Any] | None) -> dict[int, str]:
    pages: dict[int, str] = {}
    for failure in (route or {}).get("failures") or []:
        if not isinstance(failure, dict):
            continue
        try:
            page_no = int(failure.get("page_no") or 0)
        except (TypeError, ValueError):
            continue
        if page_no <= 0:
            continue
        reason = str(failure.get("reason") or failure.get("detail") or "")
        if not any(word in reason for word in _SKIP_WORDS):
            continue
        # 「最小题号向前跳」多半是真漏切的题干页（中间缺页），不是答案页；
        # 答案页的特征是题号回跳或解析续页，别把跳号页当答案。
        if "跳到" in reason and "回跳" not in reason:
            continue
        pages.setdefault(page_no, reason)
    return pages


def detect_answer_pages(page_images: list[dict[str, Any]],
                        items: list[dict[str, Any]],
                        lines_by_page: dict[Any, Any] | None = None,
                        route: dict[str, Any] | None = None
                        ) -> list[dict[str, Any]]:
    """现有数据判答案页：逐页打分，返回 {page, name, role, score, reasons}。

    只用于给 route 记录本批哪些页是答案页；答案内容一律取 MinerU 原文。
    题干页承载着题块，哪怕页脚印着「参考答案」也不算答案页。没有文本也没有
    切题跳过记录的页一律不选，宁缺毋滥。
    """
    item_pages: set[int] = set()
    for item in items or []:
        try:
            item_pages.add(int(item.get("page_no") or 0))
        except (TypeError, ValueError):
            continue
    skipped = _skipped_pages(route)
    texts: dict[int, str] = {}
    for entry in page_images or []:
        page_no = _page_no(entry)
        if page_no > 0:
            texts[page_no] = _page_text(entry, lines_by_page)
    baseline = _median([
        _density(texts[page_no], entry)
        for entry in page_images or []
        for page_no in [_page_no(entry)]
        if page_no > 0 and page_no in item_pages and texts.get(page_no)
    ])
    pages: list[dict[str, Any]] = []
    for entry in sorted(page_images or [], key=_page_no):
        page_no = _page_no(entry)
        if page_no <= 0:
            continue
        text = texts.get(page_no) or ""
        reasons: list[str] = []
        if page_no in item_pages:
            continue
        title = _has_title(text)
        table = _table_score(text)
        skipped_reason = skipped.get(page_no, "")
        text_without_regions = (not _region_text(entry).strip()
                                and len(re.sub(r"\s+", "", text)) >= 40)
        dense = (baseline > 0 and text
                 and _density(text, entry) > baseline * 1.6)
        score = 0
        if title:
            score += 3
            reasons.append("页标题")
        if table >= 3:
            score += 3
            reasons.append("答案速查表(%d)" % table)
        if skipped_reason:
            score += 2
            reasons.append("切题跳过")
        if text_without_regions:
            score += 2
            reasons.append("有行无题块")
        if dense:
            score += 1
            reasons.append("文字密度高")
        strong = bool(title) or table >= 3 or bool(skipped_reason)
        if not strong or score < 2 or (not text.strip() and not skipped_reason):
            continue
        pages.append({
            "page": page_no,
            "name": str(entry.get("name") or ""),
            "role": "table" if table >= 3 else "solution",
            "score": score,
            "reasons": reasons,
        })
    return pages


def _client(binding: Any) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=REQUEST_TIMEOUT,
        label=binding.name)


def _unwrap(content: str) -> str:
    text = str(content or "").strip()
    fence = _FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start >= 0 and end > start else text


def _paragraphs(tail: str) -> list[str]:
    """MinerU 答案区原文 → 空行分隔的段落清单；段落 id 即下标，正文一字不改。"""
    return [part.strip() for part in re.split(r"\n\s*\n+", str(tail or ""))
            if part.strip()]


def _prompt_paragraphs(paragraphs: list[str]) -> list[dict[str, Any]]:
    """送模型判归属的段落：纯图片/表格不送，id 仍是原文段落下标。"""
    out: list[dict[str, Any]] = []
    for index, text in enumerate(paragraphs):
        if _IMAGE_RE.fullmatch(text) or text.startswith("<table"):
            continue
        out.append({"id": index, "text": text})
    return out


def _question_list(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items or []:
        document = item.get("question") if isinstance(item, dict) else None
        if not isinstance(document, dict):
            continue
        number = answer_join.document_no(document)
        if number is None:
            continue
        stem = re.sub(r"\s+", " ", str(document.get("stem") or "")).strip()
        out.append({"no": number, "type": str(document.get("type") or ""),
                    "stem": stem[:200]})
    return out


def _kind_of(items: list[dict[str, Any]]) -> dict[int, str]:
    mapping = {"single_choice": "choice", "multiple_choice": "choice",
               "fill_blank": "fill", "solution": "solution", "proof": "solution"}
    kinds: dict[int, str] = {}
    for item in items or []:
        document = item.get("question") if isinstance(item, dict) else None
        if not isinstance(document, dict):
            continue
        number = answer_join.document_no(document)
        if number is not None:
            kinds[number] = mapping.get(str(document.get("type") or ""), "")
    return kinds


def _parts_from_mineru(text: str, role: str, kind: str) -> tuple[str, str]:
    """段落原文 → (答案, 解析)；只按标记切分或按模型给的 role 归类，绝不改写正文。"""
    body = str(text or "").strip()
    if not body:
        return "", ""
    if _MARKER_RE.search(body):
        return solutions._sections_of(body, kind)
    if role == "answer":
        return body, ""
    if role == "solution":
        return "", body
    return "", ""


def _merge_ai_assignments(paragraphs: list[str], assignments: Any,
                          gaps: set[int], kinds: dict[int, str]
                          ) -> dict[int, dict[str, Any]]:
    """模型只回 (id, no, role)；正文逐字从 MinerU 段落取，只填缺口题。"""
    rows: list[tuple[int, int, str]] = []
    seen: set[int] = set()
    for entry in assignments if isinstance(assignments, list) else []:
        if not isinstance(entry, dict):
            continue
        try:
            pid, no = int(entry.get("id")), int(entry.get("no"))
        except (TypeError, ValueError):
            continue
        role = str(entry.get("role") or "").strip().lower()
        if pid < 0 or pid >= len(paragraphs) or pid in seen:
            continue
        if no not in gaps or role not in ("answer", "solution"):
            continue
        # 题干重复段兜底：题号开头的整段题干即使模型误标也不收进解析。
        text = paragraphs[pid].strip()
        if role == "solution" and not _MARKER_RE.search(text) and re.match(
                r"^\s*(?:#{1,6}\s*)?\d{1,3}\s*[.．、:：]?\s+\S", text) and (
                "（" in text or "(" in text or "A." in text or "A．" in text):
            continue
        seen.add(pid)
        rows.append((pid, no, role))
    grouped: dict[int, dict[str, list[str]]] = {}
    for pid, no, role in sorted(rows, key=lambda row: row[0]):
        answer, solution = _parts_from_mineru(
            paragraphs[pid], role, kinds.get(no, ""))
        bucket = grouped.setdefault(no, {"answer": [], "solution": []})
        if answer:
            bucket["answer"].append(answer)
        if solution:
            bucket["solution"].append(solution)
    out: dict[int, dict[str, Any]] = {}
    for no, bucket in grouped.items():
        answer = " ".join(part for part in bucket["answer"] if part).strip()
        solution = "\n".join(part for part in bucket["solution"] if part).strip()
        if answer or solution:
            out[no] = {"no": no, "answer": answer, "solution": solution}
    return out


async def _attribute_with_ai(tail: str, items: list[dict[str, Any]],
                             gaps: set[int], client: Any,
                             stats: dict[str, Any], notes: list[str],
                             *, reasoning_effort: str = ""
                             ) -> dict[int, dict[str, Any]]:
    """把 MinerU 答案区段落交文本模型判归属；模型只回 id→题号/角色。"""
    paragraphs = _paragraphs(tail)
    candidates = _prompt_paragraphs(paragraphs)
    if not paragraphs or not candidates:
        return {}
    payload = {"questions": _question_list(items), "paragraphs": candidates}
    stats["calls"] += 1
    try:
        result = await client.chat_completion(
            system_prompt=ATTRIBUTION_PROMPT,
            user_message=wire.dumps(payload, ensure_ascii=False),
            temperature=0.0, max_tokens=ATTRIBUTION_MAX_TOKENS,
            task="answer_page", spot="答案区归属",
            reasoning_effort=reasoning_effort)
    except Exception as exc:  # noqa: BLE001 - 归属失败只影响缺口题
        notes.append("答案区归属判定失败：%s" % str(exc)[:200])
        return {}
    usage = result.get("usage") if isinstance(result, dict) else None
    if isinstance(usage, dict):
        stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
    finish = str((result or {}).get("finish_reason") or "").strip().lower()
    if finish in ("length", "max_tokens"):
        notes.append("答案区归属判定输出被截断，未采用")
        return {}
    try:
        document = wire.loads(_unwrap(str((result or {}).get("content") or "")))
    except (TypeError, ValueError):
        notes.append("答案区归属判定没返回可解析的 JSON")
        return {}
    assignments = document.get("assignments") if isinstance(document, dict) else None
    return _merge_ai_assignments(paragraphs, assignments, gaps, _kind_of(items))


def _warn(route: dict[str, Any], reason: str, severity: str = "warn") -> None:
    route.setdefault("failures", []).append({
        "file": "", "page_no": 0, "step": "答案页识别",
        "reason": str(reason)[:400], "detail": "", "retryable": True,
        "severity": severity})


def _numbers(values: list[int], limit: int = 20) -> str:
    shown = "、".join(str(value) for value in values[:limit])
    if len(values) > limit:
        shown += " 等 %d 个" % len(values)
    return shown or "无"


def _mineru_tail(route: dict[str, Any] | None) -> str:
    """route 上 MinerU 整卷原文 → 答案区原文；没有 MinerU 返回就空串。"""
    from .recognize import mineru_whole, whole_text

    markdown = whole_text.stashed(route)
    if not markdown.strip():
        return ""
    _parsed, tail = mineru_whole.split_with_tail_kinds(markdown)
    return tail


def _expected_numbers(items: list[dict[str, Any]]) -> list[int]:
    numbers: list[int] = []
    for item in items or []:
        document = item.get("question") if isinstance(item, dict) else None
        if isinstance(document, dict):
            number = answer_join.document_no(document)
            if number is not None and number not in numbers:
                numbers.append(number)
    return sorted(numbers)


def _entry_records(entries: dict[int, Any]) -> dict[int, dict[str, Any]]:
    records: dict[int, dict[str, Any]] = {}
    for number, entry in entries.items():
        records[number] = {
            "no": number,
            "answer": str(getattr(entry, "answer", "") or "").strip(),
            "solution": str(getattr(entry, "solution", "") or "").strip(),
            "answer_only": bool(getattr(entry, "answer_only", False)),
        }
    return records


def _gaps_of(expected: list[int],
             records: dict[int, dict[str, Any]]) -> list[int]:
    gaps: list[int] = []
    for number in expected:
        record = records.get(number)
        if record is None:
            gaps.append(number)
            continue
        if not record["answer"] and not record["solution"]:
            gaps.append(number)
    return gaps


async def backfill(batch_id: str, layout: dict[str, Any] | None,
                   route: dict[str, Any]) -> dict[str, Any]:
    """按 MinerU 答案区原文回填答案页；任何异常都不许拖垮本批识别。"""
    try:
        return await _run_backfill(batch_id, layout, route)
    except Exception as exc:  # noqa: BLE001 - 答案页只是增强，失败留空
        _warn(route, "答案页回填异常（%s），未回填" % str(exc)[:200])
        return {"handled": False}


async def _run_backfill(batch_id: str, layout: dict[str, Any] | None,
                        route: dict[str, Any]) -> dict[str, Any]:
    try:
        snapshot = service.list_batch_questions(batch_id)
    except Exception:  # noqa: BLE001 - 读不到就当没有答案页，不让整批失败
        return {"handled": False}
    items = snapshot.get("items") or []
    page_images = snapshot.get("page_images") or []
    if not items:
        return {"handled": False}
    stored_route = snapshot.get("route") if isinstance(snapshot.get("route"), dict) else {}
    pages = detect_answer_pages(page_images, items,
                                (layout or {}).get("lines_by_page"), stored_route)
    tail = _mineru_tail(route)
    stats: dict[str, Any] = {"calls": 0, "prompt_tokens": 0,
                             "completion_tokens": 0}
    notes: list[str] = []
    extra_cost: dict[str, Any] = {}
    # 答案页是整页速查表/答案册时，MinerU 常把多题压成一行（B-036「1. A2. A3.…」）；
    # 视觉模型整页逐字转录更稳，所以表格型答案页优先走视觉（未配视觉模型再回退 MinerU）。
    table_pages = bool(pages) and all(
        str(page.get("role") or "") == "table" for page in pages)
    vision_binding = ai_center.resolve_task("ocr") if (not tail.strip() or table_pages) else None
    use_vision = (not tail.strip()) or (
        table_pages and vision_binding is not None and vision_binding.is_configured)
    if use_vision:
        if not pages:
            return {"handled": False}
        # 没有 MinerU 整卷原文（云端 AI OCR / 本地 VLM 等），或答案页是整页表格时，
        # 答案页由视觉模型整页逐字转录，再走同一套 answer_join 校验与回填。
        from . import answer_pages_vision

        binding = vision_binding or ai_center.resolve_task("ocr")
        if not binding.is_configured:
            _warn(route, "答案页 %d 页未识别：未指派【视觉识别(OCR)】可用模型，未回填"
                  % len(pages))
            return {"handled": False, "pages": pages}
        outcome = await answer_pages_vision.recognize_page_batch(pages, binding=binding)
        stats = {"calls": int(outcome["calls"]),
                 "prompt_tokens": int(outcome["prompt_tokens"]),
                 "completion_tokens": int(outcome["completion_tokens"])}
        notes = list(outcome["notes"])
        extra_cost = {"elapsed_ms": int(outcome.get("elapsed_ms") or 0)}
        roles = {int(page["page"]): str(page.get("role") or "") for page in pages}
        by_page: dict[int, list[dict[str, Any]]] = {}
        for entry in outcome["answers"]:
            try:
                page_no = int(entry.get("page") or 0)
            except (TypeError, ValueError):
                page_no = 0
            by_page.setdefault(page_no, []).append(entry)
        # 整页只有结论、没有任何过程（如速查表/简明答案页）→ answer_only：
        # 解答题的多小问结论也留在 answer，不被 answer_join 当解析挪进 solution。
        concise_pages = {
            page_no for page_no, rows in by_page.items()
            if rows and all(not str(row.get("solution") or "").strip() for row in rows)
        }
        records: dict[int, dict[str, Any]] = {}
        for entry in outcome["answers"]:
            number = int(entry["no"])
            page_no = int(entry.get("page") or 0) if str(entry.get("page") or "").isdigit() else 0
            target = records.setdefault(number, {
                "no": number, "answer": "", "solution": ""})
            if not target["answer"] and entry["answer"]:
                target["answer"] = entry["answer"]
            if not target["solution"] and entry["solution"]:
                target["solution"] = entry["solution"]
            if roles.get(page_no) == "table" or page_no in concise_pages:
                target["answer_only"] = True
        if not outcome["ok"]:
            for note in notes:
                _warn(route, note)
            route["answer_pages"] = {
                "source": "vision",
                "pages": [page["page"] for page in pages],
                "roles": {page["page"]: page["role"] for page in pages},
                "calls": stats["calls"],
                "answered": 0,
                **extra_cost,
            }
            return {"handled": False, "pages": pages}
        source = "vision"
    else:
        expected = _expected_numbers(items)
        conflicts: list[str] = []
        max_no = max(expected) if expected else 99
        entries = solutions.parse(tail, detailed=True, conflicts=conflicts,
                                  max_no=max_no, kinds=_kind_of(items))
        records = _entry_records(entries)
        gaps = _gaps_of(expected, records)
        notes = list(conflicts)
        if gaps:
            binding = ai_center.resolve_task("solve")
            if binding.is_configured:
                attributed = await _attribute_with_ai(
                    tail, items, set(gaps), _client(binding), stats, notes,
                    reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""))
                for number, record in attributed.items():
                    target = records.setdefault(number, {
                        "no": number, "answer": "", "solution": ""})
                    if not target["answer"] and record["answer"]:
                        target["answer"] = record["answer"]
                    if not target["solution"] and record["solution"]:
                        target["solution"] = record["solution"]
            else:
                notes.append("答案区归属判定未执行：未指派可用的文本模型（解题）")
        source = "mineru"
    cost = {
        "source": source,
        "pages": [page["page"] for page in pages],
        "roles": {page["page"]: page["role"] for page in pages},
        "calls": int(stats["calls"]),
        "prompt_tokens": int(stats["prompt_tokens"]),
        "completion_tokens": int(stats["completion_tokens"]),
        "answered": sum(1 for record in records.values()
                        if record["answer"] or record["solution"]),
        **extra_cost,
    }
    payload = [record for _number, record in sorted(records.items())]
    if not payload:
        for note in notes:
            _warn(route, note)
        route["answer_pages"] = cost
        return {"handled": False, "pages": pages, "cost": cost}
    try:
        fresh = service.list_batch_questions(batch_id).get("items") or items
    except Exception:  # noqa: BLE001 - 刷新失败就用手上的这一份
        fresh = items
    warnings: list[str] = []
    repaired = answer_join.repair_misplaced_solutions(fresh, warnings)
    plan_data = answer_join.plan(fresh, payload, warnings)
    applied = answer_join.apply(fresh, plan_data, warnings)
    unique: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in list(applied) + list(repaired):
        marker = id(item)
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(item)
    repaired_numbers = [answer_join.document_no((item.get("question") or {}))
                        for item in repaired]
    applied_numbers = [answer_join.document_no((item.get("question") or {}))
                       for item in applied]
    filled_numbers = sorted(number for number in applied_numbers if number is not None)
    cost.update({
        "filled": len(filled_numbers),
        "filled_numbers": filled_numbers,
        "missing": plan_data["missing_answer_numbers"],
        "dropped": plan_data["dropped"],
        "rejected": plan_data["rejected"],
        "skipped": plan_data["skipped"],
        "repaired": [number for number in repaired_numbers if number is not None],
        "notes": notes,
    })
    route["answer_pages"] = cost
    if unique:
        origin = str(unique[0].get("origin") or "ingest.ai_ocr")
        try:
            service.save_draft(
                [{"question": item.get("question"), "pending_id": item.get("id"),
                  "page_no": item.get("page_no")} for item in unique],
                batch_id=batch_id, origin=origin)
        except Exception as exc:  # noqa: BLE001 - 写不回去要显性报错
            _warn(route, "答案页回填写回失败（%s），补好的 %d 题未落库"
                  % (exc, len(unique)), severity="error")
            return {"handled": True, "pages": pages, "cost": cost}
    source_label = "MinerU 原文" if source == "mineru" else "答案页整页识别"
    summary = ("答案页回填（%s）：补 %d 题（第 %s 题）"
               % (source_label, len(filled_numbers), _numbers(filled_numbers)))
    if plan_data["missing_answer_numbers"]:
        summary += "；答案区没覆盖第 %s 题" % _numbers(plan_data["missing_answer_numbers"])
    if plan_data["dropped"]:
        summary += "；对不上题号丢弃 %d 条" % len(plan_data["dropped"])
    if plan_data["rejected"]:
        summary += "；校验拒绝 %d 条" % len(plan_data["rejected"])
    if repaired_numbers:
        summary += "；解析错位修复 %d 题" % len(repaired_numbers)
    _warn(route, summary)
    for message in warnings:
        _warn(route, message)
    return {"handled": True, "pages": pages, "cost": cost,
            "filled": len(filled_numbers)}
