'AI 整卷回填：MinerU ``whole_markdown`` 分块结构化提取题干/选项/答案/解析。'
from __future__ import annotations
import asyncio
import re
import json
import logging
from typing import Any
from ...ai.recognition import catalog as meta_catalog
from ...ai.recognition import fields as ai_fields
from .ai_backfill_chunk import (build_ranges, chunk_snippet, expected_range,
                                normalize_markdown, question_positions,
                                slice_section, split_inline_options,
                                split_paper_answer)
from .ai_backfill_common import (ATTEMPTS, CHOICE_TYPES, CHUNK_SIZE_ENV,
                                 CONCURRENCY_ENV, DEFAULT_CHUNK_SIZE,
                                 DEFAULT_CONCURRENCY, DEFAULT_KNOWLEDGE_CHUNK,
                                 DEFAULT_KNOWLEDGE_LIMIT, DEFAULT_MAX_CHUNK_CHARS,
                                 DEFAULT_MAX_TOKENS, FALLBACK_MODULES,
                                 KNOWLEDGE_CHUNK_ENV, KNOWLEDGE_LIMIT_ENV,
                                 KNOWLEDGE_MAX_SELECT, MAX_CHUNK_CHARS_ENV,
                                 MAX_TOKENS_ENV, MODE_ENV, PROMPTS_DIR,
                                 STEP, TRUNCATED, TYPES, _call_model, _env_int,
                                 _resolve_binding, catalog_data,
                                 knowledge_system_prompt, load_prompt, mode,
                                 parse_questions, record_usage, summarize_usage,
                                 system_prompt, user_message)
from .ai_backfill_validate import (_norm_match_text, _validate_with_source,
                                   validate_record)
from . import source_integrity
logger = logging.getLogger(__name__)
def _chunk_numbers_text(numbers: list[int]) -> str:
    if not numbers:
        return "整卷"
    if numbers[0] == numbers[-1]:
        return "第 %d 题" % numbers[0]
    return "第 %d-%d 题" % (numbers[0], numbers[-1])
def knowledge_payload_item(record: dict[str, Any], candidates: list[dict[str, Any]]
                           ) -> dict[str, Any]:
    return {
        "question_no": int(record.get("question_no") or 0),
        "stem": str(record.get("stem") or "")[:6000],
        "options": [{"key": str(row.get("key") or ""),
                     "content": str(row.get("content") or "")[:600]}
                    for row in (record.get("options") or []) if isinstance(row, dict)],
        "solution": str(record.get("solution") or "")[:4000],
        "knowledge_candidates": [
            {"id": str(row.get("id") or ""), "code": str(row.get("code") or ""),
             "name": str(row.get("name") or "")}
            for row in candidates if isinstance(row, dict)
        ],
    }
