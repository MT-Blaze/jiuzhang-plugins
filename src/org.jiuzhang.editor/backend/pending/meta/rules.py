'中转站的公共元数据规则：卷名落库、学校 ID、以及向题目文档的同步。'
from __future__ import annotations
import copy
import re
import secrets
import sqlite3
from typing import Any
from ...questions import store as questions
from jzo_plugin_sdk.contract import CONTRACT_VERSION
from jzo_plugin_sdk.naming import semester_applies
from ..db import (
    GROUP_ITEM_SEP,
    GROUP_SEP,
    META_NAME_LIMIT,
    PendingError,
    connect,
)
from .ids import (
    META_ID_FIELDS,
    META_ID_LABELS,
    meta_id,
)
from .autofill import display_name_of
from .autofill_school import academic_year_of
from .sync import (  # noqa: F401 — 同步落地已拆到 sync.py，这里转出旧名字，导入路径不变
    apply_meta_to_document,
    contract_probe,
    sync_approved_sources,
    sync_batch_sources,
    sync_dictionary_schools,
)
_STEM_KEY_SAFE = re.compile(r"[^A-Za-z0-9_-]")
def stem_key_of(value: Any) -> str:
    """按题目号派生题干引用：s_ + 8–64 位 [A-Za-z0-9_-]（契约 STEM_KEY_RE）。"""
    raw = str(value or "").strip()
    suffix = _STEM_KEY_SAFE.sub("", raw[2:] if raw[:2] in ("q_", "p_") else raw)
    if not suffix:
        suffix = secrets.token_hex(8)
    if len(suffix) < 8:
        suffix = (suffix + "0" * 8)[:8]
    return "s_" + suffix[:64]
def ensure_contract_defaults(document: dict[str, Any]) -> dict[str, Any]:
    '写库前把 3.0 的三列必填补齐：stem_key / prompt / ordinal。'
    out = copy.deepcopy(document)
    if not str(out.get("schema_version") or "").strip():
        out["schema_version"] = CONTRACT_VERSION
    if not str(out.get("stem_key") or "").strip():
        out["stem_key"] = stem_key_of(out.get("id"))
    if not isinstance(out.get("prompt"), str):
        out["prompt"] = ""
    if not isinstance(out.get("ordinal"), int) or isinstance(out.get("ordinal"), bool):
        out["ordinal"] = 1
    return out
def clean_text(value: Any, limit: int) -> str:
    """去首尾空白、压掉中间空白；超长截断。"""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]
def _school_ids_from_payload(payload: dict[str, Any]) -> list[str]:
    '考试主体只许**一所**学校：最多收一个字典 ID。'
    from . import dictionary
    ids: list[str] = []
    primary = clean_text(payload.get("school_id"), 40)
    if primary and dictionary.SCHOOL_ID_RE.match(primary):
        ids.append(primary)
    if not ids:
        raw_ids = payload.get("school_ids")
        if isinstance(raw_ids, list):
            for item in raw_ids:
                school_id = clean_text(item, 40)
                if school_id and school_id not in ids:
                    ids.append(school_id)
                    break  # 单校约束：后面的一律不收
    if not ids:
        raw_names = payload.get("schools")
        if isinstance(raw_names, list):
            for item in raw_names:
                name = clean_text(item, 120)
                if not name:
                    continue
                try:
                    record = dictionary.find_or_create_by_name(name)
                except dictionary.MetaDictError as exc:
                    raise PendingError(str(exc)) from exc
                if record["id"] not in ids:
                    ids.append(record["id"])
                break  # 单校约束：只认第一所
    if ids:
        try:
            dictionary.get_schools(ids)
        except dictionary.MetaDictError as exc:
            raise PendingError(str(exc)) from exc
    return ids
def _school_full_name(school_ids: list[str]) -> str:
    '按字典 ID 现查学校全称：题库落 ``dict_exam_orgs`` 时认这一个规范名。'
    if not school_ids:
        return ""
    from . import dictionary
    try:
        rows = dictionary.get_schools(school_ids, strict=False)
    except dictionary.MetaDictError:
        return ""
    for row in rows:
        name = clean_text(row.get("full_name"), 120)
        if name:
            return name
    return ""
