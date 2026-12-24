"""裸数学保守包 ``$...$``：只补没有公式定界符的中文题面与纯数学选项。

识别/文字直取的成品在入库前过这一遍：已有 ``$...$`` / ``$$...$$`` 段只做
标点口径归一（句读外移、坐标折半角、简单并列拆分），不改公式本体；段外 gap
才补包装。中文 gap 只包 1～2 个大写拉丁变量（``O``、``BD``）与裸坐标
（``点(1,2)处``）；无中文 gap 若是纯数学内容整段包，顶层并列的简单项逐项成式
（``A, C, C_1, A_1`` → ``$A$，$C$，$C_1$，$A_1$``），裸坐标整段成式。
``\\fillin`` / ``\\paren`` 作答位、URL、Markdown 链接目标原样保留，只包装它们
之间的普通文本；其余反斜杠命令所在的片段整片跳过，避免把
``\\triangle ABC`` 或整串选项包坏。
"""

from __future__ import annotations

import re

from jzo_plugin_sdk.content import latex_style_dict, math_terms

# 题干/选项/解析里的图片块（Markdown 图片 / HTML img / 识别占位）。它们不是公式，
# 一个字符都不许包进 $...$：旧链路曾把 ``![](path)`` 包成 ``$![](path)$``，渲染端
# 只能当公式源码原样露出。识别占位 ``@@JZOIMG<n>@@`` 也按图块保护。
_IMAGE_BLOCK = (
    r"!\[[^\]]*\]\([^)]*\)"
    r"|<img\b[^>]*>"
    r"|@@JZOIMG\d+@@"
)
_IMAGE_BLOCK_RE = re.compile(_IMAGE_BLOCK, re.I)
# 表格整段保护：HTML 表格先由 ``tables.convert_html_tables`` 换成 tabular；
# 转换失败留下的 HTML 表格也整段原样，绝不把 ``<td>`` 包进 ``$...$``。
_TABLE_BLOCK = r"\\begin\{tabular\}[\s\S]*?\\end\{tabular\}|<table\b[\s\S]*?</table\s*>"
# 已归一的小问标号（全角括号 + Unicode 罗马数字）：纯正文，绝不再包进 $...$。
_ROMAN_LABEL = r"（[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]）"
# 原样保留的受保护片段：表格、作答位命令（可选 * 与可选 [...]/{..} 参数）、
# 图片块、URL、Markdown 链接目标、小问标号。
_PROTECTED = re.compile(
    _TABLE_BLOCK +
    r"|\\(?:fillin|paren)(?![A-Za-z])\*?(?:\[[^\[\]]*\]|\{[^{}]*\})?"
    r"|" + _IMAGE_BLOCK +
    r"|" + _ROMAN_LABEL +
    r"|https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
    r"|\]\([^()]*\)",
    re.I,
)
# 普通片段里出现这些就整片跳过：其余反斜杠命令、漏网 URL、残缺 Markdown 图片/链接。
_SKIP_SEG = re.compile(r"\\|https?://|\]\(|!\[|@@JZOIMG")
# 中文：基本汉字块足够覆盖题干里的中文。
_CJK = re.compile(r"[\u4e00-\u9fff]")
# 中文段里的裸变量：1～2 个大写字母（A/AB），或孤立的小写单字母（求 m 的取值范围、
# 求a的值）。两侧不贴字母/数字/下划线/反斜杠/撇号/连字符，英文单词里的字母不算。
_VAR_WORD = re.compile(
    r"(?<![A-Za-z0-9_\\'’-])((?:[A-Z]{1,2})|(?:[a-z]))(?![A-Za-z0-9_'’-])"
)
# 集合关系式：两个及以上简单操作数用 ∈/⊆/∩/∪ 这类符号连起来（``x∈A``、``A∩B``）。
# 只认 ASCII/希腊字母、数字、∞ 与常见上下标，中文与反斜杠一律不碰。
_SET_OPERAND = r"[A-Za-z0-9\u0370-\u03ff∞][A-Za-z0-9\u0370-\u03ff∞_^{}'′*]*"
# 区间也可作为集合关系式的端点：``x∈(0,1]``、``A∩[0,1)``。
_SET_ATOM = r"(?:" + _SET_OPERAND + r"|[\(\[](?:[^()\[\]\s]+)[\)\]])"
_SET_EXPR = re.compile(
    r"(?<![A-Za-z0-9_$\\])(" + _SET_ATOM
    + r"(?:\s*[∈∉⊆⊂⊇⊃∩∪∖∁]\s*" + _SET_ATOM + r")+)(?![A-Za-z0-9_$\\])")
