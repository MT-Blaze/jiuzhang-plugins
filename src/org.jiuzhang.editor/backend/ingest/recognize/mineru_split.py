"""整卷 Markdown 拆块（题号切片、答案区截断、解析版同块拆分）。

从 ``mineru_whole`` 拆出：只做纯文本规则，不碰 IO/批库/网络。解析版
（题干+答案+解析同块）按题号保留题干，把【答案】【解析】段拼成带题号的
答案区文本交给 ``intake.solutions`` 回填；真题+独立答案区仍按原口径截断。
"""

from __future__ import annotations

import re

from ..intake.question_head import HEAD_RE

# 答案区标题即停（v1 不解析答案段）：短行内出现这些词就算，不限行首。
_ANSWER_HEAD_KEYS = ("参考答案", "答案与解析", "答案解析", "试题解析", "【答案】")
_ANSWER_HEAD_MAX = 40
# 裸「答案」单行标题（行首命中、尾部 ≤20 字）恢复原 2.27.8 口径。
_ANSWER_HEAD_RE = re.compile(r"^\s*#{0,6}\s*答案[^\n]{0,20}$")
# 答案册卷首标题（B-010 第 22 题尾混入「…数学学科试题答案」）：Markdown 标题行
# 整行以「答案」收尾、且不是题号行，才当答案区起点截断；限长防误伤普通长标题。
_ANSWER_TITLE_RE = re.compile(
    r"^\s*#{1,6}\s+(?!\d{1,3}\s*[.．、:：)）])[^\n]{0,120}?"
    r"(?:参考答案|试题答案|答案)(?:\s*[（(][^）)]{0,8}[）)])?\s*$")
# 小节标题：答案区整段重来时会重复出现同一批（一、单选题 / 四、解答题…）。
# 识别与题型映射只认底座 section_head 这一份（插件经 SDK 门面取用），本模块
# 不另抄标题正则——短写法「单项选择/填空/解答」与全角空格在底座统一收口。
# 整行卷头「# 第Ⅱ卷（共92分）」：跳过，不粘上一题、不触发截断；只认整行纯卷头（可带一个括号说明），带正文的行不动。
_VOLUME_HEAD_RE = re.compile(
    r"^\s*#{0,6}\s*第\s*[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\s*卷(?:\s*[（(][^）)]*[）)])?\s*$")
# 答案速查行：「1-4 BBDA 5-8 DCCA」，容忍全角数字/字母与空格。
_ANSWER_KEY_RE = re.compile(
    r"^\s*[0-9０-９]{1,3}\s*[-—–－~～]\s*[0-9０-９]{1,3}\s*[A-DＡ-Ｄa-d]{2,}")
# 答案区没有标题、直接以 HTML 答案速查表开头（B-054：``<table><tr><td>1</td>…``
# + ``<tr><td>A</td>…``）。不能见到 <table> 就截：题干里的数据表（如 Q15 的
# 函数表）也长这样，必须按答案表的结构特征认。
_HTML_TABLE_START_RE = re.compile(r"^\s*<table\b", re.I)
_TABLE_CHOICE_RE = re.compile(r"^[A-H]{1,8}$")
_TABLE_HEADER_CELLS = {"题号", "答案", "选项", "题"}
_TABLE_FW = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨａｂｃｄｅｆｇｈ",
    "0123456789ABCDEFGHabcdefgh")
# 答案区没有「参考答案」标题、直接以「1.B 【解析】…」重新从 1 编号（B-037 双鸭山）：
# 题号已在前面题面出现过、且小于当前最大题号时，判为答案区起点截断。
_ANSWER_RESTART_RE = re.compile(
    r"^\s*#{0,6}\s*(\d{1,2})\s*[.．、:：]\s*"
    r"(?:[A-H]{1,8}(?![A-Za-z])|【(?:解析|答案|详解|分析)】)")
# 卷首「注意事项：1. … 5. …」「考生注意：1. … 4. …」的编号不是题号（B-030 / B-093
# 实测：说明区的编号被当成 1～5 题，真题 1～N 又因同号被并进第 N 块）。从说明标题
# 开始跳过，直到出现正式大节标题。guards/整卷切题共用这一份（单一来源）。
INSTRUCTION_HEAD_RE = re.compile(
    r"^\s*#{0,6}\s*(?:注意事项|考生注意|考生须知|答题须知|考试须知|答题说明|考试说明|"
    r"试题说明|试卷说明)\s*(?:[:：].*)?$")