def _knowledge_candidates(records: dict[int, dict[str, Any]],
                          data: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    points = data.get("knowledge_points") or []
    if not points:
        return {}
    limit = _env_int(KNOWLEDGE_LIMIT_ENV, DEFAULT_KNOWLEDGE_LIMIT, 4, 30)
    out: dict[int, list[dict[str, Any]]] = {}
    for number, record in records.items():
        option_text = "\n".join(
            str(row.get("content") or "") for row in (record.get("options") or [])
            if isinstance(row, dict))
        haystack = (str(record.get("stem") or "") + "\n" + option_text + "\n"
                    + str(record.get("solution") or "")[:1500])
        picked = meta_catalog.select_knowledge(haystack, points, limit)
        if picked:
            out[int(number)] = picked
    return out
async def _extract_knowledge_group(numbers: list[int], records: dict[int, dict[str, Any]],
                                   candidates: dict[int, list[dict[str, Any]]],
                                   data: dict[str, Any], binding: Any, label: str,
                                   semaphore: asyncio.Semaphore) -> dict[str, Any]:
    payload = {"questions": [
        knowledge_payload_item(records[no], candidates.get(no) or [])
        for no in numbers if no in records]}
    user = "题目如下（JSON）：\n" + json.dumps(payload, ensure_ascii=False)
    system = knowledge_system_prompt()
    calls: list[dict[str, Any]] = []
    warnings: list[str] = []
    last_problem = ""
    for _attempt in range(ATTEMPTS):
        try:
            result = await _call_model(binding, system, user,
                                       "知识点 " + _chunk_numbers_text(numbers),
                                       semaphore)
        except Exception as exc:  # noqa: BLE001 - 知识点失败不拖垮提取
            last_problem = "模型调用失败：%s" % (str(exc)[:160],)
            calls.append({"usage": {}, "cache": {}, "error": True})
            continue
        calls.append(result)
        finish = str(result.get("finish_reason") or "").strip().lower()
        if finish in TRUNCATED:
            last_problem = "输出被截断（finish_reason=%s）" % finish
            continue
        rows, parse_error = parse_questions(result.get("content"))
        if parse_error:
            last_problem = parse_error
            continue
        mapped: dict[int, dict[str, Any]] = {}
        for row in rows:
            try:
                number = int(row.get("question_no"))
            except (TypeError, ValueError):
                continue
            mapped[number] = row
        missing = [no for no in numbers if no in records and no not in mapped]
        if missing:
            last_problem = "漏题号：%s" % "、".join(str(n) for n in missing)
            continue
        filled = 0
        for no in numbers:
            if no not in records or no not in mapped:
                continue
            notes: list[str] = []
            normalized = ai_fields.normalize_ai_fields(
                {"difficulty": records[no].get("difficulty"),
                 "module_code": records[no].get("module_code"),
                 "knowledge_points": mapped[no].get("knowledge_points")
                 if mapped[no].get("knowledge_points") is not None
                 else mapped[no].get("knowledge_point_ids")},
                {"modules": data.get("modules") or [],
                 "knowledge_points": candidates.get(no) or []}, notes)
            ids = [str(item) for item in (normalized.get("knowledge_point_ids") or [])
                   if str(item or "").strip()][:KNOWLEDGE_MAX_SELECT]
            names = normalized.get("knowledge_names") or {}
            if ids:
                records[no]["knowledge_point_ids"] = ids
                records[no]["knowledge_names"] = {
                    key: str(names.get(key) or key) for key in ids}
                filled += 1
            warnings.extend("第 %d 题：%s" % (no, note) for note in notes)
        return {"calls": calls, "warnings": warnings, "filled": filled, "errors": []}
    if len(numbers) > 1:
        mid = len(numbers) // 2
        left, right = await asyncio.gather(
            _extract_knowledge_group(numbers[:mid], records, candidates, data,
                                     binding, label, semaphore),
            _extract_knowledge_group(numbers[mid:], records, candidates, data,
                                     binding, label, semaphore))
        return {
            "calls": calls + left["calls"] + right["calls"],
            "warnings": left["warnings"] + right["warnings"],
            "filled": left["filled"] + right["filled"],
            "errors": left["errors"] + right["errors"],
        }
    return {"calls": calls, "warnings": warnings, "filled": 0,
            "errors": ["%s：%s" % (_chunk_numbers_text(numbers),
                                   last_problem or "知识点提取失败")]}
async def _extract_knowledge(records: dict[int, dict[str, Any]], *,
                             data: dict[str, Any], binding: Any, label: str,
                             semaphore: asyncio.Semaphore) -> dict[str, Any]:
    """独立知识点步骤：先按题干+解析裁出每题少量候选，再分块让模型从中选 1–3 个。"""
    candidates = _knowledge_candidates(records, data)
    if not candidates:
        return {"calls": [], "warnings": [], "filled": 0, "errors": []}
    chunk = _env_int(KNOWLEDGE_CHUNK_ENV, DEFAULT_KNOWLEDGE_CHUNK, 2, 10)
    groups = build_ranges(sorted(candidates), chunk)
    logger.info("AI 整卷回填知识点：批次 %s，%d 题，%d 块", label or "-",
                len(candidates), len(groups))
    results = await asyncio.gather(*(
        _extract_knowledge_group(group, records, candidates, data,
                                 binding, label, semaphore)
        for group in groups), return_exceptions=True)
    merged = {"calls": [], "warnings": [], "filled": 0, "errors": []}
    for item in results:
        if isinstance(item, BaseException):
            merged["errors"].append("知识点分块异常：%s" % item)
            continue
        merged["calls"].extend(item.get("calls") or [])
        merged["warnings"].extend(item.get("warnings") or [])
        merged["errors"].extend(item.get("errors") or [])
        merged["filled"] += int(item.get("filled") or 0)
    return merged
async def _extract_group(numbers: list[int], *, paper: list[str], answer: list[str],
                         markdown: str, system: str, binding: Any, label: str,
                         semaphore: asyncio.Semaphore, hint: str = "") -> dict[str, Any]:
    """尝试提取一组题号；失败或截断时按题号二分重试。"""
    snippet = chunk_snippet(paper, answer, numbers, markdown)
    if not snippet.strip():
        return {"records": {}, "warnings": [],
                "errors": ["%s 在源 Markdown 中找不到片段（源 Markdown %d 字，试卷版 %d 行，答案版 %d 行）"
                           % (_chunk_numbers_text(numbers), len(markdown or ""),
                              len(paper or []), len(answer or []))], "calls": []}
    calls: list[dict[str, Any]] = []
    last_problem = ""
    for _attempt in range(ATTEMPTS):
        try:
            user_text = user_message(snippet, numbers, label)
            if hint:
                user_text += ("\n\n【复核提示】上一轮这些题未通过校验，请按原文逐字重新提取并修正：\n"
                              + hint)
            result = await _call_model(
                binding, system, user_text,
                _chunk_numbers_text(numbers), semaphore)
        except Exception as exc:  # noqa: BLE001 - 单块失败不打断其它块
            last_problem = "模型调用失败：%s" % (str(exc)[:160],)
            calls.append({"usage": {}, "cache": {}, "error": True})
            continue
        calls.append(result)
        finish = str(result.get("finish_reason") or "").strip().lower()
        if finish in TRUNCATED:
            last_problem = "输出被截断（finish_reason=%s）" % finish
            if len(numbers) > 1:
                break  # 直接二分，不浪费一次同样的截断调用
            continue
        rows, parse_error = parse_questions(result.get("content"))
        if parse_error:
            last_problem = parse_error
            continue
        mapped: dict[int, dict[str, Any]] = {}
        duplicate = ""
        for row in rows:
            try:
                no = int(row.get("question_no"))
            except (TypeError, ValueError):
                continue
            if no in mapped:
                duplicate = "题号重复：%d" % no
                break
            mapped[no] = row
        if duplicate:
            last_problem = duplicate
            continue
        missing = [no for no in numbers if no not in mapped]
        if missing:
            last_problem = "漏题号：%s" % "、".join(str(n) for n in missing)
            continue
        requested = list(numbers) if numbers else sorted(mapped)
        extras = sorted(set(mapped) - set(requested)) if numbers else []
        warnings = (["忽略本次未请求的题号：%s" % "、".join(str(n) for n in extras)]
                    if extras else [])
        return {"records": {no: mapped[no] for no in requested},
                "warnings": warnings, "errors": [], "calls": calls}
    if len(numbers) > 1:
        mid = len(numbers) // 2
        left, right = await asyncio.gather(
            _extract_group(numbers[:mid], paper=paper, answer=answer,
                           markdown=markdown, system=system, binding=binding,
                           label=label, semaphore=semaphore, hint=hint),
            _extract_group(numbers[mid:], paper=paper, answer=answer,
                           markdown=markdown, system=system, binding=binding,
                           label=label, semaphore=semaphore, hint=hint))
        return {
            "records": {**left["records"], **right["records"]},
            "warnings": left["warnings"] + right["warnings"],
            "errors": left["errors"] + right["errors"],
            "calls": calls + left["calls"] + right["calls"],
        }
    return {"records": {}, "warnings": [],
            "errors": ["%s：%s" % (_chunk_numbers_text(numbers),
                                   last_problem or "提取失败")],
            "calls": calls}
async def extract(markdown: str, *, expected_numbers: Any = None,
                  local_kinds: dict[int, str] | None = None,
                  route: dict[str, Any] | None = None,
                  mode_override: str | None = None,
                  label: str = "", include_meta: bool = False,
                  catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    '整卷 Markdown → 分块提取 + 校验归一 + 独立知识点步骤；返回记录/用量。'
    effective = mode(mode_override)
    empty_usage = summarize_usage([])
    if effective == "rule":
        return {"mode": "rule", "records": {}, "rejected": {}, "warnings": [],
                "errors": [], "usage": empty_usage, "chunks": 0, "calls": 0,
                "knowledge_calls": 0, "knowledge_filled": 0}
    binding = _resolve_binding()
    if binding is None:
        error = "「解题/元数据/视觉识别(OCR)」都没有可用模型指派"
        usage = summarize_usage([])
        record_usage(route, usage, {"mode": effective, "chunks": 0, "calls": 0,
                                    "error": error})
        return {"mode": effective, "records": {}, "rejected": {}, "warnings": [],
                "errors": [error], "usage": usage, "chunks": 0, "calls": 0,
                "knowledge_calls": 0, "knowledge_filled": 0}
    md_text, normalize_info = normalize_markdown(str(markdown or ""))
    paper, answer = split_paper_answer(md_text)
    has_source_answers = bool("\n".join(answer).strip())
    numbers = expected_range(expected_numbers, paper, answer)
    chunk_size = _env_int(CHUNK_SIZE_ENV, DEFAULT_CHUNK_SIZE, 4, 10)
    max_chars = _env_int(MAX_CHUNK_CHARS_ENV, DEFAULT_MAX_CHUNK_CHARS, 4000, 60000)
    concurrency = _env_int(CONCURRENCY_ENV, DEFAULT_CONCURRENCY, 1, 8)
    semaphore = asyncio.Semaphore(concurrency)
    data = catalog_data(catalog)
    system = system_prompt(include_meta=include_meta, catalog=data)
    if numbers:
        groups = build_ranges(numbers, chunk_size)
        changed = True
        while changed:
            changed = False
            refined: list[list[int]] = []
            for group in groups:
                snippet = chunk_snippet(paper, answer, group, md_text)
                if len(group) > 1 and len(snippet) > max_chars:
                    mid = len(group) // 2
                    refined.extend([group[:mid], group[mid:]])
                    changed = True
                else:
                    refined.append(group)
            groups = refined
    else:
        groups = [[]]
    logger.info("AI 整卷回填分块：批次 %s，题号 %s，%d 块，并发上限 %d",
                label or "-",
                "%s-%s" % (numbers[0], numbers[-1]) if numbers else "未知",
                len(groups), concurrency)
    if groups == [[]]:
        outcome = await _extract_group([], paper=paper, answer=answer,
                                       markdown=md_text, system=system,
                                       binding=binding, label=label,
                                       semaphore=semaphore)
    else:
        outcomes = await asyncio.gather(*(
            _extract_group(group, paper=paper, answer=answer, markdown=md_text,
                           system=system, binding=binding, label=label,
                           semaphore=semaphore)
            for group in groups), return_exceptions=True)
        outcome = {"records": {}, "warnings": [], "errors": [], "calls": []}
        for item in outcomes:
            if isinstance(item, BaseException):
                outcome["errors"].append("分块任务异常：%s" % item)
                continue
            outcome["records"].update(item.get("records") or {})
            outcome["warnings"].extend(item.get("warnings") or [])
            outcome["errors"].extend(item.get("errors") or [])
            outcome["calls"].extend(item.get("calls") or [])
    raw_records: dict[int, dict[str, Any]] = outcome.get("records") or {}
    if not numbers and raw_records:
        detected = sorted(raw_records)
        numbers = list(range(1, max(detected) + 1)) if min(detected) == 1 else detected
        missing = [no for no in numbers if no not in raw_records]
        if missing:
            outcome["errors"].append("题号不连续，缺：%s"
                                     % "、".join(str(n) for n in missing))
    source_norm = _norm_match_text(md_text)
    accepted: dict[int, dict[str, Any]] = {}
    rejected: dict[int, list[str]] = {}
    warnings: list[str] = list(outcome.get("warnings") or [])
    kinds = local_kinds if isinstance(local_kinds, dict) else {}
    def _source_block(no: int) -> str:
        try:
            return split_inline_options(slice_section(paper, [no]))
        except Exception:  # noqa: BLE001 - 原文块取不到就不做结构对账
            return ""

    def _check_one(raw: dict[str, Any] | None, no: int):
        if raw is None:
            return None, ["AI 未返回该题"], []
        normalized, problems, notes = _validate_with_source(
            raw, no, kinds.get(no), source_norm, md_text, catalog=data,
            has_source_answers=has_source_answers)
        if problems or normalized is None:
            return None, problems or ["校验未通过"], notes
        integrity_problems, integrity_notes = source_integrity.review(
            normalized, no, _source_block(no))
        return normalized, integrity_problems, notes + integrity_notes

    for no in numbers:
        normalized, problems, notes = _check_one(raw_records.get(no), no)
        warnings.extend("第 %d 题：%s" % (no, note) for note in notes)
        if problems or normalized is None:
            rejected[no] = problems or ["校验未通过"]
            continue
        accepted[no] = normalized
    # 整题漏题自动补回（MathBank ImportIntegrity 口径）：AI 完全没返回某题时，
    # 只要原文题块逐字可解析（无待核/无法辨认标记），直接按原文重建，不再多调模型。
    restored_numbers: list[int] = []
    blocking_errors = [item for item in (outcome.get("errors") or [])
                       if not re.search(r"漏题号|找不到片段", str(item))]
    answer_entries: dict[int, Any] = {}
    if answer and not blocking_errors:
        try:
            from ..intake import solutions as intake_solutions

            parsed_answers = intake_solutions.parse(
                "\n".join(answer), detailed=True,
                max_no=max(numbers) if numbers else 99)
            answer_entries = dict(parsed_answers or {})
        except Exception:  # noqa: BLE001 - 答案区兜底解析失败不影响整题补回
            answer_entries = {}
    # 只在模型调用本身成功（没有被拒/超时/坏 JSON 错误）时，才补它漏掉的整题；
    # 模型不可用按原口径报失败、不拿本地规则冒充 AI 主结果。
    def _restorable(reasons: list[Any]) -> bool:
        # 模型调用本身成功、单题被拒时：AI 完全没返回或返回了空题干（常伴随
        # 选项数量 0 / 答案字母对不上），只要原文题块可逐字解析就按原文整题重建；
        # 其余拒收原因（如多出选项、改写）仍按原口径走定向重试，不越过模型。
        texts = [str(reason) for reason in reasons]
        if not texts:
            return False
        if all(text.startswith("AI 未返回") for text in texts):
            return True
        return any("题干为空" in text for text in texts)
    def _try_restore(no: int) -> bool:
        if len(restored_numbers) >= 20:
            return False
        block = _source_block(no)
        restored_raw = source_integrity.restore_whole_question(
            block, no, kinds.get(no), answer_entries.get(no))
        if restored_raw is None:
            return False
        normalized, problems, notes = _check_one(restored_raw, no)
        warnings.extend("第 %d 题：%s" % (no, note) for note in notes)
        if problems or normalized is None:
            return False
        normalized["source_whole_restored"] = True
        accepted[no] = normalized
        rejected.pop(no, None)
        restored_numbers.append(no)
        warnings.append("第 %d 题 AI 回填未通过，已按原文整题自动补回（题干/选项/答案逐字取原文）" % no)
        return True

    restore_candidates = [] if blocking_errors else [
        no for no in sorted(rejected) if _restorable(rejected.get(no) or [])]
    for no in restore_candidates:
        _try_restore(no)
    # 精准兜底：被拒/漏掉的题号定向重试一轮（只给这几题原文块 + 上次拒收原因）。
    retried: list[int] = []
    extract_calls = list(outcome.get("calls") or [])
    if rejected and effective == "ai" and numbers:
        failed_numbers = sorted(rejected)
        retry_groups = build_ranges(failed_numbers, min(chunk_size, 4))
        hints = {no: "；".join(str(item) for item in rejected.get(no, [])[:4])
                 for no in failed_numbers}
        retry_results = await asyncio.gather(*(
            _extract_group(group, paper=paper, answer=answer, markdown=md_text,
                           system=system, binding=binding, label=label,
                           semaphore=semaphore,
                           hint="\n".join("第 %d 题：%s" % (no, hints.get(no) or "校验未通过")
                                          for no in group))
            for group in retry_groups), return_exceptions=True)
        retry_records: dict[int, dict[str, Any]] = {}
        retry_calls: list[dict[str, Any]] = []
        for item in retry_results:
            if isinstance(item, BaseException):
                warnings.append("定向重试异常：%s" % str(item)[:160])
                continue
            retry_records.update(item.get("records") or {})
            retry_calls.extend(item.get("calls") or [])
            warnings.extend(item.get("warnings") or [])
        outcome.setdefault("calls", []).extend(retry_calls)
        extract_calls.extend(retry_calls)
        for no in failed_numbers:
            if no not in retry_records:
                continue
            retried.append(no)
            normalized, problems, notes = _check_one(retry_records.get(no), no)
            warnings.extend("第 %d 题（重试）：%s" % (no, note) for note in notes)
            if problems or normalized is None:
                rejected[no] = problems or ["校验未通过（重试）"]
                continue
            accepted[no] = normalized
            rejected.pop(no, None)
    # 重试后仍被拒的题：若拒因是「原文匹配不上 / 空题干 / 选项数量 0」且原文题块
    # 可逐字解析，按原文整题重建兜底（模型调用失败、卷头混入等不在此列）。
    if rejected and not blocking_errors:
        for no in sorted(list(rejected)):
            if no not in rejected:
                continue
            reasons = [str(item) for item in rejected.get(no) or []]
            if any("混入卷头" in item for item in reasons):
                continue
            if any(("题干为空" in item or "原文找不到" in item
                    or "选项数量非法" in item or "内容为空" in item)
                   for item in reasons):
                _try_restore(no)
    # 整卷源文对账（MathBank content_locks 移植）：公式锁恢复 + 原文偏移绑定。
    source_integrity_report: dict[str, Any] = {}
    if accepted and effective == "ai":
        source_integrity_report = source_integrity.reconcile_records(md_text, accepted)
        warnings.extend(str(item) for item in source_integrity_report.get("warnings") or [])
        unmatched_nos = list(source_integrity_report.get("unmatched_numbers") or [])
        if unmatched_nos:
            warnings.append("未能在原文唯一定位题干：第 %s 题，请对照原卷核对"
                            % "、".join(str(no) for no in unmatched_nos))
        for no, evidence in (source_integrity_report.get("matched") or {}).items():
            if no in accepted and isinstance(evidence, dict):
                accepted[no]["source_start"] = evidence.get("source_start")
                accepted[no]["source_end"] = evidence.get("source_end")
                accepted[no]["source_answer_matched"] = bool(evidence.get("answer_matched"))
    extra_numbers = sorted(set(raw_records) - set(numbers))
    if extra_numbers:
        warnings.append("忽略未请求的题号：%s"
                        % "、".join(str(n) for n in extra_numbers))
    knowledge_result = {"calls": [], "warnings": [], "filled": 0, "errors": []}
    if accepted and effective == "ai":
        knowledge_result = await _extract_knowledge(
            accepted, data=data, binding=binding, label=label, semaphore=semaphore)
        warnings.extend(knowledge_result.get("warnings") or [])
    all_calls = extract_calls + list(knowledge_result.get("calls") or [])
    errors = list(outcome.get("errors") or []) + list(
        knowledge_result.get("errors") or [])
    usage = summarize_usage(all_calls)
    empty_answer = sorted(
        no for no, row in accepted.items()
        if not str(row.get("answer") or "").strip()
        and not str(row.get("solution") or "").strip())
    answer_coverage = {
        "source_answer_area": bool(has_source_answers),
        "expected": len(numbers),
        "accepted": len(accepted),
        "with_answer": sum(1 for row in accepted.values()
                           if str(row.get("answer") or "").strip()),
        "with_solution": sum(1 for row in accepted.values()
                             if str(row.get("solution") or "").strip()),
        "empty_answer": empty_answer,
    }
    extra = {"mode": effective, "chunks": len(groups), "calls": usage["calls"],
             "extract_calls": len(extract_calls),
             "knowledge_calls": len(knowledge_result.get("calls") or []),
             "knowledge_filled": int(knowledge_result.get("filled") or 0),
             "accepted": sorted(accepted), "rejected": sorted(rejected),
             "retried": retried, "restored_from_source": restored_numbers,
             "source_integrity": source_integrity_report.get("summary") or {},
             "source_integrity_gaps": list(source_integrity_report.get("inventory_gaps") or []),
             "source_unmatched_numbers": list(
                 source_integrity_report.get("unmatched_numbers") or []),
             "errors": errors, "answer_coverage": answer_coverage,
             "answer_normalize": normalize_info}
    record_usage(route, usage, extra)
    logger.info("AI 整卷回填完成：批次 %s，通过 %d 题，拒收/缺失 %d 题，"
                "答案覆盖 %d/%d，调用 %d 次（含知识点 %d 次），token %s", label or "-",
                len(accepted), len(rejected), answer_coverage["with_answer"],
                len(accepted), usage["calls"],
                len(knowledge_result.get("calls") or []),
                usage.get("total_tokens"))
    return {
        "mode": effective,
        "records": accepted,
        "rejected": rejected,
        "requested": list(numbers),
        "warnings": warnings,
        "errors": errors,
        "usage": usage,
        "chunks": len(groups),
        "calls": usage["calls"],
        "knowledge_calls": len(knowledge_result.get("calls") or []),
        "knowledge_filled": int(knowledge_result.get("filled") or 0),
        "answer_coverage": answer_coverage,
        "restored_from_source": restored_numbers,
        "source_integrity": source_integrity_report.get("summary") or {},
        "source_integrity_gaps": list(source_integrity_report.get("inventory_gaps") or []),
        "source_inventory": list(source_integrity_report.get("inventory") or []),
        "source_unmatched_numbers": list(
            source_integrity_report.get("unmatched_numbers") or []),
        "normalize": normalize_info,
    }
def render_block(record: dict[str, Any]) -> str:
    """AI 记录 → 既有整卷块 Markdown（复用 document_of 的图片占位与选项解析）。"""
    lines = [str(record.get("stem") or "").strip()]
    if record.get("type") in CHOICE_TYPES:
        for option in record.get("options") or []:
            if isinstance(option, dict):
                lines.append("%s. %s" % (option.get("key") or "",
                                         str(option.get("content") or "").strip()))
    return "\n".join(line for line in lines if line).strip()
def entry_of(record: dict[str, Any]) -> Any:
    """AI 记录 → ``solutions.AnswerEntry``（答案/解析统一走 answer_apply）。"""
    from ..intake import solutions
    kind = str(record.get("type") or "solution")
    if kind in CHOICE_TYPES:
        entry_kind = "choice"
    elif kind == "fill_blank":
        entry_kind = "fill"
    elif kind == "proof":
        entry_kind = "proof"
    else:
        entry_kind = "solution"
    return solutions.AnswerEntry(
        int(record.get("question_no") or 0),
        str(record.get("answer") or ""),
        str(record.get("solution") or ""),
        entry_kind, True)
def _source_evidence(record: dict[str, Any], source_page: int | None = None) -> dict[str, Any]:
    evidence: dict[str, Any] = {}
    start, end = record.get("source_start"), record.get("source_end")
    if isinstance(start, int) and isinstance(end, int) and 0 <= start < end:
        evidence["source_start"], evidence["source_end"] = start, end
    if record.get("source_answer_matched") is not None:
        evidence["source_answer_matched"] = bool(record.get("source_answer_matched"))
    if record.get("answer_order_suspect") is not None:
        evidence["answer_order_suspect"] = int(record["answer_order_suspect"])
    if record.get("source_whole_restored"):
        evidence["restored"] = "whole_question"
    if isinstance(source_page, int) and source_page > 0:
        evidence["source_page"] = source_page
    return evidence


def build_base(record: dict[str, Any], number: int,
               section: str = "", source_page: int | None = None
               ) -> tuple[dict[str, Any], dict[str, list[str]], dict[int, str]]:
    """AI 记录 → 契约基础文档（题干/选项/图片引用），答案解析由调用方 apply_entry。"""
    from . import whole_anchor
    block = render_block(record)
    final_type = str(record.get("type") or section or "solution")
    document, option_refs, stem_refs = whole_anchor.document_of_with_images(
        block, int(number), final_type, include_stem=True)
    document["type"] = final_type
    difficulty = ai_fields.valid_difficulty(record.get("difficulty"))
    if difficulty:
        document["difficulty"] = difficulty
    module_code = str(record.get("module_code") or "").strip()
    evidence = _source_evidence(record, source_page)
    if module_code or evidence:
        extensions = document.setdefault("extensions", {})
        if isinstance(extensions, dict):
            editor = extensions.setdefault("org.jiuzhang.editor", {})
            if isinstance(editor, dict):
                if module_code:
                    editor["module_code"] = module_code
                    editor["module_source"] = "ai"
                if evidence:
                    editor["source_evidence"] = evidence
    point_ids = record.get("knowledge_point_ids")
    if isinstance(point_ids, list) and point_ids:
        taxonomy = document.setdefault("taxonomy", {})
        if isinstance(taxonomy, dict):
            ids = [str(item).strip() for item in point_ids if str(item or "").strip()]
            if ids:
                taxonomy["knowledge_point_ids"] = ids
                names = record.get("knowledge_names")
                if isinstance(names, dict):
                    kept = {key: str(value) for key, value in names.items()
                            if key in ids and str(value or "").strip()}
                    if kept:
                        taxonomy["knowledge_names"] = kept
    return document, option_refs, stem_refs
__all__ = [
    "ATTEMPTS", "CHOICE_TYPES", "CHUNK_SIZE_ENV", "CONCURRENCY_ENV",
    "DEFAULT_CHUNK_SIZE", "DEFAULT_CONCURRENCY", "DEFAULT_KNOWLEDGE_CHUNK",
    "DEFAULT_KNOWLEDGE_LIMIT", "DEFAULT_MAX_CHUNK_CHARS", "DEFAULT_MAX_TOKENS",
    "FALLBACK_MODULES", "KNOWLEDGE_CHUNK_ENV", "KNOWLEDGE_LIMIT_ENV",
    "KNOWLEDGE_MAX_SELECT", "MAX_CHUNK_CHARS_ENV", "MAX_TOKENS_ENV", "MODE_ENV",
    "PROMPTS_DIR", "TRUNCATED", "TYPES", "_call_model", "_env_int",
    "_resolve_binding", "_validate_with_source", "catalog_data",
    "knowledge_system_prompt", "parse_questions", "record_usage",
    "summarize_usage", "user_message",
    "STEP", "MODE_ENV", "build_base", "build_ranges", "catalog_data",
    "chunk_snippet", "entry_of", "expected_range", "extract",
    "knowledge_payload_item", "knowledge_system_prompt", "load_prompt", "mode",
    "normalize_markdown", "parse_questions", "question_positions", "record_usage", "render_block",
    "slice_section", "split_paper_answer", "summarize_usage", "system_prompt",
    "user_message", "validate_record",
]
