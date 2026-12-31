'公共元数据后台同步：同一批同时只跑一个任务，后到合并成最新一版，旧任务不覆盖新值。'
from __future__ import annotations
import copy
import logging
import threading
import time
from typing import Any
from ..batch.batches import batch_row, invalidate_batch_list_cache
from ..db import connect
from . import sync as meta_sync

logger = logging.getLogger("jzo.plugin.org.jiuzhang.editor")
INLINE_WAIT_SECONDS = 1.5
_RETRY_LIMIT = 1
_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
_state_token = 0

__all__ = [
    "INLINE_WAIT_SECONDS",
    "flush",
    "schedule",
    "state_token",
    "status",
    "wait_for",
]


def state_token() -> int:
    return _state_token


def _bump_locked() -> None:
    global _state_token
    _state_token += 1


def _record_result(job: dict[str, Any], result: dict[str, Any]) -> None:
    job["result"] = result
    job["state"] = "failed" if result.get("failed") else "done"
    job["finished_at"] = time.time()


def _run_once(batch_id: str, meta: dict[str, Any],
              match_titles: set[str]) -> dict[str, Any]:
    synced = skipped = patched = 0
    warnings: list[str] = []
    failed = False
    try:
        con = connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            if batch_row(con, batch_id) is None:
                con.rollback()
                return {"synced": 0, "skipped": 0, "patched": 0,
                        "warnings": ["批次已删除，后台同步取消"], "failed": False,
                        "deleted": True}
            synced, skipped, notes = meta_sync.sync_batch_sources(
                con, batch_id, meta, validate=False)
            con.commit()
            warnings.extend(notes)
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()
        invalidate_batch_list_cache()
        patched, bank_warnings = meta_sync.sync_approved_sources(
            batch_id, meta, match_titles=match_titles)
        warnings.extend(bank_warnings)
    except Exception as exc:  # noqa: BLE001 — 后台失败留痕，绝不拖垮请求线程
        failed = True
        warnings.append("后台同步失败：" + str(exc))
        logger.exception("公共元数据后台同步失败：批次 %s", batch_id)
    return {"synced": synced, "skipped": skipped, "patched": patched,
            "warnings": warnings, "failed": failed}


def _worker(batch_id: str, job: dict[str, Any]) -> None:
    while True:
        with _lock:
            if job["done_version"] >= job["version"]:
                job["running"] = False
                job["state"] = "failed" if (job.get("result") or {}).get("failed") else "done"
                _bump_locked()
                job["event"].set()
                return
            target = job["version"]
            meta = copy.deepcopy(job["meta"])
            match_titles = set(job["match_titles"])
            job["state"] = "running"
            _bump_locked()
        result = _run_once(batch_id, meta, match_titles)
        if result.get("failed") and not result.get("failed_retried"):
            # 失败可重试：等 0.8 秒原地重来一次，仍只认最新一版 meta。
            time.sleep(0.8)
            with _lock:
                latest = copy.deepcopy(job["meta"])
                match_titles = set(job["match_titles"])
            retry = _run_once(batch_id, latest, match_titles)
            if not retry.get("failed"):
                retry["retry"] = True
                result = retry
            else:
                result = retry if retry.get("synced") or retry.get("patched") else result
                result["failed"] = True
        with _lock:
            if target >= job["done_version"]:
                job["done_version"] = target
                _record_result(job, result)
            if job["done_version"] >= job["version"]:
                job["running"] = False
                _bump_locked()
                job["event"].set()
                return
            _bump_locked()


def schedule(batch_id: str, meta: dict[str, Any],
             match_titles: Any = None) -> int:
    '登记一次同步并返回版本号；同一批已有任务在跑时只合并最新 meta，不并发。'
    titles = {str(item) for item in (match_titles or []) if str(item).strip()}
    with _lock:
        job = _jobs.get(batch_id)
        if job is None:
            job = {
                "meta": copy.deepcopy(meta), "match_titles": set(titles),
                "version": 0, "done_version": 0, "running": False,
                "state": "idle", "event": threading.Event(), "result": None,
                "created_at": time.time(), "finished_at": 0.0,
            }
            _jobs[batch_id] = job
            if len(_jobs) > 256:
                for old in sorted(_jobs, key=lambda k: _jobs[k]["created_at"])[:64]:
                    if old != batch_id and not _jobs[old]["running"]:
                        _jobs.pop(old, None)
        job["version"] += 1
        job["meta"] = copy.deepcopy(meta)
        job["match_titles"] = titles
        job["event"].clear()
        job["state"] = "queued"
        _bump_locked()
        if not job["running"]:
            job["running"] = True
            threading.Thread(
                target=_worker, args=(batch_id, job),
                name="jzo-meta-sync-%s" % batch_id, daemon=True,
            ).start()
        return int(job["version"])


def _result_copy(result: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(result or {})
    data["warnings"] = list(data.get("warnings") or [])
    return data


def wait_for(batch_id: str, version: int, timeout: float = INLINE_WAIT_SECONDS
             ) -> dict[str, Any]:
    '最多等 timeout 秒；任务没跑完就返回 done=False（后台继续跑完最新一版）。'
    with _lock:
        job = _jobs.get(batch_id)
        if job is None:
            return {"synced": 0, "skipped": 0, "patched": 0, "warnings": [],
                    "done": True, "state": "idle"}
        if job["done_version"] >= version:
            data = _result_copy(job.get("result"))
            data["done"] = True
            data["state"] = job["state"]
            return data
        event = job["event"]
    event.wait(max(0.0, float(timeout)))
    with _lock:
        if job["done_version"] >= version:
            data = _result_copy(job.get("result"))
            data["done"] = True
            data["state"] = job["state"]
            return data
        return {"synced": 0, "skipped": 0, "patched": 0, "warnings": [],
                "done": False, "state": job.get("state") or "running"}


def status(batch_id: str) -> dict[str, Any] | None:
    '给批次卡片 / 轮询看的一行同步状态；没有任务时回 None。'
    with _lock:
        job = _jobs.get(batch_id)
        if job is None:
            return None
        result = job.get("result") or {}
        running = bool(job["running"])
        pending = job["done_version"] < job["version"]
        state = "running" if (running and pending) else str(job.get("state") or "done")
        return {
            "state": state,
            "version": int(job["version"]),
            "pending": pending,
            "synced": int(result.get("synced") or 0),
            "patched": int(result.get("patched") or 0),
            "skipped": int(result.get("skipped") or 0),
            "failed": bool(result.get("failed")) or state == "failed",
            "warnings": list(result.get("warnings") or [])[:5],
        }


def flush(timeout: float = 15.0) -> int:
    '测试收尾：等当前所有后台任务落到最新版本；返回仍在跑的任务数。'
    deadline = time.monotonic() + max(0.1, timeout)
    while time.monotonic() < deadline:
        with _lock:
            busy = [job for job in _jobs.values()
                    if job["running"] or job["done_version"] < job["version"]]
        if not busy:
            return 0
        for job in busy:
            job["event"].wait(0.05)
    with _lock:
        return sum(1 for job in _jobs.values()
                   if job["running"] or job["done_version"] < job["version"])
