"""PDF 文本层 → 题块坐标：自动切分框的底账。

只认「行」：每行拿到 PDF 点坐标后换算成页面图像素坐标。题号连续递增的
一串才算一列题，页眉页脚的说明数字不参与；找不到题号就交空清单。
"""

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

# ---------- PDF 文本层 → 题块坐标（自动切分框的底账）----------
#
# 文本层只认「行」：每一行拿到 PDF 点坐标后换算成页面图像素坐标。题号连续
# 递增的一串才算一列题，页眉页脚的说明数字不参与；找不到任何题号就交空清单，
# 前端仍可手动框选——绝不按猜出来的区域硬切。
# 结尾必须允许「点后没有任何字」的行尾匹配：真卷里有整行只有「4.」的题头（题干是
# 公式图，文字层就剩这一截）。长春外国语 2025-11 月考 p1 实测，收窄成「点后必须有字」
# 会把这页读成 1,2,3，第 4 题整个消失——别为了躲分数碎片去收窄它。
# 题号后不能紧跟数字：选择题选项里的「3.16×10140s」「10.5」不是题号，
# 否则会在链中间插一个假号，最长连续链被截断（B-009 第 5/6/10/11 题丢失）。
# 判据必须紧贴点写：`6． 2 ( ) 2`（点后先空格再正文）也是题号（哈三中 Q6），
# 写成 `\s*(?!\d)` 会先把空格吃掉、再看字符，把这种题头误杀。
_PDF_HEAD = re.compile(r"^\s*(\d{1,2})\s*[.．、](?!\d)(?=\s*(?:\S|$))")
# 文本层常把题号并进上一句或大节标题：「…要求的. 1．」「…答题卡… 12．」。
# 只认句末标点后的 1-2 位数字，且数字后不能紧跟数字——「1.5」不是题号。
# 尾部空白不吞进匹配（零宽前瞻）：同一行「18. 14.」才能继续找到后面的真题头。
_PDF_EMBEDDED_HEAD = re.compile(
    r"[。．.；;：:]\s*(\d{1,2})\s*[.．、](?!\d)(?=\s*(?:\S|$))")
# 答案数值常跟在「故答案为：18.」这类冒号语境后，冒号后的数字不是题号。
# 句末标点后的题头仍正常认；只在冒号前是这些提示词时排除。
_ANSWER_VALUE_HEAD = re.compile(
    r"(?:故答案为|答案为|答案|故选|应选|故填)\s*[：:]\s*$")
# 卷首说明与页眉页脚：这些行也常带「1. 2. 3.」，但都不是题。
_PDF_INSTRUCTION = re.compile(
    r"答题卡|答题前|答卷前|考试结束|考生|考场|座位号|注意事项|绝密|启用前|"
    r"回答选择题时|姓名|班级|考号|准考证|密封线|本试卷共")
# 大题说明常被 PDFium 并进第一道题的 block：「二、多项选择题：本大题共 4 小题…
# 9. …」。标题词必须排在「选择题」前面（「单项选择题」不能被短词截断）；
# 标题后允许跟冒号说明或括号说明，但必须是整行标题起头，不能把普通正文当标题。
_SECTION_TYPES = (r"(?:单项选择题|多项选择题|不定项选择题|单选题|多选题|选择题|"
                  r"填空题|解答题|证明题|计算题|应用题)")
_PDF_SECTION = re.compile(
    r"^\s*(?:[一二三四五六七八九十]{1,2}\s*[、.．]\s*" + _SECTION_TYPES +
    # 括号说明常被文本层折到第二行（「…只有一」/「项是符合题目要求的）」），
    # 只要标题类型后紧跟左括号就认，绝不强求同一行里看到右括号。
    r"(?:\s*[：:][^\n]*|\s*[（(][^\n]*|\s*$)"
    r"|第\s*[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ一二三四五六七八九十\d]+\s*卷"
    r"(?:\s*[（(][^）)]*[）)])?\s*$)")
