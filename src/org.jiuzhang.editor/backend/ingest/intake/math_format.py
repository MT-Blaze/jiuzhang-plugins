"""公式格式门禁：拦住会让 MathJax 报错回退源码、或把公式排成纯文本的写法。

为什么要有这一层：答案页 AI 转录会把公式写成 ``a/(a+1)``、``√(2ab)``，还会在
集合建构式的「或」字两侧把一条 ``$...$`` 劈成两段（``$∁_UB={x|2≤x≤3$ 或 $x≥5}。$``）；
数学段的 ``$`` 定界、花括号或 ``\\left`` / ``\\right`` 一旦不配对，前端
``JzoMath.render`` 直接判失败、整条公式退回源码外露。这里只做机械语法判定，
不改写文本：不合规的解析由 ``answer_quality`` 拒收，绝不让坏公式落库。

纯函数：无 IO、无数据库、不打印、不联网。
"""

from __future__ import annotations

import re

__all__ = ["math_format_reasons"]

# 文本类命令的 {...} 里允许出现普通斜杠（如 \text{m/s}），判纯文本公式前先摘掉。
_TEXT_GROUP_RE = re.compile(
    r"\\(?:text|textrm|textit|textbf|textsf|texttt|mathrm|mathbf|mathit"
    r"|operatorname|mbox)\s*\{[^{}]*\}")
_LEFT_RIGHT_CMD_RE = re.compile(r"\\(left|right)(?![A-Za-z])")
_SLASH_DELIM_RE = re.compile(r"\\(?:left|right|middle)\s*/")
# 斜杠分式：两侧紧贴字母/数字/括号/集合花括号（排除 \frac 等命令本身）。
_SLASH_FRAC_RE = re.compile(r"[A-Za-z0-9)\]}]\s*/\s*[A-Za-z0-9({\[]")


def _strip_text_groups(span: str) -> str:
    text = span
    for _ in range(5):
        cleaned = _TEXT_GROUP_RE.sub("", text)
        if cleaned == text:
            break
        text = cleaned
    return text


def _scan_math_spans(text: str) -> tuple[list[str], bool]:
    """切出 ``$...$`` / ``$$...$$`` 的公式正文；返回（公式列表, 是否有未闭合定界）。"""
    spans: list[str] = []
    has_broken = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char != "$":
            index += 1
            continue
        display = index + 1 < length and text[index + 1] == "$"
        width = 2 if display else 1
        cursor = index + width
        closed = -1
        while cursor < length:
            current = text[cursor]
            if current == "\\":
                cursor += 2
                continue
            if current == "$":
                if display:
                    if cursor + 1 < length and text[cursor + 1] == "$":
                        closed = cursor
                        break
                else:
                    closed = cursor
                    break
            if not display and current == "\n":
                break
            cursor += 1
        if closed < 0:
            has_broken = True
            index += width
            continue
        spans.append(text[index + width:closed])
        index = closed + width
    return spans, has_broken


def _braces_balanced(span: str) -> bool:
    depth = 0
    index = 0
    length = len(span)
    while index < length:
        char = span[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                return False
        index += 1
    return depth == 0


def _left_right_balanced(span: str) -> bool:
    depth = 0
    for match in _LEFT_RIGHT_CMD_RE.finditer(span):
        if match.group(1) == "left":
            depth += 1
        else:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def math_format_reasons(text: object) -> list[str]:
    """检查文本里的公式写法，返回去重后的中文原因列表；空列表表示格式合格。"""
    source = str(text or "")
    if not source or "$" not in source:
        return []
    spans, has_broken = _scan_math_spans(source)
    reasons: list[str] = []
    if has_broken:
        reasons.append("公式定界符 $ 不配对")
    for span in spans:
        if not _braces_balanced(span):
            reasons.append("公式花括号不配对")
        if not _left_right_balanced(span):
            reasons.append("公式 \\left/\\right 不配对")
        plain = _strip_text_groups(span)
        if "√" in plain:
            reasons.append("公式用了纯文本根号 √")
        probe = _SLASH_DELIM_RE.sub("", plain)
        if _SLASH_FRAC_RE.search(probe):
            reasons.append("公式用了斜杠分式 a/b")
    return list(dict.fromkeys(reasons))
