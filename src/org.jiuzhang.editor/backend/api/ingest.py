'拖入文件的入库通道：把老师拖进来的文件变成中转站里的一批待审题。'
from __future__ import annotations
import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException
from starlette.concurrency import run_in_threadpool
from ..ingest import adaptive
from ..ingest import parallel
from ..ingest import service as ingest
from ..pending import service
from ..questions import store as questions
from ..ingest.layout import router as layout_router
from ..ingest.recognize import router as recognize_router
from jzo_plugin_sdk.security import require_write_token
router = APIRouter(tags=["ingest"])
logger = logging.getLogger(__name__)
_JOB_POOL = ThreadPoolExecutor(max_workers=max(parallel.ALLOWED_WORKERS),
                               thread_name_prefix="jzo-ingest")
_JOB_GATE = parallel.ParseGate(parallel.DEFAULT_WORKERS)
_WORKERS = adaptive.WORKERS
_LOAD_MONITOR = adaptive.AdaptiveMonitor(_JOB_GATE, _WORKERS)
_RESUME_LOCK = threading.Lock()
_SCHEDULED: set[str] = set()
def _claim_schedule(batch_id: str) -> bool:
    '同一批次在本进程只允许排一次（防断点续跑重复入队）。'
    with _RESUME_LOCK:
        if batch_id in _SCHEDULED:
            return False
        _SCHEDULED.add(batch_id)
        return True
def _release_schedule(batch_id: str) -> None:
    with _RESUME_LOCK:
        _SCHEDULED.discard(batch_id)
def _apply_globals(staged: dict[str, Any], globals_hint: Any) -> None:
    '把宿主送来的全局设置并进刚立好的批次。'
    if not isinstance(globals_hint, dict) or not globals_hint:
        return
    from ..pending.meta import autofill_globals
    for one in staged.get("batches") or []:
        batch_id = str((one or {}).get("batch_id") or "")
        try:
            report = autofill_globals.apply_global_defaults(batch_id, globals_hint)
        except Exception:  # noqa: BLE001 - 兜底失败不影响已立好的批次
            logger.exception("全局设置兜底失败：批次 %s", batch_id)
            continue
        if report.get("applied"):
            one["meta_globals"] = report
def _deliver_group(background: BackgroundTasks, group: dict[str, Any],
                   workers: int = parallel.DEFAULT_WORKERS,
                   exclusive: bool = False, load_guard: bool = True) -> bool:
    '把一组作业交给解析池：带着批次身份证交付，不只带一个批次号。'
    batch_id = str((group or {}).get("batch_id") or "")
    jobs = [job for job in ((group or {}).get("jobs") or []) if isinstance(job, dict)]
    if not batch_id or not jobs:
        return False
    for job in jobs:
        claim = job.get(ingest.BATCH_CLAIM_KEY)
        claimed = str(claim.get("batch_id") or "") if isinstance(claim, dict) else ""
        if claimed != batch_id:
            logger.error("[INGEST] 分组批次号 %s 与作业身份证 %s 对不上，这一组不排解析",
                         batch_id, claimed or "（无）")
            return False
    if not _claim_schedule(batch_id):
        return False
    try:
        background.add_task(_JOB_POOL.submit, _run_job_guarded, batch_id, jobs,
                            str((group or {}).get("layout_engine") or "auto"),
                            str((group or {}).get("recognize_engine") or "auto"),
                            bool(exclusive), bool(load_guard))
    except BaseException:
        _release_schedule(batch_id)
        raise
    return True
def _run_job_guarded(batch_id: str, jobs: list[dict[str, Any]],
                     layout_engine: str, recognize_engine: str,
                     exclusive: bool = False, load_guard: bool = True) -> None:
    """闸门内跑一段后台解析：按档位限流；异常也必须放闸。"""
    try:
        _JOB_GATE.acquire(exclusive, guard=load_guard)
        try:
            _run_job_sync(batch_id, jobs, layout_engine, recognize_engine)
        finally:
            _JOB_GATE.release(exclusive, guard=load_guard)
    finally:
        _release_schedule(batch_id)
def _run_job_sync(batch_id: str, jobs: list[dict[str, Any]],
                  layout_engine: str, recognize_engine: str) -> None:
    """工作线程入口：自开事件循环跑完整段后台解析；异常必须留痕，不许被线程池吞掉。"""
    try:
        asyncio.run(ingest.run_ingest_jobs(batch_id, jobs, layout_engine, recognize_engine))
    except Exception:  # noqa: BLE001 - 单批失败只记日志，不带崩底座
        logger.exception("后台解析失败：批次 %s", batch_id)
def _resume_claim(row: dict[str, Any], identity: dict[str, Any]) -> dict[str, str]:
    batch_id = str(row.get("batch_id") or "")
    name = str(row.get("source_name") or identity.get("source_name") or "")
    sha = str(row.get("source_sha256") or identity.get("source_sha256") or "")
    return {
        "batch_id": batch_id,
        "created_at": str(identity.get("created_at") or ""),
        "source_backup": str(identity.get("source_backup") or ""),
        "source_name": name,
        "source_sha256": sha.strip().lower(),
    }
