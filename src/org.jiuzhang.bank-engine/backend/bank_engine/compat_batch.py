"""中转站批次公共元数据的只读访问：溯源、空列回退与历史回填。

批次数据的归属方是录题插件（workspace 下的 ``pending.db``）；本题库只按显式
关联列 ``exams.source_batch_id`` 回查，读了就丢、不落库、不替对方写任何字节。
``pending.db`` 不存在 / 缺表 / 被锁时一律当「没有批次信息」，绝不打断读路径。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from jzo_plugin_sdk import wire

from . import compat_cache, runtime

PENDING_FILENAME = "pending.db"
_EXT_RE = re.compile(r"\.(pdf|docx?|pptx?|zip)$", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")


def pending_db_path(conn: sqlite3.Connection | None = None) -> Path:
    """定位当前工作区的 pending.db：优先按引擎库所在工作区推导，其次 runtime 注入。"""
    if conn is not None:
        try:
            for row in conn.execute("PRAGMA database_list"):
                if str(row[1]) != "main" or not row[2]:
                    continue
                db_file = Path(str(row[2]))
                if db_file.parent.name == "banks":
                    return db_file.parent.parent / PENDING_FILENAME
                return db_file.parent / PENDING_FILENAME
        except sqlite3.Error:
            pass
    return runtime.workspace_data_dir() / PENDING_FILENAME


def signature(conn: sqlite3.Connection | None = None) -> tuple:
    """pending.db 的文件指纹：批次元数据变了，查重结果缓存也得跟着失效。"""
    return compat_cache.file_signature(pending_db_path(conn))


def norm_title(value: Any) -> str:
    """卷名归一：去首尾空白、去常见后缀、去全部空白、忽略英文大小写。"""
    text = _SPACE_RE.sub("", str(value or "").strip())
    text = _EXT_RE.sub("", text)
    return text.casefold()


def _parse_meta(raw: Any) -> dict[str, Any]:
    try:
        data = wire.loads(str(raw or "{}"))
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _backup_name(raw: Any) -> str:
    try:
        items = wire.loads(str(raw or "[]"))
    except (TypeError, ValueError):
        return ""
    if not isinstance(items, list):
        return ""
    for item in items:
        if isinstance(item, str) and item.strip():
            return Path(item.replace("\\", "/")).name[:200]
    return ""


def _file_name_of(row: dict[str, Any], meta: dict[str, Any]) -> str:
    for value in (meta.get("source_name"), row.get("source_name"),
                  _backup_name(row.get("source_backup")), meta.get("display_name")):
        text = str(value or "").strip()
        if text:
            return Path(text.replace("\\", "/")).name[:200]
    return ""


def _connect_ro(path: Path) -> sqlite3.Connection:
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        conn = sqlite3.connect(str(path), timeout=2.0)
    conn.row_factory = sqlite3.Row
    return conn


def _load_uncached(path: Path) -> dict[str, Any]:
    empty = {"ready": False, "batches": {}, "by_title": {}, "ambiguous_titles": []}
    if not path.is_file():
        return empty
    try:
        conn = _connect_ro(path)
    except sqlite3.Error:
        return empty
    try:
        columns = {
            str(row[1]).lower() for row in conn.execute("PRAGMA table_info(batches)")
        }
        if "batch_id" not in columns:
            return empty
        wanted = ["batch_id"]
        for name in ("source_name", "source_sha256", "meta_json", "created_at",
                     "source_backup", "label"):
            if name in columns:
                wanted.append(name)
        rows = conn.execute("SELECT " + ", ".join(wanted) + " FROM batches").fetchall()
    except sqlite3.Error:
        return empty
    finally:
        conn.close()
    batches: dict[str, dict[str, Any]] = {}
    title_hits: dict[str, list[str]] = {}
    for raw in rows:
        row = {key: raw[key] for key in raw.keys()}
        batch_id = str(row.get("batch_id") or "").strip()
        if not batch_id:
            continue
        meta = _parse_meta(row.get("meta_json"))
        batch = {
            "batch_id": batch_id,
            "source_name": str(row.get("source_name") or "").strip(),
            "display_name": str(meta.get("display_name") or "").strip(),
            "file_name": _file_name_of(row, meta),
            "file_sha256": str(row.get("source_sha256") or "").strip(),
            "created_at": str(row.get("created_at") or "").strip(),
            "meta": meta,
        }
        batches[batch_id] = batch
        for value in (row.get("source_name"), meta.get("source_name"),
                      meta.get("display_name"), meta.get("paper_title")):
            key = norm_title(value)
            if key:
                bucket = title_hits.setdefault(key, [])
                if batch_id not in bucket:
                    bucket.append(batch_id)
    by_title = {key: ids[0] for key, ids in title_hits.items() if len(ids) == 1}
    ambiguous = sorted(key for key, ids in title_hits.items() if len(ids) > 1)
    return {"ready": True, "batches": batches, "by_title": by_title,
            "ambiguous_titles": ambiguous}


def load(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """读当前工作区的批次索引；按 pending.db 文件指纹缓存，改批次自然失效。"""
    path = pending_db_path(conn)
    sig = compat_cache.file_signature(path)
    return compat_cache.cached(
        "pending_batches", (str(path), sig), lambda: _load_uncached(path), max_entries=4)


def match_exam(exam: Any, store: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """按显式批次号或归一后的卷名/原文件名匹配一张批次；重名歧义不猜。"""
    if store is None or not store.get("ready"):
        return None
    batches = store.get("batches") or {}
    by_title = store.get("by_title") or {}

    def value(key: str) -> str:
        try:
            item = exam[key]
        except (KeyError, IndexError, TypeError):
            item = None
        return str(item or "").strip()

    linked = value("source_batch_id")
    if linked and linked in batches:
        return batches[linked]
    for key in (value("name"), value("file_name")):
        normalized = norm_title(key)
        if normalized and normalized in by_title:
            return batches.get(by_title[normalized])
    return None


def match_title(title: Any, store: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if store is None or not store.get("ready"):
        return None
    by_title = store.get("by_title") or {}
    normalized = norm_title(title)
    if not normalized or normalized not in by_title:
        return None
    return (store.get("batches") or {}).get(by_title[normalized])


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number


def raw_fields(batch: dict[str, Any] | None) -> dict[str, Any]:
    """批次的原始字段（ID/文本并存）：调用方按「主列非空优先、空列回退」取用。"""
    if not isinstance(batch, dict):
        return {}
    meta = batch.get("meta") if isinstance(batch.get("meta"), dict) else {}
    school_ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
    if not school_ids and str(meta.get("school_id") or "").strip():
        school_ids = [str(meta.get("school_id")).strip()]
    semester = str(meta.get("semester") or "").strip()
    return {
        "source_batch_id": str(batch.get("batch_id") or "").strip(),
        "file_name": str(batch.get("file_name") or "").strip(),
        "file_sha256": str(batch.get("file_sha256") or "").strip(),
        "created_at": str(batch.get("created_at") or "").strip(),
        "year": _int_or_none(meta.get("year")),
        "month": _int_or_none(meta.get("month")),
        "mock_round": _int_or_none(meta.get("mock_round")),
        "semester": semester if semester in ("上学期", "下学期") else None,
        "region_id": _int_or_none(meta.get("region_id")),
        "exam_level_id": _int_or_none(meta.get("exam_level_id")),
        "exam_type_id": _int_or_none(meta.get("exam_type_id")),
        "grade_id": _int_or_none(meta.get("grade_id")),
        "subject_id": _int_or_none(meta.get("subject_id")),
        "exam_org_id": _int_or_none(meta.get("exam_org_id")),
        "region_text": str(meta.get("region") or "").strip(),
        "exam_level_text": str(meta.get("exam_level") or "").strip(),
        "exam_type_text": str(meta.get("exam_type") or "").strip(),
        "grade_text": str(meta.get("grade") or "").strip(),
        "subject_text": str(meta.get("subject") or "").strip(),
        "org_name": str(meta.get("exam_org_name") or "").strip(),
        "body": str(meta.get("body") or "").strip(),
        "school_ids": school_ids,
    }


__all__ = [
    "load", "match_exam", "match_title", "norm_title", "pending_db_path",
    "raw_fields", "signature",
]
