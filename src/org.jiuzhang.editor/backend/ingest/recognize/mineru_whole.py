"""MinerU 云端整卷识别：纯图 PDF 原卷一次送，回整卷 Markdown 按题号回填。

扫描卷不再把单题截图各打一个结果包（结果包下载超时曾丢 13/17 题），改为整卷
一次申请、一个结果包；失败只记一条「识别·MinerU（整卷）」错，绝不自动改走单题
批送；非 PDF / 副本缺失维持单题批送，回退原因写进 route note。原卷超过单文件
上限（200 页或 200MB）时先在本地拆成若干子 PDF，同一批并行送云端，回包后在
本地按原页序拼回一份 Markdown（图片命名加块前缀、版面页码平移回原卷页序）。
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from contextlib import closing
from typing import Any, Callable

from ...ai.platform import usage as ai_usage
from ..render import pdf as page_pdf
from . import mineru_download
from . import mineru_extract
from . import shared as recognize_shared
from . import whole_text
from .whole_anchor import (HEAD_RE, attach_option_images,
                           attach_solution_images, attach_stem_images,
                           batch_page_images, document_of_with_images,
                           region_anchors, repair)
from .mineru_split import (_ANSWER_HEAD_KEYS, _ANSWER_HEAD_MAX,
                           _ANSWER_HEAD_RE, _ANSWER_KEY_RE,
                           _ANSWER_RESTART_RE, _ANSWER_TITLE_RE,
                           _INSTRUCTION_HEAD_RE, _MARKER_RE,
                           _VOLUME_HEAD_RE, _section_of, split_markdown,
                           split_with_tail, split_with_tail_kinds)

MINERU_WHOLE_WAIT_SECONDS = 1800.0
# MinerU 官方单文件上限 200 页 / 200MB（1000 页是账号每日最高优先级额度，
# 不是单次上限）：都以内整本一次送；任一超限就在本地拆分后同批并行送、回包拼接。
MAX_WHOLE_PAGES = 200
MAX_WHOLE_BYTES = 200 * 1024 * 1024
WHOLE_STEP = "识别·MinerU（整卷）"
MISSING_STEP = "整卷识别·漏切"
BACKFILL_STEP = "答案回填"
PIPELINE_PDF = "PDF整卷→MinerU 云端"
PIPELINE_WORD = "Word 整卷→MinerU 云端"
WORD_ETA_TEXT = "预计 3–10 分钟，上限 30 分钟"
STAGE_LABELS = {
    "apply": "申请上传地址",
    "upload": "上传原文件",
    "download": "下载结果包",
    "unpack": "解压结果包",
    "done": "结果包已下载，准备拆题",
}
# 等待期 state 翻人话：排队/解析中/其他原样注明。
WAIT_LABELS = {
    "": "云端排队中", "pending": "云端排队中", "queued": "云端排队中",
    "waiting": "云端排队中", "running": "云端解析中",
    "converting": "云端解析中", "processing": "云端解析中",
}


def stage_label(stage: str, state: str = "") -> str:
    """MinerU 阶段 → 老师看得懂的短语；未知 state 原样挂出，绝不吞成空白。"""
    if stage == "wait":
        return WAIT_LABELS.get(state, "云端处理中（%s）" % state if state else "云端排队中")
    return STAGE_LABELS.get(stage, stage or "云端处理中")


def stage_phase(stage: str, attempt: int = 0,
                prefix: str = "mineru_whole") -> str:
    """阶段 → 进度栏 phase：下载按「第几次」分开，重试时人眼能看出是新的一轮。"""
    if stage == "download" and attempt:
        return "%s_download_%d" % (prefix, attempt)
    return prefix + "_" + (stage or "wait")


def _budget_text(seconds: int) -> str:
    if seconds >= 60 and seconds % 60 == 0:
        return "%d 分钟" % (seconds // 60)
    return "%d 秒" % seconds


def event_text(event: dict[str, Any]) -> str:
    """结果包阶段事件 → 老师看得懂的一行：第几次、用了多久、收了多少、总预算。"""
    data = event if isinstance(event, dict) else {}
    stage = str(data.get("stage") or "")
    state = str(data.get("state") or "")
    attempt = int(data.get("attempt") or 0)
    attempts = int(data.get("attempts") or 0)
    # 只有下载/解压这两步分「第几次」；收口那行不该挂次数，免得读成还在重试。
    rounds = ("第 %d/%d 次" % (attempt, attempts)
              if attempts and stage in ("download", "unpack") else "")
    reason = str(data.get("reason") or "").strip()
    if state == "retry":
        return "结果包下载重试（%s）：%s" % (rounds or "下一次", reason or "本次没取回来")
    parts = [stage_label(stage, state)]
    if rounds:
        parts.append(rounds)
    received = int(data.get("received") or 0)
    total = int(data.get("total") or 0)
    if received:
        parts.append("已收 %s%s" % (mineru_download.size_text(received),
                                   "/" + mineru_download.size_text(total) if total else ""))
    elapsed = int(data.get("elapsed") or 0)
    budget = int(data.get("budget") or 0)
    if elapsed:
        parts.append("用时 %d 秒" % elapsed)
    if budget:
        parts.append("总预算 %s" % _budget_text(budget))
    return "，".join(parts)


def stage_snapshot(event: dict[str, Any], *, total: int = 0, eta_text: str = "",
                   pipeline: str = PIPELINE_PDF, prefix: str = "mineru_whole"
                   ) -> dict[str, Any]:
    """阶段事件 → route 补丁；预取心跳、正式结算与 Word 整卷共用这一处文案与 phase。"""
    data = event if isinstance(event, dict) else {}
    stage = str(data.get("stage") or "")
    text = event_text(data)
    return {
        "note": pipeline + " · " + text,
        "recognize_progress": {
            "phase": stage_phase(stage, int(data.get("attempt") or 0), prefix),
            "pipeline": pipeline, "stage": stage, "stage_text": text,
            "eta_text": eta_text, "done": 0, "total": total,
        },
    }


def repair_with_kinds(parsed: list[tuple[int, str, str]],
                      expected_numbers: list[int],
                      anchors: dict[int, str]
                      ) -> tuple[list[tuple[int, str, str]], list[str]]:
    """按锚点补拆缺号题后，把原块的大题题型按题号挂回新块。

    补拆只搬原文，新块与来源块同属一个大题；缺号题挂最近的前一块题型，
    前面没有就挂最近的后一块。题型只作权威判据，找不到仍回空串走兜底。
    """
    pairs, notes = repair([(number, text) for number, text, _kind in parsed],
                          expected_numbers, anchors)
    kind_by_number = {number: kind for number, _text, kind in parsed}
    ordered = sorted(kind_by_number)

    def nearest(number: int) -> str:
        previous = [value for value in ordered if value < number]
        following = [value for value in ordered if value > number]
        for candidate in (previous[-1] if previous else None,
                          following[0] if following else None):
            if candidate is not None:
                return kind_by_number.get(candidate, "")
        return ""

    return ([(number, text, kind_by_number.get(number) or nearest(number))
             for number, text in pairs], notes)




def decide_pdf(name: str, data: bytes, on_crash: Any = None) -> dict[str, Any]:
    """按原卷字节判整卷条件：读得出、页数 > 0；超 200 页或 200MB 标 chunked。

    切题前预取（whole_prefetch）与批次 decide 共用这一处判据，绝不各判一套；
    判据里不碰批库，预取也就不必等切题、不必读第二遍库。页数在子进程里数：
    PDFium 崩了按「读不出」回退单题并记 pdf_crash，绝不把服务带走。
    """
    pages, open_error = page_pdf.pdf_page_count(data, on_crash=on_crash)
    if pages <= 0:
        return {"ok": False, "reason": "原卷副本读不出（%s）"
                % (open_error or "PDF 打不开或没有可用页面")}
    source_sha = hashlib.sha256(bytes(data or b"")).hexdigest()
    # 2-up 拼版/躺倒扫描卷：MinerU 云端只吃 PDF 字节，先转正拆页重建再送云；
    # 普通单页原样送，返回的是原始 data。
    normalized_data, normalized_pages, normalized = page_pdf.normalize_pdf_for_ocr(
        bytes(data or b""), on_crash=on_crash)
    if normalized and normalized_pages > 0:
        data = normalized_data
        pages = normalized_pages
    size = len(bytes(data or b""))
    chunked = pages > MAX_WHOLE_PAGES or size > MAX_WHOLE_BYTES
    return {"ok": True, "name": str(name or "原卷.pdf"), "data": data, "pages": pages,
            "bytes": size, "chunked": chunked, "normalized_ocr": bool(normalized),
            "source_sha256": source_sha}


def decide(batch_id: str, on_crash: Any = None) -> dict[str, Any]:
    """整卷分支条件：批次原卷是 PDF、副本读得出（超限走拆块并行，不再回退）。"""
    from ...pending import assets
    from ...pending.batch import batches
    from ...pending.db import connect

    try:
        with closing(connect()) as con:
            row = batches.batch_row(con, batch_id)
            backup = str(row["source_backup"] or "") if row is not None else ""
        path = next((item for item in assets.backup_paths(backup)
                     if item.suffix.lower() == ".pdf"), None)
    except Exception as exc:  # noqa: BLE001 - 副本清单损坏只回退单题
        return {"ok": False, "reason": "原卷副本清单读不出（%s）" % exc}
    if path is None:
        return {"ok": False, "reason": "批次里没有原卷 PDF 副本"}
    try:
        data = path.read_bytes()
    except Exception as exc:  # noqa: BLE001 - 读不出就回退单题，不瞎送
        return {"ok": False, "reason": "原卷副本读不出（%s）" % exc}
    return decide_pdf(path.name, data, on_crash=on_crash)


def _part_files(decision: dict[str, Any],
                chunks: list[dict[str, Any]]) -> list[tuple[str, bytes]]:
    """拆出的子 PDF → 送云文件清单：名字带原卷主语、块序号与页码段。"""
    stem = str(decision.get("name") or "原卷.pdf").rsplit(".", 1)[0] or "原卷"
    files: list[tuple[str, bytes]] = []
    for index, chunk in enumerate(chunks, start=1):
        name = "%s_part%02d_p%d-%d.pdf" % (
            stem[:60], index, int(chunk.get("page_start") or 0),
            int(chunk.get("page_end") or 0))
        files.append((name, bytes(chunk.get("data") or b"")))
    return files


def _namespace_part(part_no: int, markdown: str, images: Any, layout: Any,
                    page_offset: int) -> tuple[str, dict[str, bytes], list[dict[str, Any]]]:
    """一块结果改成全局命名：图片加块前缀防重名，版面页码平移回原卷页序。"""
    blobs = images if isinstance(images, dict) else {}
    mapping: dict[str, str] = {}
    renamed: dict[str, bytes] = {}
    for old_path, blob in blobs.items():
        basename = str(old_path or "").replace("\\", "/").rsplit("/", 1)[-1]
        if not basename or not isinstance(blob, (bytes, bytearray)):
            continue
        new_path = "images/c%d_%s" % (part_no, basename)
        renamed[new_path] = bytes(blob)
        mapping[basename] = new_path
    text = str(markdown or "")
    if mapping:
        names = sorted(mapping, key=len, reverse=True)
        pattern = re.compile(r"(?:images/)?(" + "|".join(re.escape(n) for n in names) + r")")
        text = pattern.sub(lambda match: mapping.get(match.group(1), match.group(0)), text)
    merged_layout: list[dict[str, Any]] = []
    for record in layout if isinstance(layout, list) else []:
        if not isinstance(record, dict):
            continue
        path = str(record.get("path") or record.get("img_path") or "").replace("\\", "/")
        basename = path.rsplit("/", 1)[-1]
        new_path = mapping.get(basename, "images/c%d_%s" % (part_no, basename) if basename else path)
        page_idx = record.get("page_idx")
        try:
            shifted = int(page_idx) + int(page_offset) if page_idx is not None else None
        except (TypeError, ValueError):
            shifted = page_idx
        updated = dict(record)
        updated["path"] = new_path
        updated["page_idx"] = shifted
        merged_layout.append(updated)
    return text, renamed, merged_layout


def stitch_outcomes(chunks: list[dict[str, Any]],
                    outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    """分块 MinerU 结果按原页序拼成一份整卷结果；任一块失败整份显性失败。"""
    total = len(chunks)
    if len(outcomes) != total:
        return {"ok": False, "detail": "分块结果数量不符：发出 %d 块，收回 %d 块"
                % (total, len(outcomes))}
    parts: list[str] = []
    images: dict[str, bytes] = {}
    layout: list[dict[str, Any]] = []
    for index, (chunk, outcome) in enumerate(zip(chunks, outcomes), start=1):
        data = outcome if isinstance(outcome, dict) else {}
        first = int(chunk.get("page_start") or 0)
        last = int(chunk.get("page_end") or 0)
        if not data.get("ok"):
            detail = str(data.get("detail") or "接口没返回成功").strip()
            return {"ok": False,
                    "detail": "分块识别失败（第 %d/%d 块，第 %d–%d 页）：%s"
                              % (index, total, first, last, detail)}
        markdown = str(data.get("markdown") or "")
        if not markdown.strip():
            return {"ok": False,
                    "detail": "分块识别失败（第 %d/%d 块，第 %d–%d 页）：结果包里没有 Markdown"
                              % (index, total, first, last)}
        text, part_images, part_layout = _namespace_part(
            index, markdown, data.get("images"), data.get("layout"), max(0, first - 1))
        parts.append(text.strip())
        images.update(part_images)
        layout.extend(part_layout)
    return {"ok": True, "markdown": "\n\n".join(parts), "images": images,
            "layout": layout, "chunks": total,
            "detail": "MinerU 已识别（分 %d 块拼接）" % total}


def send(binding: Any, decision: dict[str, Any],
         on_stage: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """原卷整卷发云并等结果：预取线程与正式派发共用这一处，不各写一套。

    同步函数，调用方自己决定放 ``asyncio.to_thread`` 还是放预取线程。
    超限原卷（>200 页或 >200MB）先拆子 PDF，同一批并行送云，回包本地拼接。
    """
    if decision.get("chunked"):
        chunks, warnings = page_pdf.split_pdf(
            bytes(decision.get("data") or b""),
            max_pages=MAX_WHOLE_PAGES, max_bytes=MAX_WHOLE_BYTES)
        if not chunks:
            why = "；".join(str(text) for text in warnings if str(text).strip())
            return {"ok": False, "detail": "原卷拆分失败：" + (why or "没有拆出任何分块")}
        outcomes = mineru_extract.extract_batch(
            _part_files(decision, chunks),
            binding.base_url, binding.api_key,
            model=binding.model or "mineru", wait=MINERU_WHOLE_WAIT_SECONDS,
            on_stage=on_stage)
        return stitch_outcomes(chunks, outcomes)
    outcomes = mineru_extract.extract_batch(
        [(str(decision.get("name") or "原卷.pdf"), decision["data"])],
        binding.base_url, binding.api_key,
        model=binding.model or "mineru", wait=MINERU_WHOLE_WAIT_SECONDS,
        on_stage=on_stage)
    return outcomes[0] if outcomes else {}


async def try_whole(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
                    binding: Any, route: dict[str, Any],
                    on_progress: Callable[[dict[str, Any]], None] | None,
                    prefetched: Any = None
                    ) -> dict[str, Any] | None:
    """条件满足就走整卷并返回结果；不满足返回 None，回退原因留在 route 上。

    ``prefetched`` 是切题前已发云的整卷任务（``whole_prefetch``）：条件与座位
    直接复用它那一次，不再重判、绝不二次上传。
    """
    if prefetched is not None:
        decision = prefetched.decision
        binding = prefetched.binding or binding
    else:
        decision = decide(batch_id, on_crash=lambda crash: _record_pdf_crash(route, crash))
    if not decision.get("ok"):
        route["whole_fallback"] = str(decision.get("reason") or "未满足整卷条件")
        return None
    return await _run_whole(batch_id, items, indexes, binding, route,
                            on_progress, decision, prefetched)

async def run_word_document(name: str, data: bytes, binding: Any,
                            route: dict[str, Any],
                            on_progress: Callable[[dict[str, Any]], None] | None = None,
                            on_snapshot: Callable[[dict[str, Any]], None] | None = None
                            ) -> dict[str, Any]:
    """Word 原文件整卷送 MinerU：原 ``.docx`` 字节直接进 v4 批接口。

    只有用户在识别引擎里显式选中 MinerU 才会走到这里；不转 PDF、不数页、
    不按 PDF 页数设上限，失败原因原样回传，由调用方保留占位并显性记账。
    阶段事件走 ``on_snapshot`` 合并心跳，不往普通流水里每 20 秒刷一条。
    """
    route["word_document"] = True  # 明示这不是 PDF 整卷，别让人误读成 PDF 路
    route["markdown_questions"] = []
    route["eta_text"] = WORD_ETA_TEXT
    # 文件名保留 .docx 后缀（后缀大小写统一小写），原字节不改一个 bit。
    stem = str(name).rsplit(".", 1)[0] if "." in str(name) else str(name)
    send_name = stem + ".docx"

    def on_stage(event: dict[str, Any]) -> None:
        patch = stage_snapshot(event or {}, eta_text=WORD_ETA_TEXT,
                               pipeline=PIPELINE_WORD, prefix="word_mineru")
        route["recognize_progress"] = patch["recognize_progress"]
        route["note"] = patch["note"]
        if on_snapshot is not None:
            try:
                on_snapshot(route)
            except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
                pass

    _say(route, on_progress, "Word 原文件整卷送 MinerU（按页计额度）...", 0, 1)
    word_started = time.monotonic()
    outcomes = await asyncio.to_thread(
        mineru_extract.extract_batch,
        [(send_name, data)], binding.base_url, binding.api_key,
        model=binding.model or "mineru", wait=MINERU_WHOLE_WAIT_SECONDS,
        on_stage=on_stage)
    outcome = outcomes[0] if outcomes else {}
    ai_usage.record(
        "mineru", getattr(binding, "model", "") or "mineru", None,
        elapsed_ms=int((time.monotonic() - word_started) * 1000),
        max_tokens=None, finish_reason="",
        error="" if outcome.get("ok") else str(outcome.get("detail") or "Word 整卷解析失败"),
        note="Word 整卷 1 份",
    )
    if not outcome.get("ok"):
        detail = str(outcome.get("detail") or "").strip() or "接口没返回成功"
        return {"ok": False, "markdown": "", "detail": detail}
    markdown = str(outcome.get("markdown") or "")
    if not markdown.strip():
        return {"ok": False, "markdown": "", "detail": "MinerU 结果包里没有 Markdown"}
    return {"ok": True, "markdown": markdown,
            "detail": str(outcome.get("detail") or "")}


async def _run_whole(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
                     binding: Any, route: dict[str, Any],
                     on_progress: Callable[[dict[str, Any]], None] | None,
                     decision: dict[str, Any], prefetched: Any = None
                     ) -> dict[str, Any]:
    total = len(indexes)
    pages = int(decision["pages"])
    route["pdf_pages"] = pages
    if decision.get("normalized_ocr"):
        route["pages_normalized"] = True
    route["markdown_questions"] = []
    # 历史 7 页 448–593 秒：按 75 秒/页估，夹在 2 分钟与整卷等待预算之间，只作心理预期不参与超时。
    wait_minutes = int(round(MINERU_WHOLE_WAIT_SECONDS / 60.0))
    estimate = min(MINERU_WHOLE_WAIT_SECONDS, max(120, pages * 75))
    eta_text = "预计约 %d 分钟，上限 %d 分钟" % (int(round(estimate / 60.0)), wait_minutes)
    route["eta_text"] = eta_text

    def on_stage(event: dict[str, Any]) -> None:
        patch = stage_snapshot(event or {}, total=total, eta_text=eta_text)
        state = str((event or {}).get("state") or "")
        route["recognize_progress"] = patch["recognize_progress"]
        if state == "retry":
            route["note"] = patch["note"]  # 重试行进人话流水，下次心跳会带出去
        if on_progress is not None:
            try:
                on_progress(route)
            except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
                pass

    whole_started = time.monotonic()
    if prefetched is not None:
        # 切题期间已发云：这里只等它收口，绝不再发第二遍。
        _say(route, on_progress,
             "整卷已在切题期间发云（%d 页），等云端结果回填..." % pages, 0, total)
        outcome = await prefetched.settle(on_stage)
    else:
        if decision.get("chunked"):
            _say(route, on_progress,
                 "原卷共 %d 页，超过单文件上限：拆分后并行发送至 MinerU 云端解析..." % pages,
                 0, total)
        else:
            _say(route, on_progress,
                 "已将原卷整卷（%d 页）发送至 MinerU 云端解析..." % pages, 0, total)
        outcome = await asyncio.to_thread(send, binding, decision, on_stage)
    # MinerU 按页计额度，v4 接口不返回 token / 缓存统计：这两段如实写 —，只报耗时与成败。
    ai_usage.record(
        "mineru", getattr(binding, "model", "") or "mineru", None,
        elapsed_ms=int((time.monotonic() - whole_started) * 1000),
        max_tokens=None, finish_reason="",
        error="" if outcome.get("ok") else str(outcome.get("detail") or "整卷解析失败"),
        note="整卷 %d 页" % pages,
    )
    if not outcome.get("ok"):
        reason = str(outcome.get("detail") or "").strip() or "接口没返回成功"
        _record_failure(route, reason, reason)
        _say(route, on_progress,
             "整卷 MinerU 解析失败（%s），保留本地切图。" % reason[:120], 0, total)
        return {"ok": False, "attempted": total, "filled": 0, "filled_indexes": [],
                "whole": True, "detail": reason}
    markdown = str(outcome.get("markdown") or "")
    package_images = (outcome.get("images")
                      if isinstance(outcome.get("images"), dict) else {})
    package_layout = (outcome.get("layout")
                      if isinstance(outcome.get("layout"), list) else [])
    package_pages = batch_page_images(batch_id) if package_layout else []
    chunk_count = int(outcome.get("chunks") or 1)
    if chunk_count > 1:
        route["mineru_chunks"] = chunk_count
    parsed, tail = split_with_tail_kinds(markdown)
    # 原文留在批次 route 上：本地切题失败/事后重切都不再让云端清单跟着丢
    # （B-003 曾因密度闸拒切把已回的整卷结果丢掉，题干只能由裁图重认）。
    whole_text.stash(
        route, markdown,
        sha=(str(decision.get("source_sha256") or "")
             or (hashlib.sha256(bytes(decision.get("data"))).hexdigest()
                 if decision.get("data") else "")))
    queues: dict[int, list[int]] = {}
    for index in indexes:
        base = items[index].get("question") if isinstance(
            items[index].get("question"), dict) else {}
        source = base.get("source") if isinstance(base.get("source"), dict) else {}
        match = re.search(r"\d{1,3}", str(source.get("question_no") or ""))
        if match:
            queues.setdefault(int(match.group()), []).append(index)
    # 无号题（原卷/ Markdown 里没有题号）按本地页区域文字锚点切出，只搬原文。
    anchors = region_anchors(batch_id)
    parsed, repairs = repair_with_kinds(parsed, sorted(queues), anchors)
    if repairs:
        route["markdown_repairs"] = repairs
    route["markdown_questions"] = [number for number, _text, _kind in parsed]
    entries: dict[int, Any] = {}
    backfill_notes: list[str] = []
    if tail:
        from ..intake import solutions as intake_solutions

        paper_max = max([number for number, _text, _kind in parsed]
                        + list(queues)) if parsed or queues else 0
        question_kinds = {
            number: ("solution" if section in ("solution", "proof")
                     else "choice" if section in ("single_choice", "multiple_choice")
                     else "fill" if section == "fill_blank" else "")
            for number, _text, section in parsed}
        entries = intake_solutions.parse(
            tail, detailed=True, conflicts=backfill_notes,
            max_no=paper_max or 99, kinds=question_kinds)
    _say(route, on_progress, "已回整卷 Markdown（认出 %d 题），按题号回填..." % len(parsed),
         0, len(parsed), {"blocks": len(parsed),
                          "answer": _answer_number_count(route)})
    if not parsed:
        if entries:
            reason = ("整卷 Markdown 只有答案/解析（认出 %d 条答案）、没有题干，"
                      "无法自动建题，请改传含题目的试卷原卷" % len(entries))
        else:
            reason = "整卷 Markdown 里没拆出题目"
        _record_failure(route, reason, "")
        return {"ok": False, "attempted": total, "filled": 0, "filled_indexes": [],
                "whole": True, "detail": reason}
    # 心跳说人话（P3）：块数＝云端拆出的题块，不再报旧「本地已切」计数。
    counts = {"blocks": len(parsed), "answer": _answer_number_count(route)}
    filled_indexes: list[int] = []
    # X 驱动：云端认出的每个题号都要建题；本地缺图只是标记，不再整题丢弃。
    missing_local: list[int] = []
    for position, (number, block, section) in enumerate(parsed, start=1):
        waiting = queues.get(number)
        index = waiting.pop(0) if waiting else None
        base = items[index].get("question") if index is not None and isinstance(
            items[index].get("question"), dict) else {}
        page_no = int(items[index].get("page_no") or 0) if index is not None else 0
        document, option_refs, stem_refs = document_of_with_images(
            block, number, section, include_stem=True)
        # 先合并本地整题裁图，再补题干图/选项图：本地对照图永远排在最前，
        # 云端题干图只作正文原位补充。图片字节随 save_back 落进
        # pending_assets/，uri 由 save_draft 统一改写。
        if base:
            document = recognize_shared.merge_local(
                document, base, question_no=number)
        if (not document.get("options")
                and str(document.get("type") or "") in ("single_choice", "multiple_choice")):
            # MinerU 偶尔漏掉整行选项（B-038 Q7 只剩①②③④）：本地 OCR 区域文字里有
            # A-D 时补回选项，避免选择题因「必须提供选项」被契约整题拒收。
            picked = _options_from_anchor(anchors.get(number), number, section)
            if picked:
                document["options"] = picked
        document_package = _augment_package_images(
            base, package_images, stem_refs, option_refs)
        stem_assets = attach_stem_images(
            document, stem_refs, document_package,
            layout=package_layout, page_no=page_no or None,
            pages=package_pages)
        option_assets = attach_option_images(document, option_refs, document_package)
        entry = entries.get(number)
        if entry is not None:
            from ..intake import text as intake_text

            intake_text.apply_entry(document, entry, backfill_notes)
        # 解析图要等答案区回填之后才出现在 solution 里，同一包字节一起落盘。
        document_package = _augment_package_images(
            base, document_package, solution_text=document.get("solution"))
        solution_assets = attach_solution_images(document, document_package)
        item = items[index] if index is not None else {"page_no": page_no or 1}
        # 自动切题已关闭：本地没切出图不再写 local_crop_missing 旧提示标记，
        # 云端题干/选项/答案照常建题；missing_local 只作统计返回。
        failure: list[str] = []
        if recognize_shared.save_back(item, document, batch_id,
                                      "ingest.mineru", failure,
                                      assets=stem_assets + option_assets + solution_assets):
            whole_text.mark(route, number, "whole")
            if index is None:
                missing_local.append(number)
            else:
                filled_indexes.append(index)
        else:
            # 契约拒收原文交给失败账：只写「池子写入被拒」等于把可修的原因吞掉。
            # code 与「没认出」分开，诊断/坏题原因据此区分占位来源。
            _append_failure(route, WHOLE_STEP,
                            "第 %d 题回填失败（池子写入被拒，占位题干保留；"
                            "MinerU 已认出这一题，是契约校验没过）" % number,
                            detail=failure[0] if failure else "",
                            code="whole_backfill_rejected", question_no=number)
        _say(route, on_progress, "整卷 Markdown 回填中：%d/%d 题"
             % (position, len(parsed)), position, len(parsed), counts)
    for number, waiting in queues.items():
        for index in waiting:
            _append_failure(route, WHOLE_STEP,
                            "整卷 Markdown 没认出第 %d 题（MinerU 原文缺这一题，"
                            "本地切图与占位题干保留）" % number,
                            page_no=int(items[index].get("page_no") or 0),
                            code="whole_not_recognized", question_no=number)
    if entries:
        covered = sum(1 for entry in entries.values()
                      if str(entry.answer or "").strip() or str(entry.solution or "").strip())
        reason = "答案区回填：认出 %d 题，有答案或解析 %d 题" % (len(entries), covered)
        if backfill_notes:
            reason += "；" + "；".join(str(note) for note in backfill_notes[:5])
        _append_failure(route, BACKFILL_STEP, reason, severity="warn")
    # 分母改成云端题数：云端认出几题就按几题算（本地题数只作切图进度）。
    total_cloud = len(parsed)
    route["mineru_questions"] = total_cloud
    route["missing_local"] = list(missing_local)
    filled = len(filled_indexes) + len(missing_local)
    return {"ok": filled > 0, "attempted": total_cloud, "filled": filled,
            "filled_indexes": filled_indexes, "whole": True,
            "missing_local": missing_local,
            "detail": "" if filled == total_cloud
                      else "只有 %d/%d 道回来了" % (filled, total_cloud)}

_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)")
_INLINE_IMAGE_ID_PREFIXES = ("img_auto_", "img_crop_", "img_split_")


def _asset_bytes(uri: Any) -> bytes:
    """池内待审资产地址 → 原始字节；读不到返回空串，绝不造图。"""
    text = str(uri or "")
    if not text.startswith("/static/pending/"):
        return b""
    try:
        from ...pending import assets

        return assets.asset_path(text.rsplit("/", 1)[-1]).read_bytes()
    except Exception:  # noqa: BLE001 - 旧资产丢了就交给正常缺图路径
        return b""


def _augment_package_images(base: Any, package: Any, stem_refs: Any = None,
                            option_refs: Any = None,
                            solution_text: Any = None) -> dict[str, bytes]:
    """整卷结果包缺图时，用本地旧题的整卷内嵌图补齐（重切/重跑不丢配图）。

    本地单题裁图（img_auto_/img_crop_/img_split_）永远不冒充整卷内嵌图；
    只按题干、选项、解析三类顺序回填整卷 Markdown 里的同位置引用。
    """
    merged = dict(package) if isinstance(package, dict) else {}
    if not isinstance(base, dict) or not base:
        return merged
    stem: list[str] = []
    option: dict[str, list[str]] = {}
    solution: list[str] = []
    for image in base.get("images") or []:
        if not isinstance(image, dict):
            continue
        uri = str(image.get("uri") or "")
        image_id = str(image.get("id") or "")
        if not uri or image_id.startswith(_INLINE_IMAGE_ID_PREFIXES):
            continue
        role = str(image.get("role") or "")
        if role == "option":
            key = str(image.get("option_key") or "").upper()
            if key:
                option.setdefault(key, []).append(uri)
        elif role == "solution":
            solution.append(uri)
        elif role in ("", "stem"):
            stem.append(uri)

    def fill(refs: list[str], uris: list[str]) -> None:
        for ref, uri in zip(refs, uris):
            ref = str(ref or "")
            if ref and ref not in merged:
                data = _asset_bytes(uri)
                if data:
                    merged[ref] = data

    if isinstance(stem_refs, dict):
        ordered = [stem_refs[pos] for pos in sorted(stem_refs)]
        fill(ordered, stem)
    if isinstance(option_refs, dict):
        for key, refs in option_refs.items():
            fill([str(ref) for ref in (refs or [])],
                 option.get(str(key or "").upper(), []))
    text = str(solution_text or "")
    if text:
        refs = _MD_IMAGE_RE.findall(text)
        relative = [ref for ref in refs if not ref.startswith(_INLINE_IMAGE_ID_PREFIXES)
                    and not ref.startswith("/static/") and "://" not in ref]
        fill(relative, solution)
    return merged


def _options_from_anchor(anchor: Any, number: int, section: str = "") -> list[dict[str, str]]:
    """本地 OCR 区域原文 → 选项清单（仅整卷 Markdown 选项缺失时兜底）。"""
    if not str(anchor or "").strip():
        return []
    try:
        parsed, _refs = document_of_with_images(str(anchor), number, section)
    except Exception:  # noqa: BLE001 - 兜底解析失败就保持缺选项原样
        return []
    options: list[dict[str, str]] = []
    for option in parsed.get("options") or []:
        key = str(option.get("key") or "").strip().upper()
        content = str(option.get("content") or "").strip()
        lines = [line for line in content.splitlines() if line.strip()]
        # 区域文字可能把下一题公式碎片（纯数字行）一起带进来，从选项尾剥掉。
        while len(lines) > 1 and re.fullmatch(
                r"[0-9０-９\s.,，+＋\-−*/×xX()（）]+", lines[-1].strip()):
            lines.pop()
        content = "\n".join(lines).strip()
        if key and content:
            options.append({"key": key, "content": content})
    return options if len(options) >= 2 else []


def _record_pdf_crash(route: dict[str, Any], crash: Any) -> None:
    """PDFium 子进程崩了：落一条 pdf_crash 账，整卷退回单题批送，别的题照跑。"""
    route.setdefault("failures", []).append({
        "file": "", "page_no": int(getattr(crash, "page_no", 0) or 0),
        "step": "pdf_crash", "reason": str(crash.note())[:400],
        "detail": str(crash.detail())[:4000], "retryable": True,
        "severity": "error", "code": "pdf_crash"})


def _record_failure(route: dict[str, Any], reason: str, detail: str) -> None:
    """整卷失败只记一条：同 step 已存在就地更新，不重复追加。"""
    entry = {"file": "", "page_no": 0, "step": WHOLE_STEP,
             "reason": str(reason)[:400], "detail": str(detail)[:4000],
             "retryable": True, "severity": "error"}
    for existing in route.setdefault("failures", []):
        if existing.get("step") == WHOLE_STEP and existing.get("severity") == "error":
            existing.update(entry)
            return
    route["failures"].append(entry)

def _append_failure(route: dict[str, Any], step: str, reason: str, *,
                    page_no: int = 0, severity: str = "error",
                    detail: str = "", code: str = "",
                    question_no: int = 0) -> None:
    entry = {"file": "", "page_no": int(page_no or 0), "step": step,
             "reason": str(reason)[:400], "detail": str(detail)[:4000],
             "retryable": True, "severity": severity}
    if code:
        entry["code"] = str(code)
    if question_no:
        entry["question_no"] = int(question_no)
    route.setdefault("failures", []).append(entry)

def _answer_number_count(route: dict[str, Any]) -> int:
    """答案页那边认出多少个题号（还没跑就回 0）：心跳文案据此说「含答案页编号 N」。"""
    cost = route.get("answer_pages")
    if not isinstance(cost, dict):
        return 0
    try:
        return max(0, int(cost.get("answered") or 0))
    except (TypeError, ValueError):
        return 0


def _say(route: dict[str, Any], callback: Callable[[dict[str, Any]], None] | None,
         note: str, done: int, total: int,
         counts: dict[str, Any] | None = None) -> None:
    """记一拍整卷进度：note 是给卡片的一句话，counts 供心跳说清「几块 / 已切几题」。"""
    route["note"] = note
    payload: dict[str, Any] = {"phase": "mineru_whole", "done": done, "total": total}
    if counts:
        payload["counts"] = dict(counts)
    route["recognize_progress"] = payload
    if callback is not None:
        try:
            callback(route)
        except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
            pass