_INSTRUCTION_HEAD_RE = INSTRUCTION_HEAD_RE
_MARKER_RE = re.compile(r"^\s*#{1,6}\s*")
# 答案区前重复打印的卷头（B-003 第 17 题尾混入「2024-2025 学年 / 东北师大附中
# 高一年级数学科试卷 / 上学期阶段性考试 / 考试时长：90 分钟 试卷总分：120 分」；
# B-093 第 19 题尾混入「# 牡丹江二中 … / # 数学 / 考生注意： / 1.～4. 说明」）。
# 只在同名小节第二次出现（答案区截断点）前，从最后一题块尾部剥掉连续卷头行。
_COVER_LINE_RE = re.compile(
    r"^(?:#{1,6}\s*)?(?:"
    r".*(?:学年|学期|考试时长|试卷总分|阶段性考试|数学科试卷|命题范围|密封线|准考证号).*"
    r"|.*试卷.*"
    r"|#{1,6}\s*(?:数学|语文|英语|物理|化学|生物|政治|历史|地理)"
    r"(?:试题|试卷|学科试题)?\s*"
    r")$")
# 卷头说明区的编号条目（1.本试卷满分… / 2.答题前… / 3.考生作答时… / 4.本卷命题范围…）：
# 只在答案区截断点前从最后一题块尾部连续剥除，绝不碰正文里的正常编号题/步骤。
_COVER_ITEM_RE = re.compile(
    r"^\s*\d{1,2}\s*[.．、:：]\s*(?:本试卷|本卷|答题前|考生|考试|答卷|请将|"
    r"2B|0\.5|选择题|非选择题|超出答题区域|在试题卷|草稿纸|密封线|准考证号)")
_MD_IMAGE_LINE_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]*\)\s*$")
# 解析版题块内的答案/解析标记：题干到此为止，后面是本题答案/解析。
_ANSWER_MARK_RE = re.compile(
    r"【\s*(?:答案|解析|分析|详解|解答|点评|小问\s*\d+\s*详解)\s*】")
# 解析版常见的粘连题号：MinerU 把「3. 2024年…」写成「3.2024年…」、
# 「20. 已知…」写成「20.1. 已知…」；只补空格/剥掉误粘的小序号，不动正文。
_LOOSE_YEAR_HEAD_RE = re.compile(
    r"^(\s*#{0,6}\s*)(\d{1,3})(\s*[.．、])\s*(?=\d{4}\s*年)")
_LOOSE_DOUBLE_HEAD_RE = re.compile(
    r"^(\s*#{0,6}\s*)(\d{1,3})\s*[.．、]\s*\d{1,2}\s*[.．、]\s*"
    r"(?=(?:已知|函数|若|设|下列|如图|求|某|对于|在|命题|集合|不等式|"
    r"下列说法|下列函数|已知函数|某公司))")
# 同行的下一题题号（B-049 第 8 题被 OCR 粘在第 7 题解析末尾），只在紧邻
# 顺号且后面像题干时拆开，绝不拆普通解析步骤。
_EMBEDDED_NEXT_HEAD_RE = re.compile(
    r"(?:(?<=[。．.!！？?；;])|(?<=\$))\s*(\d{1,3})\s*[.．、]\s*"
    r"(?=(?:已知|函数|若|设|下列|如图|求|某|对于|在|命题|集合|不等式|"
    r"下列说法|下列函数|已知函数|某公司))")


def _has_later_new_head(lines: list[str], start: int,
                        seen: set[int]) -> bool:
    """截断点之后是否还有没见过的题号行：有就是「题干+答案解析」解析版。"""
    top = max(seen) if seen else 0
    for line in lines[start:]:
        match = HEAD_RE.match(line)
        if not match:
            glued = _EMBEDDED_NEXT_HEAD_RE.search(line)
            if glued:
                number = int(glued.group(1))
                if number > 0 and number not in seen:
                    return True
            continue
        raw = match.group(1) or match.group(2)
        number = int(raw) if raw else 0
        restart = _ANSWER_RESTART_RE.match(line)
        if restart and number <= top:
            continue  # 「1. A …」是答案区重新从 1 编号，不是新题
        if number > 0 and number not in seen:
            return True
    return False


