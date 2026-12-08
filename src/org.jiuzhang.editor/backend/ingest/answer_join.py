"""答案页识别结果 → 题目文档：按题号 join、逐条校验、只补空的。

答案页只交「题号 → 答案」；题目清单（已有 doc）是唯一锚点，这里不做 OCR、
不联网、不猜顺序。对不上的答案丢弃并记日志；题目有、答案没有就留空并记体检
问题。校验不过的单条不写，已有合法答案不覆盖。解析正文绝不写进选择题的
answer.choice_keys。
"""

from __future__ import annotations

import re
from typing import Any

from . import answer_extract

__all__ = [
    "LONG_ANSWER_CHARS",
    "apply",
    "document_no",
    "plan",
    "repair_misplaced_solutions",
]

# 解答/证明题的答案超过这个字数就按解析正文处理，绝不写进 answer。
LONG_ANSWER_CHARS = 150
_CHOICE_TYPES = ("single_choice", "multiple_choice")
_SOLUTION_TYPES = ("solution", "proof")
_LETTERS_RE = re.compile(r"[A-H]+")
_SEPARATORS_RE = re.compile(r"[\s,，、;；/]+")
_NUMBER_RE = re.compile(r"\d{1,3}")


def document_no(document: dict[str, Any]) -> int | None:
    """题目文档的原卷题号；没有或不合法时返回 None。"""
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    match = _NUMBER_RE.search(str(source.get("question_no") or ""))
    return int(match.group()) if match else None


def _answer_text(answer: Any) -> str:
    if isinstance(answer, dict):
        return str(answer.get("final") or answer.get("content") or "").strip()
    return str(answer or "").strip()


