"""原页证据复核的疑点发现（本地规则，不调模型，只报不改）。

参考 JudgePeach/math-question-bank（AGPL-3.0-only，已修改）：
``mathbank/import_formula_review.py`` 的 ``_GAP`` / ``_BAD_MATH`` 正则思路、
空分母与 ``[公式待核对]`` 占位判据，以及 ``mathbank/pdf_review_plan.py`` 的
「只对最可疑项复核、按优先级排序」口径；``mathbank/import_review.py`` 的
「复核是诊断，不是入库门禁」原则。本文件按九章算子现有题面结构重写并补齐
答案/选项、配图归属与 route 失败账信号，不使用正则后行断言。

输出统一为普通 dict：``{pending_id, question_no, field, kind, severity, score,
original_excerpt, current_text, reason, page_no, bbox, meta}``；只产疑点，不改题目。
"""

from __future__ import annotations

import re
from typing import Any

from .. import quality as ingest_quality
from ..answer_extract import (answer_is_empty, choice_key_problem,
                              solution_text)
from ..answer_join import normalize_choice
from ..intake import answer_quality
from .formula_rules import fraction_problems, unbalanced_math

MAX_TEXT_SNAPSHOT = 4000
MAX_EXCERPT = 200

# 占位与坏字符（与参考项目 _GAP 同源，按九章占位文案补齐）。
PLACEHOLDER_RE = re.compile(
    r"\[公式(?:结构)?待核对[^\]]{0,160}\]|\[公式图(?::\d+)?\]|无法识别的公式"
    r"|\[无法辨认\]|\[无法识别\]|\[(?:字符|特殊字符)待(?:核对|复核)[^\]]{0,120}\]")
FIG_PLACEHOLDER_RE = re.compile(r"\[插图待补\s*[:：]\s*图\s*(\d+)\s*\]")
BAD_CHAR_RE = re.compile(
    r"[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
BAD_MATH_RE = re.compile(
    r"\\text\s*\{\s*\?\s*\}|\\\\+(?:sqrt|triangle|dfrac|frac|overrightarrow|perp|parallel|vec)(?![A-Za-z])")
_ASSET_REF_RE = re.compile(r"asset://([A-Za-z0-9_-]+)")
_REL_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)")
_HTML_IMAGE_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_ANSWER_PLACEHOLDER_RE = re.compile(r"\[?(?:答案|解析)待补\]?|\[(?:无法辨认|无法识别)\]")
_URI_PREFIXES = ("/static/pending/", "/static/uploads/", "asset://", "data:")


