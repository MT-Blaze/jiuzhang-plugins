"""答案/解析归属校验：发现合并了别的题/多组标记的块就拒收并记录。

归属校验只做机械判据：行首出现其他题号题头，或同一块里重复出现
【答案】【解析】【详解】【分析】【解答】【点评】，都视为合并块。
绝不尝试猜测切点或硬拼到当前题上。
"""

from __future__ import annotations

import re
from typing import Any

from . import question_head

_MARKER_RE = re.compile(r"【(答案|分析|解析|解答|点评|详解)】")
_CHECK_ORDER = ("答案", "解析", "详解", "分析", "解答", "点评")
# 解析正文里的合法步骤号只允许很小的序号，且后面紧跟步骤起始词；
# 其余行首 N. 一律按别题题头拒收（B-003 第 18 题解析混进第 14 题）。
_STEP_MAX = 5
_STEP_CUES_RE = re.compile(
    r"^\s*(?:当|由|因为|所以|则|令|原式|综上|故|即|将|代入|两边|同理|又)")
# 独立公式块（$$…$$ / \[…\]）里的行可能以数字开头（如换行后的
# `3 \left(2^{n-1}-1\right)+3=…`），那是公式内容不是题号题头。
_DISPLAY_TOGGLE_RE = re.compile(r"(?<!\\)\$\$|\\\[|\\\]")


def _display_math_lines(lines: list[str]):
    """逐行给出 ``(是否位于独立公式块内, 行文本)``；同一行开闭的 $$ 不算跨行。"""
    in_dollar = False
    in_bracket = False
    for raw_line in lines:
        masked = in_dollar or in_bracket
        yield masked, raw_line
        for token in _DISPLAY_TOGGLE_RE.findall(raw_line):
            if token == "$$":
                in_dollar = not in_dollar
            elif token == "\\[":
                in_bracket = True
            else:
                in_bracket = False


def _line_head_parts(raw_line: str, found: re.Match[str] | None,
                     number: int) -> tuple[str, str]:
    """返回（题号后首字符, 题号后正文），用于区分强题头与普通步骤号。"""
    if found is None:
        return "", ""
    line_text = raw_line.lstrip(" \t\u3000#")
    digits = str(number)
    position = line_text.find(digits)
    tail = line_text[position + len(digits):] if position >= 0 else ""
    return (tail[:1], tail[1:] if tail else "")


def merged_problem(text: Any, no: int, strict: bool = False) -> str:
    """返回合并块原因；干净返回空串。

    ``strict=True`` 时行首出现任何别的题号（含小号步骤）都判合并块；
    ``strict=False`` 仅放行「1. 当…」「2. 由…」这类小号且带步骤起始词的
    解析步骤，其余行首别题题头（如「14. 若不等式…」）默认判合并块。
    """
    if not isinstance(text, str) or not text.strip():
        return ""
    try:
        own = int(no)
    except (TypeError, ValueError):
        own = -1
    for masked, raw_line in _display_math_lines(text.splitlines()):
        if masked:
            continue
        found = question_head.match(raw_line)
        number = question_head.number_of(found)
        if number is None or number == own:
            continue
        head_char, rest = _line_head_parts(raw_line, found, number)
        if strict:
            return "含第 %d 题题头，疑似合并块" % number
        if not rest.strip():
            # 裸题号碎片（如解析里的「6、」）没有题面正文，不单独当别题题头；
            # 严格模式（AI 回写/占位题目标）仍拒收任何别题题号。
            continue
        if number > own:
            return "含第 %d 题题头，疑似合并块" % number
        # 「第N题」「N。」以及空格分隔题头都是强题头，不按步骤号放行。
        if bool(found.group(1)) or head_char in (" ", "\t", "\u3000", "。"):
            return "含第 %d 题题头，疑似合并块" % number
        if 0 < number <= _STEP_MAX and _STEP_CUES_RE.match(rest):
            continue
        return "含第 %d 题题头，疑似合并块" % number
    counts: dict[str, int] = {}
    for found in _MARKER_RE.finditer(text):
        key = found.group(1)
        counts[key] = counts.get(key, 0) + 1
    for key in _CHECK_ORDER:
        if counts.get(key, 0) > 1:
            return "含 %d 组【%s】，疑似合并块" % (counts[key], key)
    return ""
