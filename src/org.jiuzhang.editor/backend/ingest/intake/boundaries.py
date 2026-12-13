"""原文切题边界：页脚与节标题不进题干，也只有真题号才切段。

页脚「数学试题第 N 页（共 N 页）」和节标题「一、选择题 / 二、多选题 /
三、填空题 / 四、解答题」是版面导航，不是题；它们粘在题尾会把选项 D
或下一题题干带脏。题号只认行首阿拉伯数字加点/顿号与「第 N 题」，
「（1）」这类小问标号不再冒充主问题题号——它是 15 题以后被并进上一题的根因。
"""

from __future__ import annotations

import re

# 主问题题号：行首「1.」「1、」「第 1 题」；不认「（1）」小问标号。
HEAD_NUM_RE = re.compile(
    r"^\s*(?:第\s*([0-9]{1,3})\s*题|([0-9]{1,3})\s*[\.．、:：])"
)
# 小问/整卷题号兜底：只有「（1）」「(1)」这类标号时仍按题号切，保持旧口径。
SUB_HEAD_NUM_RE = re.compile(
    r"^\s*(?:第\s*([0-9]{1,3})\s*题|[\(（]?\s*([0-9]{1,3})\s*[\)）\.．、:：])"
)
# 小节标题：一、单项选择题 / 二、多项选择题 / 三、填空题 / 四、解答题…
# 标题词必须排在「选择题」前面，否则「单项选择题」会先被短词截成正文头。
SECTION_RE = re.compile(
    r"^\s*[一二三四五六七八九十]{1,2}\s*[、.．]\s*"
    r"(单项选择题|多项选择题|不定项选择题|单选题|多选题|选择题|填空题|解答题|证明题)"
    r"(?![\u4e00-\u9fff])"
)
# 页脚单源自此：数学试题第 1 页（共 5 页）；空白与全/半角括号都认。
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


def is_question_head(line: str) -> bool:
    """行首是不是主问题题号；小问「（1）」不算。"""
    return bool(HEAD_NUM_RE.match(str(line or "")))
