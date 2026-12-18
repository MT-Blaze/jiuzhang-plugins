"""原卷页扫描规范化：把 2-up 拼版/躺倒的扫描页修成逐页正向原卷图。

只处理两类可机械判定的版面，判不准一律不动（保持现有渲染逐字节不变）：

- **方向**：正文行横向投影强于纵向（行间留白形成明显峰谷）时判出文字行方向；
  再用「行首左缘对齐、行尾参差」判 0° / 180° 与 90° / 270° 两向。
- **2-up 拼版**：正向画布为横向（左右两页）或纵向（上下两页）时，页中央附近
  若存在贯穿正文高度/宽度的低墨栏缝，且缝两侧都有正文，则沿栏缝拆成两页，
  阅读顺序先左后右（或先上后下），再裁掉白边与中缝。

输出不重采样（保留原像素分辨率），只做旋转、裁切与拆页；普通单页、空白页
原样交回原始 PNG 字节。依赖 Pillow 与 numpy（随 RapidOCR 随包分发），缺失时
直接放弃规范化，绝不让原卷页渲染失败。
"""

from __future__ import annotations

import io
from typing import Any

# 墨迹判定灰度阈值：扫描件底色偏灰也能压住，又能避开浅灰底纹。
_INK_LEVEL = 185
# 方向判定时把长边缩到此像素内，投影统计够用且不拖慢大页。
_ANALYSIS_MAX_SIDE = 1000
# 横向文字行投影方差须至少是纵向的这么多倍，才认为行方向可靠。
_MIN_AXIS_RATIO = 1.5
# 原页本来就正向（候选 0°/180°）时，只有倒置证据足够强才翻 180°，防止
# 图多字少的正常页被噪声判反；侧躺（90°/270°）必须二选一，门槛低得多。
_MIN_FLIP_GAP_RATIO = 0.02
_MIN_SWAP_GAP_RATIO = 0.004
# 栏缝中心范围（占页面宽/高比例）与栏缝最低墨量占比。
_GUTTER_CENTER_LO = 0.35
_GUTTER_CENTER_HI = 0.65
_GUTTER_INK_MAX = 0.012
_MIN_GUTTER_RATIO = 0.012
_MIN_GUTTER_PX = 12
# 左右 2-up 画布长宽比：至少 1.15 才考虑拆页，避免把普通竖页误拆。
_SPREAD_MIN_RATIO = 1.15
# 上下叠两页的竖版画布需明显高于 A4（单页 A4 高宽比 1.414），否则与普通竖页
# 中部自然留白无法区分——宁可不拆，也不把普通竖页拦腰截断。
_STACKED_MIN_RATIO = 2.2
# 拆页后每一侧正文至少占原页宽/高的比例与最小像素，排除零星墨点。
_MIN_SIDE_SPAN_RATIO = 0.15
_MIN_SIDE_PIXELS = 40
# 裁白边时四周至少保留的像素与比例。
_PAD_RATIO = 0.012
_MIN_PAD_PX = 8
# 计算正文包围盒时忽略外侧扫描边缘噪声的带宽（比例）。
_EDGE_IGNORE_RATIO = 0.004
# 行带判定：行墨量超过宽度的比例；行带最小高度。
_ROW_ACTIVE_RATIO = 0.004
_MIN_BAND_PX = 3
# 单行左右边界：行内列墨量至少占行高的比例。
_COL_ACTIVE_RATIO = 0.05


def normalize_png(data: bytes) -> list[dict[str, Any]]:
    """一页原始 PNG → 规范化后的页面清单（至少 1 页）。

    返回项：``{"png": bytes, "width": int, "height": int, "changed": bool}``。
    普通单页原样返回（``changed=False``，png 为原字节）；被旋转/拆分/裁边的
    页面逐页返回（``changed=True``）。
    """
    if not data:
        return [{"png": data, "width": 0, "height": 0, "changed": False}]
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001 - 缺 Pillow 就保持旧行为
        return [{"png": data, "width": 0, "height": 0, "changed": False}]
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        image = image.convert("RGB")
    except Exception:  # noqa: BLE001 - 解不开就原样交回
        return [{"png": data, "width": 0, "height": 0, "changed": False}]
    width, height = image.size
    try:
        outputs = normalize_image(image)
    except Exception:  # noqa: BLE001 - 规范化出错绝不影响原卷出图
        return [{"png": data, "width": width, "height": height, "changed": False}]
    if not outputs:
        return [{"png": data, "width": width, "height": height, "changed": False}]
    return [_encode_piece(piece) for piece in outputs]


