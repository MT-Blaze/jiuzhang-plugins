"""答案/解析字段统一后处理层（MinerU 整卷与云端 AI OCR 共用）。

把「合并 answer_markdown」的参考口径收敛到一处：
1. 结构化 answer/solution 合并成一个带【答案】/【解析】板块的 answer_markdown；
2. 板块拆段与空壳【答案】清理（参考 ``parsing_pipeline._normalize_answer_markdown``）；
3. ``output_fidelity.check_split_output_fidelity`` 结构/数量保真自检；
4. ``fraction_style.normalize_fraction_style`` 分式口径（主级次 \\dfrac、上标 \\frac）；
5. 最终答案解析拆分 ``split_answer_fields``（多行小问答案 / 重复【答案】标签）。

参考项目 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/parsing_pipeline.py`` 的板块归一与 ``routes_paper.py`` 的答案拆分；
九章适配改动：把原先散在 ``parsing_pipeline`` 与 ``whole_parse`` 的规则抽成共享纯函数，
云端 AI OCR 结构化记录也走同一层，避免两条链路答案清洗/分式/保真口径漂移。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk.content import fraction_style
from jzo_plugin_sdk.content.latex_preflight import math_region_flags

from . import output_fidelity, parsing_structures

_EMPTY_ANSWER_SHELL_RE = re.compile(
    r"【答案】[ \t　]*[：:。.、]?[ \t　*]*(?:\r?\n+[ \t　*]*)+"
    r"(?=(?:\*\*)?【答案】)"
)
_SECTION_OPEN_RE = re.compile(r"[ \t]*【")
_ANSWER_HEAD_RE = re.compile(r"【\s*(?:参考答案|答案)\s*】[ \t]*[：:]?[ \t]*")
_SOLUTION_HEAD_RE = re.compile(
    r"【\s*(?:解析|详解|分析|解答|点睛|点评)\s*】[ \t]*[：:]?[ \t]*")
_ANSWER_LABEL_RE = re.compile(r"【\s*(?:参考答案|答案)\s*】[ \t]*[：:]?[ \t]*")
_CHOICE_TYPES = ("single_choice", "multiple_choice")


def separate_section_heads(text: str) -> str:
    """把每个【…】板块拆到独立段落；数学区内的【】不动。"""
    if not isinstance(text, str) or not text:
        return text
    flags = math_region_flags(text)
    parts: list[str] = []
    cursor = 0
    for match in _SECTION_OPEN_RE.finditer(text):
        bracket = match.end() - 1
        if bracket < len(flags) and flags[bracket]:
            continue
        parts.extend((text[cursor:match.start()], "\n\n【"))
        cursor = match.end()
    parts.append(text[cursor:])
    return "".join(parts)


def normalize_answer_markdown(text: Any) -> str:
    """合并 answer_markdown 的板块格式归一：拆块 + 空壳【答案】清理 + 压空行。"""
    if not isinstance(text, str) or not text.strip():
        return str(text or "").strip() if isinstance(text, str) else ""
    answer = separate_section_heads(text)
    answer = re.sub(r"\n{3,}", "\n\n", answer).strip()
    while True:
        collapsed = _EMPTY_ANSWER_SHELL_RE.sub("", answer)
        if collapsed == answer:
            break
        answer = collapsed.strip()
    return answer


def finalize_answer_markdown(text: Any) -> str:
    """板块归一 + 参考分式口径（显式 \\tfrac / 指数内 \\frac 保持不动）。"""
    value = normalize_answer_markdown(text)
    if not value:
        return value
    return fraction_style.normalize_fraction_style(value)


def compose_answer_markdown(answer: Any, solution: Any) -> str:
    """结构化 answer / solution → 合并 answer_markdown（保留原卷板块标记）。"""
    answer_text = str(answer or "").strip()
    solution_text = str(solution or "").strip()
    parts: list[str] = []
    if answer_text:
        if _ANSWER_HEAD_RE.match(answer_text):
            parts.append(answer_text)
        else:
            parts.append("【答案】" + answer_text)
    if solution_text:
        if _SOLUTION_HEAD_RE.match(solution_text):
            parts.append(solution_text)
        else:
            parts.append("【解析】" + solution_text)
    return "\n\n".join(parts)


def split_answer_fields(answer_markdown: Any, q_type: str) -> tuple[str, str]:
    """合并 answer_markdown → (答案, 解析)；多行小问答案与重复【答案】标签完整保留。"""
    text = str(answer_markdown or "").replace("[EXTRACTED_ORIGINAL]", "").strip()
    if not text:
        return "", ""
    answer_match = _ANSWER_HEAD_RE.search(text)
    solution_match = _SOLUTION_HEAD_RE.search(text)
    if answer_match:
        end = (solution_match.start()
               if solution_match and solution_match.start() >= answer_match.end()
               else len(text))
        raw_answer = text[answer_match.end():end]
        answer = _ANSWER_LABEL_RE.sub("\n", raw_answer)
        answer = re.sub(r"[ \t]*\n[ \t]*", "\n", answer).strip()
        answer = re.sub(r"\n{3,}", "\n\n", answer)
        solution = (text[solution_match.end():].strip()
                    if solution_match and solution_match.start() >= answer_match.end()
                    else "")
    elif solution_match:
        answer = ""
        solution = text[solution_match.end():].strip()
    else:
        answer = text.split("\n", 1)[0].strip()
        solution = ""
    if q_type in _CHOICE_TYPES:
        letters = parsing_structures.answer_letters_from_markdown(text)
        if letters:
            answer = letters
    return answer, solution


def apply_answer_layer(questions: list[dict[str, Any]], source_text: str = "",
                       *, normalize_content: bool = False
                       ) -> dict[str, Any]:
    """对一组带 content/answer_markdown 的题目跑完整答案层（就地写回）。

    - 保真对账用**归一前**的原始内容，口径与参考 ``post_process`` 一致；
    - ``normalize_content=False`` 时只改写 answer_markdown（云端结构化记录的题干/选项
      由 whole_anchor 单独接管，不在这里重写）；
    - 返回 fidelity 汇总报告，每题 ``_fidelity_review`` 标记落在 question 上。
    """
    raw_questions = [
        {"content": str(q.get("content") or ""),
         "answer_markdown": str(q.get("answer_markdown") or "")}
        for q in questions if isinstance(q, dict)
    ]
    targets = [q for q in questions if isinstance(q, dict)]
    for q in targets:
        q["answer_markdown"] = normalize_answer_markdown(q.get("answer_markdown"))
    report = output_fidelity.check_split_output_fidelity(raw_questions, source_text)
    for q, raw in zip(targets, raw_questions):
        if raw.get("_fidelity_review"):
            q["_fidelity_review"] = list(raw["_fidelity_review"])
    for q in targets:
        fields = ("content", "answer_markdown") if normalize_content else ("answer_markdown",)
        for field in fields:
            if isinstance(q.get(field), str) and q.get(field):
                q[field] = fraction_style.normalize_fraction_style(q[field])
    return report


__all__ = [
    "apply_answer_layer",
    "compose_answer_markdown",
    "finalize_answer_markdown",
    "normalize_answer_markdown",
    "separate_section_heads",
    "split_answer_fields",
]
