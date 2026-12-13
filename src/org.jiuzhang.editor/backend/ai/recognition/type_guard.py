"""题型白名单与判定：AI 识别链唯一口径。

模型只许回五个 code；常见中文别名可映射，``选择题`` / ``choice`` 这类歧义写法
**不猜**，由调用方重试一次，仍不合法就交人工确认。落库前也必须过这里，避免
``document_from_ai`` 按选项结构把 ``proof`` 悄悄降成 ``solution``。
"""

from __future__ import annotations

import re
from typing import Any

QUESTION_TYPES = ("single_choice", "multiple_choice", "fill_blank", "solution", "proof")
CHOICE_TYPES = ("single_choice", "multiple_choice")

# 只收无歧义的常见写法；``选择题`` 不在表内，单独列为歧义值。
TYPE_ALIASES = {
    "single_choice": "single_choice",
    "single": "single_choice",
    "单选": "single_choice",
    "单选题": "single_choice",
    "单项选择题": "single_choice",
    "multiple_choice": "multiple_choice",
    "multiple": "multiple_choice",
    "多选": "multiple_choice",
    "多选题": "multiple_choice",
    "多项选择题": "multiple_choice",
    "fill_blank": "fill_blank",
    "fill": "fill_blank",
    "blank": "fill_blank",
    "填空": "fill_blank",
    "填空题": "fill_blank",
    "solution": "solution",
    "解答": "solution",
    "解答题": "solution",
    "proof": "proof",
    "证明": "proof",
    "证明题": "proof",
}
AMBIGUOUS_TYPES = frozenset({"选择", "选择题", "choice", "select", "selection"})

# 判据一（优先）：题干文字里写明的多选项。命中的一律按多选处理，答案只有 1 个字母
# 也不许把题型降成单选——那是模型漏答，不是题型变了。
MULTI_TITLE_MARKERS = (
    "多项选择",
    "多选题",
    "多项符合题目要求",
    "有多项符合",
    "（多选）",
    "(多选)",
)

PROMPT_RULES = """题型判定（type 只能填下面五个 code 之一，禁止中文、choice、unknown 或自由文本）：
- single_choice 单选：只有一个正确选项，答案是一个字母；
- multiple_choice 多选：两个及以上正确选项，或题面明确写「多选」，答案通常是多个字母；
- fill_blank 填空：题面留空待填，答案是一个数、式或短语，不需要完整过程；
- solution 解答：要求计算或说明完整过程，需要写步骤；
- proof 证明：要求证明结论，必须写证明过程。
判定顺序：先看题面是否写「多选」，再看答案字母个数与选项结构；解答与证明看是否要求证明；填空与解答看作答形态。
拿不准时 type 输出空串，不要挑一个相近的猜；系统会重识别一次，仍不合法就交人工确认。"""

TYPE_RETRY_PROMPT = """题型重试：上一轮 type 不是五个合法 code 之一，或用了「选择题」这类歧义写法。
请重新看题图，type 只能是 single_choice / multiple_choice / fill_blank / solution / proof 中一个；
仍拿不准就输出空串，不要写 choice、unknown 或中文。"""


class TypeUnresolved(ValueError):
    """题型缺失、歧义或与选项/答案结构矛盾；调用方最多重试一次。"""

    def __init__(self, reason: str, raw: Any = "") -> None:
        self.reason = str(reason or "题型不合法")
        self.raw = raw
        super().__init__(self.reason)


def answer_text(value: Any) -> str:
    if isinstance(value, list):
        return "".join(str(item) for item in value)
    if isinstance(value, dict):
        return str(value.get("final") or value.get("content") or "")
    return str(value or "")


def _choice_letters(answer: Any) -> list[str]:
    letters: list[str] = []
    for letter in re.findall(r"[A-H]", answer_text(answer).upper()):
        if letter not in letters:
            letters.append(letter)
    return letters


def _options(options: Any) -> list[dict[str, Any]]:
    """有效选项：有正文，或有图片（纯图选项的 content 允许为空）。"""
    return [item for item in (options or []) if isinstance(item, dict)
            and (str(item.get("content") or "").strip()
                 or item.get("image_ids"))]


def title_says_multi(stem: Any) -> bool:
    """判据一：题干标题/正文里明写「多选」。"""
    text = str(stem or "")
    return any(marker in text for marker in MULTI_TITLE_MARKERS)


def decide_choice_type(kind: Any, stem: Any, answer: Any,
                       options: Any = ()) -> tuple[str, str, bool]:
    """选择题的题型双重判定：标题优先，答案字母数兜底。

    返回（最终题型, 判据, 是否与入参冲突）；判据取值 title / answer_letters /
    context。入参不是选择题时原样返回 context——填空/解答题的答案里出现
    A–H 不能被当成选项字母。
    """
    current = str(kind or "")
    if current not in CHOICE_TYPES:
        return current, "context", False
    del options  # 结构性判据（选项 >= 2）在调用方已保证；这里只看标题与答案。
    letters = _choice_letters(answer)
    if title_says_multi(stem):
        return "multiple_choice", "title", current != "multiple_choice"
    if len(letters) >= 2:
        return "multiple_choice", "answer_letters", current != "multiple_choice"
    if len(letters) == 1:
        return "single_choice", "answer_letters", current != "single_choice"
    return current, "context", False


def resolve_type(raw: Any, *, options: Any = (), answer: Any = "") -> tuple[str | None, str]:
    """返回 ``(合法 code, "")`` 或 ``(None, 人话原因)``；绝不再按结构猜题型。"""
    text = str(raw or "").strip()
    key = re.sub(r"\s+", "", text).strip("`'\"").lower()
    if not key:
        return None, "模型没有给出题型"
    if key in AMBIGUOUS_TYPES:
        return None, "题型写法「%s」有歧义，不能猜成单选或多选" % text[:20]
    kind = TYPE_ALIASES.get(key)
    if kind is None:
        return None, "题型「%s」不在五种合法 code 内" % text[:20]

    opts = _options(options)
    if kind in CHOICE_TYPES and len(opts) < 2:
        return None, "%s 至少需要两个选项" % kind
    if kind not in CHOICE_TYPES and opts:
        return None, "%s 不应带选项数组" % kind
    letters = _choice_letters(answer)
    if kind == "single_choice" and len(letters) > 1:
        return None, "单选题答案含多个选项字母，更像多选"
    if kind == "multiple_choice" and letters and not 2 <= len(letters) <= 8:
        return None, "多选题答案必须是 2–8 个选项字母"
    return kind, ""
