'预填结果的落库：引擎字典快照、字段合并与 ``batches.meta_json`` 写入。'
from __future__ import annotations
import threading
import time
from typing import Any
from jzo_plugin_sdk import wire
from ...questions import store as questions
from .autofill import (
    ID_FIELDS,
    VALUE_FIELDS,
    display_name_of,
    parse_source_name,
    resolve_ids,
)
from .autofill_previous import _name_by_id, _previous_metas, apply_previous_defaults
from .autofill_school import academic_year_of, register_school
from .manual import (
    POISONED_MANUAL_FIELDS,
    _is_empty,
    _records,
    _trace,
    mark_manual,
    release_poisoned_manual,
)
DICT_BUDGET_SECONDS = 0.1
DICT_TTL_SECONDS = 60.0
DICT_RETRY_SECONDS = 0.2
_DICT_LOCK = threading.Lock()
_DICT_DATA: dict[str, Any] | None = None
_DICT_AT = 0.0
_DICT_MS = 0.0
_DICT_JOB: threading.Thread | None = None
_DICT_DONE: threading.Event | None = None
_DICT_FAILED_AT = 0.0
_DICT_GEN = 0
def _usable_dicts(found: Any) -> bool:
    '六类字典至少有一类非空才算「字典到了」。'
    if not isinstance(found, dict) or not found:
        return False
    return any(isinstance(value, list) and value for value in found.values())
def _fetch_dicts() -> dict[str, Any] | None:
    '一次字典查询：引擎侧只读口 bank.provider.dictionaries()。'
    try:
        from jzo_plugin_sdk import backends as backend_client
        found = backend_client.call("bank.provider", "dictionaries")
    except Exception:  # noqa: BLE001 - 字典缺席是常态，绝不向上抛
        return None
    return found if isinstance(found, dict) else None
def _start_dict_job_locked() -> threading.Event:
    """按 single-flight 起一个构建线程（调用方必须持有 _DICT_LOCK）。"""
    global _DICT_JOB, _DICT_DONE
    done = threading.Event()
    _DICT_DONE = done
    generation = _DICT_GEN
    def _work() -> None:
        global _DICT_DATA, _DICT_AT, _DICT_MS, _DICT_FAILED_AT, _DICT_JOB
        started = time.monotonic()
        found = _fetch_dicts()
        spent = time.monotonic() - started
        worker = threading.current_thread()
        with _DICT_LOCK:
            if generation == _DICT_GEN and _usable_dicts(found):
                _DICT_DATA = found
                _DICT_AT = time.monotonic()
                _DICT_MS = spent
            elif generation == _DICT_GEN:
                _DICT_FAILED_AT = time.monotonic()
            if _DICT_JOB is worker:
                _DICT_JOB = None
            done.set()
    _DICT_JOB = threading.Thread(target=_work, name="jzo-meta-dict", daemon=True)
    _DICT_JOB.start()
    return done
def dict_snapshot(*, force: bool = False,
                  allow_stale: bool = False) -> tuple[dict[str, Any] | None, float]:
    '进程内缓存的字典快照；冷启动最多等 DICT_BUDGET_SECONDS 秒。'
    global _DICT_DATA, _DICT_AT, _DICT_MS
    started = time.monotonic()
    with _DICT_LOCK:
        if not force and _DICT_DATA is not None and started - _DICT_AT < DICT_TTL_SECONDS:
            return _DICT_DATA, _DICT_MS
        before = _DICT_AT
        done = _DICT_DONE if _DICT_JOB is not None and _DICT_JOB.is_alive() else None
        if done is None:
            if not force and time.monotonic() - _DICT_FAILED_AT < DICT_RETRY_SECONDS:
                if allow_stale and _DICT_DATA is not None:
                    return _DICT_DATA, _DICT_MS
                return None, time.monotonic() - started
            done = _start_dict_job_locked()
    remaining = max(0.0, DICT_BUDGET_SECONDS - (time.monotonic() - started))
    finished = done.wait(remaining)
    with _DICT_LOCK:
        if _DICT_DATA is not None:
            fresh = time.monotonic() - _DICT_AT < DICT_TTL_SECONDS
            rebuilt = force and _DICT_AT > before
            if finished or rebuilt or (not force and (fresh or allow_stale)):
                return _DICT_DATA, _DICT_MS
    return None, time.monotonic() - started
def invalidate_dict_snapshot() -> None:
    """字典写完立刻作废旧快照：下一批预填必须按新简称认学校，不能等 60 秒。"""
    global _DICT_DATA, _DICT_AT, _DICT_FAILED_AT, _DICT_GEN, _DICT_JOB, _DICT_DONE
    with _DICT_LOCK:
        _DICT_GEN += 1
        _DICT_DATA = None
        _DICT_AT = 0.0
        _DICT_FAILED_AT = 0.0
        _DICT_JOB = None
        _DICT_DONE = None
