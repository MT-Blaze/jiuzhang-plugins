"""扫描切图路的答案区回填：整卷答案页速查表 → 已切出的题，只填空。

版面已把整卷逐页行清单交过来；答案页是「有行、但没有任何题」的页。扫描件的
解答正文是碎片行，不解析、不自动回填——只取速查表。回填前重读池内最新文档，
避免把识别刚写进去的答案/解析覆盖掉；未知答案绝不猜，原卷没印就留空。
"""

from __future__ import annotations

import re
from typing import Any

from ..pending import service
from .intake import solutions
from .intake import text as intake_text

BACKFILL_STEP = "答案回填"
_DOC_NO_RE = re.compile(r"\d{1,3}")


def _page_no(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _line_text(line: Any) -> str:
    if isinstance(line, dict):
        return str(line.get("text") or "")
    return str(line or "")


def _document_no(document: dict[str, Any]) -> int | None:
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    match = _DOC_NO_RE.search(str(source.get("question_no") or ""))
    return int(match.group()) if match else None


def _fresh_items(batch_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """重读池内最新文档；读不到就沿用手上的这一份，不因刷新失败丢回填。"""
    try:
        latest = service.list_batch_questions(batch_id).get("items") or []
    except Exception:  # noqa: BLE001 - 读不到最新版只影响覆盖保护
        return items
    by_id = {str(item.get("id")): item for item in latest if isinstance(item, dict)}
    return [by_id.get(str(item.get("id")), item) for item in items]


def _answer_pages(layout: dict[str, Any] | None, item_pages: set[int]
                  ) -> tuple[dict[int, solutions.AnswerEntry], int]:
    lines_by_page = (layout or {}).get("lines_by_page") or {}
    entries: dict[int, solutions.AnswerEntry] = {}
    pages = 0
    for key, lines in lines_by_page.items():
        page_no = _page_no(key)
        if page_no is None or page_no in item_pages:
            continue
        texts = [_line_text(line) for line in lines or []]
        if not any(text.strip() for text in texts):
            continue
        pages += 1
        found = solutions.parse("\n".join(texts), detailed=False)
        for number, entry in found.items():
            entries.setdefault(number, entry)
    return entries, pages


def _append_warn(route: dict[str, Any], reason: str, severity: str = "warn") -> None:
    route.setdefault("failures", []).append({
        "file": "", "page_no": 0, "step": BACKFILL_STEP,
        "reason": str(reason)[:400], "detail": "", "retryable": True,
        "severity": severity})


def _snapshot(document: dict[str, Any]) -> tuple[str, str]:
    return (str(document.get("answer") or ""), str(document.get("solution") or ""))


def _numbers(values: list[int]) -> str:
    return "、".join(str(value) for value in values[:20]) or "无"


def backfill(batch_id: str, items: list[dict[str, Any]],
             layout: dict[str, Any] | None, route: dict[str, Any]) -> None:
    """扫描路回填入口：原地改文档并回写池子；汇总一条警告进 route["failures"]。"""
    if not layout or not items:
        return
    item_pages = {page for page in (_page_no(item.get("page_no")) for item in items) if page}
    entries, pages = _answer_pages(layout, item_pages)
    if not pages:
        return
    if not entries:
        _append_warn(route, "答案卷（%d 页）未认出速查表，未自动回填；请核对或走整卷 MinerU"
                     % pages)
        return
    items = _fresh_items(batch_id, items)
    filled: list[int] = []
    missing: list[int] = []
    skipped: list[int] = []
    conflicts: list[str] = []
    writes: list[dict[str, Any]] = []
    for item in items:
        question = item.get("question") if isinstance(item.get("question"), dict) else {}
        number = _document_no(question)
        if number is None:
            continue
        entry = entries.get(number)
        if entry is None or (not entry.answer.strip() and not entry.solution.strip()):
            missing.append(number)
            continue
        if entry.answer.strip() and not question.get("options") and question.get("type") != "fill_blank":
            skipped.append(number)
            continue
        before = _snapshot(question)
        local: list[str] = []
        intake_text.apply_entry(question, entry, local)
        conflicts.extend(local)
        if _snapshot(question) != before:
            filled.append(number)
            writes.append(item)
    if writes:
        origin = str(writes[0].get("origin") or "ingest.ai_ocr")
        try:
            service.save_draft(
                [{"question": item.get("question"), "pending_id": item.get("id"),
                  "page_no": item.get("page_no")} for item in writes],
                batch_id=batch_id, origin=origin)
        except Exception as exc:  # noqa: BLE001 - 写不回去要显性报错，不让老师以为补上了
            _append_warn(route, "答案回填写回失败（%s），补好的 %d 题未落库"
                         % (exc, len(writes)), severity="error")
            return
    reason = "答案回填：补 %d 题（第 %s 题）" % (len(filled), _numbers(filled))
    if missing:
        reason += "；答案区未覆盖第 %s 题" % _numbers(missing)
    if skipped:
        reason += "；解答题 %d 道仅提示不写答案（第 %s 题）" % (len(skipped), _numbers(skipped))
    if conflicts:
        reason += "；" + "；".join(conflicts[:5])
    reason += "；答案卷含解析正文，扫描件未自动回填，请核对或走整卷 MinerU"
    _append_warn(route, reason)
