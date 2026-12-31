'裸数学保守包 ``$...$``：只补没有公式定界符的中文题面与纯数学选项。'
from __future__ import annotations
import re
from jzo_plugin_sdk.content import latex_style_dict, math_terms
_IMAGE_BLOCK = (
    r"!\[[^\]]*\]\([^)]*\)"
    r"|<img\b[^>]*>"
    r"|@@JZOIMG\d+@@"
)
_IMAGE_BLOCK_RE = re.compile(_IMAGE_BLOCK, re.I)
_TABLE_BLOCK = r"\\begin\{tabular\}[\s\S]*?\\end\{tabular\}|<table\b[\s\S]*?</table\s*>"
_ROMAN_LABEL = r"（[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]）"
_PROTECTED = re.compile(
    _TABLE_BLOCK +
    r"|\\(?:fillin|paren)(?![A-Za-z])\*?(?:\[[^\[\]]*\]|\{[^{}]*\})?"
    r"|" + _IMAGE_BLOCK +
    r"|" + _ROMAN_LABEL +
    r"|https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
    r"|\]\([^()]*\)",
    re.I,
)
_SKIP_SEG = re.compile(r"\\|https?://|\]\(|!\[|@@JZOIMG")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_VAR_WORD = re.compile(
    r"(?<![A-Za-z0-9_\\'’-])((?:[A-Z]{1,2})|(?:[a-z]))(?![A-Za-z0-9_'’-])"
)
_SET_OPERAND = r"[A-Za-z0-9\u0370-\u03ff∞][A-Za-z0-9\u0370-\u03ff∞_^{}'′*]*"
_SET_ATOM = r"(?:" + _SET_OPERAND + r"|[\(\[](?:[^()\[\]\s]+)[\)\]])"
_SET_EXPR = re.compile(
    r"(?<![A-Za-z0-9_$\\])(" + _SET_ATOM
    + r"(?:\s*[∈∉⊆⊂⊇⊃∩∪∖∁]\s*" + _SET_ATOM + r")+)(?![A-Za-z0-9_$\\])")
_UNICODE_SUPER = "⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ⁺⁻⁼⁽⁾"
_SCRIPT_SUFFIX = (
    r"(?:(?:[_^](?:\{[^{}]*\}|[A-Za-z0-9]))|[" + _UNICODE_SUPER + r"]+)*")
_REL_ATOM = (
    r"(?:[A-Za-z\u0370-\u03ff][A-Za-z0-9\u0370-\u03ff]*"
    + _SCRIPT_SUFFIX +
    r"[A-Za-z]?"
    r"(?:\s*\([^()\u4e00-\u9fff]*\))?"
    r"|[+\-−]?\d+(?:\.\d+)?" + _SCRIPT_SUFFIX +
    r"|\[[^\[\]\u4e00-\u9fff]*\])")
_REL_TERM = _REL_ATOM + r"(?:\s*[+\-−*/×÷·]\s*" + _REL_ATOM + r")*"
_REL_EXPR = re.compile(
    r"(?<![A-Za-z0-9_$\\])(" + _REL_TERM
    + r"(?:\s*[=<>≤≥≠≈∈∉]\s*" + _REL_TERM + r")+)(?![A-Za-z0-9_$\\])")
_FUNC_NAME = r"(?:arcsin|arccos|arctan|log|ln|lg|sin|cos|tan|cot|sec|csc|[A-Za-z])"
_FUNC_CALL = re.compile(
    r"(?<![A-Za-z0-9_$\\])" + _FUNC_NAME
    + r"(?:[_^](?:\{[^{}\u4e00-\u9fff]*\}|[A-Za-z0-9]))?"
    + r"\([^()\\\u4e00-\u9fff]*\)(?!\$)")
_SUBSUP_VAR = re.compile(
    r"(?<![A-Za-z0-9_$\\])([A-Za-z0-9]+[_^](?:\{[^{}\u4e00-\u9fff]*\}|[A-Za-z0-9]))"
    r"(?![A-Za-z0-9_])")
_SCRIPT_EXPR = re.compile(
    r"(?<![A-Za-z0-9_$\\])([A-Za-z0-9]+[" + _UNICODE_SUPER + r"]+"
    r"(?:\s*[+\-−×÷*/]\s*[A-Za-z0-9]+)*)(?![A-Za-z0-9_$\\])")
_OPTION_LABEL = re.compile(r"[A-HＡ-Ｈ]\s*[.．、:：)）]")
_MATH_LETTER = re.compile(r"[A-Za-z\u0370-\u03ff]")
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
_BOUNDARY_PUNCT = {",": "，", ".": "。", ":": "：", ";": "；",
                   "?": "？", "!": "！"}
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
    '普通中文片段里的数学 span：裸坐标、区间、集合字面量、集合关系式等。'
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
    '包装一段不含受保护片段的普通文本。'
    if not segment or _SKIP_SEG.search(segment):
        return segment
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
    '解析/答案字段的数学段扫描：``$$…$$`` 块允许跨行，行内 ``$…$`` 只与本行闭合。'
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
_INLINE_MATH_TOKEN_RE = re.compile(r"\$[^$\n]+\$")


