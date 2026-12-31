"""批次解析作业的持久状态：queued / running / done / failed，供重启后断点续跑。

每批只挂一条（一个文件一个批次）；状态与恢复所需的引擎/占位题/源文件信息独立成表，
不塞进 route_json，避免让展示快照兼任调度账本。
"""
from __future__ import annotations
from typing import Any, Callable
from ...questions import store as questions
from ..db import BATCH_ID_RE, connect

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUSES = (STATUS_QUEUED, STATUS_RUNNING, STATUS_DONE, STATUS_FAILED)


def _row_dict(row: Any) -> dict[str, Any]:
    return {str(key): row[key] for key in row.keys()}


def _claim_matches(con: Any, batch_id: str, claim: Any) -> bool:
    '批次身份证核对：有身份证就只认同一批（防号被复用）；没有就照旧放行。'
    if not isinstance(claim, dict):
        return True
    wanted = str(claim.get("batch_id") or "")
    if wanted and wanted != batch_id:
        return False
    claimed_at = str(claim.get("created_at") or "").strip()
    if not claimed_at:
        return True
    row = con.execute(
        "SELECT created_at, source_backup FROM batches WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()
    if row is None:
        return False
    if str(row["created_at"] or "") != claimed_at:
        return False
    claimed_backup = str(claim.get("source_backup") or "")
    return not claimed_backup or str(row["source_backup"] or "") == claimed_backup


def enqueue(batch_id: str, *, pending_id: str = "", source_name: str = "",
            source_sha256: str = "", page_only: bool = False,
            layout_engine: str = "auto", recognize_engine: str = "auto",
            parse_workers: int = 1) -> bool:
    '建批完成、作业待跑：先落一条 queued，进程重启也能接着排。'
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return False
    now = questions.now_iso()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM batches WHERE batch_id = ?", (text,)).fetchone() is None:
            con.rollback()
            return False
        con.execute(
            "INSERT OR REPLACE INTO parse_jobs"
            " (batch_id, pending_id, source_name, source_sha256, page_only,"
            "  layout_engine, recognize_engine, parse_workers, status, error,"
            "  created_at, updated_at, started_at, finished_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, '', '')",
            (text, str(pending_id or ""), str(source_name or ""),
             str(source_sha256 or "").strip().lower(), 1 if page_only else 0,
             str(layout_engine or "auto"), str(recognize_engine or "auto"),
             max(1, int(parse_workers or 1)), STATUS_QUEUED, now, now),
        )
        con.commit()
        return True
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def mark_running(batch_id: str, *, claim: Any = None,
                 meta: dict[str, Any] | None = None) -> bool:
    '解析真正开工（已过闸门）：running + 开工时间；老作业无行时补建。'
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return False
    now = questions.now_iso()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if not _claim_matches(con, text, claim):
            con.rollback()
            return False
        if con.execute("SELECT 1 FROM batches WHERE batch_id = ?", (text,)).fetchone() is None:
            con.rollback()
            return False
        row = con.execute(
            "SELECT batch_id FROM parse_jobs WHERE batch_id = ?", (text,)
        ).fetchone()
        if row is None:
            info = meta if isinstance(meta, dict) else {}
            con.execute(
                "INSERT INTO parse_jobs"
                " (batch_id, pending_id, source_name, source_sha256, page_only,"
                "  layout_engine, recognize_engine, parse_workers, status, error,"
                "  created_at, updated_at, started_at, finished_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, '')",
                (text, str(info.get("pending_id") or ""),
                 str(info.get("source_name") or ""),
                 str(info.get("source_sha256") or "").strip().lower(),
                 1 if info.get("page_only") else 0,
                 str(info.get("layout_engine") or "auto"),
                 str(info.get("recognize_engine") or "auto"),
                 max(1, int(info.get("parse_workers") or 1)),
                 STATUS_RUNNING, now, now, now),
            )
        else:
            con.execute(
                "UPDATE parse_jobs SET status = ?, error = '', started_at = ?,"
                " finished_at = '', updated_at = ? WHERE batch_id = ?",
                (STATUS_RUNNING, now, now, text),
            )
        con.commit()
        return True
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def mark_done(batch_id: str, *, claim: Any = None) -> bool:
    '解析正常收口（含单文件失败已留痕、已收口）：done，重启不再自动跑。'
    return _finish(batch_id, STATUS_DONE, claim=claim)


def mark_failed(batch_id: str, error: Any, *, claim: Any = None) -> bool:
    '解析在作业级抛异常：failed，保留原因，重启不自动重跑。'
    return _finish(batch_id, STATUS_FAILED, claim=claim, error=error)


def _finish(batch_id: str, status: str, *, claim: Any = None,
            error: Any = "") -> bool:
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return False
    now = questions.now_iso()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if not _claim_matches(con, text, claim):
            con.rollback()
            return False
        row = con.execute(
            "SELECT batch_id FROM parse_jobs WHERE batch_id = ?", (text,)
        ).fetchone()
        if row is None:
            con.rollback()
            return False
        con.execute(
            "UPDATE parse_jobs SET status = ?, error = ?, finished_at = ?, updated_at = ?"
            " WHERE batch_id = ?",
            (status, str(error or "")[:1000], now, now, text),
        )
        con.commit()
        return True
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def get_job(batch_id: str) -> dict[str, Any] | None:
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return None
    con = connect()
    try:
        row = con.execute(
            "SELECT * FROM parse_jobs WHERE batch_id = ?", (text,)
        ).fetchone()
        return _row_dict(row) if row is not None else None
    finally:
        con.close()


def queued_jobs() -> list[dict[str, Any]]:
    '按建批先后列出所有 queued 作业（重启恢复/测试用）。'
    con = connect()
    try:
        rows = con.execute(
            "SELECT * FROM parse_jobs WHERE status = ?"
            " ORDER BY created_at ASC, batch_id ASC", (STATUS_QUEUED,)
        ).fetchall()
        return [_row_dict(row) for row in rows]
    finally:
        con.close()


def delete_job(batch_id: str) -> bool:
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return False
    con = connect()
    try:
        cursor = con.execute("DELETE FROM parse_jobs WHERE batch_id = ?", (text,))
        con.commit()
        return cursor.rowcount > 0
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def recover_running(*, reset_batch: Callable[[dict[str, Any]], Any] | None = None,
                    skip: set[str] | None = None) -> dict[str, Any]:
    '''上次进程中断留下的 running：复位为 queued（从头重跑）。

    ``reset_batch(row)`` 负责把这一批已落下的半成品清回初始占位态：
    - 返回新占位题 id 或空串 → 复位成功；
    - 返回 ``None`` → 批次已不在，丢掉作业行。
    ``skip`` 里的批次是当前进程已在跑/已排队的，绝不复位。
    '''
    skipped = {str(item) for item in (skip or set())}
    con = connect()
    try:
        rows = con.execute(
            "SELECT * FROM parse_jobs WHERE status = ?"
            " ORDER BY created_at ASC, batch_id ASC", (STATUS_RUNNING,)
        ).fetchall()
        pending = [_row_dict(row) for row in rows]
    finally:
        con.close()
    reset: list[str] = []
    dropped: list[str] = []
    now = questions.now_iso()
    for row in pending:
        batch_id = str(row.get("batch_id") or "")
        if not batch_id or batch_id in skipped:
            continue
        new_pending = ""
        if reset_batch is not None:
            outcome = reset_batch(row)
            if outcome is None:
                delete_job(batch_id)
                dropped.append(batch_id)
                continue
            new_pending = str(outcome or "")
        con = connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            current = con.execute(
                "SELECT status FROM parse_jobs WHERE batch_id = ?", (batch_id,)
            ).fetchone()
            if current is None or str(current["status"]) != STATUS_RUNNING:
                con.rollback()
                continue
            if new_pending:
                con.execute(
                    "UPDATE parse_jobs SET status = ?, pending_id = ?, error = '',"
                    " started_at = '', finished_at = '', updated_at = ? WHERE batch_id = ?",
                    (STATUS_QUEUED, new_pending, now, batch_id),
                )
            else:
                con.execute(
                    "UPDATE parse_jobs SET status = ?, error = '', started_at = '',"
                    " finished_at = '', updated_at = ? WHERE batch_id = ?",
                    (STATUS_QUEUED, now, batch_id),
                )
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()
        reset.append(batch_id)
    return {"reset": reset, "dropped": dropped}


__all__ = [
    "STATUS_QUEUED", "STATUS_RUNNING", "STATUS_DONE", "STATUS_FAILED",
    "STATUSES", "enqueue", "mark_running", "mark_done", "mark_failed",
    "get_job", "queued_jobs", "delete_job", "recover_running",
]
