'题号行识别（单源）：整卷拆题、答案区切块、归属校验共用这一份口径。'
from __future__ import annotations
import re
from typing import Any
SPACE_GUARD = (
    r"(?!\s*(?:\d|[，。；;：:、．.）)\]】]|"
    r"分(?:\s|$|[）)])|得分|答案(?:\s|[:：]|$)|解析(?:\s|[:：]|$)|"
    r"分析(?:\s|[:：]|$)|解答(?:\s|[:：]|$)|点评|详解|故选|应选|故填|"
    r"所以|因此|即(?:\s|[:：]|$)|则(?:\s|$)|∵|∴|【))"
)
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
