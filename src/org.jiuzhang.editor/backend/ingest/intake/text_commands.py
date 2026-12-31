"""公式外文本/结构命令的整体保护（避免 _wrap_unprotected_math 拆开命令与花括号）。

``\\textbf{点评：}``、``\\text{当 }``、``\\textbf{由 $x=1$ 得}`` 在补裸公式
定界符前必须整体换占位符跳过；否则旧实现会按裸公式字符段把命令切成
``$\\textbf{$点评：}``，造成公式花括号不配对并被 ``answer_quality`` 整段拒收。
参考项目 ``latex_normalize`` 的文本命令白名单与 ``latex_preflight`` 的宏/花括号
口径保持一致：只识别完整命令+平衡参数，不改写公式内部。
"""
from __future__ import annotations

import re

_TEXT_COMMANDS = frozenset({
    "text", "textrm", "textsf", "texttt", "textnormal", "textbf", "textit",
    "textup", "textmd", "emph", "mbox", "hbox", "vbox", "verb", "Verb",
    "label", "tag", "url", "path",
})
_TEXT_COMMAND_RE = re.compile(r"\\([A-Za-z]+)(?![A-Za-z])")
_STRUCTURAL_COMMAND_RE = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}")
def _placeholder(index: int) -> str:
    """纯私用区字符占位：不含 ASCII/数字/反斜杠/$，不会被裸公式正则命中。"""
    chars: list[str] = []
    value = index + 1
    while value:
        value, remainder = divmod(value, 33)
        chars.append(chr(0xE000 + remainder))
    return "".join(chars)
def _brace_group_end(text: str, start: int) -> int:
    """``text[start] == '{'`` 起跳到配对 ``}`` 之后；未闭合则保护到文本尾。"""
    depth = 0
    index = start
    length = len(text)
    while index < length:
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
    return length
def protect_text_commands(text: str) -> tuple[str, dict[str, str]]:
    """把整个文本/结构命令（含嵌套花括号与内部公式）换占位符，稍后原样还原。

    ``\textbf{点评：}``、``\text{当 }``、``\textbf{由 $x=1$ 得}`` 都必须作为
    一个整体跳过：旧版只按裸公式字符段切，会把命令拆成 ``$\textbf{$点评：}``，
    既破坏花括号配对又把解析整段送进质量闸门拒收。
    """
    kept: dict[str, str] = {}
    parts: list[str] = []
    cursor = 0
    index = 0
    length = len(text)
    while index < length:
        if text[index] != "\\":
            index += 1
            continue
        if index + 1 < length and text[index + 1] == "\\":
            index += 2
            continue
        structural = _STRUCTURAL_COMMAND_RE.match(text, index)
        if structural:
            end = structural.end()
        else:
            match = _TEXT_COMMAND_RE.match(text, index)
            if not match or match.group(1) not in _TEXT_COMMANDS:
                index += 2
                continue
            end = match.end()
            if end < length and text[end] == "*":
                end += 1
            if match.group(1) in ("verb", "Verb") and end < length:
                delimiter = text[end]
                close = text.find(delimiter, end + 1)
                end = length if close < 0 else close + 1
            else:
                probe = end
                while probe < length and text[probe] in " \t":
                    probe += 1
                while probe < length and text[probe] == "[":
                    close = text.find("]", probe + 1)
                    if close < 0:
                        break
                    probe = close + 1
                    while probe < length and text[probe] in " \t":
                        probe += 1
                if probe < length and text[probe] == "{":
                    end = _brace_group_end(text, probe)
        marker = _placeholder(len(kept))
        kept[marker] = text[index:end]
        parts.extend((text[cursor:index], marker))
        cursor = index = end
    parts.append(text[cursor:])
    return "".join(parts), kept
def restore_text_commands(text: str, kept: dict[str, str]) -> str:
    for marker, original in reversed(list(kept.items())):
        text = text.replace(marker, original)
    return text

__all__ = ["protect_text_commands", "restore_text_commands"]
