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

from . import compat_ext
from .dao_base import chunks, in_sql

TYPE_BY_CODE = {
    "single_choice": "single_choice",
    "multiple_choice": "multiple_choice",
    "fill_blank": "fill_blank",
    "solution": "solution",
    "proof": "proof",
}
CHOICE_TYPES = ("single_choice", "multiple_choice")
# 题源五类（4B 口径）：real_exam=高考等正式考试、mock=模拟考、
# school_exam=期中/期末/月考/周测/开学考、competition=竞赛、self_made=不挂卷；
# 由 ``stem_exams → exams.exam_type_id`` 现算，不落字段。
SOURCE_KINDS = ("real_exam", "mock", "school_exam", "competition", "self_made")
SOURCE_KIND_PRIORITY = ("competition", "real_exam", "mock", "school_exam")
COMPETITION_TYPE_CODE = "competition"
MOCK_TYPE_CODE = "mock"
SCHOOL_EXAM_TYPE_CODES = ("midterm", "final", "monthly", "weekly_test", "opening_exam")
IMAGE_ROLES = {"stem": "stem", "option": "option", "solution": "solution", "answer": "solution"}
_ANSWER_SPLIT = re.compile(r"[,，\s]+")


# ------------------------------------------------------------------ 低层兜底
def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone() is not None


def has_stems(conn: sqlite3.Connection) -> bool:
    """读路径前置判断：旧库还没有两层结构时，读接口返回空结构而不是报错。"""
    return _table_exists(conn, "stems")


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
def lookups(conn: sqlite3.Connection) -> dict[str, Any]:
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
        "exam_point": {str(row["code"]): row for row in _fetch(
            conn, "SELECT id, code, name, subject_id, chapter_id FROM dim_exam_points")},
    }


def type_of(row: Any, options: Any = None, codes: dict[int, str] | None = None) -> str:
    """取题型：v18 读 ``stems.format_id``；旧 questions 行回退 ``question_type_id``。"""
    raw = _value(row, "format_id")
    if raw is None:
        raw = _value(row, "question_type_id")
    code = (codes or {}).get(int(raw)) if raw is not None else None
    return TYPE_BY_CODE.get(str(code or ""), "solution")


def _names(conn: sqlite3.Connection) -> dict[str, dict[int, str]]:
    def load(table: str) -> dict[int, str]:
        return {int(row["id"]): str(row["name"])
                for row in _fetch(conn, "SELECT id, name FROM " + table)}

    return {"exam_type": load("dict_exam_types"), "grade": load("dict_grades"),
            "subject": load("dict_subjects"), "org": load("dict_exam_orgs"),
            "region": load("dim_regions")}


def source_scope(conn: sqlite3.Connection) -> dict[str, Any]:
    """题源判定要用的考试类型字典：单表读，比较在 Python 层做。"""
    by_code = {str(row["code"]): int(row["id"])
               for row in _fetch(conn, "SELECT id, code FROM dict_exam_types")}
    return {"exam_types": by_code,
            "exam_types_by_id": {value: key for key, value in by_code.items()}}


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


def _solution(conn: sqlite3.Connection, question_id: str) -> str:
    row = _fetchone(conn, "SELECT content FROM question_solutions WHERE question_id = ? "
                          "ORDER BY is_primary DESC, sort_order, id LIMIT 1", (question_id,))
    return str(row["content"]) if row is not None else ""


