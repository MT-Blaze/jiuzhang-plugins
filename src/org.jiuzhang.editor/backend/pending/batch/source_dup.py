"""文件级查重的一次性索引：50/600 份文件同请求时不反复扫 batches 表。"""
from __future__ import annotations
from typing import Any
from jzo_plugin_sdk import wire
from ..db import SOURCE_SHA256_RE, connect
from .batches import _source_name_key


def _approved_count(raw: Any) -> int:
    try:
        data = wire.loads(raw or "[]")
    except (TypeError, ValueError):
        return 0
    return len(data) if isinstance(data, list) else 0


def _info_of(row: Any) -> dict[str, Any]:
    live = int(row["live"] or 0)
    return {
        "batch_id": str(row["batch_id"]),
        "source_name": str(row["source_name"] or ""),
        "created_at": str(row["created_at"] or ""),
        "pending_count": live,
        "approved_count": _approved_count(row["approved_json"]),
        "done": live == 0,
    }


def build_index() -> dict[str, Any]:
    '一次查询建好 sha → 命中批次、归一文件名 → 批次清单两份索引。'
    con = connect()
    try:
        rows = con.execute(
            "SELECT b.batch_id, b.source_name, b.created_at, b.approved_json,"
            " b.source_sha256,"
            " (SELECT COUNT(*) FROM pending_questions q"
            "  WHERE q.batch_id = b.batch_id) AS live"
            " FROM batches b ORDER BY b.created_at ASC, b.batch_id ASC"
        ).fetchall()
    finally:
        con.close()
    by_sha_lists: dict[str, list[dict[str, Any]]] = {}
    by_name: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        info = _info_of(row)
        sha = str(row["source_sha256"] or "").strip().lower()
        if SOURCE_SHA256_RE.match(sha):
            by_sha_lists.setdefault(sha, []).append(info)
        key = _source_name_key(row["source_name"])
        if len(key) >= 4:
            by_name.setdefault(key, []).append(info)
    by_sha = {
        sha: next((one for one in items if one["pending_count"] > 0), items[0])
        for sha, items in by_sha_lists.items()
    }
    return {"by_sha": by_sha, "by_name": by_name}


def find_by_sha(index: dict[str, Any], source_sha256: Any) -> dict[str, Any] | None:
    '同 sha 的已导入批次（含已录完）；没有就回 None。'
    text = str(source_sha256 or "").strip().lower()
    if not SOURCE_SHA256_RE.match(text):
        return None
    found = (index.get("by_sha") or {}).get(text)
    return dict(found) if isinstance(found, dict) else None


def find_name_matches(index: dict[str, Any], source_name: Any) -> list[dict[str, Any]]:
    '归一文件名相同的其它批次（仅提示，不拦导入）。'
    key = _source_name_key(source_name)
    if len(key) < 4:
        return []
    rows = (index.get("by_name") or {}).get(key) or []
    return [dict(row) for row in rows if isinstance(row, dict)]


def remember_created(index: dict[str, Any], *, source_sha256: Any,
                     source_name: Any, batch_id: str, pending_count: int = 0,
                     approved_count: int = 0, done: bool = False,
                     created_at: str = "") -> None:
    '本请求新建的批次补进索引：后面的同名/同 sha 文件按旧口径能看到它。'
    info = {
        "batch_id": str(batch_id or ""),
        "source_name": str(source_name or ""),
        "created_at": str(created_at or ""),
        "pending_count": int(pending_count or 0),
        "approved_count": int(approved_count or 0),
        "done": bool(done),
    }
    sha = str(source_sha256 or "").strip().lower()
    if SOURCE_SHA256_RE.match(sha):
        by_sha = index.setdefault("by_sha", {})
        if sha not in by_sha:
            by_sha[sha] = dict(info)
    key = _source_name_key(source_name)
    if len(key) >= 4:
        by_name = index.setdefault("by_name", {})
        by_name.setdefault(key, []).append(dict(info))


__all__ = ["build_index", "find_by_sha", "find_name_matches", "remember_created"]
