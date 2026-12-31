"""整卷复核计划：把题面/答案解析/配图/对齐证据收敛成逐题待复核清单。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/parsing_pipeline.py`` 的复核告警字段（``review`` /
``_image_review`` / ``_fidelity_review``）与 ``output_fidelity`` 自检口径。
参考项目没有独立的 ``pdf_review_plan`` 模块，本模块把散落的复核信号收敛为统一的
``route["review_plan"]``；MinerU 整卷、云端 AI OCR、纯文本整卷三条链路同一口径。
"""

from __future__ import annotations

from typing import Any

from . import pdf_table_evidence, pdf_transcript_alignment

__all__ = ["build_review_plan"]


def _question_no(question: dict[str, Any], index: int) -> str:
    for key in ("paper_question_no", "question_no"):
        value = str(question.get(key) or "").strip()
        if value:
            return value
    source = question.get("source") if isinstance(question.get("source"), dict) else {}
    value = str(source.get("question_no") or "").strip()
    if value:
        return value
    number = question.get("number")
    if number not in (None, "", 0):
        return str(number)
    return str(index + 1)


def _reasons_of(question: dict[str, Any]) -> tuple[list[str], list[str]]:
    """收集单题复核理由与涉及字段（不调模型、只读）。"""
    reasons: list[str] = []
    fields: list[str] = []
    review = str(question.get("review") or "").strip()
    if review:
        reasons.extend(line.strip() for line in review.split("\n") if line.strip())
        fields.append("stem")
    for key, label in (("_image_review", "配图"), ("_fidelity_review", "保真自检")):
        values = question.get(key) or []
        if values:
            reasons.append("%s：%s" % (label, "、".join(str(item) for item in values)))
            fields.append("images" if key == "_image_review" else "content")
    risks = question.get("risks") or []
    if risks:
        reasons.extend(str(item) for item in risks if str(item).strip())
        fields.append("stem")
    if question.get("_answer_sanitized"):
        reasons.append("AI 返回未标原卷来源的答案，已清空")
        fields.append("answer")
    fidelity = question.get("_fidelity_review") or []
    if fidelity:
        fields.append("answer")
    document = question if "stem" in question or "type" in question else None
    if document is not None:
        stem = str(document.get("stem") or "")
        if stem and not stem.strip():
            reasons.append("题干为空")
            fields.append("stem")
        if document.get("source_page") is None:
            evidence = (document.get("extensions") or {}).get("org.jiuzhang.editor")
            if isinstance(evidence, dict) and isinstance(evidence.get("source_evidence"), dict):
                source_page = evidence["source_evidence"].get("source_page")
                if source_page:
                    document = dict(document, source_page=source_page)
    return list(dict.fromkeys(reasons)), list(dict.fromkeys(fields))


def build_review_plan(questions: list[dict[str, Any]], *,
                      page_texts: Any = None, source_text: str = "",
                      route: dict[str, Any] | None = None) -> dict[str, Any]:
    """整卷题目 → ``review_plan``（逐题理由/字段/页号 + 汇总）。"""
    rows = [q for q in (questions or []) if isinstance(q, dict)]
    alignment = (route or {}).get("transcript_alignment") if isinstance(route, dict) else None
    if not isinstance(alignment, dict) or "items" not in alignment:
        alignment = pdf_transcript_alignment.align_questions(
            rows, page_texts=page_texts, source_text=source_text)
    align_items = alignment.get("items") or {}
    table = (route or {}).get("table_evidence") if isinstance(route, dict) else None
    if not isinstance(table, dict) or "count" not in table:
        table = pdf_table_evidence.collect_table_evidence(source_text)
    items: list[dict[str, Any]] = []
    for index, question in enumerate(rows):
        no = _question_no(question, index)
        reasons, fields = _reasons_of(question)
        evidence = align_items.get(no) or {}
        page = (question.get("source_page") or question.get("page_no")
                or evidence.get("source_page") or 0)
        if reasons:
            items.append({
                "question_no": no, "page_no": int(page or 0),
                "severity": "warn", "fields": fields, "reasons": reasons,
            })
    # 答案解析区/表格证据本身不阻塞，但保留汇总供复核台诊断。
    summary = {
        "total": len(rows), "needs_review": len(items),
        "clean": max(0, len(rows) - len(items)),
        "tables": int(table.get("count") or 0),
        "aligned_pages": int(alignment.get("aligned_to_page") or 0),
        "matched_segments": int(alignment.get("matched_segment") or 0),
    }
    return {
        "kind": "pdf_review_plan",
        "summary": summary,
        "items": items,
        "transcript_alignment": alignment,
        "table_evidence": table,
    }
