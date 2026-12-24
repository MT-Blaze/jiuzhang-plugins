"""云端 AI OCR 配图裁切的包围框（方框/黑框）补全。

模型给的千分比 bbox 常常只框住框内图形（比如韦恩图的两个椭圆），四周的矩形
边框离墨迹还有一段空白，单靠留白/触墨外扩补不回来。这里沿裁片四边向外找
「几乎横跨整条裁片边、且与裁片之间基本空白」的直线，找到就把边扩到线外并
留几像素白边；找不到线的一边保持不动。只操作 PIL 灰度图，不依赖 numpy。
"""

from __future__ import annotations

# 搜索范围：占整图边长的比例，最少 24px。
FRAME_REACH_RATIO = 0.08
FRAME_REACH_MIN = 24
# 一条边至少 85% 是墨线才算框线；线与裁片之间墨迹不超过 3% 才算留白缝。
FRAME_LINE_COVERAGE = 0.85
FRAME_GAP_INK_MAX = 0.03
# 扩到框线外后额外留的白边像素。
FRAME_MARGIN = 4
# 最终裁片四边统一再多留的像素：模型/MinerU 的 bbox 常把下边缘或框线贴死，
# 裁完外扩后再在上下左右各多裁出一点，保证图形边缘不被吃掉。
OUTER_PAD = 10


def pad_outer(width: int, height: int, left: int, top: int, right: int, bottom: int,
              pad: int = OUTER_PAD) -> tuple[int, int, int, int]:
    """最终裁片四边各再外扩 pad 像素，钳在原图范围内。"""
    amount = max(0, int(pad))
    return (max(0, left - amount), max(0, top - amount),
            min(width, right + amount), min(height, bottom + amount))
# 框线厚度上限：占所跨边长的比例（最少 8px），排除实心色块和隔壁图。
FRAME_LINE_MAX_THICKNESS_RATIO = 0.03


def strip_has_ink(gray, box: tuple[int, int, int, int], threshold: int) -> bool:
    if box[2] <= box[0] or box[3] <= box[1]:
        return False
    low, _high = gray.crop(box).getextrema()
    return low < threshold


def _dark_fraction(gray, box: tuple[int, int, int, int], threshold: int) -> float:
    if box[2] <= box[0] or box[3] <= box[1]:
        return 0.0
    data = gray.crop(box).tobytes()
    if not data:
        return 0.0
    dark = sum(1 for value in data if value < threshold)
    return dark / float(len(data))


def _line_extent(gray, threshold: int, lo: int, hi: int, span_lo: int, span_hi: int,
                 horizontal: bool) -> tuple[int, int] | None:
    """沿某个方向把一条横线/竖线的厚度量完；太厚（实心色块/邻图）不当框线。"""
    if horizontal:
        def is_line(pos: int) -> bool:
            return (_dark_fraction(gray, (span_lo, pos, span_hi, pos + 1), threshold)
                    >= FRAME_LINE_COVERAGE)
    else:
        def is_line(pos: int) -> bool:
            return (_dark_fraction(gray, (pos, span_lo, pos + 1, span_hi), threshold)
                    >= FRAME_LINE_COVERAGE)

    if not is_line(lo):
        return None
    start = end = lo
    while start > 0 and is_line(start - 1):
        start -= 1
    while end + 1 < hi and is_line(end + 1):
        end += 1
    length = span_hi - span_lo
    max_thickness = max(8, int(round(length * FRAME_LINE_MAX_THICKNESS_RATIO)))
    if end - start + 1 > max_thickness:
        return None
    return start, end


