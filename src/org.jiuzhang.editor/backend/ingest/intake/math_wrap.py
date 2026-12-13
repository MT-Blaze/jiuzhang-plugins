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

# 原样保留的受保护片段：作答位命令（可选 * 与可选 [...]/{..} 参数）、URL、Markdown 链接目标。
_PROTECTED = re.compile(
    r"\\(?:fillin|paren)(?![A-Za-z])\*?(?:\[[^\[\]]*\]|\{[^{}]*\})?"
    r"|https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
    r"|\]\([^()]*\)"
)
# 普通片段里出现这些就整片跳过：其余反斜杠命令、漏网 URL、残缺 Markdown 链接。
_SKIP_SEG = re.compile(r"\\|https?://|\]\(")
# 中文：基本汉字块足够覆盖题干里的中文。
_CJK = re.compile(r"[\u4e00-\u9fff]")
# 1～2 个大写拉丁字母连续串，两侧不贴字母/数字/下划线/反斜杠。
_UPPER_WORD = re.compile(r"(?<![A-Za-z0-9_\\])([A-Z]{1,2})(?![A-Za-z0-9_])")
# 集合关系式：两个及以上简单操作数用 ∈/⊆/∩/∪ 这类符号连起来（``x∈A``、``A∩B``）。
# 只认 ASCII/希腊字母、数字、∞ 与常见上下标，中文与反斜杠一律不碰。
_SET_OPERAND = r"[A-Za-z0-9\u0370-\u03ff∞][A-Za-z0-9\u0370-\u03ff∞_^{}'′]*"
# 区间也可作为集合关系式的端点：``x∈(0,1]``、``A∩[0,1)``。
_SET_ATOM = r"(?:" + _SET_OPERAND + r"|[\(\[](?:[^()\[\]\s]+)[\)\]])"
_SET_EXPR = re.compile(
    r"(?<![A-Za-z0-9_$\\])(" + _SET_ATOM
    + r"(?:\s*[∈∉⊆⊂⊇⊃∩∪∖∁]\s*" + _SET_ATOM + r")+)(?![A-Za-z0-9_$\\])")
# 关系链（方程/不等式）：至少一个 = < > ≤ ≥ ≠ ≈ 把两个数学项连起来。
# 项只认数字、单字母/函数名（可带上下标）、函数调用 f(x)、方括号 [x]，
# 算术 +-−*/ 连接；中文与反斜杠一律不进来，保证只包片段、不吞叙述。
_REL_ATOM = (
    r"(?:[A-Za-z\u0370-\u03ff][A-Za-z0-9\u0370-\u03ff]*"
    r"(?:[_^](?:\{[^{}]*\}|[A-Za-z0-9]))?[A-Za-z]?"
    r"(?:\s*\([^()\u4e00-\u9fff]*\))?"
    r"|[+\-−]?\d+(?:\.\d+)?"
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
# 裸上下标变量：``x^2``、``a_1``、``C_1``——单字母名，附一个上下标。
_SUBSUP_VAR = re.compile(
    r"(?<![A-Za-z0-9_$\\])([A-Za-z][_^](?:\{[^{}\u4e00-\u9fff]*\}|[A-Za-z0-9]))"
    r"(?![A-Za-z0-9_])")
# 内联选项角标：A. / B、 / C） 这类，出现就说明这段是整串选项，不整段包。
_OPTION_LABEL = re.compile(r"[A-HＡ-Ｈ]\s*[.．、:：)）]")
# 公式特征：至少有一个字母或希腊字母；纯数字（选项「1」「2」）不算公式，保持原文。
_MATH_LETTER = re.compile(r"[A-Za-z\u0370-\u03ff]")


def _uppercase_vars(text: str, offset: int, length: int,
                    left_block: bool, right_block: bool) -> str:
    """包 1～2 个大写变量；紧贴相邻数学段且会拼出 ``$$`` 的两端不包。"""

    def replace(match: re.Match[str]) -> str:
        start, end = offset + match.start(), offset + match.end()
        if (start == 0 and left_block) or (end == length and right_block):
            return match.group(1)
        return "$" + match.group(1) + "$"

    return _UPPER_WORD.sub(replace, text)


# 公式边界上的 ASCII 句读折成全角：math 内保持半角，公式外中文正文用全角。
_BOUNDARY_PUNCT = {",": "，", ".": "。", ":": "：", ";": "；",
                   "?": "？", "!": "！"}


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
    """普通中文片段里的数学 span：裸坐标、区间、集合关系式。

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
    for match in _SET_EXPR.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(1).strip()))
    for match in _REL_EXPR.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(1).strip()))
    for match in _FUNC_CALL.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(0).strip()))
    for match in _SUBSUP_VAR.finditer(segment):
        candidates.append((match.start(), match.end(), match.group(1).strip()))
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
        pieces.append(_uppercase_vars(
            segment[cursor:start], cursor, len(segment), left_block, right_block
        ))
        if (start == 0 and left_block) or (end == len(segment) and right_block):
            pieces.append(segment[start:end])
        else:
            pieces.append("$" + value + "$")
        cursor = end
    pieces.append(_uppercase_vars(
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
    core, tail = math_terms.split_sentence_tail(core)
    if not core:
        return segment
    interval = math_terms.normalize_interval(core)
    if interval:
        return lead + "$" + interval + "$" + tail + trail
    coord = math_terms.normalize_coordinate(core)
    if coord:
        return lead + "$" + coord + "$" + tail + trail
    parts = math_terms.split_parallel(core)
    if parts:
        return lead + "，".join("$" + part + "$" for part in parts) + tail + trail
    if not _MATH_LETTER.search(core):
        return segment
    return lead + "$" + core + "$" + tail + trail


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
    return "$" + body + "$" + tail


def wrap_text(text: str) -> str:
    """按 ``math_spans`` 切段，只包装数学段外的 gap；已有公式段做标点归一口径。"""
    if not isinstance(text, str) or not text:
        return text
    spans = latex_style_dict.math_spans(text)
    if not spans:
        return _wrap_gap(text, False, False)
    pieces: list[str] = []
    cursor = 0
    for start, end, _unclosed in spans:
        if cursor < start:
            pieces.append(_wrap_gap(text[cursor:start], cursor > 0, True))
        pieces.append(_normalize_span(text[start:end]))
        cursor = end
    if cursor < len(text):
        pieces.append(_wrap_gap(text[cursor:], cursor > 0, False))
    return "".join(pieces)


def apply_document(document: dict) -> None:
    """原地处理题面 ``stem``、``options[*].content`` 与 ``solution``。

    解析正文与题干同口径：裸坐标、区间、集合关系式与 1～2 个大写变量补 ``$...$``；
    已有公式段、LaTeX 命令与作答位原样保留。
    """
    if not isinstance(document, dict):
        return
    stem = document.get("stem")
    if isinstance(stem, str):
        document["stem"] = wrap_text(stem)
    options = document.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and isinstance(option.get("content"), str):
                option["content"] = wrap_text(option["content"])
    solution = document.get("solution")
    if isinstance(solution, str) and solution:
        document["solution"] = wrap_text(solution)


__all__ = ["apply_document", "wrap_text"]