# Unicode 上标字符（``2⁵``、``2ⁿ``）与脚本后缀：识别后统一折成 ``^{...}``。
_UNICODE_SUPER = "⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ⁺⁻⁼⁽⁾"
_SCRIPT_SUFFIX = (
    r"(?:(?:[_^](?:\{[^{}]*\}|[A-Za-z0-9]))|[" + _UNICODE_SUPER + r"]+)*")
# 关系链（方程/不等式）：至少一个 = < > ≤ ≥ ≠ ≈ 把两个数学项连起来。
# 项只认数字、单字母/函数名（可带上下标）、函数调用 f(x)、方括号 [x]，
# 算术 +-−*/ 连接；中文与反斜杠一律不进来，保证只包片段、不吞叙述。
_REL_ATOM = (
    r"(?:[A-Za-z\u0370-\u03ff][A-Za-z0-9\u0370-\u03ff]*"
    + _SCRIPT_SUFFIX +
    r"[A-Za-z]?"
    r"(?:\s*\([^()\u4e00-\u9fff]*\))?"
    r"|[+\-−]?\d+(?:\.\d+)?" + _SCRIPT_SUFFIX +
    r"|\[[^\[\]\u4e00-\u9fff]*\])")
_REL_TERM = _REL_ATOM + r"(?:\s*[+\-−*/×÷·]\s*" + _REL_ATOM + r")*"
# 两侧只挡 ASCII 字母/数字/下划线：中文紧贴也算边界（``得出f(x)=x-[x]的图象``）。
_REL_EXPR = re.compile(
    r"(?<![A-Za-z0-9_$\\])(" + _REL_TERM
    + r"(?:\s*[=<>≤≥≠≈∈∉]\s*" + _REL_TERM + r")+)(?![A-Za-z0-9_$\\])")
# 裸函数记号：``f(x)``、``g_1(x)``、``log_a(1+x)``、``sin(2x)``；
# 括号内只认 ASCII 数学字符，中文一出现就不算函数式。
_FUNC_NAME = r"(?:arcsin|arccos|arctan|log|ln|lg|sin|cos|tan|cot|sec|csc|[A-Za-z])"
_FUNC_CALL = re.compile(
    r"(?<![A-Za-z0-9_$\\])" + _FUNC_NAME
    + r"(?:[_^](?:\{[^{}\u4e00-\u9fff]*\}|[A-Za-z0-9]))?"
    + r"\([^()\\\u4e00-\u9fff]*\)(?!\$)")
# 裸上下标变量：``x^2``、``a_1``、``C_1``、``2^{n-1}``——单项带上下标。
_SUBSUP_VAR = re.compile(
    r"(?<![A-Za-z0-9_$\\])([A-Za-z0-9]+[_^](?:\{[^{}\u4e00-\u9fff]*\}|[A-Za-z0-9]))"
    r"(?![A-Za-z0-9_])")
# Unicode 上标表达式：``2ⁿ-1``、``x²``；未带关系符也能识别。
_SCRIPT_EXPR = re.compile(
    r"(?<![A-Za-z0-9_$\\])([A-Za-z0-9]+[" + _UNICODE_SUPER + r"]+"
    r"(?:\s*[+\-−×÷*/]\s*[A-Za-z0-9]+)*)(?![A-Za-z0-9_$\\])")
# 内联选项角标：A. / B、 / C） 这类，出现就说明这段是整串选项，不整段包。
_OPTION_LABEL = re.compile(r"[A-HＡ-Ｈ]\s*[.．、:：)）]")
# 公式特征：至少有一个字母或希腊字母；纯数字（选项「1」「2」）不算公式，保持原文。
_MATH_LETTER = re.compile(r"[A-Za-z\u0370-\u03ff]")
# 纯数字等式/不等式（``2-1=1``、``32×(1+2+3)=672``）也算公式信号。
_MATH_RELATION = re.compile(r"[=<>≤≥≠≈]")
_MATH_SCRIPT = re.compile(r"[0-9A-Za-z][_^]")
_MATH_DIGIT_OR_LETTER = re.compile(r"[0-9A-Za-z]")


