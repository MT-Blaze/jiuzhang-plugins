"""MinerU 云端整卷识别：纯图 PDF 原卷一次送，回整卷 Markdown 按题号回填。

扫描卷不再把单题截图各打一个结果包（结果包下载超时曾丢 13/17 题），改为整卷
一次申请、一个结果包；失败只记一条「识别·MinerU（整卷）」错，绝不自动改走单题
批送；非 PDF / 超 40 页 / 副本缺失维持单题批送，回退原因写进 route note。
"""

from __future__ import annotations

import asyncio
import re
from contextlib import closing
from typing import Any, Callable

from . import mineru_extract
from . import shared as recognize_shared

MINERU_WHOLE_WAIT_SECONDS = 900.0
MAX_WHOLE_PAGES = 40
WHOLE_STEP = "识别·MinerU（整卷）"
MISSING_STEP = "整卷识别·漏切"
BACKFILL_STEP = "答案回填"
PIPELINE_PDF = "PDF整卷→MinerU 云端"
PIPELINE_WORD = "Word 整卷→MinerU 云端"
WORD_ETA_TEXT = "预计 3–10 分钟，上限 15 分钟"
STAGE_LABELS = {
    "apply": "申请上传地址",
    "upload": "上传原文件",
    "download": "下载结果包",
    "done": "结果包已下载，准备拆题",
}
# 等待期 state 翻人话：排队/解析中/其他原样注明。
WAIT_LABELS = {
    "": "云端排队中", "pending": "云端排队中", "queued": "云端排队中",
    "waiting": "云端排队中", "running": "云端解析中",
    "converting": "云端解析中", "processing": "云端解析中",
}


def stage_label(stage: str, state: str = "") -> str:
    """MinerU 阶段 → 老师看得懂的短语；未知 state 原样挂出，绝不吞成空白。"""
    if stage == "wait":
        return WAIT_LABELS.get(state, "云端处理中（%s）" % state if state else "云端排队中")
    return STAGE_LABELS.get(stage, stage or "云端处理中")
# 题号行：容忍行首 #/空格，写法「1.」「1、」「1．」「1：」「第1题」。
_HEAD_RE = re.compile(r"^\s*#{0,6}\s*(?:第\s*(\d{1,3})\s*题|(\d{1,3})\s*[.．、:：])")
# 答案区标题即停（v1 不解析答案段）：短行内出现这些词就算，不限行首。
_ANSWER_HEAD_KEYS = ("参考答案", "答案与解析", "答案解析", "试题解析", "【答案】")
_ANSWER_HEAD_MAX = 40
# 裸「答案」单行标题（行首命中、尾部 ≤20 字）恢复原 2.27.8 口径。
_ANSWER_HEAD_RE = re.compile(r"^\s*#{0,6}\s*答案[^\n]{0,20}$")
# 小节标题：答案区整段重来时会重复出现同一批（一、单选题 / 四、解答题…）。
_SECTION_RE = re.compile(
    r"^\s*#{0,6}\s*([一二三四五六七八九十]{1,2}\s*[、.．]\s*(?:单选题|多选题|填空题|解答题))")
# 答案速查行：「1-4 BBDA 5-8 DCCA」，容忍全角数字/字母与空格。
_ANSWER_KEY_RE = re.compile(
    r"^\s*[0-9０-９]{1,3}\s*[-—–－~～]\s*[0-9０-９]{1,3}\s*[A-DＡ-Ｄa-d]{2,}")
_MARKER_RE = re.compile(r"^\s*#{1,6}\s*")

