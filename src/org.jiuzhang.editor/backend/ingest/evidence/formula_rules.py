"""公式结构本地规则：分式缺参/空分母与定界符成对检查（纯函数）。

参考 JudgePeach/math-question-bank（AGPL-3.0-only，已修改）：
``mathbank/import_formula_review.py`` 的空分母与残缺命令判据思路，
按九章算子口径重写并避免正则后行断言。
"""

from __future__ import annotations

import re

FRAC_CMD_RE = re.compile(r"\\(?:d|t)?frac(?![A-Za-z])")


def _group(text: str, start: int) -> tuple[str | None, int]:
    """从 ``start`` 起读一个平衡花括号组；不是 ``{`` 返回 (None, start)。"""
    if start >= len(text) or text[start] != "{":
        return None, start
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
                return text[start + 1:index], index + 1
        index += 1
    return text[start + 1:], len(text)


def fraction_problems(text: str) -> list[tuple[str, int]]:
    """``\\frac`` / ``\\dfrac`` / ``\\tfrac`` 缺参数或空分子分母 → [(kind, 位置)]。"""
    found: list[tuple[str, int]] = []
    for match in FRAC_CMD_RE.finditer(text):
        pos = match.end()
        while pos < len(text) and text[pos] in " \t":
            pos += 1
        numerator, after = _group(text, pos)
        if numerator is None:
            found.append(("formula_missing_arg", match.start()))
            continue
        while after < len(text) and text[after] in " \t":
            after += 1
        denominator, _end = _group(text, after)
        if denominator is None:
            found.append(("formula_missing_arg", match.start()))
        elif not denominator.strip():
            found.append(("formula_denominator", match.start()))
        elif not numerator.strip():
            found.append(("formula_missing_arg", match.start()))
    return found


def unbalanced_math(text: str) -> list[tuple[str, int]]:
    """不成对的 ``$`` / ``\\left``·``\\right`` / ``\\begin``·``\\end``。"""
    found: list[tuple[str, int]] = []
    stripped = re.sub(r"\\\$", "", text)
    if stripped.count("$") % 2:
        found.append(("formula_unbalanced", max(0, stripped.find("$"))))
    lefts = [match.start() for match in re.finditer(r"\\left(?![A-Za-z])", text)]
    rights = [match.start() for match in re.finditer(r"\\right(?![A-Za-z])", text)]
    if len(lefts) != len(rights):
        found.append(("formula_unbalanced", (lefts or rights or [0])[0]))
    stack: list[str] = []
    for match in re.finditer(r"\\(begin|end)\{([A-Za-z*]+)\}", text):
        action, name = match.group(1), match.group(2)
        if action == "begin":
            stack.append(name)
        elif not stack or stack.pop() != name:
            found.append(("formula_unbalanced", match.start()))
            break
    else:
        if stack:
            found.append(("formula_unbalanced", text.find("\\begin{")))
    return found