def _has_plain_math_signal(core: str) -> bool:
    """非中文无公式段是否值得整段包：字母、集合花括号、等式或上下标。"""
    if _MATH_LETTER.search(core) or "\\{" in core:
        return True
    if _MATH_RELATION.search(core) and _MATH_DIGIT_OR_LETTER.search(core):
        return True
    return bool(_MATH_SCRIPT.search(core))


def _wrap_vars(text: str, offset: int, length: int,
               left_block: bool, right_block: bool) -> str:
    """包裸变量（大写 1～2 字母与小写单字母）；紧贴相邻数学段且会拼出 ``$$`` 的两端不包。"""

    def replace(match: re.Match[str]) -> str:
        start, end = offset + match.start(), offset + match.end()
        if (start == 0 and left_block) or (end == length and right_block):
            return match.group(1)
        return "$" + match.group(1) + "$"

    return _VAR_WORD.sub(replace, text)


# 公式边界上的 ASCII 句读折成全角：math 内保持半角，公式外中文正文用全角。
_BOUNDARY_PUNCT = {",": "，", ".": "。", ":": "：", ";": "；",
                   "?": "？", "!": "！"}
# 普通文本段两端的句读（中英文）：包公式前先摘到 $...$ 外面，不包进数学段。
_PLAIN_BOUNDARY_PUNCT = frozenset("，。；：、！？,.;:!?")


def _fullwidth_boundary(text: str, after_math: bool, before_math: bool) -> str:
    """紧贴公式一侧的 ASCII 句读改成全角；旁有空格则不视为紧贴。"""
    if not text:
        return text
    if after_math and text[0] in _BOUNDARY_PUNCT:
        text = _BOUNDARY_PUNCT[text[0]] + text[1:]
    if before_math and text[-1] in _BOUNDARY_PUNCT:
        text = text[:-1] + _BOUNDARY_PUNCT[text[-1]]
    return text


def _math_spans(segment: str) -> list[tuple[int, int, str]]:
    """普通中文片段里的数学 span：裸坐标、区间、集合字面量、集合关系式等。

    返回 ``(起, 止, 规范文本)``，按起点排序；重叠时保留先出现（更长）的那一段。
    """
    candidates: list[tuple[int, int, str]] = []
    for start, end in math_terms.coordinate_spans(segment):
        candidates.append((start, end,
                           math_terms.normalize_coordinate(segment[start:end]) or
                           segment[start:end]))
    for start, end in math_terms.interval_spans(segment):
        normalized = math_terms.normalize_interval(segment[start:end])
        if normalized:
            candidates.append((start, end, normalized))
    for start, end in math_terms.set_literal_spans(segment):
        normalized = math_terms.normalize_set_literal(segment[start:end])
        if normalized:
            candidates.append((start, end, normalized))
    for match in _SET_EXPR.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(1).strip()))
    for match in _REL_EXPR.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(1).strip()))
    for match in _SCRIPT_EXPR.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(1).strip()))
    for match in _FUNC_CALL.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(0).strip()))
    for match in _SUBSUP_VAR.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(1).strip()))
    # 中文 gap 里的匹配文本也要做上标折叠（``2ⁿ-1`` → ``2^{n}-1``）与集合转义。
    candidates = [(start, end, math_terms.normalize_math_content(value))
                  for start, end, value in candidates]
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    spans: list[tuple[int, int, str]] = []
    for start, end, text in candidates:
        if spans and start < spans[-1][1]:
            continue
        spans.append((start, end, text))
    return spans


def _wrap_cjk(segment: str, left_block: bool, right_block: bool) -> str:
    """中文片段：裸坐标、区间、集合关系式整段包，其余只包 1～2 个大写变量。"""
    pieces: list[str] = []
    cursor = 0
    for start, end, value in _math_spans(segment):
        pieces.append(_wrap_vars(
            segment[cursor:start], cursor, len(segment), left_block, right_block
        ))
        if (start == 0 and left_block) or (end == len(segment) and right_block):
            pieces.append(segment[start:end])
        else:
            pieces.append("$" + value + "$")
        cursor = end
    pieces.append(_wrap_vars(
        segment[cursor:], cursor, len(segment), left_block, right_block
    ))
    return "".join(pieces)