def _filled(value: Any) -> bool:
    'PATCH 空值语义：None / 空串 / 空数组 / 空对象都算「没填」，不覆盖原值。'
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple)):
        return bool(value)
    return True


# 老师手动明确清空的标记实现住在 clears.py（manual / sync 共用）。
from .clears import CLEARABLE_FIELDS, cleared_fields_of, is_name_only


def _school_entity(school_ids: list[str]) -> dict[str, Any] | None:
    '按学校 ID 取字典实体（含所在地 region_id / 城市名）；取不到回 None。'
    if not school_ids:
        return None
    from . import dictionary
    try:
        rows = dictionary.get_schools(school_ids, strict=False)
    except Exception:  # noqa: BLE001 — 字典暂时读不到不拦保存
        return None
    for row in rows:
        if isinstance(row, dict):
            return row
    return None


def _school_region(school_ids: list[str]) -> tuple[int, str] | None:
    '学校实体所在地：(region_id, 城市/省名)。学校没有登记地区时回 None。'
    row = _school_entity(school_ids)
    if not row:
        return None
    raw = row.get("region_id")
    try:
        region_id = int(raw)
    except (TypeError, ValueError):
        return None
    if region_id <= 0:
        return None
    name = clean_text(row.get("region") or row.get("province"), 64)
    return region_id, name


def enforce_school_region(meta: Any) -> dict[str, Any]:
    """学校实体是所在地的权威：选了学校（有 region_id）就按学校所在地落地区。

    显式清空 region 时允许留空，绝不填一个和学校矛盾的地区；学校实体缺地区时
    保留原值（无从判断冲突）。返回新 dict，不改入参。
    """
    data = dict(meta) if isinstance(meta, dict) else {}
    cleared = cleared_fields_of(data)
    ids = [str(item) for item in (data.get("school_ids") or []) if str(item).strip()]
    primary = str(data.get("school_id") or "").strip()
    if primary and primary not in ids:
        ids.insert(0, primary)
    if not ids:
        return data
    if "region" in cleared:
        data["region"] = ""
        data["region_id"] = None
        return data
    found = _school_region(ids)
    if found is None:
        return data
    region_id, name = found
    data["region_id"] = region_id
    if name:
        data["region"] = name
    else:
        data["region"] = ""
    return data


