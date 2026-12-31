"""v18 两层模型（stems + questions）→ ``question_contract`` 标准文档的装配。

读路径口径：题干 / 选项 / 题型 / 模块 / 卷引用取 ``stems`` 侧，问法 / 难度 / 答案 /
解析 / 引用次数取 ``questions`` 侧；兼容层写入时保留的原始答案、来源与分类快照
优先回放，原生写入的题目从关系表现场还原。旧库没有 ``stems`` 表时一律返回空
结构，绝不抛错。
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Iterable

from jzo_plugin_sdk.contract import CONTRACT_VERSION

from . import compat_cache, compat_ext
from .dao_base import chunks, in_sql

TYPE_BY_CODE = {
    "single_choice": "single_choice",
    "multiple_choice": "multiple_choice",
    "fill_blank": "fill_blank",
    "solution": "solution",
    "proof": "proof",
}
CHOICE_TYPES = ("single_choice", "multiple_choice")
IMAGE_ROLES = {"stem": "stem", "option": "option", "solution": "solution", "answer": "solution"}
_ANSWER_SPLIT = re.compile(r"[,，\s]+")


# ------------------------------------------------------------------ 低层兜底
def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone() is not None


def has_stems(conn: sqlite3.Connection) -> bool:
    """读路径前置判断：旧库还没有两层结构时，读接口返回空结构而不是报错。"""
    sig = compat_cache.signature(conn)
    return bool(compat_cache.cached(
        "has_stems", (sig,), lambda: _table_exists(conn, "stems")))


def _value(row: Any, key: str, default: Any = None) -> Any:
    """sqlite3.Row / dict 通用取值：缺列返回默认值（旧行不崩）。"""
    try:
        return row[key]
    except (IndexError, KeyError, TypeError):
        return default


def _fetch(conn: sqlite3.Connection, sql: str, params: tuple | list = ()) -> list:
    """只读查询兜底：缺列 / 缺表的历史库按「无数据」处理，不向上抛。"""
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _fetchone(conn: sqlite3.Connection, sql: str, params: tuple | list = ()):
    rows = _fetch(conn, sql, params)
    return rows[0] if rows else None


def stem_id_for(question_id: str) -> str:
    """旧行没有 stem_id 时按题目 id 派生题干引用，与写入端同一口径。"""
    suffix = question_id[2:] if question_id.startswith("q_") else question_id
    suffix = re.sub(r"[^A-Za-z0-9_-]", "", suffix)
    if len(suffix) < 8:
        suffix = (suffix + "0" * 8)[:8]
    return "s_" + suffix[:64]


# ------------------------------------------------------------------ 字典快照
def _lookups_uncached(conn: sqlite3.Connection) -> dict[str, Any]:
    def by_id(table: str) -> dict[int, str]:
        return {int(row["id"]): str(row["code"])
                for row in _fetch(conn, "SELECT id, code FROM " + table)}

    def id_by_code(table: str) -> dict[str, int]:
        return {str(row["code"]): int(row["id"])
                for row in _fetch(conn, "SELECT id, code FROM " + table)}

    return {
        "type_code": by_id("dict_question_types"),
        "type_id": id_by_code("dict_question_types"),
        "difficulty_code": by_id("dict_difficulties"),
        "difficulty_id": id_by_code("dict_difficulties"),
        "subject_id": id_by_code("dict_subjects"),
        "quality_id": id_by_code("dict_question_qualities"),
        "modules": {int(row["id"]): (str(row["code"]), str(row["name"]))
                    for row in _fetch(conn, "SELECT id, code, name FROM dim_modules")},
    }


def lookups(conn: sqlite3.Connection) -> dict[str, Any]:
    """字典映射：整个库未变时复用，避免每次装配都读 5 张小表。"""
    sig = compat_cache.signature(conn)
    return compat_cache.cached("doc_lookups", (sig,), lambda: _lookups_uncached(conn))


def type_of(row: Any, options: Any = None, codes: dict[int, str] | None = None) -> str:
    """取题型：v18 读 ``stems.format_id``；旧 questions 行回退 ``question_type_id``。"""
    raw = _value(row, "format_id")
    if raw is None:
        raw = _value(row, "question_type_id")
    code = (codes or {}).get(int(raw)) if raw is not None else None
    return TYPE_BY_CODE.get(str(code or ""), "solution")


def _names_uncached(conn: sqlite3.Connection) -> dict[str, dict[int, str]]:
    def load(table: str) -> dict[int, str]:
        return {int(row["id"]): str(row["name"])
                for row in _fetch(conn, "SELECT id, name FROM " + table)}

    return {"exam_type": load("dict_exam_types"), "grade": load("dict_grades"),
            "subject": load("dict_subjects"), "org": load("dict_exam_orgs"),
            "region": load("dim_regions")}


def _names(conn: sqlite3.Connection) -> dict[str, dict[int, str]]:
    sig = compat_cache.signature(conn)
    return compat_cache.cached("doc_names", (sig,), lambda: _names_uncached(conn))


# ------------------------------------------------------------------ 题干层
def _load_stems(conn: sqlite3.Connection, stem_ids: Iterable[Any]) -> dict[str, Any]:
    wanted = [str(item) for item in dict.fromkeys(stem_ids) if item]
    found: dict[str, Any] = {}
    for part in chunks(wanted):
        clause, params = in_sql("id", part)
        for row in _fetch(conn, "SELECT * FROM stems WHERE " + clause, params):
            found[str(row["id"])] = row
    return found


def _synthetic_stem(row: Any) -> dict[str, Any] | None:
    """半迁移 / 旧形状的 questions 行：拿行内自带列拼一个题干，保证不崩。"""
    stem = _value(row, "stem")
    if stem is None:
        return None
    return {"id": str(_value(row, "stem_id") or stem_id_for(str(row["id"]))),
            "stem": str(stem),
            "format_id": _value(row, "format_id", _value(row, "question_type_id")),
            "module_id": _value(row, "module_id"),
            "subject_id": _value(row, "subject_id")}


def _options(conn: sqlite3.Connection, stem_id: str) -> list:
    return _fetch(conn, "SELECT id, option_label, content, is_correct FROM stem_options "
                        "WHERE stem_id = ? ORDER BY sort_order, id", (stem_id,))


def _option_images(conn: sqlite3.Connection, stem_id: str) -> dict[int, list[str]]:
    rows = _fetch(conn, "SELECT option_id, alt FROM question_images "
                        "WHERE stem_id = ? AND belongs_to = 'option' ORDER BY sort_order, id",
                  (stem_id,))
    result: dict[int, list[str]] = {}
    for row in rows:
        alt = str(row["alt"] or "")
        if alt.startswith("img_") and row["option_id"] is not None:
            result.setdefault(int(row["option_id"]), []).append(alt)
    return result


def _choice_keys(conn: sqlite3.Connection, question_id: str, options: list) -> list[str]:
    keys = [str(item["option_label"]) for item in options if int(item["is_correct"])]
    if keys:
        return keys
    # 原生写入的选择题可能只把字母写进 question_answers
    row = _fetchone(conn, "SELECT answer_content FROM question_answers WHERE question_id = ? "
                          "ORDER BY is_primary DESC, sort_order, id LIMIT 1", (question_id,))
    if row is None:
        return []
    return [item for item in _ANSWER_SPLIT.split(str(row["answer_content"] or "").strip()) if item]


def _answer(conn: sqlite3.Connection, question_id: str, qtype: str, options: list) -> dict | None:
    stored = compat_ext.namespace_value(conn, question_id, compat_ext.ANSWER_NS)
    if isinstance(stored, dict) and stored.get("kind"):
        return stored
    if qtype in CHOICE_TYPES:
        keys = _choice_keys(conn, question_id, options)
        if not keys:
            return None
        return {"kind": "choice", "choice_keys": keys, "final": ",".join(keys)}
    row = _fetchone(conn, "SELECT answer_content FROM question_answers WHERE question_id = ? "
                          "ORDER BY is_primary DESC, sort_order, id LIMIT 1", (question_id,))
    if row is None or not str(row["answer_content"]).strip():
        return None
    content = str(row["answer_content"])
    kind = "proof" if qtype == "proof" else "text"
    return {"kind": kind, "content": content, "final": content[:2000]}


def _solution_rows(conn: sqlite3.Connection, question_id: str) -> list[dict[str, Any]]:
    """一题的全部解析（按 sort_order、id）；旧库没有 title 列时按无标题读。"""
    rows = _fetch(conn, "SELECT title, content, is_primary FROM question_solutions "
                        "WHERE question_id = ? ORDER BY sort_order, id", (question_id,))
    if not rows:
        rows = _fetch(conn, "SELECT content, is_primary FROM question_solutions "
                            "WHERE question_id = ? ORDER BY sort_order, id", (question_id,))
    result: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = {}
        title = _value(row, "title")
        if title is not None and str(title).strip():
            item["title"] = str(title)
        item["content"] = str(_value(row, "content") or "")
        item["is_primary"] = bool(_value(row, "is_primary"))
        result.append(item)
    return result


def _taxonomy(conn: sqlite3.Connection, question_id: str) -> dict | None:
    knowledge_rows = _fetch(conn, "SELECT knowledge_point_id FROM question_knowledge_map "
                                  "WHERE question_id = ? ORDER BY knowledge_point_id",
                            (question_id,))
    if not knowledge_rows:
        stored = compat_ext.namespace_value(conn, question_id, compat_ext.TAXONOMY_NS)
        if isinstance(stored, dict):
            # 快照里的空数组只是「清空动作」的遗迹；v26 起旧考点键也不再回显。
            stale = ("exam_point_ids", "exam_point_names", "topic_ids",
                     "exam_direction_ids")
            cleaned = {key: value for key, value in stored.items()
                       if key not in stale and value not in (None, "", [], {})}
            return cleaned or None
        return None
    taxonomy: dict[str, Any] = {}
    if knowledge_rows:
        ids = [int(row[0]) for row in knowledge_rows]
        marks = ",".join("?" for _ in ids)
        points = {int(row["id"]): row for row in _fetch(
            conn, "SELECT id, code, name FROM dim_knowledge_points WHERE id IN ("
            + marks + ")", ids)}
        taxonomy["knowledge_point_ids"] = [str(points[i]["code"]) for i in ids if i in points]
        taxonomy["knowledge_names"] = {str(points[i]["code"]): str(points[i]["name"])
                                       for i in ids if i in points}
    return taxonomy


# ------------------------------------------------------------------ 题干 → 卷
def _exams_of(conn: sqlite3.Connection, stem_id: str) -> list[tuple[Any, Any]]:
    if not stem_id:
        return []
    links = _fetch(conn, "SELECT exam_id, question_no FROM stem_exams "
                         "WHERE stem_id = ? ORDER BY exam_id", (stem_id,))
    if not links:
        return []
    rows: dict[int, Any] = {}
    for part in chunks([int(item["exam_id"]) for item in links]):
        clause, params = in_sql("id", part)
        for row in _fetch(conn, "SELECT id, name, file_name, year, region_id, exam_org_id, "
                                "exam_level_id, month, exam_type_id, mock_round, grade_id, "
                                "semester, subject_id FROM exams WHERE " + clause, params):
            rows[int(row["id"])] = row
    return [(item, rows[int(item["exam_id"])]) for item in links
            if int(item["exam_id"]) in rows]


# 契约 source.school_id / school_ids 只认字典号：形状同 app/core/question_contract_source.py
# 的 _SCHOOL_ID_RE，数组上限 24。dim_schools.code 存的就是字典里的那个号。
_SCHOOL_ID_RE = re.compile(r"^sch_[A-Za-z0-9_-]{4,40}$")
MAX_SOURCE_SCHOOLS = 24


def _schools_of_exam(conn: sqlite3.Connection, exam_id: int) -> list:
    """一张卷挂的全部学校行（dim_schools.code 即批次元数据里的 sch_ 号）。"""
    return _fetch(conn, "SELECT s.id, s.code, s.short_name, s.name, s.region FROM exam_school_map m "
                        "JOIN dim_schools s ON s.id = m.school_id WHERE m.exam_id = ? "
                        "ORDER BY s.id", (exam_id,))


def _school_code(row: Any) -> str:
    """学校行的字典号：形状不合的老行（空号 / 手工号）一律当没有，绝不带进契约对象。"""
    code = str(_value(row, "code") or "").strip()
    return code if _SCHOOL_ID_RE.match(code) else ""


def _source_from_exam(conn: sqlite3.Connection | None, link: Any, exam: Any,
                       names: dict[str, dict[int, str]],
                       schools: list | None = None) -> dict[str, Any]:
    """一张卷 → 契约来源对象：卷名 / 题号 / 年 / 类型 / 主体 / 学校（名 + 字典号）/ 地区。"""
    if schools is None:
        schools = _schools_of_exam(conn, int(exam["id"])) if conn is not None else []
    # 卷名以库里存的为准；老数据 name 为空才退原文件名，绝不再按元数据现拼。
    title = str(_value(exam, "name") or _value(exam, "file_name") or "").strip()
    source: dict[str, Any] = {}
    if title:
        source["paper_title"] = title
    if link["question_no"]:
        source["question_no"] = str(link["question_no"])
    if exam["year"] is not None:
        source["year"] = int(exam["year"])
    source["exam_type"] = names["exam_type"].get(int(exam["exam_type_id"]), "")
    org_name = names["org"].get(int(_value(exam, "exam_org_id") or 0), "")
    if org_name:
        source["exam_org_name"] = org_name
        source["body"] = org_name
    for key in ("month", "mock_round"):
        if exam[key] is not None:
            source[key] = int(exam[key])
    if exam["semester"] is not None:
        source["semester"] = str(exam["semester"])
    if schools:
        school = schools[0]
        short_name = str(school["short_name"] or school["name"])
        full_name = str(school["name"] or school["short_name"])
        source["school"] = short_name
        # 学校按实体 ID 派生当前名称：字典改名后旧文本快照不许盖过当前简称/全称。
        if full_name:
            source["exam_org_name"] = full_name
        if short_name:
            source["body"] = short_name
        if school["region"]:
            source["region"] = str(school["region"])
        # 批次元数据里的 school_id 落库时只剩 exam_school_map 关系；读回时按
        # dim_schools.code 还原成契约要的 sch_ 号。形状不合的历史行丢掉、不报错：
        # 一条脏字典行不该让整道题读不出来。
        codes: list[str] = []
        for row in schools:
            code = _school_code(row)
            if code and code not in codes:
                codes.append(code)
        primary = _school_code(school)
        if primary:
            source["school_id"] = primary
        if codes:
            source["school_ids"] = codes[:MAX_SOURCE_SCHOOLS]
    if "region" not in source and exam["region_id"] is not None:
        source["region"] = names["region"].get(int(exam["region_id"]), "")
    return {key: value for key, value in source.items() if value not in ("", None)}


def _source(conn: sqlite3.Connection, question_id: str, stem_id: str,
            names: dict[str, dict[int, str]]) -> dict[str, Any] | None:
    """契约单值 source：直接取 ``stem_exams`` 的第一条真关系；老库没有关系行才回退快照。"""
    links = _exams_of(conn, stem_id)
    if links:
        link, exam = links[0]
        return _source_from_exam(conn, link, exam, names)
    stored = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCE_NS)
    if not (isinstance(stored, dict) and stored):
        items = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCES_NS)
        stored = (next((item for item in items if isinstance(item, dict) and item), None)
                  if isinstance(items, list) else None)
    if isinstance(stored, dict) and stored:
        # 旧快照里可能残留已移除的题源类型标签（kind），读回时丢掉。
        cleaned = {key: value for key, value in stored.items() if key != "kind"}
        return cleaned or None
    return None


def sources_of(conn: sqlite3.Connection, stem_id: str) -> list[dict[str, Any]]:
    """一题挂的全部原卷（``stem_exams`` 逐行，全部平等，没有主次之分）。"""
    links = _exams_of(conn, stem_id)
    if not links:
        return []
    names = _names(conn)
    return [_source_from_exam(conn, link, exam, names) for link, exam in links]


# ------------------------------------------------------------------ 装配
def _images(conn: sqlite3.Connection, question_id: str, stem_id: str) -> list[dict] | None:
    stored = compat_ext.namespace_value(conn, question_id, compat_ext.EXT_IMAGES_KEY)
    if isinstance(stored, dict) and isinstance(stored.get("images"), list):
        return stored["images"]
    rows = _fetch(conn, "SELECT id, belongs_to, option_id, path, tikz_code, alt "
                        "FROM question_images WHERE stem_id = ? OR question_id = ? "
                        "ORDER BY sort_order, id", (stem_id, question_id))
    if not rows:
        return None
    labels = {int(item["id"]): str(item["option_label"]) for item in _fetch(
        conn, "SELECT id, option_label FROM stem_options WHERE stem_id = ?", (stem_id,))}
    suffix = question_id[2:]
    images: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        role = IMAGE_ROLES.get(str(row["belongs_to"]))
        if role is None:
            continue
        item: dict[str, Any] = {"id": f"img_{suffix}_{index}", "role": role,
                                "uri": str(row["path"])}
        if role == "option" and row["option_id"] is not None:
            label = labels.get(int(row["option_id"]))
            if label:
                item["option_key"] = label
        if row["alt"]:
            item["alt"] = str(row["alt"])
        if row["tikz_code"]:
            item["tikz_code"] = str(row["tikz_code"])
        images.append(item)
    return images or None


# ------------------------------------------------------------------ 批量预取
_BATCH = 500


def _marks(count: int) -> str:
    return ",".join("?" for _ in range(count))


def _batch_options(conn: sqlite3.Connection, stem_ids: list[str]) -> dict[str, list]:
    out: dict[str, list] = {}
    for part in chunks(stem_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT stem_id, id, option_label, content, is_correct FROM stem_options"
            " WHERE stem_id IN (" + _marks(len(part)) + ")"
            " ORDER BY stem_id, sort_order, id",
            part,
        )
        for row in rows:
            out.setdefault(str(row["stem_id"]), []).append(row)
    return out


def _batch_option_images(conn: sqlite3.Connection, stem_ids: list[str]) -> dict[str, dict]:
    out: dict[str, dict[int, list[str]]] = {}
    for part in chunks(stem_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT stem_id, option_id, alt FROM question_images"
            " WHERE stem_id IN (" + _marks(len(part)) + ") AND belongs_to = 'option'"
            " ORDER BY stem_id, sort_order, id",
            part,
        )
        for row in rows:
            alt = str(row["alt"] or "")
            if alt.startswith("img_") and row["option_id"] is not None:
                out.setdefault(str(row["stem_id"]), {}).setdefault(
                    int(row["option_id"]), []).append(alt)
    return out


def _batch_extensions(conn: sqlite3.Connection, question_ids: list[str]
                      ) -> tuple[dict[str, dict], dict[str, dict]]:
    client: dict[str, dict] = {qid: {} for qid in question_ids}
    internal: dict[str, dict] = {}
    grouped: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    for part in chunks(question_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT question_id, namespace, ext_key, ext_type, ext_value"
            " FROM question_extensions WHERE question_id IN ("
            + _marks(len(part)) + ") ORDER BY question_id, namespace, ext_key",
            part,
        )
        for row in rows:
            grouped.setdefault(
                (str(row["question_id"]), str(row["namespace"])), []
            ).append((str(row["ext_key"]), str(row["ext_type"]),
                      str(row["ext_value"] or "")))
    for (qid, namespace), items in grouped.items():
        value = compat_ext.unflatten(items)
        if namespace in compat_ext.INTERNAL_NAMESPACES:
            internal.setdefault(qid, {})[namespace] = value
        else:
            client.setdefault(qid, {})[namespace] = value
    return client, internal


def _batch_first_answers(conn: sqlite3.Connection, question_ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in chunks(question_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT question_id, answer_content FROM question_answers"
            " WHERE question_id IN (" + _marks(len(part)) + ")"
            " ORDER BY question_id, is_primary DESC, sort_order, id",
            part,
        )
        for row in rows:
            qid = str(row["question_id"])
            if qid not in out:
                out[qid] = str(row["answer_content"] or "")
    return out


def _batch_solutions(conn: sqlite3.Connection, question_ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {qid: [] for qid in question_ids}
    try:
        conn.execute("SELECT title FROM question_solutions LIMIT 1").fetchall()
        has_title = True
    except sqlite3.Error:
        has_title = False
    select = ("SELECT question_id, title, content, is_primary" if has_title
              else "SELECT question_id, content, is_primary")
    for part in chunks(question_ids, _BATCH):
        rows = _fetch(
            conn,
            select + " FROM question_solutions WHERE question_id IN ("
            + _marks(len(part)) + ") ORDER BY question_id, sort_order, id",
            part,
        )
        for row in rows:
            item: dict[str, Any] = {}
            title = _value(row, "title")
            if title is not None and str(title).strip():
                item["title"] = str(title)
            item["content"] = str(_value(row, "content") or "")
            item["is_primary"] = bool(_value(row, "is_primary"))
            out.setdefault(str(row["question_id"]), []).append(item)
    return out


def _batch_taxonomy(conn: sqlite3.Connection, question_ids: list[str]
                    ) -> tuple[dict[str, list[int]], dict[int, Any]]:
    links: dict[str, list[int]] = {}
    for part in chunks(question_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT question_id, knowledge_point_id FROM question_knowledge_map"
            " WHERE question_id IN (" + _marks(len(part)) + ")"
            " ORDER BY question_id, knowledge_point_id",
            part,
        )
        for row in rows:
            links.setdefault(str(row["question_id"]), []).append(
                int(row["knowledge_point_id"]))
    point_ids = sorted({pid for ids in links.values() for pid in ids})
    points: dict[int, Any] = {}
    for part in chunks(point_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT id, code, name FROM dim_knowledge_points WHERE id IN ("
            + _marks(len(part)) + ")", part)
        for row in rows:
            points[int(row["id"])] = row
    return links, points


def _batch_images(conn: sqlite3.Connection, question_ids: list[str],
                  stem_ids: list[str]) -> tuple[dict[str, list], dict[str, list]]:
    by_q: dict[str, list] = {}
    for part in chunks(question_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT question_id, belongs_to, option_id, path, tikz_code, alt,"
            " sort_order, id FROM question_images WHERE question_id IN ("
            + _marks(len(part)) + ") ORDER BY question_id, sort_order, id",
            part,
        )
        for row in rows:
            by_q.setdefault(str(row["question_id"]), []).append(row)
    by_stem: dict[str, list] = {}
    for part in chunks(stem_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT stem_id, belongs_to, option_id, path, tikz_code, alt,"
            " sort_order, id FROM question_images WHERE stem_id IN ("
            + _marks(len(part)) + ") ORDER BY stem_id, sort_order, id",
            part,
        )
        for row in rows:
            by_stem.setdefault(str(row["stem_id"]), []).append(row)
    return by_q, by_stem


def _batch_sources(conn: sqlite3.Connection, stem_ids: list[str]
                   ) -> tuple[dict[str, list], dict[int, Any], dict[int, list]]:
    links: dict[str, list] = {}
    for part in chunks(stem_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT stem_id, exam_id, question_no FROM stem_exams"
            " WHERE stem_id IN (" + _marks(len(part)) + ") ORDER BY stem_id, exam_id",
            part,
        )
        for row in rows:
            links.setdefault(str(row["stem_id"]), []).append(row)
    exam_ids = sorted({int(row["exam_id"]) for rows in links.values() for row in rows})
    exams: dict[int, Any] = {}
    for part in chunks(exam_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT id, name, file_name, year, region_id, exam_org_id, exam_level_id,"
            " month, exam_type_id, mock_round, grade_id, semester, subject_id"
            " FROM exams WHERE id IN (" + _marks(len(part)) + ")", part)
        for row in rows:
            exams[int(row["id"])] = row
    schools: dict[int, list] = {}
    for part in chunks(exam_ids, _BATCH):
        rows = _fetch(
            conn,
            "SELECT m.exam_id, s.id, s.code, s.short_name, s.name, s.region"
            " FROM exam_school_map m JOIN dim_schools s ON s.id = m.school_id"
            " WHERE m.exam_id IN (" + _marks(len(part)) + ")"
            " ORDER BY m.exam_id, s.id", part)
        for row in rows:
            schools.setdefault(int(row["exam_id"]), []).append(row)
    return links, exams, schools


def _source_pre(question_id: str, stem_id: str, names: dict[str, dict[int, str]],
                pre: dict[str, Any], known_stem: bool) -> dict[str, Any] | None:
    if known_stem:
        pairs = [
            (row, pre["exams"][int(row["exam_id"])])
            for row in pre["stem_links"].get(stem_id, [])
            if int(row["exam_id"]) in pre["exams"]
        ]
        if pairs:
            link, exam = pairs[0]
            return _source_from_exam(
                None, link, exam, names, pre["schools"].get(int(exam["id"]), []))
    internal = pre["internal"].get(question_id, {})
    stored = internal.get(compat_ext.SOURCE_NS)
    if not (isinstance(stored, dict) and stored):
        items = internal.get(compat_ext.SOURCES_NS)
        stored = (next((item for item in items if isinstance(item, dict) and item), None)
                  if isinstance(items, list) else None)
    if isinstance(stored, dict) and stored:
        cleaned = {key: value for key, value in stored.items() if key != "kind"}
        return cleaned or None
    return None


def _taxonomy_pre(question_id: str, pre: dict[str, Any]) -> dict | None:
    ids = pre["qkm"].get(question_id)
    if not ids:
        stored = pre["internal"].get(question_id, {}).get(compat_ext.TAXONOMY_NS)
        if isinstance(stored, dict):
            stale = ("exam_point_ids", "exam_point_names", "topic_ids",
                     "exam_direction_ids")
            cleaned = {key: value for key, value in stored.items()
                       if key not in stale and value not in (None, "", [], {})}
            return cleaned or None
        return None
    points = pre["points"]
    taxonomy: dict[str, Any] = {}
    taxonomy["knowledge_point_ids"] = [
        str(points[i]["code"]) for i in ids if i in points]
    taxonomy["knowledge_names"] = {
        str(points[i]["code"]): str(points[i]["name"]) for i in ids if i in points}
    return taxonomy


def _images_pre(question_id: str, stem_id: str, extensions: dict[str, Any],
                pre: dict[str, Any], known_stem: bool) -> list[dict] | None:
    stored = extensions.get(compat_ext.EXT_IMAGES_KEY)
    if isinstance(stored, dict) and isinstance(stored.get("images"), list):
        return stored["images"]
    if not known_stem:
        return None
    rows = pre["images_q"].get(question_id, []) + pre["images_s"].get(stem_id, [])
    if not rows:
        return None
    rows = sorted(rows, key=lambda item: (int(item["sort_order"]), int(item["id"])))
    labels = {int(item["id"]): str(item["option_label"])
              for item in pre["options"].get(stem_id, [])}
    suffix = question_id[2:]
    images: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        role = IMAGE_ROLES.get(str(row["belongs_to"]))
        if role is None:
            continue
        item: dict[str, Any] = {"id": f"img_{suffix}_{index}", "role": role,
                                "uri": str(row["path"])}
        if role == "option" and row["option_id"] is not None:
            label = labels.get(int(row["option_id"]))
            if label:
                item["option_key"] = label
        if row["alt"]:
            item["alt"] = str(row["alt"])
        if row["tikz_code"]:
            item["tikz_code"] = str(row["tikz_code"])
        images.append(item)
    return images or None


def _answer_pre(conn: sqlite3.Connection, question_id: str, qtype: str,
                options: list, pre: dict[str, Any], known: bool) -> dict | None:
    if known:
        stored = pre["internal"].get(question_id, {}).get(compat_ext.ANSWER_NS)
        content = pre["answers"].get(question_id)
    else:
        stored = compat_ext.namespace_value(conn, question_id, compat_ext.ANSWER_NS)
        row = _fetchone(
            conn, "SELECT answer_content FROM question_answers WHERE question_id = ?"
            " ORDER BY is_primary DESC, sort_order, id LIMIT 1", (question_id,))
        content = None if row is None else str(row["answer_content"] or "")
    if isinstance(stored, dict) and stored.get("kind"):
        return stored
    if qtype in CHOICE_TYPES:
        keys = [str(item["option_label"]) for item in options if int(item["is_correct"])]
        if keys:
            return {"kind": "choice", "choice_keys": keys, "final": ",".join(keys)}
        if content is None:
            return None
        keys = [item for item in _ANSWER_SPLIT.split(content.strip()) if item]
        if not keys:
            return None
        return {"kind": "choice", "choice_keys": keys, "final": ",".join(keys)}
    if content is None or not content.strip():
        return None
    kind = "proof" if qtype == "proof" else "text"
    return {"kind": kind, "content": content, "final": content[:2000]}


def _assemble_one(conn: sqlite3.Connection, row: Any, *, stem_row: Any,
                  types: dict[int, str], difficulties: dict[int, str],
                  modules: dict[int, tuple[str, str]],
                  names: dict[str, dict[int, str]],
                  pre: dict[str, Any] | None = None) -> dict[str, Any] | None:
    question_id = str(row["id"])
    stem_id = str(_value(stem_row, "id") or _value(row, "stem_id") or stem_id_for(question_id))
    known_stem = bool(pre is not None and stem_id in pre["stem_ids"])
    known_q = bool(pre is not None and question_id in pre["extensions"])
    if pre is None or not known_stem:
        options = _options(conn, stem_id)
        option_images = _option_images(conn, stem_id)
        images = None
    else:
        options = pre["options"].get(stem_id, [])
        option_images = pre["option_images"].get(stem_id, {})
        images = None
    qtype = type_of(stem_row, options, types)
    if pre is None or not known_q:
        extensions = compat_ext.load_extensions(conn, question_id)
    else:
        extensions = dict(pre["extensions"][question_id])
    document: dict[str, Any] = {
        "schema_version": str(_value(row, "schema_version") or CONTRACT_VERSION),
        "id": question_id,
        "stem_key": stem_id,
        "type": qtype,
        "prompt": str(_value(row, "prompt") or ""),
        "ordinal": int(_value(row, "ordinal") or 1),
        "stem": str(stem_row["stem"] or ""),
        "difficulty": difficulties.get(int(_value(row, "difficulty_id") or 0), "") or "L1",
    }
    module_id = _value(stem_row, "module_id")
    module = modules.get(int(module_id)) if module_id is not None else None
    usage_count = int(_value(row, "usage_count") or 0)
    if options:
        snapshot = extensions.get(compat_ext.EXT_IMAGES_KEY)
        snapshot_options: dict[str, list[str]] = {}
        for image in (snapshot.get("images") or []) if isinstance(snapshot, dict) else []:
            if not isinstance(image, dict) or image.get("role") != "option":
                continue
            key = str(image.get("option_key") or "")
            image_id = str(image.get("id") or "")
            if key and image_id:
                bucket = snapshot_options.setdefault(key, [])
                if image_id not in bucket:
                    bucket.append(image_id)
        rendered: list[dict[str, Any]] = []
        for item in options:
            label = str(item["option_label"])
            image_ids = list(option_images.get(int(item["id"]), []))
            for image_id in snapshot_options.get(label, []):
                if image_id not in image_ids:
                    image_ids.append(image_id)
            option = {"key": label, "content": str(item["content"])}
            if image_ids:
                option["image_ids"] = image_ids
            rendered.append(option)
        document["options"] = rendered
    if pre is not None and known_q:
        answer = _answer_pre(conn, question_id, qtype, options, pre, True)
    else:
        answer = _answer(conn, question_id, qtype, options)
    if answer:
        document["answer"] = answer
    if pre is not None and known_q:
        solution_rows = pre["solutions"].get(question_id, [])
    else:
        solution_rows = _solution_rows(conn, question_id)
    primary_row = next(
        (row for row in solution_rows if row.get("is_primary")),
        solution_rows[0] if solution_rows else None)
    solution = str(primary_row["content"]) if primary_row is not None else ""
    if solution:
        document["solution"] = solution
    if len(solution_rows) > 1 or (
            len(solution_rows) == 1 and solution_rows[0].get("title")):
        document["solutions"] = solution_rows
    if pre is not None and known_q:
        taxonomy = _taxonomy_pre(question_id, pre)
    else:
        taxonomy = _taxonomy(conn, question_id)
    if taxonomy:
        document["taxonomy"] = taxonomy
    if pre is not None:
        if known_q and known_stem:
            images = _images_pre(question_id, stem_id, extensions, pre, True)
        elif known_q and not known_stem:
            images = _images_pre(question_id, stem_id, extensions, pre, False)
            if images is None:
                images = _images(conn, question_id, stem_id)
        else:
            images = _images(conn, question_id, stem_id)
    else:
        images = _images(conn, question_id, stem_id)
    if images:
        document["images"] = images
    tags_entry = extensions.get(compat_ext.EXT_TAGS_KEY)
    if isinstance(tags_entry, dict) and tags_entry.get("tags"):
        document["tags"] = tags_entry["tags"]
    grade_entry = extensions.get(compat_ext.EXT_GRADE_KEY)
    if isinstance(grade_entry, dict) and grade_entry.get("grade"):
        document["grade"] = str(grade_entry["grade"])
    if pre is not None:
        source = _source_pre(question_id, stem_id, names, pre, known_stem)
    else:
        source = _source(conn, question_id, stem_id, names)
    if source:
        document["source"] = source
    compat_ext.put_engine_meta(
        extensions, module_name=module[1] if module else "",
        module_code=module[0] if module else "", module_id=module_id,
        usage_count=usage_count,
    )
    document["extensions"] = extensions
    document["meta"] = {"created_at": str(_value(row, "created_at") or ""),
                        "updated_at": str(_value(row, "updated_at") or ""),
                        "revision": int(_value(row, "revision") or 1),
                        "status": str(_value(row, "status") or "published")}
    author = _value(row, "author")
    if author:
        document["meta"]["author"] = str(author)
    return document


def assemble(conn: sqlite3.Connection, rows: Iterable[Any], *,
             codes: dict[int, str] | None = None) -> list[dict[str, Any]]:
    """questions 行（带不带 stems 列都行）→ 契约文档；旧库无题干层时返回空列表。

    按页批量预取从表（选项/图片/扩展/答案/解析/知识点/来源），把 N+1 查询压到
    固定十几条；单题与整库快照共用同一条装配路径。
    """
    items = list(rows)
    if not items or not has_stems(conn):
        return []
    tables = lookups(conn)
    types = codes or tables["type_code"]
    stem_keys = [str(_value(row, "stem_id") or "") for row in items]
    stem_rows = _load_stems(conn, stem_keys)
    names = _names(conn)
    question_ids = [str(row["id"]) for row in items]
    real_stems = list(dict.fromkeys(sid for sid in stem_keys if sid))
    pre: dict[str, Any] = {"stem_ids": set(real_stems)}
    pre["options"] = _batch_options(conn, real_stems)
    pre["option_images"] = _batch_option_images(conn, real_stems)
    pre["extensions"], pre["internal"] = _batch_extensions(conn, question_ids)
    pre["answers"] = _batch_first_answers(conn, question_ids)
    pre["solutions"] = _batch_solutions(conn, question_ids)
    pre["qkm"], pre["points"] = _batch_taxonomy(conn, question_ids)
    pre["images_q"], pre["images_s"] = _batch_images(conn, question_ids, real_stems)
    pre["stem_links"], pre["exams"], pre["schools"] = _batch_sources(conn, real_stems)
    documents: list[dict[str, Any]] = []
    for row, stem_key in zip(items, stem_keys):
        question_id = str(row["id"])
        stem_row = stem_rows.get(stem_key) if stem_key else None
        if stem_row is None:
            stem_row = _synthetic_stem(row)
        if stem_row is None:
            continue
        documents.append(_assemble_one(
            conn, row, stem_row=stem_row, types=types,
            difficulties=tables["difficulty_code"], modules=tables["modules"],
            names=names, pre=pre,
        ))
    return documents


def snapshot_documents(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """全库契约文档快照：按库文件指纹缓存，入库/合并/删除/回填后指纹变化自然失效。

    只读口径：返回的文档供查重与快照派生读取，调用方不得原地修改。
    """
    sig = compat_cache.signature(conn)
    key = (sig,)
    hit = compat_cache.get("snapshot_docs", key)
    if hit is not None:
        return hit
    rows = conn.execute(
        "SELECT * FROM questions WHERE deleted_at IS NULL ORDER BY id"
    ).fetchall()
    documents = assemble(conn, rows)
    compat_cache.put("snapshot_docs", key, documents, max_entries=1)
    return documents


__all__ = ["CHOICE_TYPES", "TYPE_BY_CODE", "assemble", "has_stems",
           "lookups", "snapshot_documents", "sources_of", "stem_id_for", "type_of"]