def _wrap_plain(segment: str, left_math: bool, right_math: bool) -> str:
    """包装一段不含受保护片段的普通文本。

    ``left_math`` / ``right_math`` 表示该段紧贴前/后数学段（中间没有受保护片段）；
    若插入的 ``$`` 会与相邻数学段的 ``$`` 直接相接（中间没有空白），就放弃那一侧，
    避免拼出 ``$$``。
    """
    if not segment or _SKIP_SEG.search(segment):
        return segment
    # 换行是硬边界：行内公式绝不能跨行包成 ``$…\n…$``（会配错后面所有定界符）。
    if "\n" in segment or "\r" in segment:
        return "".join(
            piece if piece in ("\n", "\r\n")
            else _wrap_plain(piece, left_math, right_math)
            for piece in re.split(r"(\r?\n)", segment)
        )
    lead = segment[: len(segment) - len(segment.lstrip())]
    trail = segment[len(segment.rstrip()):]
    left_block = left_math and not lead
    right_block = right_math and not trail
    if _CJK.search(segment):
        return _wrap_cjk(segment, left_block, right_block)
    core = segment.strip()
    if not core or left_block or right_block:
        return segment
    if _OPTION_LABEL.search(core):
        return segment
    # 中文句读不属于公式本体，留在 $...$ 外面：
    # ``，DB = 3，`` → ``，$DB = 3$，``，不能包成 ``$，DB = 3，$``。
    # 否则公式内外 $ 相邻（``$ $，``）时会被后续定界修补误合并，配对错位少一个 $。
    left_punct = ""
    while core and core[0] in _PLAIN_BOUNDARY_PUNCT:
        left_punct += _BOUNDARY_PUNCT.get(core[0], core[0])
        core = core[1:].lstrip()
    right_punct = ""
    while core and core[-1] in _PLAIN_BOUNDARY_PUNCT:
        right_punct = _BOUNDARY_PUNCT.get(core[-1], core[-1]) + right_punct
        core = core[:-1].rstrip()
    if not core:
        return segment
    core, tail = math_terms.split_sentence_tail(core)
    if not core:
        return segment
    # 裸集合花括号补转义、Unicode 上标折 ^{...}；普通中文数字/日期/题号无变化。
    core = math_terms.normalize_math_content(core)
    interval = math_terms.normalize_interval(core)
    if interval:
        return lead + left_punct + "$" + interval + "$" + right_punct + tail + trail
    coord = math_terms.normalize_coordinate(core)
    if coord:
        return lead + left_punct + "$" + coord + "$" + right_punct + tail + trail
    parts = math_terms.split_parallel(core)
    if parts:
        return (lead + left_punct + "，".join("$" + part + "$" for part in parts)
                + right_punct + tail + trail)
    if not _has_plain_math_signal(core):
        return segment
    return lead + left_punct + "$" + core + "$" + right_punct + tail + trail


# ---------------------------------------------------------------------------
# 解析 / 答案专用口径（2026-12-14）
#
# 题面口径对反斜杠命令一律整片跳过：``\triangle ABC`` 这种命令和叙述混在一起，
# 猜错就会把句子包坏。但 ``solution`` / ``answer`` 这两个字段本来就是公式清单，
# 识别结果常常是 ``(1) m=\frac{4}{5},\tan\alpha=\frac{3}{4}`` 这种没有定界符的
# 裸命令；继续按题面口径跳过，答案栏与解析就只能把 LaTeX 原样露出来。
#
# 这里换一套更窄也更确定的切法：先按受保护片段切开，再把每片按中文/中文标点
# 切成小块；不含中文的小块里只要有 LaTeX 命令且花括号配平，就整块包成
# ``$...$``。``(1)`` 小问标记留在公式外，重复执行结果不变。
_FIELD_SPLIT = re.compile(r"([\u4e00-\u9fff，。；：、！？【】《》]+)")
_FIELD_LABEL = re.compile(r"([（(]\s*\d{1,2}\s*[）)])\s*")
_FIELD_MARKER = re.compile(r"(?<![A-Za-z0-9_\\])(?=[（(]\s*\d{1,2}\s*[）)])")
_FIELD_HARD_SKIP = re.compile(r"https?://|\]\(|!\[|@@JZOIMG")