def _option_keys(document: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for option in document.get("options") or []:
        if not isinstance(option, dict):
            continue
        key = str(option.get("key") or "").strip().upper()
        if key and key not in keys:
            keys.append(key)
    return keys


def _existing_keys(answer: Any) -> list[str]:
    if isinstance(answer, dict):
        return [str(key).strip().upper() for key in answer.get("choice_keys") or []]
    return []


def _valid_existing(document: dict[str, Any]) -> bool:
    """已有答案是否「非空且合法」；合法就不覆盖（只补空的）。"""
    kind = str(document.get("type") or "")
    if kind in _CHOICE_TYPES:
        keys = [key for key in _existing_keys(document.get("answer")) if key]
        options = set(_option_keys(document))
        if not keys or any(key not in options for key in keys):
            return False
        return kind != "single_choice" or len(keys) == 1
    text = _answer_text(document.get("answer"))
    if not text:
        return False
    if kind in _SOLUTION_TYPES and len(text) >= LONG_ANSWER_CHARS:
        return False
    return True


def normalize_choice(answer: str) -> list[str]:
    """把答案文字还原成选项字母；夹了别的字符就返回空（绝不猜）。"""
    text = str(answer or "").strip().upper()
    if not text:
        return []
    compact = _SEPARATORS_RE.sub("", text)
    if not compact or not _LETTERS_RE.fullmatch(compact):
        return []
    return [ch for ch in compact]


def _numbers(values: list[int], limit: int = 20) -> str:
    shown = "、".join(str(value) for value in values[:limit])
    if len(values) > limit:
        shown += " 等 %d 个" % len(values)
    return shown or "无"


def _questions_of(items: list[dict[str, Any]]) -> tuple[
        dict[int, tuple[dict[str, Any], dict[str, Any]]], list[int]]:
    questions: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
    duplicates: list[int] = []
    for item in items or []:
        document = item.get("question") if isinstance(item, dict) else None
        if not isinstance(document, dict):
            continue
        number = document_no(document)
        if number is None:
            continue
        if number in questions:
            duplicates.append(number)
            continue
        questions[number] = (item, document)
    return questions, duplicates


def _unique_records(records: list[dict[str, Any]],
                    warnings: list[str]) -> dict[int, str]:
    """答案页记录去重：同题号保留第一次出现；重复且不一致记一条日志。"""
    seen: dict[int, str] = {}
    for record in records or []:
        try:
            number = int(record.get("no"))
        except (TypeError, ValueError):
            continue
        answer = str(record.get("answer") or "").strip()
        if not answer:
            continue
        if number in seen:
            if seen[number] != answer:
                warnings.append("第 %d 题答案在答案页重复且不一致，保留第一次出现的"
                                % number)
            continue
        seen[number] = answer
    return seen


_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")


def _text_answer(text: str) -> str:
    """填空/短答案里的纯 LaTeX 补上行内公式定界符，展示口径与题干一致。"""
    value = str(text or "").strip()
    if value and "$" not in value and _LATEX_CMD_RE.search(value):
        return "$" + value + "$"
    return value


def _solution_like(text: str) -> bool:
    """解答/证明题的答案正文判据：够长或带解题过程特征，按解析处理。"""
    if len(text) >= 60:
        return True
    return any(marker in text for marker in
               ("解：", "解:", "（1）", "(1)", "所以", "因此", "综上", "∵", "∴"))


def _build(document: dict[str, Any], number: int, answer: str,
           rejected: list[dict[str, Any]]) -> dict[str, Any] | None:
    """一条答案 → 写入计划；校验不过就返回 None 并记拒绝原因。"""
    kind = str(document.get("type") or "")
    if kind in _CHOICE_TYPES:
        keys = normalize_choice(answer)
        options = set(_option_keys(document))
        if not keys:
            rejected.append({"no": number, "answer": answer,
                             "reason": "选择题答案不是单个选项字母（疑似解析正文）"})
            return None
        if kind == "single_choice" and len(keys) != 1:
            rejected.append({"no": number, "answer": answer,
                             "reason": "单选题答案必须是单个选项字母"})
            return None
        missing = [key for key in keys if key not in options]
        if missing:
            rejected.append({"no": number, "answer": answer,
                             "reason": "答案字母 %s 不在选项里" % "".join(missing)})
            return None
        return {"no": number, "kind": "choice", "keys": keys, "answer": answer}
    if kind == "fill_blank":
        return {"no": number, "kind": "text", "answer": _text_answer(answer)}
    if kind in _SOLUTION_TYPES:
        if _solution_like(answer):
            return {"no": number, "kind": "solution", "answer": answer}
        return {"no": number, "kind": "text", "answer": _text_answer(answer)}
    rejected.append({"no": number, "answer": answer,
                     "reason": "题型「%s」不接受答案页回填" % (kind or "未知")})
    return None


def plan(items: list[dict[str, Any]], records: list[dict[str, Any]],
         warnings: list[str] | None = None) -> dict[str, Any]:
    """题目清单 × 答案页记录 → 写入计划与体检账；纯函数，不改文档。"""
    warnings = warnings if warnings is not None else []
    questions, duplicates = _questions_of(items)
    numbers = sorted(questions)
    if duplicates:
        warnings.append("题目清单题号重复：第 %s 题，保留第一条"
                        % _numbers(sorted(set(duplicates))))
    missing_numbers: list[int] = []
    if numbers:
        expected = list(range(1, numbers[-1] + 1))
        missing_numbers = [number for number in expected if number not in questions]
        if missing_numbers:
            warnings.append("题目清单题号不连续：缺第 %s 题" % _numbers(missing_numbers))
    answers = _unique_records(records, warnings)
    if len(answers) > len(questions):
        warnings.append("答案页返回 %d 条，多于题目 %d 道，对不上题号的按丢弃处理"
                        % (len(answers), len(questions)))
    writes: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    skipped: list[int] = []
    filled_numbers: set[int] = set()
    for number in sorted(answers):
        answer = answers[number]
        if number not in questions:
            dropped.append({"no": number, "answer": answer})
            warnings.append("答案页第 %d 题在题目清单里没有对应题目，已丢弃" % number)
            continue
        _item, document = questions[number]
        if _valid_existing(document):
            skipped.append(number)
            continue
        built = _build(document, number, answer, rejected)
        if built is not None:
            writes.append(built)
            filled_numbers.add(number)
    missing_answers = [number for number in numbers if number not in answers]
    if missing_answers:
        warnings.append("答案页没覆盖第 %s 题，保持留空（不猜、不复制别的题）"
                        % _numbers(missing_answers))
    return {
        "writes": writes,
        "dropped": dropped,
        "rejected": rejected,
        "skipped": skipped,
        "missing_answer_numbers": missing_answers,
        "missing_question_numbers": missing_numbers,
        "question_numbers": numbers,
        "filled_numbers": sorted(filled_numbers),
    }


def apply(items: list[dict[str, Any]], plan_data: dict[str, Any],
          warnings: list[str] | None = None) -> list[dict[str, Any]]:
    """按计划原地补文档；只补空的，已有合法答案不覆盖。返回改动的 item 列表。"""
    warnings = warnings if warnings is not None else []
    questions, _duplicates = _questions_of(items)
    changed: list[dict[str, Any]] = []
    for write in plan_data.get("writes") or []:
        number = int(write["no"])
        entry = questions.get(number)
        if entry is None:
            continue
        item, document = entry
        if _valid_existing(document):
            warnings.append("第 %d 题已有合法答案，保留不覆盖" % number)
            continue
        kind = str(write.get("kind") or "")
        answer = str(write.get("answer") or "").strip()
        if kind == "choice":
            keys = [str(key) for key in write.get("keys") or []]
            document["answer"] = {"kind": "choice", "choice_keys": keys,
                                  "final": "".join(keys)}
            # 答案页是原卷印出来的答案：来源标记写 original（2026-12-08 三档口径），
            # 老师据此知道这一颗不用怀疑。只在真写了 answer 的这一支落下，别处不动。
            answer_extract.mark_answer_source(document, answer_extract.ANSWER_FROM_ORIGINAL)
        elif kind == "text":
            document["answer"] = {"kind": "text", "content": answer,
                                  "final": answer}
            answer_extract.mark_answer_source(document, answer_extract.ANSWER_FROM_ORIGINAL)
        elif kind == "solution":
            existing = str(document.get("solution") or "").strip()
            if existing:
                warnings.append("第 %d 题已有解析，答案页解析未覆盖" % number)
                continue
            document["solution"] = answer
        else:
            continue
        changed.append(item)
    return changed


def repair_misplaced_solutions(items: list[dict[str, Any]],
                               warnings: list[str] | None = None
                               ) -> list[dict[str, Any]]:
    """解答/证明题的 answer 里塞着整段解析时，把它移进 solution 并清空 answer。

    只认「长文本」这一条机械判据，不做语义猜测；移动不丢字：原有解析不为空且
    互不包含时，按「answer 在前、原解析在后」拼接，并记一条日志。
    """
    warnings = warnings if warnings is not None else []
    changed: list[dict[str, Any]] = []
    for item in items or []:
        document = item.get("question") if isinstance(item, dict) else None
        if not isinstance(document, dict):
            continue
        if str(document.get("type") or "") not in _SOLUTION_TYPES:
            continue
        text = _answer_text(document.get("answer"))
        if len(text) < LONG_ANSWER_CHARS:
            continue
        existing = str(document.get("solution") or "").strip()
        if existing and text in existing:
            document.pop("answer", None)
        elif existing and existing in text:
            document["solution"] = text
            document.pop("answer", None)
        elif existing:
            document["solution"] = text + "\n\n" + existing
            document.pop("answer", None)
        else:
            document["solution"] = text
            document.pop("answer", None)
        number = document_no(document)
        warnings.append("第 %s 题 answer 里是解析正文（%d 字），已移入 solution，"
                        "answer 清空" % (number if number is not None else "?", len(text)))
        changed.append(item)
    return changed
