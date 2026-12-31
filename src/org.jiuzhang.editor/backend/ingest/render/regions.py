'PDF 文本层 → 题块坐标：自动切分框的底账。'
from __future__ import annotations
import contextvars
import math
import re
import unicodedata
from typing import Any
from jzo_plugin_sdk.content import pua_symbols
from . import twoup
from .furniture import (_PDF_BARE_PAGE,
                                               _bare_page_footer_lines)
_PDF_HEAD = re.compile(r"^\s*(\d{1,2})\s*[.．、](?!\d)(?=\s*(?:\S|$))")
_PDF_EMBEDDED_HEAD = re.compile(
    r"[。．.；;：:]\s*(\d{1,2})\s*[.．、](?!\d)(?=\s*(?:\S|$))")
_ANSWER_VALUE_HEAD = re.compile(
    r"(?:故答案为|答案为|答案|故选|应选|故填)\s*[：:]\s*$")
_PDF_INSTRUCTION = re.compile(
    r"答题卡|答题前|答卷前|考试结束|考生|考场|座位号|注意事项|绝密|启用前|"
    r"回答选择题时|姓名|班级|考号|准考证|密封线|本试卷共")
_SECTION_TYPES = (r"(?:单项选择题|多项选择题|不定项选择题|单选题|多选题|选择题|"
                  r"填空题|解答题|证明题|计算题|应用题)")
_PDF_SECTION = re.compile(
    r"^\s*(?:[一二三四五六七八九十]{1,2}\s*[、.．]\s*" + _SECTION_TYPES +
    r"(?:\s*[：:][^\n]*|\s*[（(][^\n]*|\s*$)"
    r"|第\s*[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ一二三四五六七八九十\d]+\s*卷"
    r"(?:\s*[（(][^）)]*[）)])?\s*$)")
_INSTRUCTION_FRAGMENT = re.compile(
    r"全部选对|部分选对|有选错|选错得|得\s*\d+\s*分|每小题\s*\d+\s*分|"
    r"本大题共|本题共")
_PDF_FOOTER = re.compile(
    r"第\s*\d+\s*页\s*(?:[（(]\s*共\s*\d+\s*页\s*[）)]?|[/／,，、]?\s*共\s*\d+\s*页)")
_PDF_WATERMARK = re.compile(
    r"蜜蜂试卷|学科网|黑龙江考试资讯?|考试资讯|龙考网|启考网|试卷网|真题网|"
    r"试题网|题库|版权所有")
_BARE_WATERMARK = re.compile(r"^\s*资讯\s*$")
_SPLIT_HEAD_NUMBER = re.compile(r"^\s*(\d{1,2})\s*$")
_SPLIT_HEAD_TAIL = re.compile(r"^\s*[.．、]\s*\S")
_EMBEDDED_HEAD_ALL = re.compile(
    r"(?<=[。．.；;：:])\s*(\d{1,2})\s*[.．、](?!\d)(?=\s*(?:\S|$))")
_ANSWER_FRAGMENT = re.compile(
    r"【(?:答案|解析|分析|详解|解答|点评)】|故答案为|答案为|故选|应选|故填")
_SECTION_START = re.compile(
    r"[一二三四五六七八九十]{1,2}\s*[、.．]|第\s*[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ一二三四五六七八九十\d]+\s*卷")