# 跨页后的说明碎片：上一页只留下「…要求，全部选对的得 6 分…」这类半截说明，
# 没有「二、多项选择题」标题起头。只在这里认，不拿去过滤正文。
_INSTRUCTION_FRAGMENT = re.compile(
    r"全部选对|部分选对|有选错|选错得|得\s*\d+\s*分|每小题\s*\d+\s*分|"
    r"本大题共|本题共")
# 「第 N 页」式页脚：括号、斜杠、逗号、空白四种连接都认。真实素材里
# 「第 1页，共 4 页」（全角逗号、无括号）常见，只认括号/斜杠会整条漏掉。
_PDF_FOOTER = re.compile(
    r"第\s*\d+\s*页\s*(?:[（(]\s*共\s*\d+\s*页\s*[）)]?|[/／,，、]?\s*共\s*\d+\s*页)")
# 卷商水印/站点角标：常以独立短行压在页脚或正文上，既不是题干也不是页脚。
# 不能只按「页边带」剔，竖排水印会横穿正文（B-006 第 22 题解析页实测）。
_PDF_WATERMARK = re.compile(
    r"蜜蜂试卷|学科网|黑龙江考试资讯?|考试资讯|龙考网|启考网|试卷网|真题网|"
    r"试题网|题库|版权所有")
_BARE_WATERMARK = re.compile(r"^\s*资讯\s*$")
# 文本层偶尔把题号与点拆成两行：「17」独占一行，下一行才以「. 已知…」开头。
# 只在这种「窄纯数字 + 紧邻点起行」组合上合并，避免把分式分子当成题号。
_SPLIT_HEAD_NUMBER = re.compile(r"^\s*(\d{1,2})\s*$")
_SPLIT_HEAD_TAIL = re.compile(r"^\s*[.．、]\s*\S")
# 同一 block 里被并进来的题号：只认句末/分号/冒号/顿号后的 1-2 位数字，
# 且数字后不能紧跟数字。用它把「上一题尾巴 + 下一题题号」拆成行级片段。
_EMBEDDED_HEAD_ALL = re.compile(
    r"(?<=[。．.；;：:])\s*(\d{1,2})\s*[.．、](?!\d)(?=\s*(?:\S|$))")
# 解析/答案碎片：不适用于「同 block 拆出的片段免缩进」这条捷径，
# 否则答案页里混在行中的「18.」会绕过左沿校验冒出来。
_ANSWER_FRAGMENT = re.compile(
    r"【(?:答案|解析|分析|详解|解答|点评)】|故答案为|答案为|故选|应选|故填")
# 大题标题/说明作为硬边界时，不拿「一、」这种普通行首去误伤正文。
_SECTION_START = re.compile(
    r"[一二三四五六七八九十]{1,2}\s*[、.．]|第\s*[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ一二三四五六七八九十\d]+\s*卷")
