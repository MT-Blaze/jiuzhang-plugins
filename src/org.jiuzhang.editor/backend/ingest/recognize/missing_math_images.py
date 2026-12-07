"""缺字公式图检测与回填：数学字体没有 Unicode 映射时，按缺字坐标补公式图。

文字层只丢公式字形（变量、分数线、上下标），普通字仍在：这些缺字框就是
最可靠的公式坐标。两类候选：

- 同一行连续缺字框：单变量/短串，按行内缝位回填；
- 上下堆叠的分数簇：分子/分母行同 x 区间、纵向相邻，整簇裁图整簇回填。

输出与 ``inline_formula_images`` 同构：``bbox``/``page_box``/``origin``/
``line_text``/``text=""``/``latex=""``；分数簇额外带 ``fraction_lines``
元数据供整簇替换。置信不足一律交 None，不猜。

可整块下架：删除本文件，并还原 ``formula.discover_spans`` 一处合并与
``regions._pdf_text_lines`` 的 ``missing_boxes`` 记录即可。
"""

from __future__ import annotations

import re
from typing import Any

from ..render import pdf as pdf_render
from .inline_formula_images import (
    CROP_DPI, DUPLICATE_OVERLAP, sort_spans,
)

# 选项标号行不当分数分子/分母：整行裁图再替换会把选项吃进公式。
OPTION_HEAD_RE = re.compile(r"^\s*[A-DＡ-Ｄ]\s*[.．、)）]")

# 同一行缺字框合并间隙：字距远小于它，跨符号的缺口远大于它。
RUN_GAP_PT = 6.0
# 分数分子/分母行的纵向间隙与横向重叠：只认真正上下贴着的两行。
FRACTION_MAX_GAP_PT = 8.0
FRACTION_OVERLAP = 0.5
FRACTION_MAX_HEIGHT_PT = 48.0
# 超过这个宽度的行按「整行正文」处理：与窄缺字行配对时只取窄行范围，
# 免得把整句正文裁进公式图。
FULL_LINE_PT = 50.0
MIN_SPAN_PX = 8.0
MAX_SPANS = 32


def _unique_boxes(boxes: list[Any]) -> list[tuple[float, float, float, float]]:
    """同一缺字字形常被 PDFium 重复枚举；按坐标去重，保留第一次。"""
    seen: set[tuple[float, float, float, float]] = set()
    unique: list[tuple[float, float, float, float]] = []
    for box in boxes or []:
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        key = tuple(round(float(value), 2) for value in box)
        if key in seen:
            continue
        seen.add(key)
        unique.append((float(box[0]), float(box[1]), float(box[2]), float(box[3])))
    return unique


def merge_runs(boxes: list[tuple[float, float, float, float]],
               gap: float = RUN_GAP_PT) -> list[tuple[float, float, float, float]]:
    """同一行的缺字框按 x 合并：间隙 ≤ gap 且纵向相交才算连续。"""
    runs: list[list[float]] = []
    for left, bottom, right, top in sorted(boxes, key=lambda box: box[0]):
        if runs:
            current = runs[-1]
            vertical = min(current[3], top) - max(current[1], bottom)
            if left - current[2] <= gap and vertical > 0:
                current[0] = min(current[0], left)
                current[1] = min(current[1], bottom)
                current[2] = max(current[2], right)
                current[3] = max(current[3], top)
                continue
        runs.append([left, bottom, right, top])
    return [(run[0], run[1], run[2], run[3]) for run in runs]


def _line_target(line: dict[str, Any], x0: float, x1: float) -> dict[str, Any] | None:
    """行内落在簇 x 范围内的文字片段（读到字符框序号），取不到交 None。"""
    text = str(line.get("text") or "")
    boxes = line.get("char_boxes") or []
    if not text or not boxes:
        return None
    selected = [(start, end) for start, end, left, right in boxes
                if right > x0 and left < x1]
    if not selected:
        return None
    start = min(item[0] for item in selected)
    end = max(item[1] for item in selected)
    target = text[start:end]
    if not target.strip():
        return None
    return {"text": text, "target": target, "start": start, "end": end}


