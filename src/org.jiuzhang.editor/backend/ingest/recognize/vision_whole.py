'云端 AI OCR 整卷：每页原图直接送视觉模型 → 页级结构化 items → 按题号合并 → 回填。'
from __future__ import annotations
import asyncio
import base64
import hashlib
import re
from typing import Any, Callable
from ...ai.platform import center as ai_center
from ...ai.platform.client import OpenAICompatibleProvider
from ...pending import assets
from . import shared as recognize_shared, whole_text
from .vision_pages import CHOICE_TYPES, fold_orphan_items, merge_page_items, recognize_pages
from . import vision_contract
PAGE_MARKER = "<!-- JZO_PDF_PAGE:%d -->"
MAX_PAGE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 300
CONCURRENCY = 4
STEP = "识别·云端 AI OCR（整卷）"
BBOX_STEP = STEP
# 旧版逐页转写成整卷 Markdown 的兜底提示词：只给 MinerU 坏页回退（mineru_badpages）用。
PAGE_SYSTEM_PROMPT = r"""你是数学试卷整页转写助手。看一张试卷页图，把整页内容**逐字**转写成 Markdown + LaTeX。
要求：
1. 只输出转写正文，不要解释，不要用代码块包裹。
2. 保留原卷题号（如 1. 2. 或 一、选择题）、题干、选项（A/B/C/D 各占一行）、答案与解析（原图印了才抄，没印就留空）。
3. 公式写成 $...$ 或 $$...$$；表格用 Markdown 竖线表或 HTML 表格。
4. 卷头、注意事项、页脚页码照抄；看不清的字写 [无法辨认]，绝不补写、不编造、不自行解题。
5. 原卷有配图（几何图、统计图、坐标图、示意图等）时，在配图原来位置的单独一行写
   `![图: 简短描述](bbox:x0,y0,x1,y1)`：x0,y0 是配图左上角、x1,y1 是配图右下角，
   用相对整页宽高的 0–1000 整数表示（左上角 0,0，右下角 1000,1000），框住配图本身、不含题干文字；
   不要写空括号 `![]()`，也不要在下一行另写 `[图: ...]`；题干里提到的表格（文字表格）仍按第 3 条用 Markdown/HTML 表格。"""
_FENCE = re.compile(r"^```(?:\w+)?\s*|\s*```$", re.M)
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
_BBOX_REF_RE = re.compile(
    r"^bbox:\s*(?:(\d{1,3}):\s*)?([0-9]{1,4}(?:\.[0-9]+)?)\s*,\s*"
    r"([0-9]{1,4}(?:\.[0-9]+)?)\s*,\s*([0-9]{1,4}(?:\.[0-9]+)?)\s*,\s*"
    r"([0-9]{1,4}(?:\.[0-9]+)?)$")
_TEXT_BBOX_RE = re.compile(r"!\[[^\]]*\]\(\s*(bbox:[^)\s]+)\s*\)")
def _parse_box_ref(ref: Any) -> tuple[int, tuple[float, float, float, float]] | None:
    """``bbox:[page:]x0,y0,x1,y1`` → (页码或 0, 归一化框)；坐标支持 0–1 与 0–1000 两种写法。"""
    match = _BBOX_REF_RE.match(str(ref or "").strip())
    if not match:
        return None
    try:
        page = int(match.group(1)) if match.group(1) else 0
        values = [float(match.group(i)) for i in range(2, 6)]
    except (TypeError, ValueError):
        return None
    top = max(values)
    if top <= 1.0:
        pass
    elif top <= 1000.0:
        values = [value / 1000.0 for value in values]
    else:
        return None
    x0, x1 = sorted((min(1.0, max(0.0, values[0])), min(1.0, max(0.0, values[2]))))
    y0, y1 = sorted((min(1.0, max(0.0, values[1])), min(1.0, max(0.0, values[3]))))
    if x1 - x0 < 0.02 or y1 - y0 < 0.02 or (x1 - x0) * (y1 - y0) > 0.9:
        return None
    return page, (x0, y0, x1, y1)
