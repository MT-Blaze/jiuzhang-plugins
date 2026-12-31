"""MCP 助手待审工作区：独立 SQLite，只经宿主插件读写。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
沿用参考项目 ``mathbank/mcp_workspace.py`` 的「不可变批次 + 预检码 + 逐题回执」
语义；存储由参考的 JSON 目录改为九章口径的 SQLite + TOML 文本列，路径落在
当前工作区数据目录 ``mcp_workspace.db``，不触碰主题库库文件。
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths

LOCAL_TZ = timezone(timedelta(hours=8))
KEY_RE_CHARS = "0123456789abcdef"
MAX_SUBMISSION = 20
MAX_PDF_SUBMISSION = 20

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_batches (
    id             TEXT PRIMARY KEY,
    payload_sha256 TEXT NOT NULL,
    title          TEXT NOT NULL,
    version_code   TEXT NOT NULL DEFAULT '',
    count          INTEGER NOT NULL,
    created_at     TEXT NOT NULL,
    manifest_toml  TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mcp_questions (
    batch_id      TEXT NOT NULL,
    idx           INTEGER NOT NULL,
    target_qid    TEXT NOT NULL,
    proposal_toml TEXT NOT NULL,
    format_issue  TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (batch_id, idx)
);
CREATE TABLE IF NOT EXISTS mcp_previews (
    batch_id  TEXT PRIMARY KEY,
    token     TEXT NOT NULL,
    signature TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_receipts (
    batch_id        TEXT NOT NULL,
    idx             INTEGER NOT NULL,
    question_id     TEXT NOT NULL,
    payload_sha256  TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (batch_id, idx)
);
"""


class WorkspaceError(ValueError):
    """用户可读的工作区错误，不含路径/令牌。"""


def _now() -> str:
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def _toml_dumps(value: Any) -> str:
    from jzo_plugin_sdk import toml_io
    return toml_io.dumps(_clean_toml(value))


def _toml_loads(text: str) -> dict[str, Any]:
    from jzo_plugin_sdk import toml_io
    loaded = toml_io.loads(text) if text else {}
    return loaded if isinstance(loaded, dict) else {}


def _clean_toml(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _clean_toml(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_clean_toml(item) for item in value if item is not None]
    return value


def canonical_digest(value: Any) -> str:
    from jzo_plugin_sdk import wire
    text = wire.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_row(payload: Any) -> str:
    return canonical_digest(payload)


def _connect() -> sqlite3.Connection:
    path = paths.mcp_workspace_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 5000")
    try:
        con.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        pass
    con.executescript(_SCHEMA)
    if int(con.execute("PRAGMA user_version").fetchone()[0]) < 1:
        con.execute("PRAGMA user_version = 1")
    return con


def create_batch(batch_id: str, payload_sha256: str, title: str, version_code: str,
                 questions: list[dict[str, Any]], manifest: dict[str, Any]) -> dict[str, Any]:
    if not (isinstance(batch_id, str) and len(batch_id) == 32
            and all(char in KEY_RE_CHARS for char in batch_id)):
        raise WorkspaceError("批次编号不合法")
    if not 1 <= len(questions) <= MAX_SUBMISSION:
        raise WorkspaceError(f"一次最多暂存 {MAX_SUBMISSION} 道题")
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute("SELECT * FROM mcp_batches WHERE id = ?", (batch_id,)).fetchone()
        if existing is not None:
            con.rollback()
            if str(existing["payload_sha256"]) != payload_sha256:
                raise WorkspaceError("批次编号冲突，请重新提交。")
            return get_batch(batch_id)
        now = _now()
        con.execute(
            "INSERT INTO mcp_batches (id, payload_sha256, title, version_code, count, created_at, manifest_toml)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (batch_id, payload_sha256, title, version_code, len(questions), now,
             _toml_dumps(manifest)))
        for index, row in enumerate(questions):
            con.execute(
                "INSERT INTO mcp_questions (batch_id, idx, target_qid, proposal_toml, format_issue)"
                " VALUES (?, ?, ?, ?, ?)",
                (batch_id, index, row["target_qid"], _toml_dumps(row["proposal"]),
                 row.get("format_issue") or ""))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return get_batch(batch_id)