def _school_row_of(name: str) -> dict[str, Any] | None:
    """学校字典（pending.db 的 schools 表）里按全称 / 简称精确找。"""
    text = str(name or "").strip()
    if not text:
        return None
    try:
        from . import dictionary
        rows = dictionary.list_schools(text, 20).get("schools") or []
    except Exception:  # noqa: BLE001 - 字典读不到就当没匹配上
        return None
    for row in rows:
        if text in (str(row.get("full_name") or ""), str(row.get("short_name") or "")):
            return row
    return None
def has_user_meta(meta: Any) -> bool:
    """这一批是不是已经被填过（老师填的或以前预填过的）：填过就不再自动重跑。"""
    if not isinstance(meta, dict) or not meta:
        return False
    if isinstance(meta.get("autofill"), dict):
        return True
    for name in VALUE_FIELDS + ("school_ids",):
        if not _is_empty(meta.get(name)):
            return True
    return False
def merge_into_meta(meta: Any, fields: dict[str, Any], *, source_name: Any,
                    degraded: bool = False, dict_seconds: float = 0.0,
                    now: str = "") -> dict[str, Any]:
    '把建议并进已有 meta：**只落 ID 与数值**，名称字符串一个字节都不进库。'
    base = dict(meta) if isinstance(meta, dict) else {}
    records = _records(base)
    applied: list[str] = []
    kept: list[str] = []
    for name in ("region", "grade", "exam_type", "exam_level"):
        record = fields.get(name)
        if not isinstance(record, dict):
            continue
        prior = records.get(name) if isinstance(records.get(name), dict) else None
        if prior is not None and prior.get("source") in ("manual", "cleared"):
            kept.append(name)
            continue
        ident = record.get("id")
        id_key = ID_FIELDS[name]
        if _is_empty(ident):
            records[name] = _trace(record)
            continue
        base[id_key] = int(ident)
        records[name] = _trace(record)
        applied.append(name)
    for name in ("year", "month", "mock_round", "semester"):
        record = fields.get(name)
        if not isinstance(record, dict):
            continue
        value = record.get("value")
        if _is_empty(value):
            continue
        prior = records.get(name) if isinstance(records.get(name), dict) else None
        if prior is not None and prior.get("source") in ("manual", "cleared"):
            kept.append(name)
            continue
        if not _is_empty(base.get(name)) and prior is None:
            kept.append(name)
            continue
        base[name] = value
        records[name] = _trace(record)
        applied.append(name)
    school = fields.get("school") if isinstance(fields.get("school"), dict) else None
    school_locked = any(
        isinstance(records.get(key), dict)
        and str(records.get(key).get("source") or "") in ("manual", "cleared")
        for key in ("school", "school_ids", "body")
    )
    if school is not None and not _is_empty(school.get("id")) and not school_locked:
        if _is_empty(base.get("school_ids")):
            base["school_ids"] = [str(school["id"])]
            base["school_id"] = str(school["id"])
            applied.append("school")
        records["school"] = _trace(school)
    if not isinstance(base.get("school_ids"), list):
        base["school_ids"] = []
    if not isinstance(base.get("school_id"), str):
        base["school_id"] = ""
    academic_year = academic_year_of(base.get("year"), base.get("semester"))
    if academic_year:
        base["academic_year"] = academic_year
    else:
        base.pop("academic_year", None)
    for key in ("body", "exam_org_name", "region", "grade", "subject", "subject_id",
                "exam_type", "exam_level", "schools", "school_details"):
        base.pop(key, None)
    records.pop("subject", None)
    records.pop("subject_id", None)
    applied = [name for name in applied if name not in ("subject", "subject_id")]
    kept = [name for name in kept if name not in ("subject", "subject_id")]
    original = str(source_name or "").strip()
    if original:
        if not str(base.get("source_name") or "").strip():
            base["source_name"] = original
        if not str(base.get("display_name") or "").strip():
            base["display_name"] = display_name_of(original)
    base["autofill"] = {
        "source_name": str(source_name or ""),
        "applied_at": now or questions.now_iso(),
        "degraded": bool(degraded),
        "dict_ms": round(float(dict_seconds) * 1000.0, 1),
        "applied": applied,
        "kept": kept,
        "fields": records,
    }
    return base