def split_with_tail(markdown: str) -> tuple[list[tuple[int, str]], str]:
    """整卷 Markdown → ([(题号, 块文本)], 截断点之后的原始行)。

    题块切法与 ``split_markdown`` 完全同一条；答案区标题/速查行触发截断时，
    截断点（含）之后的原文按行拼成 tail，交给答案回填解析。
    """
    blocks: list[tuple[int, list[str]]] = []
    seen: set[int] = set()
    sections: set[str] = set()
    lines = str(markdown or "").split("\n")
    cut = len(lines)
    for index, line in enumerate(lines):
        text = line.strip()
        if (len(_MARKER_RE.sub("", text)) <= _ANSWER_HEAD_MAX
                and any(key in text for key in _ANSWER_HEAD_KEYS)):
            cut = index
            break
        if _ANSWER_HEAD_RE.match(text):
            cut = index
            break
        if _ANSWER_KEY_RE.match(line):
            cut = index
            break
        section = _SECTION_RE.match(line)
        if section:
            title = re.sub(r"\s+", "", section.group(1))
            if title in sections:  # 同名小节第二次出现＝答案区从头再来
                cut = index
                break
            sections.add(title)
            continue
        match = _HEAD_RE.match(line)
        if match:
            number = int(match.group(1) or match.group(2))
            if number in seen:  # 同号重复（分节重启/答案区漏截）续进当前题
                blocks[-1][1].append(line)
                continue
            seen.add(number)
            blocks.append((number, [_MARKER_RE.sub("", line, count=1)]))
        elif blocks:
            blocks[-1][1].append(line)
    parsed = [(number, "\n".join(body).strip())
              for number, body in blocks if "\n".join(body).strip()]
    return parsed, "\n".join(lines[cut:]).strip()


def split_markdown(markdown: str) -> list[tuple[int, str]]:
    """整卷 Markdown → [(题号, 块文本)]；遇答案区截断，块内一字不动。"""
    return split_with_tail(markdown)[0]

def decide(batch_id: str) -> dict[str, Any]:
    """整卷分支条件：批次原卷是 PDF、页数 ≤40、副本读得出。"""
    from ...pending import assets
    from ...pending.batch import batches
    from ...pending.db import connect

    try:
        with closing(connect()) as con:
            row = batches.batch_row(con, batch_id)
            backup = str(row["source_backup"] or "") if row is not None else ""
        path = next((item for item in assets.backup_paths(backup)
                     if item.suffix.lower() == ".pdf"), None)
    except Exception as exc:  # noqa: BLE001 - 副本清单损坏只回退单题
        return {"ok": False, "reason": "原卷副本清单读不出（%s）" % exc}
    if path is None:
        return {"ok": False, "reason": "批次里没有原卷 PDF 副本"}
    try:
        import pypdfium2

        data = path.read_bytes()
        document = pypdfium2.PdfDocument(data)
        try:
            pages = len(document)
        finally:
            document.close()
    except Exception as exc:  # noqa: BLE001 - 读不出就回退单题，不瞎送
        return {"ok": False, "reason": "原卷副本读不出（%s）" % exc}
    if not 0 < pages <= MAX_WHOLE_PAGES:
        reason = ("原卷共 %d 页，超过整卷一次送的上限 %d 页" % (pages, MAX_WHOLE_PAGES)
                  if pages > MAX_WHOLE_PAGES else "原卷没有可用页面")
        return {"ok": False, "reason": reason}
    return {"ok": True, "name": path.name, "data": data, "pages": pages}

async def try_whole(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
                    binding: Any, route: dict[str, Any],
                    on_progress: Callable[[dict[str, Any]], None] | None
                    ) -> dict[str, Any] | None:
    """条件满足就走整卷并返回结果；不满足返回 None，回退原因留在 route 上。"""
    decision = decide(batch_id)
    if not decision.get("ok"):
        route["whole_fallback"] = str(decision.get("reason") or "未满足整卷条件")
        return None
    return await _run_whole(batch_id, items, indexes, binding, route,
                            on_progress, decision)

