"""把答案区的一条记录补进题目文档：**只填空**，已有内容一律不覆盖。

答案区解析在 ``solutions``；这里只做「答案 → 契约文档」的落地，除 ``re`` 与
底座清洗工具外不碰 IO、不联网。题型缺失时按速查表 letters 兜底记录，绝不猜。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk.content import question_parser, question_text, unit_norm

from ..quality import is_placeholder
from . import answer_quality
from . import math_wrap
from . import notation
from . import solution_fields, solution_split
from . import solutions
from .ownership import merged_problem

__all__ = ["apply_entry", "match_choice_keys"]

_CHOICE_TYPES = ("single_choice", "multiple_choice")
_TYPE_LABELS = {"solution": "解答题", "proof": "证明题", "fill_blank": "填空题"}


def _type_label(document: dict[str, Any]) -> str:
    kind = str(document.get("type") or "")
    return _TYPE_LABELS.get(kind, kind or "未知题型")


def _choice_answer_copy(answer_text: str) -> str:
    """选择题答案去公式定界/包裹命令，只留字母视角用于对选项。"""
    text = str(answer_text or "").strip().upper()
    text = re.sub(r"\\(?:mathrm|text|mathbf|mathsf)\s*\{\s*([A-H])\s*\}", r"\1", text)
    return text.replace("$", "").strip()


def match_choice_keys(answer_text: str, options: list[dict[str, str]]) -> list[str]:
    """把答案文字对上选项字母：对不上就返回空（**绝不猜**）。"""
    text = str(answer_text or "").strip()
    if not text:
        return []
    upper = _choice_answer_copy(text)
    letters = re.findall(r"[A-H]", upper)
    residue = re.sub(r"[A-H\s,，、;；]", "", upper)
    if letters and not residue:
        known = {option["key"] for option in options}
        # 答案里出现选项表没有的字母：整条拒收，绝不悄悄删掉缺的字母后落一个残答案。
        if any(letter not in known for letter in letters):
            return []
        return list(dict.fromkeys(letters))
    for option in options:
        if option["content"].strip() == text.replace("$", "").strip():
            return [option["key"]]
    return []


def _pure_letters(answer_text: str) -> list[str]:
    """纯字母答案（可夹分隔符/公式包裹）→ 去重字母；否则空。用于缺选项时先记答案。"""
    upper = _choice_answer_copy(answer_text)
    letters = re.findall(r"[A-H]", upper)
    residue = re.sub(r"[A-H\s,，、;；]", "", upper)
    if letters and not residue:
        return list(dict.fromkeys(letters))
    return []


def _existing_final(answer: Any) -> str:
    """已有答案的最终值：choice 取 final，text 取 content/字符串。"""
    if isinstance(answer, dict):
        return str(answer.get("final") or answer.get("content") or "").strip()
    return str(answer or "").strip()


def _existing_keys(answer: Any) -> list[str]:
    if isinstance(answer, dict):
        return [str(key) for key in answer.get("choice_keys") or []]
    return []


def _answer_from(document: dict[str, Any]) -> str:
    own = (document.get("extensions") or {}).get("org.jiuzhang.editor")
    return str(own.get("answer_from") or "") if isinstance(own, dict) else ""


def _clear_answer_source(document: dict[str, Any]) -> None:
    """答案清空后来源标记一并摘掉，避免「空答案」还挂着 original。"""
    own = (document.get("extensions") or {}).get("org.jiuzhang.editor")
    if isinstance(own, dict):
        own.pop("answer_from", None)


def _choice_problem(document: dict[str, Any], keys: list[str]) -> str:
    """答案字母数硬校验（单选 1 / 多选 2–8），与落库收口同一口径。"""
    from ..answer_extract import choice_key_problem

    return choice_key_problem(str(document.get("type") or ""), keys)


def apply_entry(document: dict[str, Any], entry: solutions.AnswerEntry,
                warnings: list[str],
                replace_suspicious: bool = False) -> dict[str, Any]:
    """把答案区的一条记录原地补进题目文档：**只填空**，已有内容一律不覆盖。

    ``replace_suspicious=True`` 时例外：已有内容过不了质量门禁、而本次答案区
    通过了门禁，就用这一份替换旧的可疑内容（批量重跑修坏数据的唯一入口）。
    其余情况仍是「已有合法内容不覆盖」。

    有选项按选项字母回填，≥2 个字母判多选；缺选项时只有选择题记 choice 答案、
    不改题型也不造选项，解答/填空/证明题则答案留空只给警示（硬落 choice 会被
    契约整题拒收）；填空题写 text 答案；解答题不写答案。解析只在题目原本
    没有解析时补，清洗走与单题识别同一套 ``clean_recognized_text``。

    返回 ``{"answer": Verdict, "solution": Verdict}`` 供批量回填统计
    「通过 / 可疑」；没有对应部分时返回 ``None``。
    """
    label = "第 %d 题" % entry.no
    gate: dict[str, Any] = {"answer": None, "solution": None}
    strict = bool(is_placeholder(document))
    raw_incoming = str(entry.answer or "").strip()
    incoming_problem = merged_problem(raw_incoming, entry.no, strict=strict)
    if incoming_problem:
        warnings.append("%s：答案%s，已拒收" % (label, incoming_problem))
        raw_incoming = ""
    raw_solution = str(entry.solution or "").strip()
    solution_problem = merged_problem(raw_solution, entry.no, strict=strict)
    if solution_problem:
        warnings.append("%s：解析%s，已拒收" % (label, solution_problem))
        raw_solution = ""
    incoming_gate = (answer_quality.check_answer(raw_incoming, document, entry.no)
                     if raw_incoming else None)
    gate["answer"] = incoming_gate
    if incoming_gate is not None and not incoming_gate.ok:
        warnings.append("%s：答案可疑（%s），未回填"
                        % (label, "、".join(incoming_gate.reasons)))
    elif incoming_gate is not None and incoming_gate.fixed:
        warnings.append("%s：答案已按题干规则修复（%s）"
                        % (label, "、".join(incoming_gate.fixed[:4])))
    incoming = incoming_gate.text if incoming_gate and incoming_gate.ok else ""
    # 答案区先按同一份记号标准洗一遍（与题干/解析同源，补集等符号归一），
    # 再把独立分数统一写大分式：只收敛数学段内的 \frac / \tfrac，
    # 其余字符与段外正文一个字不动。与 old_final 比较也用收敛后的写法，
    # 避免「已有 \dfrac、答案区写 \frac」被误判成答案不一致。
    incoming = notation.promote_fractions(notation.clean(incoming))
    options = document.get("options") or []
    existing = document.get("answer")
    old_final = _existing_final(existing)
    existing_gate = (answer_quality.check_answer(old_final, document, entry.no)
                     if old_final else None)
    replace_answer = bool(replace_suspicious and incoming and existing_gate
                          and not existing_gate.ok)
    if incoming and options:
        keys = match_choice_keys(incoming, options)
        old_keys = _existing_keys(existing)
        problem = _choice_problem(document, keys) if keys else ""
        if problem:
            warnings.append("%s：%s，答案「%s」未写入" % (label, problem, incoming))
        elif keys:
            if old_keys and sorted(old_keys) != sorted(keys):
                if replace_answer:
                    _write_choice(document, keys)
                    warnings.append("%s：旧答案可疑，已用答案区「%s」替换"
                                    % (label, "".join(keys)))
                else:
                    warnings.append("%s：答案「%s」与已有「%s」不一致，保留已有"
                                    % (label, "".join(keys), "".join(old_keys)))
            elif not old_keys:
                _write_choice(document, keys)
        elif old_keys or old_final:
            warnings.append("%s：答案区「%s」对不上选项，保留已有" % (label, incoming))
        else:
            warnings.append("%s：答案区「%s」对不上选项，留空" % (label, incoming))
    elif incoming and entry.kind == "choice":
        keys = _pure_letters(incoming)
        old_keys = _existing_keys(existing)
        if not keys:
            warnings.append("%s：答案区「%s」不像选项字母，留空" % (label, incoming))
        elif str(document.get("type") or "") not in _CHOICE_TYPES:
            # 缺选项的解答/填空/证明题落 choice 答案会被契约整题拒收
            # （解答/证明只收 text/expression/proof），题干也跟着丢。这里只警示、
            # 答案留空，题干原样保留，等选项补齐或人工改题型后再回填。
            if old_keys or old_final:
                warnings.append("%s：答案区「%s」是选项字母，但本题是%s且没有选项，"
                                "保留已有答案，未按选项回填"
                                % (label, "".join(keys), _type_label(document)))
            else:
                warnings.append("%s：答案区「%s」是选项字母，但本题是%s且没有选项，"
                                "答案留空；补上选项后才会按选择答案回填"
                                % (label, "".join(keys), _type_label(document)))
        elif _choice_problem(document, keys):
            warnings.append("%s：%s，答案「%s」未写入"
                            % (label, _choice_problem(document, keys), incoming))
        elif old_keys and sorted(old_keys) != sorted(keys):
            if replace_answer:
                final = "".join(keys)
                document["answer"] = {"kind": "choice", "choice_keys": keys,
                                      "final": final}
                warnings.append("%s：旧答案可疑，已用答案区「%s」替换"
                                % (label, final))
            else:
                warnings.append("%s：答案「%s」与已有「%s」不一致，保留已有"
                                % (label, "".join(keys), "".join(old_keys)))
        elif not old_keys:
            final = "".join(keys)
            document["answer"] = {"kind": "choice", "choice_keys": keys, "final": final}
            warnings.append("%s：题目缺选项，答案「%s」已按速查表记录，待选项修复后再校验"
                            % (label, final))
    elif incoming and (document.get("type") == "fill_blank"
                       or (entry.kind == "fill" and entry.from_section)):
        # 本来就填空，或答案卷「三、填空题」分节明确判定为填空，才改判；
        # 速查表里「4、x」这类没有分节信息的 fill 不能把解答题改判成填空题
        # （B-001 契约回归）。
        if entry.kind == "fill" and not options:
            document["type"] = "fill_blank"
        cleaned = question_text.clean_recognized_text(
            str(document.get("stem") or ""), "fill_blank", label)
        document["stem"] = cleaned["text"]
        warnings.extend(cleaned["warnings"])
        if question_parser.count_blanks(document["stem"]) == 0:
            warnings.append("%s：已判为填空题，但题干里没有可识别的空位，请人工补答题位"
                            % label)
        if old_final and old_final != incoming:
            if replace_answer:
                document["answer"] = {"kind": "text", "content": incoming,
                                      "final": incoming}
                warnings.append("%s：旧答案可疑，已用答案区「%s」替换"
                                % (label, incoming))
            else:
                warnings.append("%s：答案「%s」与已有「%s」不一致，保留已有"
                                % (label, incoming, old_final))
        elif not old_final:
            document["answer"] = {"kind": "text", "content": incoming,
                                  "final": incoming}
    elif incoming and (entry.kind in ("solution", "proof")
                       and str(document.get("type") or "") in ("solution", "proof")):
        # 详细解析卷的解答题：短答案记为 text 答案，整段过程并入解析；
        # 速查表误判成 fill 的记录不走这里，宁可留空也不改题型。
        old_solution = str(document.get("solution") or "").strip()
        if old_final and old_final != incoming:
            if replace_answer:
                document["answer"] = {"kind": "text", "content": incoming,
                                      "final": incoming}
                warnings.append("%s：旧答案可疑，已用答案区「%s」替换"
                                % (label, incoming))
            else:
                warnings.append("%s：答案「%s」与已有「%s」不一致，保留已有"
                                % (label, incoming, old_final))
        elif not old_final:
            # 解析器已把【答案】与【解析】分开：长且没有解析正文的才是整段过程；
            # 带「(1)(2)」的短答案按 text 答案落，别整段塞进解析。
            if (len(incoming) >= 150 and not raw_solution and not old_solution
                    and not getattr(entry, "answer_only", False)):
                solution_fields.replace_primary(document, incoming)
            else:
                document["answer"] = {"kind": "text", "content": incoming,
                                      "final": incoming}
    elif incoming and entry.kind == "fill":
        warnings.append("%s：答案区「%s」是填空答案，但本题是%s，未回填"
                        % (label, incoming, _type_label(document)))
    old_bad = bool(existing and existing_gate and not existing_gate.ok)
    derived_bad = False
    if existing and _answer_from(document) == "solution":
        solution_text = str(document.get("solution") or "").strip()
        derived_bad = bool(solution_text and not answer_quality.check_solution(
            solution_text, document, entry.no).ok)
    if (replace_suspicious and (old_bad or derived_bad)
            and incoming_gate is not None and not incoming_gate.ok):
        # 旧答案是上次回填留下的碎片、本次答案区也过不了门禁：两边都不可信，
        # 宁可按「可疑」清空留待重识别，也不再让碎片挂在答案位上。
        # 旧答案若是从「可疑解析」里抽出来的（answer_from=solution），同样不算数。
        current = document.get("answer")
        if current is existing or _existing_final(current) == old_final:
            document.pop("answer", None)
            _clear_answer_source(document)
            reason = ("、".join(existing_gate.reasons) if old_bad
                      else "原答案从可疑解析中抽取")
            warnings.append("%s：旧答案可疑（%s），本次答案区也未通过门禁"
                            "（%s），已清空留待重识别"
                            % (label, reason, "、".join(incoming_gate.reasons)))
    if raw_solution:
        old_solution = str(document.get("solution") or "").strip()
        polished = question_text.clean_recognized_text(raw_solution, "", "解析")
        warnings.extend(polished["warnings"])
        new_solution = question_parser.normalize_latex(polished["text"]).strip()
        solution_gate = (answer_quality.check_solution(new_solution, document, entry.no)
                         if new_solution else None)
        gate["solution"] = solution_gate
        if solution_gate is not None and not solution_gate.ok:
            warnings.append("%s：解析可疑（%s），未回填"
                            % (label, "、".join(solution_gate.reasons)))
            new_solution = ""
        elif solution_gate is not None and solution_gate.fixed:
            warnings.append("%s：解析已按题干规则修复（%s）"
                            % (label, "、".join(solution_gate.fixed[:4])))
        if solution_gate is not None and solution_gate.ok:
            new_solution = solution_gate.text
        if not new_solution:
            notation.normalize_document_parens(document)
            _finalize_units(document)
            return gate
        existing_solution_gate = (
            answer_quality.check_solution(old_solution, document, entry.no)
            if old_solution else None)
        replace_solution = bool(replace_suspicious and old_solution
                                and existing_solution_gate
                                and not existing_solution_gate.ok)
        if old_solution and old_solution != new_solution:
            if replace_solution:
                solution_fields.replace_primary(document, new_solution)
                warnings.append("%s：旧解析可疑，已用答案卷解析替换" % label)
            else:
                warnings.append("%s：解析与已有内容不一致，保留已有" % label)
        elif not old_solution:
            solution_fields.replace_primary(document, new_solution)
    # OCR/AI 原文里明确分了「解法一/解法二」：先拆成多解，再走同一套包装。
    solution_split.apply_split(document)
    # 解析回填与题干同一套包装口径：裸坐标、区间、集合关系式与 1～2 个大写变量
    # 补 $...$；已有的公式段与 LaTeX 命令原样保留。
    math_wrap.apply_document(document)
    # 写回答案/解析的最后一道收口：括号归一（小问标记与数学语境半角）。
    notation.normalize_document_parens(document)
    _finalize_units(document)
    return gate


def _finalize_units(document: dict[str, Any]) -> None:
    """整卷回填路径的数值＋单位归一（与文字直取路径同一道闸，原地写回）。"""
    normalized = unit_norm.normalize_question(document)
    if normalized is not document:
        document.clear()
        document.update(normalized)


def _write_choice(document: dict[str, Any], keys: list[str]) -> None:
    if len(keys) >= 2:
        document["type"] = "multiple_choice"
    elif document.get("type") not in _CHOICE_TYPES:
        document["type"] = "single_choice"
    document["answer"] = {"kind": "choice", "choice_keys": keys,
                          "final": "".join(keys)}