def normalize_image(image: Any) -> list[Any] | None:
    """PIL 图像 → 规范化后的单页图像清单；无需改动时返回 None。

    拆页/旋转/裁边只由本函数决定；返回 None 表示调用方应保留原图与原字节。
    """
    import numpy as np

    rgb_array = np.asarray(image)
    if rgb_array.ndim != 3 or rgb_array.shape[2] < 3:
        return None
    gray = _gray_array(rgb_array)
    rotation = _detect_rotation(gray)
    upright = image.rotate(90 * rotation, expand=True) if rotation else image
    up_gray = _gray_array(np.asarray(upright))
    split = _detect_split(up_gray)
    if split is None:
        if not rotation:
            return None
        pieces = [_trim_image(upright, ignore_edges=(True, True, True, True))]
        return [piece for piece in pieces if piece is not None]
    axis, at = split
    width, height = upright.size
    if axis == "x":
        boxes = [
            (0, 0, at, height, (True, False, True, True)),
            (at, 0, width, height, (False, True, True, True)),
        ]
    else:
        boxes = [
            (0, 0, width, at, (True, True, False, True)),
            (0, at, width, height, (True, True, True, False)),
        ]
    pieces: list[Any] = []
    for left, top, right, bottom, outer in boxes:
        piece = upright.crop((left, top, right, bottom))
        trimmed = _trim_image(piece, ignore_edges=outer)
        pieces.append(trimmed if trimmed is not None else piece)
    # 若拆出的某一页只剩白纸，退回不拆，避免丢失原卷内容。
    if any(_is_blank_piece(piece) for piece in pieces):
        if rotation:
            return [_trim_image(upright, ignore_edges=(True, True, True, True))]
        return None
    return pieces


def _gray_array(rgb: Any) -> Any:
    """RGB 数组 → 灰度 uint8（BT.601 近似，纯 numpy 不依赖 Pillow 色彩路径）。"""
    import numpy as np

    if rgb.ndim == 2:
        return rgb.astype(np.uint8, copy=False)
    if rgb.shape[2] >= 3:
        red = rgb[:, :, 0].astype(np.float32)
        green = rgb[:, :, 1].astype(np.float32)
        blue = rgb[:, :, 2].astype(np.float32)
        return np.clip(0.299 * red + 0.587 * green + 0.114 * blue, 0, 255).astype(np.uint8)
    return rgb[:, :, 0].astype(np.uint8, copy=False)


def _analysis_gray(gray: Any) -> Any:
    """把灰度图缩到分析尺寸（最长边 ≤ _ANALYSIS_MAX_SIDE）。"""
    height, width = gray.shape[:2]
    longest = max(height, width)
    if longest <= _ANALYSIS_MAX_SIDE:
        return gray
    ratio = _ANALYSIS_MAX_SIDE / float(longest)
    new_w = max(1, int(round(width * ratio)))
    new_h = max(1, int(round(height * ratio)))
    import numpy as np

    ys = np.clip((np.arange(new_h) * height / float(new_h)).astype(int), 0, height - 1)
    xs = np.clip((np.arange(new_w) * width / float(new_w)).astype(int), 0, width - 1)
    return gray[ys[:, None], xs[None, :]]


def _detect_rotation(full_gray: Any) -> int:
    """判断逆时针需要转几个 90° 才能让正文行横平、字朝上（0/1/2/3）。"""
    import numpy as np

    small = _analysis_gray(full_gray)
    ink = small < _INK_LEVEL
    if ink.size == 0 or float(ink.mean()) < 0.001:
        return 0
    ratios: list[float] = []
    for k in range(4):
        rotated = np.rot90(ink, k)
        row_mean = rotated.mean(axis=1)
        col_mean = rotated.mean(axis=0)
        row_var = float(row_mean.var())
        col_var = float(col_mean.var())
        ratios.append(row_var / (col_var + 1e-12))
    best = int(np.argmax(ratios))
    if ratios[best] < _MIN_AXIS_RATIO:
        return 0
    candidates = [best, (best + 2) % 4]
    scores = {}
    for k in candidates:
        rotated = np.rot90(small, k)
        scores[k] = _orientation_score(rotated)
    longest = float(max(small.shape))
    if 0 in candidates:
        # 原页本来就是正向：只有 180° 证据明显更强才翻；否则保持不动。
        if scores[2] > scores[0] + _MIN_FLIP_GAP_RATIO * longest:
            return 2
        return 0
    first, second = candidates
    if abs(scores[first] - scores[second]) < _MIN_SWAP_GAP_RATIO * longest:
        return 1 if 1 in candidates else first
    return first if scores[first] >= scores[second] else second


