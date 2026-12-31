"""来源卷公共元数据解析：题库 ``exams`` 为主，空列回退到原批次的「批次公共元数据」。

口径：
- 每道题的来源卷事实住在 ``stem_exams → exams``（显式关系，全部平等）；
- ``subject / grade / year / exam_type / exam_level / region`` 六项是核心字段，
  ``exams`` 对应列非空即权威；列为空时按 ``exams.source_batch_id`` 回查
  ``pending.db`` 的批次元数据补齐（老题没写批次号的按归一后的卷名唯一匹配）；
- 返回结构只给应用层拼装用，不写回契约文档、不新增 JSON 列。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable

from . import compat_batch, compat_cache
from .dao_base import chunks, in_sql

CORE_FIELDS = ("subject", "grade", "year", "exam_type", "exam_level", "region")


def _value(row: Any, key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except (IndexError, KeyError, TypeError):
        return default


def _fetch(conn: sqlite3.Connection, sql: str, params: tuple | list = ()) -> list:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _index_uncached(conn: sqlite3.Connection) -> dict[str, Any]:
    def by_id(table: str, name_col: str = "name") -> dict[int, str]:
        return {
            int(row["id"]): str(row[name_col] or "")
            for row in _fetch(conn, "SELECT id, " + name_col + " FROM " + table)
        }

    subjects = by_id("dict_subjects")
    grades = by_id("dict_grades")
    exam_types = by_id("dict_exam_types")
    exam_levels = by_id("dict_exam_levels")
    regions = by_id("dim_regions")
    orgs = by_id("dict_exam_orgs")
    schools: dict[str, dict[str, Any]] = {}
    for row in _fetch(conn, "SELECT id, code, name, short_name, region, region_id "
                           "FROM dim_schools"):
        code = str(_value(row, "code") or "").strip()
        if code:
            schools[code] = {
                "id": int(row["id"]),
                "name": str(row["name"] or ""),
                "short_name": str(row["short_name"] or ""),
                "region": str(row["region"] or ""),
                "region_id": _value(row, "region_id"),
            }

    def names_forward(mapping: dict[int, str]) -> dict[str, int]:
        result: dict[str, int] = {}
        for key, value in mapping.items():
            text = str(value or "").strip()
            if text and text not in result:
                result[text] = key
        return result

    return {
        "subject": subjects,
        "grade": grades,
        "exam_type": exam_types,
        "exam_level": exam_levels,
        "region": regions,
        "org": orgs,
        "schools": schools,
        "name_to_id": {
            "subject": names_forward(subjects),
            "grade": names_forward(grades),
            "exam_type": names_forward(exam_types),
            "exam_level": names_forward(exam_levels),
            "region": names_forward(regions),
        },
    }


def dict_index(conn: sqlite3.Connection) -> dict[str, Any]:
    """字典索引：整库未变时缓存复用；所有查询都是单表 SELECT。"""
    sig = compat_cache.signature(conn)
    return compat_cache.cached("exam_meta_index", (sig,), lambda: _index_uncached(conn))


def _pick_id(exam_id: Any, raw_id: Any, raw_text: Any, key: str,
             index: dict[str, Any]) -> tuple[int | None, str]:
    table = index.get(key) or {}
    try:
        number = int(exam_id) if exam_id not in (None, "") else None
    except (TypeError, ValueError):
        number = None
    if number is not None and number in table:
        return number, "exam"
    try:
        number = int(raw_id) if raw_id not in (None, "") else None
    except (TypeError, ValueError):
        number = None
    if number is not None and number in table:
        return number, "batch"
    text = str(raw_text or "").strip()
    if text:
        mapped = (index.get("name_to_id") or {}).get(key, {}).get(text)
        if mapped is not None and mapped in table:
            return int(mapped), "batch_text"
    return None, ""


def _name_of(table: dict[int, str], number: int | None) -> str:
    if number is None:
        return ""
    return str(table.get(int(number)) or "")


def _school_names(schools: list[Any], index: dict[str, Any]) -> str:
    for row in schools or []:
        short = str(_value(row, "short_name") or "").strip()
        full = str(_value(row, "name") or "").strip()
        if short or full:
            return short or full
    return ""


def _school_full(schools: list[Any], index: dict[str, Any]) -> str:
    for row in schools or []:
        full = str(_value(row, "name") or _value(row, "short_name") or "").strip()
        if full:
            return full
    return ""


def _batch_schools(raw: dict[str, Any], index: dict[str, Any]) -> list[dict[str, Any]]:
    lookup = index.get("schools") or {}
    return [lookup[code] for code in (raw.get("school_ids") or []) if code in lookup]


def _empty_meta() -> dict[str, Any]:
    return {
        "subject": "", "grade": "", "year": "", "exam_type": "", "exam_level": "",
        "region": "", "school": "", "org": "", "month": "", "semester": "",
        "mock_round": "", "file_name": "", "file_sha256": "",
    }


def resolve_exam_meta(exam: Any, link: Any, schools: list[Any] | None,
                      store: dict[str, Any], index: dict[str, Any]) -> dict[str, Any]:
    """一张来源卷 → 可展示/可比较的公共元数据（含回退来源标注）。"""
    schools = list(schools or [])
    batch = compat_batch.match_exam(exam, store)
    raw = compat_batch.raw_fields(batch)
    sources: dict[str, str] = {}
    meta = _empty_meta()

    subject_id, source = _pick_id(
        _value(exam, "subject_id"), raw.get("subject_id"), raw.get("subject_text"),
        "subject", index)
    meta["subject"] = _name_of(index["subject"], subject_id)
    sources["subject"] = source if meta["subject"] else ""

    grade_id, source = _pick_id(
        _value(exam, "grade_id"), raw.get("grade_id"), raw.get("grade_text"),
        "grade", index)
    meta["grade"] = _name_of(index["grade"], grade_id)
    sources["grade"] = source if meta["grade"] else ""

    year = _value(exam, "year")
    if year in (None, ""):
        year = raw.get("year")
        sources["year"] = "batch" if year not in (None, "") else ""
    else:
        sources["year"] = "exam"
    meta["year"] = int(year) if year not in (None, "") else ""

    type_id, source = _pick_id(
        _value(exam, "exam_type_id"), raw.get("exam_type_id"), raw.get("exam_type_text"),
        "exam_type", index)
    meta["exam_type"] = _name_of(index["exam_type"], type_id)
    sources["exam_type"] = source if meta["exam_type"] else ""

    level_id, source = _pick_id(
        _value(exam, "exam_level_id"), raw.get("exam_level_id"), raw.get("exam_level_text"),
        "exam_level", index)
    meta["exam_level"] = _name_of(index["exam_level"], level_id)
    sources["exam_level"] = source if meta["exam_level"] else ""

    region_id, source = _pick_id(
        _value(exam, "region_id"), raw.get("region_id"), raw.get("region_text"),
        "region", index)
    if region_id is None:
        for school in _batch_schools(raw, index):
            candidate = school.get("region_id")
            if candidate is not None and int(candidate) in index["region"]:
                region_id, source = int(candidate), "batch_school"
                break
    if region_id is None:
        for row in schools:
            candidate = _value(row, "region_id")
            if candidate is not None and int(candidate) in index["region"]:
                region_id, source = int(candidate), "exam_school"
                break
    if region_id is None:
        for row in schools:
            text = str(_value(row, "region") or "").strip()
            mapped = index["name_to_id"]["region"].get(text)
            if mapped is not None and mapped in index["region"]:
                region_id, source = int(mapped), "exam_school"
                break
    meta["region"] = _name_of(index["region"], region_id)
    sources["region"] = source if meta["region"] else ""

    ref_sources: dict[str, str] = {}
    school_text = _school_names(schools, index)
    if school_text:
        meta["school"] = school_text
        ref_sources["school"] = "exam"
    elif raw.get("school_ids"):
        batch_schools = _batch_schools(raw, index)
        if batch_schools:
            meta["school"] = str(batch_schools[0].get("short_name")
                                 or batch_schools[0].get("name") or "")
            ref_sources["school"] = "batch"

    org_id = _value(exam, "exam_org_id")
    org_name = _name_of(index["org"], int(org_id)) if org_id not in (None, "") else ""
    if org_name:
        meta["org"] = org_name
        ref_sources["org"] = "exam"
    else:
        full = _school_full(schools, index)
        if full:
            meta["org"] = full
            ref_sources["org"] = "exam"
        elif raw.get("org_name") or raw.get("body"):
            meta["org"] = str(raw.get("org_name") or raw.get("body") or "")
            ref_sources["org"] = "batch"

    for key in ("month", "mock_round", "semester"):
        value = _value(exam, key)
        if value in (None, ""):
            value = raw.get(key)
            ref_sources[key] = "batch" if value not in (None, "") else ""
        else:
            ref_sources[key] = "exam"
        meta[key] = value if value not in (None, "") else ""

    for key in ("file_name", "file_sha256"):
        value = _value(exam, key)
        if not str(value or "").strip():
            value = raw.get(key) or ""
            ref_sources[key] = "batch" if str(value).strip() else ""
        else:
            ref_sources[key] = "exam"
        meta[key] = str(value or "").strip()

    title = str(_value(exam, "name") or _value(exam, "file_name") or "").strip()
    if not title and batch:
        title = str(batch.get("display_name") or batch.get("source_name") or "").strip()
    question_no = str(_value(link, "question_no") or "").strip() if link is not None else ""
    batch_id = str(_value(exam, "source_batch_id") or "").strip()
    if not batch_id and batch:
        batch_id = str(batch.get("batch_id") or "")
    fallback = sorted(key for key, origin in {**sources, **ref_sources}.items()
                      if origin.startswith("batch"))
    return {
        "exam_id": int(exam["id"]) if _value(exam, "id") is not None else None,
        "batch_id": batch_id,
        "paper_title": title,
        "question_no": question_no,
        "meta": meta,
        "meta_sources": {**sources, **ref_sources},
        "fallback_fields": fallback,
    }


def contract_source_meta(source: dict[str, Any], store: dict[str, Any],
                         index: dict[str, Any]) -> dict[str, Any]:
    """老文档没有 ``stem_exams`` 关系行时，用契约 ``source`` 快照兜底解析元数据。"""
    title = str(source.get("paper_title") or "").strip()
    batch = compat_batch.match_title(title, store)
    raw = compat_batch.raw_fields(batch)
    meta = _empty_meta()
    origins: dict[str, str] = {}

    subject_id, origin = _pick_id(None, raw.get("subject_id"), raw.get("subject_text"),
                                  "subject", index)
    meta["subject"] = _name_of(index["subject"], subject_id)
    origins["subject"] = origin if meta["subject"] else ""
    grade_id, origin = _pick_id(None, raw.get("grade_id"), raw.get("grade_text"),
                                "grade", index)
    meta["grade"] = _name_of(index["grade"], grade_id)
    origins["grade"] = origin if meta["grade"] else ""

    year = source.get("year")
    if year in (None, ""):
        year = raw.get("year")
        origins["year"] = "batch" if year not in (None, "") else ""
    else:
        origins["year"] = "exam"
    meta["year"] = int(year) if year not in (None, "") else ""

    exam_type_text = str(source.get("exam_type") or "").strip()
    if exam_type_text:
        meta["exam_type"] = exam_type_text
        origins["exam_type"] = "exam"
    else:
        type_id, origin = _pick_id(None, raw.get("exam_type_id"),
                                   raw.get("exam_type_text"), "exam_type", index)
        meta["exam_type"] = _name_of(index["exam_type"], type_id)
        origins["exam_type"] = origin if meta["exam_type"] else ""

    level_id, origin = _pick_id(None, raw.get("exam_level_id"),
                                raw.get("exam_level_text"), "exam_level", index)
    meta["exam_level"] = _name_of(index["exam_level"], level_id)
    origins["exam_level"] = origin if meta["exam_level"] else ""

    region_text = str(source.get("region") or "").strip()
    if region_text:
        meta["region"] = region_text
        origins["region"] = "exam"
    else:
        region_id, origin = _pick_id(None, raw.get("region_id"),
                                     raw.get("region_text"), "region", index)
        if region_id is None:
            for school in _batch_schools(raw, index):
                candidate = school.get("region_id")
                if candidate is not None and int(candidate) in index["region"]:
                    region_id, origin = int(candidate), "batch_school"
                    break
        meta["region"] = _name_of(index["region"], region_id)
        origins["region"] = origin if meta["region"] else ""

    meta["school"] = str(source.get("school") or raw.get("body") or "").strip()
    origins["school"] = "exam" if source.get("school") else (
        "batch" if meta["school"] else "")
    meta["org"] = str(source.get("exam_org_name") or source.get("body")
                      or raw.get("org_name") or raw.get("body") or "").strip()
    origins["org"] = "exam" if (source.get("exam_org_name") or source.get("body")) else (
        "batch" if meta["org"] else "")
    for key in ("month", "mock_round", "semester"):
        value = source.get(key)
        if value in (None, ""):
            value = raw.get(key)
            origins[key] = "batch" if value not in (None, "") else ""
        else:
            origins[key] = "exam"
        meta[key] = value if value not in (None, "") else ""
    for key in ("file_name", "file_sha256"):
        value = raw.get(key) or ""
        meta[key] = str(value).strip()
        origins[key] = "batch" if meta[key] else ""
    batch_id = str(batch.get("batch_id") or "") if batch else ""
    fallback = sorted(key for key, origin in origins.items() if origin.startswith("batch"))
    return {
        "exam_id": None,
        "batch_id": batch_id,
        "paper_title": title,
        "question_no": str(source.get("question_no") or "").strip(),
        "meta": meta,
        "meta_sources": origins,
        "fallback_fields": fallback,
    }


def _exam_columns(conn: sqlite3.Connection) -> tuple[bool, list[str]]:
    base = ("id", "name", "file_name", "year", "region_id", "exam_org_id",
            "exam_level_id", "month", "exam_type_id", "mock_round", "grade_id",
            "semester", "subject_id")
    columns = {str(row[1]).lower() for row in _fetch(conn, "PRAGMA table_info(exams)")}
    if "source_batch_id" in columns:
        return True, [*base, "source_batch_id", "file_sha256"]
    return False, [*base, "file_sha256"]


def source_metas_for_stems(conn: sqlite3.Connection,
                           stem_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """批量取一批题干的全部来源卷元数据（分步查询，应用层组装）。"""
    wanted = [str(item) for item in dict.fromkeys(stem_ids) if item]
    result: dict[str, list[dict[str, Any]]] = {stem: [] for stem in wanted}
    if not wanted:
        return result
    links: dict[str, list[Any]] = {}
    for part in chunks(wanted):
        clause, params = in_sql("stem_id", part)
        for row in _fetch(conn, "SELECT stem_id, exam_id, question_no FROM stem_exams"
                                " WHERE " + clause + " ORDER BY stem_id, exam_id", params):
            links.setdefault(str(row["stem_id"]), []).append(row)
    exam_ids = sorted({int(row["exam_id"]) for rows in links.values() for row in rows})
    if not exam_ids:
        return result
    has_batch, columns = _exam_columns(conn)
    exams: dict[int, Any] = {}
    for part in chunks(exam_ids):
        clause, params = in_sql("id", part)
        for row in _fetch(conn, "SELECT " + ", ".join(columns) + " FROM exams WHERE "
                                + clause, params):
            exams[int(row["id"])] = row
    school_links: dict[int, list[int]] = {}
    for part in chunks(exam_ids):
        clause, params = in_sql("exam_id", part)
        for row in _fetch(conn, "SELECT exam_id, school_id FROM exam_school_map WHERE "
                                + clause + " ORDER BY exam_id, school_id", params):
            school_links.setdefault(int(row["exam_id"]), []).append(int(row["school_id"]))
    school_ids = sorted({sid for ids in school_links.values() for sid in ids})
    schools_by_id: dict[int, Any] = {}
    for part in chunks(school_ids):
        clause, params = in_sql("id", part)
        for row in _fetch(conn, "SELECT id, code, name, short_name, region, region_id"
                                " FROM dim_schools WHERE " + clause, params):
            schools_by_id[int(row["id"])] = row
    store = compat_batch.load(conn)
    index = dict_index(conn)
    for stem_id, rows in links.items():
        collected: list[dict[str, Any]] = []
        for row in rows:
            exam = exams.get(int(row["exam_id"]))
            if exam is None:
                continue
            schools = [schools_by_id[sid] for sid in school_links.get(int(exam["id"]), [])
                       if sid in schools_by_id]
            if not has_batch:
                exam = {key: _value(exam, key) for key in columns}
                exam["source_batch_id"] = None
            collected.append(resolve_exam_meta(exam, row, schools, store, index))
        result[stem_id] = collected
    return result


__all__ = [
    "CORE_FIELDS", "contract_source_meta", "dict_index", "resolve_exam_meta",
    "source_metas_for_stems",
]
