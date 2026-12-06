"""把答案区的一条记录补进题目文档：**只填空**，已有内容一律不覆盖。

答案区解析在 ``solutions``；这里只做「答案 → 契约文档」的落地，除 ``re`` 与
底座清洗工具外不碰 IO、不联网。题型缺失时按速查表 letters 兜底记录，绝不猜。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk.content import question_parser, question_text

from . import solutions

__all__ = ["apply_entry", "match_choice_keys"]

_CHOICE_TYPES = ("single_choice", "multiple_choice")
_TYPE_LABELS = {"solution": "解答题", "proof": "证明题", "fill_blank": "填空题"}


def _type_label(document: dict[str, Any]) -> str:
    kind = str(document.get("type") or "")
    return _TYPE_LABELS.get(kind, kind or "未知题型")


def match_choice_keys(answer_text: str, options: list[dict[str, str]]) -> list[str]:
    """把答案文字对上选项字母：对不上就返回空（**绝不猜**）。"""
    text = str(answer_text or "").strip()
    if not text:
        return []
    upper = text.upper()
    letters = re.findall(r"[A-H]", upper)
    residue = re.sub(r"[A-H\s,，、;；]", "", upper)
    if letters and not residue:
        keys = [item for item in letters if item in {option["key"] for option in options}]
        return list(dict.fromkeys(keys))
    for option in options:
        if option["content"].strip() == text:
            return [option["key"]]
    return []


def _pure_letters(answer_text: str) -> list[str]:
    """纯字母答案（可夹分隔符）→ 去重字母；否则空。用于缺选项时先记答案。"""
    upper = str(answer_text or "").strip().upper()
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


def apply_entry(document: dict[str, Any], entry: solutions.AnswerEntry,
                warnings: list[str]) -> None:
    """把答案区的一条记录原地补进题目文档：**只填空**，已有内容一律不覆盖。

    有选项按选项字母回填，≥2 个字母判多选；缺选项时只有选择题记 choice 答案、
    不改题型也不造选项，解答/填空/证明题则答案留空只给警示（硬落 choice 会被
    契约整题拒收）；填空题写 text 答案；解答题不写答案。解析只在题目原本
    没有解析时补，清洗走与单题识别同一套 ``clean_recognized_text``。
    """
    label = "第 %d 题" % entry.no
    incoming = str(entry.answer or "").strip()
    options = document.get("options") or []
    existing = document.get("answer")
    if incoming and options:
        keys = match_choice_keys(incoming, options)
        old_keys = _existing_keys(existing)
        if keys:
            if old_keys and sorted(old_keys) != sorted(keys):
                warnings.append("%s：答案「%s」与已有「%s」不一致，保留已有"
                                % (label, "".join(keys), "".join(old_keys)))
            elif not old_keys:
                if len(keys) >= 2:
                    document["type"] = "multiple_choice"
                elif document.get("type") not in ("single_choice", "multiple_choice"):
                    document["type"] = "single_choice"
                document["answer"] = {"kind": "choice", "choice_keys": keys,
                                      "final": "".join(keys)}
        elif old_keys or _existing_final(existing):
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
            if old_keys or _existing_final(existing):
                warnings.append("%s：答案区「%s」是选项字母，但本题是%s且没有选项，"
                                "保留已有答案，未按选项回填"
                                % (label, "".join(keys), _type_label(document)))
            else:
                warnings.append("%s：答案区「%s」是选项字母，但本题是%s且没有选项，"
                                "答案留空；补上选项后才会按选择答案回填"
                                % (label, "".join(keys), _type_label(document)))
        elif old_keys or _existing_final(existing):
            warnings.append("%s：答案「%s」与已有「%s」不一致，保留已有"
                            % (label, "".join(keys), _existing_final(existing)))
        else:
            final = "".join(keys)
            document["answer"] = {"kind": "choice", "choice_keys": keys, "final": final}
            warnings.append("%s：题目缺选项，答案「%s」已按速查表记录，待选项修复后再校验"
                            % (label, final))
    elif incoming and (entry.kind == "fill" or document.get("type") == "fill_blank"):
        if entry.kind == "fill" and not options:
            document["type"] = "fill_blank"
        # 题型可能刚被答案区从 solution 改成 fill_blank：题干必须重洗作答位，
        # 否则会出现「填空题却没有 \fillin」的文档。
        cleaned = question_text.clean_recognized_text(
            str(document.get("stem") or ""), "fill_blank", label)
        document["stem"] = cleaned["text"]
        warnings.extend(cleaned["warnings"])
        if question_parser.count_blanks(document["stem"]) == 0:
            warnings.append("%s：已判为填空题，但题干里没有可识别的空位，请人工补答题位"
                            % label)
        old_final = _existing_final(existing)
        if old_final and old_final != incoming:
            warnings.append("%s：答案「%s」与已有「%s」不一致，保留已有"
                            % (label, incoming, old_final))
        elif not old_final:
            document["answer"] = {"kind": "text", "content": incoming,
                                  "final": incoming}
    if entry.solution:
        old_solution = str(document.get("solution") or "").strip()
        polished = question_text.clean_recognized_text(entry.solution, "", "解析")
        warnings.extend(polished["warnings"])
        new_solution = question_parser.normalize_latex(polished["text"]).strip()
        if not new_solution:
            return
        if old_solution and old_solution != new_solution:
            warnings.append("%s：解析与已有内容不一致，保留已有" % label)
        elif not old_solution:
            document["solution"] = new_solution
