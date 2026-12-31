"""题面/答案解析与整卷 PDF 文本层（页文本/源段）的对齐证据。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/parsing_pipeline.py`` 的 ``_overlap_score`` /
``find_source_page_by_overlap`` 与 ``parsing_structures.py`` 的
``split_source_by_question_no`` / ``_match_source_segment``。参考项目没有独立的
``pdf_transcript_alignment`` 模块，本模块把这两处同源判据收敛为统一证据适配层，
供 MinerU 整卷、云端 AI OCR 与纯文本整卷三条链路共用，取代各自手写的页/源段匹配。
改动范围：输入输出改为纯 dict（题号/来源页/源段是否命中），不依赖参考项目全局状态。
"""

from __future__ import annotations

from typing import Any

from . import parsing_structures as ps
from .parsing_pipeline import _overlap_score, find_source_page_by_overlap

__all__ = ["align_questions", "align_one", "source_page_overlap"]


def _question_text(question: dict[str, Any]) -> str:
    parts = [str(question.get("content") or question.get("stem") or "")]
    parts.append(str(question.get("answer_markdown") or ""))
    return "\n".join(part for part in parts if part)


def _page_text_list(page_texts: Any) -> list[str]:
    """``[(页码, 文本)]`` / ``[文本]`` / 字符串列表统一成按页序的文本数组。"""
    if not page_texts:
        return []
    rows: list[tuple[int, str]] = []
    for index, item in enumerate(page_texts):
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            try:
                page_no = int(item[0])
            except (TypeError, ValueError):
                page_no = index + 1
            rows.append((page_no, str(item[1] or "")))
        else:
            rows.append((index + 1, str(item or "")))
    rows.sort(key=lambda row: row[0])
    return [text for _page, text in rows]


def source_page_overlap(content: str, page_texts: Any) -> tuple[int, int]:
    """返回 ``(1 起页码, 最高重合分)``；无页文本或零重合返回 ``(0, 0)``。"""
    texts = _page_text_list(page_texts)
    if not texts:
        return 0, 0
    index = find_source_page_by_overlap(content, texts)
    if index < 0:
        return 0, 0
    return index + 1, _overlap_score(content, texts[index])


def align_one(question: dict[str, Any], *, segments: dict[str, str],
              page_texts: list[str]) -> dict[str, Any]:
    text = _question_text(question)
    paper = str(question.get("paper_question_no") or "").strip()
    source_page, score = source_page_overlap(text, page_texts)
    segment = segments.get(paper, "") if paper else ""
    if not segment and segments:
        # 参考 ``_match_source_segment`` 的兜底：题号缺失时按正文片段/图片命中。
        probe = (text or "").strip()
        if probe:
            candidate = ps._match_source_segment(
                {"paper_question_no": paper, "content": probe}, 0, segments)
            segment = candidate or ""
    return {
        "question_no": paper,
        "source_page": source_page,
        "overlap_score": score,
        "source_segment_found": bool(segment),
        "source_segment_chars": len(segment),
    }


def align_questions(questions: list[dict[str, Any]], *,
                    page_texts: Any = None,
                    source_text: str = "") -> dict[str, Any]:
    """整卷题目 → 对齐证据汇总（route 可直接落 ``transcript_alignment``）。"""
    texts = _page_text_list(page_texts)
    segments = ps.split_source_by_question_no(source_text or "")
    items: dict[str, dict[str, Any]] = {}
    aligned = segmented = 0
    for index, question in enumerate(questions or []):
        if not isinstance(question, dict):
            continue
        row = align_one(question, segments=segments, page_texts=texts)
        key = row["question_no"] or str(index + 1)
        items[key] = row
        aligned += 1 if row["source_page"] > 0 else 0
        segmented += 1 if row["source_segment_found"] else 0
    return {
        "kind": "pdf_transcript_alignment",
        "pages": len(texts),
        "source_segments": len(segments),
        "total": len(items),
        "aligned_to_page": aligned,
        "matched_segment": segmented,
        "items": items,
    }