def _orientation_score(gray: Any) -> float:
    """文字正向得分：行首左缘比行尾更齐则得正分，倒置为负分。"""
    split = _detect_split(gray)
    if split is not None:
        axis, at = split
        if axis == "x":
            left = gray[:, :at]
            right = gray[:, at:]
            scores = [_alignment_score(left), _alignment_score(right)]
        else:
            top = gray[:at, :]
            bottom = gray[at:, :]
            scores = [_alignment_score(top), _alignment_score(bottom)]
        valid = [score for score in scores if score is not None]
        if valid:
            return float(sum(valid))
    score = _alignment_score(gray)
    return float(score or 0.0)


def _alignment_score(gray: Any) -> float | None:
    """行带左右边沿离散度之差；左缘更齐（MAD 更小）为正。"""
    import numpy as np

    ink = gray < _INK_LEVEL
    height, width = ink.shape[:2]
    if height < 8 or width < 8:
        return None
    row_counts = ink.sum(axis=1)
    active = row_counts > max(1, int(_ROW_ACTIVE_RATIO * width))
    bands: list[tuple[int, int]] = []
    start: int | None = None
    for y, is_active in enumerate(active):
        if is_active and start is None:
            start = y
        elif not is_active and start is not None:
            if y - start >= _MIN_BAND_PX:
                bands.append((start, y))
            start = None
    if start is not None and height - start >= _MIN_BAND_PX:
        bands.append((start, height))
    lefts: list[float] = []
    rights: list[float] = []
    for y0, y1 in bands:
        band = ink[y0:y1]
        col_counts = band.sum(axis=0)
        threshold = max(1, int(_COL_ACTIVE_RATIO * (y1 - y0)))
        xs = np.where(col_counts >= threshold)[0]
        if len(xs) < 2:
            continue
        lefts.append(float(xs[0]))
        rights.append(float(xs[-1]))
    if len(lefts) < 3:
        return None
    left_arr = np.asarray(lefts)
    right_arr = np.asarray(rights)
    left_mad = float(np.median(np.abs(left_arr - np.median(left_arr))))
    right_mad = float(np.median(np.abs(right_arr - np.median(right_arr))))
    return right_mad - left_mad


def _detect_split(gray: Any) -> tuple[str, int] | None:
    """判 2-up 拼版并返回 (拆轴, 拆分坐标)。"""
    import numpy as np

    height, width = gray.shape[:2]
    if height < 120 or width < 120:
        return None
    ink = gray < _INK_LEVEL
    if float(ink.mean()) < 0.002:
        return None
    bbox = _content_bbox(ink, (True, True, True, True), row_ratio=0.0, col_ratio=0.0)
    if bbox is None:
        return None
    x0, y0, x1, y1 = bbox
    if width >= height * _SPREAD_MIN_RATIO:
        run = _find_gutter_band(ink[y0:y1, :], axis="x")
        if run is not None:
            start, end = run
            if _side_has_content(ink[:, :start], "x") and _side_has_content(ink[:, end:], "x"):
                return "x", int(round((start + end) / 2.0))
    if height >= width * _STACKED_MIN_RATIO:
        run = _find_gutter_band(ink[:, x0:x1], axis="y")
        if run is not None:
            start, end = run
            if _side_has_content(ink[:start, :], "y") and _side_has_content(ink[end:, :], "y"):
                return "y", int(round((start + end) / 2.0))
    return None


