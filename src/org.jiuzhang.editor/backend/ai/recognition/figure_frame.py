'云端 AI OCR 配图裁切的包围框（方框/黑框）补全。'
from __future__ import annotations
FRAME_REACH_RATIO = 0.08
FRAME_REACH_MIN = 24
FRAME_LINE_COVERAGE = 0.85
FRAME_GAP_INK_MAX = 0.03
FRAME_MARGIN = 4
OUTER_PAD = 10
def pad_outer(width: int, height: int, left: int, top: int, right: int, bottom: int,
              pad: int = OUTER_PAD) -> tuple[int, int, int, int]:
    """最终裁片四边各再外扩 pad 像素，钳在原图范围内。"""
    amount = max(0, int(pad))
    return (max(0, left - amount), max(0, top - amount),
            min(width, right + amount), min(height, bottom + amount))
FRAME_LINE_MAX_THICKNESS_RATIO = 0.03
def strip_has_ink(gray, box: tuple[int, int, int, int], threshold: int) -> bool:
    if box[2] <= box[0] or box[3] <= box[1]:
        return False
    low, _high = gray.crop(box).getextrema()
    return low < threshold
def _dark_fraction(gray, box: tuple[int, int, int, int], threshold: int) -> float:
    '裁片里暗像素占比：用 PIL histogram（C 层统计）代替逐字节 Python 循环。'
    if box[2] <= box[0] or box[3] <= box[1]:
        return 0.0
    hist = gray.crop(box).histogram()
    total = sum(hist)
    if total <= 0:
        return 0.0
    cut = max(0, min(int(threshold), 256))
    return sum(hist[:cut]) / float(total)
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
    '把裁片四边扩到紧邻的包围框线外（找不到线的那一边保持不动）。'
    base_left, base_top, base_right, base_bottom = left, top, right, bottom
    reach_x = max(FRAME_REACH_MIN, int(round(width * FRAME_REACH_RATIO)))
    reach_y = max(FRAME_REACH_MIN, int(round(height * FRAME_REACH_RATIO)))
    def gap_blank(box: tuple[int, int, int, int]) -> bool:
        return _dark_fraction(gray, box, threshold) <= FRAME_GAP_INK_MAX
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
