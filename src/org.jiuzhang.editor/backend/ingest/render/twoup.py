'2-up 拼版卷的分栏判定与切块（#2UP-CUT）。'
from __future__ import annotations
from typing import Any
ENABLE_TWO_UP = True
_MIN_LINES = 20
_WINDOW_LO = 0.30
_WINDOW_HI = 0.70
_SPLIT_LO = 0.35
_SPLIT_HI = 0.65
_MIN_GUTTER_PT = 24.0
_WIDE_RATIO = 0.28
_MIN_WIDE_PER_SIDE = 3
_MIN_SIDE_RATIO = 0.20
def _coverage_segments(lines: list[dict[str, Any]],
                       page_width: float) -> list[tuple[float, float, int]]:
    """中央窗口切成连续小段 (lo, hi, 覆盖数)；覆盖数是段内恒定的行重叠数。"""
    lo = _WINDOW_LO * page_width
    hi = _WINDOW_HI * page_width
    events: dict[float, int] = {}
    for line in lines:
        events[line["left"]] = events.get(line["left"], 0) + 1
        events[line["right"]] = events.get(line["right"], 0) - 1
    segments: list[tuple[float, float, int]] = []
    depth = 0
    last: float | None = None
    for x in sorted(events):
        if last is not None and x > last:
            a, b = max(last, lo), min(x, hi)
            if b > a:
                segments.append((a, b, depth))
        depth += events[x]
        last = x
    return segments
def _widest_run(segments: list[tuple[float, float, int]],
                accept) -> tuple[float, float, float]:
    """满足 accept(覆盖数) 的最宽连续条带 (lo, hi, 宽)。"""
    best = (0.0, 0.0, 0.0)
    start: float | None = None
    end = 0.0
    for a, b, depth in segments:
        if accept(depth):
            if start is None:
                start = a
            end = b
        else:
            if start is not None and end - start > best[2]:
                best = (start, end, end - start)
            start = None
    if start is not None and end - start > best[2]:
        best = (start, end, end - start)
    return best
def detect_two_up(lines: list[dict[str, Any]], page_width: float) -> float | None:
    '行清单 x 中心双峰＋明确栏缝 → 返回栏缝中心横坐标（点）；否则 None。'
    n = len(lines)
    if n < _MIN_LINES or page_width <= 0:
        return None
    segments = _coverage_segments(lines, page_width)
    if not segments:
        return None
    tol = max(2, int(0.08 * n))
    cmin = min(depth for _, _, depth in segments)
    if cmin > tol:
        return None
    _, _, gutter_w = _widest_run(segments, lambda d: d <= tol)
    if gutter_w < _MIN_GUTTER_PT:
        return None
    core_lo, core_hi, _ = _widest_run(segments, lambda d: d == cmin)
    split = (core_lo + core_hi) / 2
    if not (_SPLIT_LO * page_width <= split <= _SPLIT_HI * page_width):
        return None
    wide = _WIDE_RATIO * page_width
    left_n = right_n = left_wide = right_wide = 0
    for line in lines:
        center = (line["left"] + line["right"]) / 2
        is_wide = line["right"] - line["left"] >= wide
        if center < split:
            left_n += 1
            left_wide += is_wide
        else:
            right_n += 1
            right_wide += is_wide
    if left_n < _MIN_SIDE_RATIO * n or right_n < _MIN_SIDE_RATIO * n:
        return None
    if left_wide < _MIN_WIDE_PER_SIDE or right_wide < _MIN_WIDE_PER_SIDE:
        return None
    return split
def split_columns(lines: list[dict[str, Any]],
                  split: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    '按栏缝中心把行分成左、右两组，各自保持原阅读顺序。'
    left: list[dict[str, Any]] = []
    right: list[dict[str, Any]] = []
    for line in lines:
        if (line["left"] + line["right"]) / 2 < split:
            left.append(line)
        else:
            right.append(line)
    return left, right
def column_regions(lines: list[dict[str, Any]], split: float,
                   page_width: float, page_height: float,
                   pixel_width: int, pixel_height: int, *,
                   ink_rows: bytearray | None = None,
                   first_page: bool = False,
                   words: Any = None) -> list[dict[str, Any]]:
    '左右两栏各自独立切块，左栏先右栏后；题号保持卷面真实题号。'
    from . import regions
    left, right = split_columns(lines, split)
    out: list[dict[str, Any]] = []
    for column, is_left in ((left, True), (right, False)):
        if not column:
            continue
        out.extend(regions._question_regions(
            column, page_width, page_height, pixel_width, pixel_height,
            ink_rows=ink_rows, first_page=first_page and is_left, words=words))
    return out
