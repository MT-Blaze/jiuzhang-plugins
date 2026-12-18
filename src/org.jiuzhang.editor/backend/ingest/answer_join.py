"""答案页识别结果 → 题目文档：按题号 join、逐条校验、只补空的。

答案页同时交「题号 → 答案」与「题号 → 解析」；题目清单（已有 doc）是唯一锚点，
这里不做 OCR、不联网、不猜顺序。对不上的答案丢弃并记日志；题目有、答案没有就
留空并记体检问题。校验不过的单条不写，已有合法答案/解析不覆盖。解析正文绝不
写进选择题的 answer.choice_keys；answer 与 solution 各自过门禁、各自补空。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk.content import question_text, unit_norm

from . import answer_extract
from .intake import answer_quality
from .intake import math_wrap
from .intake import notation
from .intake import ownership
from .quality import is_placeholder

__all__ = [
    "LONG_ANSWER_CHARS",
    "apply",
    "document_no",
    "plan",
    "repair_misplaced_solutions",
    "strip_relative_images",
]

# 解答/证明题的答案超过这个字数就按解析正文处理，绝不写进 answer。
LONG_ANSWER_CHARS = 150
_CHOICE_TYPES = ("single_choice", "multiple_choice")
_SOLUTION_TYPES = ("solution", "proof")
_LETTERS_RE = re.compile(r"[A-H]+")
_SEPARATORS_RE = re.compile(r"[\s,，、;；/]+")
_NUMBER_RE = re.compile(r"\d{1,3}")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)")
_HTML_IMAGE_RE = re.compile(
    r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.I)
_LANDED_IMAGE_PREFIXES = ("/static/", "asset://", "data:", "http://", "https://")


def strip_relative_images(text: Any) -> str:
    """删掉正文里未落盘的相对图片引用，已托管/外链图片原样保留。

    答案页回填只拿得到 MinerU 的整卷 Markdown，拿不到结果包里的图片字节；
    ``![](images/<hash>.jpg)`` 这类相对路径既不能当真实地址给前端，也不该
    留成「（配图未落盘）」。能落盘的图由整卷识别链路的
    ``attach_solution_images`` 提前换成 ``asset://`` / ``/static/...``。
    """
    if not isinstance(text, str) or not text:
        return text if isinstance(text, str) else ""
    dropped = [False]

    def replace(match: re.Match[str]) -> str:
        target = str(match.group(1) or "").strip()
        if target.startswith(_LANDED_IMAGE_PREFIXES):
            return match.group(0)
        dropped[0] = True
        return ""

    cleaned = _MD_IMAGE_RE.sub(replace, text)
    cleaned = _HTML_IMAGE_RE.sub(replace, cleaned)
    if dropped[0]:
        cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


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


def _missing_option_reason(missing: list[str]) -> str:
    """答案字母落在已解析选项之外：多半是选项被并项/漏识别，给出可定位提示。"""
    letters = "".join(missing)
    return "选项疑似缺 %s，请核对原题选项（答案字母 %s 不在选项里）" % (letters, letters)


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
        return not answer_extract.choice_key_problem(kind, keys)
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
        dict[int, tuple[dict[str, Any], dict[str, Any]]], list[int],
        dict[int, dict[str, Any]]]:
    """真实题目清单与占位题清单分开：占位题默认不参与按题号硬匹配。"""
    questions: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
    placeholders: dict[int, dict[str, Any]] = {}
    duplicates: list[int] = []
    for item in items or []:
        document = item.get("question") if isinstance(item, dict) else None
        if not isinstance(document, dict):
            continue
        number = document_no(document)
        if number is None:
            continue
        if is_placeholder(document):
            placeholders.setdefault(number, document)
            continue
        if number in questions:
            duplicates.append(number)
            continue
        questions[number] = (item, document)
    return questions, duplicates, placeholders


def _unique_records(records: list[dict[str, Any]],
                    warnings: list[str]) -> dict[int, dict[str, str]]:
    """答案页记录去重：同题号每个字段保留第一次出现；有冲突记一条日志。"""
    seen: dict[int, dict[str, str]] = {}
    for record in records or []:
        try:
            number = int(record.get("no"))
        except (TypeError, ValueError):
            continue
        answer = str(record.get("answer") or "").strip()
        solution = str(record.get("solution") or "").strip()
        if not answer and not solution:
            continue
        answer_only = bool(record.get("answer_only"))
        if number not in seen:
            seen[number] = {"answer": answer, "solution": solution,
                            "answer_only": answer_only}
            continue
        current = seen[number]
        current["answer_only"] = bool(current.get("answer_only")) or answer_only
        for field, label, value in (("answer", "答案", answer),
                                    ("solution", "解析", solution)):
            if not value:
                continue
            if not current[field]:
                current[field] = value
            elif current[field] != value:
                warnings.append("第 %d 题%s在答案页重复且不一致，保留第一次出现的"
                                % (number, label))
    return seen


def _solution_like(text: str) -> bool:
    """解答/证明题的答案正文判据：够长或带解题过程特征，按解析处理。"""
    if len(text) >= 60:
        return True
    return any(marker in text for marker in
               ("解：", "解:", "（1）", "(1)", "所以", "因此", "综上", "∵", "∴"))


def _existing_solution(document: dict[str, Any]) -> str:
    return str(document.get("solution") or "").strip()


_SOLUTION_KEY_RE = re.compile(r"[^0-9A-Za-z一-鿿]+")
_LATEX_COMMAND_RE = re.compile(r"\\[A-Za-z]+")


def _solution_key(text: str) -> str:
    """解析对账用的内容骨架：去掉公式定界、LaTeX 命令名、空白与标点，只留文字数字。"""
    plain = _LATEX_COMMAND_RE.sub("", str(text or ""))
    return _SOLUTION_KEY_RE.sub("", plain)


def _extends_solution(existing: str, incoming: str) -> bool:
    """已有解析是否被本次解析完整包含且更短（OCR 尾行截断 → 用更全的一份补全）。"""
    old, new = _solution_key(existing), _solution_key(incoming)
    if len(old) < 12 or len(new) <= len(old):
        return False
    if new.startswith(old):
        return True
    from difflib import SequenceMatcher

    return SequenceMatcher(None, old, new[:len(old)]).ratio() >= 0.9


def _build(document: dict[str, Any], number: int, record: dict[str, Any],
           rejected: list[dict[str, Any]],
           warnings: list[str] | None = None) -> dict[str, Any] | None:
    """一条答案页记录 → 写入计划；答案与解析分别过门禁，各自只补空的。

    逐字口径：answer/solution 原样写回，门禁只决定收不收、不替它改字；
    选择题的 choice_keys 是从答案字母还原出的结构字段，不是改写答案正文。
    """
    kind = str(document.get("type") or "")
    answer = str(record.get("answer") or "").strip()
    solution = str(record.get("solution") or "").strip()
    answer_problem = ownership.merged_problem(answer, number, strict=True)
    if answer_problem:
        rejected.append({"no": number, "part": "answer", "answer": answer,
                         "reason": answer_problem})
        if warnings is not None:
            warnings.append("第 %d 题：答案%s，已拒收" % (number, answer_problem))
        answer = ""
    solution_problem = ownership.merged_problem(solution, number, strict=True)
    if solution_problem:
        rejected.append({"no": number, "part": "solution", "solution": solution,
                         "reason": solution_problem})
        if warnings is not None:
            warnings.append("第 %d 题：解析%s，已拒收" % (number, solution_problem))
        solution = ""
    write: dict[str, Any] = {"no": number}
    if answer and not _valid_existing(document):
        if kind in _CHOICE_TYPES:
            verdict = answer_quality.check_answer(answer, document, number)
            if not verdict.ok:
                keys = normalize_choice(verdict.text or answer)
                options = set(_option_keys(document))
                missing = [key for key in keys if key not in options]
                if missing:
                    rejected.append({"no": number, "part": "answer",
                                     "answer": answer,
                                     "reason": _missing_option_reason(missing)})
                else:
                    rejected.append({"no": number, "part": "answer",
                                     "answer": answer,
                                     "reason": "质量门禁：%s"
                                               % "、".join(verdict.reasons)})
            else:
                # 只借门禁接受后的纯字母抽 keys；写回的答案仍是原页字母。
                keys = normalize_choice(verdict.text or answer)
                options = set(_option_keys(document))
                if not keys:
                    rejected.append({"no": number, "part": "answer", "answer": answer,
                                     "reason": "选择题答案不是单个选项字母（疑似解析正文）"})
                elif (problem := answer_extract.choice_key_problem(kind, keys)):
                    rejected.append({"no": number, "part": "answer", "answer": answer,
                                     "reason": problem})
                else:
                    missing = [key for key in keys if key not in options]
                    if missing:
                        rejected.append({"no": number, "part": "answer",
                                         "answer": answer,
                                         "reason": _missing_option_reason(missing)})
                    else:
                        write.update({"kind": "choice", "keys": keys,
                                      "answer": answer})
        elif kind == "fill_blank":
            verdict = answer_quality.check_answer(answer, document, number)
            if not verdict.ok:
                rejected.append({"no": number, "part": "answer", "answer": answer,
                                 "reason": "质量门禁：%s" % "、".join(verdict.reasons)})
            else:
                write.update({"kind": "text", "answer": answer})
        elif kind in _SOLUTION_TYPES:
            verdict = answer_quality.check_answer(answer, document, number)
            if not verdict.ok:
                rejected.append({"no": number, "part": "answer", "answer": answer,
                                 "reason": "质量门禁：%s" % "、".join(verdict.reasons)})
            elif (_solution_like(answer) and not solution
                  and not record.get("answer_only")):
                # 旧模型把整段解析塞在 answer 时，仍按解析落；有独立 solution 就各归各位。
                # 简明答案页（answer_only）里的「(1)…(2)…」是答案原文，不是解析。
                solution = answer
            else:
                write.update({"kind": "text", "answer": answer})
        else:
            rejected.append({"no": number, "part": "answer", "answer": answer,
                             "reason": "题型「%s」不接受答案页回填" % (kind or "未知")})
    existing_solution = _existing_solution(document)
    solution_extends = bool(solution and existing_solution
                            and _extends_solution(existing_solution, solution))
    if solution and (not existing_solution or solution_extends):
        answer_keys = (write.get("keys") if write.get("kind") == "choice"
                       else None)
        verdict = answer_quality.check_solution(solution, document, number,
                                                answer_keys=answer_keys)
        if not verdict.ok:
            rejected.append({"no": number, "part": "solution", "solution": solution,
                             "reason": "解析质量门禁：%s" % "、".join(verdict.reasons)})
        else:
            write["solution"] = solution
            if solution_extends:
                write["solution_extends"] = True
            write.setdefault("kind", "solution")
    if not write.get("answer") and not write.get("solution"):
        return None
    return write


def plan(items: list[dict[str, Any]], records: list[dict[str, Any]],
         warnings: list[str] | None = None) -> dict[str, Any]:
    """题目清单 × 答案页记录 → 写入计划与体检账；纯函数，不改文档。

    每条记录可同时带 answer 与 solution：答案只补空答案，解析只补空解析，
    两者分别过门禁。已有合法答案不挡解析回填，已有解析也不挡答案回填。
    """
    warnings = warnings if warnings is not None else []
    questions, duplicates, placeholders = _questions_of(items)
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
        record = answers[number]
        if number not in questions:
            entry = {"no": number, "answer": record["answer"]}
            if record["solution"]:
                entry["solution"] = record["solution"]
            dropped.append(entry)
            if number in placeholders:
                warnings.append(
                    "答案页第 %d 题对应占位题（尚未回填），未自动硬匹配，已丢弃"
                    % number)
            else:
                warnings.append("答案页第 %d 题在题目清单里没有对应题目，已丢弃"
                                % number)
            continue
        _item, document = questions[number]
        existing = _existing_solution(document)
        if record["solution"] and existing and not _extends_solution(
                existing, record["solution"]):
            warnings.append("第 %d 题已有解析，答案页解析未覆盖" % number)
        built = _build(document, number, record, rejected, warnings)
        if built is not None:
            writes.append(built)
            filled_numbers.add(number)
        elif _valid_existing(document) or _existing_solution(document):
            skipped.append(number)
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
    """按计划原地补文档；答案和解析各自只补空的，已有合法内容不覆盖。

    一条写入可以同时带答案和解析：答案已合法时仍可继续补解析，反之亦然。
    返回真正改动过的 item 列表（同一题只出现一次）。
    """
    warnings = warnings if warnings is not None else []
    questions, _duplicates, placeholders = _questions_of(items)
    changed: list[dict[str, Any]] = []
    for write in plan_data.get("writes") or []:
        number = int(write["no"])
        entry = questions.get(number)
        if entry is None:
            if number in placeholders:
                warnings.append("第 %d 题是占位题（尚未回填），未写入答案页内容"
                                % number)
            continue
        item, document = entry
        touched = False
        kind = str(write.get("kind") or "")
        # 答案区先按同一份记号标准洗一遍（与题干/解析同源，补集等符号归一），
        # 再把独立分数统一写大分式（只动数学段内的 \frac / \tfrac）；
        # 选择题仍只写选项字母，不受影响。
        answer = notation.promote_fractions(notation.clean(
            str(write.get("answer") or "").strip()))
        answer_problem = ownership.merged_problem(answer, number, strict=True)
        if answer_problem:
            warnings.append("第 %d 题：答案%s，已拒收" % (number, answer_problem))
            answer = ""
        if answer and not _valid_existing(document):
            if kind == "choice":
                keys = [str(key) for key in write.get("keys") or []]
                document["answer"] = {"kind": "choice", "choice_keys": keys,
                                      "final": "".join(keys)}
                answer_extract.mark_answer_source(
                    document, answer_extract.ANSWER_FROM_ORIGINAL)
                touched = True
            elif kind == "text":
                document["answer"] = {"kind": "text", "content": answer,
                                      "final": answer}
                answer_extract.mark_answer_source(
                    document, answer_extract.ANSWER_FROM_ORIGINAL)
                touched = True
        elif answer:
            warnings.append("第 %d 题已有合法答案，保留不覆盖" % number)
        solution = strip_relative_images(str(write.get("solution") or "").strip())
        solution_problem = ownership.merged_problem(solution, number, strict=True)
        if solution_problem:
            warnings.append("第 %d 题：解析%s，已拒收" % (number, solution_problem))
            solution = ""
        if solution:
            existing = _existing_solution(document)
            if existing and not write.get("solution_extends"):
                warnings.append("第 %d 题已有解析，答案页解析未覆盖" % number)
            else:
                if existing:
                    warnings.append("第 %d 题解析已按答案页补全缺失尾部" % number)
                document["solution"] = question_text.break_solution_sentences(
                    notation.clean(solution))["text"]
                touched = True
        if touched:
            math_wrap.apply_document(document)
            notation.normalize_document_parens(document)
            normalized = unit_norm.normalize_question(document)
            if normalized is not document:
                document.clear()
                document.update(normalized)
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
        if not isinstance(document, dict) or is_placeholder(document):
            continue
        if str(document.get("type") or "") not in _SOLUTION_TYPES:
            continue
        text = _answer_text(document.get("answer"))
        if len(text) < LONG_ANSWER_CHARS:
            continue
        number = document_no(document)
        problem = (ownership.merged_problem(text, number, strict=True)
                   if number is not None else "")
        if problem:
            warnings.append("第 %s 题 answer %s，未移入解析"
                            % (number, problem))
            continue
        existing = str(document.get("solution") or "").strip()
        text = strip_relative_images(text)
        if existing and text in existing:
            document.pop("answer", None)
        elif existing and existing in text:
            document["solution"] = text
            document.pop("answer", None)
        elif existing:
            document["solution"] = text + "\n\n" + strip_relative_images(existing)
            document.pop("answer", None)
        else:
            document["solution"] = text
            document.pop("answer", None)
        warnings.append("第 %s 题 answer 里是解析正文（%d 字），已移入 solution，"
                        "answer 清空" % (number if number is not None else "?", len(text)))
        document["solution"] = question_text.break_solution_sentences(
            notation.clean(math_wrap.wrap_text(
                str(document.get("solution") or ""))))["text"]
        notation.normalize_document_parens(document)
        changed.append(item)
    return changed
