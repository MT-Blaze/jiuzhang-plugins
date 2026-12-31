"""视觉结构化记录 → 九章题目文档契约（不改分块提取、只做契约映射）。

把 ``vision_pages`` 合并后的记录（stem/options/answer/solution/paper_question_no）
映射成 ``pending/service.py::_prepare_document`` 与 ``questions/store.py`` 可接收的文档：
选项走既有的 ``whole_anchor.document_of_with_images``（保留 bbox 图引用位置），
答案解析统一交给 ``intake.text.apply_entry``（题型/答案键校验与既有回填同口径）。
"""
from __future__ import annotations

from typing import Any

from . import whole_anchor

_TYPE_KIND = {
    "single_choice": "single_choice",
    "multiple_choice": "multiple_choice",
    "fill_blank": "fill_blank",
    "solution": "solution",
    "proof": "proof",
}
_CHOICE_TYPES = ("single_choice", "multiple_choice")


def render_block(record: dict[str, Any]) -> str:
    """结构化记录 → 既有整卷块 Markdown（题干 + 选项行），供 whole_anchor 解析。"""
    lines = [str(record.get("stem") or "").strip()]
    kind = str(record.get("type") or "")
    if kind in _CHOICE_TYPES:
        for option in record.get("options") or []:
            if isinstance(option, dict):
                key = str(option.get("key") or "").strip()
                content = str(option.get("content") or "").strip()
                if key and content:
                    lines.append("%s. %s" % (key, content))
    return "\n".join(line for line in lines if line).strip()


def answer_markdown_of(record: dict[str, Any]) -> str:
    """结构化记录 → 合并 answer_markdown（未归一；供统一答案层后处理）。"""
    from ..reference import answer_layer
    return answer_layer.compose_answer_markdown(
        record.get("answer"), record.get("solution"))


def entry_of(record: dict[str, Any]) -> Any:
    """结构化记录 → ``solutions.AnswerEntry``（答案解析走统一拆分层 + answer_apply）。"""
    from ..intake import solutions
    from ..reference import answer_layer
    merged = record.get("answer_markdown")
    if not isinstance(merged, str) or not merged.strip():
        merged = answer_layer.finalize_answer_markdown(answer_markdown_of(record))
    kind = str(record.get("type") or "solution")
    answer, solution = answer_layer.split_answer_fields(merged, kind)
    if not answer and not solution:
        return None
    if kind in _CHOICE_TYPES:
        entry_kind = "choice"
    elif kind == "fill_blank":
        entry_kind = "fill"
    elif kind == "proof":
        entry_kind = "proof"
    else:
        entry_kind = "solution"
    return solutions.AnswerEntry(
        int(record.get("number") or 0), answer, solution, entry_kind, True)


def build_document(record: dict[str, Any], number: int, source_page: int | None = None
                   ) -> tuple[dict[str, Any], dict[str, list[str]], dict[int, str], Any]:
    """一条合并后的视觉记录 → (契约基础文档, 选项图位置, 题干图位置, 答案条目)。"""
    kind = _TYPE_KIND.get(str(record.get("type") or ""), "solution")
    block = render_block(record)
    document, option_refs, stem_refs = whole_anchor.document_of_with_images(
        block, int(number or 0), kind, include_stem=True)
    document["type"] = kind
    paper = str(record.get("paper_question_no") or "").strip()
    if paper:
        document["source"] = {"question_no": paper}
    else:
        source = dict(document.get("source") or {})
        source.pop("question_no", None)
        if source:
            document["source"] = source
        else:
            document.pop("source", None)
    difficulty = str(record.get("difficulty") or "").strip().upper()
    if difficulty in ("L1", "L2", "L3", "L4", "L5"):
        document["difficulty"] = difficulty
    extensions: dict[str, Any] = document.setdefault("extensions", {})
    editor = extensions.setdefault("org.jiuzhang.editor", {})
    if isinstance(editor, dict):
        if isinstance(source_page, int) and source_page > 0:
            editor["source_evidence"] = {"source_page": int(source_page)}
        if record.get("risks"):
            editor["vision_risks"] = [str(item) for item in record["risks"]]
    return document, option_refs, stem_refs, entry_of(record)


__all__ = ["answer_markdown_of", "build_document", "entry_of", "render_block"]
