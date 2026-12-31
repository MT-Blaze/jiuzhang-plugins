'全卷页眉页脚剥离：同一位置、同一文字跨页反复出现，才整行剔除。'
from __future__ import annotations
import math
import re
from difflib import SequenceMatcher
from typing import Any
_BAND_RATIO = 0.10
_MIN_CROSS_PAGES = 3
_POSITION_TOL_PT = 8.0
_COLUMN_TOL_PT = 12.0
_TEXT_SIMILARITY = 0.85
_NUMERIC_HEIGHT_RATIO = 0.85
_OPTION_START = re.compile(r"^\s*[A-Ha-hＡ-Ｈａ-ｈ]\s*[.．、]")
_BARE_NUMBER = re.compile(r"\d{1,3}")
_DIGITS = re.compile(r"\d+")
_PDF_BARE_PAGE = re.compile(r"^\s*\d{1,3}\s*$")
_BARE_PAGE_ZONE = 0.08
_BARE_PAGE_HEIGHT_RATIO = 0.85
def filter_pages(pages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    '全卷行清单 → 逐页剔除页眉页脚后的行清单。'
    if len(pages) < _MIN_CROSS_PAGES:
        removed = _off_page_lines(pages)
        if not removed:
            return [page.get("lines") or [] for page in pages]
        return [
            [line for index, line in enumerate(page.get("lines") or [])
             if (page_index, index) not in removed]
            for page_index, page in enumerate(pages)
        ]
    removed: set[tuple[int, int]] = set()
    removed |= _off_page_lines(pages)
    removed |= _repeated_furniture(pages)
    removed |= _numeric_page_numbers(pages)
    return [
        [line for index, line in enumerate(page.get("lines") or [])
         if (page_index, index) not in removed]
        for page_index, page in enumerate(pages)
    ]
_SKIP_TEXT_FLOOR = 100
_COVER_MAX_CHARS = 150
_BLANK_MAX_CHARS = 15
_DIRECTORY_MARK = re.compile(r"目\s*录")
_DOT_LEADER = re.compile(r"[.．…·]{3,}\s*\d{1,3}\s*$", re.M)
_SECTION_HEAD = re.compile(r"^\s*[一二三四五六七八九十]+\s*[、.．]", re.M)
_COVER_MARKERS = ("绝密", "启用前", "注意事项", "考试时间")
_SHEET_MARKERS = ("答题卡", "准考证号", "填涂", "条形码")
def skipped_pages(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    '整页跳过判定 → ``[{"page": 页号, "reason": 封面页/...}]``（页图仍保留）。'
    texts = [_page_text(page) for page in pages]
    if sum(len(_compact(text)) for text in texts) < _SKIP_TEXT_FLOOR:
        return []
    skipped: list[dict[str, Any]] = []
    for index, text in enumerate(texts):
        compact = _compact(text)
        if not compact:
            continue
        reason = _skip_reason(index, compact, text)
        if reason:
            skipped.append({"page": index + 1, "reason": reason})
    return skipped
def _page_text(page: dict[str, Any]) -> str:
    return "\n".join(str(line.get("text") or "") for line in page.get("lines") or [])
def _skip_reason(index: int, compact: str, text: str) -> str:
    if _is_answer_sheet(compact, text):
        return "答题卡页"
    if _DIRECTORY_MARK.search(compact) or len(_DOT_LEADER.findall(text)) >= 3:
        return "目录页"
    if (index == 0 and len(compact) <= _COVER_MAX_CHARS
            and any(mark in compact for mark in _COVER_MARKERS)):
        return "封面页"
    if (len(compact) <= _BLANK_MAX_CHARS and not _has_hanzi(compact)
            and not _OPTION_START.search(text)):
        return "空白页"
    return ""
def _is_answer_sheet(compact: str, text: str) -> bool:
    """答题卡页：有答题卡/准考证等栏目，且整页没有选项行与题号大节。"""
    if "答题卡" not in compact:
        return False
    if sum(mark in compact for mark in _SHEET_MARKERS) < 2:
        return False
    if any(_OPTION_START.match(line) for line in text.split("\n")):
        return False
    return not _SECTION_HEAD.search(text)
def _off_page_lines(pages: list[dict[str, Any]]) -> set[tuple[int, int]]:
    '可见区之外的行：文本层会把裁切掉的水印碎片记成 ``bottom < 0``。'
    removed: set[tuple[int, int]] = set()
    for page_index, page in enumerate(pages):
        height = _height(page)
        for line_index, line in enumerate(page.get("lines") or []):
            bottom = float(line.get("bottom") or 0)
            top = float(line.get("top") or 0)
            if bottom < 0 or (height > 0 and top > height):
                removed.add((page_index, line_index))
    return removed
def _repeated_furniture(pages: list[dict[str, Any]]) -> set[tuple[int, int]]:
    """位置相同、文字相同（或数字归一化后高度相似）的跨页重复行。"""
    required = _required_pages(len(pages))
    groups: list[dict[str, Any]] = []
    for page_index, page in enumerate(pages):
        height = _height(page)
        for line_index, line in enumerate(page.get("lines") or []):
            text = str(line.get("text") or "")
            if not _in_band(line, height) or _looks_like_option(text):
                continue
            if _BARE_NUMBER.fullmatch(_compact(text)):
                continue
            for group in groups:
                if page_index in group["pages"]:
                    continue
                if (_same_position(group["line"], line)
                        and _same_text(str(group["line"]["text"]), text)):
                    group["pages"].add(page_index)
                    group["items"].append((page_index, line_index))
                    break
            else:
                groups.append({"line": line, "pages": {page_index},
                               "items": [(page_index, line_index)]})
    removed: set[tuple[int, int]] = set()
    for group in groups:
        if len(group["pages"]) >= required:
            removed.update(group["items"])
    return removed
def _numeric_page_numbers(pages: list[dict[str, Any]]) -> set[tuple[int, int]]:
    '页底纯数字页码：在带内 + 行高明显小于正文中位数。'
    small: list[tuple[int, int, dict[str, Any]]] = []
    for page_index, page in enumerate(pages):
        height = _height(page)
        lines = page.get("lines") or []
        candidates = [line for line in lines
                      if _in_bottom_band(line, height)
                      and _BARE_NUMBER.fullmatch(_compact(str(line.get("text") or "")))]
        if not candidates:
            continue
        candidate_ids = {id(line) for line in candidates}
        limit = _body_height_limit(lines, candidate_ids)
        if limit is None:
            continue
        for line_index, line in enumerate(lines):
            if id(line) in candidate_ids and _line_height(line) < limit:
                small.append((page_index, line_index, line))
    if not small:
        return set()
    if len(pages) == _MIN_CROSS_PAGES:
        groups: list[dict[str, Any]] = []
        for page_index, line_index, line in small:
            for group in groups:
                if page_index in group["pages"]:
                    continue
                if _same_position(group["line"], line):
                    group["pages"].add(page_index)
                    group["items"].append((page_index, line_index))
                    break
            else:
                groups.append({"line": line, "pages": {page_index},
                               "items": [(page_index, line_index)]})
        return {item for group in groups
                if len(group["pages"]) >= _MIN_CROSS_PAGES
                for item in group["items"]}
    return {(page_index, line_index) for page_index, line_index, _line in small}
def _bare_page_footer_lines(lines: list[dict[str, Any]],
                            page_height: float) -> list[dict[str, Any]]:
    '页底裸页码：纯数字、行顶贴底、行高明显小于本页正文行高中位数。'
    if page_height <= 0:
        return []
    zone = page_height * _BARE_PAGE_ZONE
    candidates = [line for line in lines
                  if line["top"] <= zone and _PDF_BARE_PAGE.match(line["text"])]
    if not candidates:
        return []
    skipped = {id(line) for line in candidates}
    body = [line for line in lines
            if id(line) not in skipped and _has_hanzi(line["text"])]
    if not body:
        body = [line for line in lines if id(line) not in skipped]
    heights = sorted(line["top"] - line["bottom"] for line in body)
    if not heights:
        return []
    middle = len(heights) // 2
    median = (heights[middle] if len(heights) % 2
              else (heights[middle - 1] + heights[middle]) / 2)
    limit = median * _BARE_PAGE_HEIGHT_RATIO
    lowest_body_top = min((float(line["top"]) for line in body), default=0.0)
    return [line for line in candidates
            if line["top"] <= lowest_body_top
            and line["top"] - line["bottom"] < limit]
def _required_pages(page_count: int) -> int:
    if page_count == _MIN_CROSS_PAGES:
        return _MIN_CROSS_PAGES
    return math.ceil(page_count * 2 / 3)
def _height(page: dict[str, Any]) -> float:
    try:
        return float(page.get("height") or 0)
    except (TypeError, ValueError):
        return 0.0
def _in_band(line: dict[str, Any], height: float) -> bool:
    if height <= 0:
        return False
    return (float(line.get("top") or 0) <= height * _BAND_RATIO
            or float(line.get("bottom") or 0) >= height * (1 - _BAND_RATIO))
def _in_bottom_band(line: dict[str, Any], height: float) -> bool:
    return height > 0 and float(line.get("top") or 0) <= height * _BAND_RATIO
def _same_position(first: dict[str, Any], second: dict[str, Any]) -> bool:
    return (abs(float(first.get("top") or 0) - float(second.get("top") or 0))
            < _POSITION_TOL_PT
            and abs(float(first.get("left") or 0) - float(second.get("left") or 0))
            < _COLUMN_TOL_PT
            and abs(float(first.get("right") or 0) - float(second.get("right") or 0))
            < _COLUMN_TOL_PT)
def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)
def _same_text(first: str, second: str) -> bool:
    """页码数字逐页变化不算文字不同：先归一化成 # 再比。"""
    left = _DIGITS.sub("#", _compact(first))
    right = _DIGITS.sub("#", _compact(second))
    if not left or not right:
        return False
    if left == right:
        return True
    return SequenceMatcher(None, left, right).ratio() >= _TEXT_SIMILARITY
def _looks_like_option(text: str) -> bool:
    return bool(_OPTION_START.match(text))
def _line_height(line: dict[str, Any]) -> float:
    return float(line.get("top") or 0) - float(line.get("bottom") or 0)
def _body_height_limit(lines: list[dict[str, Any]], skip: set[int]) -> float | None:
    """正文行高中位数 × 0.85；正文行按含汉字判定，排除纯数字候选。"""
    body = [line for line in lines
            if id(line) not in skip and _has_hanzi(str(line.get("text") or ""))]
    if not body:
        body = [line for line in lines if id(line) not in skip]
    heights = sorted(_line_height(line) for line in body)
    if not heights:
        return None
    middle = len(heights) // 2
    median = (heights[middle] if len(heights) % 2
              else (heights[middle - 1] + heights[middle]) / 2)
    return median * _NUMERIC_HEIGHT_RATIO
def _has_hanzi(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)