_REGION_TEXT_LIMIT = 2000
_REGION_LABEL_LIMIT = 48
# 题块上下各留一点呼吸位；相邻题之间至少留 5pt（约 14 像素 @200dpi），
# 绿框不再首尾相接，老师不会把下一题的选项误看成这一题的。
_HEAD_PAD_PT = 1.5
# 「跨题大块」（斜排水印、装饰章）的行高下限：既是页面中位行高的倍数，
# 又得占住页高这一成——真水印实测占 30%–58%，同排公式堆叠最高只到 9%，
# 两条一起卡才不会把「又高又真同排」的公式行筛掉。
_HEAD_BLOCK_FACTOR = 2.0
_HEAD_BLOCK_PAGE_RATIO = 0.1
# 2-up 分栏支路的坐标是 #2UP-CUT 的验收基线（docs/handoff/receipts/2up-cut.md），
# 分栏切块时沿用分栏前的题头上沿口径，水印判据只在整页单栏路生效。
_IN_COLUMN = contextvars.ContextVar("jzo_region_in_column", default=False)
_REGION_GAP_PT = 5.0
# 题号行必须贴正文左沿：分式「1/9. 已知…」的分母会以「9.」落成一行，
# 左沿比正文缩进一大截（B-003 第 3 页实测差 170pt），不能当第 9 题。
_HEAD_LEFT_TOL_PT = 48.0
# OCR 行链的坐标本身就是页面像素（page_width==pixel_width）。扫描卷题号行常因
# 页面倾斜/扫描留白整体左移 50–130px（B-038 P1/P3/P5），48px 只够 16pt 会把
# 真题头全挡掉；按 A4 纸宽 595pt 等比放大到像素口径（3000px→约 242px）。
_HEAD_LEFT_TOL_REF_WIDTH = 595.0
# 页底 3% 内的行一律当页脚/角标：竖排水印、裸页码既滤不干净，也不能
# 拿来当末题的下沿（否则框底拖到页脚）。
_BOTTOM_BAND_RATIO = 0.03
_INK_PAD_PX = 6
# 页面图背景是白的；行内只要有明显偏暗的像素就算「有墨」，用于裁掉题块尾部空白。
_INK_TABLE = bytes(0 if value >= 245 else 1 for value in range(256))
# 同一行的词之间留多大缝才算分开（点）。中文字与字之间不补空格。
_WORD_GAP_PT = 0.8
# 上下相邻两行的词，纵向中心差多少以内算同一行（点）；试卷行距远大于它。
_WORD_LINE_TOL_PT = 7.5
# 词的底边比正文基线高出多少就算上标；低于多少就算下标（点）。
_SCRIPT_SHIFT_PT = 1.5
# PDFium 偶尔把页脚裸页码和底边水印塞进同一条「行」：同一行内纵向跳变
# 超过这个距离、且后一段整段是 1-3 位纯数字，就拆成两行。
_LINE_JUMP_PT = 7.5


