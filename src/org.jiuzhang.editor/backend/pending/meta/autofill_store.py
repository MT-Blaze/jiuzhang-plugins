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
    display_name_of,
    parse_source_name,
    resolve_ids,
)
from .autofill_school import academic_year_of, register_school
from .manual import (
    POISONED_MANUAL_FIELDS,
    _is_empty,
    _records,
    _trace,
    mark_manual,
    release_poisoned_manual,
)

# 字典查询的软预算：超过它就把这一轮降级成「只写文件名规则命中的字段」，
# 字典在后台线程里继续取，取到后补写——上传不许为了一次字典查询排队。
DICT_BUDGET_SECONDS = 0.1
# 字典快照在进程里留多久：老师改字典后最多一分钟就对上，上传路径不再查库。
DICT_TTL_SECONDS = 60.0
# 取字典失败后的冷却：引擎没装 / 回空载荷时不在每一次调用上反复冷启（防惊群）。
DICT_RETRY_SECONDS = 0.2

_DICT_LOCK = threading.Lock()
_DICT_DATA: dict[str, Any] | None = None
_DICT_AT = 0.0
_DICT_MS = 0.0
# single-flight：同一时刻只允许一个构建线程。它跑完把结果写进上面的缓存，
# 所有等它的请求（包括预算超时先返回的那些）下一次直接命中——不会各自冷启，
# 也不会把已经取到的结果丢在某个调用自己的临时盒子里。
_DICT_JOB: threading.Thread | None = None
_DICT_DONE: threading.Event | None = None
_DICT_FAILED_AT = 0.0
# 作废代数：invalidate 之后，先前在飞的构建就算跑完也不许回填旧字典。
_DICT_GEN = 0


def _usable_dicts(found: Any) -> bool:
    """六类字典至少有一类非空才算「字典到了」。

    引擎没建库 / 读库失败时回的是六键全空的结构；那不是可用快照。把它当成功
    缓存 60 秒，后面每一批都会「不降级、但一个 ID 都认不出」——比超时更坏。
    """
    if not isinstance(found, dict) or not found:
        return False
    return any(isinstance(value, list) and value for value in found.values())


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
            # 只收自己那一格：invalidate 之后可能已经起了新一代的构建线程，
            # 旧线程收尾时不许把新线程的引用抹掉。
            if _DICT_JOB is worker:
                _DICT_JOB = None
            done.set()

    _DICT_JOB = threading.Thread(target=_work, name="jzo-meta-dict", daemon=True)
    _DICT_JOB.start()
    return done


def dict_snapshot(*, force: bool = False,
                  allow_stale: bool = False) -> tuple[dict[str, Any] | None, float]:
    """进程内缓存的字典快照；冷启动最多等 DICT_BUDGET_SECONDS 秒。

    返回 (字典, 本次实际耗时秒)。超时返回 (None, 耗时)，但**构建线程继续跑**，
    跑完就进缓存：下一批预填与后台补写直接命中，不会各自冷启、各自超时。
    allow_stale=True 只给读回路径（反查名字）：宁可拿一份刚过期的快照，
    也不让面板首帧把已有主键显示成空白；预填路径不传，只认新鲜字典。
    """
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
    # 等的时候不能拿着 _DICT_LOCK：构建线程收尾也要那把锁。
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
        # 在飞的旧构建作废：代数一变它就写不进缓存；这里把引用一起摘掉，
        # 下一次预填立刻起新一代的构建线程，不必先等旧线程跑完那 100ms。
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


# ---------------------------------------------------------------- 并进 meta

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
    # 读回路径允许拿一份刚过期的快照：主键已经在库里，晚半拍刷新字典也比让
    # 面板首帧把「哈尔滨 / 哈三中 / 学校统考」显示成空白强。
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
        if source in ("filename", "filename-guess", "file-time", "school"):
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


def prefill_batch(batch_id: Any, source_name: Any, *, file_time: Any = None,
                  force: bool = False) -> dict[str, Any]:
    """建批次那一刻，把文件名建议写进这一批的 meta_json。

    三条硬规矩：
    1. **幂等**：这一批已经预填过、或老师已经填过任何一项，就不再重跑；
    2. **不覆盖**：老师改过的字段（留痕 source=manual）与一切非空值原样保留；
    3. **不拖慢上传**：纯解析毫秒级，字典查询有 100ms 软预算；查不到就只写
       文件名规则命中的字段，字典到了在后台把缺的补上。

    ``force=True`` 只给**数据修复**用：跳过第 1 条幂等闸（那一批早年被空值污染过、
    留痕被清掉后要按当前字典重算一遍）；第 2 条手填保护照旧，merge_into_meta 里
    source=manual 的字段一个都不碰。普通上传/建批绝不传它。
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
        if (not force and has_user_meta(meta)
                and not (block.get("degraded") and not degraded)):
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
    """字典迟到时的补写：等到快照可用，再跑一遍同一套合并（非空值一律不覆盖）。

    单飞构建的完成事件就在 dict_snapshot 里：它一返回字典，这一拍立刻重跑，
    不必再等固定节拍。50ms 只是两次探测之间的让路，不是补写的延迟预算。
    """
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