def _wrap_field_part(part: str) -> str:
    """一小块西文/公式文本：有小问标记就留在公式外，其余裸命令整块成式。"""
    if not part or _FIELD_HARD_SKIP.search(part) or _PROTECTED.search(part):
        return part
    lead = part[: len(part) - len(part.lstrip())]
    trail = part[len(part.rstrip()):]
    core = part.strip()
    if not core:
        return part
    label = ""
    match = _FIELD_LABEL.match(core)
    if match:
        label = match.group(0)
        core = core[match.end():]
        if not core:
            return part
    if "$" in core:
        return part
    body, tail = math_terms.split_sentence_tail(core)
    if not body:
        return part
    if "\\" in body:
        # 花括号不配平说明这半块是从 ``\text{中文}`` 一类命令里切出来的，
        # 原样留给渲染层，宁可露出来也不包坏。
        if body.count("{") != body.count("}") or not _MATH_LETTER.search(body):
            return part
        body = math_terms.normalize_math_content(body)
        return lead + label + "$" + body + "$" + tail + trail
    wrapped = _wrap_plain(body + tail, False, False)
    return lead + label + wrapped + trail


def _wrap_field_line(text: str) -> str:
    """一行解析/答案文本：受保护片段原样，其余按中文边界逐块补 ``$...$``。"""
    segments: list[str] = []
    cursor = 0
    for match in _PROTECTED.finditer(text):
        if match.start() > cursor:
            segments.append(text[cursor:match.start()])
        segments.append(match.group(0))
        cursor = match.end()
    if cursor < len(text):
        segments.append(text[cursor:])
    pieces: list[str] = []
    for segment in segments:
        if _PROTECTED.search(segment):
            pieces.append(segment)
            continue
        for chunk in _FIELD_SPLIT.split(segment):
            if not chunk:
                continue
            if _FIELD_SPLIT.fullmatch(chunk):
                pieces.append(chunk)
                continue
            for part in _FIELD_MARKER.split(chunk):
                pieces.append(_wrap_field_part(part) if part else part)
    return "".join(pieces)


def _wrap_field_text(text: str) -> str:
    """解析/答案字段：逐行处理，行内公式绝不跨行（``$`` 定界符不跨换行）。"""
    if not text:
        return text
    return "".join(
        piece if piece in ("\n", "\r\n") else _wrap_field_line(piece)
        for piece in re.split(r"(\r?\n)", text)
    )


_TABLE_BLOCK_RE = re.compile(_TABLE_BLOCK, re.I)
# tabular 单元格里的裸变量（x / y / f(x) 等）也要落成 $...$，与题干里的变量同口径；
# 只处理单元格正文，表结构（列定义、\hline、&、\\）原样保留。纯数字（1/7）与中文
# 表头（题号/答案）不包；已有 $...$ 走同一套归一，幂等。扫描时跳过公式内部，避免
# 把 $a & b$ 或 $\begin{cases}...\\...\end{cases}$ 里的 & / \\ 当表格分隔。
_TABULAR_CELL_RE = re.compile(
    r"(\\begin\{tabular\}(?:\{[^}]*\})?)([\s\S]*?)(\\end\{tabular\})",
    re.I)
_CELL_EDGE_RE = re.compile(r"^(\s*)([\s\S]*?)(\s*)$")


def _wrap_tabular_body(body: str) -> str:
    out: list[str] = []
    segment: list[str] = []

    def flush() -> None:
        raw = "".join(segment)
        segment.clear()
        if not raw:
            return
        edge = _CELL_EDGE_RE.match(raw)
        lead, core, trail = edge.group(1), edge.group(2), edge.group(3)
        out.append(lead + (wrap_text(core) if core else "") + trail)

    in_math = False
    index = 0
    size = len(body)
    while index < size:
        char = body[index]
        if char == "\\" and index + 1 < size:
            if not in_math and body.startswith("\\\\", index):
                flush()
                out.append("\\\\")
                index += 2
                continue
            if (not in_math and body.startswith("\\hline", index)
                    and not (body[index + 6:index + 7].isalpha())):
                flush()
                out.append("\\hline")
                index += 6
                continue
            segment.append(char)
            segment.append(body[index + 1])
            index += 2
            continue
        if char == "$":
            in_math = not in_math
            segment.append(char)
            index += 1
            continue
        if char == "&" and not in_math:
            flush()
            out.append("&")
            index += 1
            continue
        segment.append(char)
        index += 1
    flush()
    return "".join(out)


def _wrap_tabular_cells(text: str) -> str:
    """把 tabular 单元格里的裸变量包成公式；表格结构不动。"""
    if not isinstance(text, str) or "\\begin{tabular}" not in text:
        return text

    def rewrite(match: re.Match[str]) -> str:
        return match.group(1) + _wrap_tabular_body(match.group(2)) + match.group(3)

    return _TABULAR_CELL_RE.sub(rewrite, text)


