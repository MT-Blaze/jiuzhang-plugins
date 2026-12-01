"""块内第二刀：吞进上一题尾巴的无题号题，按选项结构补切成 N+1。

只认「页尾块 + 块后首个显式题号恰好跳一号 + A–D 选项组之后恰好一条正文候选」
同时成立的卷面；缺一条就原样不动，留给老师框选。题块坐标与页图同系（y 向下），
跨页题号取自 ``lines_by_page``（OCR 行清单，同样 y 向下）。
"""

from __future__ import annotations

import re
from typing import Any

from .regions import _PDF_HEAD, _PDF_INSTRUCTION

_OPTION = re.compile(r"^\s*([A-DＡ-Ｄ])\s*[.．、]")
_SUBQUESTION = re.compile(r"^\s*(?:[（(]\s*\d+\s*[）)]|[①-⑩])")
_ADS = ("微信", "资料分享", "公众号", "进群")
_MIN_TEXT = 12
_LEFT_RATIO = 0.35
_TAIL_RATIO = 0.08
_CUT_GAP = 8.0
_TOP_MARGIN = 20.0
_HEAD_TOLERANCE = 120.0
_TEXT_LIMIT = 2000


def _value(item: dict[str, Any], key: str, default: float = 0.0) -> float:
    try:
        return float(item.get(key))
    except (TypeError, ValueError):
        return default


def _page_width(entry: dict[str, Any], lines: list[dict[str, Any]]) -> float:
    width = _value(entry, "width")
    if width > 0:
        return width
    return max((_value(line, "right") for line in lines), default=0.0)


def _page_height(entry: dict[str, Any], lines: list[dict[str, Any]]) -> float:
    height = _value(entry, "height")
    if height > 0:
        return height
    return max((_value(line, "bottom") for line in lines), default=0.0)


def _bands(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """纵向区间相交的行并成行带；带内按 left 升序，OCR 行序倒挂也回到阅读序。"""
    bands: list[dict[str, Any]] = []
    for line in sorted(lines, key=lambda item: (_value(item, "top"),
                                                _value(item, "left"))):
        top = _value(line, "top")
        bottom = _value(line, "bottom", top)
        if bands and max(top, bands[-1]["top"]) < min(bottom, bands[-1]["bottom"]):
            band = bands[-1]
            band["top"] = min(band["top"], top)
            band["bottom"] = max(band["bottom"], bottom)
            band["lines"].append(line)
        else:
            bands.append({"top": top, "bottom": bottom, "lines": [line]})
    for band in bands:
        band["lines"].sort(key=lambda item: _value(item, "left"))
    return bands


def _letter(raw: str) -> str:
    return chr(ord(raw) - 0xFEE0) if "Ａ" <= raw <= "Ｄ" else raw


def _option_band(bands: list[dict[str, Any]]) -> int | None:
    """按阅读序找完整 A→B→C→D 选项组，返回 D 所在行带的下标。"""
    wanted = "ABCD"
    seen = 0
    for index, band in enumerate(bands):
        for line in band["lines"]:
            matched = _OPTION.match(str(line.get("text") or ""))
            if not matched:
                continue
            letter = _letter(matched.group(1))
            if letter == wanted[seen]:
                seen += 1
                if seen == len(wanted):
                    return index
            else:
                seen = 1 if letter == wanted[0] else 0
    return None


def _candidate(line: dict[str, Any], width: float) -> bool:
    text = str(line.get("text") or "").strip()
    if len(text) < _MIN_TEXT or _value(line, "left") >= width * _LEFT_RATIO:
        return False
    if _OPTION.match(text) or _SUBQUESTION.match(text):
        return False
    return not any(word in text for word in _ADS)


def _heads(lines_by_page: dict[Any, list[dict[str, Any]]]) -> list[tuple]:
    """全卷显式题号，按页序、行序摊平。"""
    heads: list[tuple] = []
    for key in sorted(lines_by_page, key=lambda value: int(value)):
        for index, line in enumerate(lines_by_page.get(key) or []):
            text = str(line.get("text") or "")
            matched = _PDF_HEAD.match(text)
            if matched and not _PDF_INSTRUCTION.search(text):
                heads.append((int(key), index, _value(line, "top"),
                              int(matched.group(1))))
    return heads


def _next_number(heads: list[tuple], page: int, number: int, top: float) -> int | None:
    for position, (head_page, _index, head_top, head_no) in enumerate(heads):
        if head_page != page or head_no != number or head_top < top - _HEAD_TOLERANCE:
            continue
        for _page, _index, _top, no in heads[position + 1:]:
            if no != number:
                return no
        break
    return None


def split_unlabelled_tail(page_images: list[dict[str, Any]],
                          lines_by_page: dict[Any, list[dict[str, Any]]] | None = None,
                          ledger: dict[str, Any] | None = None,
                          file: str = "") -> list[str]:
    """页尾块的块内第二刀；返回批级说明，触发条件不齐就原样不动。"""
    notes: list[str] = []
    lines_by_page = lines_by_page or {}
    heads = _heads(lines_by_page)
    for entry in sorted(page_images or [], key=lambda item: int(item.get("page") or 0)):
        page = int(entry.get("page") or 0)
        regions = entry.get("regions") or []
        if not regions:
            continue
        region = regions[-1]
        try:
            number = int(region.get("no"))
        except (TypeError, ValueError):
            continue
        y0 = _value(region, "y")
        height0 = _value(region, "h")
        page_lines = lines_by_page.get(page) or lines_by_page.get(str(page)) or []
        page_height = _page_height(entry, page_lines)
        if page_height <= 0 or y0 + height0 < page_height * (1 - _TAIL_RATIO):
            continue
        if _next_number(heads, page, number, y0) != number + 2:
            continue
        body = [line for line in page_lines
                if y0 <= _value(line, "top") <= y0 + height0]
        bands = _bands(body)
        d_index = _option_band(bands)
        if d_index is None:
            continue
        width = _page_width(entry, page_lines)
        candidates = [line for band in bands[d_index + 1:] for line in band["lines"]
                      if _candidate(line, width)]
        if len(candidates) != 1:
            continue
        candidate = candidates[0]
        cut = _value(candidate, "top") - _CUT_GAP
        ordered = [line for band in bands for line in band["lines"]]
        position = next(index for index, line in enumerate(ordered)
                        if line is candidate)
        region["h"] = round(max(cut, y0 + _TOP_MARGIN) - y0, 1)
        region["text"] = "\n".join(
            str(line.get("text") or "") for line in ordered[:position]
        ).strip()[:_TEXT_LIMIT]
        tail = dict(region)
        tail.update({
            "no": number + 1,
            "inferred": True,
            "y": round(cut, 1),
            "h": round(y0 + height0 - cut, 1),
            "label": "第 %d 题（原卷无题号，自动补切）" % (number + 1),
            "text": "\n".join(
                str(line.get("text") or "") for line in ordered[position:]
            ).strip()[:_TEXT_LIMIT],
        })
        regions.append(tail)
        message = ("第 %d 题原卷没有题号，已按选项结构自动补切，请核对"
                   % (number + 1))
        notes.append(message)
        if ledger is not None:
            from ..route import ledger_failure  # 延迟导入：route 反向引用本模块
            ledger_failure(ledger, file=file, page_no=page, step="自动切题·无号题",
                           reason=message, detail=message, severity="warn")
    return notes