def _find_gutter_band(ink: Any, axis: str) -> tuple[int, int] | None:
    """在中央窗口找贯穿正文的低墨带，返回 (起点, 终点)。"""
    import numpy as np

    if axis == "x":
        # ink: 已截到正文高度，求每列墨量占正文高度的比例
        span = max(1, ink.shape[0])
        profile = ink.sum(axis=0) / float(span)
        total = ink.shape[1]
    else:
        span = max(1, ink.shape[1])
        profile = ink.sum(axis=1) / float(span)
        total = ink.shape[0]
    low = profile < _GUTTER_INK_MAX
    best: tuple[int, int, float] | None = None
    position = 0
    while position < total:
        if not low[position]:
            position += 1
            continue
        run_start = position
        while position < total and low[position]:
            position += 1
        run_end = position
        run_width = run_end - run_start
        center = (run_start + run_end) / 2.0
        if (run_width >= max(_MIN_GUTTER_PX, int(total * _MIN_GUTTER_RATIO))
                and total * _GUTTER_CENTER_LO <= center <= total * _GUTTER_CENTER_HI):
            distance = abs(center - total / 2.0)
            if best is None or run_width > best[1] - best[0] or (
                    run_width == best[1] - best[0] and distance < best[2]):
                best = (run_start, run_end, distance)
    if best is None:
        return None
    return best[0], best[1]


def _side_has_content(ink: Any, axis: str) -> bool:
    """缝的一侧是否真有成片正文（而不是零星墨点）。"""
    import numpy as np

    height, width = ink.shape[:2]
    if ink.size == 0 or float(ink.mean()) < 0.001:
        return False
    bbox = _content_bbox(ink, (True, True, True, True), row_ratio=0.005, col_ratio=0.005)
    if bbox is None:
        return False
    x0, y0, x1, y1 = bbox
    span = (x1 - x0) if axis == "x" else (y1 - y0)
    total = width if axis == "x" else height
    return span >= max(_MIN_SIDE_PIXELS, int(total * _MIN_SIDE_SPAN_RATIO))


def _content_bbox(ink: Any, outer: tuple[bool, bool, bool, bool], *,
                  row_ratio: float = 0.005, col_ratio: float = 0.005) -> tuple[int, int, int, int] | None:
    """正文包围盒 (x0, y0, x1, y1)；outer=(左, 右, 上, 下) 指明哪几边忽略扫描边噪。"""
    import numpy as np

    height, width = ink.shape[:2]
    if height == 0 or width == 0:
        return None
    work = ink.copy()
    left_ignore, right_ignore, top_ignore, bottom_ignore = outer
    band_y = max(2, int(round(_EDGE_IGNORE_RATIO * height)))
    band_x = max(2, int(round(_EDGE_IGNORE_RATIO * width)))
    if top_ignore:
        work[:band_y, :] = False
    if bottom_ignore:
        work[max(0, height - band_y):, :] = False
    if left_ignore:
        work[:, :band_x] = False
    if right_ignore:
        work[:, max(0, width - band_x):] = False
    row_counts = work.sum(axis=1)
    col_counts = work.sum(axis=0)
    row_threshold = max(1, int(round(row_ratio * width))) if row_ratio > 0 else 1
    col_threshold = max(1, int(round(col_ratio * height))) if col_ratio > 0 else 1
    ys = np.where(row_counts >= row_threshold)[0]
    xs = np.where(col_counts >= col_threshold)[0]
    if not len(xs) or not len(ys):
        return None
    return int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1


def _trim_image(image: Any, *, ignore_edges: tuple[bool, bool, bool, bool]) -> Any | None:
    """裁掉四周白边，保留少量均匀白边；裁空了返回 None。"""
    import numpy as np

    width, height = image.size
    if width < 16 or height < 16:
        return None
    gray = _gray_array(np.asarray(image))
    ink = gray < _INK_LEVEL
    bbox = _content_bbox(ink, ignore_edges)
    if bbox is None:
        return None
    x0, y0, x1, y1 = bbox
    content_w = x1 - x0
    content_h = y1 - y0
    pad = max(_MIN_PAD_PX, int(round(_PAD_RATIO * max(content_w, content_h))))
    left = max(0, x0 - pad)
    top = max(0, y0 - pad)
    right = min(width, x1 + pad)
    bottom = min(height, y1 + pad)
    if right - left < 16 or bottom - top < 16:
        return None
    return image.crop((left, top, right, bottom))


def _is_blank_piece(piece: Any) -> bool:
    """拆出来的页面是否几乎空白（无正文）。"""
    import numpy as np

    gray = _gray_array(np.asarray(piece))
    ink = gray < _INK_LEVEL
    if ink.size == 0:
        return True
    if float(ink.mean()) < 0.0005:
        return True
    bbox = _content_bbox(ink, (True, True, True, True), row_ratio=0.005, col_ratio=0.005)
    return bbox is None


def _encode_piece(image: Any) -> dict[str, Any]:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return {"png": buffer.getvalue(), "width": int(image.width),
            "height": int(image.height), "changed": True}