async def run_word_document(name: str, data: bytes, binding: Any,
                            route: dict[str, Any],
                            on_progress: Callable[[dict[str, Any]], None] | None = None,
                            on_snapshot: Callable[[dict[str, Any]], None] | None = None
                            ) -> dict[str, Any]:
    """Word 原文件整卷送 MinerU：原 ``.docx`` 字节直接进 v4 批接口。

    只有用户在识别引擎里显式选中 MinerU 才会走到这里；不转 PDF、不数页、
    不套 40 页上限，失败原因原样回传，由调用方保留占位并显性记账。
    阶段事件走 ``on_snapshot`` 合并心跳，不往普通流水里每 20 秒刷一条。
    """
    route["word_document"] = True  # 明示这不是 PDF 整卷，别让人误读成 PDF 路
    route["markdown_questions"] = []
    route["eta_text"] = WORD_ETA_TEXT
    # 文件名保留 .docx 后缀（后缀大小写统一小写），原字节不改一个 bit。
    stem = str(name).rsplit(".", 1)[0] if "." in str(name) else str(name)
    send_name = stem + ".docx"

    def on_stage(event: dict[str, Any]) -> None:
        stage = str((event or {}).get("stage") or "")
        state = str((event or {}).get("state") or "")
        label = stage_label(stage, state)
        route["recognize_progress"] = {
            "phase": "word_mineru_" + stage, "pipeline": PIPELINE_WORD,
            "stage": stage, "stage_text": label, "eta_text": WORD_ETA_TEXT,
            "done": 0, "total": 0,
        }
        route["note"] = PIPELINE_WORD + " · " + label
        if on_snapshot is not None:
            try:
                on_snapshot(route)
            except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
                pass

    _say(route, on_progress, "Word 原文件整卷送 MinerU（按页计额度）...", 0, 1)
    outcomes = await asyncio.to_thread(
        mineru_extract.extract_batch,
        [(send_name, data)], binding.base_url, binding.api_key,
        model=binding.model or "mineru", wait=MINERU_WHOLE_WAIT_SECONDS,
        on_stage=on_stage)
    outcome = outcomes[0] if outcomes else {}
    if not outcome.get("ok"):
        detail = str(outcome.get("detail") or "").strip() or "接口没返回成功"
        return {"ok": False, "markdown": "", "detail": detail}
    markdown = str(outcome.get("markdown") or "")
    if not markdown.strip():
        return {"ok": False, "markdown": "", "detail": "MinerU 结果包里没有 Markdown"}
    return {"ok": True, "markdown": markdown,
            "detail": str(outcome.get("detail") or "")}


async def _run_whole(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
                     binding: Any, route: dict[str, Any],
                     on_progress: Callable[[dict[str, Any]], None] | None,
                     decision: dict[str, Any]) -> dict[str, Any]:
    total = len(indexes)
    pages = int(decision["pages"])
    route["pdf_pages"] = pages
    route["markdown_questions"] = []
    # 历史 7 页 448–593 秒：按 75 秒/页估，夹在 2–15 分钟之间，只作心理预期不参与超时。
    estimate = min(900, max(120, pages * 75))
    eta_text = "预计约 %d 分钟，上限 15 分钟" % int(round(estimate / 60.0))
    route["eta_text"] = eta_text

    def on_stage(event: dict[str, Any]) -> None:
        stage = str((event or {}).get("stage") or "")
        state = str((event or {}).get("state") or "")
        route["recognize_progress"] = {
            "phase": "mineru_whole_" + stage, "pipeline": PIPELINE_PDF,
            "stage": stage, "stage_text": stage_label(stage, state),
            "eta_text": eta_text, "done": 0, "total": total,
        }
        if on_progress is not None:
            try:
                on_progress(route)
            except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
                pass

    _say(route, on_progress, "已将原卷整卷（%d 页）发送至 MinerU 云端解析..." % pages, 0, total)
    outcomes = await asyncio.to_thread(
        mineru_extract.extract_batch,
        [(str(decision.get("name") or "原卷.pdf"), decision["data"])],
        binding.base_url, binding.api_key,
        model=binding.model or "mineru", wait=MINERU_WHOLE_WAIT_SECONDS,
        on_stage=on_stage)
    outcome = outcomes[0] if outcomes else {}
    if not outcome.get("ok"):
        reason = str(outcome.get("detail") or "").strip() or "接口没返回成功"
        _record_failure(route, reason, reason)
        _say(route, on_progress,
             "整卷 MinerU 解析失败（%s），保留本地切图。" % reason[:120], 0, total)
        return {"ok": False, "attempted": total, "filled": 0, "filled_indexes": [],
                "whole": True, "detail": reason}
    parsed, tail = split_with_tail(str(outcome.get("markdown") or ""))
    route["markdown_questions"] = [number for number, _text in parsed]
    entries: dict[int, Any] = {}
    backfill_notes: list[str] = []
    if tail:
        from ..intake import solutions as intake_solutions

        entries = intake_solutions.parse(tail, detailed=True, conflicts=backfill_notes)
    _say(route, on_progress, "已回整卷 Markdown（认出 %d 题），按题号回填..." % len(parsed), 0, len(parsed))
    if not parsed:
        reason = "整卷 Markdown 里没拆出题目"
        _record_failure(route, reason, "")
        return {"ok": False, "attempted": total, "filled": 0, "filled_indexes": [],
                "whole": True, "detail": reason}
    queues: dict[int, list[int]] = {}
    for index in indexes:
        base = items[index].get("question") if isinstance(
            items[index].get("question"), dict) else {}
        source = base.get("source") if isinstance(base.get("source"), dict) else {}
        match = re.search(r"\d{1,3}", str(source.get("question_no") or ""))
        if match:
            queues.setdefault(int(match.group()), []).append(index)
    filled_indexes: list[int] = []
    for position, (number, block) in enumerate(parsed, start=1):
        waiting = queues.get(number)
        index = waiting.pop(0) if waiting else None
        if index is None:
            _append_failure(route, MISSING_STEP, "整卷认出第 %d 题，本地漏切" % number,
                            severity="warn")
        else:
            base = items[index].get("question") if isinstance(
                items[index].get("question"), dict) else {}
            document = recognize_shared.merge_local(_document_of(block, number), base)
            entry = entries.get(number)
            if entry is not None:
                from ..intake import text as intake_text

                intake_text.apply_entry(document, entry, backfill_notes)
            if recognize_shared.save_back(items[index], document, batch_id,
                                          "ingest.mineru"):
                filled_indexes.append(index)
            else:
                _append_failure(route, WHOLE_STEP,
                                "第 %d 题回填失败（池子写入被拒）" % number)
        _say(route, on_progress, "整卷 Markdown 回填中：%d/%d 题"
             % (position, len(parsed)), position, len(parsed))
    for number, waiting in queues.items():
        for index in waiting:
            _append_failure(route, WHOLE_STEP,
                            "整卷 Markdown 没认出第 %d 题（本地切图保留）" % number,
                            page_no=int(items[index].get("page_no") or 0))
    if entries:
        covered = sum(1 for entry in entries.values()
                      if str(entry.answer or "").strip() or str(entry.solution or "").strip())
        reason = "答案区回填：认出 %d 题，有答案或解析 %d 题" % (len(entries), covered)
        if backfill_notes:
            reason += "；" + "；".join(str(note) for note in backfill_notes[:5])
        _append_failure(route, BACKFILL_STEP, reason, severity="warn")
    filled = len(filled_indexes)
    return {"ok": filled > 0, "attempted": total, "filled": filled,
            "filled_indexes": filled_indexes, "whole": True,
            "detail": "" if filled == total else "只有 %d/%d 道回来了" % (filled, total)}

