"""跨页题：续页归属与同题纵向拼接（决策台账 D15）。

判定只看机械判据，三条同时成立才算跨页题：

a) 本页最后一个题块的下沿已到页脚 / 页底（框下无内容行且框底紧贴末行墨迹时，空白不算内容）；
b) 下一页第一个内容行不是题号行（``_PDF_HEAD`` 不匹配）；
c) 下一页从顶部到下一个题号行（或下一节标题）之前的行，属于本题续段。

拼接严格按 D15 四条件，缺一不可：① 同题同卷 ② 同一 dpi 渲染
③ 页宽一致 ④ 拼接处留 8–12px 缝。两段原图与两段坐标由
``StitchedCrop`` 一并带回，只拼不留原图不算完成。

本模块只做「判据 + 拼图」，坐标一律用页面图像素系（y 向下），与
``regions`` 输出的 region 同一坐标系。
"""

from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

from .regions import (_INSTRUCTION_FRAGMENT, _PDF_FOOTER, _PDF_HEAD,
                      _PDF_INSTRUCTION, _PDF_SECTION)

SEAM_MIN_PX = 8
SEAM_MAX_PX = 12
DEFAULT_SEAM_PX = 10
# 续段裁切在截止线前留一点白，保证下一节标题一个像素都进不来。
_CUT_PAD_PX = 4
# 「下沿到页脚」的容差：12pt。题块墨迹裁边与页脚之间常留一道窄缝。
_REACH_TOL_PT = 12.0
# 没有行清单（YOLO/云端）时只看题块几何与标签：下沿到页高 88% 以上、
# 下一页首块在页顶 35% 以内才进入候选；证据分够才合并。
_REACH_RATIO = 0.88
_TOP_STRIP_RATIO = 0.35
_OPTION_HEAD = re.compile(r"^[A-H]\s*[.．、]\s*\S")
# 2-up/双栏卷的选项常写成「（A）」或「A．」，与单栏「A.」口径分开认。
_COLUMN_OPTION = re.compile(r"^[（(]?\s*[A-H]\s*[）).．、]\s*\S")
_SUB_HEAD = re.compile(r"^[（(]\s*[1-9]\s*[）)]|^[①-⑩]")
_CONTINUE_TAIL = re.compile(r"[，,、；;：:（(＝=＋+×÷/]$|[求则若且得为]$")

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class CrossPageError(ValueError):
    """跨页题拼接条件不满足；``problems`` 逐条列出缺哪一条。"""

    def __init__(self, problems: list[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("；".join(problems))


@dataclass(frozen=True)
class PageView:
    """一页的判定输入：卷子标识、页号、dpi、页面像素尺寸与行/题块。"""

    document: str
    page_no: int
    dpi: int
    width: int
    height: int
    lines: tuple[dict[str, Any], ...] = ()
    regions: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class Continuation:
    """续页归属结果：哪道题、续段在下一页的像素区间、续了哪些行。"""

    question_no: int
    top: int
    bottom: int
    stop_kind: str
    lines: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    # 没有行清单时用题块横向范围裁续段；有行清单时按续段行求左右沿。
    left: float | None = None
    right: float | None = None


@dataclass(frozen=True)
class Segment:
    """一段原图：页面像素坐标里的裁切框 + PNG 字节 + 渲染口径。"""

    document: str
    question_no: int
    page_no: int
    dpi: int
    page_width: int
    box: tuple[int, int, int, int]
    png: bytes

    @property
    def width(self) -> int:
        return self.box[2] - self.box[0]

    @property
    def height(self) -> int:
        return self.box[3] - self.box[1]


@dataclass(frozen=True)
class StitchedCrop:
    """拼好的题图 + 两段原图与坐标；原图不丢，才可追溯。"""

    png: bytes
    width: int
    height: int
    seam_px: int
    top: Segment
    bottom: Segment


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _content_lines(lines: tuple[dict[str, Any], ...] | list[dict[str, Any]]
                   ) -> list[dict[str, Any]]:
    """去掉空行与页脚；页眉按内容行保留，与「题号行之间的行」口径一致。"""
    kept: list[dict[str, Any]] = []
    for line in lines or ():
        text = str(line.get("text") or "").strip()
        if not text or _PDF_FOOTER.search(text):
            continue
        top = _number(line.get("top"))
        bottom = _number(line.get("bottom"))
        if top is None or bottom is None or bottom <= top:
            continue
        kept.append(line)
    return kept


def _footer_top(lines: list[dict[str, Any]]) -> float | None:
    tops = [_number(line.get("top")) for line in lines
            if _PDF_FOOTER.search(str(line.get("text") or ""))]
    known = [top for top in tops if top is not None]
    return min(known) if known else None


def _last_region(regions: tuple[dict[str, Any], ...] | list[dict[str, Any]]
                 ) -> dict[str, Any] | None:
    usable: list[dict[str, Any]] = []
    for region in regions or ():
        x = _number(region.get("x"))
        y = _number(region.get("y"))
        w = _number(region.get("w"))
        h = _number(region.get("h"))
        no = _number(region.get("no"))
        if None in (x, y, w, h, no) or w <= 0 or h <= 0:
            continue
        usable.append(region)
    if not usable:
        return None
    return max(usable, key=lambda region: float(region["y"]) + float(region["h"]))


def _usable_regions(regions: tuple[dict[str, Any], ...] | list[dict[str, Any]]
                    ) -> list[dict[str, Any]]:
    usable: list[dict[str, Any]] = []
    for region in regions or ():
        x = _number(region.get("x"))
        y = _number(region.get("y"))
        w = _number(region.get("w"))
        h = _number(region.get("h"))
        no = _number(region.get("no"))
        if None in (x, y, w, h, no) or w <= 0 or h <= 0:
            continue
        usable.append(region)
    return usable


def _first_region(regions: tuple[dict[str, Any], ...] | list[dict[str, Any]]
                  ) -> dict[str, Any] | None:
    usable = _usable_regions(regions)
    if not usable:
        return None
    return min(usable, key=lambda region: float(region["y"]))


def _boundary_text(text: str) -> bool:
    """题号、大题标题、卷头说明都是续段截止线。"""
    clean = str(text or "").strip()
    return bool(_PDF_HEAD.match(clean) or _PDF_SECTION.match(clean)
                or _PDF_INSTRUCTION.search(clean)
                or _INSTRUCTION_FRAGMENT.search(clean))


def _boundary_line(line: dict[str, Any]) -> bool:
    return bool(line.get("section")) or _boundary_text(str(line.get("text") or ""))


@dataclass(frozen=True)
class ColumnContinuation:
    """2-up/双栏页里，左栏末题续到右栏顶部的那一段。"""

    question_no: int
    region: dict[str, Any]
    top: int
    bottom: int
    lines: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    left: float | None = None
    right: float | None = None


def column_continuation(view: PageView) -> ColumnContinuation | None:
    """左栏末题在右栏顶部还有续段（2-up 拼版 / 双栏卷）。

    右栏首题题号行之前的行在阅读顺序上属于左栏末题；但只有出现选项或小问
    起头时才认（这是「上一题被栏缝截断」的硬证据），右栏页眉/说明一律不并。
    """
    if view.width <= 0 or len(view.regions or ()) < 2:
        return None
    usable = _usable_regions(view.regions)
    half = view.width / 2.0
    left = [region for region in usable
            if float(region["x"]) + float(region["w"]) / 2.0 <= half]
    right = [region for region in usable
             if float(region["x"]) + float(region["w"]) / 2.0 > half]
    if not left or not right:
        return None
    last = _last_region(left)
    first_right = _first_region(right)
    if last is None or first_right is None:
        return None
    head_top = float(first_right["y"])
    if head_top <= 0:
        return None
    lines = [line for line in _content_lines(view.lines)
             if float(line["left"]) >= half and float(line["bottom"]) <= head_top]
    if not lines:
        return None
    if any(_boundary_line(line) for line in lines):
        return None
    if not any(_COLUMN_OPTION.match(str(line.get("text") or "").strip())
               or _SUB_HEAD.match(str(line.get("text") or "").strip())
               for line in lines):
        return None
    ordered = tuple(sorted(lines, key=lambda line: float(line["top"])))
    return ColumnContinuation(
        question_no=int(last["no"]), region=last,
        top=max(0, int(min(float(line["top"]) for line in ordered)) - _CUT_PAD_PX),
        bottom=int(head_top),
        lines=ordered,
        left=min(float(line["left"]) for line in ordered),
        right=max(float(line["right"]) for line in ordered))


def _first_text(region: dict[str, Any]) -> str:
    return str(region.get("label") or region.get("text") or "").strip()


def _evidence(page: PageView, last: dict[str, Any], first_text: str,
              first_top: float, reaches: bool) -> tuple[int, list[str]]:
    """续页证据分：真实续页通常同时有「页尾到沿 + 页首非题号 + 选项/小问」。

    分数只用于「证据够不够」，不替代几何硬条件；下一题题号/大题标题直接
    判负，绝不会因为分数高把新题并进上一题。
    """
    score = 0
    reasons: list[str] = []
    if reaches:
        score += 2
        reasons.append("页尾到沿")
    if _OPTION_HEAD.match(first_text):
        score += 2
        reasons.append("选项续行")
    elif _SUB_HEAD.match(first_text):
        score += 2
        reasons.append("小问续行")
    elif not _boundary_text(first_text):
        score += 1
        reasons.append("页首非题号")
    tail = str(last.get("text") or last.get("label") or "").rstrip()
    if tail and _CONTINUE_TAIL.search(tail):
        score += 1
        reasons.append("末句未收")
    if first_top <= page.height * 0.12:
        score += 1
        reasons.append("内容贴近页顶")
    if _boundary_text(first_text):
        score -= 3
        reasons.append("下一页是新题/标题")
    if not first_text:
        score -= 1
        reasons.append("首块无文字")
    if first_top > page.height * 0.25:
        score -= 1
        reasons.append("页首大片空白")
    return score, reasons


def continuation_evidence(page: PageView, next_page: PageView) -> dict[str, Any]:
    """给调用方看的证据摘要：够合并没有、为什么；没有下一页/末题就空。"""
    last = _last_region(page.regions)
    if last is None:
        return {"score": 0, "reasons": [], "suspected": False}
    following = _content_lines(next_page.lines)
    if following:
        first = min(following, key=lambda line: float(line["top"]))
        first_text = str(first.get("text") or "")
        first_top = float(first["top"])
    else:
        first = _first_region(next_page.regions)
        if first is None:
            return {"score": 0, "reasons": [], "suspected": False}
        first_text = _first_text(first)
        first_top = float(first["y"])
    bottom = float(last["y"]) + float(last["h"])
    reaches = bottom >= page.height * _REACH_RATIO
    score, reasons = _evidence(page, last, first_text, first_top, reaches)
    return {"score": score, "reasons": reasons,
            "suspected": score >= 2 and not _boundary_text(first_text)}


def _line_continuation(page: PageView, next_page: PageView,
                       last: dict[str, Any]) -> Continuation | None:
    page_lines = _content_lines(page.lines)
    footer_top = _footer_top(list(page.lines or ()))
    limit = footer_top if footer_top is not None else float(page.height)
    reach_tol = _REACH_TOL_PT * page.dpi / 72.0
    bottom = float(last["y"]) + float(last["h"])
    if limit - bottom > reach_tol:  # (a) 下沿没到页脚 / 页底
        # 墨迹裁边后题块与页脚之间常有一道空白：空白不算内容，
        # 框下再无任何内容行、且框底紧贴末行墨迹时，仍视为「写到页内容尽头」。
        below = [line for line in page_lines if float(line["top"]) >= bottom]
        if below:
            return None
        # 末题框底已按图象墨迹延伸（题下函数图象）时，文字行早在上方结束，
        # 不能用文字底判断「框内还有空白」；框底越过页高 88% 即认作到沿。
        if page_lines and bottom < page.height * _REACH_RATIO:
            ink_bottom = max(float(line["bottom"]) for line in page_lines)
            if bottom - ink_bottom > reach_tol:
                return None  # 框内尾部还有一大段空白，不算写到尽头
    if page_lines:
        final = max(page_lines, key=lambda line: float(line["bottom"]))
        center = (float(final["top"]) + float(final["bottom"])) / 2
        if not (float(last["y"]) <= center <= bottom):
            return None  # (a) 最后一行的中心不在末题框里，说明下面还有别的内容

    following = _content_lines(next_page.lines)
    if not following:
        return None
    first = min(following, key=lambda line: float(line["top"]))
    if _boundary_line(first):  # (b) 下一页开门就是新题/新标题
        return None
    score, _reasons = _evidence(page, last, str(first.get("text") or ""),
                                float(first["top"]), True)
    if score < 2:  # 证据只有「页首不是题号」这一类时，宁可不拼
        return None

    stop_kind = "page_bottom"
    cutoff = float(next_page.height)
    for line in sorted(following, key=lambda item: float(item["top"])):
        if _boundary_line(line):
            stop_kind = ("next_section" if line.get("section")
                         or _PDF_SECTION.match(str(line.get("text") or ""))
                         else "next_head")
            cutoff = float(line["top"])
            break

    # 下一题公式的字形碎片可能比题号行更早出现在内容流里（B-001 第 21→22 题
    # 实测：Q22 的分式碎片被当成 Q21 续段）。题块本身是从题号行起的，拿下一
    # 页首块的上沿再收一次，碎片不会越过新题的上沿混进上一题。
    if stop_kind == "next_head":
        first_region = _first_region(next_page.regions)
        if first_region is not None:
            region_top = float(first_region["y"])
            if 0.0 <= region_top <= cutoff:
                cutoff = region_top

    body = [line for line in following if float(line["bottom"]) <= cutoff]
    if not body:  # (c) 截止线以上没有续段
        return None
    top = max(0.0, min(float(line["top"]) for line in body) - _CUT_PAD_PX)
    last_body = max(float(line["bottom"]) for line in body) + _CUT_PAD_PX
    bottom = min(cutoff - _CUT_PAD_PX, last_body)
    if bottom - top < 8.0:
        return None
    return Continuation(
        question_no=int(last["no"]), top=int(round(top)),
        bottom=int(round(bottom)), stop_kind=stop_kind, lines=tuple(body),
        left=min(float(line.get("left") or 0) for line in body),
        right=max(float(line.get("right") or 0) for line in body))


def _region_continuation(page: PageView, next_page: PageView,
                         last: dict[str, Any]) -> Continuation | None:
    """没有行清单（YOLO/云端）时只看题块几何与标签，证据分够才拼。"""
    bottom = float(last["y"]) + float(last["h"])
    if bottom < page.height * _REACH_RATIO:
        return None
    first = _first_region(next_page.regions)
    if first is None:
        return None
    first_top = float(first["y"])
    if first_top > next_page.height * _TOP_STRIP_RATIO:
        return None
    first_text = _first_text(first)
    if _boundary_text(first_text):
        return None
    score, _reasons = _evidence(page, last, first_text, first_top, True)
    if score < 3:  # 无行清单时证据门槛更高：标签空/只有几何不够
        return None
    cutoff = float(next_page.height)
    stop_kind = "page_bottom"
    for region in sorted(_usable_regions(next_page.regions),
                         key=lambda item: float(item["y"])):
        if float(region["y"]) <= first_top:
            continue
        if _boundary_text(_first_text(region)):
            cutoff = float(region["y"])
            stop_kind = "next_head"
            break
    top = max(0.0, first_top - _CUT_PAD_PX)
    bottom = min(cutoff - _CUT_PAD_PX, float(next_page.height))
    if bottom - top < 8.0:
        return None
    left = float(first["x"])
    return Continuation(
        question_no=int(last["no"]), top=int(round(top)),
        bottom=int(round(bottom)), stop_kind=stop_kind,
        left=left, right=left + float(first["w"]))


def select_continuation(page: PageView, next_page: PageView) -> Continuation | None:
    """按几何 + 证据判定续页归属；判不出就交 ``None``，绝不按「看着像」拼。

    有行清单时走行级判定（能精确停在下一题号/下一节标题前）；没有行清单
    时退回题块几何与标签证据，证据分不够就保留两段，不把下一页内容塞进
    上一题，也不把上一页尾巴塞进下一题。
    """
    if page.document != next_page.document:
        return None
    if next_page.page_no != page.page_no + 1:
        return None
    last = _last_region(page.regions)
    if last is None:
        return None
    if page.lines:
        return _line_continuation(page, next_page, last)
    return _region_continuation(page, next_page, last)


def stitch_cross_page(top: Segment, bottom: Segment,
                      seam_px: int = DEFAULT_SEAM_PX) -> StitchedCrop:
    """按 D15 四条件纵向拼接；任何一条不满足都抛 ``CrossPageError``。"""
    problems: list[str] = []
    if top.document != bottom.document or top.question_no != bottom.question_no:
        problems.append("① 不是同题同卷")
    if top.dpi != bottom.dpi:
        problems.append("② 两段不是同一 dpi 渲染")
    if top.page_width != bottom.page_width:
        problems.append("③ 两页页宽不一致")
    if not isinstance(seam_px, int) or not SEAM_MIN_PX <= seam_px <= SEAM_MAX_PX:
        problems.append(f"④ 拼接缝 {seam_px}px 不在 {SEAM_MIN_PX}–{SEAM_MAX_PX}px")
    if problems:
        raise CrossPageError(problems)

    top_image = _decode_png(top.png)
    bottom_image = _decode_png(bottom.png)
    width, height = top_image.width, top_image.height
    if bottom_image.width != width:
        problems.append("③ 两段裁图宽度不一致（%d vs %d）"
                        % (width, bottom_image.width))
    if width != top.width or width != bottom.width:
        problems.append("③ 裁图宽度与坐标框宽度不一致")
    if top_image.height != top.height or bottom_image.height != bottom.height:
        problems.append("③ 裁图高度与坐标框高度不一致")
    if problems:
        raise CrossPageError(problems)

    rows: list[bytes] = list(top_image.rows)
    rows.extend([_white_row(width)] * seam_px)
    rows.extend(bottom_image.rows)
    stitched = _encode_png(width, len(rows), rows)
    return StitchedCrop(png=stitched, width=width, height=len(rows),
                        seam_px=seam_px, top=top, bottom=bottom)


# ------------------------------------------------------------------ PNG 编解码
#
# 生产环境只有标准库：PDFium 出来的是 8bit RGB PNG，这里按 PNG 规范解滤镜；
# 不支持隔行与调色板，遇到就直说，不猜。

@dataclass(frozen=True)
class _Raster:
    width: int
    height: int
    rows: list[bytes]


def _white_row(width: int) -> bytes:
    return b"\xff" * (width * 3)


def _paeth(left: int, up: int, upper_left: int) -> int:
    estimate = left + up - upper_left
    dl = abs(estimate - left)
    du = abs(estimate - up)
    dul = abs(estimate - upper_left)
    if dl <= du and dl <= dul:
        return left
    return up if du <= dul else upper_left


def _decode_png(png: bytes) -> _Raster:
    if not png.startswith(_PNG_SIGNATURE):
        raise CrossPageError(["PNG 字节头不对，无法拼接"])
    position = 8
    width = height = depth = color = interlace = 0
    chunks: list[bytes] = []
    while position + 8 <= len(png):
        length = struct.unpack(">I", png[position:position + 4])[0]
        tag = png[position + 4:position + 8]
        payload = png[position + 8:position + 8 + length]
        position += 12 + length
        if tag == b"IHDR":
            width, height, depth, color, _comp, _filter, interlace = \
                struct.unpack(">IIBBBBB", payload)
        elif tag == b"IDAT":
            chunks.append(payload)
        elif tag == b"IEND":
            break
    if depth != 8 or color not in (0, 2, 4, 6) or interlace != 0:
        raise CrossPageError(["只支持 8bit 非隔行 RGB/灰度 PNG，实际 depth=%d color=%d"
                              % (depth, color)])
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color]
    stride = width * channels
    raw = zlib.decompress(b"".join(chunks))
    if len(raw) < (stride + 1) * height:
        raise CrossPageError(["PNG 数据不完整"])
    rows: list[bytes] = []
    previous = bytearray(stride)
    offset = 0
    for _ in range(height):
        kind = raw[offset]
        offset += 1
        line = bytearray(raw[offset:offset + stride])
        offset += stride
        if kind == 1:
            for index in range(channels, stride):
                line[index] = (line[index] + line[index - channels]) & 0xFF
        elif kind == 2:
            for index in range(stride):
                line[index] = (line[index] + previous[index]) & 0xFF
        elif kind == 3:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                line[index] = (line[index] + ((left + previous[index]) >> 1)) & 0xFF
        elif kind == 4:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                upper_left = previous[index - channels] if index >= channels else 0
                line[index] = (line[index]
                               + _paeth(left, previous[index], upper_left)) & 0xFF
        elif kind != 0:
            raise CrossPageError(["PNG 行滤镜 %d 不认识" % kind])
        previous = line
        rows.append(_to_rgb(line, channels))
    return _Raster(width=width, height=height, rows=rows)


def _to_rgb(line: bytearray, channels: int) -> bytes:
    if channels == 3:
        return bytes(line)
    pixels = len(line) // channels
    out = bytearray(pixels * 3)
    if channels in (1, 2):  # 灰度（可带 alpha）：按原灰度铺三段
        for index in range(pixels):
            grey = line[index * channels]
            out[index * 3:index * 3 + 3] = bytes((grey, grey, grey))
    else:  # RGBA：丢掉 alpha
        for index in range(pixels):
            out[index * 3:index * 3 + 3] = line[index * 4:index * 4 + 3]
    return bytes(out)


def _encode_png(width: int, height: int, rows: list[bytes]) -> bytes:
    body = b"".join(b"\x00" + row for row in rows)
    return (_PNG_SIGNATURE
            + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + _png_chunk(b"IDAT", zlib.compress(body, 6))
            + _png_chunk(b"IEND", b""))


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", checksum)