_REGION_TEXT_LIMIT = 2000
_REGION_LABEL_LIMIT = 48
_HEAD_PAD_PT = 1.5
_HEAD_BLOCK_FACTOR = 2.0
_HEAD_BLOCK_PAGE_RATIO = 0.1
_IN_COLUMN = contextvars.ContextVar("jzo_region_in_column", default=False)
_REGION_GAP_PT = 5.0
_HEAD_LEFT_TOL_PT = 48.0
_HEAD_LEFT_TOL_REF_WIDTH = 595.0
_BOTTOM_BAND_RATIO = 0.03
_INK_PAD_PX = 6
_INK_TABLE = bytes(0 if value >= 245 else 1 for value in range(256))
_WORD_GAP_PT = 0.8
_WORD_LINE_TOL_PT = 7.5
_SCRIPT_SHIFT_PT = 1.5
_LINE_JUMP_PT = 7.5
def _pdf_page_regions(page: Any, pixel_width: int, pixel_height: int, *,
                      ink_rows: bytearray | None = None,
                      first_page: bool = False,
                      words: Any = None,
                      lines: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    '一页 PDF → 题块清单（页面图像素坐标）；文本层读不出来就当没有。'
    try:
        page_width, page_height = (float(value) for value in page.get_size())
        if lines is None:
            lines = _pdf_text_lines(page)
    except Exception:  # noqa: BLE001 - 文本层坏了只影响自动框，不影响页图
        return []
    return _question_regions(lines, page_width, page_height, pixel_width, pixel_height,
                             ink_rows=ink_rows, first_page=first_page, words=words)
def _pdf_text_lines(page: Any, want_boxes: bool = False) -> list[dict[str, Any]]:
    '按 PDFium 给出的换行符切行，并记下每行的点坐标包围盒。'
    textpage = page.get_textpage()
    try:
        total = int(textpage.count_chars())
        lines: list[dict[str, Any]] = []
        chars: list[str] = []
        marks: list[tuple[int, int, float, float, float, float]] = []
        missing_boxes: list[tuple[float, float, float, float]] = []
        bounds = [math.inf, math.inf, -math.inf, -math.inf]
        missing = 0
        last_top: float | None = None
        last_bottom: float | None = None
        def starts_page_number(position: int) -> bool:
            """从 position 起到本行换行前，是否只落着一个 1-3 位纯数字。"""
            chunk = textpage.get_text_range(position, 8)
            head = re.split(r"[\r\n]", chunk, maxsplit=1)[0]
            return bool(_PDF_BARE_PAGE.match(head))
        def jumped(bottom: float, top: float) -> bool:
            """新字形与当前行是否纵向拉开到不可能同属一行。"""
            if last_top is None or last_bottom is None:
                return False
            return (top < last_bottom - _LINE_JUMP_PT
                    or bottom > last_top + _LINE_JUMP_PT)
        def flush() -> None:
            nonlocal chars, bounds, missing, last_top, last_bottom, marks, missing_boxes
            joined = "".join(chars)
            text = joined.strip()
            if text and bounds[0] < bounds[2] and bounds[1] < bounds[3]:
                line = {"text": text, "left": bounds[0], "bottom": bounds[1],
                        "right": bounds[2], "top": bounds[3], "missing": missing}
                if want_boxes:
                    offsets, width = [], 0
                    for piece in chars:
                        offsets.append(width)
                        width += len(piece)
                    lead = width - len(joined.lstrip())
                    line["char_boxes"] = [
                        (offsets[i] - lead, offsets[i] + n - lead, l, r)
                        for i, n, l, r, _t, _b in marks
                        if lead <= offsets[i] and offsets[i] + n <= lead + len(text)]
                    line["char_spans"] = [
                        (offsets[i] - lead, offsets[i] + n - lead,
                         l, r, t, b)
                        for i, n, l, r, t, b in marks
                        if lead <= offsets[i] and offsets[i] + n <= lead + len(text)]
                    line["missing_boxes"] = list(missing_boxes)
                lines.append(line)
            elif want_boxes and missing_boxes and bounds[0] < bounds[2] and bounds[1] < bounds[3]:
                lines.append({"text": "", "left": bounds[0], "bottom": bounds[1],
                              "right": bounds[2], "top": bounds[3],
                              "missing": missing, "char_boxes": [],
                              "char_spans": [],
                              "missing_boxes": list(missing_boxes)})
            chars = []
            marks = []
            missing_boxes = []
            bounds = [math.inf, math.inf, -math.inf, -math.inf]
            missing = 0
            last_top = last_bottom = None
        items = pua_symbols.page_chars(textpage, total)
        arrow_starts, arrow_skip = pua_symbols.bind_vector_arrows(items)
        for index, (char, box, _font) in enumerate(items):
            if index in arrow_skip:
                continue
            if char in ("\r", "\n"):
                flush()
                continue
            if box is None:
                continue
            left, bottom, right, top = box
            if index in arrow_starts:
                char = arrow_starts[index].text
                left, bottom, right, top = arrow_starts[index].box
            if not char:
                missing += 1
                missing_boxes.append((left, bottom, right, top))
                bounds[0] = min(bounds[0], left)
                bounds[1] = min(bounds[1], bottom)
                bounds[2] = max(bounds[2], right)
                bounds[3] = max(bounds[3], top)
                if chars and chars[-1] != " ":
                    chars.append(" ")
                last_top, last_bottom = top, bottom
                continue
            if not char.strip():
                if chars and chars[-1] != " ":
                    chars.append(" ")
                continue
            if chars and jumped(bottom, top) and starts_page_number(index):
                flush()
            if want_boxes:
                marks.append((len(chars), len(char), left, right, top, bottom))
            chars.append(char)
            bounds[0] = min(bounds[0], left)
            bounds[1] = min(bounds[1], bottom)
            bounds[2] = max(bounds[2], right)
            bounds[3] = max(bounds[3], top)
            last_top, last_bottom = top, bottom
        flush()
        return lines
    finally:
        textpage.close()
def _embedded_heads(text: str) -> list[tuple[int, int, int, int, int]]:
    """行内题号 token（句末标点后）；冒号后的答案数值不算。"""
    spans: list[tuple[int, int, int, int, int]] = []
    for matched in _EMBEDDED_HEAD_ALL.finditer(text):
        if _ANSWER_VALUE_HEAD.search(text[:matched.start(1)]):
            continue
        spans.append((matched.start(1), matched.end(0),
                      matched.start(1), matched.end(1),
                      int(matched.group(1))))
    return spans
def _drop_double_heads(
        text: str, spans: list[tuple[int, int, int, int, int]]
        ) -> list[tuple[int, int, int, int, int]]:
    """紧挨着的两个题号（「18. 14.」）只留后一个真题头。"""
    ordered = sorted(spans)
    kept: list[tuple[int, int, int, int, int]] = []
    for index, span in enumerate(ordered):
        if (index + 1 < len(ordered)
                and not text[span[1]:ordered[index + 1][0]].strip()):
            continue
        kept.append(span)
    return kept
def _head_spans(text: str) -> list[tuple[int, int, int, int, int]]:
    '一行里所有题号 token：``(段起, 段止, 数字起, 数字止, 题号)``。'
    spans: list[tuple[int, int, int, int, int]] = []
    matched = _PDF_HEAD.match(text)
    if matched and not _PDF_INSTRUCTION.search(text):
        spans.append((matched.start(0), matched.end(0),
                      matched.start(1), matched.end(1), int(matched.group(1))))
    spans.extend(_embedded_heads(text))
    return _drop_double_heads(text, spans)
def _section_spans(text: str, head_starts: list[int]) -> list[tuple[int, int]]:
    """行内大题标题片段；止于下一题号，不再把题号并进标题。"""
    spans: list[tuple[int, int]] = []
    for matched in _SECTION_START.finditer(text):
        start = matched.start()
        if start and not re.match(r"[\s。．.；;：:、，,]", text[start - 1]):
            continue
        if not _PDF_SECTION.match(text[start:]):
            continue
        end = next((head for head in head_starts if head > start), len(text))
        if end <= start:
            continue
        spans.append((start, end))
    return spans
def _piece(line: dict[str, Any], text: str, start: int, end: int, kind: str,
           token: tuple[int, int] | None = None) -> dict[str, Any] | None:
    """从合并行里切一个纵向片段；有字级纵坐标就按字取沿，没有就按比例估。"""
    body = text[start:end].strip()
    if not body:
        return None
    chars = [span for span in line.get("char_spans") or ()
             if span[0] < end and span[1] > start]
    top_edge = float(line["top"])
    bottom_edge = float(line["bottom"])
    if chars:
        top = max(span[4] for span in chars)
        bottom = min(span[5] for span in chars)
        left = min(span[2] for span in chars)
        right = max(span[3] for span in chars)
        if kind == "head" and token is not None:
            token_chars = [span for span in chars
                           if span[0] < token[1] and span[1] > token[0]]
            if token_chars:
                top = max(span[4] for span in token_chars)
    else:
        ratio = (token[0] if kind == "head" and token else start) / max(1, len(text))
        top = bottom_edge + (top_edge - bottom_edge) * (1.0 - ratio)
        bottom = top - max(1.0, (top_edge - bottom_edge) / 3.0)
        left, right = float(line["left"]), float(line["right"])
    piece = dict(line)
    piece.update({"text": body, "left": left, "right": right,
                  "top": top, "bottom": bottom, "split": True})
    piece.pop("char_boxes", None)
    piece.pop("char_spans", None)
    if kind == "head":
        piece["head"] = True
    if kind == "section":
        piece["section"] = True
    return piece
def _join_split_heads(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    '把被文本层拆成「17」+「. 已知…」的题号接回同一行。'
    out: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        text = str(line.get("text") or "")
        matched = _SPLIT_HEAD_NUMBER.match(text)
        if matched and index + 1 < len(lines):
            following = lines[index + 1]
            next_text = str(following.get("text") or "")
            narrow = (float(line["right"]) - float(line["left"]) <= 18.0)
            same_line = (0.0 <= float(following["top"]) - float(line["top"]) <= 24.0
                         or 0.0 <= float(line["top"]) - float(following["top"]) <= 6.0)
            if (_SPLIT_HEAD_TAIL.match(next_text) and narrow and same_line
                    and abs(float(line["left"]) - float(following["left"])) <= 30.0):
                merged = dict(line)
                merged["text"] = (matched.group(1) + ". "
                                  + next_text.lstrip(".．、 \t"))
                merged["left"] = min(float(line["left"]), float(following["left"]))
                merged["right"] = max(float(line["right"]), float(following["right"]))
                merged["top"] = max(float(line["top"]), float(following["top"]))
                merged["bottom"] = min(float(line["bottom"]),
                                       float(following["bottom"]))
                merged.pop("char_boxes", None)
                merged.pop("char_spans", None)
                out.append(merged)
                index += 2
                continue
        out.append(line)
        index += 1
    return out
def _split_mixed_lines(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    '把「上一题尾巴 + 大题标题 + 下一题题号」同 block 拆成行级片段。'
    out: list[dict[str, Any]] = []
    for line in _join_split_heads(lines):
        text = str(line.get("text") or "")
        heads = _head_spans(text)
        sections = _section_spans(text, [head[0] for head in heads])
        events = [("section", start, end, None) for start, end in sections]
        events += [("head", start, end, (token_start, token_end))
                   for start, end, token_start, token_end, _no in heads]
        events.sort(key=lambda event: event[1])
        if not events:
            piece = dict(line)
            if _PDF_SECTION.match(text):
                piece["section"] = True
            out.append(piece)
            continue
        if (len(events) == 1 and events[0][0] == "head"
                and events[0][1] <= len(text) - len(text.lstrip())):
            piece = dict(line)
            if _PDF_SECTION.match(text):
                piece["section"] = True
            out.append(piece)
            continue
        cursor = 0
        for index, (kind, start, _end, token) in enumerate(events):
            if start < cursor:
                continue
            segment_end = (events[index + 1][1]
                           if index + 1 < len(events) else len(text))
            if start > cursor:
                prefix = text[cursor:start]
                boundary = bool(_INSTRUCTION_FRAGMENT.search(prefix)
                                or _PDF_INSTRUCTION.search(prefix))
                piece = _piece(line, text, cursor, start,
                               "section" if boundary else "tail")
                if piece is not None:
                    out.append(piece)
            piece = _piece(line, text, start, segment_end, kind, token)
            if piece is not None:
                out.append(piece)
            cursor = segment_end
        if cursor < len(text):
            piece = _piece(line, text, cursor, len(text), "tail")
            if piece is not None:
                out.append(piece)
    return out
def _in_margin(line: dict[str, Any], page_height: float) -> bool:
    return (float(line["top"]) > page_height * 0.9
            or float(line["bottom"]) < page_height * 0.1)
def _is_watermark_line(line: dict[str, Any]) -> bool:
    """卷商水印/站点角标；竖排水印也可能出现在正文中，不能只看页边带。"""
    text = str(line.get("text") or "")
    return bool(_PDF_WATERMARK.search(text) or _BARE_WATERMARK.match(text))
def _is_furniture_line(line: dict[str, Any], page_height: float) -> bool:
    """页眉/页脚/卷头说明/水印：说明词只在页边带剔，水印按词剔。"""
    text = str(line.get("text") or "")
    if _PDF_FOOTER.search(text) or _is_watermark_line(line):
        return True
    try:
        if (float(line.get("bottom") or 0) <= page_height * _BOTTOM_BAND_RATIO
                and not _PDF_HEAD.match(text) and len(text.strip()) <= 12):
            return True
    except (TypeError, ValueError):
        pass
    return bool(_PDF_INSTRUCTION.search(text) and _in_margin(line, page_height))
def _question_regions(lines: list[dict[str, Any]], page_width: float, page_height: float,
                      pixel_width: int, pixel_height: int, *,
                      ink_rows: bytearray | None = None,
                      first_page: bool = False,
                      words: Any = None) -> list[dict[str, Any]]:
    '行清单 → 每道题的像素包围盒。'
    if not lines or page_width <= 0 or page_height <= 0:
        return []
    if pixel_width <= 0 or pixel_height <= 0:
        return []
    if twoup.ENABLE_TWO_UP:
        split = twoup.detect_two_up(lines, page_width)
        if split is not None:
            token = _IN_COLUMN.set(True)
            try:
                return twoup.column_regions(
                    lines, split, page_width, page_height, pixel_width, pixel_height,
                    ink_rows=ink_rows, first_page=first_page, words=words)
            finally:
                _IN_COLUMN.reset(token)
    has_watermark = any(_is_watermark_line(line) for line in lines)
    footer_lines = [line for line in lines if _PDF_FOOTER.search(line["text"])]
    footer_lines.extend(_bare_page_footer_lines(lines, page_height))
    footer_top = max((line["top"] for line in footer_lines), default=None)
    footer_ids = {id(line) for line in footer_lines}
    content = [line for line in lines if id(line) not in footer_ids]
    content = [line for line in content if not _is_furniture_line(line, page_height)]
    content = _split_mixed_lines(content)
    start_at = 0
    if first_page:
        section = next((index for index, line in enumerate(content)
                        if line.get("section") or _PDF_SECTION.match(line["text"])), None)
        if section is not None:
            start_at = section
    heads: list[tuple[int, int]] = []
    margin_left = min(float(line["left"]) for line in content) if content else 0.0
    head_left_tol = _HEAD_LEFT_TOL_PT
    if page_width > 0 and abs(float(pixel_width) - float(page_width)) <= 1.0:
        head_left_tol *= max(1.0, float(page_width) / _HEAD_LEFT_TOL_REF_WIDTH)
    for position, line in enumerate(content):
        if position < start_at:
            continue
        text = line["text"]
        matched = _PDF_HEAD.match(text)
        if matched and not _PDF_INSTRUCTION.search(text):
            if line.get("split"):
                usable = (bool(line.get("head"))
                          and not _ANSWER_FRAGMENT.search(text))
            else:
                usable = float(line["left"]) - margin_left <= head_left_tol
            if usable:
                heads.append((position, int(matched.group(1))))
                continue
        embedded = next(iter(_drop_double_heads(text, _embedded_heads(text))),
                        None)
        if embedded is not None:
            heads.append((position, embedded[4]))
    run = _longest_number_run(heads)
    while run:
        first = run[0]
        above = [h for h in heads
                 if h not in run and h[1] == first[1] - 1
                 and content[h[0]]["top"] > content[first[0]]["top"]]
        if not above:
            break
        run = [max(above, key=lambda h: content[h[0]]["top"])] + run
    if not run:
        return []
    scale_x = pixel_width / page_width
    scale_y = pixel_height / page_height
    left = max(0.0, min(line["left"] for line in content) - 4.0)
    right = min(page_width, max(line["right"] for line in content) + 4.0)
    if right <= left:
        return []
    box_x = left * scale_x
    box_w = max(1.0, (right - left) * scale_x)
    text_bottom = (footer_top + _REGION_GAP_PT if footer_top is not None
                   else max(0.0, min(line["bottom"] for line in content) - _REGION_GAP_PT))
    if has_watermark:
        content_bottom = min((float(item["bottom"]) for item in content), default=None)
        if content_bottom is not None:
            below = [float(item["top"]) for item in lines
                     if _is_watermark_line(item)
                     and float(item.get("top") or 0) < content_bottom]
            if below:
                text_bottom = max(text_bottom, max(below) + _REGION_GAP_PT)
    ink_bottom = text_bottom
    if ink_rows is not None and not has_watermark:
        ink_bottom = (footer_top + _REGION_GAP_PT if footer_top is not None
                      else _REGION_GAP_PT)
    page_bottom = ink_bottom
    heights = sorted(max(0.0, item["top"] - item["bottom"]) for item in content)
    median_height = heights[(len(heights) - 1) // 2] if heights else 0.0
    block_height = median_height * _HEAD_BLOCK_FACTOR
    page_block_height = page_height * _HEAD_BLOCK_PAGE_RATIO
    skip_blocks = not _IN_COLUMN.get()
    section_positions = [index for index, item in enumerate(content)
                         if item.get("section")
                         or _PDF_SECTION.match(item["text"])]
    regions: list[dict[str, Any]] = []
    for order, (position, number) in enumerate(run):
        line = content[position]
        head_top = line["top"]
        head_center = (line["top"] + line["bottom"]) / 2.0
        for other in content:
            if other is line:
                continue
            overlap = min(other["top"], line["top"]) - max(other["bottom"],
                                                             line["bottom"])
            if overlap <= 0:
                continue
            other_center = (other["top"] + other["bottom"]) / 2.0
            if (median_height > 0
                    and abs(other_center - head_center) > median_height * 1.5):
                continue
            other_height = other["top"] - other["bottom"]
            if (skip_blocks and median_height > 0 and other_height > block_height
                    and other_height > page_block_height):
                continue
            head_top = max(head_top, other["top"])
        top_pt = head_top + _HEAD_PAD_PT
        next_head = run[order + 1][0] if order + 1 < len(run) else len(content)
        section_stop = next((index for index in section_positions
                             if position < index < next_head), None)
        if section_stop is not None:
            stop = section_stop
            bottom_pt = content[stop]["top"] + _REGION_GAP_PT
        elif order + 1 < len(run):
            stop = next_head
            bottom_pt = content[stop]["top"] + _REGION_GAP_PT
        else:
            stop = len(content)
            bottom_pt = page_bottom
        top_y = max(0.0, (page_height - top_pt) * scale_y)
        bottom_y = min(float(pixel_height), (page_height - bottom_pt) * scale_y)
        if bottom_y - top_y < 8.0:
            bottom_y = min(float(pixel_height), top_y + 8.0)
        y, h = _trim_to_ink(top_y, bottom_y - top_y, ink_rows, pixel_height)
        body = content[position:stop]
        text = "\n".join(part["text"] for part in body).strip()
        if words is not None and any(part.get("missing") for part in body):
            word_lines = words() if callable(words) else words
            enriched = _words_region_text(word_lines, box_x, y, box_w, h,
                                          scale_x, scale_y)
            if enriched and len(enriched) >= len(text) * 0.75:
                text = enriched
        regions.append({
            "no": number,
            "x": round(box_x, 1),
            "y": round(y, 1),
            "w": round(box_w, 1),
            "h": round(h, 1),
            "label": re.sub(r"\s+", " ", line["text"]).strip()[:_REGION_LABEL_LIMIT],
            "text": text[:_REGION_TEXT_LIMIT],
        })
    return _clamp_vertical(regions)
def _clamp_vertical(regions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    '相邻题块纵向不许叠：下一题的框沿压进上一题时，把上一题裁到它上方。'
    ordered = sorted(regions, key=lambda item: item["y"])
    for index, upper in enumerate(ordered):
        if upper["no"] is None:
            continue
        upper_right = upper["x"] + upper["w"]
        bottom = upper["y"] + upper["h"]
        for lower in ordered[index + 1:]:
            if lower["y"] >= bottom:
                break
            overlap = min(upper_right, lower["x"] + lower["w"]) - max(upper["x"], lower["x"])
            if overlap <= min(upper["w"], lower["w"]) * 0.5:
                continue
            if (lower["y"] <= upper["y"] + 2
                    and upper["h"] < lower["h"] * 0.35
                    and upper["h"] < 80):
                shift = upper["y"] + upper["h"] - lower["y"]
                if shift > 0:
                    lower["y"] = round(lower["y"] + shift, 1)
                    lower["h"] = round(max(8.0, lower["h"] - shift), 1)
                    bottom = lower["y"] + lower["h"]
                continue
            trimmed = lower["y"] - upper["y"]
            if 0 < trimmed < upper["h"]:
                upper["h"] = round(trimmed, 1)
                bottom = upper["y"] + upper["h"]
            break
    return regions
def _has_cjk(text: str) -> bool:
    return any(unicodedata.east_asian_width(char) in ("W", "F") for char in text)
def _starts_cjk(text: str) -> bool:
    return bool(text) and unicodedata.east_asian_width(text[0]) in ("W", "F")
def _ends_cjk(text: str) -> bool:
    return bool(text) and unicodedata.east_asian_width(text[-1]) in ("W", "F")
def _line_words_text(words: list[dict[str, Any]]) -> str:
    '一行词 → 文字；比正文基线高的词补 ``^{}``，低的补 ``_{}``。'
    ordered = sorted(words, key=lambda word: word["left"])
    if not ordered:
        return ""
    heights = [word["bottom"] - word["top"] for word in ordered]
    tallest = max(heights)
    base = sorted(word["bottom"] for word, height in zip(ordered, heights)
                  if height >= tallest * 0.85)
    if not base:
        baseline = min(heights)
    elif len(base) % 2:
        baseline = base[len(base) // 2]
    else:
        middle = len(base) // 2
        baseline = (base[middle - 1] + base[middle]) / 2
    pieces: list[tuple[str, str]] = []
    previous: dict[str, Any] | None = None
    previous_kind = ""
    for word in ordered:
        text = word["text"]
        shift = word["bottom"] - baseline
        kind = ""
        if not _has_cjk(text):
            if shift < -_SCRIPT_SHIFT_PT:
                kind = "sup"
            elif shift > _SCRIPT_SHIFT_PT:
                kind = "sub"
        if kind and pieces and previous_kind == kind:
            pieces[-1] = (pieces[-1][0] + " " + text, kind)
            previous = word
            continue
        if previous is not None and not kind:
            if word["left"] - previous["right"] > _WORD_GAP_PT and not (
                    _ends_cjk(previous["text"]) and _starts_cjk(text)):
                pieces.append((" ", ""))
        pieces.append((text, kind))
        previous = word
        previous_kind = kind
    rendered = []
    for text, kind in pieces:
        if kind == "sup":
            rendered.append("^{" + text + "}")
        elif kind == "sub":
            rendered.append("_{" + text + "}")
        else:
            rendered.append(text)
    return "".join(rendered)
def _words_region_text(words: Any, x: float, y: float, width: float, height: float,
                       scale_x: float, scale_y: float) -> str:
    '把落在题块框里的词按「同一水平线」重新排队，再拼成文字。'
    if not words:
        return ""
    left = x / scale_x
    right = (x + width) / scale_x
    top = y / scale_y
    bottom = (y + height) / scale_y
    picked = [word for word in words
              if left <= (word["left"] + word["right"]) / 2 <= right
              and top <= (word["top"] + word["bottom"]) / 2 <= bottom]
    if not picked:
        return ""
    picked.sort(key=lambda word: ((word["top"] + word["bottom"]) / 2, word["left"]))
    rows: list[dict[str, Any]] = []
    for word in picked:
        center = (word["top"] + word["bottom"]) / 2
        if rows and abs(center - rows[-1]["center"]) <= _WORD_LINE_TOL_PT:
            rows[-1]["words"].append(word)
        else:
            rows.append({"center": center, "words": [word]})
    return "\n".join(_line_words_text(row["words"]) for row in rows).strip()
def _ink_rows(raw: bytes, width: int, height: int, stride: int,
              channels: int) -> bytearray:
    """逐行判断页面上有没有墨迹：背景纯白，任何明显偏暗的像素都算有内容。"""
    span = max(0, width * channels)
    rows = bytearray(height)
    if span <= 0:
        return rows
    for row in range(height):
        start = row * stride
        if 1 in raw[start:start + span].translate(_INK_TABLE):
            rows[row] = 1
    return rows
def _trim_to_ink(top: float, height: float, ink_rows: bytearray | None,
                 page_height: int) -> tuple[float, float]:
    """把题块的上下空白裁掉，四周留 ``_INK_PAD_PX`` 像素；裁完至少留 8 像素。"""
    if not ink_rows:
        return top, height
    start = max(0, int(round(top)))
    stop = min(page_height, int(round(top + height)))
    gap_limit = max(24, int(round(page_height * 0.12)))
    runs: list[list[int]] = []
    for row in range(start, stop):
        if not ink_rows[row]:
            continue
        if runs and row - runs[-1][1] <= gap_limit:
            runs[-1][1] = row
        else:
            runs.append([row, row])
    if len(runs) > 1:
        band = page_height * (1.0 - _BOTTOM_BAND_RATIO * 2)
        if runs[-1][0] >= band:
            runs = runs[:-1]
    if not runs:
        return top, height
    first = runs[0][0]
    last = runs[-1][1]
    new_top = max(start, first - _INK_PAD_PX)
    new_bottom = min(stop, last + 1 + _INK_PAD_PX)
    if new_bottom - new_top < 8:
        new_bottom = min(stop, new_top + 8)
        new_top = max(start, new_bottom - 8)
    return float(new_top), float(max(1, new_bottom - new_top))
def _longest_number_run(heads: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """最长的一段「题号连续递增」链；孤立的数字不切题。"""
    best: list[tuple[int, int]] = []
    current: list[tuple[int, int]] = []
    for head in heads:
        if current and head[1] == current[-1][1] + 1 and head[0] > current[-1][0]:
            current.append(head)
        else:
            if len(current) > len(best):
                best = current
            current = [head]
    if len(current) > len(best):
        best = current
    return best
