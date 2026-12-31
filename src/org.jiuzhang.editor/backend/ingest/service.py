'拖入文件的分拣与解析：PDF / Word / TeX / MD / 图片 → 中转站里的一批待审题。'
from __future__ import annotations
import hashlib
import logging
import time
from pathlib import Path
from typing import Any
from .render import service as page_render
from ..ai.platform import usage as ai_usage
from jzo_plugin_sdk import wire
from jzo_plugin_sdk.content import text_health
from .intake import magic as file_magic
from .intake.media import _items_from_file, _page_of, _placeholder
from .route import (
    append_notes,
    attach_surface,
    auto_split_pages,
    elapsed_seconds,
    fill_scan_batch,
    finish_route,
    heartbeat_relay,
    ledger_failure,
    ledger_progress,
    ledger_stats,
    log_documents,
    open_ledger,
    route_payload,
    save_route,
    scan_route,
    start_route,
    surface_failure,
)
from .intake.text import (
    DEFAULT_DIFFICULTY,
    MAX_FILE_BYTES,
    MAX_IMAGE_BYTES,
    IngestError,
    _document,
    build_documents,
    classify,
    decode_bytes,
    decode_text,
    extract_docx_text,
)
from . import word_mineru
from .layout import router as layout_router
from .recognize import router as recognize_router
from .recognize import whole_prefetch
logger = logging.getLogger(__name__)
__all__ = ["classify", "decode_text", "extract_docx_text", "build_documents",
           "ingest_files", "stage_ingest", "run_ingest_jobs",
           "prune_parse_placeholders", "job_source_problem", "batch_source"]
async def ingest_files(files: Any, layout_engine: str = layout_router.LAYOUT_AUTO,
                       recognize_engine: str = recognize_router.RECOGNIZE_AUTO,
                       force: bool = False) -> dict[str, Any]:
    '把拖进来的一批文件变成中转站里的待审题（**同步跑完**）。'
    staged = stage_ingest(files, layout_engine=layout_engine,
                          recognize_engine=recognize_engine, force=force)
    groups = staged.pop("jobs", [])
    for group in groups:
        await run_ingest_jobs(group["batch_id"], group["jobs"],
                              group["layout_engine"], group["recognize_engine"])
    if groups:
        from ..pending import service
        refreshed: list[dict[str, Any]] = []
        saved_ids: list[str] = []
        for one in staged["batches"]:
            rows = service.list_batch_questions(one["batch_id"])
            ids = [row["id"] for row in rows["items"]]
            saved_ids.extend(ids)
            card = one.get("batch")
            for entry in service.batch_list()["batches"]:
                if entry["batch_id"] == one["batch_id"]:
                    card = entry
                    break
            refreshed.append({**one, "saved_ids": ids, "batch": card})
        staged["batches"] = refreshed
        staged["saved_ids"] = saved_ids
    return staged
