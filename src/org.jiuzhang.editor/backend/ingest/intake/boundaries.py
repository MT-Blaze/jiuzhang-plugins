'原文切题边界：页脚与节标题不进题干，也只有真题号才切段。'
from __future__ import annotations
import re
HEAD_NUM_RE = re.compile(
    r"^\s*(?:第\s*([0-9]{1,3})\s*题|([0-9]{1,3})\s*[\.．、:：])"
)
SUB_HEAD_NUM_RE = re.compile(
    r"^\s*(?:第\s*([0-9]{1,3})\s*题|[\(（]?\s*([0-9]{1,3})\s*[\)）\.．、:：])"
)
SECTION_RE = re.compile(
    r"^\s*[一二三四五六七八九十]{1,2}\s*[、.．]\s*"
    r"(单项选择题|多项选择题|不定项选择题|单选题|多选题|选择题|填空题|解答题|证明题)"
    r"(?![\u4e00-\u9fff])"
)
FOOTER_RE = re.compile(
    r"^\s*(?:数学试题\s*)?第\s*\d+\s*页\s*[（(]\s*共\s*\d+\s*页\s*[）)]\s*$"
)
_SPACE_RE = re.compile(r"[\s\u00a0\u3000]+")
def is_furniture(line: str) -> bool:
    """这一行是不是版面导航（页脚/节标题），切题前整行剥掉。"""
    text = str(line or "")
    if not text.strip():
        return False
    if SECTION_RE.match(text):
        return True
    return bool(FOOTER_RE.match(_SPACE_RE.sub(" ", text)))
def strip_furniture(text: str) -> str:
    """逐行剥页脚与节标题；节标题折行说明整块剥到下一题号。"""
    kept: list[str] = []
    skipping_section = False
    for line in str(text or "").split("\n"):
        if skipping_section:
            if HEAD_NUM_RE.match(line) or SUB_HEAD_NUM_RE.match(line):
                skipping_section = False
            elif not line.strip():
                continue
            else:
                continue
        if SECTION_RE.match(line):
            skipping_section = True
            continue
        if is_furniture(line):
            continue
        kept.append(line)
    return "\n".join(kept)
