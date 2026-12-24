"""原页证据复核结果持久化（中转站 SQLite 的 ``evidence_reviews`` 表，v15）。

只写独立复核表，不碰 ``pending_questions.doc_json`` 与 Question 契约：原始识别
文本与题目正文一个字不动。``status`` 记复核结论，``decision`` 留扩展位
（老师采用/忽略）；重跑先清本批旧记录再写新结论，清除时顺带回收无人引用的
裁剪图资产。
"""

from __future__ import annotations

import secrets
import sqlite3
from typing import Any

from jzo_plugin_sdk import wire

from ...pending import assets
from ...pending.db import PendingError, connect, local_now

EVIDENCE_ID_PREFIX = "ev_"
RUN_ID_PREFIX = "evr_"
DECISIONS = ("", "adopted", "ignored")
STATUSES = ("pending", "match", "mismatch", "uncertain", "skipped", "text_only",
            "cancelled")


def new_id() -> str:
    return EVIDENCE_ID_PREFIX + secrets.token_hex(12)


def new_run_id() -> str:
    return RUN_ID_PREFIX + secrets.token_hex(8)


def _now() -> str:
    return local_now().isoformat(timespec="seconds")


def _parse_row(row: sqlite3.Row) -> dict[str, Any]:
    try:
        crops = wire.loads(row["crops_json"] or "[]")
    except (TypeError, ValueError):
        crops = []
    try:
        meta = wire.loads(row["meta_json"] or "{}")
    except (TypeError, ValueError):
        meta = {}
    return {
        "id": str(row["id"]), "batch_id": str(row["batch_id"]),
        "pending_id": str(row["pending_id"] or ""),
        "run_id": str(row["run_id"] or ""),
        "question_no": str(row["question_no"] or ""),
        "field": str(row["field"] or ""), "kind": str(row["kind"] or ""),
        "severity": str(row["severity"] or "warn"),
        "original_excerpt": str(row["original_excerpt"] or ""),
        "current_text": str(row["current_text"] or ""),
        "status": str(row["status"] or "pending"),
        "suggestion": str(row["suggestion"] or ""),
        "evidence": str(row["evidence"] or ""),
        "reason": str(row["reason"] or ""),
        "crops": crops if isinstance(crops, list) else [],
        "meta": meta if isinstance(meta, dict) else {},
        "decision": str(row["decision"] or ""),
        "model": str(row["model"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
        "checked_at": str(row["checked_at"] or ""),
    }


def insert_findings(batch_id: str, run_id: str, findings: list[dict[str, Any]], *,
                    status: str = "pending") -> list[str]:
    """疑点先以 pending 落库（异步复核期间前端可按批次/题读取）。"""
    now = _now()
    ids: list[str] = []
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        for finding in findings or []:
            review_id = new_id()
            ids.append(review_id)
            meta = dict(finding.get("meta") or {})
            meta.setdefault("score", int(finding.get("score") or 0))
            con.execute(
                "INSERT INTO evidence_reviews"
                " (id, batch_id, pending_id, run_id, question_no, field, kind, severity,"
                "  original_excerpt, current_text, status, suggestion, evidence, reason,"
                "  crops_json, meta_json, decision, model, created_at, updated_at, checked_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, '[]', ?, '', '', ?, ?, '')",
                (review_id, str(batch_id), str(finding.get("pending_id") or ""),
                 str(run_id), str(finding.get("question_no") or ""),
                 str(finding.get("field") or ""), str(finding.get("kind") or ""),
                 str(finding.get("severity") or "warn"),
                 str(finding.get("original_excerpt") or "")[:4000],
                 str(finding.get("current_text") or "")[:12000],
                 str(status or "pending"), str(finding.get("reason") or "")[:1000],
                 wire.dumps(meta, ensure_ascii=False, separators=(",", ":")),
                 now, now),
            )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return ids


def get(review_id: str) -> dict[str, Any] | None:
    con = connect()
    try:
        row = con.execute("SELECT * FROM evidence_reviews WHERE id = ?",
                          (str(review_id),)).fetchone()
        return _parse_row(row) if row is not None else None
    finally:
        con.close()


def update_finding(review_id: str, *, status: str | None = None,
                   suggestion: str | None = None, evidence: str | None = None,
                   reason: str | None = None, crops: Any = None,
                   model: str | None = None, decision: str | None = None,
                   meta: dict[str, Any] | None = None,
                   checked: bool = True) -> dict[str, Any] | None:
    row = get(review_id)
    if row is None:
        return None
    now = _now()
    new_meta = dict(row.get("meta") or {})
    if isinstance(meta, dict):
        new_meta.update(meta)
    fields = {
        "status": row["status"] if status is None else str(status),
        "suggestion": row["suggestion"] if suggestion is None else str(suggestion),
        "evidence": row["evidence"] if evidence is None else str(evidence),
        "reason": row["reason"] if reason is None else str(reason),
        "crops_json": wire.dumps(row["crops"] if crops is None else list(crops or []),
                                 ensure_ascii=False, separators=(",", ":")),
        "model": row["model"] if model is None else str(model),
        "decision": row["decision"] if decision is None else str(decision),
        "meta_json": wire.dumps(new_meta, ensure_ascii=False, separators=(",", ":")),
        "updated_at": now,
        "checked_at": now if checked else row["checked_at"],
    }
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "UPDATE evidence_reviews SET status = ?, suggestion = ?, evidence = ?,"
            " reason = ?, crops_json = ?, model = ?, decision = ?, meta_json = ?,"
            " updated_at = ?, checked_at = ? WHERE id = ?",
            (fields["status"], fields["suggestion"][:4000], fields["evidence"][:1000],
             fields["reason"][:1000], fields["crops_json"], fields["model"][:120],
             fields["decision"], fields["meta_json"], fields["updated_at"],
             fields["checked_at"], str(review_id)),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return get(review_id)


def set_decision(review_id: str, decision: Any) -> dict[str, Any]:
    value = str(decision or "").strip().lower()
    if value not in DECISIONS:
        raise PendingError("decision 只接受 adopted / ignored 或空串")
    updated = update_finding(review_id, decision=value, checked=False)
    if updated is None:
        raise PendingError("复核记录不存在")
    return updated


def list_batch(batch_id: str, *, run_id: str = "", pending_id: str = "") -> list[dict[str, Any]]:
    clauses = ["batch_id = ?"]
    params: list[Any] = [str(batch_id)]
    if run_id:
        clauses.append("run_id = ?")
        params.append(str(run_id))
    if pending_id:
        clauses.append("pending_id = ?")
        params.append(str(pending_id))
    con = connect()
    try:
        rows = con.execute(
            "SELECT * FROM evidence_reviews WHERE " + " AND ".join(clauses)
            + " ORDER BY pending_id ASC, created_at ASC, id ASC", tuple(params)
        ).fetchall()
        return [_parse_row(row) for row in rows]
    finally:
        con.close()


def list_item(pending_id: str) -> list[dict[str, Any]]:
    con = connect()
    try:
        rows = con.execute(
            "SELECT * FROM evidence_reviews WHERE pending_id = ?"
            " ORDER BY created_at ASC, id ASC", (str(pending_id),)).fetchall()
        return [_parse_row(row) for row in rows]
    finally:
        con.close()


def latest_run(batch_id: str) -> str:
    con = connect()
    try:
        row = con.execute(
            "SELECT run_id FROM evidence_reviews WHERE batch_id = ?"
            " ORDER BY created_at DESC, id DESC LIMIT 1", (str(batch_id),)).fetchone()
        return str(row["run_id"] or "") if row is not None else ""
    finally:
        con.close()


def summarize_rows(rows: list[dict[str, Any]], *, run_id: str = "",
                   reason: str = "", status: str = "") -> dict[str, Any]:
    counts = {key: 0 for key in ("match", "mismatch", "uncertain", "skipped",
                                 "text_only", "cancelled", "pending")}
    for row in rows:
        key = str(row.get("status") or "pending")
        counts[key] = counts.get(key, 0) + 1
    checked = counts.get("match", 0) + counts.get("mismatch", 0) + counts.get("uncertain", 0)
    skipped = (counts.get("skipped", 0) + counts.get("text_only", 0)
               + counts.get("cancelled", 0))
    pending = counts.get("pending", 0)
    final_status = status or ("running" if pending else "done")
    return {
        "checked": int(checked), "mismatched": int(counts.get("mismatch", 0)),
        "matched": int(counts.get("match", 0)), "uncertain": int(counts.get("uncertain", 0)),
        "skipped": int(skipped), "pending": int(pending),
        "findings": len(rows), "reason": str(reason or ""),
        "run_id": str(run_id or ""), "status": final_status,
        "checked_at": _now(),
    }


def summary(batch_id: str, *, run_id: str = "", reason: str = "") -> dict[str, Any]:
    rows = list_batch(batch_id, run_id=run_id)
    if not rows:
        return summarize_rows([], run_id=run_id, reason=reason, status="empty")
    latest = run_id or max((row.get("run_id") or "" for row in rows), default="")
    if latest:
        rows = [row for row in rows if (row.get("run_id") or "") == latest]
    return summarize_rows(rows, run_id=latest, reason=reason)


def _unreferenced_crops(names: list[str]) -> list[str]:
    unique = [name for name in dict.fromkeys(str(item or "") for item in names) if name]
    if not unique:
        return []
    try:
        con = connect()
    except PendingError:
        return []
    try:
        keep: set[str] = set()
        for name in unique:
            pattern = "%" + name + "%"
            row = con.execute(
                "SELECT 1 FROM evidence_reviews WHERE crops_json LIKE ? LIMIT 1",
                (pattern,)).fetchone()
            if row is not None:
                keep.add(name)
        return [name for name in unique if name not in keep]
    except sqlite3.Error:
        return list(unique)
    finally:
        con.close()


def _drop_crops(rows: list[dict[str, Any]]) -> int:
    names: list[str] = []
    for row in rows:
        for crop in row.get("crops") or []:
            if isinstance(crop, dict) and crop.get("name"):
                names.append(str(crop["name"]))
    candidates = _unreferenced_crops(names)
    if not candidates:
        return 0
    failed = assets.drop_assets({"name": name} for name in candidates)
    failed_names = {str(item.get("name") or "") for item in failed}
    return len([name for name in candidates if name not in failed_names])


def clear_batch(batch_id: str, *, pending_id: str = "") -> dict[str, Any]:
    """清掉本批（或本批某题）复核记录并回收无人引用的裁剪图。"""
    rows = list_batch(batch_id, pending_id=pending_id)
    if not rows:
        return {"cleared": 0, "crops_removed": 0}
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if pending_id:
            con.execute("DELETE FROM evidence_reviews WHERE batch_id = ? AND pending_id = ?",
                        (str(batch_id), str(pending_id)))
        else:
            con.execute("DELETE FROM evidence_reviews WHERE batch_id = ?", (str(batch_id),))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"cleared": len(rows), "crops_removed": _drop_crops(rows)}


def clear_item(pending_id: str) -> dict[str, Any]:
    rows = list_item(pending_id)
    if not rows:
        return {"cleared": 0, "crops_removed": 0}
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM evidence_reviews WHERE pending_id = ?", (str(pending_id),))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"cleared": len(rows), "crops_removed": _drop_crops(rows)}