def _excerpt(text: str, pos: int = 0, window: int = 36) -> str:
    body = " ".join(str(text or "").split())
    if not body:
        return ""
    if len(body) <= MAX_EXCERPT:
        return body
    start = max(0, min(len(body) - window, pos - window // 2))
    piece = body[start:start + window * 2]
    return ("…" if start else "") + piece + ("…" if start + window * 2 < len(body) else "")


def _finding(field: str, kind: str, severity: str, score: int,
             excerpt: str, current_text: str, reason: str, *,
             page_no: int = 1, bbox: Any = None, meta: dict[str, Any] | None = None
             ) -> dict[str, Any]:
    return {
        "field": str(field), "kind": str(kind), "severity": str(severity),
        "score": int(score), "original_excerpt": str(excerpt)[:MAX_EXCERPT],
        "current_text": str(current_text)[:MAX_TEXT_SNAPSHOT],
        "reason": str(reason)[:400], "page_no": int(page_no or 1),
        "bbox": list(bbox) if isinstance(bbox, (list, tuple)) and len(bbox) == 4 and bbox else None,
        "meta": dict(meta or {}),
    }


def _field_texts(document: dict[str, Any]) -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    stem = document.get("stem")
    if isinstance(stem, str):
        fields.append(("stem", stem))
    for option in document.get("options") or []:
        if isinstance(option, dict):
            key = str(option.get("key") or "").strip() or "?"
            content = option.get("content")
            if isinstance(content, str):
                fields.append(("option." + key, content))
    solution = solution_text(document) if callable(solution_text) else ""
    if not solution:
        solution = str(document.get("solution") or "")
    if solution:
        fields.append(("solution", solution))
    answer = document.get("answer")
    answer_text = ""
    if isinstance(answer, dict):
        answer_text = str(answer.get("final") or answer.get("content") or "").strip()
    elif isinstance(answer, str):
        answer_text = answer.strip()
    if answer_text:
        fields.append(("answer", answer_text))
    return fields


def _question_number(document: dict[str, Any], fallback: str = "") -> str:
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    raw = str(source.get("question_no") or fallback or "").strip()
    match = re.search(r"\d{1,3}", raw)
    return str(int(match.group())) if match else raw


def _formula_findings(document: dict[str, Any], page_no: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for field, text in _field_texts(document):
        seen: set[str] = set()

        def add(kind: str, severity: str, score: int, excerpt: str, reason: str) -> None:
            if kind in seen:
                return
            seen.add(kind)
            found.append(_finding(field, kind, severity, score, excerpt, text,
                                  reason, page_no=page_no))

        placeholder = PLACEHOLDER_RE.search(text)
        if placeholder:
            add("formula_placeholder", "warn", 93,
                _excerpt(text, placeholder.start()),
                "公式/字符处仍留占位「%s」，需对照原页核对" % placeholder.group(0)[:60])
        bad_char = BAD_CHAR_RE.search(text)
        if bad_char:
            add("corrupt_char", "warn", 90, _excerpt(text, bad_char.start()),
                "文本含替换字符/私用区/控制字符 U+%04X" % ord(bad_char.group(0)))
        bad_math = BAD_MATH_RE.search(text)
        if bad_math:
            add("formula_bad_math", "warn", 88, _excerpt(text, bad_math.start()),
                "公式命令疑似残缺或重复转义「%s」" % bad_math.group(0)[:40])
        for kind, pos in fraction_problems(text):
            reason = ("公式存在空分母，无法从已有内容恢复" if kind == "formula_denominator"
                      else "分式缺少分子/分母参数")
            add(kind, "warn", 95 if kind == "formula_denominator" else 90,
                _excerpt(text, pos), reason)
        for kind, pos in unbalanced_math(text):
            add(kind, "warn", 85, _excerpt(text, pos),
                "公式定界符/环境疑似不成对（%s）" % kind)
    return found


def _answer_findings(document: dict[str, Any], question_no: str,
                     page_no: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    kind_type = str(document.get("type") or "")
    options = [item for item in (document.get("options") or []) if isinstance(item, dict)]
    option_keys = [str(item.get("key") or "").strip().upper() for item in options]
    option_keys = [key for key in option_keys if key]
    answer_text = ""
    raw_obj = document.get("answer")
    if isinstance(raw_obj, dict):
        answer_text = str(raw_obj.get("final") or raw_obj.get("content") or "").strip()
    elif isinstance(raw_obj, str):
        answer_text = raw_obj.strip()
    solution = str(document.get("solution") or "")

    if kind_type in ("single_choice", "multiple_choice"):
        empty_run = 0
        for item in options:
            if not str(item.get("content") or "").strip():
                empty_run += 1
                if empty_run >= 2:
                    break
            else:
                empty_run = 0
        empty_single = any(not str(item.get("content") or "").strip() for item in options)
        if len(options) < 2 or empty_run >= 2 or (options and empty_single and not option_keys):
            found.append(_finding(
                "options", "option_missing", "warn", 82,
                _excerpt(" / ".join(str(item.get("key") or "") for item in options)),
                str(document.get("options") or "")[:MAX_TEXT_SNAPSHOT],
                "选择题选项缺失或连续空选项", page_no=page_no))
        elif option_keys:
            expected = [chr(ord("A") + index) for index in range(len(option_keys))]
            if [key.upper() for key in option_keys] != expected:
                found.append(_finding(
                    "options", "option_missing", "warn", 78,
                    "选项字母：%s" % "、".join(option_keys),
                    str(document.get("options") or "")[:MAX_TEXT_SNAPSHOT],
                    "选项字母不连续（期望 %s）" % "、".join(expected), page_no=page_no))
        letters: list[str] = []
        if isinstance(raw_obj, dict) and isinstance(raw_obj.get("choice_keys"), list):
            letters = [str(item).strip().upper() for item in raw_obj["choice_keys"]
                       if str(item).strip()]
        elif answer_text:
            letters = normalize_choice(answer_text)
        if letters:
            outside = [key for key in letters if key not in set(option_keys)]
            problem = choice_key_problem(kind_type, list(dict.fromkeys(letters)))
            if outside:
                found.append(_finding(
                    "answer", "answer_option_mismatch", "warn", 92,
                    answer_text or "".join(letters), answer_text or "".join(letters),
                    "答案字母 %s 不在选项 %s 里"
                    % ("".join(outside), "、".join(option_keys) or "（无）"),
                    page_no=page_no, meta={"answer_keys": letters}))
            elif problem:
                found.append(_finding(
                    "answer", "answer_option_mismatch", "warn", 86,
                    answer_text or "".join(letters), answer_text or "".join(letters),
                    problem, page_no=page_no, meta={"answer_keys": letters}))
        elif answer_text:
            found.append(_finding(
                "answer", "answer_option_mismatch", "warn", 86,
                answer_text, answer_text,
                "选择题答案不是可识别的选项字母（%s）" % answer_text[:40],
                page_no=page_no))

    empty_answer = answer_is_empty(document)
    if kind_type == "fill_blank" and empty_answer:
        found.append(_finding("answer", "answer_empty", "warn", 80, "", "",
                              "填空题答案空缺", page_no=page_no))
    elif empty_answer and not solution.strip():
        found.append(_finding("answer", "answer_empty", "warn", 68, "", "",
                              "答案与解析均为空", page_no=page_no))
    placeholder = _ANSWER_PLACEHOLDER_RE.search(answer_text) or _ANSWER_PLACEHOLDER_RE.search(solution)
    if placeholder:
        found.append(_finding(
            "answer", "answer_placeholder", "warn", 84,
            _excerpt(answer_text or solution, placeholder.start()),
            (answer_text or solution)[:MAX_TEXT_SNAPSHOT],
            "答案或解析仍是占位/无法辨认文字", page_no=page_no))

    entry_no = int(question_no) if str(question_no).isdigit() else None
    reasons: list[str] = []
    if answer_text:
        verdict = answer_quality.check_answer(answer_text, document, entry_no)
        reasons.extend(str(item) for item in verdict.reasons)
    if solution.strip():
        keys = []
        if isinstance(raw_obj, dict) and isinstance(raw_obj.get("choice_keys"), list):
            keys = [str(item).strip().upper() for item in raw_obj["choice_keys"] if str(item).strip()]
        verdict = answer_quality.check_solution(solution, document, entry_no, answer_keys=keys)
        reasons.extend(str(item) for item in verdict.reasons if str(item) not in reasons)
    if reasons:
        found.append(_finding(
            "answer", "answer_quality", "warn", 76,
            _excerpt(answer_text or solution), (answer_text or solution)[:MAX_TEXT_SNAPSHOT],
            "答案/解析质量门禁提示：" + "；".join(reasons[:4]),
            page_no=page_no, meta={"reasons": reasons[:8]}))
    return found


def _valid_bbox(value: Any) -> bool:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return False
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return False
    import math

    x0, y0, x1, y1 = numbers
    if any(not math.isfinite(item) for item in numbers):
        return False
    if min(numbers) < 0 or max(numbers) > 1000:
        return False
    if max(numbers) > 1.0 and any(item != int(item) for item in numbers):
        return False
    return x1 > x0 and y1 > y0


def _figure_findings(document: dict[str, Any], route: dict[str, Any],
                     page_no: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    images = [item for item in (document.get("images") or []) if isinstance(item, dict)]
    image_ids = {str(item.get("id") or "") for item in images if str(item.get("id") or "")}
    texts = _field_texts(document)
    joined = "\n".join(text for _field, text in texts)
    slots = route.get("mineru_figure_slots") if isinstance(
        route.get("mineru_figure_slots"), list) else []
    placeholder_count = 0
    for field, text in texts:
        for match in FIG_PLACEHOLDER_RE.finditer(text):
            placeholder_count += 1
            slot_name = "图%d" % int(match.group(1))
            slot = next((row for row in slots if isinstance(row, dict)
                         and str(row.get("slot") or "") == slot_name), None)
            bbox = slot.get("bbox") if slot else None
            slot_page = int(slot.get("page") or page_no) if slot else page_no
            found.append(_finding(
                field, "figure_placeholder", "warn", 87,
                _excerpt(text, match.start()), text,
                "正文仍留配图占位 %s，需对照原页确认配图与归属" % slot_name,
                page_no=slot_page, bbox=bbox, meta={"slot": slot_name}))
        for match in _ASSET_REF_RE.finditer(text):
            image_id = match.group(1)
            if image_id and image_id not in image_ids:
                found.append(_finding(
                    field, "figure_ref_missing", "warn", 86,
                    _excerpt(text, match.start()), text,
                    "正文引用了不存在的配图资产 %s" % image_id, page_no=page_no))
        for match in _REL_IMAGE_RE.finditer(text):
            ref = match.group(1).strip()
            if ref and not ref.startswith(("/static/", "asset://", "data:", "http://", "https://")):
                found.append(_finding(
                    field, "figure_ref_missing", "warn", 82,
                    _excerpt(text, match.start()), text,
                    "正文仍留相对图片路径「%s」，未落盘成资产" % ref[:80],
                    page_no=page_no))
    option_ids = set()
    for option in document.get("options") or []:
        if isinstance(option, dict):
            for image_id in option.get("image_ids") or []:
                option_ids.add(str(image_id or ""))
    for item in images:
        image_id = str(item.get("id") or "")
        uri = str(item.get("uri") or "")
        role = str(item.get("role") or "stem")
        if not uri or not uri.startswith(_URI_PREFIXES):
            found.append(_finding(
                "figure", "figure_uri_invalid", "warn", 84,
                _excerpt(uri or image_id), uri or image_id,
                "配图资产 %s 的地址为空或不在允许目录" % (image_id or "?"),
                page_no=page_no, meta={"image_id": image_id}))
        if "bbox" in item and item.get("bbox") is not None and not _valid_bbox(item.get("bbox")):
            found.append(_finding(
                "figure", "figure_bbox_invalid", "warn", 80,
                _excerpt(str(item.get("bbox"))), str(item.get("bbox")),
                "配图 %s 记录的 bbox 非法" % (image_id or "?"),
                page_no=page_no, meta={"image_id": image_id}))
        if not image_id:
            continue
        if role == "stem":
            used = f"asset://{image_id}" in joined or image_id in joined
        elif role == "option":
            used = image_id in option_ids or f"asset://{image_id}" in joined
        elif role == "solution":
            solution = str(document.get("solution") or "")
            used = f"asset://{image_id}" in solution or image_id in solution
        else:
            used = True
        if not used:
            found.append(_finding(
                "figure", "figure_detached", "warn", 72,
                _excerpt(image_id), image_id,
                "配图 %s（role=%s）未在题干/选项/解析中被引用，疑似 detached 图"
                % (image_id, role), page_no=page_no, meta={"image_id": image_id}))
    if placeholder_count:
        unmatched_slots = bool(slots) and len(slots) != placeholder_count
        missing_images = not slots and len(images) < placeholder_count
        if unmatched_slots or missing_images:
            found.append(_finding(
                "figure", "figure_count_mismatch", "warn", 84,
                "待补图位 %d 个 / 版面记录 %d 个 / 已挂配图 %d 张"
                % (placeholder_count, len(slots), len(images)), "",
                "配图占位与源结果图片数量/位置对不上", page_no=page_no,
                meta={"placeholders": placeholder_count, "slots": len(slots),
                      "images": len(images)}))
    crops = route.get("mineru_figure_crops")
    if isinstance(crops, dict) and int(crops.get("placeholders_unmatched") or 0) > 0:
        found.append(_finding(
            "figure", "figure_count_mismatch", "warn", 84,
            "待补图位 %s 个未匹配" % crops.get("placeholders_unmatched"), "",
            "配图占位与版面图片记录数量/编号对不上", page_no=page_no,
            meta={"crops": {key: crops.get(key) for key in
                            ("placeholders_resolved", "placeholders_unmatched",
                             "cropped", "fallback")}}))
    return found


def detect_document(document: Any, *, pending_id: str = "", route: dict[str, Any] | None = None,
                    page_no: int = 1) -> list[dict[str, Any]]:
    """一道题 → 疑点清单（未截断；调用方按优先级取前 N 项）。"""
    if not isinstance(document, dict):
        return []
    route = route if isinstance(route, dict) else {}
    question_no = _question_number(document)
    found: list[dict[str, Any]] = []
    for item in _formula_findings(document, page_no):
        found.append(item)
    found.extend(_answer_findings(document, question_no, page_no))
    found.extend(_figure_findings(document, route, page_no))
    reasons = ingest_quality.question_reasons(document)
    reason_map = {
        "空题干": ("stem", "empty_stem", 86, "题干为空，无法核对"),
        "连续空选项": ("options", "option_missing", 80, "连续空选项"),
        "掉变量句式": ("stem", "missing_variable", 78, "出现疑似掉变量句式"),
        "内联小图多但无公式": ("stem", "inline_figure_mismatch", 70,
                              "内联小图多但没有任何公式"),
        "公式图未补": ("stem", "formula_placeholder", 90, "题面/选项/解析仍有公式图占位"),
        "长文无符号": ("stem", "garbled_stem", 65, "题干很长却没有任何数学符号，疑似乱码/错题"),
    }
    existing = {(item["field"], item["kind"]) for item in found}
    for reason in reasons:
        row = reason_map.get(reason)
        if row is None:
            continue
        field, kind, score, text_reason = row
        if (field == "stem" or field == "options") and (field, kind) in existing:
            continue
        text = str(document.get(field) or document.get("stem") or "")
        found.append(_finding(field, kind, "warn", score, _excerpt(text), text,
                              text_reason, page_no=page_no))
    if ingest_quality.is_placeholder(document):
        found.append(_finding(
            "stem", "placeholder_unfilled", "warn", 88,
            _excerpt(str(document.get("stem") or "")), str(document.get("stem") or ""),
            "这道题仍是待识别/自动切题占位壳，未回填正文", page_no=page_no))
    for item in found:
        item["pending_id"] = str(pending_id or "")
        item["question_no"] = question_no
    return found


def detect_route(route: Any, items: Any = None) -> list[dict[str, Any]]:
    """批次 route 失败账/版面校验诊断 → 批次级或按题号归属的疑点。"""
    route = route if isinstance(route, dict) else {}
    item_by_no: dict[str, dict[str, Any]] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        question = item.get("question") if isinstance(item.get("question"), dict) else {}
        number = _question_number(question)
        if number:
            item_by_no[number] = item
    found: list[dict[str, Any]] = []
    for number in route.get("missing_question_nos") or []:
        key = str(number)
        item = item_by_no.get(key)
        row = _finding(
            "whole", "whole_missing", "warn", 84,
            "缺失第 %s 题" % key, "", "整卷识别结果里缺少第 %s 题" % key,
            page_no=int((item or {}).get("page_no") or 1),
            meta={"question_no": key})
        row["pending_id"] = str((item or {}).get("id") or "")
        row["question_no"] = key
        found.append(row)
    for entry in route.get("failures") or []:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("code") or "")
        step = str(entry.get("step") or "")
        reason = str(entry.get("reason") or "")
        number = str(entry.get("question_no") or "")
        if code == "whole_not_recognized" or "整卷 Markdown 没认出" in reason:
            item = item_by_no.get(number)
            row = _finding(
                "whole", "whole_missing", "warn", 86,
                _excerpt(reason), "", reason or "整卷漏切",
                page_no=int(entry.get("page_no") or (item or {}).get("page_no") or 1),
                meta={"question_no": number, "code": code})
            row["pending_id"] = str((item or {}).get("id") or "")
            row["question_no"] = number
            found.append(row)
        elif code in ("whole_answer_missing",):
            found.append(_finding("answer", "answer_empty", "warn", 78,
                                  _excerpt(reason), "", reason,
                                  page_no=int(entry.get("page_no") or 1),
                                  meta={"question_no": number, "code": code}))
        elif code in ("whole_backfill_rejected",):
            found.append(_finding("whole", "contract_rejected", "warn", 80,
                                  _excerpt(reason), "", reason,
                                  page_no=int(entry.get("page_no") or 1),
                                  meta={"question_no": number, "code": code}))
        elif (code and ("guard" in code or code.startswith("chain_"))) or step.startswith("自动切题"):
            found.append(_finding("whole", "guard_alert", "warn", 80,
                                  _excerpt(reason), "", reason,
                                  page_no=int(entry.get("page_no") or 1),
                                  meta={"step": step, "code": code}))
    for row in route.get("mineru_pages_rejected") or []:
        if not isinstance(row, dict):
            continue
        page_no = int(row.get("page") or 0)
        issues = "、".join(str(item) for item in (row.get("issues") or []))
        found.append(_finding(
            "whole", "page_rejected", "warn", 100,
            "第 %d 页：%s" % (page_no, issues or "版面校验未过"), "",
            "MinerU 版面块校验未过第 %d 页，该页结果不直接采信" % page_no,
            page_no=max(1, page_no), meta={"issues": list(row.get("issues") or [])}))
    validation = route.get("mineru_bundle_validation")
    if isinstance(validation, dict) and validation.get("ok") is False:
        found.append(_finding(
            "whole", "mineru_bundle_untrusted", "warn", 100,
            _excerpt(str(validation.get("reason") or "")), "",
            str(validation.get("reason") or "MinerU 原件绑定校验未通过"),
            meta={"status": validation.get("status")}))
    crops = route.get("mineru_figure_crops")
    if isinstance(crops, dict):
        fallback = int(crops.get("fallback") or 0)
        invalid = int(crops.get("invalid_bbox") or 0)
        if fallback or invalid:
            found.append(_finding(
                "figure", "figure_crop_fallback", "warn", 58,
                "裁剪成功 %s / 回退 %s / 非法 bbox %s"
                % (crops.get("cropped"), fallback, invalid), "",
                "部分配图未按版面 bbox 从原 PDF 裁出，已回退结果包原图",
                meta={"diag": {key: crops.get(key) for key in
                               ("refs", "cropped", "fallback", "invalid_bbox",
                                "failed", "source")}}))
    for item in found:
        item.setdefault("pending_id", "")
        item.setdefault("question_no", "")
    return found


def detect_batch(items: Any, route: Any = None) -> list[dict[str, Any]]:
    """整批题目 + route → 完整疑点清单。"""
    route = route if isinstance(route, dict) else {}
    found: list[dict[str, Any]] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        pending_id = str(item.get("id") or "")
        page_no = int(item.get("page_no") or 1)
        for row in detect_document(item.get("question"), pending_id=pending_id,
                                   route=route, page_no=page_no):
            found.append(row)
    found.extend(detect_route(route, items))
    return found


def select_findings(findings: list[dict[str, Any]], *, per_item: int = 5,
                    total: int = 20) -> list[dict[str, Any]]:
    """按可疑程度取前 N：单题上限 + 整批上限，保证不会把整卷送模型。"""
    ordered = sorted(
        enumerate(findings),
        key=lambda pair: (-int(pair[1].get("score") or 0), pair[0]))
    counts: dict[str, int] = {}
    picked: list[dict[str, Any]] = []
    for _index, row in ordered:
        if len(picked) >= max(0, int(total)):
            break
        key = str(row.get("pending_id") or "") or ("q:" + str(row.get("question_no") or ""))
        if counts.get(key, 0) >= max(0, int(per_item)):
            continue
        counts[key] = counts.get(key, 0) + 1
        picked.append(row)
    return picked