def _taxonomy(conn: sqlite3.Connection, question_id: str) -> dict | None:
    exam_rows = _fetch(conn, "SELECT exam_point_id FROM question_exam_map "
                             "WHERE question_id = ? ORDER BY exam_point_id", (question_id,))
    knowledge_rows = _fetch(conn, "SELECT knowledge_point_id FROM question_knowledge_map "
                                  "WHERE question_id = ? ORDER BY knowledge_point_id",
                            (question_id,))
    if not exam_rows and not knowledge_rows:
        stored = compat_ext.namespace_value(conn, question_id, compat_ext.TAXONOMY_NS)
        if isinstance(stored, dict):
            # 快照里的空数组只是「清空动作」的遗迹，不是还挂着的关系，回显时丢掉。
            cleaned = {key: value for key, value in stored.items()
                       if value not in (None, "", [], {})}
            return cleaned or None
        return None
    taxonomy: dict[str, Any] = {}
    if exam_rows:
        ids = [int(row[0]) for row in exam_rows]
        marks = ",".join("?" for _ in ids)
        points = {int(row["id"]): row for row in _fetch(
            conn, "SELECT id, code, name, chapter_id FROM dim_exam_points WHERE id IN ("
            + marks + ")", ids)}
        first = points.get(ids[0])
        chapter_id = int(first["chapter_id"]) if first and first["chapter_id"] is not None else None
        if chapter_id is not None:
            chapter = _fetchone(conn, "SELECT id, name, parent_id, textbook_id "
                                      "FROM dim_textbook_chapters WHERE id = ?", (chapter_id,))
            if chapter is not None:
                textbook = _fetchone(conn, "SELECT name FROM dim_textbooks WHERE id = ?",
                                     (int(chapter["textbook_id"]),))
                if textbook is not None:
                    taxonomy["textbook"] = str(textbook["name"])
                if chapter["parent_id"] is not None:
                    parent = _fetchone(conn, "SELECT name FROM dim_textbook_chapters "
                                             "WHERE id = ?", (int(chapter["parent_id"]),))
                    if parent is not None:
                        taxonomy["chapter"] = str(parent["name"])
                    taxonomy["section"] = str(chapter["name"])
                else:
                    taxonomy["chapter"] = str(chapter["name"])
        if first is not None:
            taxonomy["topic"] = str(first["name"])
        taxonomy["exam_point_ids"] = [str(points[i]["code"]) for i in ids if i in points]
        taxonomy["exam_point_names"] = {str(points[i]["code"]): str(points[i]["name"])
                                        for i in ids if i in points}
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


def _exam_kind(scope: dict[str, Any], exam: Any) -> str:
    """单张卷的题源分类（4B 口径）：只按考试类型分，类型码认不出的一律算真题。"""
    code = scope["exam_types_by_id"].get(int(exam["exam_type_id"]), "")
    if code == COMPETITION_TYPE_CODE:
        return "competition"
    if code == MOCK_TYPE_CODE:
        return "mock"
    if code in SCHOOL_EXAM_TYPE_CODES:
        return "school_exam"
    return "real_exam"


def source_kind_of(conn: sqlite3.Connection, stem_id: str, *,
                   scope: dict[str, Any] | None = None) -> str:
    """题源类型：自编 = 不挂卷；一题多卷时按竞赛 > 真题 > 模拟 > 校考取一类。"""
    links = _exams_of(conn, stem_id)
    if not links:
        return "self_made"
    scope = scope or source_scope(conn)
    kinds = {_exam_kind(scope, exam) for _, exam in links}
    return next((kind for kind in SOURCE_KIND_PRIORITY if kind in kinds), "real_exam")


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


def _source_from_exam(conn: sqlite3.Connection, link: Any, exam: Any,
                       names: dict[str, dict[int, str]], kind: str) -> dict[str, Any]:
    """一张卷 → 契约来源对象：卷名 / 题号 / 年 / 类型 / 主体 / 学校（名 + 字典号）/ 地区。"""
    schools = _schools_of_exam(conn, int(exam["id"]))
    # 卷名以库里存的为准；老数据 name 为空才退原文件名，绝不再按元数据现拼。
    title = str(_value(exam, "name") or _value(exam, "file_name") or "").strip()
    source: dict[str, Any] = {"kind": kind}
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
    for key in ("month", "mock_round"):
        if exam[key] is not None:
            source[key] = int(exam[key])
    if exam["semester"] is not None:
        source["semester"] = str(exam["semester"])
    if schools:
        school = schools[0]
        source["school"] = str(school["short_name"] or school["name"])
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
            names: dict[str, dict[int, str]], scope: dict[str, Any],
            ) -> tuple[dict | None, str]:
    """主来源：快照优先回放，缺了从 ``stem_exams → exams`` 现场还原；返回 (来源, 题源)。"""
    links = _exams_of(conn, stem_id)
    kind = source_kind_of(conn, stem_id, scope=scope) if links else "self_made"
    stored = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCE_NS)
    if not (isinstance(stored, dict) and stored):
        items = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCES_NS)
        stored = (next((item for item in items if isinstance(item, dict) and item), None)
                  if isinstance(items, list) else None)
    if isinstance(stored, dict) and stored:
        return stored, kind
    if not links:
        return None, kind
    link, exam = links[0]
    return _source_from_exam(conn, link, exam, names, kind), kind


