"""MinerU 整卷 Markdown 一次送模型拆题 + 后处理 + 契约映射。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考：``routes_paper.py::run_mineru_pdf_parsing_task`` / ``parse_pdf_with_fast_path`` 的
整卷老路与 ``parsing_pipeline.py::parse_paper_text_internal``：整卷 Markdown 一次送
文本模型（temperature=0.2、response_format=json_object、max_tokens=65536、关闭思考），
system prompt 复用 ``prompts.py::build_pdf_parse_system_prompt``，结果走移植的
``post_process_pdf_parsed_questions`` 后处理。适配：改用九章 AI 配置中心座位、
``OpenAICompatibleProvider`` 与 ``pending`` 待审池资产映射，不引入参考的数据库/任务系统。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ...ai.platform import center as ai_center
from ...ai.platform.client import OpenAICompatibleProvider
from ..intake import solutions as intake_solutions
from ..reference import (answer_layer, content_locks, parsing_pipeline, parsing_structures,
                         pdf_prompts, pdf_review_plan, pdf_table_evidence,
                         pdf_transcript_alignment)
from . import whole_anchor
from .ai_backfill_common import catalog_data, record_usage, summarize_usage

STEP = "整卷解析·AI"
MAX_OUTPUT_TOKENS = 65536
TEMPERATURE = 0.2
REQUEST_TIMEOUT = 600
_ANSWER_TYPE_MAP = {
    "single_choice": "single_choice",
    "multi_choice": "multiple_choice",
    "multiple_choice": "multiple_choice",
    "fill_in_blank": "fill_blank",
    "fill_blank": "fill_blank",
    "detailed_answer": "solution",
    "solution": "solution",
    "proof": "proof",
}
_CHOICE_TYPES = ("single_choice", "multiple_choice")
_ANSWER_HEAD_RE = re.compile(r"【\s*(?:参考答案|答案)\s*】[ \t]*[：:]?[ \t]*")
_SOLUTION_HEAD_RE = re.compile(r"【\s*(?:解析|详解|分析|解答|点睛|点评)\s*】[ \t]*[：:]?[ \t]*")
_NUMBER_RE = re.compile(r"\d{1,3}")
_ANSWER_LABEL_RE = re.compile(r"【\s*(?:参考答案|答案)\s*】[ \t]*[：:]?[ \t]*")


def _resolve_binding() -> Any | None:
    """整卷解析座位：优先「解题」，其次元数据/OCR 座位；都没有返回 None。"""
    for task in ("solve", "meta", "ocr"):
        try:
            binding = ai_center.resolve_task(task)
        except Exception:  # noqa: BLE001 - 配置损坏不能打断识别
            continue
        if getattr(binding, "is_configured", False):
            return binding
    return None


async def _call_model(binding: Any, system: str, user: str, *,
                      timeout: int = REQUEST_TIMEOUT) -> dict[str, Any]:
    """整卷一次调用：temperature 0.2 / json_object / 大 max_tokens / 关闭思考。"""
    client = OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=timeout, label=binding.name)
    return await client.chat_completion(
        system_prompt=system, user_message=user, temperature=TEMPERATURE,
        max_tokens=MAX_OUTPUT_TOKENS, response_format={"type": "json_object"},
        disable_thinking=True, task="backfill", spot="整卷拆题",
        reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""),
    )


def parse_questions_json(content: Any) -> tuple[list[dict[str, Any]], str]:
    text = str(content or "").strip()
    if text.startswith("```"):
        match = re.search(r"^```(?:json)?\s*([\s\S]*?)```\s*$", text, re.I)
        if match:
            text = match.group(1).strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    start, end = text.find("["), text.rfind("]")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except Exception:  # noqa: BLE001 - 继续尝试下一个候选
            continue
        if isinstance(data, dict):
            for key in ("questions", "data"):
                rows = data.get(key)
                if isinstance(rows, list):
                    return [row for row in rows if isinstance(row, dict)], ""
            for value in data.values():
                if isinstance(value, list):
                    return [row for row in value if isinstance(row, dict)], ""
            return ([data], "") if data else ([], "JSON 中没有任何题目")
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)], ""
    return [], "JSON 解析失败"


def _normalize_question(raw: dict[str, Any]) -> dict[str, Any]:
    q = dict(raw)
    q["content"] = str(q.get("content") or q.get("stem") or "").strip()
    q["answer_markdown"] = str(q.get("answer_markdown") or q.get("analysis")
                               or q.get("solution") or "").strip()
    q["question_type"] = str(q.get("question_type") or q.get("type") or "").strip()
    q["paper_question_no"] = str(q.get("paper_question_no") or q.get("question_no")
                                 or "").strip()
    q["source"] = str(q.get("source") or "") if q.get("source") is not None else ""
    refs = q.get("referenced_images")
    q["referenced_images"] = [str(item) for item in refs] if isinstance(refs, list) else []
    paths = q.get("image_paths")
    q["image_paths"] = [str(item) for item in paths] if isinstance(paths, list) else []
    return q


def _source_has_answers(markdown: str) -> bool:
    text = markdown or ""
    return bool(re.search(r"参考答案|答案\s*[：:]|【答案】|答案与解析|数学答案", text))


def _question_no(question: dict[str, Any]) -> tuple[int, str]:
    paper = str(question.get("paper_question_no") or "").strip()
    match = _NUMBER_RE.search(paper)
    return (int(match.group()) if match else 0), paper


def _collect_review(questions: list[dict[str, Any]]) -> list[str]:
    notes: list[str] = []
    for index, q in enumerate(questions, start=1):
        label = "第 %s 题" % (str(q.get("paper_question_no") or "").strip() or index)
        review = str(q.get("review") or "").strip()
        if review:
            notes.extend("%s：%s" % (label, line.strip())
                         for line in review.split("\n") if line.strip())
        if q.get("_answer_sanitized"):
            notes.append("%s：AI 返回了未标注原卷来源的答案，已按纪律清空" % label)
        reasons = q.get("_image_review") or []
        if reasons:
            notes.append("%s：配图建议人工核对（%s）"
                         % (label, "、".join(str(item) for item in reasons)))
        fidelity = q.get("_fidelity_review") or []
        if fidelity:
            notes.append("%s：内容自检（%s）" % (label, "；".join(str(item) for item in fidelity)))
    return notes


def _count_lock_mentions(questions: list[dict[str, Any]], locks: list) -> int:
    blob = "\n".join(str(q.get("content") or "") + "\n" + str(q.get("answer_markdown") or "")
                     for q in questions if isinstance(q, dict))
    return sum(blob.count(lock.lock_id) for lock in locks)


def _restore_locks(questions: list[dict[str, Any]], locks: list) -> dict[str, Any]:
    """恢复公式锁；缺失/重复统一抛带明细的 ContentLockIntegrityError。

    零消费（一个 id 都没用）按全部锁缺失处理，走与部分缺失相同的重试/对账
    路径；全部锁都只能靠公式原文隐式恢复时同样视为零消费，先要求按协议重试。
    """
    if not locks:
        return {
            "math_locks_created": 0, "math_locks_restored": 0,
            "math_locks_overwritten": 0, "math_locks_implicit": 0,
            "math_locks_missing": 0, "math_locks_duplicated": 0,
        }
    report = content_locks.restore_visible_math(questions, locks)
    restored = int(report.get("math_locks_restored") or 0)
    implicit = int(report.get("math_locks_implicit") or 0)
    if restored == 0 and implicit == len(locks):
        raise content_locks.ContentLockIntegrityError(
            "AI 拆题未按公式锁定协议输出任何定位标记（零消费）",
            missing=[lock.lock_id for lock in locks], duplicated=[],
        )
    return report


def _missing_lock_hint(missing: list[str]) -> str:
    """参考项目 routes_paper.py 的缺失 id 修正指令。"""
    return (
        "【上次拆解修正指令】系统校验发现上一版拆解遗漏了以下公式定位标记（缺失 id："
        + "、".join(missing[:40])
        + "）。请基于上述试卷源码重新输出完整的题目 JSON："
        "把每个遗漏的 [[对应完整 id]] 放回它所属题目的 content 或 answer_markdown 的正确语义位置，"
        "所有 `<mathbank-math>` 锁定 id 必须且只能出现一次，严禁遗漏、删除、改名或重复。"
    )


def _lock_failure_details(exc: content_locks.ContentLockIntegrityError) -> str:
    missing = list(getattr(exc, "missing", []) or [])
    duplicated = list(getattr(exc, "duplicated", []) or [])
    parts = []
    if missing:
        parts.append("缺失 %d 个" % len(missing))
    if duplicated:
        parts.append("重复 %d 个" % len(duplicated))
    return "、".join(parts) or "校验未通过"


def _reconcile_lock_fallback(
    questions: list[dict[str, Any]], locks: list, source: str,
    exc: content_locks.ContentLockIntegrityError,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """公式锁校验失败后的本地原文对账兜底：保留题目，缺漏转成复核告警。"""
    missing = list(getattr(exc, "missing", []) or [])
    duplicated = list(getattr(exc, "duplicated", []) or [])
    notes: list[str] = []
    try:
        report = content_locks.reconcile_visible_math(
            questions, locks, source, tex_comments=False)
    except Exception as reconcile_exc:  # noqa: BLE001 - 对账失败也不能打没整批题目
        note = "公式锁本地原文对账失败：%s" % str(reconcile_exc)[:200]
        notes.append(note)
        report = {"error": note}
        lock_report = {
            "math_locks_created": len(locks), "math_locks_restored": 0,
            "math_locks_overwritten": 0, "math_locks_implicit": 0,
            "math_locks_missing": len(missing),
            "math_locks_duplicated": len(duplicated),
            "reconcile": report,
        }
        return lock_report, report, notes
    lock_report = {
        "math_locks_created": int(report.get("math_locks_created") or len(locks)),
        "math_locks_restored": int(report.get("math_locks_restored") or 0),
        "math_locks_overwritten": int(report.get("math_locks_overwritten") or 0),
        "math_locks_implicit": int(report.get("math_locks_implicit") or 0),
        "math_locks_missing": int(report.get("math_locks_missing") or 0),
        "math_locks_duplicated": int(report.get("math_locks_duplicated") or 0),
        "reconcile": report,
    }
    notes.extend(str(item) for item in report.get("warnings") or [] if str(item).strip())
    for index, question in enumerate(questions, start=1):
        review = question.get("source_review")
        if not isinstance(review, dict) or not review.get("required"):
            continue
        label = str(question.get("paper_question_no") or "").strip() or index
        reasons = [str(item).strip() for item in review.get("reasons") or []
                   if str(item).strip()]
        detail = "（%s）" % "；".join(reasons) if reasons else ""
        notes.append("第 %s 题：公式锁对账后仍需对照原文核对%s" % (label, detail))
    return lock_report, report, notes


def _figure_repairs(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for q in questions:
        for rec in q.get("_figure_repair") or []:
            if isinstance(rec, dict):
                records.append(rec)
    return records


async def parse_paper_text(
    markdown: str, *, page_texts: list | None = None, layout: list | None = None,
    image_assets: dict | None = None, figure_layout: dict | None = None,
    route: dict[str, Any] | None = None, label: str = "",
    binding: Any | None = None, generate_answers: bool = False,
    catalog: dict[str, Any] | None = None, paper_title: str = "",
) -> dict[str, Any]:
    """整卷 Markdown 一次拆题 + 后处理；返回 questions / usage / warnings / errors。"""
    empty_usage = summarize_usage([])
    text = str(markdown or "").strip()
    if not text:
        return {"ok": False, "questions": [], "usage": empty_usage, "calls": 0,
                "warnings": [], "errors": ["MinerU Markdown 为空，无法整卷拆题"],
                "answer_coverage": {}, "figure_repairs": [], "mode": "ai", "chunks": 1}
    binding = binding or _resolve_binding()
    if binding is None:
        error = "「解题/元数据/视觉识别(OCR)」都没有可用模型指派，整卷 AI 拆题不可用"
        record_usage(route, empty_usage, {"mode": "ai", "chunks": 1, "calls": 0,
                                          "error": error})
        return {"ok": False, "questions": [], "usage": empty_usage, "calls": 0,
                "warnings": [], "errors": [error], "answer_coverage": {},
                "figure_repairs": [], "mode": "ai", "chunks": 1}
    data = catalog_data(catalog)
    difficulties = [row for row in (data.get("difficulties") or [])
                    if isinstance(row, dict) and (row.get("code") or row.get("value"))]
    system = pdf_prompts.build_pdf_parse_system_prompt(
        curriculum=None, generate_answers_bool=generate_answers,
        difficulties=difficulties or None)
    scope = "W" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    locked_text, math_locks = content_locks.lock_visible_math(text, scope)
    calls: list[dict[str, Any]] = []
    try:
        result = await _call_model(binding, system, locked_text)
        calls.append(result)
    except Exception as exc:  # noqa: BLE001 - 模型调用失败显性回报
        error = "整卷拆题模型调用失败：%s" % str(exc)[:300]
        usage = summarize_usage(calls)
        record_usage(route, usage, {"mode": "ai", "chunks": 1, "calls": 0,
                                    "error": error, "label": label})
        return {"ok": False, "questions": [], "usage": usage, "calls": 0,
                "warnings": [], "errors": [error], "answer_coverage": {},
                "figure_repairs": [], "mode": "ai", "chunks": 1}
    lock_attempts = 0
    lock_retried = False
    lock_report: dict[str, Any] = {}
    lock_warning = ""
    lock_zero_consumption = False
    lock_notes: list[str] = []
    reconcile_report: dict[str, Any] = {}
    questions: list[dict[str, Any]] = []
    usage = summarize_usage(calls)
    while True:
        lock_attempts += 1
        rows, parse_error = parse_questions_json(result.get("content"))
        finish = str(result.get("finish_reason") or "").strip().lower()
        usage = summarize_usage(calls)
        if parse_error:
            error = parse_error
            if finish in ("length", "max_tokens", "truncated"):
                error = "整卷拆题输出被截断（finish_reason=%s）" % finish
            record_usage(route, usage, {"mode": "ai", "chunks": 1, "calls": usage["calls"],
                                        "error": error, "label": label})
            return {"ok": False, "questions": [], "usage": usage, "calls": usage["calls"],
                    "warnings": [], "errors": [error], "answer_coverage": {},
                    "figure_repairs": [], "mode": "ai", "chunks": 1}
        questions = [_normalize_question(row) for row in rows]
        parsing_pipeline._sanitize_answers(
            questions, generate_answers, preserve_extracted_answers=False)
        try:
            lock_report = _restore_locks(questions, math_locks)
            lock_warning = ""
            break
        except content_locks.ContentLockIntegrityError as exc:
            lock_zero_consumption = bool(math_locks) and _count_lock_mentions(
                questions, math_locks) == 0
            missing = list(getattr(exc, "missing", []) or [])
            # 带缺失 id 的修正指令只重试一次；重复 id 不重试，直接走对账兜底。
            if not lock_retried and missing:
                lock_retried = True
                try:
                    result = await _call_model(
                        binding, system,
                        locked_text + "\n\n" + _missing_lock_hint(missing))
                    calls.append(result)
                    usage = summarize_usage(calls)
                    continue
                except Exception as retry_exc:  # noqa: BLE001 - 重试失败保留首轮结果
                    retry_note = "公式锁定协议重试调用失败：%s" % str(retry_exc)[:200]
                    lock_notes.append(retry_note)
                    if isinstance(route, dict):
                        route.setdefault("warnings", []).append(retry_note)
            # 重试后仍失败 / 重复 id / 重试调用异常：本地原文对账兜底，绝不返回 0 题。
            lock_report, reconcile_report, reconcile_notes = _reconcile_lock_fallback(
                questions, math_locks, text, exc)
            lock_notes.extend(reconcile_notes)
            stage = "重试 1 次后仍失败" if lock_retried else "校验失败"
            if lock_zero_consumption:
                lock_warning = (
                    "公式锁零消费兜底（%s）：模型未按公式锁定协议输出占位 id，"
                    "已按原文对账保留拆分结果（请对照原文核对公式）" % stage)
            else:
                lock_warning = (
                    "公式锁校验未通过（%s，%s），已按原文对账保留拆分结果，"
                    "请对照原文核对公式与题文"
                    % (_lock_failure_details(exc), stage))
            break
    if isinstance(lock_report, dict):
        lock_report = dict(lock_report)
        lock_report.update({
            "math_lock_model": str(getattr(binding, "model", "") or ""),
            "math_lock_attempts": lock_attempts,
            "math_lock_retried": lock_retried,
            "math_lock_zero_consumption": bool(lock_zero_consumption),
            "math_lock_reconciled": bool(reconcile_report),
        })
        created = int(lock_report.get("math_locks_created") or 0)
        restored = int(lock_report.get("math_locks_restored") or 0)
        lock_report["math_lock_compliance_rate"] = (
            round(restored / created, 4) if created else None)
        if isinstance(route, dict):
            stats = route.setdefault("stats", {})
            if isinstance(stats, dict):
                bucket = stats.setdefault("math_locks", {"by_model": {}})
                model = lock_report.get("math_lock_model") or "unknown"
                row = bucket.setdefault("by_model", {}).setdefault(model, {
                    "calls": 0, "created": 0, "restored": 0,
                    "zero_consumption": 0, "retries": 0})
                row["calls"] = int(row.get("calls") or 0) + 1
                row["created"] = int(row.get("created") or 0) + created
                row["restored"] = int(row.get("restored") or 0) + restored
                row["zero_consumption"] = int(row.get("zero_consumption") or 0) + (
                    1 if lock_zero_consumption else 0)
                row["retries"] = int(row.get("retries") or 0) + (1 if lock_retried else 0)
                row["compliance_rate"] = (
                    round(row["restored"] / row["created"], 4)
                    if row["created"] else None)
    if isinstance(route, dict) and reconcile_report:
        route["math_lock_reconcile"] = reconcile_report
    fidelity_report: dict[str, Any] = {}
    processed = parsing_pipeline.post_process_pdf_parsed_questions(
        questions, paper_title=paper_title or label, source_text=text,
        generate_answers_bool=generate_answers, figure_layout=figure_layout,
        page_texts=page_texts, layout=layout, image_assets=image_assets,
        fidelity_out=fidelity_report)
    warnings = list(_collect_review(processed))
    if lock_warning and lock_warning not in warnings:
        warnings.insert(0, lock_warning)
    for note in lock_notes:
        if note and note not in warnings:
            warnings.append(note)
    empty_answer = []
    for q in processed:
        if not str(q.get("answer_markdown") or "").strip():
            number = _question_no(q)[0]
            if number:
                empty_answer.append(number)
    with_answer = sum(1 for q in processed
                      if str(q.get("answer_markdown") or "").strip())
    with_solution = sum(1 for q in processed
                        if _SOLUTION_HEAD_RE.search(str(q.get("answer_markdown") or "")))
    coverage = {
        "source_answer_area": _source_has_answers(text),
        "expected": len(processed), "accepted": len(processed),
        "with_answer": with_answer, "with_solution": with_solution,
        "empty_answer": sorted(empty_answer),
    }
    errors: list[str] = []
    if not processed:
        errors.append("模型没有返回任何题目")
    if errors:
        record_usage(route, usage, {"mode": "ai", "chunks": 1,
                                    "calls": usage["calls"], "errors": errors,
                                    "label": label})
        return {"ok": False, "questions": [], "usage": usage,
                "calls": usage["calls"], "warnings": warnings, "errors": errors,
                "answer_coverage": coverage, "figure_repairs": [], "mode": "ai",
                "chunks": 1}
    repairs = _figure_repairs(processed)
    # 统一复核证据链：题文↔PDF 页/源段对齐、表格证据、逐题复核计划（三条链路同口径）。
    alignment = pdf_transcript_alignment.align_questions(
        processed, page_texts=page_texts, source_text=text)
    table_evidence = pdf_table_evidence.collect_table_evidence(text)
    review_route = {"transcript_alignment": alignment,
                    "table_evidence": table_evidence}
    review_plan = pdf_review_plan.build_review_plan(
        processed, page_texts=page_texts, source_text=text, route=review_route)
    record_usage(route, usage, {
        "mode": "ai", "strategy": "whole_markdown_single_call", "chunks": 1,
        "calls": usage["calls"], "extract_calls": 1,
        "accepted": sorted(n for n, _p in (_question_no(q) for q in processed) if n),
        "rejected": [], "errors": [], "answer_coverage": coverage,
        "figure_repairs": len(repairs), "label": label,
        "math_locks": lock_report.get("math_locks_restored", 0),
    })
    return {"ok": True, "questions": processed, "usage": usage,
            "calls": usage["calls"], "warnings": warnings, "errors": [],
            "answer_coverage": coverage, "figure_repairs": repairs, "mode": "ai",
            "chunks": 1, "math_locks": lock_report,
            "fidelity": fidelity_report,
            "transcript_alignment": alignment,
            "table_evidence": table_evidence,
            "review_plan": review_plan}


def _split_answer_fields(answer_markdown: str, q_type: str) -> tuple[str, str]:
    """兼容旧调用：答案/解析拆分统一走 ``reference.answer_layer.split_answer_fields``。"""
    return answer_layer.split_answer_fields(answer_markdown, q_type)

def _our_type(question: dict[str, Any]) -> str:
    raw = str(question.get("question_type") or "").strip().lower()
    mapped = _ANSWER_TYPE_MAP.get(raw)
    if mapped:
        return mapped
    if parsing_structures._count_ai_options(question.get("content") or "") >= 2:
        return "single_choice"
    return "solution"


def parsed_to_document(question: dict[str, Any], number: int,
                       source_page: int | None = None
                       ) -> tuple[dict[str, Any], dict[str, list[str]],
                                  dict[int, str], Any]:
    """后处理后的题目 → (契约基础文档, 选项图位置, 题干图位置, 答案条目)。"""
    kind = _our_type(question)
    content = parsing_structures.choices_env_to_markdown(str(question.get("content") or ""))
    document, option_refs, stem_refs = whole_anchor.document_of_with_images(
        content, int(number or 0), kind, include_stem=True)
    document["type"] = kind
    paper = str(question.get("paper_question_no") or "").strip()
    if paper:
        document["source"] = {"question_no": paper}
    else:
        source = dict(document.get("source") or {})
        source.pop("question_no", None)
        if source:
            document["source"] = source
        else:
            document.pop("source", None)
    difficulty = str(question.get("difficulty") or "").strip().upper()
    if difficulty in ("L1", "L2", "L3", "L4", "L5"):
        document["difficulty"] = difficulty
    extensions = document.setdefault("extensions", {})
    editor = extensions.setdefault("org.jiuzhang.editor", {})
    if isinstance(editor, dict) and isinstance(source_page, int) and source_page > 0:
        editor["source_evidence"] = {"source_page": int(source_page)}
    answer, solution = _split_answer_fields(
        str(question.get("answer_markdown") or ""), kind)
    if not answer and not solution:
        return document, option_refs, stem_refs, None
    if kind in _CHOICE_TYPES:
        entry_kind = "choice"
    elif kind == "fill_blank":
        entry_kind = "fill"
    elif kind == "proof":
        entry_kind = "proof"
    else:
        entry_kind = "solution"
    entry = intake_solutions.AnswerEntry(int(number or 0), answer, solution,
                                         entry_kind, True)
    return document, option_refs, stem_refs, entry


__all__ = [
    "MAX_OUTPUT_TOKENS", "STEP", "_call_model", "_resolve_binding",
    "parse_paper_text", "parse_questions_json", "parsed_to_document",
]