def stage_ingest(files: Any, layout_engine: str = layout_router.LAYOUT_AUTO,
                 recognize_engine: str = recognize_router.RECOGNIZE_AUTO,
                 force: bool = False, parse_workers: Any = 1) -> dict[str, Any]:
    '第一段：分拣、解码，**按文件各立一个批次**（数量不设上限，由调用方分小批提交）。'
    if not isinstance(files, list) or not files:
        raise IngestError("没有要处理的文件")
    from . import parallel
    picked_workers = parallel.normalize_workers(parse_workers)
    picked_layout = layout_router.normalize_engine(layout_engine)
    picked_recognize = recognize_router.normalize_engine(recognize_engine)
    ignored: list[str] = []
    loaded: list[tuple[str, bytes, Any, Any]] = []
    for entry in files:
        if not isinstance(entry, dict):
            raise IngestError("每个文件都要是对象")
        name = str(entry.get("name") or "").strip() or "未命名文件"
        if classify(name) == "zip":
            ignored.append(name)
            continue
        data = decode_bytes(entry.get("data_url") or entry.get("data"))
        if len(data) > MAX_FILE_BYTES:
            raise IngestError(f"{name}：文件太大（上限 32 MiB）")
        if not data:
            raise IngestError(f"{name}：文件是空的")
        if classify(name) == "unknown":
            suffix, why = file_magic.sniff(data)
            if suffix:
                name = name + suffix
            else:
                raise IngestError(file_magic.unsupported_message(name, why))
        loaded.append((name, data, entry.get("meta"), _file_time_of(entry)))
    if not loaded:
        return {"batch_id": "", "batch_ids": [], "batches": [], "saved_ids": [],
                "warnings": [], "ignored": ignored, "kinds": [], "jobs": [],
                "skipped": []}
    from ..pending import service
    from ..pending.batch import parse_jobs
    dup_index = service.source_dup_index()
    batches: list[dict[str, Any]] = []
    warnings: list[str] = []
    kinds: list[str] = []
    saved_ids: list[str] = []
    job_groups: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen_in_request: dict[str, str] = {}
    created_in_request: set[str] = set()
    for name, data, meta, file_time in loaded:
        digest = hashlib.sha256(data).hexdigest()
        repeated = digest in seen_in_request
        first_name = seen_in_request.setdefault(digest, name)
        force_one = bool(force) or _force_import(meta)
        prior = None if force_one else service.find_source_batch_in_index(dup_index, digest)
        if prior is not None:
            if repeated and digest not in created_in_request:
                warnings.append(
                    f"{name}：与本次拖入里的 {first_name} 是同一份文件（sha256），"
                    f"按「仍要导入」放行；原批次 {prior['batch_id']} 仍在，请确认确实要重录。")
            else:
                pending_left = int(prior.get("pending_count") or 0)
                approved_n = int(prior.get("approved_count") or 0)
                skipped.append({
                    "name": name,
                    "batch_id": str(prior["batch_id"]),
                    "pending_count": pending_left,
                    "approved_count": approved_n,
                    "done": bool(prior.get("done")),
                    "sha256": digest,
                    "reason": "source_duplicate",
                })
                if pending_left > 0:
                    warnings.append(
                        f"{name}：已导入过（批次 {prior['batch_id']}，还有 "
                        f"{pending_left} 道未审），本次未再建批。要重录请点「仍要导入」。")
                else:
                    warnings.append(
                        f"{name}：这套试卷已经录过（批次 {prior['batch_id']}，"
                        f"{approved_n} 道已入库），本次未再建批。要重录请点「仍要导入」。")
                continue
        if prior is None and not force_one:
            for hit in service.find_source_name_in_index(dup_index, name)[:1]:
                warnings.append(
                    f"{name}：文件名与已导入批次 {hit['batch_id']}（{hit['source_name']}）"
                    "高度相似，但文件内容指纹不同；若为同一套试卷请勿重复录入。")
        one = _stage_one_batch(name, data, _without_ingest_flags(meta), file_time,
                               source_sha256=digest)
        created_in_request.add(digest)
        one_jobs = one.pop("jobs", [])
        if one_jobs:
            job_one = one_jobs[0]
            job_groups.append({"batch_id": one["batch_id"], "jobs": one_jobs,
                               "layout_engine": picked_layout,
                               "recognize_engine": picked_recognize})
            try:
                parse_jobs.enqueue(
                    one["batch_id"],
                    pending_id=str(job_one.get("pending_id") or ""),
                    source_name=str(job_one.get("name") or name),
                    source_sha256=digest,
                    page_only=bool(job_one.get("page_only")),
                    layout_engine=picked_layout,
                    recognize_engine=picked_recognize,
                    parse_workers=picked_workers)
            except Exception:  # noqa: BLE001 - 状态账写不进不拦本次立批
                logger.exception("解析作业状态落盘失败：批次 %s", one.get("batch_id"))
        card = one.get("batch") if isinstance(one.get("batch"), dict) else {}
        service.remember_source_created(
            dup_index, batch_id=str(one.get("batch_id") or ""),
            source_name=name, source_sha256=digest,
            pending_count=int(card.get("pending_count") or len(one.get("saved_ids") or [])),
            approved_count=int(card.get("approved_count") or 0),
            done=bool(card.get("done")),
            created_at=str(card.get("created_at") or ""))
        batches.append(one)
        warnings.extend(one.get("warnings") or [])
        kinds.extend(one.get("kinds") or [])
        saved_ids.extend(one.get("saved_ids") or [])
    if not batches:
        return {
            "batch_id": "", "batch_ids": [], "batches": [], "saved_ids": [],
            "warnings": warnings, "ignored": ignored, "kinds": [], "jobs": [],
            "skipped": skipped, "layout_engine": picked_layout,
            "recognize_engine": picked_recognize,
        }
    first = batches[0]
    return {
        "batch_id": first["batch_id"],
        "batch": first.get("batch"),
        "batch_ids": [one["batch_id"] for one in batches],
        "batches": batches,
        "saved_ids": saved_ids,
        "warnings": warnings,
        "ignored": ignored,
        "kinds": kinds,
        "skipped": skipped,
        "layout_engine": picked_layout,
        "recognize_engine": picked_recognize,
        "jobs": job_groups,
    }