def _collapse_stray_double_dollars(text: str) -> str:
    """只修残留的畸形 ``$$``：相邻行内公式之间补空格，绝不二次配对块公式。

    ``$a$$b$`` → ``$a$ $b$``；``$a$$b$$c$`` 三个相邻公式也要逐个隔开，
    否则中间那个公式会被吞成正文、TeX 仍会把 ``$$`` 当显示公式开关而报错。
    """
    if "$$" not in text:
        return text
    pieces: list[str] = []
    cursor = 0
    last_end = -1
    for match in _INLINE_MATH_TOKEN_RE.finditer(text):
        gap = text[cursor:match.start()]
        if last_end >= 0 and match.start() == last_end:
            pieces.append(" ")
        pieces.append(gap)
        pieces.append(match.group(0))
        cursor = match.end()
        last_end = match.end()
    pieces.append(text[cursor:])
    out = "".join(pieces)
    if "$$" in out:
        out = out.replace("$$", "$ $")
    return out
def _drop_stray_dollar_before_tabular(text: str) -> str:
    """表格前的单个 ``$``（``$\\begin{tabular}``）不是公式定界符，直接摘掉。"""
    if "$" not in text or "\\begin{tabular}" not in text:
        return text
    pieces: list[str] = []
    index = 0
    parity = 0
    size = len(text)
    while index < size:
        char = text[index]
        if char == "\\" and index + 1 < size:
            pieces.append(text[index:index + 2])
            index += 2
            continue
        if char == "$":
            if parity == 0 and text.startswith("\\begin{tabular}", index + 1):
                index += 1
                continue
            parity ^= 1
        pieces.append(char)
        index += 1
    return "".join(pieces)


def flatten_display_math(text: str) -> str:
    '把 ``$$...$$`` 块公式收敛成行内 ``$...$``，不再让双美元定界符独行。'
    if not isinstance(text, str) or "$$" not in text:
        return text
    pieces: list[str] = []
    index = 0
    size = len(text)
    while index < size:
        char = text[index]
        if char == "\\" and index + 1 < size:
            pieces.append(text[index:index + 2])
            index += 2
            continue
        if text.startswith("$$", index):
            end = text.find("$$", index + 2)
            if end < 0:
                pieces.append(text[index:])
                break
            inner = re.sub(r"\s*\n\s*", " ", text[index + 2:end]).strip()
            if inner:
                pieces.append("$" + inner + "$")
            index = end + 2
            continue
        if char == "$":
            # 先整段吃掉行内公式：`$a$$b$` 里第一个 $ 的闭合 $ 和下一个 $ 拼出的
            # `$$` 不是块公式定界符，绝不能被下面那条分支抢走。
            close = index + 1
            while close < size:
                if text[close] == "\\" and close + 1 < size:
                    close += 2
                    continue
                if text[close] == "$" or text[close] == "\n":
                    break
                close += 1
            if close < size and text[close] == "$":
                pieces.append(text[index:close + 1])
                index = close + 1
                continue
        pieces.append(char)
        index += 1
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
    '把解析正文中仍在公式外的英文字母（A/B/C/D、变量、选项字母）包进公式。'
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
    text = _drop_stray_dollar_before_tabular(text)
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
_TEXT_GROUP = re.compile(r"\\text\{[^{}]*\}")
_MATH_CJK_RUN = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\u3000-\u303f\uff01\uff08\uff09\uff0c\uff0e\uff1a\uff1b\uff1f"
    r"\u2018\u2019\u201c\u201d\u2026\u2014\u00b7]+")
_TEXT_WRAPPER_CMDS = frozenset({
    "text", "textrm", "textbf", "textit", "textsf", "texttt",
    "mbox", "operatorname", "mathrm", "mathbf", "mathit",
})


def _balanced_group_end(text: str, start: int) -> int:
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return len(text)


