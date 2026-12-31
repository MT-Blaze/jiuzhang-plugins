"""云端 AI OCR 结构化页级识别 + 跨页合并（参考 JudgePeach/math-question-bank 路线）。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考：``routes_import_batch.py::_vision_recognize``（每页原图直接送视觉模型、一页回
结构化 items）与 ``import_batch.py::_stitch_textbook``（跨页按题号续接）；本文件按九章
算子题型 / 选项数组 / 题目文档契约改写，并补题号缺失、空题干、选项不足等显式风险项。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, Callable

MAX_PAGE_TOKENS = 16384
REQUEST_TIMEOUT = 300
DEFAULT_CONCURRENCY = 4

_TYPE_ALIASES = {
    "single_choice": "single_choice",
    "single": "single_choice",
    "单选": "single_choice",
    "单选题": "single_choice",
    "single_choice_question": "single_choice",
    "multi_choice": "multiple_choice",
    "multiple_choice": "multiple_choice",
    "multiple": "multiple_choice",
    "多选": "multiple_choice",
    "多选题": "multiple_choice",
    "fill_in_blank": "fill_blank",
    "fill_blank": "fill_blank",
    "fill": "fill_blank",
    "blank": "fill_blank",
    "填空": "fill_blank",
    "填空题": "fill_blank",
    "detailed_answer": "solution",
    "detailed": "solution",
    "solution": "solution",
    "解答": "solution",
    "解答题": "solution",
    "proof": "proof",
    "证明": "proof",
    "证明题": "proof",
}
CHOICE_TYPES = ("single_choice", "multiple_choice")
_NUMBER_RE = re.compile(r"\d{1,3}")
_OPTION_PREFIX_RE = re.compile(r"^\s*[（(]?\s*[A-HＡ-Ｈ]\s*[)）.．、:：]\s*")


def _concurrency() -> int:
    try:
        return max(1, min(8, int(os.environ.get("JZO_VISION_PAGE_CONCURRENCY",
                                               DEFAULT_CONCURRENCY))))
    except ValueError:
        return DEFAULT_CONCURRENCY


def _strip_fence(text: Any) -> str:
    value = str(text or "").strip()
    if value.startswith("```"):
        match = re.search(r"^```(?:json)?\s*([\s\S]*?)```\s*$", value, re.I)
        if match:
            value = match.group(1).strip()
    return value


def parse_items(content: Any) -> tuple[list[dict[str, Any]], str]:
    """模型回包 → (items 列表, 错误原因)；容忍代码块围栏与首尾说明。"""
    text = _strip_fence(content)
    if not text:
        return [], "云端返回空内容"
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
        except Exception:  # noqa: BLE001 - 继续尝试下一个候选切片
            continue
        if isinstance(data, dict):
            for key in ("items", "questions", "data"):
                rows = data.get(key)
                if isinstance(rows, list):
                    return ([row for row in rows if isinstance(row, dict)], "")
            if not data:
                return [], ""
            return [data], ""
        if isinstance(data, list):
            return ([row for row in data if isinstance(row, dict)], "")
    return [], "JSON 解析失败"


def _infer_type(raw_type: Any, options: list[dict[str, str]],
                answer: str, stem: str) -> tuple[str, str]:
    text = str(raw_type or "").strip()
    key = re.sub(r"\s+", "", text).lower()
    mapped = _TYPE_ALIASES.get(key) or _TYPE_ALIASES.get(text)
    if mapped:
        return mapped, ""
    if options:
        letters = [ch for ch in re.findall(r"[A-H]", answer.upper())]
        kind = "multiple_choice" if len(set(letters)) >= 2 else "single_choice"
        return kind, "题型缺失或无法识别，已按选项结构推断为 %s" % kind
    if re.search(r"_{2,}|\\fillin|（\s*）|\(\s*\)", stem):
        return "fill_blank", "题型缺失或无法识别，已按作答空位推断为填空"
    return "solution", "题型缺失或无法识别，已按解答题处理"


def normalize_options(raw: Any) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    if isinstance(raw, dict):
        items = [{"key": key, "content": value} for key, value in raw.items()]
    else:
        items = raw if isinstance(raw, list) else []
    for index, entry in enumerate(items):
        key = ""
        content = ""
        if isinstance(entry, dict):
            key = str(entry.get("key") or entry.get("label") or "").strip().upper()
            content = str(entry.get("content") or entry.get("text") or entry.get("value")
                          or "").strip()
        else:
            content = str(entry or "").strip()
        if not content:
            continue
        if not key:
            key = chr(ord("A") + index)
        content = _OPTION_PREFIX_RE.sub("", content, count=1).strip()
        if key and content:
            options.append({"key": key, "content": content})
    return options


def normalize_item(raw: dict[str, Any], page_no: int) -> dict[str, Any]:
    """一页里的一条模型 item → 中间记录（保留原题号字符串 + 数字题号 + 风险项）。"""
    stem = str(raw.get("stem") or raw.get("content") or "").strip()
    raw_options = raw.get("options")
    options_explicit = bool(
        isinstance(raw_options, list) and raw_options
        and all(isinstance(entry, dict) and str(entry.get("key") or "").strip()
                for entry in raw_options))
    options = normalize_options(raw_options)
    answer = str(raw.get("answer") or "").strip()
    solution = str(raw.get("analysis") or raw.get("solution") or raw.get("解析")
                   or "").strip()
    raw_no = raw.get("paper_question_no")
    if raw_no is None or str(raw_no).strip() == "":
        raw_no = raw.get("question_no") if raw.get("question_no") is not None else raw.get("no")
    paper_no = str(raw_no if raw_no is not None else "").strip()
    match = _NUMBER_RE.search(paper_no)
    number = int(match.group()) if match else 0
    kind, type_risk = _infer_type(raw.get("question_type") or raw.get("type"),
                                  options, answer, stem)
    risks: list[str] = []
    if type_risk:
        risks.append(type_risk)
    if not stem:
        risks.append("题干为空")
    if kind in CHOICE_TYPES and len(options) < 2:
        risks.append("选择题选项不足（仅 %d 项）" % len(options))
    figures = raw.get("figures")
    return {
        "number": number,
        "paper_question_no": paper_no,
        "type": kind,
        "stem": stem,
        "options": options,
        "options_explicit": options_explicit,
        "answer": answer,
        "solution": solution,
        "figures": [str(item) for item in figures] if isinstance(figures, list) else [],
        "score": raw.get("score") or 0,
        "continues_next": bool(raw.get("continues_next") or False),
        "page_no": int(page_no),
        "pages": [int(page_no)],
        "risks": risks,
        "synthetic": False,
        "difficulty": str(raw.get("difficulty") or "").strip(),
    }


def _append_text(previous: str, incoming: str) -> str:
    left, right = str(previous or "").strip(), str(incoming or "").strip()
    if not left:
        return right
    if not right or right in left:
        return left
    # 同一题在题目页/答案解析页重复出现：若一份是另一份的前缀（短版+完整版），取更完整的那份，
    # 不要把同一段题干拼两遍。
    if left in right:
        return right
    return left + "\n\n" + right


def _merge_options(previous: list[dict[str, str]],
                   incoming: list[dict[str, str]],
                   *, shift_unkeyed: bool = False) -> list[dict[str, str]]:
    merged = [dict(item) for item in previous]
    by_key = {item["key"]: item for item in merged}
    known_contents = {str(item.get("content") or "").strip() for item in merged}
    offset = 0
    if shift_unkeyed and merged:
        keys = [item.get("key") or "" for item in merged]
        if keys == [chr(ord("A") + index) for index in range(len(keys))]:
            offset = len(keys)
    for option in incoming:
        key = str(option.get("key") or "").upper()
        content = str(option.get("content") or "").strip()
        if not key or not content:
            continue
        if content in known_contents:
            continue
        if offset:
            key = chr(ord("A") + offset)
            offset += 1
        existing = by_key.get(key)
        if existing is None:
            item = {"key": key, "content": content}
            merged.append(item)
            by_key[key] = item
            known_contents.add(content)
        elif not existing.get("content"):
            existing["content"] = content
            known_contents.add(content)
        elif content not in existing["content"]:
            existing["content"] = existing["content"] + "\n" + content
            known_contents.add(content)
    merged.sort(key=lambda row: row.get("key") or "")
    return merged


def _merge_into(previous: dict[str, Any], incoming: dict[str, Any],
                risk: str = "", *, continuation: bool = False) -> None:
    """合并同题片段；跨页续写（continuation）允许纠正模型把解析续写放进 stem 的情况。"""
    if continuation:
        incoming = dict(incoming)
        in_stem = str(incoming.get("stem") or "").strip()
        in_solution = str(incoming.get("solution") or "").strip()
        if in_stem and not in_solution and str(previous.get("solution") or "").strip():
            # 上一题已经有解析，后续页的纯文本续写只能接在解析后面，不能塞进题干。
            incoming["stem"] = ""
            incoming["solution"] = in_stem
        if not str(incoming.get("stem") or "").strip() and (
                str(incoming.get("solution") or "").strip()
                or str(incoming.get("answer") or "").strip()):
            # 纯续写片段本来就没有题干，不继承「题干为空」这条假风险。
            incoming["risks"] = [
                item for item in incoming.get("risks") or []
                if item != "题干为空"]
    previous["stem"] = _append_text(previous.get("stem"), incoming.get("stem"))
    previous["solution"] = _append_text(previous.get("solution"),
                                        incoming.get("solution"))
    old_answer = str(previous.get("answer") or "").strip()
    new_answer = str(incoming.get("answer") or "").strip()
    if new_answer and new_answer != old_answer:
        previous["answer"] = (old_answer + "\n" + new_answer).strip() \
            if old_answer else new_answer
    previous["options"] = _merge_options(
        previous.get("options") or [], incoming.get("options") or [],
        shift_unkeyed=not bool(incoming.get("options_explicit")))
    for figure in incoming.get("figures") or []:
        if figure not in previous["figures"]:
            previous["figures"].append(figure)
    if not previous.get("type") and incoming.get("type"):
        previous["type"] = incoming["type"]
    if not previous.get("paper_question_no") and incoming.get("paper_question_no"):
        previous["paper_question_no"] = incoming["paper_question_no"]
    if not previous.get("difficulty") and incoming.get("difficulty"):
        previous["difficulty"] = incoming["difficulty"]
    previous["pages"] = list(dict.fromkeys(
        list(previous.get("pages") or []) + list(incoming.get("pages") or [])))
    previous["continues_next"] = bool(incoming.get("continues_next"))
    if risk and risk not in previous["risks"]:
        previous["risks"].append(risk)
    for item in incoming.get("risks") or []:
        if item not in previous["risks"]:
            previous["risks"].append(item)


def merge_page_items(pages: list[tuple[int, list[dict[str, Any]]]]
                     ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """多页 items 按 paper_question_no 合并；缺题号/空题干显式记风险不静默丢题。"""
    merged: list[dict[str, Any]] = []
    by_number: dict[int, dict[str, Any]] = {}
    stats: dict[str, Any] = {
        "pages": len(pages or []), "pages_without_items": [],
        "raw_items": 0, "merged_items": 0, "cross_page_merges": 0,
        "unknown_number_items": 0, "empty_stem": 0,
        "choice_missing_options": 0, "risk_items": 0,
    }
    ordered_pages = sorted(
        ((int(page_no), items) for page_no, items in (pages or [])),
        key=lambda pair: pair[0])
    for page_no, raw_items in ordered_pages:
        rows = [normalize_item(raw, page_no) for raw in (raw_items or [])
                if isinstance(raw, dict)]
        stats["raw_items"] += len(rows)
        if not rows:
            stats["pages_without_items"].append(page_no)
            continue
        for item in rows:
            number = int(item["number"])
            previous = merged[-1] if merged else None
            if (previous is not None and previous.get("continues_next")
                    and number != previous.get("number") and number > 0):
                note = "标记为跨页续题，但下一页未给出相同题号，已按独立题目保留"
                if note not in previous["risks"]:
                    previous["risks"].append(note)
                previous["continues_next"] = False
            if number > 0:
                target = by_number.get(number)
                if target is not None:
                    later_page = page_no > max(target.get("pages") or [page_no])
                    is_cont = bool(target.get("continues_next") or later_page)
                    risk = "题号 %d 重复出现，已合并为同题" % number
                    if is_cont and later_page:
                        stats["cross_page_merges"] += 1
                        risk = ""
                    _merge_into(target, item, risk=risk, continuation=later_page)
                    continue
                if (previous is not None and previous.get("continues_next")
                        and number == previous.get("number")):
                    _merge_into(previous, item, continuation=True)
                    by_number[number] = previous
                    stats["cross_page_merges"] += 1
                    continue
                merged.append(item)
                by_number[number] = item
                continue
            # 题号缺失：上一题明确标记跨页续接才并入；纯解析续写片段（无题干）默认
            # 接在上一道真题后面；否则独立保留并标风险，绝不静默丢。
            pure_continuation = (
                not str(item.get("stem") or "").strip()
                and bool(str(item.get("solution") or "").strip()
                         or str(item.get("answer") or "").strip()))
            if previous is not None and previous.get("continues_next"):
                stats["cross_page_merges"] += 1
                _merge_into(previous, item,
                            risk="" if pure_continuation else "缺题号内容已续接到上一题",
                            continuation=True)
                continue
            target = previous if (previous is not None
                                  and int(previous.get("number") or 0) > 0) else None
            if target is None and pure_continuation:
                target = next((row for row in reversed(merged)
                               if int(row.get("number") or 0) > 0), None)
            if target is not None and pure_continuation and (
                    page_no >= max(target.get("pages") or [page_no])):
                stats["cross_page_merges"] += 1
                _merge_into(target, item, continuation=True)
                continue
            item["risks"].append("本页有题目但模型未给出原题号，已单独保留待人工核对")
            item["synthetic"] = True
            merged.append(item)
            stats["unknown_number_items"] += 1
    stats["merged_items"] = len(merged)
    for item in merged:
        if not str(item.get("stem") or "").strip():
            stats["empty_stem"] += 1
        if (item.get("type") in CHOICE_TYPES
                and len(item.get("options") or []) < 2):
            stats["choice_missing_options"] += 1
        if item.get("risks"):
            stats["risk_items"] += 1
    return merged, stats


_INSTRUCTION_RE = re.compile(
    r"解答时要求|必要的文字说明|证明过程|演算步骤|注意事项|考试时间|满分\s*\d+\s*分"
    r"|本试卷|答卷前|考生注意|答卷要求")
_SUBPART_NO_RE = re.compile(r"^[（(]?\s*(?:[ivx]+|Ⅰ|Ⅱ|Ⅲ|Ⅳ|V|X|\d{1,2})\s*[)）]?$")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_WORD_RE = re.compile(r"[A-Za-z]{2,}")


def _match_tokens(text: Any) -> set[str]:
    raw = str(text or "")
    tokens = {word.lower() for word in _WORD_RE.findall(raw)}
    for run in _CJK_RUN_RE.findall(raw):
        for index in range(len(run) - 1):
            tokens.add(run[index:index + 2])
    return tokens


def fold_orphan_items(merged: list[dict[str, Any]]) -> dict[str, Any]:
    """无题号/小问号伪题（答案解析页产物）归并回对应真题，绝不把全卷题数撑大。

    - 纯说明文字（「解答时要求写出必要的文字说明…」）直接丢弃；
    - 其余按词元重合度匹配最相近的真题：小问续段并入 stem，解析/答案并入 solution/answer；
    - 匹配不到时并入最近一道真题的 solution 并留风险提示（不新建题）。
    """
    report: dict[str, Any] = {
        "folded": 0, "dropped_instructions": 0,
        "folded_items": [], "unmatched": [],
    }
    real = [item for item in merged if int(item.get("number") or 0) > 0]
    if not real:
        return report
    real_tokens = [
        _match_tokens(" ".join(
            [str(item.get("stem") or ""), str(item.get("solution") or ""),
             str(item.get("answer") or "")]
            + [str(option.get("content") or "") for option in item.get("options") or []
               if isinstance(option, dict)]))
        for item in real
    ]
    kept: list[dict[str, Any]] = []
    for item in merged:
        if int(item.get("number") or 0) > 0:
            kept.append(item)
            continue
        stem = str(item.get("stem") or "").strip()
        solution = str(item.get("solution") or "").strip()
        answer = str(item.get("answer") or "").strip()
        if (_INSTRUCTION_RE.search(stem) and len(stem) <= 120
                and not solution and not answer):
            report["dropped_instructions"] += 1
            continue
        tokens = _match_tokens(stem + "\n" + solution + "\n" + answer)
        best_index = -1
        best_score = 0
        for index, pool in enumerate(real_tokens):
            score = len(tokens & pool)
            if score > best_score:
                best_score = score
                best_index = index
        if best_index < 0 or best_score < 2:
            target = real[-1]
            report["unmatched"].append(stem[:40])
            note = "无题号解析/片段未能确认归属，已暂并入最后一题待人工核对"
            if note not in target["risks"]:
                target["risks"].append(note)
        else:
            target = real[best_index]
        paper = str(item.get("paper_question_no") or "").strip()
        subpart = bool(_SUBPART_NO_RE.match(paper)) and not answer and not solution \
            and len(stem) <= 160
        if subpart:
            target["stem"] = _append_text(target.get("stem"), stem)
        else:
            target["solution"] = _append_text(
                target.get("solution"), solution or stem)
            if not str(target.get("answer") or "").strip() and answer:
                target["answer"] = answer
        for figure in item.get("figures") or []:
            if figure not in target["figures"]:
                target["figures"].append(figure)
        target["pages"] = list(dict.fromkeys(
            list(target.get("pages") or []) + list(item.get("pages") or [])))
        report["folded"] += 1
        report["folded_items"].append({
            "to": str(target.get("paper_question_no") or target.get("number") or ""),
            "part": "stem" if subpart else "solution",
            "excerpt": stem[:40],
        })
    merged[:] = kept
    return report


async def _recognize_once(client: Any, page_no: int, total_pages: int,
                          image: str) -> list[dict[str, Any]]:
    from .vision_prompts import build_messages
    system, user = build_messages(page_no=page_no, total_pages=total_pages)
    result = await client.chat_completion(
        system_prompt=system, user_message=user, temperature=0.2,
        max_tokens=MAX_PAGE_TOKENS, images=[image], task="ocr",
        spot="第 %d 页" % page_no,
    )
    items, error = parse_items(result.get("content"))
    if error:
        raise ValueError(error)
    return items


async def recognize_pages(page_images: list[dict[str, Any]], binding: Any,
                          data_url_fn: Callable[[dict[str, Any]], str],
                          on_progress: Callable[[str], None] | None = None
                          ) -> tuple[list[tuple[int, list[dict[str, Any]]]],
                                     list[dict[str, Any]]]:
    """逐页原图 → 视觉模型 → 每页结构化 items；页间并发有界。"""
    from ...ai.platform.client import OpenAICompatibleProvider
    client = OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=REQUEST_TIMEOUT, label=binding.name)
    entries = [entry for entry in (page_images or []) if isinstance(entry, dict)]
    semaphore = asyncio.Semaphore(_concurrency())
    done = {"count": 0}

    async def one(entry: dict[str, Any]) -> tuple[int, list[dict[str, Any]], str]:
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            return 0, [], "页码无效"
        image = data_url_fn(entry)
        if page_no <= 0 or not image:
            return page_no, [], "页图缺失或超限"
        async with semaphore:
            last = ""
            for _attempt in range(2):
                try:
                    items = await _recognize_once(client, page_no, len(entries), image)
                    return page_no, items, ""
                except Exception as exc:  # noqa: BLE001 - 单页失败记录后重试一次
                    last = str(exc)[:300]
            return page_no, [], last or "云端识别失败"

    tasks = [asyncio.create_task(one(entry)) for entry in entries]
    pages: list[tuple[int, list[dict[str, Any]]]] = []
    failures: list[dict[str, Any]] = []
    for task in asyncio.as_completed(tasks):
        page_no, items, error = await task
        done["count"] += 1
        if error:
            failures.append({"page_no": page_no, "reason": error})
        else:
            pages.append((page_no, items))
        if on_progress is not None:
            try:
                on_progress("云端 AI 结构化识别中：%d/%d 页" % (done["count"], len(tasks)))
            except Exception:  # noqa: BLE001 - 进度写不进去不打断识别
                pass
    pages.sort(key=lambda pair: pair[0])
    return pages, failures


__all__ = [
    "CHOICE_TYPES", "MAX_PAGE_TOKENS", "fold_orphan_items", "merge_page_items",
    "normalize_item", "normalize_options", "parse_items", "recognize_pages",
]