def _resume_submit(row: dict[str, Any]) -> bool:
    '断点续跑：把一条 queued 作业构造成无 data 作业，交给既有线程池＋并发闸门。'
    from ..pending.batch import parse_jobs
    batch_id = str(row.get("batch_id") or "")
    identity = ingest.batch_identity(batch_id)
    if identity is None:
        logger.warning("断点续跑读不到批次身份证，暂缓这一批：%s", batch_id)
        return False
    if not identity:
        parse_jobs.delete_job(batch_id)
        return False
    name = str(row.get("source_name") or identity.get("source_name") or "")
    sha = str(row.get("source_sha256") or identity.get("source_sha256") or "")
    job = {
        "pending_id": str(row.get("pending_id") or ""),
        "name": name,
        "page_only": bool(row.get("page_only")),
        "source_sha256": sha.strip().lower(),
        ingest.BATCH_CLAIM_KEY: _resume_claim(row, identity),
    }
    layout = str(row.get("layout_engine") or "auto")
    recognize = str(row.get("recognize_engine") or "auto")
    local = parallel.engines_local(layout, recognize)
    workers = parallel.workers_for(row.get("parse_workers"), local=local)
    _WORKERS.set_requested(workers)
    _JOB_GATE.set_limit(_WORKERS.effective)
    load_guard = parallel.needs_load_guard(layout, recognize)
    _JOB_POOL.submit(_run_job_guarded, batch_id, [job], layout, recognize, False, load_guard)
    return True
def resume_ingest_jobs(*, submit: Any = None, reset_batch: Any = None,
                       schedule: bool = True) -> dict[str, Any]:
    '''服务启动恢复：running 复位并清理半成品 → queued 重新入队；done/failed 不动。

    可重复调用：已在当前进程排队/运行的批次不会再次入队，也不会被复位。
    '''
    from ..pending.batch import parse_jobs
    with _RESUME_LOCK:
        live = set(_SCHEDULED)
    resetter = _reset_running_batch if reset_batch is None else reset_batch
    recovered = parse_jobs.recover_running(reset_batch=resetter, skip=live)
    report: dict[str, Any] = {
        "reset": list(recovered.get("reset") or []),
        "dropped": list(recovered.get("dropped") or []),
        "queued": 0,
        "scheduled": [],
    }
    rows = parse_jobs.queued_jobs()
    report["queued"] = len(rows)
    if not schedule:
        return report
    submitter = _resume_submit if submit is None else submit
    for row in rows:
        batch_id = str(row.get("batch_id") or "")
        if not batch_id or batch_id in live or not _claim_schedule(batch_id):
            continue
        try:
            accepted = submitter(row)
        except Exception:  # noqa: BLE001 - 单批入队失败不拦其余批次
            _release_schedule(batch_id)
            logger.exception("断点续跑入队失败：批次 %s", batch_id)
            continue
        if accepted is False:
            _release_schedule(batch_id)
            continue
        report["scheduled"].append(batch_id)
    if report["scheduled"]:
        _LOAD_MONITOR.ensure_running()
    return report
def _reset_running_batch(row: dict[str, Any]) -> str | None:
    from ..ingest.resume import reset_interrupted_batch
    return reset_interrupted_batch(row)
@router.post(
    "/api/ingest/files",
    status_code=201,
    summary="拖入的文件 → 中转站新批次",
    dependencies=[Depends(require_write_token)],
)
async def ingest_files(background: BackgroundTasks,
                       payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    '请求体形如 ``{"files": [...], "layout_engine": "auto", "recognize_engine": "auto"}``。'
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise HTTPException(status_code=400, detail="缺少 files 数组")
    try:
        layout_engine = layout_router.normalize_engine(payload.get("layout_engine"))
        recognize_engine = payload.get("recognize_engine")
        if not recognize_engine and payload.get("channel"):
            recognize_engine = recognize_router.from_legacy_channel(payload.get("channel"))
        recognize_engine = recognize_router.normalize_engine(recognize_engine)
        local_engine = parallel.engines_local(layout_engine, recognize_engine)
        load_guard = parallel.needs_load_guard(layout_engine, recognize_engine)
        workers = parallel.workers_for(payload.get("parse_workers"), local=local_engine)
        _WORKERS.set_requested(workers)
        _JOB_GATE.set_limit(_WORKERS.effective)
        staged = await run_in_threadpool(
            ingest.stage_ingest, files, layout_engine=layout_engine,
            recognize_engine=recognize_engine,
            force=payload.get("force") is True,
            parse_workers=workers)
        job_groups = staged.pop("jobs", [])
        await run_in_threadpool(_apply_globals, staged, payload.get("globals"))
        delivered = sum(1 for group in job_groups
                        if _deliver_group(background, group, workers, False, load_guard))
        if delivered:
            _LOAD_MONITOR.ensure_running()
        staged["parsing"] = delivered > 0
        staged["parse_workers"] = workers
        staged["parse_workers_effective"] = _WORKERS.effective
        staged["parse_workers_note"] = _WORKERS.status().get("note") or ""
        return staged
    except ingest.IngestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except questions.QuestionValidationError as exc:
        raise HTTPException(
            status_code=422, detail={"message": "题目不符合 Schema", "errors": exc.errors}
        ) from exc
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