def fraction_pairs(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """相邻两行 → 分数簇候选（同 x 区间、纵向贴着、至少一行有缺字）。"""
    pairs: list[dict[str, Any]] = []
    for upper, lower in zip(lines, lines[1:]):
        if any(OPTION_HEAD_RE.match(str(line.get("text") or ""))
               for line in (upper, lower)):
            continue
        upper_w = float(upper.get("right") or 0) - float(upper.get("left") or 0)
        lower_w = float(lower.get("right") or 0) - float(lower.get("left") or 0)
        if upper_w <= 0 or lower_w <= 0:
            continue
        gap = float(upper.get("bottom") or 0) - float(lower.get("top") or 0)
        if gap < -1.0 or gap > FRACTION_MAX_GAP_PT:
            continue
        overlap = (min(float(upper["right"]), float(lower["right"]))
                   - max(float(upper["left"]), float(lower["left"])))
        if overlap <= 0 or overlap < FRACTION_OVERLAP * min(upper_w, lower_w):
            continue
        upper_missing = upper.get("missing_boxes") or []
        lower_missing = lower.get("missing_boxes") or []
        if not upper_missing and not lower_missing:
            continue
        if upper_w > FULL_LINE_PT and lower_w > FULL_LINE_PT:
            continue
        if upper_w > FULL_LINE_PT:
            x0, x1 = float(lower["left"]), float(lower["right"])
        elif lower_w > FULL_LINE_PT:
            x0, x1 = float(upper["left"]), float(upper["right"])
        else:
            x0 = min(float(upper["left"]), float(lower["left"]))
            x1 = max(float(upper["right"]), float(lower["right"]))
        boxes = list(upper_missing) + list(lower_missing)
        if not any(box[0] < x1 and box[2] > x0 for box in boxes):
            continue
        y0 = min(float(upper["bottom"]), float(lower["bottom"]))
        y1 = max(float(upper["top"]), float(lower["top"]))
        if y1 - y0 > FRACTION_MAX_HEIGHT_PT:
            continue
        pairs.append({"x0": x0, "x1": x1, "y0": y0, "y1": y1,
                      "lines": [upper, lower], "boxes": boxes})
    return pairs


def _covered(box: tuple[float, float, float, float],
             pairs: list[dict[str, Any]]) -> bool:
    cx = (box[0] + box[2]) / 2
    cy = (box[1] + box[3]) / 2
    return any(pair["x0"] <= cx <= pair["x1"] and pair["y0"] <= cy <= pair["y1"]
               for pair in pairs)


def detect(page: Any, region: dict[str, Any], page_width: float, page_height: float,
           pixel_width: float, pixel_height: float,
           existing_spans: list[dict[str, Any]] | None = None,
           want_line_text: bool = False) -> list[dict[str, Any]]:
    """一页 PDFium 页面 → 缺字公式图 span；单测与直调用，产品路径不经过这里。"""
    from ..render.regions import _pdf_text_lines

    if page_width <= 0 or page_height <= 0 or pixel_width <= 0 or pixel_height <= 0:
        return []
    return spans_from_lines(_pdf_text_lines(page, want_boxes=True), region,
                            page_width, page_height, pixel_width, pixel_height,
                            existing_spans, want_line_text)


def spans_from_lines(lines: list[dict[str, Any]], region: dict[str, Any],
                     page_width: float, page_height: float,
                     pixel_width: float, pixel_height: float,
                     existing_spans: list[dict[str, Any]] | None = None,
                     want_line_text: bool = False) -> list[dict[str, Any]]:
    """一页文字行（含缺字框）→ 落进指定题块的缺字公式图 span。"""
    if page_width <= 0 or page_height <= 0 or pixel_width <= 0 or pixel_height <= 0:
        return []
    if not lines or not any(str(line.get("text") or "") for line in lines):
        return []
    scale_x = page_width / pixel_width
    scale_y = page_height / pixel_height
    origin_x = float(region.get("x") or 0) * scale_x
    origin_y = float(region.get("y") or 0) * scale_y
    region_w = float(region.get("w") or 0) * scale_x
    region_h = float(region.get("h") or 0) * scale_y
    factor = CROP_DPI / 72.0

    def inside(left: float, bottom: float, right: float, top: float) -> bool:
        cx, cy = (left + right) / 2, (bottom + top) / 2
        return (0 <= cx - origin_x <= region_w
                and 0 <= (page_height - cy) - origin_y <= region_h)

    def span_of(left: float, bottom: float, right: float, top: float,
                extra: dict[str, Any]) -> dict[str, Any] | None:
        width, height = right - left, top - bottom
        if width * factor < MIN_SPAN_PX or height * factor < MIN_SPAN_PX:
            return None
        bbox = [max(0.0, (left - origin_x) * factor),
                max(0.0, ((page_height - top) - origin_y) * factor),
                width * factor, height * factor]
        span = {"bbox": bbox, "page_box": [left, bottom, right, top],
                "origin": "missing_math", "text": "", "latex": ""}
        span.update(extra)
        return span

    pairs = [pair for pair in fraction_pairs(lines)
             if inside(pair["x0"], pair["y0"], pair["x1"], pair["y1"])]
    covered = [box for pair in pairs for box in pair["boxes"]]
    spans: list[dict[str, Any]] = []
    for pair in pairs:
        targets = [target for target in
                   (_line_target(line, pair["x0"], pair["x1"])
                    for line in pair["lines"]) if target]
        if not targets:
            continue
        line_text = " ".join(str(line.get("text") or "") for line in pair["lines"]).strip()
        span = span_of(pair["x0"], pair["y0"], pair["x1"], pair["y1"],
                       {"fraction_lines": targets})
        if span is None or _duplicate_span(span, existing_spans or [], pair):
            continue
        if want_line_text:
            span["line_text"] = line_text
        spans.append(span)
    for line in lines:
        boxes = [box for box in _unique_boxes(line.get("missing_boxes") or [])
                 if not _covered(box, pairs)]
        for left, bottom, right, top in merge_runs(boxes):
            if not inside(left, bottom, right, top):
                continue
            extra = {"line_text": str(line.get("text") or "")} if want_line_text else {}
            span = span_of(left, bottom, right, top, extra)
            if span is None:
                continue
            if _duplicate_span(span, existing_spans or [], None):
                continue
            spans.append(span)
    return sort_spans(spans)[:MAX_SPANS]


def _duplicate_span(span: dict[str, Any], existing_spans: list[dict[str, Any]],
                    pair: dict[str, Any] | None) -> bool:
    """与已有公式 span 重合 ≥80%（按候选面积）或中心落进已有 span 即重复。"""
    bbox = span.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False
    area = float(bbox[2]) * float(bbox[3])
    for other in existing_spans:
        box = other.get("bbox") if isinstance(other, dict) else None
        if isinstance(box, (list, tuple)) and len(box) == 4 and area > 0:
            width = min(float(bbox[0]) + float(bbox[2]), float(box[0]) + float(box[2])) \
                - max(float(bbox[0]), float(box[0]))
            height = min(float(bbox[1]) + float(bbox[3]), float(box[1]) + float(box[3])) \
                - max(float(bbox[1]), float(box[1]))
            if width > 0 and height > 0 and width * height / area >= DUPLICATE_OVERLAP:
                return True
        page_box = other.get("page_box") if isinstance(other, dict) else None
        if pair is not None and isinstance(page_box, (list, tuple)) and len(page_box) == 4:
            cx = (pair["x0"] + pair["x1"]) / 2
            cy = (pair["y0"] + pair["y1"]) / 2
            if (float(page_box[0]) <= cx <= float(page_box[2])
                    and float(page_box[1]) <= cy <= float(page_box[3])):
                return True
    return False


def _line_matches(line: str, raw: str) -> bool:
    """题干行与原始行按同一归一函数对齐（首行题号两种形态都认）。"""
    from jzo_plugin_sdk.content import scan_text
    stripped = line.strip()
    if stripped == raw.strip():
        return True
    transformed = scan_text._line_to_latex(raw).strip()
    return stripped in (transformed, scan_text._strip_number(transformed).strip())


def _target_position(line: str, raw: str, target: str, start: int,
                     end: int) -> tuple[int, int] | None:
    """目标片段映射到题干行里的 (位置, 长度)；位置不唯一就交 None。

    题干行可能是原始行、归一后整行或剥掉题号的归一后整行，三种形态都按
    同一归一函数推首尾，再核对落点确实还是目标片段。
    """
    from jzo_plugin_sdk.content import scan_text

    stripped = line.strip()
    if stripped == raw.strip():
        return start, len(target)
    transformed = scan_text._line_to_latex(raw)
    prefix = scan_text._line_to_latex(raw[:start])
    suffix = scan_text._line_to_latex(raw[end:])
    if not transformed.startswith(prefix) or not transformed.endswith(suffix):
        return None
    lo = len(prefix)
    hi = len(transformed) - len(suffix)
    normalized_target = scan_text._line_to_latex(target).strip()
    if hi < lo or transformed[lo:hi].strip() != normalized_target:
        return None
    if stripped == transformed.strip():
        position = lo
    else:
        bare = scan_text._strip_number(transformed).strip()
        offset = transformed.find(bare) if stripped == bare else -1
        position = lo - offset if offset >= 0 else -1
    if position < 0 or line[position:position + len(normalized_target)] != normalized_target:
        # 行内别的公式已先回填时，整行前缀会对不上；目标在行首/行尾就带着
        # 紧邻上下文找端点命中，绝不在中间猜。
        if not raw[end:].strip():
            context = prefix.rstrip()[-2:]
            for needle in (normalized_target, target):
                found = line.rfind(needle)
                while found >= 0:
                    if not context or context in line[max(0, found - 4):found]:
                        return found, len(needle)
                    found = line.rfind(needle, 0, found)
        if not raw[:start].strip():
            context = suffix.lstrip()[:2]
            for needle in (normalized_target, target):
                found = line.find(needle)
                while found >= 0:
                    tail = line[found + len(needle):found + len(needle) + 4]
                    if not context or context in tail:
                        return found, len(needle)
                    found = line.find(needle, found + 1)
        return None
    return position, len(normalized_target)


def replace_fraction(stem: str, span: dict[str, Any], latex: str) -> str | None:
    """分数簇 → 题干整簇替换；命中不唯一/片段对不上都交 None。"""
    parts = [part for part in span.get("fraction_lines") or []
             if isinstance(part, dict) and part.get("text") and part.get("target")]
    if not parts or not str(latex or "").strip():
        return None
    lines = str(stem or "").split("\n")
    raw = [str(part["text"]) for part in parts]
    if len(parts) == 1:
        part = parts[0]
        found_lines = [index for index, line in enumerate(lines)
                       if _line_matches(line, raw[0])
                       or _target_position(line, raw[0], str(part["target"]),
                                           int(part.get("start") or 0),
                                           int(part.get("end") or 0)) is not None]
        if len(found_lines) != 1:
            return None
        index = found_lines[0]
        located = _target_position(lines[index], raw[0], str(part["target"]),
                                   int(part.get("start") or 0),
                                   int(part.get("end") or 0))
        if located is None:
            return None
        position, length = located
        lines[index] = (lines[index][:position] + "$%s$" % latex
                        + lines[index][position + length:])
        return "\n".join(lines)
    hits = [index for index in range(len(lines) - len(raw) + 1)
            if all(_line_matches(lines[index + offset], raw[offset])
                   for offset in range(len(raw)))]
    if len(hits) != 1:
        return None
    index = hits[0]
    for offset, part in enumerate(parts):
        if _target_position(lines[index + offset], raw[offset],
                            str(part["target"]), int(part.get("start") or 0),
                            int(part.get("end") or 0)) is None:
            return None
    lines[index:index + len(parts)] = ["$%s$" % latex]
    return "\n".join(lines)


def discover(item: dict[str, Any], page_images: list[dict[str, Any]],
             pdf_bytes: bytes,
             existing_spans: list[dict[str, Any]] | None = None,
             want_line_text: bool = False,
             snapshot: dict[str, Any] | None = None,
             on_crash: Any = None) -> list[dict[str, Any]]:
    """按题定位到页与题块，返回该题的缺字公式图 span；定位不到就空。

    文字行由子进程从 PDF 里取（pdf_page_digest）；调用方已取过同一页快照时
    直接传 snapshot，一份 PDF 只起一次子进程。崩了记 pdf_crash 并退空坐标。
    """
    pending_id = str(item.get("id") or "")
    region = entry = None
    for page in page_images or []:
        for candidate in page.get("regions") or []:
            if (isinstance(candidate, dict)
                    and str(candidate.get("pending_id") or "") == pending_id):
                region, entry = candidate, page
                break
        if region is not None:
            break
    if region is None or not pdf_bytes:
        return []
    try:
        page_no = int(entry.get("page") or 0)
        pixel_width = float(entry.get("width") or 0)
        pixel_height = float(entry.get("height") or 0)
    except (TypeError, ValueError):
        return []
    if snapshot is None:
        snapshot = pdf_render.pdf_page_digest(pdf_bytes, page_no, on_crash=on_crash)
    if not snapshot:
        return []
    return spans_from_lines(snapshot.get("lines") or [], region,
                            float(snapshot.get("width") or 0),
                            float(snapshot.get("height") or 0),
                            pixel_width, pixel_height,
                            existing_spans, want_line_text)