def _stash_tables(text: str) -> tuple[str, list[str]]:
    """先把整张表格换成纯数字占位，包裹期间公式 span 不许切进表格内部。"""
    tables: list[str] = []

    def replace(match: re.Match[str]) -> str:
        tables.append(match.group(0))
        return "\u0000" + str(len(tables) - 1) + "\u0000"

    return _TABLE_BLOCK_RE.sub(replace, text), tables


def _restore_tables(text: str, tables: list[str]) -> str:
    if not tables:
        return text

    def replace(match: re.Match[str]) -> str:
        index = int(match.group(1))
        return tables[index] if 0 <= index < len(tables) else match.group(0)

    return re.sub(r"\u0000(\d+)\u0000", replace, text)


def _wrap_spans(text: str) -> list[tuple[int, int, bool]]:
    """解析/答案字段的数学段扫描：``$$…$$`` 块允许跨行，行内 ``$…$`` 只与本行闭合。

    共享的 ``math_spans`` 会把单个 ``$`` 一直配对到后文下一个 ``$``；解析里只要
    有一个落单的 ``$``（例如 ``结合上问可知$:``），后面每一行内公式的定界符奇偶
    全部错位，``_wrap_field_text`` 再把公式本体包一层 ``$``，就成了 ``$$…$$``，
    渲染栏会把整句拆成一条条块公式（B-010 Q19）。这里落单 ``$`` 当普通字符跳过。
    """
    spans: list[tuple[int, int, bool]] = []
    index = 0
    size = len(text)
    while index < size:
        if text[index] == "\\" and index + 1 < size:
            index += 2
            continue
        if text.startswith("$$", index):
            end = text.find("$$", index + 2)
            if end < 0:
                spans.append((index, size, True))
                break
            spans.append((index, end + 2, False))
            index = end + 2
            continue
        if text[index] == "$":
            end = index + 1
            closed = False
            while end < size and text[end] != "\n":
                if text[end] == "\\" and end + 1 < size and text[end + 1] != "\n":
                    end += 2
                    continue
                if text[end] == "$":
                    closed = True
                    break
                end += 1
            if closed:
                spans.append((index, end + 1, False))
                index = end + 1
            else:
                index += 1
            continue
        index += 1
    return spans


_DISPLAY_MATH_RE = re.compile(r"\$\$([\s\S]*?)\$\$")


def _collapse_stray_double_dollars(text: str) -> str:
    """只修残留的畸形 ``$$``：``$a$$b$`` → ``$a$ $b$``，绝不二次配对块公式。"""
    if "$$" not in text:
        return text
    out = re.sub(r"(\$[^$\n]+\$)\$(?=[^$\n]*\$)", r"\1 $", text)
    if "$$" in out:
        out = re.sub(r"\$\$(?=[^$\n]+\$)", "$", out)
    if "$$" in out:
        out = out.replace("$$", "$ $")
    return out


def flatten_display_math(text: str) -> str:
    """把 ``$$...$$`` 块公式收敛成行内 ``$...$``，不再让双美元定界符独行。

    - 块内换行折成空格（行内公式定界符不跨行）；
    - 紧邻的两个块公式之间只剩空白时，用单个空格接起来，不再各自独占一行；
    - 其余前后文（换行、段落、中文）原样保留；幂等，没有 ``$$`` 时原样返回。
    """
    if not isinstance(text, str) or "$$" not in text:
        return text
    pieces: list[str] = []
    cursor = 0
    previous_display_end = -1
    for match in _DISPLAY_MATH_RE.finditer(text):
        gap = text[cursor:match.start()]
        if previous_display_end >= 0 and re.fullmatch(r"\s*", gap):
            gap = " "
        inner = re.sub(r"\s*\n\s*", " ", match.group(1)).strip()
        pieces.append(gap)
        if inner:
            pieces.append("$" + inner + "$")
            previous_display_end = match.end()
        cursor = match.end()
    pieces.append(text[cursor:])
    return _collapse_stray_double_dollars("".join(pieces))


_BARE_LATIN_RE = re.compile(
    r"(?<![A-Za-z0-9_\\$])((?:[A-Z]{1,8})|(?:[a-z]{1,4}))(?![A-Za-z0-9_$])")
_SOLUTION_PROTECT_RE = re.compile(
    r"\$\$[\s\S]*?\$\$|\$[^$\n]*?\$|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]|"
    + _PROTECTED.pattern)