INGEST_FORCE_KEY = "force_import"
def _force_import(meta: Any) -> bool:
    '这份文件是否带着「仍要导入」标记。'
    return isinstance(meta, dict) and meta.get(INGEST_FORCE_KEY) is True
def _without_ingest_flags(meta: Any) -> Any:
    """摘掉只给解析入口看的私有键，剩下的才是这一批的公共元数据。"""
    if not isinstance(meta, dict) or INGEST_FORCE_KEY not in meta:
        return meta
    cleaned = {key: value for key, value in meta.items() if key != INGEST_FORCE_KEY}
    return cleaned
def _file_time_of(entry: Any) -> Any:
    '宿主上传时带的源文件时间（``file_mtime``，毫秒时间戳）：认得出就原样往上传。'
    if not isinstance(entry, dict):
        return None
    value = entry.get("file_mtime")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None
def _is_scan_source(name: str) -> bool:
    """这份文件是不是按「原卷大图」走：PDF 一律是（坐标由 page_render 附上）。"""
    return classify(name) == "pdf"
def _stage_one_batch(name: str, data: bytes, meta: Any = None,
                     file_time: Any = None, source_sha256: Any = "") -> dict[str, Any]:
    '一份文件立一个批次。'
    from ..pending import service
    backup = wire.dumps([service.store_source_backup(name, data)], ensure_ascii=False, separators=(",", ":"))
    scan_only = _is_scan_source(name)
    if scan_only:
        result = service.create_batch(source_backup=backup, source_name=name, scan=True,
                                     file_time=file_time, source_sha256=source_sha256)
        warnings = [f"{name}：已按原卷大图导入。页面图渲染完成后，"
                    "可在左栏手动框选切题；自动切题已关闭，不再自动裁图。"]
    else:
        result = service.save_draft(
            [{"question": _placeholder(f"（正在解析：{name}）")}],
            source_backup=backup,
            source_name=name,
            origin="ingest",
            file_time=file_time,
            source_sha256=source_sha256,
        )
        warnings = []
    if isinstance(meta, dict) and meta:  # 打回重入（卡§2）：元数据原样落批，后切的题经 save_draft 继承
        result["batch"] = service.set_batch_meta(result["batch_id"], meta)["batch"]
    # 预填已由 create_batch / save_draft 各自做过一次；这里只取回报告，不再重复扫库。
    result["meta_autofill"] = result.get("meta_autofill") or {}
    result["warnings"] = warnings
    result["ignored"] = []
    result["kinds"] = [classify(name)]
    result["page_only"] = scan_only
    result["jobs"] = [{
        "pending_id": result["saved_ids"][0] if result.get("saved_ids") else "",
        "name": name,
        "page_only": scan_only,
        "source_sha256": str(source_sha256 or "").strip().lower(),
        "batch_claim": batch_claim(result["batch_id"], name, source_sha256),
    }]
    return result
PARSE_PLACEHOLDER_HEAD = "（正在解析："
def _placeholder_ids(items: list[dict[str, Any]]) -> list[str]:
    """这一批里「（正在解析：…）」占位行的 id；「（待识别：…）」不算，那是给老师补录的正经内容。"""
    found: list[str] = []
    for item in items:
        document = item.get("question") if isinstance(item.get("question"), dict) else {}
        if str(document.get("stem") or "").startswith(PARSE_PLACEHOLDER_HEAD):
            found.append(str(item.get("id") or ""))
    return [value for value in found if value]
def prune_parse_placeholders(batch_id: str) -> int:
    '整卷切题成功后删掉该批**所有**「正在解析」占位行；一题都没切出来就一条不动。'
    from ..pending import service
    try:
        items = service.list_batch_questions(batch_id).get("items") or []
    except Exception:  # noqa: BLE001 - 池子读不通只影响清占位，不能带崩解析
        return 0
    placeholders = _placeholder_ids(items)
    if not placeholders or len(placeholders) >= len(items):
        return 0
    removed = 0
    for pending_id in placeholders:
        try:
            service.delete_pending(pending_id)
        except Exception:  # noqa: BLE001 - 单条删不掉不拖垮整份作业
            continue
        removed += 1
    return removed