def get_batch(batch_id: str) -> dict[str, Any]:
    if not (isinstance(batch_id, str) and len(batch_id) == 32
            and all(char in KEY_RE_CHARS for char in batch_id)):
        raise WorkspaceError("请使用题库提供的完整批次编号。")
    con = _connect()
    try:
        row = con.execute("SELECT * FROM mcp_batches WHERE id = ?", (batch_id,)).fetchone()
        if row is None:
            raise WorkspaceError("找不到该批次，可能已移除或来自另一份题库。")
        question_rows = con.execute(
            "SELECT * FROM mcp_questions WHERE batch_id = ? ORDER BY idx", (batch_id,)).fetchall()
        receipt_rows = con.execute(
            "SELECT * FROM mcp_receipts WHERE batch_id = ? ORDER BY idx", (batch_id,)).fetchall()
        preview = con.execute(
            "SELECT * FROM mcp_previews WHERE batch_id = ?", (batch_id,)).fetchone()
    finally:
        con.close()
    return {
        "id": str(row["id"]),
        "payload_sha256": str(row["payload_sha256"]),
        "title": str(row["title"]),
        "version_code": str(row["version_code"]),
        "count": int(row["count"]),
        "created_at": str(row["created_at"]),
        "manifest": _toml_loads(str(row["manifest_toml"] or "")),
        "questions": [
            {"idx": int(item["idx"]), "target_qid": str(item["target_qid"]),
             "proposal": _toml_loads(str(item["proposal_toml"] or "")),
             "format_issue": str(item["format_issue"] or "")}
            for item in question_rows],
        "receipts": {
            int(item["idx"]): {"question_id": str(item["question_id"]),
                               "payload_sha256": str(item["payload_sha256"]),
                               "created_at": str(item["created_at"])}
            for item in receipt_rows},
        "preview": ({"token": str(preview["token"]), "signature": str(preview["signature"]),
                     "created_at": str(preview["created_at"])} if preview is not None else None),
    }


def save_preview(batch_id: str, token: str, signature: str) -> None:
    con = _connect()
    try:
        con.execute(
            "INSERT INTO mcp_previews (batch_id, token, signature, created_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(batch_id) DO UPDATE SET token=excluded.token,"
            " signature=excluded.signature, created_at=excluded.created_at",
            (batch_id, token, signature, _now()))
        con.commit()
    finally:
        con.close()


def clear_preview(batch_id: str) -> None:
    con = _connect()
    try:
        con.execute("DELETE FROM mcp_previews WHERE batch_id = ?", (batch_id,))
        con.commit()
    finally:
        con.close()


def record_receipt(batch_id: str, idx: int, question_id: str, payload_sha256: str) -> None:
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT OR IGNORE INTO mcp_receipts (batch_id, idx, question_id, payload_sha256, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (batch_id, int(idx), question_id, payload_sha256, _now()))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def list_batches() -> dict[str, Any]:
    con = _connect()
    try:
        rows = con.execute(
            "SELECT b.id, b.title, b.count, b.created_at,"
            " (SELECT COUNT(*) FROM mcp_receipts r WHERE r.batch_id = b.id) AS saved"
            " FROM mcp_batches b ORDER BY b.created_at DESC, b.id DESC").fetchall()
    finally:
        con.close()
    items = []
    for row in rows:
        count, saved = int(row["count"]), int(row["saved"])
        items.append({
            "batch_id": str(row["id"]), "title": str(row["title"]), "count": count,
            "saved": saved, "remaining": count - saved,
            "status": "saved" if saved == count else ("partial" if saved else "pending_review"),
            "created_at": str(row["created_at"]),
        })
    return {"items": items, "total": len(items)}


__all__ = ["MAX_PDF_SUBMISSION", "MAX_SUBMISSION", "WorkspaceError", "canonical_digest",
           "clear_preview", "create_batch", "digest_row", "get_batch", "list_batches",
           "record_receipt", "save_preview"]