def _wrap_plain_latin(segment: str) -> str:
    """解析正文里残留的裸英文/选项字母包进 ``$...$``；关系式/函数式整段成式。"""
    if not segment or "\\" in segment:
        return segment
    def wrap_gap(gap: str) -> str:
        return _BARE_LATIN_RE.sub(lambda match: "$" + match.group(1) + "$", gap)
    pieces: list[str] = []
    cursor = 0
    for start, end, value in _math_spans(segment):
        pieces.append(wrap_gap(segment[cursor:start]))
        pieces.append("$" + value + "$")
        cursor = end
    pieces.append(wrap_gap(segment[cursor:]))
    return "".join(pieces)


def wrap_solution_letters(text: str) -> str:
    """把解析正文中仍在公式外的英文字母（A/B/C/D、变量、选项字母）包进公式。

    已有 ``$...$``、公式块、图片、表格、URL、作答位原样跳过；不跨行。
    """
    if not isinstance(text, str) or not text:
        return text
    pieces: list[str] = []
    cursor = 0
    for match in _SOLUTION_PROTECT_RE.finditer(text):
        if match.start() > cursor:
            pieces.append(_wrap_plain_latin(text[cursor:match.start()]))
        pieces.append(match.group(0))
        cursor = match.end()
    if cursor < len(text):
        pieces.append(_wrap_plain_latin(text[cursor:]))
    return "".join(pieces)


def _append_math_piece(pieces: list[str], piece: str) -> None:
    """拼接前拦住相邻 ``$$``：前段收尾/后段开头都是单 ``$`` 时留一个空格。"""
    if (pieces and piece and pieces[-1].endswith("$")
            and not pieces[-1].endswith("$$")
            and piece.startswith("$") and not piece.startswith("$$")):
        pieces.append(" ")
    pieces.append(piece)


def wrap_math_text(text: str) -> str:
    """解析 / 答案字段的包裹入口：已有公式段归一，段外裸 LaTeX 补定界符。"""
    if not isinstance(text, str) or not text:
        return text
    text = flatten_display_math(text)
    text = _wrap_tabular_cells(text)
    text, tables = _stash_tables(text)
    spans = _wrap_spans(text)
    if not spans:
        out = _restore_tables(_wrap_field_text(text), tables)
    else:
        pieces: list[str] = []
        cursor = 0
        for start, end, _unclosed in spans:
            if cursor < start:
                _append_math_piece(pieces, _wrap_field_text(text[cursor:start]))
            _append_math_piece(pieces, _normalize_span(text[start:end]))
            cursor = end
        if cursor < len(text):
            _append_math_piece(pieces, _wrap_field_text(text[cursor:]))
        out = _restore_tables("".join(pieces), tables)
    out = _collapse_stray_double_dollars(out)
    out = wrap_solution_letters(out)
    return _collapse_stray_double_dollars(out)


def _wrap_gap(gap: str, after_math: bool, before_math: bool) -> str:
    """处理一段数学段外的文本：受保护片段原样保留，只包装其间的普通片段。"""
    if not gap:
        return gap
    segments: list[tuple[bool, str]] = []
    cursor = 0
    for match in _PROTECTED.finditer(gap):
        if match.start() > cursor:
            segments.append((False, gap[cursor:match.start()]))
        segments.append((True, match.group(0)))
        cursor = match.end()
    if cursor < len(gap):
        segments.append((False, gap[cursor:]))
    plain = [index for index, (protected, _text) in enumerate(segments) if not protected]
    first_plain = plain[0] if plain else -1
    last_plain = plain[-1] if plain else -1
    pieces: list[str] = []
    for index, (protected, text) in enumerate(segments):
        if protected:
            pieces.append(text)
            continue
        after = after_math and index == first_plain
        before = before_math and index == last_plain
        pieces.append(_wrap_plain(_fullwidth_boundary(text, after, before),
                                  after, before))
    return "".join(pieces)


# 行内公式内部的并列逗号统一半角；``\text{...}`` 里的中文标点原样保留。
_TEXT_GROUP = re.compile(r"\\text\{[^{}]*\}")


def _ascii_math_commas(inner: str) -> str:
    """公式内部的全角逗号折回半角，跳过 ``\\text{...}`` 文本组。"""
    if "，" not in inner:
        return inner
    pieces: list[str] = []
    cursor = 0
    for match in _TEXT_GROUP.finditer(inner):
        pieces.append(inner[cursor:match.start()].replace("，", ","))
        pieces.append(match.group(0))
        cursor = match.end()
    pieces.append(inner[cursor:].replace("，", ","))
    return "".join(pieces)


