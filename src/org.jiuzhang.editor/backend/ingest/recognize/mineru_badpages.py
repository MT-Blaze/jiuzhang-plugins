"""MinerU 坏页回退：版面校验没过的那几页，改走现有云端视觉整页识别。

参考 JudgePeach/math-question-bank（AGPL-3.0-only，已修改）：
``mathbank/pdf_import_figures.py`` 的「只针对可疑页/区域回原页复核」思想。
本模块只做最小回退：用批次已有的原卷页图（``pending_assets/``）调既有
``vision_whole.transcribe_pages`` 重新转写坏页；无视觉模型/页图缺失/转写失败
时如实返回原因，绝不编题、不静默丢页。
"""

from __future__ import annotations

from typing import Any

from . import mineru_split


def bad_page_numbers(page_checks: Any) -> list[int]:
    """版面校验结论 → 不采信的 1 基页码清单。"""
    if not isinstance(page_checks, dict):
        return []
    numbers: list[int] = []
    for row in page_checks.get("rejected") or []:
        if not isinstance(row, dict):
            continue
        try:
            number = int(row.get("page") or 0)
        except (TypeError, ValueError):
            number = 0
        if number > 0 and number not in numbers:
            numbers.append(number)
    return sorted(numbers)


def page_texts(page_checks: Any, rejected: list[int]) -> dict[int, str]:
    """坏页文本 → ``{页码: 版面正文}``（只用于找题号映射）。"""
    mapping: dict[int, str] = {}
    wanted = set(int(number) for number in rejected)
    if not isinstance(page_checks, dict) or not wanted:
        return mapping
    for row in page_checks.get("pages") or []:
        if not isinstance(row, dict) or row.get("ok"):
            continue
        try:
            number = int(row.get("page") or 0)
        except (TypeError, ValueError):
            continue
        if number in wanted:
            mapping[number] = str(row.get("text") or "")
    return mapping


def rebuild_without(markdown: str, dropped: list[int] | set[int],
                    extra_markdown: str = "") -> tuple[str, list[int]]:
    """从整卷 Markdown 里剔除坏页题号块，再接上回退转写的正文。

    只按既有题号切块口径搬原文：坏页块整块去掉，其余块一字不动；返回
    ``(新 Markdown, 实际去掉的题号)``。
    """
    wanted = {int(number) for number in dropped if int(number) > 0}
    text = str(markdown or "")
    if not wanted:
        return (text + ("\n\n" + extra_markdown if extra_markdown else "")).strip(), []
    parsed, tail = mineru_split.split_with_tail_kinds(text)
    kept: list[str] = []
    removed: list[int] = []
    for number, block, _kind in parsed:
        if int(number) in wanted:
            removed.append(int(number))
            continue
        kept.append(str(block).strip())
    if tail.strip():
        kept.append(str(tail).strip())
    if extra_markdown.strip():
        kept.append(str(extra_markdown).strip())
    return "\n\n".join(item for item in kept if item), sorted(set(removed))


def _page_entries(page_images: Any, rejected: list[int]) -> list[dict[str, Any]]:
    wanted = {int(number) for number in rejected}
    rows: list[dict[str, Any]] = []
    for entry in page_images if isinstance(page_images, list) else []:
        if not isinstance(entry, dict):
            continue
        try:
            number = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            continue
        if number in wanted and str(entry.get("name") or "").strip():
            rows.append({"page": number, "name": str(entry.get("name") or "")})
    rows.sort(key=lambda item: item["page"])
    return rows


async def transcribe_bad_pages(batch_id: str, rejected: list[int], *,
                               binding: Any = None) -> dict[str, Any]:
    """坏页 → 云端视觉整页转写；返回 ``{ok, pages, markdown, failures, reason}``。"""
    from ...ai.platform import center as ai_center
    from ...pending import service as pending_service
    from . import vision_whole

    numbers = sorted({int(number) for number in rejected if int(number) > 0})
    if not numbers:
        return {"ok": False, "pages": [], "markdown": "", "failures": [],
                "reason": "没有坏页需要回退"}
    if binding is None:
        binding = ai_center.resolve_task("ocr")
    if binding is None or not getattr(binding, "is_configured", False):
        return {"ok": False, "pages": [], "markdown": "", "failures": [],
                "reason": "未配置视觉识别(OCR)模型，坏页无法回退转写"}
    try:
        data = pending_service.list_batch_questions(batch_id)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "pages": [], "markdown": "", "failures": [],
                "reason": "读取批次原卷页图失败：%s" % str(exc)[:120]}
    entries = _page_entries(data.get("page_images"), numbers)
    if not entries:
        return {"ok": False, "pages": [], "markdown": "", "failures": [],
                "reason": "批次缺少坏页原卷页图，无法回退转写"}
    try:
        pages, failures = await vision_whole.transcribe_pages(entries, binding)
    except Exception as exc:  # noqa: BLE001 - 回退失败只记诊断，不打断整卷
        return {"ok": False, "pages": [], "markdown": "", "failures": [],
                "reason": "坏页云端转写失败：%s" % str(exc)[:160]}
    markdown = vision_whole.merge_markdown(pages) if pages else ""
    return {
        "ok": bool(pages),
        "pages": [number for number, _text in pages],
        "markdown": markdown,
        "failures": failures,
        "reason": "" if pages else "坏页云端转写没有返回任何正文",
    }