def hydrate_names(meta: Any, *, con: Any = None) -> dict[str, Any]:
    '读取侧：把 meta 里的字典主键反查成名字，供规则层与界面使用。'
    data = dict(meta) if isinstance(meta, dict) else {}
    if not data:
        return data
    data.pop("subject", None)
    data.pop("subject_id", None)
    dicts, _spent = dict_snapshot(allow_stale=True)
    for name, key, id_key in (
        ("grade", "grades", "grade_id"),
        ("subject", "subjects", "subject_id"),
        ("exam_type", "exam_types", "exam_type_id"),
        ("region", "regions", "region_id"),
        ("exam_level", "exam_levels", "exam_level_id"),
    ):
        if not _is_empty(data.get(name)):
            continue
        value = _name_by_id(dicts, key, data.get(id_key))
        if value:
            data[name] = value
    school_ids = [str(item) for item in data.get("school_ids") or [] if str(item)]
    primary = str(data.get("school_id") or "")
    if primary and primary not in school_ids:
        school_ids.insert(0, primary)
    if school_ids:
        rows = _school_rows(school_ids, con)
        if rows:
            # 学校按实体 ID 引用：展示名称以字典当前值为准，旧文本快照不许盖过字典名。
            data["school_details"] = rows
            data["schools"] = [str(row.get("short_name") or row.get("full_name") or "")
                               for row in rows]
            data["body"] = str(rows[0].get("short_name") or rows[0].get("full_name") or "")
            data["exam_org_name"] = str(rows[0].get("full_name")
                                        or rows[0].get("short_name") or "")
    academic_year = academic_year_of(data.get("year"), data.get("semester"))
    if academic_year:
        data["academic_year"] = academic_year
    return data
def strip_names(meta: Any) -> dict[str, Any]:
    '写入侧：**自动预填**出来的名称文本不落库，只留主键、数值与卷名底档。'
    data = dict(meta) if isinstance(meta, dict) else {}
    records = _records(data)
    for key in ("region", "grade", "subject", "subject_id", "exam_type", "exam_level", "body",
                "exam_org_name"):
        record = records.get(key) if isinstance(records.get(key), dict) else None
        source = str((record or {}).get("source") or "")
        if key in ("subject", "subject_id") or source in ("filename", "filename-guess",
                                                           "file-time", "school"):
            data.pop(key, None)
    data.pop("schools", None)
    data.pop("school_details", None)
    if isinstance(records, dict):
        records = {key: value for key, value in records.items()
                   if key not in ("subject", "subject_id")}
    block = data.get("autofill")
    if isinstance(block, dict) and isinstance(block.get("fields"), dict):
        fields: dict[str, Any] = {}
        for name, record in block["fields"].items():
            if name in ("subject", "subject_id"):
                continue
            fields[name] = _trace(record) if isinstance(record, dict) else record
        applied = [item for item in (block.get("applied") or [])
                   if item not in ("subject", "subject_id")]
        data["autofill"] = {**block, "fields": fields, "applied": applied}
    return data
def _school_rows(ids: list[str], con: Any = None) -> list[dict[str, Any]]:
    """按 ID 取学校明细。给了连接就在同一条连接上读——写事务里另开连接会卡死。"""
    wanted = [str(item) for item in ids if str(item)]
    if not wanted:
        return []
    if con is not None:
        try:
            placeholders = ",".join("?" for _ in wanted)
            rows = con.execute(
                "SELECT id, full_name, short_name FROM schools"
                " WHERE id IN (" + placeholders + ")", wanted,
            ).fetchall()
            found = {str(row["id"]): dict(row) for row in rows}
            return [found[item] for item in wanted if item in found]
        except Exception:  # noqa: BLE001 - 读不到就当查不出名字
            return []
    try:
        from . import dictionary
        return list(dictionary.get_schools(wanted, strict=False) or [])
    except Exception:  # noqa: BLE001 - 字典读不到就当查不出名字
        return []
def _dict_names(dicts: dict[str, Any] | None) -> dict[str, list[str]]:
    found = dicts or {}
    return {
        "grades": [str(row.get("name") or "")
                   for row in found.get("grades") or [] if isinstance(row, dict)],
        "subjects": [str(row.get("name") or "")
                     for row in found.get("subjects") or [] if isinstance(row, dict)],
        "regions": [str(row.get("name") or "")
                    for row in found.get("regions") or [] if isinstance(row, dict)],
    }