def _collapse_repeated_marker(line: str) -> str:
    """同一行 OCR 重复吐出「【分析】前段【分析】前段+续文」时合并成一份。

    只在后一段以前一段原文开头（重叠复写）时动手；真正两组不同标记不碰，
    仍交给归属校验拒收。
    """
    for key in ("答案", "解析", "分析", "详解", "解答", "点评"):
        marker = "【%s】" % key
        while line.count(marker) > 1:
            first = line.find(marker)
            second = line.find(marker, first + len(marker))
            between = line[first + len(marker):second]
            after = line[second + len(marker):]
            head = between.strip()
            body = after.strip()
            if not head or not body:
                break
            if body.startswith(head):
                line = line[:second] + after.lstrip()[len(head):]
            elif head.startswith(body):
                line = line[:second]
            else:
                break
    return line


def _split_block_answer(text: str) -> tuple[str, str]:
    """解析版题块 → (题干, 答案解析原文)；没有解析标记整块算题干。"""
    match = _ANSWER_MARK_RE.search(text)
    if not match:
        return text.strip(), ""
    answer = "\n".join(_collapse_repeated_marker(part)
                       for part in text[match.start():].strip().split("\n"))
    return text[:match.start()].rstrip(), answer


def _trim_trailing_cover(lines: list[str]) -> None:
    """删掉最后一题块尾部误粘的重复卷头/说明区行；至少命中两条或带标题才动手。"""
    index = len(lines) - 1
    cover = 0
    saw_heading = False
    saw_instruction_line = False
    while index >= 0:
        stripped = lines[index].strip()
        if not stripped:
            index -= 1
            continue
        if INSTRUCTION_HEAD_RE.match(stripped):
            cover += 1
            saw_instruction_line = True
            if stripped.startswith("#"):
                saw_heading = True
            index -= 1
            continue
        if _COVER_ITEM_RE.match(stripped):
            cover += 1
            saw_instruction_line = True
            index -= 1
            continue
        if _COVER_LINE_RE.match(stripped):
            cover += 1
            if stripped.startswith("#"):
                saw_heading = True
            index -= 1
            continue
        if saw_instruction_line and _MD_IMAGE_LINE_RE.match(stripped):
            # 说明区里夹带的示意图/二维码（B-093 第 1 条说明后）随卷头一起剥掉。
            cover += 1
            index -= 1
            continue
        break
    if cover >= 2 or (cover >= 1 and saw_heading):
        del lines[index + 1:]
        while lines and not lines[-1].strip():
            lines.pop()


def _section_of(line: str) -> tuple[str, str]:
    """一行 → (契约题型, 重复检测键)；不是大题标题回 ("", "")。

    题型映射走 ``jzo_plugin_sdk.content.question_text`` 门面，与落库收口同一份
    ``section_head``；这里只额外带上标题编号（一/二/三…）做「答案区同名小节
    第二次出现」的截断判据。
    """
    text = _MARKER_RE.sub("", str(line or "")).strip()
    if not text:
        return "", ""
    from jzo_plugin_sdk.content import question_text

    label = ""
    if question_text.is_section_head(text):
        kind = question_text.section_kind(text)
    else:
        # 括号编号的大题标题（B-038「## (二)多项选择题（共4小题…）」）底座
        # section_head 不认；转成「二、多项选择题」再问同一份题型映射。
        paren = re.match(
            r"^[（(]\s*([一二三四五六七八九十]{1,2})\s*[)）]\s*"
            r"(单项选择题|多项选择题|不定项选择题|单选题|多选题|选择题|"
            r"填空题|解答题|证明题|单项选择|多项选择|不定项选择|选择|填空|解答|证明)",
            text)
        if not paren:
            return "", ""
        label = "(" + paren.group(1) + ")"
        kind = question_text.section_kind(paren.group(1) + "、" + paren.group(2))
    if not kind:
        return "", ""
    # 新高考卷常写「二、选择题：…有多项符合题目要求」：section_head 只看标题词
    # 会归单选，说明文字已明确多选，按多选收（B-037 第 9/10 题）。
    if kind == "single_choice" and ("多项符合" in text or "有多项" in text
                                    or "部分选对" in text):
        kind = "multiple_choice"
    head = re.match(r"([一二三四五六七八九十]{1,2})", text)
    if not label:
        label = head.group(1) if head else text[:4]
    return kind, label + "|" + kind