def _document_of(block: str, number: int) -> dict[str, Any]:
    """一块 Markdown → 契约题目；走既有 shapes＋parse_question 单段口径。"""
    from ..service import _document
    from ..intake import shapes
    from jzo_plugin_sdk.content import question_parser

    text = _HEAD_RE.sub("", shapes.normalize(block)[0], count=1).strip()
    parsed = question_parser.parse_question(text)
    options = [{"key": str(option.get("label") or ""),
                "content": str(option.get("text") or "")}
               for option in parsed.get("options") or [] if isinstance(option, dict)]
    return _document(str(parsed.get("stem") or text).strip(), options,
                     str(parsed.get("answer") or ""), int(parsed.get("blanks") or 0),
                     "", str(number))

def _record_failure(route: dict[str, Any], reason: str, detail: str) -> None:
    """整卷失败只记一条：同 step 已存在就地更新，不重复追加。"""
    entry = {"file": "", "page_no": 0, "step": WHOLE_STEP,
             "reason": str(reason)[:400], "detail": str(detail)[:4000],
             "retryable": True, "severity": "error"}
    for existing in route.setdefault("failures", []):
        if existing.get("step") == WHOLE_STEP and existing.get("severity") == "error":
            existing.update(entry)
            return
    route["failures"].append(entry)

def _append_failure(route: dict[str, Any], step: str, reason: str, *,
                    page_no: int = 0, severity: str = "error") -> None:
    route.setdefault("failures", []).append(
        {"file": "", "page_no": int(page_no or 0), "step": step,
         "reason": str(reason)[:400], "detail": "", "retryable": True,
         "severity": severity})

def _say(route: dict[str, Any], callback: Callable[[dict[str, Any]], None] | None,
         note: str, done: int, total: int) -> None:
    route["note"] = note
    route["recognize_progress"] = {"phase": "mineru_whole", "done": done,
                                   "total": total}
    if callback is not None:
        try:
            callback(route)
        except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
            pass