def batch_source(batch_id: str) -> tuple[str, str]:
    """批次登记的原文件名与内容指纹；老批次/手工批次没有指纹就回空串。"""
    from contextlib import closing
    from ..pending.batch import batches
    from ..pending.db import connect
    try:
        with closing(connect()) as con:
            row = batches.batch_row(con, batch_id)
            if row is None:
                return "", ""
            return str(row["source_name"] or ""), str(row["source_sha256"] or "").lower()
    except Exception:  # noqa: BLE001 - 读不到行就退化成「没有指纹，不拦」
        return "", ""
BATCH_CLAIM_KEY = "batch_claim"
def batch_identity(batch_id: str) -> dict[str, str] | None:
    '批次身份证：建批时刻、原文件副本路径、登记的原文件名、内容指纹。'
    from contextlib import closing
    from ..pending.batch import batches
    from ..pending.db import connect
    try:
        with closing(connect()) as con:
            row = batches.batch_row(con, batch_id)
            if row is None:
                return {}
            return {
                "batch_id": str(row["batch_id"] or ""),
                "created_at": str(row["created_at"] or ""),
                "source_backup": str(row["source_backup"] or ""),
                "source_name": str(row["source_name"] or ""),
                "source_sha256": str(row["source_sha256"] or "").lower(),
            }
    except Exception:  # noqa: BLE001 - 读不通不算「没有这一行」，交调用方区分
        return None
def batch_claim(batch_id: str, name: str, source_sha256: Any = "") -> dict[str, str]:
    '随作业走的那张身份证：解析开工时拿它证明「我还是当初发我作业的那一批」。'
    identity = batch_identity(batch_id) or {}
    return {
        "batch_id": str(batch_id or ""),
        "created_at": str(identity.get("created_at") or ""),
        "source_backup": str(identity.get("source_backup") or ""),
        "source_name": str(name or ""),
        "source_sha256": str(source_sha256 or "").strip().lower(),
    }
def batch_claim_problem(batch_id: str, claim: Any) -> str:
    '对身份证：这一批还是作业当初那一批就回空串，否则回人话。'
    if not isinstance(claim, dict):
        return ""
    wanted_batch = str(claim.get("batch_id") or "")
    if wanted_batch and wanted_batch != str(batch_id or ""):
        return ("作业的批次身份证与要写的批次号对不上（作业属于 %s，要写 %s），已拒收"
                % (wanted_batch, batch_id))
    claimed_at = str(claim.get("created_at") or "").strip()
    if not claimed_at:
        return ""
    identity = batch_identity(batch_id)
    if identity is None:  # 库一时读不通：这一拍不拦，绝不把好作业误判成串批
        return ""
    if not identity:
        return ("批次 %s 已经不在了（解析排队期间被整批删掉过），这份作业不再写任何"
                "页图或题目" % batch_id)
    actual_at = str(identity.get("created_at") or "")
    actual_backup = str(identity.get("source_backup") or "")
    claimed_backup = str(claim.get("source_backup") or "")
    same = actual_at == claimed_at and (not claimed_backup or claimed_backup == actual_backup)
    if same:
        return ""
    return ("批次号 %s 已被另一批复用：现在这一批是 %s 建的（原文件 %s，副本 %s），"
            "作业属于 %s 建的那一批（原文件 %s，副本 %s），已拒收，这一批一题都没写"
            % (batch_id, actual_at, identity.get("source_name") or "（无文件名）",
               actual_backup or "（无）", claimed_at,
               str(claim.get("source_name") or "（无文件名）"), claimed_backup or "（无）"))
def job_source_problem(batch_id: str, name: str, data: Any,
                       expected: str = "") -> str:
    '核对「这批登记的原文件」与「这次要解析的字节」是不是同一份；一致回空串。'
    _source_name, digest = batch_source(batch_id)
    wanted = str(expected or "").strip().lower()
    if not digest or not wanted:
        return ""
    try:
        actual = hashlib.sha256(bytes(data)).hexdigest()
    except (TypeError, ValueError):
        return ""
    if actual == wanted == digest:
        return ""
    return ("批次原文件与本次解析文件不一致：批次登记 %s（sha256 %s…），"
            "这次送进来的是 %s（sha256 %s…），已拒收，这一批一题都没写"
            % (_source_name or "（无文件名）", digest[:12], name or "（无文件名）",
               actual[:12]))