def sources_of(conn: sqlite3.Connection, stem_id: str) -> list[dict[str, Any]]:
    """一题挂的全部原卷（``stem_exams`` 逐行）：给「一题多卷」列表用，不走快照。"""
    links = _exams_of(conn, stem_id)
    if not links:
        return []
    names, scope = _names(conn), source_scope(conn)
    kind = source_kind_of(conn, stem_id, scope=scope)
    return [_source_from_exam(conn, link, exam, names, kind) for link, exam in links]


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


def _assemble_one(conn: sqlite3.Connection, row: Any, *, stem_row: Any,
                  types: dict[int, str], difficulties: dict[int, str],
                  modules: dict[int, tuple[str, str]], names: dict[str, dict[int, str]],
                  scope: dict[str, Any]) -> dict[str, Any] | None:
    question_id = str(row["id"])
    stem_id = str(_value(stem_row, "id") or _value(row, "stem_id") or stem_id_for(question_id))
    options = _options(conn, stem_id)
    qtype = type_of(stem_row, options, types)
    option_images = _option_images(conn, stem_id)
    extensions = compat_ext.load_extensions(conn, question_id)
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
    answer = _answer(conn, question_id, qtype, options)
    if answer:
        document["answer"] = answer
    solution = _solution(conn, question_id)
    if solution:
        document["solution"] = solution
    taxonomy = _taxonomy(conn, question_id)
    if taxonomy:
        document["taxonomy"] = taxonomy
    images = _images(conn, question_id, stem_id)
    if images:
        document["images"] = images
    tags_entry = extensions.get(compat_ext.EXT_TAGS_KEY)
    if isinstance(tags_entry, dict) and tags_entry.get("tags"):
        document["tags"] = tags_entry["tags"]
    grade_entry = extensions.get(compat_ext.EXT_GRADE_KEY)
    if isinstance(grade_entry, dict) and grade_entry.get("grade"):
        document["grade"] = str(grade_entry["grade"])
    source, source_kind = _source(conn, question_id, stem_id, names, scope)
    if source:
        document["source"] = source
    compat_ext.put_engine_meta(
        extensions, module_name=module[1] if module else "",
        module_code=module[0] if module else "", module_id=module_id,
        usage_count=usage_count, source_kind=source_kind,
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
    """questions 行（带不带 stems 列都行）→ 契约文档；旧库无题干层时返回空列表。"""
    items = list(rows)
    if not items or not has_stems(conn):
        return []
    tables = lookups(conn)
    types = codes or tables["type_code"]
    stem_rows = _load_stems(conn, [str(_value(row, "stem_id") or "") for row in items])
    names, scope = _names(conn), source_scope(conn)
    documents: list[dict[str, Any]] = []
    for row in items:
        question_id = str(row["id"])
        stem_id = str(_value(row, "stem_id") or "")
        stem_row = stem_rows.get(stem_id) if stem_id else None
        if stem_row is None:
            stem_row = _synthetic_stem(row)
        if stem_row is None:
            continue
        documents.append(_assemble_one(
            conn, row, stem_row=stem_row, types=types,
            difficulties=tables["difficulty_code"], modules=tables["modules"],
            names=names, scope=scope,
        ))
    return documents


__all__ = ["CHOICE_TYPES", "SOURCE_KINDS", "TYPE_BY_CODE", "assemble", "has_stems",
           "lookups", "source_kind_of", "source_scope", "sources_of", "stem_id_for",
           "type_of"]
