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
- single_choice 单选：题面只有一项正确，答案只能是一个字母；
- multiple_choice 多选：题面要求选出所有正确项，或明确写「多选」；必须逐项证明其余选项有反例，不能只凭猜测；
- fill_blank 填空：题面留空待填，答案是一个数、式或短语，不需要完整过程；
- solution 解答：要求计算或说明完整过程，需要写步骤；
- proof 证明：要求证明结论，必须写证明过程。
判定顺序：先从题干文字、设问方式和选项结构独立判断题型，不得用你算出的答案字母个数反向推断题型；
解答与证明看是否要求证明；填空与解答看作答形态。
拿不准时 type 输出空串，不要挑一个相近的猜；系统会重识别一次，仍不合法就交人工确认。

选择题答案复核（选择题必须同时输出 option_checks）：
- option_checks 是数组，必须逐个覆盖每个选项：{"key":"A","verdict":"true"|"false","reason":"具体依据"}；
- 每个选项必须独立验证：verdict=true 要写出成立的具体理由/推导；verdict=false 要写出不成立的具体计算、反例或性质，禁止循环论证；
- reason 必须写清具体依据（如代入值、公式化简、定义判断），禁止写「答案就是 A」「故选 A」「与答案一致」这类空话；
- answer 只能由 verdict=true 的选项得出且必须完全一致：单选恰有 1 个 true 且 answer 恰 1 个字母；
  多选至少 2 个 true、只选必然成立的选项，answer 字母与 true 集合完全一致；绝不允许先写答案再套理由。"""
SINGLE_TITLE_MARKERS = ("单项选择", "单选题", "单选", "只有一个符合", "（单选）", "(单选)")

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


_CIRCULAR_REASON = re.compile(
    r"(因为答案|由答案|根据答案|按答案|答案(是|为|选|写)|题干已给|题目已给|已知答案|"
    r"故选|所以选|因此选|因此答案|所以答案|与答案一致|和答案一致|^答案)")
_EMPTY_REASON = re.compile(
    r"^(该|此)?(选项|项)?[A-Ha-h]?(项)?\s*(是|为)?\s*(正确|错误|对的|错的|对|错|成立|不成立)?[。.\s]*$")


def _verdict(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"true", "1", "yes", "对", "正确", "成立", "是"}:
        return True
    if text in {"false", "0", "no", "错", "错误", "不成立", "否"}:
        return False
    return None


def _concrete_reason(reason: str) -> bool:
    text = re.sub(r"\s+", "", str(reason or ""))
    if len(text) < 4:
        return False
    if _CIRCULAR_REASON.search(text) or _EMPTY_REASON.match(text):
        return False
    return True


def verify_choice_answer(kind: Any, stem: Any, options: Any, answer: Any,
                         option_checks: Any) -> tuple[bool, str, str, list[str]]:
    """选择题复核门禁：逐项检查 + 答案字母必须由 verdict=true 推出。

    返回 ``(是否通过, 错误码, 人话原因, 选中字母)``。非选择题不在这里拦，
    返回通过；选择题缺 option_checks、漏项、理由空话/循环、答案与判项不一致
    或题面明写多选却判单选，一律不通过。
    """
    if kind not in CHOICE_TYPES:
        return True, "", "", _choice_letters(answer)
    keys = [str(item.get("key") or "").strip().upper()
            for item in _options(options)]
    if any(not key for key in keys) or len(set(keys)) != len(keys) or len(keys) < 2:
        return False, "ANSWER_NEEDS_REVIEW", "选项标号缺失、重复或不足两个", []
    if kind == "single_choice" and title_says_multi(stem):
        return False, "TYPE_NEEDS_REVIEW", "题干明确要求多选，不能判成单选", []
    if kind == "multiple_choice" and any(
            marker in str(stem or "") for marker in SINGLE_TITLE_MARKERS):
        return False, "TYPE_NEEDS_REVIEW", "题干明确要求单选，不能判成多选", []
    checks = option_checks if isinstance(option_checks, list) else []
    if not checks:
        return False, "ANSWER_NEEDS_REVIEW", "选择题没有输出 option_checks 逐项复核", []
    verdicts: dict[str, bool] = {}
    for raw in checks:
        if not isinstance(raw, dict):
            return False, "ANSWER_NEEDS_REVIEW", "option_checks 项必须是对象", []
        key = str(raw.get("key") or "").strip().upper()
        if key not in keys:
            return False, "ANSWER_NEEDS_REVIEW", "选项复核出现不存在的标号「%s」" % key[:8], []
        if key in verdicts:
            return False, "ANSWER_NEEDS_REVIEW", "选项 %s 的复核重复出现" % key, []
        verdict = _verdict(raw.get("verdict"))
        if verdict is None:
            return False, "ANSWER_NEEDS_REVIEW", "选项 %s 的 verdict 不是 true/false" % key, []
        reason = str(raw.get("reason") or "")
        if not _concrete_reason(reason):
            return False, "ANSWER_NEEDS_REVIEW", (
                "选项 %s 的复核理由太空泛或属于循环论证（%s）"
                % (key, reason.strip()[:24] or "空")), []
        verdicts[key] = verdict
    missing = [key for key in keys if key not in verdicts]
    if missing:
        return False, "ANSWER_NEEDS_REVIEW", (
            "option_checks 没有覆盖全部选项，缺 %s" % "、".join(missing)), []
    true_keys = sorted(key for key, value in verdicts.items() if value)
    letters = sorted(_choice_letters(answer))
    if kind == "single_choice":
        if len(true_keys) != 1:
            return False, "ANSWER_NEEDS_REVIEW", (
                "单选题逐项复核恰应有 1 个成立项，实际 %d 个" % len(true_keys)), []
        if len(letters) != 1:
            return False, "ANSWER_NEEDS_REVIEW", "单选题答案必须恰为 1 个字母", []
    else:
        if len(true_keys) < 2:
            return False, "ANSWER_NEEDS_REVIEW", (
                "多选题逐项复核至少应有 2 个成立项，实际 %d 个" % len(true_keys)), []
        if not 2 <= len(letters) <= 8:
            return False, "ANSWER_NEEDS_REVIEW", "多选题答案必须是 2–8 个字母", []
    if letters != true_keys:
        return False, "ANSWER_NEEDS_REVIEW", (
            "答案字母 %s 与逐项复核成立项 %s 不一致"
            % ("".join(letters) or "空", "".join(true_keys) or "空")), []
    return True, "", "", true_keys