def expand_to_frame(gray, threshold: int, width: int, height: int,
                    left: int, top: int, right: int, bottom: int) -> tuple[int, int, int, int]:
    """把裁片四边扩到紧邻的包围框线外（找不到线的那一边保持不动）。

    四条边都以「进框前的裁片范围」为基准独立判定：包围框线横跨整条裁片边
    （覆盖 ≥85% 为墨线，且厚度不超过边长的 3%，排除实心色块和隔壁图），
    线与裁片之间基本空白（墨迹 ≤3%，容忍已含在裁片里的垂直边框穿过留白缝）。
    扩到线外后再留 FRAME_MARGIN 像素白边。
    """
    base_left, base_top, base_right, base_bottom = left, top, right, bottom
    reach_x = max(FRAME_REACH_MIN, int(round(width * FRAME_REACH_RATIO)))
    reach_y = max(FRAME_REACH_MIN, int(round(height * FRAME_REACH_RATIO)))

    def gap_blank(box: tuple[int, int, int, int]) -> bool:
        return _dark_fraction(gray, box, threshold) <= FRAME_GAP_INK_MAX

    # 上边：从裁片上沿往上一行行找横线
    limit = max(0, base_top - reach_y)
    for row in range(base_top - 1, limit - 1, -1):
        if (_dark_fraction(gray, (base_left, row, base_right, row + 1), threshold)
                >= FRAME_LINE_COVERAGE
                and gap_blank((base_left, row + 1, base_right, base_top))):
            extent = _line_extent(gray, threshold, row, height, base_left, base_right, True)
            if extent is None:
                continue
            new_top = extent[0]
            margin = 0
            while (new_top > 0 and margin < FRAME_MARGIN
                   and not strip_has_ink(gray, (base_left, new_top - 1, base_right, new_top),
                                         threshold)):
                new_top -= 1
                margin += 1
            if new_top < top:
                top = new_top
            break

    # 下边：从裁片下沿往下一行行找横线
    limit = min(height - 1, base_bottom - 1 + reach_y)
    for row in range(base_bottom, limit + 1):
        if (_dark_fraction(gray, (base_left, row, base_right, row + 1), threshold)
                >= FRAME_LINE_COVERAGE
                and gap_blank((base_left, base_bottom, base_right, row))):
            extent = _line_extent(gray, threshold, row, height, base_left, base_right, True)
            if extent is None:
                continue
            new_bottom = extent[1] + 1
            margin = 0
            while (new_bottom < height and margin < FRAME_MARGIN
                   and not strip_has_ink(gray, (base_left, new_bottom, base_right,
                                                 new_bottom + 1), threshold)):
                new_bottom += 1
                margin += 1
            if new_bottom > bottom:
                bottom = new_bottom
            break

    # 左边：从裁片左沿往左一列列找竖线
    limit = max(0, base_left - reach_x)
    for col in range(base_left - 1, limit - 1, -1):
        if (_dark_fraction(gray, (col, base_top, col + 1, base_bottom), threshold)
                >= FRAME_LINE_COVERAGE
                and gap_blank((col + 1, base_top, base_left, base_bottom))):
            extent = _line_extent(gray, threshold, col, width, base_top, base_bottom, False)
            if extent is None:
                continue
            new_left = extent[0]
            margin = 0
            while (new_left > 0 and margin < FRAME_MARGIN
                   and not strip_has_ink(gray, (new_left - 1, base_top, new_left,
                                                 base_bottom), threshold)):
                new_left -= 1
                margin += 1
            if new_left < left:
                left = new_left
            break

    # 右边：从裁片右沿往右一列列找竖线
    limit = min(width - 1, base_right + reach_x)
    for col in range(base_right, limit + 1):
        if (_dark_fraction(gray, (col, base_top, col + 1, base_bottom), threshold)
                >= FRAME_LINE_COVERAGE
                and gap_blank((base_right, base_top, col, base_bottom))):
            extent = _line_extent(gray, threshold, col, width, base_top, base_bottom, False)
            if extent is None:
                continue
            new_right = extent[1] + 1
            margin = 0
            while (new_right < width and margin < FRAME_MARGIN
                   and not strip_has_ink(gray, (new_right, base_top, new_right + 1,
                                                 base_bottom), threshold)):
                new_right += 1
                margin += 1
            if new_right > right:
                right = new_right
            break

    return left, top, right, bottom