def _landing_step(total: int) -> int:
    """落池播报步长：少于 20 题逐题报，否则每 10% 报一次。"""
    return 1 if total < 20 else max(1, (total + 9) // 10)
def _strip_page_regions(page_images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """自动切题关闭后页图不带任何自动题块框；只保留原卷图信息。"""
    for entry in page_images or []:
        if isinstance(entry, dict):
            entry.pop("regions", None)
    return page_images
def _image_shell(name: str, page_images: list[dict[str, Any]]) -> dict[str, Any]:
    """图片走全量 OCR 前先落一条占位题：题图立刻可见，正文等模型回填。"""
    entry = page_images[0] if page_images else {}
    uri = str(entry.get("uri") or "")
    asset_id = "img_" + Path(str(entry.get("name") or "page_1")).stem
    return {
        "schema_version": "2.0",
        "type": "solution",
        "stem": f"（自动 OCR：{name}，正在识别）",
        "difficulty": DEFAULT_DIFFICULTY,
        "source": {"paper_title": Path(name or "").stem},
        "images": ([{"id": asset_id, "role": "stem", "uri": uri}] if uri else []),
    }
async def run_ingest_jobs(batch_id: str, jobs: list[dict[str, Any]],
                          layout_engine: str = layout_router.LAYOUT_AUTO,
                          recognize_engine: str = recognize_router.RECOGNIZE_AUTO) -> None:
    '第二段入口：先记持久状态 running，跑完记 done；作业级异常记 failed 后原样上抛。'
    from ..pending.batch import parse_jobs
    first = next((job for job in (jobs or []) if isinstance(job, dict)), {})
    claim = first.get(BATCH_CLAIM_KEY)
    meta = {
        "pending_id": str(first.get("pending_id") or ""),
        "source_name": str(first.get("name") or ""),
        "source_sha256": str(first.get("source_sha256") or ""),
        "page_only": bool(first.get("page_only")),
        "layout_engine": layout_engine,
        "recognize_engine": recognize_engine,
    }
    try:
        parse_jobs.mark_running(batch_id, claim=claim, meta=meta)
    except Exception:  # noqa: BLE001 - 状态账写不进不拦解析
        logger.exception("解析作业 running 落盘失败：批次 %s", batch_id)
    try:
        await _run_ingest_jobs_inner(batch_id, jobs, layout_engine, recognize_engine)
    except BaseException as exc:
        try:
            parse_jobs.mark_failed(batch_id, f"{type(exc).__name__}: {exc}", claim=claim)
        except Exception:  # noqa: BLE001
            logger.exception("解析作业 failed 落盘失败：批次 %s", batch_id)
        raise
    else:
        try:
            parse_jobs.mark_done(batch_id, claim=claim)
        except Exception:  # noqa: BLE001
            logger.exception("解析作业 done 落盘失败：批次 %s", batch_id)
async def _run_ingest_jobs_inner(batch_id: str, jobs: list[dict[str, Any]],
                                 layout_engine: str = layout_router.LAYOUT_AUTO,
                                 recognize_engine: str = recognize_router.RECOGNIZE_AUTO) -> None:
    '第二段：识别。Word/文本类就地替换「正在解析」占位题；PDF 先出页图并挂到'
    from . import registry
    from .resume import load_job_source
    from ..pending import service
    from ..pending.assets import drop_assets
    picked_layout, picked_recognize, ledger, gate_note = open_ledger(
        layout_engine, recognize_engine)
    formula_entry, formula_reason = registry.word_formula_seat()
    route: dict[str, Any] = {}
    claim_holder: dict[str, Any] = {"claim": {}, "problem": ""}
    def guard() -> bool:
        """这一批还是作业当初那一批吗；不是就记下原因，并停掉这一轮所有落盘。"""
        if claim_holder["problem"]:
            return False
        problem = batch_claim_problem(batch_id, claim_holder["claim"])
        if problem:
            claim_holder["problem"] = problem
            logger.warning("[INGEST] %s：%s", batch_id, problem)
            return False
        return True
    def commit(snapshot: dict[str, Any]) -> None:
        """落一次路由：写之前再对一次身份证（批次可能在中途被删、号被另一批复用）。"""
        if guard():
            save_route(service, batch_id, snapshot)
    def progress(text: str, level: str = "info") -> None:
        """记一条并立刻落盘：解析中途老师轮询批次就能看到流水（seq 增量播报）。"""
        ledger_progress(ledger, text, level)
        commit(attach_surface(route, ledger))
    ai_usage.bind_sink(progress)
    for job in jobs or []:
        pending_id = str((job or {}).get("pending_id") or "")
        name = str((job or {}).get("name") or "")
        page_only = bool((job or {}).get("page_only"))
        if not name or not batch_id:
            continue
        if not page_only and not pending_id:
            continue
        claim_holder["claim"] = (job or {}).get(BATCH_CLAIM_KEY)
        claim_holder["problem"] = ""
        claim_problem = batch_claim_problem(batch_id, claim_holder["claim"])
        if claim_problem:
            claim_holder["problem"] = claim_problem
            logger.warning("[INGEST] %s：%s", batch_id, claim_problem)
            continue
        data, source_problem = load_job_source(batch_id, job)
        if source_problem or data is None:
            message = source_problem or "原文件副本读不出来"
            ledger_failure(ledger, file=name, page_no=0, step="原文件读取",
                           reason=message, detail=message, severity="error",
                           code="source_missing")
            route = {"phase": "done", "done": True, "channel": "scan_image",
                     "note": message}
            commit(attach_surface(route, ledger))
            logger.warning("[INGEST] %s：%s", batch_id, message)
            continue
        problem = job_source_problem(batch_id, name, data,
                                     str((job or {}).get("source_sha256") or ""))
        if problem:
            ledger_failure(ledger, file=name, page_no=0, step="原文件核对",
                           reason=problem, detail=problem, severity="error",
                           code="source_mismatch")
            route = {"phase": "done", "done": True, "channel": "scan_image",
                     "note": problem}
            commit(attach_surface(route, ledger))
            logger.warning("[INGEST] %s：%s", batch_id, problem)
            continue
        page_images: list[dict[str, Any]] = []
        doc_pages: list[int] = []
        page_notes: list[str] = []
        scan_mode = page_only
        image_ocr = False
        notes: list[str] = []
        route = start_route({})
        job_started = time.monotonic()
        job_tokens = ai_usage.begin_tally()
        heartbeat = heartbeat_relay(ledger)
        def beat(snapshot: dict[str, Any], _hb: Any = heartbeat) -> None:
            """识别快照照旧落盘；有实质进展时连带账本再落一次，心跳就能被轮询到。"""
            commit(snapshot)
            if _hb(snapshot):
                commit(attach_surface(snapshot, ledger))
        def report_pdf_crash(crash: Any) -> None:
            """PDFium 子进程崩了：这一页/这份文件记 pdf_crash，后面的文件照跑。"""
            ledger_failure(ledger, file=name, page_no=crash.page_no, step="pdf_crash",
                           reason=crash.note(), detail=crash.detail(), code="pdf_crash")
            commit(attach_surface(route, ledger))
        progress(f"开始解析 {name}")
        if page_only:
            documents, kind, source_text = [], "pdf", ""
        else:
            kind = classify(name)
            if kind == "unknown":
                suffix, why = file_magic.sniff(data)
                if suffix:
                    name = name + suffix
                    kind = classify(name)
                    progress(f"{name}：文件名没有后缀，已按内容认成 {kind}", "warn")
                else:
                    message = file_magic.unsupported_message(name, why)
                    ledger_failure(ledger, file=name, page_no=0, step="文件类型",
                                   reason=message, detail=message, severity="error",
                                   code="unknown_type")
                    progress(message, "error")
                    route = {"phase": "done", "done": True, "channel": "text",
                             "note": message}
                    commit(attach_surface(route, ledger))
                    logger.warning("[INGEST] %s：%s", batch_id, message)
                    continue
            if kind == "docx" and word_mineru.is_picked(recognize_engine):
                if not guard():  # 号被复用/批次已删：这份作业到此为止
                    break
                await word_mineru.run_job(
                    name=name, data=data, batch_id=batch_id, pending_id=pending_id,
                    route=route, ledger=ledger, progress=progress, on_snapshot=beat)
                commit(attach_surface(route, ledger))
                continue
            image_ocr = kind == "image" and len(data) <= MAX_IMAGE_BYTES
            if image_ocr:
                documents, kind, source_text, scan_mode = [], "image", "", False
            else:
                try:
                    documents, notes, kind, source_text, scan_mode = \
                        await _items_from_file(name, data, formula_entry, formula_reason)
                    if source_text and kind in ("text", "docx"):
                        progress(f"{name} 直取 {len(source_text)} 字")
                    progress(f"{name} 解析完成，拆出 {len(documents)} 道题")
                except Exception as error:  # noqa: BLE001 - 后台单份失败不许带崩整批
                    surface_failure(service, batch_id, ledger, file=name, page_no=1,
                                    step="解析", error=error,
                                    fallback="这份文件没解析开，已留占位，可对着原卷补录")
                    documents = []
                    kind = ""
                    source_text = ""
                    scan_mode = False
        try:
            page_images, doc_pages, page_notes = page_render.build_pages(
                name, kind, data, source_text, documents, on_crash=report_pdf_crash)
            if page_images:
                progress(f"{name} 原卷页图渲染完成，共 {len(page_images)} 页")
            for note in page_notes:
                progress(note, "warn")
        except Exception as error:  # noqa: BLE001 - 页面图失败只影响左栏，不耽误拆题
            surface_failure(service, batch_id, ledger, file=name, page_no=1,
                            step="渲染页图", error=error,
                            fallback="原卷页图没渲染出来，左栏暂时看不到原卷，可重新拖入这份文件")
            page_images, doc_pages = [], []
        if scan_mode:
            health = page_render.pdf_text_health(data, on_crash=report_pdf_crash)
            route = scan_route(picked_layout, picked_recognize, health, gate_note)
            start_route(route)
            append_notes(route, notes + page_notes)
            scan_filled = False
            if page_images:
                _strip_page_regions(page_images)
                if not guard():  # 挂页图前再对一次身份证
                    break
                try:
                    service.set_batch_pages(batch_id, page_images)
                except Exception as error:  # noqa: BLE001 — 挂不上页图就清掉文件，批次留着
                    surface_failure(service, batch_id, ledger, file=name, page_no=1,
                                    step="挂页图", error=error, persist=True,
                                    fallback="原卷页图挂到批次上失败，批次留着，可重新拖入这份文件")
                    drop_assets(page_images)
                    finish_route(route)
                    commit(attach_surface(route, ledger))
                    continue
                if not guard():
                    break
                prefetch = whole_prefetch.start(batch_id, name, data, picked_recognize)
                try:
                    if prefetch is not None:
                        progress(f"{name} 按整卷 Markdown 建题")
                        route = await fill_scan_batch(
                            batch_id, picked_recognize, health, picked_layout,
                            None, gate_note, on_snapshot=beat, guard=guard)
                        scan_filled = True
                        ledger_stats(
                            ledger, name, route,
                            elapsed_seconds=elapsed_seconds(job_started),
                            ai_usage=ai_usage.tally_snapshot(job_tokens))
                    else:
                        from .recognize import vision_whole
                        if vision_whole.available(picked_recognize):
                            progress(f"{name} 按云端 AI OCR 整页识图建题")
                            outcome = await vision_whole.run(
                                batch_id, name, data, page_images, route,
                                on_progress=lambda text: progress(text))
                            if outcome.get("ok"):
                                scan_filled = True
                                built = int(route.get("persisted_questions") or 0)
                                missing = route.get("missing_question_nos") or []
                                route["note"] = (
                                    "已按云端 AI OCR 整页识图建 %d 题，可在原卷视图对照核对。"
                                    % built)
                                if missing:
                                    route["note"] += "缺题：第 %s 题。" % "、".join(
                                        str(number) for number in missing)
                                route["phase"] = "done"
                                route["done"] = True
                                try:
                                    from . import quality as ingest_quality
                                    from .route import _stats_payload
                                    latest = service.list_batch_questions(batch_id).get("items") or []
                                    fresh = ingest_quality.triage_documents(
                                        [item.get("question") for item in latest])
                                    if int(fresh.get("total") or 0) > 0:
                                        route["stats"] = _stats_payload(fresh, latest, route)
                                except Exception:  # noqa: BLE001 - 统计读不通不打断返回
                                    pass
                                ledger_stats(
                                    ledger, name, route,
                                    elapsed_seconds=elapsed_seconds(job_started),
                                    ai_usage=ai_usage.tally_snapshot(job_tokens))
                            else:
                                detail = str(outcome.get("detail") or "").strip()
                                route["note"] = (
                                    "云端 AI OCR 整页识图没建出题目"
                                    + (("：" + detail) if detail else "")
                                    + "。可在原卷视图手动新增切题。")
                                progress(f"{name} {route['note']}", "warn")
                        else:
                            progress(f"{name} 没有可用的云端整卷识别模型，题目未自动生成，可在原卷视图手动新增切题", "warn")
                finally:
                    whole_prefetch.discard(batch_id)
            if not scan_filled:
                finish_route(route)
            route["source_file"] = name
            route["source_sha256"] = hashlib.sha256(bytes(data)).hexdigest()
            if not guard():
                break
            removed = prune_parse_placeholders(batch_id)
            if removed:
                progress("清掉 %d 条「正在解析」占位题（这一批已切出题）" % removed)
            commit(attach_surface(route, ledger))
            continue
        if image_ocr:
            health = {"has_text_layer": False, "garbled": False,
                      "text_chars": 0, "missing_chars": 0}
            route = scan_route(picked_layout, picked_recognize, health, gate_note)
            shell = _image_shell(name, page_images)
            if not guard():  # 落题前再对一次身份证
                break
            try:
                service.save_draft(
                    [{"question": shell, "pending_id": pending_id, "page_no": 1}],
                    batch_id=batch_id, origin="ingest.ai_ocr", page_images=page_images)
            except Exception as error:  # noqa: BLE001 - 写不进去就退回占位题，卷子不能丢
                surface_failure(service, batch_id, ledger, file=name, page_no=1,
                                step="落池", error=error, persist=True,
                                fallback="识别结果写不进待审池，卷子留着，可对着原卷补录")
                if page_images:
                    drop_assets(page_images)
                continue
            progress(f"{name} 占位壳已落池，整页识别开工")
            route = await fill_scan_batch(batch_id, picked_recognize, health,
                                          picked_layout, None, gate_note, on_snapshot=beat,
                                          guard=guard)
            ledger_stats(
                ledger, name, route,
                elapsed_seconds=elapsed_seconds(job_started),
                ai_usage=ai_usage.tally_snapshot(job_tokens))
            commit(attach_surface(route, ledger))
            continue
        health = text_health.text_health(source_text)
        route = route_payload("image" if kind == "image" else "text", health,
                               False if kind == "image" else None)
        start_route(route)
        append_notes(route, notes + page_notes)
        items: list[dict[str, Any]] = []
        if documents:
            # 文本整卷同样记统一复核证据链（对齐/表格/逐题复核计划）。
            from .reference import (pdf_review_plan, pdf_table_evidence,
                                    pdf_transcript_alignment)
            alignment = pdf_transcript_alignment.align_questions(
                documents, page_texts=None, source_text=source_text)
            table_evidence = pdf_table_evidence.collect_table_evidence(source_text)
            review_route = {"transcript_alignment": alignment,
                            "table_evidence": table_evidence}
            route["transcript_alignment"] = alignment
            route["table_evidence"] = table_evidence
            route["review_plan"] = pdf_review_plan.build_review_plan(
                documents, page_texts=None, source_text=source_text,
                route=review_route)
            items.append({"question": documents[0], "pending_id": pending_id,
                          "page_no": _page_of(doc_pages, 0)})
            items.extend({"question": document, "page_no": _page_of(doc_pages, index)}
                         for index, document in enumerate(documents[1:], start=1))
        else:
            items.append({
                "question": _placeholder(f"（待识别：{name}，识别没成功，请老师补录）"),
                "pending_id": pending_id,
                "page_no": 1,
            })
        total = len(items)
        saved = failed = 0
        if total > service.MAX_BATCH_QUESTIONS:
            surface_failure(service, batch_id, ledger, file=name, page_no=1,
                            step="落池",
                            error=service.PendingError(
                                f"一次最多暂存 {service.MAX_BATCH_QUESTIONS} 道题"),
                            fallback="这一份写不进待审池，占位题留着，可对着原卷补录")
        else:
            if not guard():  # 落池前再对一次身份证
                break
            step = _landing_step(total)
            last_result: dict[str, Any] | None = None
            for index, item in enumerate(items, start=1):
                try:
                    result = service.save_draft(
                        [item], batch_id=batch_id, origin="ingest",
                        page_images=page_images, queue_dedupe=False)
                except Exception as error:  # noqa: BLE001 - 单条写不进不拖垮整份
                    failed += 1
                    surface_failure(service, batch_id, ledger, file=name,
                                    page_no=_page_of(doc_pages, index - 1),
                                    step="落池", error=error,
                                    fallback="这一条写不进待审池，可对着原卷补录")
                    continue
                saved += 1
                last_result = result if isinstance(result, dict) else None
                if index % step == 0 or index == total:
                    progress(f"落池 {index}/{total}")
        if not saved:
            if page_images:
                drop_assets(page_images)
            finish_route(route)
            commit(attach_surface(route, ledger))
            continue
        elapsed = time.monotonic() - job_started
        progress(f"{name} 落池完成：{saved} 题落池，用时 {elapsed:.1f} 秒，失败 {failed}",
                 "ok" if failed == 0 else "warn")
        log_documents(documents)
        finish_route(route)
        commit(attach_surface(route, ledger))
    if guard():
        service.queue_batch_meta_precompute(batch_id)
        service.queue_meta_classify(batch_id)
        service.queue_evidence_review(batch_id)
    ai_usage.clear_sink()
    ai_usage.clear_tally()