_GLUED_COMMANDS = tuple(sorted((
    "leqslant", "geqslant", "subseteq", "supseteq", "subsetneq", "supsetneq",
    "notin", "infty", "parallel", "perp", "ldots", "cdots", "dots", "times",
    "cdot", "circ", "degree", "triangle", "angle", "alpha", "beta", "gamma",
    "delta", "epsilon", "varepsilon", "theta", "vartheta", "lambda", "sigma",
    "tau", "upsilon", "varphi", "omega", "Gamma", "Delta", "Theta", "Lambda",
    "Sigma", "Phi", "Psi", "Omega", "frac", "dfrac", "tfrac", "sqrt", "overline",
    "mathbb", "mathbf", "mathrm", "mathcal", "text", "quad", "qquad",
    "left", "right", "begin", "end", "limits", "nolimits", "subset", "supset",
    "cup", "cap", "mid", "not", "pm", "mp", "sum", "prod", "int", "lim",
    "sin", "cos", "tan", "cot", "ln", "log", "lg", "le", "ge", "lt", "gt",
    "ne", "eq", "in", "ni", "to", "gets", "mapsto", "oplus", "otimes", "sim",
    "simeq", "approx", "equiv", "cong", "prod", "pi", "rho", "phi", "chi",
    "psi", "eta", "mu", "nu", "xi", "zeta", "iota", "kappa",
), key=len, reverse=True))
_GLUED_TOKEN_RE = re.compile(r"\\([A-Za-z]+)")


_LIM_OPERATOR_RE = re.compile(r"\\operatorname\s*\*?\s*\{\s*l\s*i\s*m\s*\}", re.I)


def _normalize_limit_operator(inner: str) -> str:
    """极限算子归一：``\\operatorname*{lim}`` / OCR 散开的 ``\\operatorname* { l i m }`` → ``\\lim``。"""
    if "operatorname" not in inner:
        return inner
    return _LIM_OPERATOR_RE.sub(r"\\lim", inner)


def _split_glued_commands(inner: str) -> str:
    """OCR 常把命令和后面的变量粘在一起（``\\inN``）：已知命令后紧跟大写字母时补一个空格。"""
    if "\\" not in inner:
        return inner

    def replace(match: re.Match[str]) -> str:
        token = match.group(1)
        for command in _GLUED_COMMANDS:
            if (token.startswith(command) and len(token) > len(command)
                    and token[len(command)].isupper()):
                return "\\" + command + " " + token[len(command):]
        return match.group(0)

    return _GLUED_TOKEN_RE.sub(replace, inner)


def _wrap_math_cjk(inner: str) -> str:
    """公式里的中文运行段包进 ``\\text{...}``：集合/文字说明不再被当数学分组花括号吞空格。"""
    if not _MATH_CJK_RUN.search(inner):
        return inner
    pieces: list[str] = []
    index = 0
    size = len(inner)
    while index < size:
        char = inner[index]
        if char == "\\":
            cursor = index + 1
            if cursor < size and inner[cursor].isascii() and inner[cursor].isalpha():
                while cursor < size and inner[cursor].isascii() and inner[cursor].isalpha():
                    cursor += 1
                if inner[index + 1:cursor] in _TEXT_WRAPPER_CMDS:
                    probe = cursor
                    while probe < size and inner[probe] in " \t":
                        probe += 1
                    if probe < size and inner[probe] == "{":
                        end = _balanced_group_end(inner, probe)
                        pieces.append(inner[index:end])
                        index = end
                        continue
                pieces.append(inner[index:cursor])
                index = cursor
                continue
            pieces.append(inner[index:index + 2])
            index += 2
            continue
        match = _MATH_CJK_RUN.match(inner, index)
        if match:
            pieces.append("\\text{" + match.group(0) + "}")
            index = match.end()
            continue
        pieces.append(char)
        index += 1
    return "".join(pieces)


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
    '已定界公式里的点列：只认大写字母开头的简单项（``A, C_1, A_1``）。'
    parts = math_terms.split_parallel(inner)
    if not parts or any(not ("A" <= part[0] <= "Z") for part in parts):
        return None
    return parts
def _normalize_span(span: str) -> str:
    '已在公式定界符里的内容：只做句读外移、坐标折半角、点列拆分。'
    if span.startswith("$$") and span.endswith("$$") and len(span) >= 4:
        return "$$" + _wrap_math_cjk(span[2:-2]) + "$$"
    if not span.startswith("$") or span.startswith("$$") or not span.endswith("$"):
        return span
    raw_inner = span[1:-1].strip()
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
    body = _normalize_limit_operator(body)
    body = _wrap_math_cjk(body)
    body = _split_glued_commands(body)
    return "$" + body + "$" + tail
def wrap_text(text: str) -> str:
    """按 ``math_spans`` 切段，只包装数学段外的 gap；已有公式段做标点归一口径。"""
    if not isinstance(text, str) or not text:
        return text
    text = _drop_stray_dollar_before_tabular(text)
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
        _append_math_piece(pieces, _normalize_span(text[start:end]))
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
        if kind != "choice" and not answer.get("choice_keys"):
            for key in ("content", "final"):
                value = answer.get(key)
                if isinstance(value, str) and value:
                    answer[key] = wrap_math_text(value)
def apply_document(document: dict) -> None:
    '原地处理题面 ``stem``、``options[*].content``、``solution`` 与 ``answer``。'
    if not isinstance(document, dict):
        return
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
