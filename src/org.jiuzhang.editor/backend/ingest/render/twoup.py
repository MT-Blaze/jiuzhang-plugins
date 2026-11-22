"""2-up 拼版卷的分栏判定与切块（#2UP-CUT）。

一页并排印两栏（左右各半页）时，全页宽画框会让题号链跨栏串联、纵向带互相
重叠，同一张行内公式位图落进多个题块。这里先用纯几何判出栏缝，再把行清单
按栏缝分成左右两组，每组各自交回 ``regions._question_regions`` 走单栏老路。

可整块下架：把 ``ENABLE_TWO_UP`` 置 False（或删本文件并还原 regions.py 顶部
一处接线），非 2-up 路径逐字回到旧行为。
"""

from __future__ import annotations

from typing import Any

# 一处开关：False 即整体回退旧的全页宽切块。
ENABLE_TWO_UP = True

# 少于此行数不判（选项碎片页、空白页无从谈双峰）。I3 实测最少 60 行。
_MIN_LINES = 20
# 栏缝候选窗口：页宽的 30%–70%；真栏缝必落在页中央附近。
_WINDOW_LO = 0.30
_WINDOW_HI = 0.70
# 判出的栏缝中心须落在此带内，否则宁可不判（防把偏侧空白当栏缝）。
_SPLIT_LO = 0.35
_SPLIT_HI = 0.65
# 低覆盖条带至少这么宽（点）才算栏缝。I3 实测核心缝 ≈22–44pt。
_MIN_GUTTER_PT = 24.0
# 每侧至少这么宽的行（≥0.28 页宽）各 ≥3 条：排除答案页的短行双栏假象。
_WIDE_RATIO = 0.28
_MIN_WIDE_PER_SIDE = 3
# 每侧行数至少占全页此比例：排除一侧只有零星几行的伪双峰。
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
    """行清单 x 中心双峰＋明确栏缝 → 返回栏缝中心横坐标（点）；否则 None。

    单栏卷（含横版单栏）正文长行铺满页中央，覆盖数高，判不出低覆盖栏缝；
    答案页虽可能左右两簇短行，但宽行不足，同样不判。
    """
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
    """按栏缝中心把行分成左、右两组，各自保持原阅读顺序。

    跨缝的整宽行（罕见的全宽标题）按 x 中心归侧；I3/I2 实测无跨缝行。
    """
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
    """左右两栏各自独立切块，左栏先右栏后；题号保持卷面真实题号。

    每栏交回 ``_question_regions``：栏内行只占半页，x 中心单峰，判定自然
    返回 None 而走单栏老路——box_x/box_w、题号链、纵向带、末题限额都按本栏
    行与本栏页脚算，邻栏文字不再混入题干。

    拼版左半是奇数页、右半是偶数页：只有左栏可能承卷首作答说明，故首页
    大节门槛只给左栏；右栏恒按续页（first_page=False），否则右栏首个大节
    标题会把栏首那道题（如题 8）滤掉。
    """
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