def normalize_batch_meta(payload: Any, previous: Any = None) -> dict[str, Any]:
    '把老师填的公共字段规整成底座口径：字段缺失/空值表示未填，不覆盖原批次值；显式清空标记才清旧值。'
    from . import dictionary
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise PendingError("公共元数据必须是对象")
    prior = dict(previous) if isinstance(previous, dict) else {}
    prior.pop("subject", None)
    prior.pop("subject_id", None)
    # 改卷名只落 display_name：不接受其它字段、不重算学校/地区/考试层级，也不跑预填。
    name_only = is_name_only(payload)
    prior_cleared = cleared_fields_of(prior)
    incoming_cleared = set() if name_only else cleared_fields_of(payload)
    # 同一请求里既带了非空新值又带清空标记：新值优先（老师重新填了）。
    for field in list(incoming_cleared):
        if field == "body":
            has_value = any(_filled(payload.get(key)) for key in
                            ("body", "school_id", "school_ids", "schools"))
        else:
            has_value = _filled(payload.get(field))
        if has_value:
            incoming_cleared.discard(field)
    cleared = prior_cleared | incoming_cleared
    for field in list(cleared):
        if field == "body":
            has_value = any(_filled(payload.get(key)) for key in
                            ("body", "school_id", "school_ids", "schools"))
        else:
            has_value = _filled(payload.get(field))
        if has_value:
            cleared.discard(field)
    merged = dict(prior)
    merged.pop("cleared_fields", None)
    merged.pop("clear_fields", None)
    for field in cleared:
        if field == "body":
            for key in ("body", "school", "schools", "school_id", "school_ids",
                        "exam_org_name"):
                merged.pop(key, None)
        elif field == "region":
            merged.pop("region", None)
            merged.pop("region_id", None)
        elif field == "grade":
            merged.pop("grade", None)
            merged.pop("grade_id", None)
        elif field == "exam_level":
            merged.pop("exam_level", None)
            merged.pop("exam_level_id", None)
        elif field == "exam_type":
            merged.pop("exam_type", None)
            merged.pop("exam_type_id", None)
        elif field == "year":
            merged.pop("year", None)
            merged.pop("academic_year", None)
        elif field == "semester":
            merged.pop("semester", None)
            merged.pop("academic_year", None)
        else:
            merged.pop(field, None)
    if name_only:
        incoming = {key: payload[key] for key in ("display_name",)
                    if _filled(payload.get(key))}
    else:
        incoming = {key: value for key, value in payload.items()
                    if key not in ("subject", "subject_id", "cleared_fields",
                                   "clear_fields", "name_only") and _filled(value)}
    incoming_ids = incoming.get("school_ids")
    incoming_schools = incoming.get("schools")
    if (isinstance(incoming_ids, list) and incoming_ids) \
            or (isinstance(incoming_schools, list) and incoming_schools) \
            or (isinstance(incoming.get("school_id"), str) and incoming.get("school_id").strip()):
        merged.pop("school_ids", None)
        merged.pop("schools", None)
        merged.pop("school_id", None)
    merged.update(incoming)
    merged.pop("subject", None)
    merged.pop("subject_id", None)
    year: int | None = None
    raw_year = str(merged.get("year") or "").strip()
    if raw_year:
        if not raw_year.isdigit():
            raise PendingError("年份只能填数字")
        year = int(raw_year)
        if not 1900 <= year <= 2100:
            raise PendingError("年份要在 1900–2100 之间")
    month: int | None = None
    raw_month = str(merged.get("month") or "").strip()
    if raw_month:
        if not raw_month.isdigit():
            raise PendingError("月份只能填数字")
        month = int(raw_month)
        if not 1 <= month <= 12:
            raise PendingError("月份要在 1–12 之间")
    mock_round: int | None = None
    raw_round = str(merged.get("mock_round") or "").strip()
    if raw_round:
        if not raw_round.isdigit():
            raise PendingError("模考轮次只能填数字")
        mock_round = int(raw_round)
        if not 1 <= mock_round <= 10:
            raise PendingError("模考轮次要在 1–10 之间")
    semester = clean_text(merged.get("semester"), 8)
    if semester and semester not in ("上学期", "下学期"):
        raise PendingError("学期只能是上学期或下学期")
    merged.pop("exam_org_id", None)
    merged.pop("exam_org_name", None)
    if name_only:
        school_ids = [str(item) for item in (merged.get("school_ids") or [])
                      if str(item).strip()]
        primary = clean_text(merged.get("school_id"), 40)
        if primary and primary not in school_ids:
            school_ids.insert(0, primary)
        school_ids = school_ids[:1]
        school_id = school_ids[0] if school_ids else primary
    else:
        school_ids = _school_ids_from_payload(merged)
        school_id = school_ids[0] if school_ids else clean_text(merged.get("school_id"), 40)
    if school_id and not dictionary.SCHOOL_ID_RE.match(school_id):
        raise PendingError("学校编号不合法：请从学校候选里选")
    exam_type = clean_text(merged.get("exam_type"), 64)
    meta = {
        "year": year,
        "region": clean_text(merged.get("region"), 64),
        "grade": clean_text(merged.get("grade"), 20),
        "body": clean_text(merged.get("body"), 64),
        "exam_type": exam_type,
        "exam_level": clean_text(merged.get("exam_level"), 32),
        "month": month,
        "mock_round": mock_round,
        "semester": semester if semester_applies(exam_type) else "",
        "academic_year": academic_year_of(
            year, semester if semester_applies(exam_type) else ""),
        "school_ids": school_ids,
        "school_id": school_id,
    }
    for field in META_ID_FIELDS:
        if field == "exam_org_id":
            meta[field] = None
            continue
        meta[field] = meta_id(merged.get(field), META_ID_LABELS[field])
    # 学校实体所在地区是权威：选了学校就把地区对齐到学校所在地；老师明确清空
    # 地区时允许留空（不填错值）。学校简称同样以字典当前值为准。
    if school_ids and not name_only:
        entity = _school_entity(school_ids)
        if entity and "body" not in cleared:
            short = clean_text(entity.get("short_name") or entity.get("full_name"), 64)
            if short:
                meta["body"] = short
        if "region" in cleared:
            meta["region"] = ""
            meta["region_id"] = None
        else:
            found = _school_region(school_ids)
            if found is not None:
                region_id, region_name = found
                meta["region_id"] = region_id
                if region_name:
                    meta["region"] = region_name
    if cleared:
        meta["cleared_fields"] = sorted(cleared)
    archived = ""
    if prior:
        archived = str(prior.get("source_name") or "")
        if not archived:
            block = prior.get("autofill")
            if isinstance(block, dict):
                archived = str(block.get("source_name") or "")
    if not archived:
        archived = str(merged.get("source_name") or "")
    source_name = clean_text(archived, META_NAME_LIMIT)
    if _filled(incoming.get("display_name")):
        display = clean_text(display_name_of(incoming.get("display_name")), META_NAME_LIMIT)
    elif str(prior.get("display_name") or "").strip():
        display = clean_text(display_name_of(prior.get("display_name")), META_NAME_LIMIT)
    else:
        display = clean_text(display_name_of(merged.get("source_name")), META_NAME_LIMIT)
    meta["source_name"] = source_name
    meta["display_name"] = display or display_name_of(source_name)
    return meta