def _page_of_ref(ref: Any, pages: list[tuple[int, str]]) -> int:
    """bbox 引用出现在哪一页文本里（跨页题也能找到图所在页）；找不到给 0。"""
    needle = str(ref or "").strip()
    if not needle:
        return 0
    for page_no, text in pages or []:
        if needle in str(text or ""):
            return int(page_no)
    return 0
def _page_raw(page_images: list[dict[str, Any]], page_no: int) -> bytes:
    for entry in page_images or []:
        if not isinstance(entry, dict):
            continue
        try:
            if int(entry.get("page") or 0) != int(page_no):
                continue
        except (TypeError, ValueError):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        try:
            return assets.asset_path(name).read_bytes()
        except Exception:  # noqa: BLE001 - 页图不在就不裁
            continue
    return b""
def _crop_figure_bytes(raw: bytes, box: tuple[float, float, float, float]) -> bytes:
    """页图字节 + 归一化框 → 裁出的 PNG；太小/失败给空字节（不打断回填）。"""
    if not raw:
        return b""
    try:
        import io
        from PIL import Image
        page = Image.open(io.BytesIO(raw))
        page.load()
        if page.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            page = page.convert("RGB")
        width, height = page.size
        if width <= 0 or height <= 0:
            return b""
        x0, y0, x1, y1 = box
        left = max(0, int(round(x0 * width)))
        top = max(0, int(round(y0 * height)))
        right = min(width, int(round(x1 * width)))
        bottom = min(height, int(round(y1 * height)))
        if right - left < 24 or bottom - top < 24:
            return b""
        pad_x = min(30, max(8, int(round((right - left) * 0.03))))
        pad_y = min(30, max(8, int(round((bottom - top) * 0.03))))
        left, top = max(0, left - pad_x), max(0, top - pad_y)
        right, bottom = min(width, right + pad_x), min(height, bottom + pad_y)
        try:
            from ...ai.recognition import figure_frame
            gray = page.convert("L")
            left, top, right, bottom = figure_frame.expand_to_frame(
                gray, 160, width, height, left, top, right, bottom)
            left, top, right, bottom = figure_frame.pad_outer(
                width, height, left, top, right, bottom)
        except Exception:  # noqa: BLE001 - 方框线追不到就按留白后的框裁
            pass
        if right <= left or bottom <= top:
            return b""
        crop = page.crop((left, top, right, bottom))
        buffer = io.BytesIO()
        crop.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:  # noqa: BLE001 - 裁图失败保持纯文本，绝不打断回填
        return b""
def _crop_figure(page_images: list[dict[str, Any]], page_no: int,
                 box: tuple[float, float, float, float]) -> bytes:
    return _crop_figure_bytes(_page_raw(page_images, page_no), box)