def _remember_names(batch_id: str, source_name: str) -> None:
    '把原文件名底档、默认卷名与列表标题补进库：与「解析出什么」无关。'
    from .. import db
    name = str(source_name or "").strip()
    if not batch_id or not name:
        return
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT meta_json, source_name FROM batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            con.rollback()
            return
        try:
            meta = wire.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta.pop("subject", None)
        meta.pop("subject_id", None)
        changed = False
        if not str(meta.get("source_name") or "").strip():
            meta["source_name"] = name[:120]
            changed = True
        if not str(meta.get("display_name") or "").strip():
            meta["display_name"] = display_name_of(name)[:120]
            changed = True
        current_title = str(row["source_name"] or "").strip()
        title = display_name_of(name)[:120]
        same_original = bool(current_title) and display_name_of(current_title) == title
        if title and title != current_title and (not current_title or same_original):
            con.execute(
                "UPDATE batches SET source_name = ? WHERE batch_id = ?",
                (title, batch_id),
            )
            changed = True
        if not changed:
            con.rollback()
            return
        con.execute(
            "UPDATE batches SET meta_json = ? WHERE batch_id = ?",
            (wire.dumps(meta, ensure_ascii=False, separators=(",", ":")), batch_id),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
def prefill_batch(batch_id: Any, source_name: Any, *, file_time: Any = None,
                  force: bool = False) -> dict[str, Any]:
    '建批次那一刻，把文件名建议写进这一批的 meta_json。'
    from .. import db
    text_id = str(batch_id or "").strip()
    if not text_id:
        return {"applied": False, "reason": "no_batch", "applied_fields": []}
    name = str(source_name or "").strip()
    if not name:
        return {"applied": False, "reason": "no_source_name", "applied_fields": []}
    _remember_names(text_id, name)
    dicts, dict_seconds = dict_snapshot()
    degraded = dicts is None
    parsed = parse_source_name(name, dict_names=_dict_names(dicts), file_time=file_time)
    fields = parsed.get("fields") or {}
    resolve_ids(fields, dicts, flat=str(parsed.get("flat") or ""),
                school_lookup=_school_row_of)
    register_school(fields)
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT meta_json FROM batches WHERE batch_id = ?", (text_id,)
        ).fetchone()
        if row is None:
            con.rollback()
            return {"applied": False, "reason": "no_batch", "applied_fields": []}
        try:
            meta = wire.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta.pop("subject", None)
        meta.pop("subject_id", None)
        block = meta.get("autofill") if isinstance(meta.get("autofill"), dict) else {}
        if (not force and has_user_meta(meta)
                and not (block.get("degraded") and not degraded)):
            con.rollback()
            return {"applied": False, "reason": "already_filled", "applied_fields": [],
                    "meta": meta}
        previous = _previous_metas(con, text_id)
        if not fields and not previous:
            con.rollback()
            return {"applied": False, "reason": "nothing_parsed", "applied_fields": [],
                    "warnings": parsed.get("warnings") or []}
        parsed_names = set(fields.keys())
        merged = merge_into_meta(meta, fields, source_name=name, degraded=degraded,
                                 dict_seconds=dict_seconds)
        if previous:
            merged = apply_previous_defaults(merged, previous, dicts, skip=parsed_names)
        if not degraded:
            try:
                from .rules import enforce_school_region
                merged = enforce_school_region(merged)
            except Exception:  # noqa: BLE001 - 一致性兜底失败不拦预填落库
                pass
        merged = strip_names(merged)
        con.execute("UPDATE batches SET meta_json = ? WHERE batch_id = ?",
                    (wire.dumps(merged, ensure_ascii=False, separators=(",", ":")), text_id))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    report = merged.get("autofill") or {}
    if degraded:
        threading.Thread(target=_deferred_prefill, args=(text_id, name, file_time),
                         name="jzo-meta-late", daemon=True).start()
    return {
        "applied": bool(report.get("applied")),
        "reason": "ok" if report.get("applied") else "kept_all",
        "batch_id": text_id,
        "meta": merged,
        "applied_fields": list(report.get("applied") or []),
        "kept": list(report.get("kept") or []),
        "degraded": degraded,
        "dict_ms": report.get("dict_ms"),
        "warnings": parsed.get("warnings") or [],
    }
def _deferred_prefill(batch_id: str, source_name: str, file_time: Any) -> None:
    '字典迟到时的补写：等到快照可用，再跑一遍同一套合并（非空值一律不覆盖）。'
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        dicts, _spent = dict_snapshot()
        if dicts is not None:
            try:
                prefill_batch(batch_id, source_name, file_time=file_time)
            except Exception:  # noqa: BLE001 - 补写失败不许影响已经落好的一版
                return
            return
        time.sleep(0.05)
__all__ = [
    "DICT_BUDGET_SECONDS",
    "DICT_RETRY_SECONDS",
    "DICT_TTL_SECONDS",
    "POISONED_MANUAL_FIELDS",
    "release_poisoned_manual",
    "dict_snapshot",
    "hydrate_names",
    "has_user_meta",
    "mark_manual",
    "merge_into_meta",
    "prefill_batch",
    "strip_names",
]