def _table_cell_token(cell: str) -> str:
    return str(cell or "").translate(_TABLE_FW).strip(" .．、:：").lstrip("#")


def _looks_like_answer_table(rows: list[list[str]]) -> bool:
    """像答案速查表才算截断起点：显式「题号/答案」表头，或题号行+A-H 选项行。

    题干数据表（如 B-054 Q15 的 ``$2x-\\frac{\\pi}{6}$`` 函数表）首行不是题号、
    次行也不是选项字母，不会被误当答案区。口径与 ``intake.solutions`` 的 HTML
    答案表解析共用 ``_table_answer_pairs``，单列/多列表都认同一套结构。
    """
    from ..intake import solutions as intake_solutions

    pairs = intake_solutions._table_answer_pairs(rows)
    if not pairs:
        return False
    cleaned = [[str(cell or "").strip() for cell in row] for row in rows or []
               if row]
    header_cells = set()
    if cleaned:
        header_cells.update(cleaned[0])
        header_cells.update(row[0] for row in cleaned if row)
    if any(_table_cell_token(cell) in _TABLE_HEADER_CELLS
           for cell in header_cells):
        return True
    if len(pairs) < 2:
        return False
    numbers = [int(number) for number, _value in pairs]
    if len(numbers) != len(set(numbers)):
        return False
    if any(right <= left for left, right in zip(numbers, numbers[1:])):
        return False
    values = [_table_cell_token(value).upper() for _number, value in pairs]
    return all(_TABLE_CHOICE_RE.match(value) for value in values)


def _answer_table_at(lines: list[str], index: int) -> bool:
    """``lines[index]`` 起是否以一张完整 HTML 答案速查表开头。"""
    from ..intake import solutions as intake_solutions
    from ..intake import tables as intake_tables

    if not _HTML_TABLE_START_RE.match(lines[index]):
        return False
    chunks = [lines[index]]
    cursor = index + 1
    while "</table" not in chunks[-1].lower() and cursor < len(lines):
        chunks.append(lines[cursor])
        cursor += 1
    text = "\n".join(chunks)
    for match in intake_solutions._HTML_TABLE_RE.finditer(text):
        if _looks_like_answer_table(intake_tables._rows_of(match.group(1))):
            return True
    return False


