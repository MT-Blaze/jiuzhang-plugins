"""云端 AI OCR 整卷：原卷页图逐页送云端视觉模型转写 → 合并整卷 Markdown → 拆题回填。

参考 MathBank 4.0「整页识图 → 按页合并 → 整卷拆题」的 AI 云端 OCR 链路：
- 页图不再先本地 OCR/版面模型切块，直接整页交云端视觉模型转写为 Markdown + LaTeX；
- 每页结果以 ``<!-- JZO_PDF_PAGE:N -->`` 标记合并，跨页题目由整卷拆题统一处理；
- 拆题/提取/校验/知识点复用 ``ai_backfill``（与 MinerU 整卷同一条），答案区原文
  复用 ``intake.solutions`` 兜底；失败逐页记录、绝不编题；
- 全程本地不加载任何 OCR/VLM 模型，算力在 API 配置里指派的「视觉识别(OCR)」账号。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
from typing import Any, Callable

from ...ai.platform import center as ai_center
from ...ai.platform.client import OpenAICompatibleProvider
from ...pending import assets
from . import ai_backfill, mineru_split, shared as recognize_shared, whole_text

PAGE_MARKER = "<!-- JZO_PDF_PAGE:%d -->"
MAX_PAGE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 300
CONCURRENCY = 4
STEP = "识别·云端 AI OCR（整卷）"

PAGE_SYSTEM_PROMPT = r"""你是数学试卷整页转写助手。看一张试卷页图，把整页内容**逐字**转写成 Markdown + LaTeX。
要求：
1. 只输出转写正文，不要解释，不要用代码块包裹。
2. 保留原卷题号（如 1. 2. 或 一、选择题）、题干、选项（A/B/C/D 各占一行）、答案与解析（原图印了才抄，没印就留空）。
3. 公式写成 $...$ 或 $$...$$；表格用 Markdown 竖线表或 HTML 表格。
4. 卷头、注意事项、页脚页码照抄；看不清的字写 [无法辨认]，绝不补写、不编造、不自行解题。
5. 原图有配图时在原来位置写 ![]() 占位并在下一行用 [图: 简短描述] 标注，不要描述成正文。"""

_FENCE = re.compile(r"^```(?:\w+)?\s*|\s*```$", re.M)

# 每页并发上限（环境变量可调，1–8）
def _concurrency() -> int:
    import os

    try:
        return max(1, min(8, int(os.environ.get("JZO_VISION_PAGE_CONCURRENCY", CONCURRENCY))))
    except ValueError:
        return CONCURRENCY


def available(engine: Any) -> bool:
    """当前识别选择是否走云端 AI OCR 整卷（auto → [auto] 默认座，或显式 cloud_vision）。"""
    from .. import registry
    from . import router as recognize_router

    picked = recognize_router.normalize_engine(engine)
    if picked == recognize_router.RECOGNIZE_AUTO:
        seat = registry.auto_seats().get("auto_image_seat") or ""
        if not seat:
            return False
        picked = recognize_router.normalize_engine(seat)
    if picked != "cloud_vision":
        return False
    entry = registry.entry_state(picked, probe_hardware=False)
    return bool(entry and entry.get("enabled", True) and entry.get("state") == "ready")


def _page_data_url(entry: dict[str, Any]) -> str:
    name = str(entry.get("name") or "").strip()
    if not name:
        return ""
    try:
        raw = assets.asset_path(name).read_bytes()
    except Exception:  # noqa: BLE001 - 页图不在就不出网
        return ""
    if not raw or len(raw) > MAX_PAGE_BYTES:
        return ""
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp"}.get(suffix, "image/png")
    return "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii"))


def _clean(text: Any) -> str:
    value = str(text or "").strip()
    return _FENCE.sub("", value).strip()


async def _transcribe_once(client: OpenAICompatibleProvider, page_no: int, image: str) -> str:
    result = await client.chat_completion(
        system_prompt=PAGE_SYSTEM_PROMPT,
        user_message="请把第 %d 页整页逐字转写成 Markdown + LaTeX。" % page_no,
        temperature=0.0, max_tokens=8000, images=[image],
        task="ocr", spot="第 %d 页" % page_no,
    )
    return _clean(result.get("content"))


async def transcribe_pages(page_images: list[dict[str, Any]], binding: Any,
                           on_progress: Callable[[str], None] | None = None
                           ) -> tuple[list[tuple[int, str]], list[dict[str, Any]]]:
    """逐页整页转写；页间并发有界。返回 ([(页码, 文本)], 失败清单)。"""
    client = OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=REQUEST_TIMEOUT, label=binding.name)
    entries = [entry for entry in (page_images or []) if isinstance(entry, dict)]
    semaphore = asyncio.Semaphore(_concurrency())
    done = {"count": 0}

    async def one(entry: dict[str, Any]) -> tuple[int, str, str]:
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            return 0, "", "页码无效"
        image = _page_data_url(entry)
        if page_no <= 0 or not image:
            return page_no, "", "页图缺失或超限"
        async with semaphore:
            last = ""
            for attempt in range(2):
                try:
                    text = await _transcribe_once(client, page_no, image)
                    if text:
                        return page_no, text, ""
                    last = "云端返回空文本"
                except Exception as exc:  # noqa: BLE001 - 单页失败记录后重试一次
                    last = str(exc)[:300]
            return page_no, "", last or "云端转写失败"

    tasks = [asyncio.create_task(one(entry)) for entry in entries]
    pages: list[tuple[int, str]] = []
    failures: list[dict[str, Any]] = []
    for task in asyncio.as_completed(tasks):
        page_no, text, error = await task
        done["count"] += 1
        if text:
            pages.append((page_no, text))
        else:
            failures.append({"page_no": page_no, "reason": error or "云端转写失败"})
        if on_progress is not None:
            try:
                on_progress("云端 AI OCR 整页转写中：%d/%d 页" % (done["count"], len(tasks)))
            except Exception:  # noqa: BLE001 - 进度写不进去不打断识别
                pass
    pages.sort(key=lambda item: item[0])
    return pages, failures


def merge_markdown(pages: list[tuple[int, str]]) -> str:
    blocks = []
    for page_no, text in pages:
        blocks.append((PAGE_MARKER % page_no) + "\n" + str(text or "").strip())
    return "\n\n".join(blocks).strip()


def _page_of_number(number: int, pages: list[tuple[int, str]]) -> int:
    pattern = re.compile(r"(?:^|\n)\s*(?:#{1,4}\s*)?%d\s*[.．、]" % number)
    for page_no, text in pages:
        if pattern.search(text or ""):
            return page_no
    return 1


async def run(batch_id: str, name: str, data: bytes,
              page_images: list[dict[str, Any]], route: dict[str, Any], *,
              on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """整卷云端 AI OCR：页图 → Markdown → AI 拆题回填。route 原地更新并返回 outcome。"""
    from .. import answer_extract
    from ..intake import solutions as intake_solutions
    from ..intake import text as intake_text
    from . import mineru_whole as whole

    binding = ai_center.resolve_task("ocr")
    if not getattr(binding, "is_configured", False):
        reason = "「视觉识别(OCR)」还没指派可用模型，云端 AI OCR 整卷不可用"
        route["note"] = reason
        route.setdefault("failures", []).append({
            "file": name, "page_no": 0, "step": STEP, "reason": reason,
            "detail": reason, "retryable": True})
        return {"ok": False, "filled": 0, "detail": reason}

    pages, failures = await transcribe_pages(page_images, binding, on_progress)
    for failure in failures:
        page_no = int(failure.get("page_no") or 0)
        route.setdefault("failures", []).append({
            "file": name, "page_no": page_no, "step": STEP,
            "reason": "第 %d 页云端转写失败：%s" % (page_no, failure.get("reason") or "原因不明"),
            "detail": str(failure.get("reason") or "")[:4000], "retryable": True})
    if not pages:
        reason = "云端 AI OCR 没有转写成功任何一页"
        route["note"] = reason
        return {"ok": False, "filled": 0, "detail": reason}

    markdown = merge_markdown(pages)
    whole_text.stash(route, markdown, sha=hashlib.sha256(bytes(data)).hexdigest())
    parsed, tail = whole.split_with_tail_kinds(markdown)
    local_by_number = {number: (block, section) for number, block, section in parsed}
    local_kinds = {number: section for number, _block, section in parsed}
    expected = sorted(set(local_by_number))

    entries: dict[int, Any] = {}
    backfill_notes: list[str] = []
    if tail:
        paper_max = max(expected) if expected else 0
        kinds = {
            number: ("solution" if section in ("solution", "proof")
                     else "choice" if section in ("single_choice", "multiple_choice")
                     else "fill" if section == "fill_blank" else "")
            for number, _block, section in parsed}
        entries = intake_solutions.parse(
            tail, detailed=True, conflicts=backfill_notes,
            max_no=paper_max or 99, kinds=kinds)

    ai_result = await ai_backfill.extract(
        markdown, expected_numbers=expected, local_kinds=local_kinds,
        route=route, label=batch_id)
    ai_records = ai_result.get("records") or {}
    route["ai_backfill"] = {
        "mode": ai_result.get("mode"), "chunks": ai_result.get("chunks", 0),
        "calls": ai_result.get("calls", 0), "accepted": sorted(ai_records),
        "rejected": {str(no): reasons for no, reasons
                     in (ai_result.get("rejected") or {}).items()},
        "errors": list(ai_result.get("errors") or [])[:40],
        "warnings": list(ai_result.get("warnings") or [])[:80],
        "answer_coverage": ai_result.get("answer_coverage") or {},
    }
    work_numbers = sorted(ai_records)
    route["markdown_questions"] = work_numbers
    route["ai_whole"] = {"pages": len(pages), "failed_pages": [f.get("page_no") for f in failures],
                         "mode": ai_result.get("mode"), "accepted": len(work_numbers)}
    saved_numbers: list[int] = []
    for number in work_numbers:
        record = ai_records[number]
        section = str(record.get("type") or "")
        try:
            document, _option_refs, _stem_refs = ai_backfill.build_base(record, number, section)
            entry = ai_backfill.entry_of(record)
        except Exception as exc:  # noqa: BLE001 - 单题构建失败只丢这一道
            route.setdefault("failures", []).append({
                "file": name, "page_no": 0, "step": ai_backfill.STEP,
                "reason": "第 %d 题 AI 结果构建文档失败：%s" % (number, str(exc)[:160]),
                "detail": "", "retryable": False})
            continue
        notes: list[str] = []
        if entry is not None:
            intake_text.apply_entry(document, entry, notes)
            local_entry = entries.get(number)
            if (answer_extract.answer_is_empty(document) and local_entry is not None
                    and str(getattr(local_entry, "answer", "") or "").strip()):
                intake_text.apply_entry(document, local_entry, notes)
                if not answer_extract.answer_is_empty(document):
                    answer_extract.mark_answer_source(document, answer_extract.ANSWER_FROM_ORIGINAL)
        important = [note for note in notes if "已按题干规则修复" not in str(note)]
        if important:
            route.setdefault("ai_backfill_warnings", []).extend(
                "第 %d 题：%s" % (number, note) for note in important[:40])
        page_no = _page_of_number(number, pages)
        failure: list[str] = []
        if recognize_shared.save_back({"page_no": page_no}, document, batch_id,
                                      "ingest.ai_whole", failure):
            whole_text.mark(route, number, "whole")
            saved_numbers.append(number)
        else:
            route.setdefault("failures", []).append({
                "file": name, "page_no": page_no, "step": STEP,
                "reason": "第 %d 题回填失败（待审池写入被拒，契约校验没过）" % number,
                "detail": failure[0] if failure else "", "retryable": False})

    total = len(work_numbers)
    filled = len(saved_numbers)
    route["whole_questions"] = total
    route["persisted_questions"] = filled
    route["missing_question_nos"] = sorted(set(expected) - set(saved_numbers))
    detail = "" if filled == total else "只有 %d/%d 道回来了" % (filled, total)
    return {"ok": filled > 0, "attempted": total, "filled": filled,
            "whole": True, "pages": len(pages), "detail": detail,
            "missing_question_nos": route["missing_question_nos"]}
