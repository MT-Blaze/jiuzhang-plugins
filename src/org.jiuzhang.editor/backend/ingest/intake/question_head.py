"""题号行识别（单源）：整卷拆题、答案区切块、归属校验共用这一份口径。

除原有「1.」「1、」「1：」「第1题」外，也认题号后空格分隔的写法
（MinerU 会写「20 已知函数…」）。空格分支带上下文守卫：分数/得分点、
「1 2」这类数字串与「答案 / 解析 / 分析」等续行词不认作新题，避免误切；
「20 已知函数」「20 解方程」这类题面开头照常认。
"""

from __future__ import annotations

import re
from typing import Any

# 空格分隔题号后的上下文守卫：负向后顾里用 \s* 吸收可能被回溯的空白，
# 防止「\s+」少吞一个空格绕过守卫。
SPACE_GUARD = (
    r"(?!\s*(?:\d|[，。；;：:、．.）)\]】]|"
    r"分(?:\s|$|[）)])|得分|答案(?:\s|[:：]|$)|解析(?:\s|[:：]|$)|"
    r"分析(?:\s|[:：]|$)|解答(?:\s|[:：]|$)|点评|详解|故选|应选|故填|"
    r"所以|因此|即(?:\s|[:：]|$)|则(?:\s|$)|∵|∴|【))"
)

# 题号行：容忍行首 #/空格；写法「1.」「1、」「1．」「1：」「1。」「第1题」，
# 以及带上下文守卫的「20 已知函数…」。
# 页首 Markdown 标题（``# 10 月份阶段性质量检测``）不是题号行；但
# ``# 10. 已知函数``、``# 第10题`` 仍按题号认。
HEAD_RE = re.compile(
    r"^\s*(?!#{1,6}\s*\d{1,3}\s+(?!\d|[.．、:：。]))"
    r"#{0,6}\s*(?:第\s*(\d{1,3})\s*题|"
    r"(\d{1,3})\s*(?:[.．、:：。](?!\d)|\s+" + SPACE_GUARD + r"))"
)


def match(line: Any) -> re.Match[str] | None:
    """一行是否题号行；是则返回 match（group(1)/group(2) 为题号）。"""
    return HEAD_RE.match(str(line or ""))


def number_of(found: re.Match[str] | None) -> int | None:
    """从 ``match`` 结果取题号；取不到或非正数返回 None。"""
    if found is None:
        return None
    value = found.group(1) or found.group(2)
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def strip(line: Any) -> str:
    """剥掉行首题号标记（只剥一次），保留题面正文。"""
    return HEAD_RE.sub("", str(line or ""), count=1)