def split_with_tail_kinds(
        markdown: str) -> tuple[list[tuple[int, str, str]], str]:
    """整卷 Markdown → ([(题号, 块文本, 大题题型)], 截断点之后的原始行)。

    扫块时跟踪当前大题标题：标题行本身不并进题干，只把题型作为该段题目的
    权威判据带下去（单选/多选/填空/解答/证明）。没有标题的段落题型回空串，
    由 ``_document`` 退回按选项/作答位/正文特征判断。答案区截断口径与
    :func:`split_with_tail` 完全一致。
    """
    blocks: list[tuple[int, list[str], str]] = []
    seen: set[int] = set()
    sections: set[str] = set()
    current_kind = ""
    lines = str(markdown or "").split("\n")
    cut = len(lines)
    in_instructions = False
    inline_mode = False
    index = 0
    while index < len(lines):
        line = lines[index]
        text = line.strip()
        if not in_instructions and _INSTRUCTION_HEAD_RE.match(text):
            in_instructions = True
            index += 1
            continue
        if in_instructions:
            # 正式大节标题才结束说明区；说明区里的 1./2./3. 都不是题号。
            kind_instr, _title_instr = _section_of(line)
            if not kind_instr:
                index += 1
                continue
            in_instructions = False
        if blocks:
            glued = _EMBEDDED_NEXT_HEAD_RE.search(line)
            if glued:
                candidate = int(glued.group(1))
                if candidate == max(seen) + 1 and candidate not in seen:
                    lines[index] = line[:glued.start(1)].rstrip()
                    lines.insert(index + 1, line[glued.start(1):])
                    line = lines[index]
                    text = line.strip()
        if not HEAD_RE.match(line):
            year = _LOOSE_YEAR_HEAD_RE.match(line)
            if year:
                line = year.group(1) + year.group(2) + year.group(3) + " " \
                    + line[year.end():]
                lines[index] = line
                text = line.strip()
            else:
                double = _LOOSE_DOUBLE_HEAD_RE.match(line)
                if double:
                    line = double.group(1) + double.group(2) + ". " \
                        + line[double.end():]
                    lines[index] = line
                    text = line.strip()
        if (len(_MARKER_RE.sub("", text)) <= _ANSWER_HEAD_MAX
                and any(key in text for key in _ANSWER_HEAD_KEYS)):
            only_inline = "【答案】" in text and not any(
                key in text for key in ("参考答案", "答案与解析", "答案解析",
                                        "试题解析"))
            if only_inline and blocks and (
                    inline_mode or _has_later_new_head(lines, index + 1, seen)):
                # 题干+答案+解析同块排版：这里的【答案】属于当前题，不是答案区起点。
                inline_mode = True
            else:
                cut = index
                break
        if _ANSWER_HEAD_RE.match(text):
            cut = index
            break
        if _ANSWER_TITLE_RE.match(text):
            cut = index
            break
        if _ANSWER_KEY_RE.match(line):
            cut = index
            break
        if _answer_table_at(lines, index):
            cut = index
            break
        if _VOLUME_HEAD_RE.match(line):
            index += 1
            continue
        restart = _ANSWER_RESTART_RE.match(line)
        if restart and blocks:
            restart_no = int(restart.group(1))
            if max(seen) > restart_no:
                cut = index
                break
        kind, title = _section_of(line)
        if kind:
            if title in sections:  # 同名小节第二次出现＝答案区从头再来
                if blocks:
                    _trim_trailing_cover(blocks[-1][1])
                cut = index
                break
            sections.add(title)
            current_kind = kind
            index += 1
            continue
        match = HEAD_RE.match(line)
        if match:
            raw_number = match.group(1) or match.group(2)
            number = int(raw_number) if raw_number else 0
            if number < 1:
                if blocks:
                    blocks[-1][1].append(line)
                index += 1
                continue
            if (number in seen and number == 1 and seen
                    and max(seen) == 10 and 11 not in seen):
                # OCR 把第 11 题读成「1. 下列说法…」（B-052）：同号且紧跟第 10 题。
                rest = HEAD_RE.sub("", line, count=1).strip()
                if len(rest) >= 4 and re.match(r"[\u4e00-\u9fff]", rest):
                    number = 11
            if number in seen:  # 同号重复（分节重启/答案区漏截）续进当前题
                blocks[-1][1].append(line)
                index += 1
                continue
            seen.add(number)
            blocks.append((number, [_MARKER_RE.sub("", line, count=1)],
                           current_kind))
        elif blocks:
            blocks[-1][1].append(line)
        index += 1
    parsed: list[tuple[int, str, str]] = []
    inline_answers: list[str] = []
    for number, body, kind in blocks:
        full = "\n".join(body).strip()
        if not full:
            continue
        stem, answer = _split_block_answer(full)
        if answer:
            inline_answers.append("%d. %s" % (number, answer))
            if not HEAD_RE.sub("", stem, count=1).strip():
                continue  # 纯答案/解析块：没有题干，不进题单，只留作答案原文
        if stem.strip():
            parsed.append((number, stem.strip(), kind))
    tail_parts = list(inline_answers)
    original_tail = "\n".join(lines[cut:]).strip() if cut < len(lines) else ""
    if original_tail:
        tail_parts.append(original_tail)
    return parsed, "\n\n".join(tail_parts)


def split_with_tail(markdown: str) -> tuple[list[tuple[int, str]], str]:
    """整卷 Markdown → ([(题号, 块文本)], 截断点之后的原始行)。

    题块切法与 ``split_markdown`` 完全同一条；答案区标题/速查行触发截断时，
    截断点（含）之后的原文按行拼成 tail，交给答案回填解析。
    """
    parsed, tail = split_with_tail_kinds(markdown)
    return [(number, text) for number, text, _kind in parsed], tail


def split_markdown(markdown: str) -> list[tuple[int, str]]:
    """整卷 Markdown → [(题号, 块文本)]；遇答案区截断，块内一字不动。"""
    return split_with_tail(markdown)[0]
