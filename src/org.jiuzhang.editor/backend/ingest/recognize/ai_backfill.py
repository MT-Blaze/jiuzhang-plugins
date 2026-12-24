"""AI 整卷回填：MinerU ``whole_markdown`` 分块结构化提取题干/选项/答案/解析。

处理链路（2026-12-20 拍板：AI 主回填 + 本地规则校验/兜底）：

- 提示词分块：按题号每 6–10 题一块（默认 8），每块输入对应「试卷版片段 +
  答案解析版片段」，每块独立调用；提示词文件在 ``backend/ingest/prompts/``。
- 两段提示词：提取块输出题干/选项/答案/解析 + 难度 + 模块（固定模块短清单）；
  知识点由独立 ``whole_knowledge.md`` 步骤先按题干+解析裁候选再从中选 1–3 个。
- 失败重试：单块 ``finish_reason=length`` / JSON 解析失败 / 题号缺失重复时，
  先按题号二分再调；仍失败只影响该题号，由调用方回退本地规则并写告警。
- 入库前校验：题号连续不重不漏、题干不带卷头说明、选择题选项/答案字母合法、
  关键片段能在源 Markdown 命中（防改写/幻觉）、图片引用必须来自源文。
- 用量记账：每次真实调用走 ``ai_usage.record``（经 client）同时本模块汇总
  写入 ``route.stats.ai_usage``，老师运行日志与批次统计都能看到 token。

本模块不碰数据库/不落盘：AI 返回 JSON 只作调用中间格式，解析后全部映射为
契约普通字段，由 ``mineru_whole`` 复用既有落池链路写入。
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from ...ai.recognition import catalog as meta_catalog
from ...ai.recognition import fields as ai_fields
from .ai_backfill_chunk import (build_ranges, chunk_snippet, expected_range,
                                normalize_markdown, question_positions,
                                slice_section, split_paper_answer)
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

logger = logging.getLogger(__name__)


def _chunk_numbers_text(numbers: list[int]) -> str:
    if not numbers:
        return "整卷"
    if numbers[0] == numbers[-1]:
        return "第 %d 题" % numbers[0]
    return "第 %d-%d 题" % (numbers[0], numbers[-1])


# ---------------------------------------------------------------- 第二段：知识点候选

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
                         semaphore: asyncio.Semaphore) -> dict[str, Any]:
    """尝试提取一组题号；失败或截断时按题号二分重试。"""
    snippet = chunk_snippet(paper, answer, numbers, markdown)
    if not snippet.strip():
        return {"records": {}, "warnings": [],
                "errors": ["%s 在源 Markdown 中找不到片段"
                           % _chunk_numbers_text(numbers)], "calls": []}
    calls: list[dict[str, Any]] = []
    last_problem = ""
    for _attempt in range(ATTEMPTS):
        try:
            result = await _call_model(
                binding, system, user_message(snippet, numbers, label),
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
                           label=label, semaphore=semaphore),
            _extract_group(numbers[mid:], paper=paper, answer=answer,
                           markdown=markdown, system=system, binding=binding,
                           label=label, semaphore=semaphore))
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
    """整卷 Markdown → 分块提取 + 校验归一 + 独立知识点步骤；返回记录/用量。

    ``records`` 只含校验通过的题目；校验失败或未返回的题号由调用方按本地
    规则结果兜底（本模块不碰批次库、不写 JSON 文件）。
    """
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
    for no in numbers:
        raw = raw_records.get(no)
        if raw is None:
            rejected[no] = ["AI 未返回该题"]
            continue
        normalized, problems, notes = _validate_with_source(
            raw, no, kinds.get(no), source_norm, md_text, catalog=data,
            has_source_answers=has_source_answers)
        warnings.extend("第 %d 题：%s" % (no, note) for note in notes)
        if problems or normalized is None:
            rejected[no] = problems or ["校验未通过"]
            continue
        accepted[no] = normalized
    extra_numbers = sorted(set(raw_records) - set(numbers))
    if extra_numbers:
        warnings.append("忽略未请求的题号：%s"
                        % "、".join(str(n) for n in extra_numbers))
    extract_calls = list(outcome.get("calls") or [])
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
        "warnings": warnings,
        "errors": errors,
        "usage": usage,
        "chunks": len(groups),
        "calls": usage["calls"],
        "knowledge_calls": len(knowledge_result.get("calls") or []),
        "knowledge_filled": int(knowledge_result.get("filled") or 0),
        "answer_coverage": answer_coverage,
        "normalize": normalize_info,
    }


# ---------------------------------------------------------------- 记录 → 文档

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


def build_base(record: dict[str, Any], number: int,
               section: str = "") -> tuple[dict[str, Any], dict[str, list[str]],
                                           dict[int, str]]:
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
    if module_code:
        extensions = document.setdefault("extensions", {})
        if isinstance(extensions, dict):
            editor = extensions.setdefault("org.jiuzhang.editor", {})
            if isinstance(editor, dict):
                editor["module_code"] = module_code
                editor["module_source"] = "ai"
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
    # re-export: 外部/测试沿用 ai_backfill.* 入口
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
