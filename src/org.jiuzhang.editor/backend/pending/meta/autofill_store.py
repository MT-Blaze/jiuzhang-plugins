"""预填结果的落库：引擎字典快照、字段合并与 ``batches.meta_json`` 写入。

与 ``autofill.py`` 分工：那边是纯函数（文件名 → 字段建议），这边只碰库与引擎，
幂等、不覆盖手填、字典查询有 100ms 软预算——上传路径不为它排队。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from jzo_plugin_sdk import wire

from ...questions import store as questions
from .autofill import (
    ID_FIELDS,
    VALUE_FIELDS,
    _field,
    display_name_of,
    parse_source_name,
    resolve_ids,
)
from .autofill_school import academic_year_of, register_school

# 字典查询的软预算：超过它就把这一轮降级成「只写文件名规则命中的字段」，
# 字典在后台线程里继续取，取到后补写——上传不许为了一次字典查询排队。
DICT_BUDGET_SECONDS = 0.1
# 字典快照在进程里留多久：老师改字典后最多一分钟就对上，上传路径不再查库。
DICT_TTL_SECONDS = 60.0

_DICT_LOCK = threading.Lock()
_DICT_DATA: dict[str, Any] | None = None
_DICT_AT = 0.0
_DICT_MS = 0.0


def _fetch_dicts() -> dict[str, Any] | None:
    """一次字典查询：引擎侧只读口 bank.provider.dictionaries()。

    引擎没装、没起来或还没建库时回 None——预填宁可没有 ID，也不许把上传带崩。
    """
    try:
        from jzo_plugin_sdk import backends as backend_client

        found = backend_client.call("bank.provider", "dictionaries")
    except Exception:  # noqa: BLE001 - 字典缺席是常态，绝不向上抛
        return None
    return found if isinstance(found, dict) else None


def dict_snapshot(*, force: bool = False) -> tuple[dict[str, Any] | None, float]:
    """进程内缓存的字典快照；冷启动最多等 DICT_BUDGET_SECONDS 秒。

    返回 (字典, 本次实际耗时秒)。超时返回 (None, 耗时)，工作线程继续取，
    取到就进缓存，下一批直接命中——上传路径不为字典排队。
    """
    global _DICT_DATA, _DICT_AT, _DICT_MS
    now = time.monotonic()
    if not force and _DICT_DATA is not None and now - _DICT_AT < DICT_TTL_SECONDS:
        return _DICT_DATA, _DICT_MS
    with _DICT_LOCK:
        if not force and _DICT_DATA is not None:
            if time.monotonic() - _DICT_AT < DICT_TTL_SECONDS:
                return _DICT_DATA, _DICT_MS
        box: dict[str, Any] = {}
        started = time.monotonic()

        def _work() -> None:
            found = _fetch_dicts()
            if found is not None:
                box["data"] = found

        worker = threading.Thread(target=_work, name="jzo-meta-dict", daemon=True)
        worker.start()
        worker.join(DICT_BUDGET_SECONDS)
        spent = time.monotonic() - started
        if "data" in box:
            _DICT_DATA = box["data"]
            _DICT_AT = time.monotonic()
            _DICT_MS = spent
            return _DICT_DATA, spent
        return None, spent


def invalidate_dict_snapshot() -> None:
    """字典写完立刻作废旧快照：下一批预填必须按新简称认学校，不能等 60 秒。"""
    global _DICT_DATA, _DICT_AT
    with _DICT_LOCK:
        _DICT_DATA = None
        _DICT_AT = 0.0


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


# ---------------------------------------------------------------- 并进 meta

def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == 0


def _records(meta: Any) -> dict[str, Any]:
    block = meta.get("autofill") if isinstance(meta, dict) else None
    fields = block.get("fields") if isinstance(block, dict) else None
    return dict(fields) if isinstance(fields, dict) else {}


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
    """把建议并进已有 meta：**只落 ID 与数值**，名称字符串一个字节都不进库。

    关系型口径（主公 2026-12-05 定稿）：批次只存 region_id / grade_id / subject_id /
    exam_type_id / school_ids 这类主键，名称在读取时按字典反查；卷名是例外——
    ``source_name`` 留原文件名底档、``display_name`` 是老师可改的正式卷名。
    手填过的字段（source=manual）以后一律不碰。
    """
    base = dict(meta) if isinstance(meta, dict) else {}
    records = _records(base)
    applied: list[str] = []
    kept: list[str] = []
    for name in ("region", "grade", "subject", "exam_type", "exam_level"):
        record = fields.get(name)
        if not isinstance(record, dict):
            continue
        prior = records.get(name) if isinstance(records.get(name), dict) else None
        if prior is not None and prior.get("source") == "manual":
            kept.append(name)
            continue
        ident = record.get("id")
        id_key = ID_FIELDS[name]
        if _is_empty(ident):
            # 名字不在字典里：只留「认过但没对上」的留痕，名字不落库。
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
        if prior is not None and prior.get("source") == "manual":
            kept.append(name)
            continue
        if not _is_empty(base.get(name)) and prior is None:
            kept.append(name)
            continue
        base[name] = value
        records[name] = _trace(record)
        applied.append(name)
    school = fields.get("school") if isinstance(fields.get("school"), dict) else None
    if school is not None and not _is_empty(school.get("id")):
        if _is_empty(base.get("school_ids")):
            base["school_ids"] = [str(school["id"])]
            base["school_id"] = str(school["id"])
            applied.append("school")
        records["school"] = _trace(school)
    if not isinstance(base.get("school_ids"), list):
        base["school_ids"] = []
    if not isinstance(base.get("school_id"), str):
        base["school_id"] = ""
    # 学年是派生列：年份 + 学期一定，它就一定；老师手改年份时跟着重算。
    # 学期空着就不写——宁可留空，也不替老师编一个学年区间。
    academic_year = academic_year_of(base.get("year"), base.get("semester"))
    if academic_year:
        base["academic_year"] = academic_year
    else:
        base.pop("academic_year", None)
    for key in ("body", "exam_org_name", "region", "grade", "subject", "exam_type",
                "exam_level", "schools", "school_details"):
        base.pop(key, None)
    # 卷名：预填只做两件加法——底档缺了就写原文件名（带后缀），正式名缺了就用
    # 去掉扩展名的原文件名（老师看的是卷名，.pdf 这种后缀没有信息量）。
    # 老师改过的 display_name 不在这里覆盖（改名不触发重新解析）。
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


def _trace(record: dict[str, Any]) -> dict[str, Any]:
    """字段留痕：来源、命中的字典主键与冲突说明；**名称值不存**。"""
    return {
        "source": str(record.get("source") or ""),
        "id": record.get("id"),
        "id_source": str(record.get("id_source") or ""),
        "conflict": str(record.get("conflict") or ""),
        "note": str(record.get("note") or ""),
    }


def mark_manual(previous: Any, meta: Any) -> dict[str, Any]:
    """老师改过哪个字段，就在 meta 里记一条 source=manual。

    逐字段比对：值变了的算老师改的；值没变的自动值留痕原样保留。
    """
    before = previous if isinstance(previous, dict) else {}
    after = dict(meta) if isinstance(meta, dict) else {}
    records = _records(before)
    for name in VALUE_FIELDS:
        if before.get(name) == after.get(name):
            continue
        records[name] = _trace(_field(after.get(name), "manual"))
    school_ids = after.get("school_ids")
    if isinstance(school_ids, list) and list(before.get("school_ids") or []) != list(school_ids):
        records["school_ids"] = _trace(_field(school_ids, "manual"))
    block = before.get("autofill") if isinstance(before.get("autofill"), dict) else {}
    after["autofill"] = {
        "source_name": str(block.get("source_name") or ""),
        "applied_at": str(block.get("applied_at") or questions.now_iso()),
        "degraded": False,
        "dict_ms": block.get("dict_ms") or 0.0,
        "applied": [],
        "kept": [],
        "fields": records,
    }
    return after

# ---------------------------------------------------------------- 名称反查


def _name_by_id(dicts: dict[str, Any] | None, key: str, ident: Any) -> str:
    if ident in (None, ""):
        return ""
    for row in (dicts or {}).get(key) or []:
        if isinstance(row, dict) and str(row.get("id")) == str(ident):
            return str(row.get("name") or "")
    return ""


def hydrate_names(meta: Any, *, con: Any = None) -> dict[str, Any]:
    """读取侧：把 meta 里的字典主键反查成名字，供规则层与界面使用。

    库里只存主键（region_id / grade_id / subject_id / exam_type_id / school_ids），
    名称一个都不存；每次要名字时按当前字典现查，改名也就不用回写任何一行。
    旧数据里已经有的文本字段原样保留，一个都不覆盖。
    """
    data = dict(meta) if isinstance(meta, dict) else {}
    if not data:
        return data
    dicts, _spent = dict_snapshot()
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
    if school_ids and (_is_empty(data.get("body")) or _is_empty(data.get("school_details"))):
        rows = _school_rows(school_ids, con)
        if rows:
            if _is_empty(data.get("school_details")):
                data["school_details"] = rows
            if _is_empty(data.get("schools")):
                data["schools"] = [str(row.get("short_name") or row.get("full_name") or "")
                                   for row in rows]
            if _is_empty(data.get("body")):
                data["body"] = str(rows[0].get("short_name") or rows[0].get("full_name") or "")
            if _is_empty(data.get("exam_org_name")):
                data["exam_org_name"] = str(rows[0].get("full_name")
                                             or data.get("body") or "")
    # 学年按当前年份 + 学期现算：老批次没这一列，年份手改过之后也不许留旧值。
    academic_year = academic_year_of(data.get("year"), data.get("semester"))
    if academic_year:
        data["academic_year"] = academic_year
    return data


def strip_names(meta: Any) -> dict[str, Any]:
    """写入侧：**自动预填**出来的名称文本不落库，只留主键、数值与卷名底档。

    老师亲手填的名字（source=manual）与没有 ID 可言的历史文本原样保留——
    那些名字在字典里没有对应行，抹掉就等于把老师的输入丢了。
    """
    data = dict(meta) if isinstance(meta, dict) else {}
    records = _records(data)
    for key in ("region", "grade", "subject", "exam_type", "exam_level", "body",
                "exam_org_name"):
        record = records.get(key) if isinstance(records.get(key), dict) else None
        source = str((record or {}).get("source") or "")
        if source in ("filename", "filename-guess", "file-time"):
            data.pop(key, None)
    # 展示用的学校明细是回执临时查出来的，不落库。
    data.pop("schools", None)
    data.pop("school_details", None)
    block = data.get("autofill")
    if isinstance(block, dict) and isinstance(block.get("fields"), dict):
        fields: dict[str, Any] = {}
        for name, record in block["fields"].items():
            fields[name] = _trace(record) if isinstance(record, dict) else record
        data["autofill"] = {**block, "fields": fields}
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

# ---------------------------------------------------------------- 落库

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
    """把原文件名底档、默认卷名与列表标题补进库：与「解析出什么」无关。

    立批后预填可能一个字段都认不出（散文、图片卷），但卷名仍要有默认值；
    只在两个键空着时补写，老师改过的 display_name 一个字都不动。
    **列表卡片读的是 batches.source_name 这一列**：建批次这一刻就写去后缀的卷名
    （原文件名留在 meta.source_name / autofill.source_name 做底档），列表首行才不
    会挂着一个 .pdf。列上已经有别的名字（老师改过卷名 / 打回重入带下来的）一律不动。
    """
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
        changed = False
        if not str(meta.get("source_name") or "").strip():
            meta["source_name"] = name[:120]
            changed = True
        if not str(meta.get("display_name") or "").strip():
            meta["display_name"] = display_name_of(name)[:120]
            changed = True
        current_title = str(row["source_name"] or "").strip()
        title = display_name_of(name)[:120]
        # 只在列上还空着、或还挂着「同一个原文件名（带后缀）」时才改写：
        # 老师改过的卷名 / 打回重入带下来的名字一律不动。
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


def prefill_batch(batch_id: Any, source_name: Any, *, file_time: Any = None) -> dict[str, Any]:
    """建批次那一刻，把文件名建议写进这一批的 meta_json。

    三条硬规矩：
    1. **幂等**：这一批已经预填过、或老师已经填过任何一项，就不再重跑；
    2. **不覆盖**：老师改过的字段（留痕 source=manual）与一切非空值原样保留；
    3. **不拖慢上传**：纯解析毫秒级，字典查询有 100ms 软预算；查不到就只写
       文件名规则命中的字段，字典到了在后台把缺的补上。
    """
    from .. import db

    text_id = str(batch_id or "").strip()
    if not text_id:
        return {"applied": False, "reason": "no_batch", "applied_fields": []}
    name = str(source_name or "").strip()
    if not name:
        return {"applied": False, "reason": "no_source_name", "applied_fields": []}
    # 先钉底档与默认卷名：后面即使一个字段都认不出，卷名也不会是空的。
    _remember_names(text_id, name)
    dicts, dict_seconds = dict_snapshot()
    degraded = dicts is None
    parsed = parse_source_name(name, dict_names=_dict_names(dicts), file_time=file_time)
    fields = parsed.get("fields") or {}
    resolve_ids(fields, dicts, flat=str(parsed.get("flat") or ""),
                school_lookup=_school_row_of)
    register_school(fields)
    if not fields:
        return {"applied": False, "reason": "nothing_parsed", "applied_fields": [],
                "warnings": parsed.get("warnings") or []}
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
        block = meta.get("autofill") if isinstance(meta.get("autofill"), dict) else {}
        if has_user_meta(meta) and not (block.get("degraded") and not degraded):
            con.rollback()
            return {"applied": False, "reason": "already_filled", "applied_fields": [],
                    "meta": meta}
        merged = merge_into_meta(meta, fields, source_name=name, degraded=degraded,
                                 dict_seconds=dict_seconds)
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
    """字典迟到时的补写：等到快照可用，再跑一遍同一套合并（非空值一律不覆盖）。"""
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        dicts, _spent = dict_snapshot()
        if dicts is not None:
            try:
                prefill_batch(batch_id, source_name, file_time=file_time)
            except Exception:  # noqa: BLE001 - 补写失败不许影响已经落好的一版
                return
            return
        time.sleep(0.2)



__all__ = [
    "DICT_BUDGET_SECONDS",
    "DICT_TTL_SECONDS",
    "dict_snapshot",
    "hydrate_names",
    "has_user_meta",
    "mark_manual",
    "merge_into_meta",
    "prefill_batch",
    "strip_names",
]