def _question_bbox_refs(stem_refs: Any, option_refs: Any,
                        document: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    if isinstance(stem_refs, dict):
        refs.extend(str(ref) for ref in stem_refs.values()
                    if str(ref or "").startswith("bbox:"))
    if isinstance(option_refs, dict):
        for values in option_refs.values():
            refs.extend(str(ref) for ref in (values or [])
                        if str(ref or "").startswith("bbox:"))
    texts: list[str] = []
    for key in ("stem", "solution"):
        if isinstance(document.get(key), str):
            texts.append(document[key])
    for row in document.get("solutions") or []:
        if isinstance(row, dict) and isinstance(row.get("content"), str):
            texts.append(row["content"])
    answer = document.get("answer")
    if isinstance(answer, dict):
        for key in ("content", "final"):
            if isinstance(answer.get(key), str):
                texts.append(answer[key])
    for text in texts:
        refs.extend(_TEXT_BBOX_RE.findall(text))
    return list(dict.fromkeys(refs))
def _crop_package(refs: list[str], page_images: list[dict[str, Any]],
                  pages: list[tuple[int, str]] | None = None,
                  default_page: int = 0) -> dict[str, bytes]:
    """bbox 引用 → {ref: 裁剪 PNG}；页码优先取引用里带的，其次按出现在哪页，最后用题页。"""
    package: dict[str, bytes] = {}
    for ref in refs:
        parsed = _parse_box_ref(ref)
        if parsed is None:
            continue
        page, box = parsed
        if page <= 0:
            page = _page_of_ref(ref, pages or []) or int(default_page or 0)
        if page <= 0:
            continue
        data = _crop_figure(page_images, page, box)
        if data:
            package[ref] = data
    return package
# ---- 以下 transcribe_pages / merge_markdown 为 MinerU 坏页回退保留的旧兜底 ----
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
    """旧兜底：逐页整页转写成 Markdown；返回 ([(页码, 文本)], 失败清单)。"""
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
            for _attempt in range(2):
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
def _pages_text(pages: list[tuple[int, list[dict[str, Any]]]]
                ) -> list[tuple[int, str]]:
    """页级 items → [(页码, 合并文本)]，供 bbox 引用反查图所在页。"""
    rows: list[tuple[int, str]] = []
    for page_no, items in pages:
        chunks: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("stem", "analysis", "solution"):
                if isinstance(item.get(key), str):
                    chunks.append(item[key])
            for option in item.get("options") or []:
                if isinstance(option, dict) and isinstance(option.get("content"), str):
                    chunks.append(option["content"])
        rows.append((int(page_no), "\n".join(chunks)))
    return rows
def _render_markdown(merged: list[dict[str, Any]]) -> str:
    """结构化合并记录 → 可被旧 ``whole_text`` 暂存的可切块 Markdown。"""
    blocks: list[str] = []
    for record in merged:
        number = int(record.get("number") or 0)
        paper = str(record.get("paper_question_no") or "").strip()
        head = ("%s. " % number) if number > 0 else (("%s " % paper) if paper else "")
        lines = [head + str(record.get("stem") or "").strip()]
        if record.get("type") in CHOICE_TYPES:
            for option in record.get("options") or []:
                if isinstance(option, dict):
                    lines.append("%s. %s" % (option.get("key") or "",
                                             option.get("content") or ""))
        if str(record.get("solution") or "").strip():
            lines.append(str(record["solution"]).strip())
        blocks.append("\n".join(lines).strip())
    return "\n\n".join(block for block in blocks if block).strip()
def _record_label(record: dict[str, Any]) -> str:
    number = int(record.get("number") or 0)
    if number > 0:
        return "第 %d 题" % number
    paper = str(record.get("paper_question_no") or "").strip()
    return ("第 %s 题" % paper) if paper else "（无题号题）"
async def run(batch_id: str, name: str, data: bytes,
              page_images: list[dict[str, Any]], route: dict[str, Any], *,
              on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """整卷云端 AI OCR：页图 → 页级结构化 items → 跨页合并 → 契约映射落待审池。"""
    from .. import answer_extract
    from ..intake import text as intake_text
    from . import page_verify, whole_anchor
    binding = ai_center.resolve_task("ocr")
    if not getattr(binding, "is_configured", False):
        reason = "「视觉识别(OCR)」还没指派可用模型，云端 AI OCR 整卷不可用"
        route["note"] = reason
        route.setdefault("failures", []).append({
            "file": name, "page_no": 0, "step": STEP, "reason": reason,
            "detail": reason, "retryable": True})
        return {"ok": False, "filled": 0, "detail": reason}
    pages, failures = await recognize_pages(
        page_images, binding, _page_data_url, on_progress=on_progress)
    for failure in failures:
        page_no = int(failure.get("page_no") or 0)
        route.setdefault("failures", []).append({
            "file": name, "page_no": page_no, "step": STEP,
            "reason": "第 %d 页云端识别失败：%s" % (page_no, failure.get("reason") or "原因不明"),
            "detail": str(failure.get("reason") or "")[:4000], "retryable": True})
    if not pages:
        reason = "云端 AI OCR 没有识别成功任何一页"
        route["note"] = reason
        return {"ok": False, "filled": 0, "detail": reason}
    merged, merge_stats = merge_page_items(pages)
    # 答案解析页常被模型拆成无题号/小问号伪题：归并回对应真题，绝不把题数撑大。
    fold_report = fold_orphan_items(merged)
    if fold_report.get("folded") or fold_report.get("dropped_instructions"):
        merge_stats = dict(merge_stats)
        merge_stats["folded_orphans"] = int(fold_report.get("folded") or 0)
        merge_stats["dropped_instructions"] = int(
            fold_report.get("dropped_instructions") or 0)
        merge_stats["merged_items"] = len(merged)
        merge_stats["unknown_number_items"] = 0
        if fold_report.get("folded_items"):
            route.setdefault("warnings", []).append(
                "答案解析/小问片段已归并回对应题 %d 处，已丢弃纯说明 %d 处"
                % (len(fold_report["folded_items"]),
                   int(fold_report.get("dropped_instructions") or 0)))
    route["vision_merge"] = merge_stats
    for page_no in merge_stats.get("pages_without_items") or []:
        route.setdefault("warnings", []).append("第 %d 页没有识别出任何题目" % page_no)
    if not merged:
        reason = "云端 AI OCR 没有从任何一页识别出题目"
        route["note"] = reason
        route.setdefault("failures", []).append({
            "file": name, "page_no": 0, "step": STEP, "reason": reason,
            "detail": reason, "retryable": True})
        return {"ok": False, "filled": 0, "detail": reason}
    markdown = _render_markdown(merged)
    whole_text.stash(route, markdown, sha=hashlib.sha256(bytes(data)).hexdigest())
    pages_text = _pages_text(pages)
    work_numbers = sorted({int(item["number"]) for item in merged
                           if int(item.get("number") or 0) > 0})
    route["markdown_questions"] = work_numbers
    route["ai_whole"] = {
        "pages": len(pages), "failed_pages": [f.get("page_no") for f in failures],
        "mode": "vision_items", "accepted": len(merged),
        "merge": merge_stats, "risks": merge_stats.get("risk_items", 0),
    }
    # 与 MinerU 整卷同一条答案层：合并 answer_markdown → 板块归一 / output_fidelity /
    # latex_preflight 口径的数学区判定 / fraction_style；随后拆 answer/solution 走 answer_apply。
    from ..reference import answer_layer
    answer_blocks: list[dict[str, Any]] = []
    source_parts: list[str] = []
    for record in merged:
        block = vision_contract.render_block(record)
        merged_answer = vision_contract.answer_markdown_of(record)
        answer_blocks.append({"content": block, "answer_markdown": merged_answer})
        source_parts.append("\n".join(part for part in (block, merged_answer) if part))
    fidelity_report = answer_layer.apply_answer_layer(
        answer_blocks, "\n\n".join(source_parts))
    for record, block in zip(merged, answer_blocks):
        record["answer_markdown"] = str(block.get("answer_markdown") or "")
        if block.get("_fidelity_review"):
            record["_fidelity_review"] = list(block["_fidelity_review"])
    route["answer_fidelity"] = fidelity_report
    prepared: list[dict[str, Any]] = []
    for record in merged:
        number = int(record.get("number") or 0)
        page_no = int(record.get("page_no") or 0)
        label = _record_label(record)
        for risk in record.get("risks") or []:
            route.setdefault("failures", []).append({
                "file": name, "page_no": page_no, "step": STEP,
                "reason": "%s：%s" % (label, risk), "detail": "",
                "retryable": True, "severity": "warn", "code": "vision_risk",
                **({"question_no": number} if number > 0 else {})})
        fidelity_notes = [str(item) for item in record.get("_fidelity_review") or []]
        if fidelity_notes:
            route.setdefault("ai_backfill_warnings", []).append(
                "%s：内容自检（%s）" % (label, "；".join(fidelity_notes)))
        try:
            document, option_refs, stem_refs, entry = vision_contract.build_document(
                record, number, source_page=page_no or None)
        except Exception as exc:  # noqa: BLE001 - 单题构建失败只丢这一道
            route.setdefault("failures", []).append({
                "file": name, "page_no": page_no, "step": STEP,
                "reason": "%s AI 结果构建文档失败：%s" % (label, str(exc)[:160]),
                "detail": "", "retryable": False,
                **({"question_no": number} if number > 0 else {})})
            continue
        notes: list[str] = []
        if entry is not None:
            intake_text.apply_entry(document, entry, notes)
            if not answer_extract.answer_is_empty(document):
                answer_extract.mark_answer_source(document, answer_extract.ANSWER_FROM_ORIGINAL)
        important = [note for note in notes if "已按题干规则修复" not in str(note)]
        if important:
            route.setdefault("ai_backfill_warnings", []).extend(
                "%s：%s" % (label, note) for note in important[:40])
        refs = _question_bbox_refs(stem_refs, option_refs, document)
        package = _crop_package(refs, page_images, pages_text, page_no) if refs else {}
        attached: list[dict[str, Any]] = []
        attached += whole_anchor.attach_stem_images(document, stem_refs, package)
        attached += whole_anchor.attach_option_images(document, option_refs, package)
        if _TEXT_BBOX_RE.search(str(document.get("solution") or "")):
            attached += whole_anchor.attach_solution_images(document, package)
        stem_ids = [str(row.get("id") or "") for row in (document.get("images") or [])
                    if isinstance(row, dict) and row.get("role") == "stem"
                    and str(row.get("id") or "").startswith("img_fig_stem_")]
        prepared.append({"number": number, "label": label, "document": document,
                         "page_no": page_no,
                         "pages": list(record.get("pages") or [page_no]),
                         "assets": attached, "stem_ids": stem_ids})
    # 统一复核证据链：页文本对齐 / 表格证据 / 逐题复核计划（与 MinerU 整卷同口径）。
    from ..reference import (pdf_review_plan, pdf_table_evidence,
                             pdf_transcript_alignment)
    alignment = pdf_transcript_alignment.align_questions(
        merged, page_texts=pages_text, source_text=markdown)
    table_source = "\n\n".join(
        [markdown] + [str(record.get("answer_markdown") or "") for record in merged])
    table_evidence = pdf_table_evidence.collect_table_evidence(table_source)
    review_route = {"transcript_alignment": alignment,
                    "table_evidence": table_evidence}
    review_plan = pdf_review_plan.build_review_plan(
        [entry["document"] for entry in prepared], page_texts=pages_text,
        source_text=markdown, route=review_route)
    route["transcript_alignment"] = alignment
    route["table_evidence"] = table_evidence
    route["review_plan"] = review_plan
    figure_assets = sum(len(entry["assets"]) for entry in prepared)
    route["ai_whole"]["figures"] = figure_assets
    verify_input = [(entry["number"], entry["document"], entry["page_no"],
                     list(entry.get("pages") or [entry["page_no"]]))
                    for entry in prepared]
    verify_counts = await page_verify.verify_many(
        verify_input, page_images, binding, on_progress=on_progress)
    route["vision_verify"] = verify_counts
    saved_numbers: list[int] = []
    persisted = 0
    for entry in prepared:
        number = int(entry["number"])
        document = entry["document"]
        page_no = int(entry["page_no"])
        stem_now = str(document.get("stem") or "")
        missing = [image_id for image_id in entry["stem_ids"]
                   if ("asset://" + image_id) not in stem_now]
        if missing:
            document["stem"] = (
                stem_now.rstrip() + "\n\n"
                + "\n".join("![](asset://%s)" % image_id for image_id in missing)).strip()
        failure: list[str] = []
        if recognize_shared.save_back({"page_no": page_no}, document, batch_id,
                                      "ingest.ai_whole", failure,
                                      assets=entry["assets"]):
            whole_text.mark(route, number, "whole")
            persisted += 1
            if number > 0:
                saved_numbers.append(number)
        else:
            route.setdefault("failures", []).append({
                "file": name, "page_no": page_no, "step": STEP,
                "reason": "%s回填失败（待审池写入被拒，契约校验没过）" % entry["label"],
                "detail": failure[0] if failure else "", "retryable": False,
                **({"question_no": number} if number > 0 else {})})
    total = len(merged)
    route["whole_questions"] = total
    route["missing_question_nos"] = sorted(set(work_numbers) - set(saved_numbers))
    route["persisted_questions"] = persisted
    detail = "" if persisted == total else "只有 %d/%d 道回来了" % (persisted, total)
    return {"ok": persisted > 0, "attempted": total, "filled": persisted,
            "whole": True, "pages": len(pages), "detail": detail,
            "missing_question_nos": route["missing_question_nos"]}