def remember_meta(con: sqlite3.Connection, meta: dict[str, Any]) -> None:
    """记住这次用过的公共字段与明细学校：下次自动带出（学科不再进历史）。"""
    now = questions.now_iso()
    pairs: list[tuple[str, str]] = [
        ("region", str(meta.get("region") or "")),
        ("body", str(meta.get("body") or "")),
        ("exam_type", str(meta.get("exam_type") or "")),
    ]
    school_ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
    schools: list[str] = []
    if school_ids:
        placeholders = ",".join("?" for _ in school_ids)
        rows = con.execute(
            f"SELECT id, short_name FROM schools WHERE id IN ({placeholders})", school_ids
        ).fetchall()
        by_id = {str(row["id"]): str(row["short_name"]) for row in rows}
        schools = [by_id[school_id] for school_id in school_ids if school_id in by_id]
    pairs.extend(("school", name) for name in schools)
    body = str(meta.get("body") or "").strip()
    if body and schools:
        stale = [
            str(row["value"])
            for row in con.execute(
                "SELECT value FROM meta_history WHERE kind = 'group'"
            ).fetchall()
            if str(row["value"]).partition(GROUP_SEP)[0] == body
        ]
        for value in stale:
            con.execute(
                "DELETE FROM meta_history WHERE kind = 'group' AND value = ?", (value,)
            )
        pairs.append(("group", body + GROUP_SEP + GROUP_ITEM_SEP.join(schools)))
    for kind, value in pairs:
        text = value.strip()
        if not text:
            continue
        con.execute(
            "INSERT INTO meta_history (kind, value, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT(kind, value) DO UPDATE SET updated_at = excluded.updated_at",
            (kind, text, now),
        )
def meta_history(limit: int = 12) -> dict[str, Any]:
    """公共字段的历史值：最近用过的排前面，供下次开批次时自动带出。"""
    count = max(1, min(int(limit or 12), 50))
    con = connect()
    try:
        rows = con.execute(
            "SELECT kind, value FROM meta_history ORDER BY updated_at DESC, value ASC"
        ).fetchall()
    finally:
        con.close()
    history: dict[str, list[str]] = {}
    groups: dict[str, list[str]] = {}
    for row in rows:
        kind = str(row["kind"] or "")
        value = str(row["value"] or "")
        if not kind or not value:
            continue
        if kind == "group":
            body, _, raw = value.partition(GROUP_SEP)
            names = [name for name in raw.split(GROUP_ITEM_SEP) if name]
            if body and names and body not in groups and len(groups) < count:
                groups[body] = names
            continue
        if kind in ("subject", "subject_id"):
            continue
        items = history.setdefault(kind, [])
        if value not in items and len(items) < count:
            items.append(value)
    return {"history": history, "groups": groups}
