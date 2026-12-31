'答案/解析归属校验：发现合并了别的题/多组标记的块就拒收并记录。'
from __future__ import annotations
import re
from typing import Any
from . import question_head
_MARKER_RE = re.compile(r"【(答案|分析|解析|解答|点评|详解)】")
_CHECK_ORDER = ("答案", "解析", "详解", "分析", "解答", "点评")
_STEP_MAX = 5
_STEP_CUES_RE = re.compile(
    r"^\s*(?:当|由|因为|所以|则|令|原式|综上|故|即|将|代入|两边|同理|又)")
_DISPLAY_TOGGLE_RE = re.compile(r"(?<!\\)\$\$|\\\[|\\\]")
# 「90 厘米」「5 m」这类以数值＋单位开头的行是答案/结果，不是第 90 题题头。
_QUANTITY_LINE_RE = re.compile(
    r"^\s*#{0,6}\s*\d{1,3}(?:\.\d+)?\s*"
    r"(?:平方厘米|平方毫米|平方米|立方厘米|立方分米|立方米|毫升|千米|厘米|毫米|分米|"
    r"千克|克|吨|米|分钟|小时|秒|度|元|个|人|页|题|升|天|年|月|日|"
    r"kg|mg|mL|min|cm|mm|km|Pa|Hz|mol|m|g|s|h|L|N|W|V|A|J|K)"
    r"(?![A-Za-z])(?:\s|$|[，。；：,.;:、）)])")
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
    '返回合并块原因；干净返回空串。'
    if not isinstance(text, str) or not text.strip():
        return ""
    try:
        own = int(no)
    except (TypeError, ValueError):
        own = -1
    in_table = False
    for masked, raw_line in _display_math_lines(text.splitlines()):
        line_low = raw_line.strip().lower()
        if "\\begin{tabular}" in line_low or "<table" in line_low:
            in_table = True
        if in_table:
            if "\\end{tabular}" in line_low or "</table>" in line_low:
                in_table = False
            continue
        if masked:
            continue
        found = question_head.match(raw_line)
        number = question_head.number_of(found)
        if number is None or number == own:
            continue
        if _QUANTITY_LINE_RE.match(raw_line):
            continue
        head_char, rest = _line_head_parts(raw_line, found, number)
        if strict:
            return "含第 %d 题题头，疑似合并块" % number
        if not rest.strip():
            continue
        if number > own:
            return "含第 %d 题题头，疑似合并块" % number
        if bool(found.group(1)):
            # 「第 N 题…」后面直接接正文（没有空白/冒号/句号/【）且 N 小于本题时，
            # 通常是解析里引用前面题目的结论（如「第 3 题已证得…」「第 3 题解析图」），
            # 不是又开了一道题。
            line_text = raw_line.lstrip(" \t\u3000#")
            after_head = re.sub(r"^\s*第\s*\d{1,3}\s*题", "", line_text, count=1)
            if (not after_head
                    or (after_head[0] not in (" ", "\t", "\u3000", "：", ":", "、",
                                              ".", "．", "。", "【"))):
                continue
            return "含第 %d 题题头，疑似合并块" % number
        if head_char in (" ", "\t", "\u3000", "。"):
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