def _pdf_page_regions(page: Any, pixel_width: int, pixel_height: int, *,
                      ink_rows: bytearray | None = None,
                      first_page: bool = False,
                      words: Any = None,
                      lines: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """一页 PDF → 题块清单（页面图像素坐标）；文本层读不出来就当没有。

    ``lines`` 可由上层先扫全卷、剥离页眉页脚后传进来；不传才现读。
    ``words`` 可以是词清单，也可以是按需返回词清单的函数——只在某一行真有
    读不出的字形时才会被调用。
    """
    try:
        page_width, page_height = (float(value) for value in page.get_size())
        if lines is None:
            lines = _pdf_text_lines(page)
    except Exception:  # noqa: BLE001 - 文本层坏了只影响自动框，不影响页图
        return []
    return _question_regions(lines, page_width, page_height, pixel_width, pixel_height,
                             ink_rows=ink_rows, first_page=first_page, words=words)


def _pdf_text_lines(page: Any, want_boxes: bool = False) -> list[dict[str, Any]]:
    """按 PDFium 给出的换行符切行，并记下每行的点坐标包围盒。

    ``missing`` 记这一行有多少个读不出字的字形（常见于没有 ToUnicode 的
    数学字体）：这些字形的包围盒照样算进行宽，否则带公式的行会被裁窄。
    ``want_boxes`` 时另记 ``char_boxes``：行内每个可读字（含箭头绑定 run）
    的 (文本起, 文本止, 左, 右)，供行内公式回填找插入缝；同时记
    ``missing_boxes``（每个无映射字形的页面点包围盒），纯缺字行也会以
    ``text=""`` 保留，供缺字公式图检测按行取坐标。默认不记。
    """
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
                    # marks 记的是 chars 元素下标；换算成 strip 后文本区间。
                    offsets, width = [], 0
                    for piece in chars:
                        offsets.append(width)
                        width += len(piece)
                    lead = width - len(joined.lstrip())
                    line["char_boxes"] = [
                        (offsets[i] - lead, offsets[i] + n - lead, l, r)
                        for i, n, l, r, _t, _b in marks
                        if lead <= offsets[i] and offsets[i] + n <= lead + len(text)]
                    # 行内每个字的纵向包围盒：同一 block 可能并进上一题尾巴、
                    # 大题标题和本题题号，切区域顶时要按题号自己的行取 top。
                    line["char_spans"] = [
                        (offsets[i] - lead, offsets[i] + n - lead,
                         l, r, t, b)
                        for i, n, l, r, t, b in marks
                        if lead <= offsets[i] and offsets[i] + n <= lead + len(text)]
                    line["missing_boxes"] = list(missing_boxes)
                lines.append(line)
            elif want_boxes and missing_boxes and bounds[0] < bounds[2] and bounds[1] < bounds[3]:
                # 纯缺字行（分数分母常独立成行）：没有可读字也要留坐标，
                # 否则上下堆叠的分数簇会缺一半。默认模式仍不产出空行。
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
                # 有框无字的字形：字体里没有 Unicode 映射（数学字母多半如此）。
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
    """一行里所有题号 token：``(段起, 段止, 数字起, 数字止, 题号)``。

    行首题号只认一次；行内题号必须跟在句末标点后，避免把「3.16」或
    「共 20 分」里的数字当题号。冒号后的答案数值与粘连双题头的前一个都不算。
    """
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
    # 片段文本已经变了，行内字区间不再对得上，留给纯文本消费方会错位。
    piece.pop("char_boxes", None)
    piece.pop("char_spans", None)
    if kind == "head":
        piece["head"] = True
    if kind == "section":
        piece["section"] = True
    return piece


def _join_split_heads(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把被文本层拆成「17」+「. 已知…」的题号接回同一行。

    公式排版会把题号数字与点拆到上下两行；不接回去，题号链在 16→18 处断开，
    ``_longest_number_run`` 只留前半段，后面的 18/19 便整块并进 16 题
    （B-003 第 3 页 15–19 实测）。只认窄纯数字行紧邻点起行，分式分子不碰。
    """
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
    """把「上一题尾巴 + 大题标题 + 下一题题号」同 block 拆成行级片段。

    只在题号/标题 token 处切，不按字数猜；切完每段保留自己的 top/bottom，
    区域顶就能落在题号自己的那一行，而不是整个 block 的顶。
    """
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
        # 底边带只剔短小的页码/边注；题干行（尤其页底刚开头的末题题头）即使落进
        # 底部 3% 也是正文，不能当页脚家具吞掉（B-034 第 1 页第 7 题实测）。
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
    """行清单 → 每道题的像素包围盒。

    题号链只取「最长且连续递增」的一段：卷首作答说明也带「1. 2. 3.」，
    先按说明关键词滤掉；首页再从第一个大节标题（如「一、选择题」）之后找题号，
    双保险。内容流顺序不等于纸面顺序，链头之上若有题号正好接得上的孤块，
    再补回链头，页顶不留洞。纵向从本题题号行起、到下一题题号行前留一道缝；
    页尾题块最后按页面图的真实墨迹裁掉尾部空白（有图的地方墨迹会把它留住）。

    页脚不分页数、一律先剔：``_PDF_FOOTER`` 正则与裸页码三判据认出的页脚行
    既不进题干，也借其最高上沿给末题框底定限额（2026-11-20 主公裁决：
    多少页都沿用同一套规则）。
    """
    if not lines or page_width <= 0 or page_height <= 0:
        return []
    if pixel_width <= 0 or pixel_height <= 0:
        return []
    # 2-up 拼版：判出栏缝就左右分栏各自切块；开关一关即回下方全页宽老路。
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
    # 多条页脚时取最高那条的上沿：框底要停在所有页脚之上。
    footer_top = max((line["top"] for line in footer_lines), default=None)
    footer_ids = {id(line) for line in footer_lines}
    content = [line for line in lines if id(line) not in footer_ids]
    content = [line for line in content if not _is_furniture_line(line, page_height)]
    # 先拆同 block 的「上一题尾巴 / 大题标题 / 下一题题号」，再做链和框：
    # 这是页内干净切分的前提，跨页续接随后才判。没有字级纵坐标时按行内
    # 字符比例估题号位置，OCR 行也能落在自己的那一行附近。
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
        # 行首题号还得贴左沿；同 block 拆出来的真题头片段（head）已按 token
        # 定位，不受这条限制。拆出的尾巴/解析碎片不许借 split 绕过缩进校验，
        # 否则「故答案为：18.」「18. 14.」「14. 【答案】」这类碎片会冒成新题。
        if matched and not _PDF_INSTRUCTION.search(text):
            if line.get("split"):
                usable = (bool(line.get("head"))
                          and not _ANSWER_FRAGMENT.search(text))
            else:
                usable = float(line["left"]) - margin_left <= head_left_tol
            if usable:
                heads.append((position, int(matched.group(1))))
                continue
        # 行首没题号时，再看句末/大节标题后是否并着一个题号。这类行常带
        # 「答题卡」等说明词，不能拿行首说明的过滤器把它连带丢掉。
        embedded = next(iter(_drop_double_heads(text, _embedded_heads(text))),
                        None)
        if embedded is not None:
            heads.append((position, embedded[4]))
    run = _longest_number_run(heads)
    # heads 是按 PDF 内容流顺序攒的，不等于纸面自上而下：断在卷首的短链会被
    # 「取最长」直接丢掉，页顶就留个洞（题在，框没了）。链头之上若有题号正好
    # 接得上的孤块，就一条条补回链头。只认紧贴链头的孤立题号，绝不改全局
    # 顺序——双栏页按 top 全局重排会把左右两栏的题号串成假链（实测 14 块掉到 2-3 块）。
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
    # PDF 坐标自页底向上数：末题限额须减缝向下留呼吸位，加缝反而切进末行。
    text_bottom = (footer_top + _REGION_GAP_PT if footer_top is not None
                   else max(0.0, min(line["bottom"] for line in content) - _REGION_GAP_PT))
    # 页脚之下还有水印（B-010 第 4 页「黑龙江考试资讯」压在正文和页脚之间）：
    # 只靠页脚限额会把整页那么高的空白都算进末题，墨迹回收再被水印拉下去。
    # 水印整体位于正文最低行之下时，以它的上沿当末题框底的硬限额。
    if has_watermark:
        content_bottom = min((float(item["bottom"]) for item in content), default=None)
        if content_bottom is not None:
            below = [float(item["top"]) for item in lines
                     if _is_watermark_line(item)
                     and float(item.get("top") or 0) < content_bottom]
            if below:
                text_bottom = max(text_bottom, max(below) + _REGION_GAP_PT)
    # 末题只有文字行时，选项里的函数图象常落在最后一行文字下方；把限额放到
    # 页脚/页底，再按页面真实墨迹回收，图就不会被截成半张（B-001 第 4 题实测）。
    # 有卷商水印时不能这么做：水印墨迹在页底，会让框重新拖到页脚。
    ink_bottom = text_bottom
    if ink_rows is not None and not has_watermark:
        ink_bottom = (footer_top + _REGION_GAP_PT if footer_top is not None
                      else _REGION_GAP_PT)
    page_bottom = ink_bottom

    # 中位行高：正常正文行高两倍以内的都算「同行兄弟」，高出一大截的是
    # 跨题大块。取靠下的中位数，两行页遇到「一行正文 + 一整块水印」时不会
    # 被水印自己抬高中位数。
    heights = sorted(max(0.0, item["top"] - item["bottom"]) for item in content)
    median_height = heights[(len(heights) - 1) // 2] if heights else 0.0
    block_height = median_height * _HEAD_BLOCK_FACTOR
    page_block_height = page_height * _HEAD_BLOCK_PAGE_RATIO
    skip_blocks = not _IN_COLUMN.get()
    # 分节标题/卷头是上一题的硬边界：上一题到标题上沿就收，标题行不进任何题块，
    # 也不许留到下一题题号行前被当成上一题尾巴（B-001 第 14/16 题实测）。
    section_positions = [index for index, item in enumerate(content)
                         if item.get("section")
                         or _PDF_SECTION.match(item["text"])]
    regions: list[dict[str, Any]] = []
    for order, (position, number) in enumerate(run):
        line = content[position]
        # 同一视觉行常被拆成多段：公式行往往比题号行更高。纵向区间与题号行
        # 重叠的行取最高那条的 top，公式上沿才不会在框外；只往重叠行看，
        # 上一题（在题号行上方且不重叠）与下一行（top 更低）都扩不进来。
        # 唯一的坑是跨题大块：斜排水印（「龙考网」）纵向跨半页，和每个题号
        # 行都重叠，认它当同行就把整页题头拉到水印上沿（B-001 第 1 页实测
        # Q3/Q4/Q5 全变 y=831）。行高同时越过两条线（中位行高两倍、页高
        # 一成）的才算大块，不参与扩展：答案页里又高又真同排的公式堆叠
        # 只占页高几个百分点，照老规矩仍把上沿抬起来。
        head_top = line["top"]
        head_center = (line["top"] + line["bottom"]) / 2.0
        for other in content:
            if other is line:
                continue
            overlap = min(other["top"], line["top"]) - max(other["bottom"],
                                                             line["bottom"])
            if overlap <= 0:
                continue
            # 只收同一视觉行的公式碎片：上下相邻的两行即使包围盒轻微重叠，
            # 中心也不该差出一条行高。否则上一行标题会把本题框顶整行抬高
            # （B-001 第 13/14 题、B-002 第 17/18 题实测）。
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
            # 外部工具要是读少了，宁可保留原样，也不让题干凭空掉字。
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
    """相邻题块纵向不许叠：下一题的框沿压进上一题时，把上一题裁到它上方。

    题头行常带公式分栏（如第 14 题的分数式）会向上抬高到上一题的最后一行里，
    只靠「下一题题号行上沿减缝」算框底挡不住（B-001 第 13/14 题实测叠 14px）。
    只处理横向明显重叠的框（同一栏上下题）；左右并排的框互不裁剪。
    """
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
            # 同顶薄框：题号与下一题题号被同一个 block 顶对齐时，薄框是上一题
            # 的行级残片，按阅读顺序留在上面；把下一题的框顶压到它下方，避免
            # 两题共用同一个顶把上一题整行吞掉（B-001 第 13/14 题旧口径）。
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
    """一行词 → 文字；比正文基线高的词补 ``^{}``，低的补 ``_{}``。

    中文与中文之间不补空格（``pdftotext`` 常把一个词拆成几截），中文与
    公式之间补一个空格；上下标紧贴前一个词，不留缝。相邻的上下标并进同一
    对花括号——``^{1}^{2}`` 是非法公式，公式引擎会直接报错。
    """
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
    """把落在题块框里的词按「同一水平线」重新排队，再拼成文字。

    Poppler 的 ``-bbox-layout`` 会把左右并排的选项拆进不同 block，阅读顺序
    并不总是从左到右；这里只信词的坐标：先按纵坐标聚成行，行内再按横坐标
    排，选项就回到 ``A. … B. …`` 的本来次序。
    """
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
    # 墨迹按「大空白」切成几段：页底 3% 一带若出现一段与正文隔开很远的
    # 孤立墨迹（页脚/水印），丢掉那段；扫描卷末题贴着页底排（B-034 Q7）时
    # 墨迹与上方正文连成一段，照常保留，不被固定 3% 页底带砍掉半行。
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
    # 只许往框内收，不许向外扩：相邻两题的墨迹 padding 一旦外溢，
    # 绿框又会首尾叠在一起，正是这次要修掉的样子。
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