def _point_list_parts(inner: str) -> list[str] | None:
    """已定界公式里的点列：只认大写字母开头的简单项（``A, C_1, A_1``）。

    小写变量并列（``$a, b$``）属于原公式语义，不在入库阶段拆开。
    """
    parts = math_terms.split_parallel(inner)
    if not parts or any(not ("A" <= part[0] <= "Z") for part in parts):
        return None
    return parts


def _normalize_span(span: str) -> str:
    """已在公式定界符里的内容：只做句读外移、坐标折半角、点列拆分。

    ``$$...$$`` 块公式整块保留；行内公式若整段是大写点列（``$A, C$``），
    拆成逐项成式并用全角逗号连接，保证公式内外标点口径一致。
    """
    if not span.startswith("$") or span.startswith("$$") or not span.endswith("$"):
        return span
    raw_inner = span[1:-1].strip()
    # 旧数据把图片块误包进公式：剥掉定界符，按普通图块交给渲染层。
    if _IMAGE_BLOCK_RE.fullmatch(raw_inner):
        return raw_inner
    inner = _ascii_math_commas(span[1:-1])
    body, tail = math_terms.split_sentence_tail(inner)
    if not body:
        return span
    coord = math_terms.normalize_coordinate(body)
    if coord:
        return "$" + coord + "$" + tail
    parts = _point_list_parts(body)
    if parts:
        return "，".join("$" + part + "$" for part in parts) + tail
    body = math_terms.normalize_math_content(body)
    return "$" + body + "$" + tail


def wrap_text(text: str) -> str:
    """按 ``math_spans`` 切段，只包装数学段外的 gap；已有公式段做标点归一口径。"""
    if not isinstance(text, str) or not text:
        return text
    text = flatten_display_math(text)
    text = _wrap_tabular_cells(text)
    text, tables = _stash_tables(text)
    spans = latex_style_dict.math_spans(text)
    if not spans:
        return _restore_tables(_wrap_gap(text, False, False), tables)
    pieces: list[str] = []
    cursor = 0
    for start, end, _unclosed in spans:
        if cursor < start:
            pieces.append(_wrap_gap(text[cursor:start], cursor > 0, True))
        pieces.append(_normalize_span(text[start:end]))
        cursor = end
    if cursor < len(text):
        pieces.append(_wrap_gap(text[cursor:], cursor > 0, False))
    return _restore_tables("".join(pieces), tables)


def apply_math_fields(document: dict) -> None:
    """只处理解析与答案（读库展示与落库前的同一口径，重复执行不变）。"""
    if not isinstance(document, dict):
        return
    from . import solution_fields
    solution_fields.map_texts(document, wrap_math_text)
    answer = document.get("answer")
    if isinstance(answer, dict):
        kind = str(answer.get("kind") or "").strip()
        # 选择题答案是字母键，包成公式反而多一层斜体；只收文字/表达式答案。
        if kind != "choice" and not answer.get("choice_keys"):
            for key in ("content", "final"):
                value = answer.get(key)
                if isinstance(value, str) and value:
                    answer[key] = wrap_math_text(value)


def apply_document(document: dict) -> None:
    """原地处理题面 ``stem``、``options[*].content``、``solution`` 与 ``answer``。

    题面与选项仍走保守口径：裸坐标、区间、集合关系式与 1～2 个大写变量补
    ``$...$``，LaTeX 命令整片跳过。解析与答案走 ``wrap_math_text``：这两栏
    本来就是公式清单，裸 ``\frac`` / ``\tan`` 这类命令也要成式，否则答案栏与
    解析只能把 LaTeX 原样露出来（2026-12-14 B-004 回归）。已有公式段、作答位
    与图片块依旧原样保留。
    """
    if not isinstance(document, dict):
        return
    # 先换表再包裹：MinerU 的 <table> 直接进包裹会被切成 <$td> 这类脏串。
    from . import tables

    tables.convert_fields(document)
    stem = document.get("stem")
    if isinstance(stem, str):
        document["stem"] = wrap_text(stem)
    options = document.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and isinstance(option.get("content"), str):
                option["content"] = wrap_text(option["content"])
    apply_math_fields(document)


__all__ = ["apply_document", "apply_math_fields", "wrap_math_text", "wrap_text"]
