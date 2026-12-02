"""裸数学保守包 ``$...$``：只补没有公式定界符的中文题面与纯数学选项。

识别/文字直取的成品在入库前过这一遍：已有 ``$...$`` / ``$$...$$`` 段一律不碰，
只处理段外的 gap。中文 gap 只包 1～2 个大写拉丁变量（``O``、``BD``），无中文 gap
若是纯数学内容整段包；``\\fillin`` / ``\\paren`` 作答位、URL、Markdown 链接目标
原样保留，只包装它们之间的普通文本；其余反斜杠命令所在的片段整片跳过，避免把
``\\triangle ABC`` 或整串选项包坏。
"""

from __future__ import annotations

import re

from jzo_plugin_sdk.content import latex_style_dict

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
# 内联选项标签：A. / B、 / C） 这类，出现就说明这段是整串选项，不整段包。
_OPTION_LABEL = re.compile(r"[A-HＡ-Ｈ]\s*[.．、:：)）]")
# 公式特征：至少有一个字母或希腊字母；纯数字（选项「1」「2」）不算公式，保持原文。
_MATH_LETTER = re.compile(r"[A-Za-z\u0370-\u03ff]")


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
        return _UPPER_WORD.sub(
            lambda match: match.group(1) if (
                (match.start() == 0 and left_block)
                or (match.end() == len(segment) and right_block)
            ) else "$" + match.group(1) + "$",
            segment,
        )
    core = segment.strip()
    if not core or left_block or right_block:
        return segment
    if _OPTION_LABEL.search(core) or not _MATH_LETTER.search(core):
        return segment
    return lead + "$" + core + "$" + trail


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
        pieces.append(_wrap_plain(
            text,
            after_math and index == first_plain,
            before_math and index == last_plain,
        ))
    return "".join(pieces)


def wrap_text(text: str) -> str:
    """按 ``math_spans`` 切段，只包装数学段外的 gap；已有公式段原样保留。"""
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
        pieces.append(text[start:end])
        cursor = end
    if cursor < len(text):
        pieces.append(_wrap_gap(text[cursor:], cursor > 0, False))
    return "".join(pieces)


def apply_document(document: dict) -> None:
    """原地处理题面的 ``stem`` 与 ``options[*].content``，不碰解析与答案。"""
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


__all__ = ["apply_document", "wrap_text"]
