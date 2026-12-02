"""v2 关系表 → ``question_contract`` 标准文档的装配。

读路径与写路径共用这一份口径：选项/答案/图片/来源/考点逐张单表取回，
在 Python 层拼成契约形状；兼容层写入时保留的原始答案、来源与分类快照
优先回放，v2 原生录入的题目则从关系表现场还原。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable

from jzo_plugin_sdk.contract import CONTRACT_VERSION
from jzo_plugin_sdk.naming import compose_exam_name

from . import compat_ext

TYPE_BY_CODE = {
    "single_choice": "single_choice",
    "multiple_choice": "multiple_choice",
    "fill_blank": "fill_blank",
    "solution": "solution",
    "proof": "proof",
}
CHOICE_TYPES = ("single_choice", "multiple_choice")


def lookups(conn: sqlite3.Connection) -> dict[str, Any]:
    def by_id(table: str) -> dict[int, str]:
        return {int(row["id"]): str(row["code"]) for row in conn.execute(
            "SELECT id, code FROM " + table)}

    def id_by_code(table: str) -> dict[str, int]:
        return {str(row["code"]): int(row["id"]) for row in conn.execute(
            "SELECT id, code FROM " + table)}

    return {
        "type_code": by_id("dict_question_types"),
        "type_id": id_by_code("dict_question_types"),
        "difficulty_code": by_id("dict_difficulties"),
        "difficulty_id": id_by_code("dict_difficulties"),
        "subject_id": id_by_code("dict_subjects"),
        "quality_id": id_by_code("dict_question_qualities"),
        "exam_point": {
            str(row["code"]): row
            for row in conn.execute(
                "SELECT id, code, name, subject_id, chapter_id FROM dim_exam_points"
            )
        },
    }


def type_of(row: sqlite3.Row, options: list[sqlite3.Row], codes: dict[int, str]) -> str:
    code = codes.get(int(row["question_type_id"]))
    qtype = TYPE_BY_CODE.get(str(code or ""))
    if qtype is None:
        raise ValueError("题目引用的题型不在字典里")
    return qtype


def _options(conn: sqlite3.Connection, question_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        "SELECT id, option_label, content, is_correct FROM question_options "
        "WHERE question_id = ? ORDER BY id",
        (question_id,),
    ))


def _option_images(conn: sqlite3.Connection, question_id: str) -> dict[int, list[str]]:
    rows = conn.execute(
        "SELECT option_id, alt FROM question_images "
        "WHERE question_id = ? AND belongs_to = 'option' ORDER BY sort_order, id",
        (question_id,),
    ).fetchall()
    result: dict[int, list[str]] = {}
    for row in rows:
        alt = str(row["alt"] or "")
        if alt.startswith("img_"):
            result.setdefault(int(row["option_id"]), []).append(alt)
    return result


def _answer(conn: sqlite3.Connection, question_id: str, qtype: str, options: list[sqlite3.Row]) -> dict | None:
    stored = compat_ext.namespace_value(conn, question_id, compat_ext.ANSWER_NS)
    if isinstance(stored, dict) and stored.get("kind"):
        return stored
    if qtype in CHOICE_TYPES:
        keys = [str(item["option_label"]) for item in options if int(item["is_correct"])]
        if not keys:
            return None
        return {"kind": "choice", "choice_keys": keys, "final": ",".join(keys)}
    row = conn.execute(
        "SELECT answer_content FROM question_answers WHERE question_id = ? "
        "ORDER BY is_primary DESC, sort_order, id LIMIT 1",
        (question_id,),
    ).fetchone()
    if row is None or not str(row["answer_content"]).strip():
        return None
    content = str(row["answer_content"])
    kind = "proof" if qtype == "proof" else "text"
    return {"kind": kind, "content": content, "final": content[:2000]}


def _solution(conn: sqlite3.Connection, question_id: str) -> str:
    row = conn.execute(
        "SELECT content FROM question_solutions WHERE question_id = ? "
        "ORDER BY is_primary DESC, sort_order, id LIMIT 1",
        (question_id,),
    ).fetchone()
    return str(row["content"]) if row is not None else ""


def _taxonomy(conn: sqlite3.Connection, question_id: str) -> dict | None:
    exam_rows = conn.execute(
        "SELECT exam_point_id FROM question_exam_map WHERE question_id = ? "
        "ORDER BY exam_point_id",
        (question_id,),
    ).fetchall()
    knowledge_rows = conn.execute(
        "SELECT knowledge_point_id FROM question_knowledge_map WHERE question_id = ? "
        "ORDER BY knowledge_point_id",
        (question_id,),
    ).fetchall()
    if not exam_rows and not knowledge_rows:
        stored = compat_ext.namespace_value(conn, question_id, compat_ext.TAXONOMY_NS)
        if isinstance(stored, dict):
            # 快照里的空数组只是「清空动作」的遗迹，不是还挂着的关系，回显时丢掉。
            cleaned = {
                key: value for key, value in stored.items()
                if value not in (None, "", [], {})
            }
            return cleaned or None
        return None

    taxonomy: dict[str, Any] = {}
    if exam_rows:
        exam_point_ids = [int(row[0]) for row in exam_rows]
        marks = ",".join("?" for _ in exam_point_ids)
        exam_points = {
            int(row["id"]): row
            for row in conn.execute(
                "SELECT id, code, name, chapter_id FROM dim_exam_points "
                "WHERE id IN (" + marks + ")",
                exam_point_ids,
            )
        }
        first = exam_points.get(exam_point_ids[0])
        chapter_id = int(first["chapter_id"]) if first and first["chapter_id"] is not None else None
        if chapter_id is not None:
            chapter = conn.execute(
                "SELECT id, name, parent_id, textbook_id FROM dim_textbook_chapters WHERE id = ?",
                (chapter_id,),
            ).fetchone()
            if chapter is not None:
                textbook = conn.execute(
                    "SELECT name FROM dim_textbooks WHERE id = ?", (int(chapter["textbook_id"]),)
                ).fetchone()
                if textbook is not None:
                    taxonomy["textbook"] = str(textbook["name"])
                if chapter["parent_id"] is not None:
                    parent = conn.execute(
                        "SELECT name FROM dim_textbook_chapters WHERE id = ?",
                        (int(chapter["parent_id"]),),
                    ).fetchone()
                    if parent is not None:
                        taxonomy["chapter"] = str(parent["name"])
                    taxonomy["section"] = str(chapter["name"])
                else:
                    taxonomy["chapter"] = str(chapter["name"])
        if first is not None:
            taxonomy["topic"] = str(first["name"])
        taxonomy["exam_point_ids"] = [
            str(exam_points[item]["code"]) for item in exam_point_ids if item in exam_points
        ]
        taxonomy["exam_point_names"] = {
            str(exam_points[item]["code"]): str(exam_points[item]["name"])
            for item in exam_point_ids if item in exam_points
        }

    if knowledge_rows:
        knowledge_point_ids = [int(row[0]) for row in knowledge_rows]
        marks = ",".join("?" for _ in knowledge_point_ids)
        knowledge_points = {
            int(row["id"]): row
            for row in conn.execute(
                "SELECT id, code, name FROM dim_knowledge_points "
                "WHERE id IN (" + marks + ")",
                knowledge_point_ids,
            )
        }
        taxonomy["knowledge_point_ids"] = [
            str(knowledge_points[item]["code"])
            for item in knowledge_point_ids if item in knowledge_points
        ]
        taxonomy["knowledge_names"] = {
            str(knowledge_points[item]["code"]): str(knowledge_points[item]["name"])
            for item in knowledge_point_ids if item in knowledge_points
        }
    return taxonomy


def _source(conn: sqlite3.Connection, question_id: str) -> dict | None:
    stored = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCE_NS)
    if not (isinstance(stored, dict) and stored):
        items = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCES_NS)
        stored = next(
            (item for item in items if isinstance(item, dict) and item), None
        ) if isinstance(items, list) else None
    if isinstance(stored, dict) and stored:
        return stored
    exam = conn.execute(
        "SELECT qe.question_no, qe.exam_id FROM question_exams qe "
        "WHERE qe.question_id = ? ORDER BY qe.exam_id LIMIT 1",
        (question_id,),
    ).fetchone()
    if exam is None:
        return None
    row = conn.execute(
        "SELECT e.year, e.month, e.mock_round, e.semester, e.region_id,"
        " e.exam_type_id, e.grade_id, e.subject_id, e.exam_org_id, e.exam_level_id"
        " FROM exams e WHERE e.id = ?",
        (int(exam["exam_id"]),),
    ).fetchone()
    if row is None:
        return None
    names = {"exam_type": {}, "grade": {}, "subject": {}, "org": {}, "region": {}}
    for key, table in (("exam_type", "dict_exam_types"), ("grade", "dict_grades"),
                       ("subject", "dict_subjects"), ("org", "dict_exam_orgs"),
                       ("region", "dim_regions")):
        names[key] = {int(item[0]): str(item[1]) for item in conn.execute(
            "SELECT id, name FROM " + table)}
    school = conn.execute(
        "SELECT s.short_name, s.full_name, s.city FROM exam_school_map m "
        "JOIN dim_schools s ON s.id = m.school_id WHERE m.exam_id = ? "
        "ORDER BY s.id LIMIT 1",
        (int(exam["exam_id"]),),
    ).fetchone()
    title = compose_exam_name(
        year=row["year"],
        exam_type=names["exam_type"].get(int(row["exam_type_id"]), ""),
        exam_org_name=names["org"].get(int(row["exam_org_id"] or 0), ""),
        school_name=school["short_name"] if school else "",
        grade_name=names["grade"].get(int(row["grade_id"]), ""),
        month=row["month"],
        mock_round=row["mock_round"],
        semester=row["semester"],
        subject_name=names["subject"].get(int(row["subject_id"]), ""),
    )
    source: dict[str, Any] = {"paper_title": title}
    if exam["question_no"]:
        source["question_no"] = str(exam["question_no"])
    if row["year"] is not None:
        source["year"] = int(row["year"])
    source["exam_type"] = names["exam_type"].get(int(row["exam_type_id"]), "")
    if school is not None:
        source["school"] = str(school["short_name"] or school["full_name"])
        if school["city"]:
            source["region"] = str(school["city"])
    elif row["region_id"] is not None:
        source["region"] = names["region"].get(int(row["region_id"]), "")
    return {key: value for key, value in source.items() if value not in ("", None)}


def _images(conn: sqlite3.Connection, question_id: str) -> list[dict] | None:
    stored = compat_ext.namespace_value(conn, question_id, compat_ext.EXT_IMAGES_KEY)
    if isinstance(stored, dict) and isinstance(stored.get("images"), list):
        return stored["images"]
    rows = conn.execute(
        "SELECT id, belongs_to, option_id, path, tikz_code, alt FROM question_images "
        "WHERE question_id = ? ORDER BY sort_order, id",
        (question_id,),
    ).fetchall()
    if not rows:
        return None
    labels = {
        int(item["id"]): str(item["option_label"])
        for item in conn.execute(
            "SELECT id, option_label FROM question_options WHERE question_id = ?",
            (question_id,),
        )
    }
    images: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        role = str(row["belongs_to"])
        if role not in ("stem", "option", "solution"):
            role = "stem"
        item: dict[str, Any] = {
            "id": f"img_{question_id[2:]}_{index}",
            "role": role,
            "uri": str(row["path"]),
        }
        if role == "option" and row["option_id"] is not None:
            label = labels.get(int(row["option_id"]))
            if label:
                item["option_key"] = label
        if row["alt"]:
            item["alt"] = str(row["alt"])
        if row["tikz_code"]:
            item["tikz_code"] = str(row["tikz_code"])
        images.append(item)
    return images


def assemble(conn: sqlite3.Connection, rows: Iterable[sqlite3.Row], *,
             codes: dict[int, str] | None = None) -> list[dict[str, Any]]:
    tables = lookups(conn)
    codes = codes or tables["type_code"]
    difficulties = tables["difficulty_code"]
    documents: list[dict[str, Any]] = []
    for row in rows:
        question_id = str(row["id"])
        options = _options(conn, question_id)
        qtype = type_of(row, options, codes)
        option_images = _option_images(conn, question_id)
        snapshot = compat_ext.namespace_value(
            conn, question_id, compat_ext.EXT_IMAGES_KEY
        )
        snapshot_option_images: dict[str, list[str]] = {}
        for image in (snapshot.get("images") or []) if isinstance(snapshot, dict) else []:
            if not isinstance(image, dict) or image.get("role") != "option":
                continue
            key = str(image.get("option_key") or "")
            image_id = str(image.get("id") or "")
            if key and image_id:
                bucket = snapshot_option_images.setdefault(key, [])
                if image_id not in bucket:
                    bucket.append(image_id)
        document: dict[str, Any] = {
            "schema_version": str(row["schema_version"] or CONTRACT_VERSION),
            "id": question_id,
            "type": qtype,
            "stem": str(row["stem"]),
            "difficulty": difficulties.get(int(row["difficulty_id"]), "") or "L1",
        }
        if options:
            rendered_options: list[dict[str, Any]] = []
            for item in options:
                label = str(item["option_label"])
                image_ids = list(option_images.get(int(item["id"]), []))
                for image_id in snapshot_option_images.get(label, []):
                    if image_id not in image_ids:
                        image_ids.append(image_id)
                option = {"key": label, "content": str(item["content"])}
                if image_ids:
                    option["image_ids"] = image_ids
                rendered_options.append(option)
            document["options"] = rendered_options
        answer = _answer(conn, question_id, qtype, options)
        if answer:
            document["answer"] = answer
        solution = _solution(conn, question_id)
        if solution:
            document["solution"] = solution
        extensions = compat_ext.load_extensions(conn, question_id)
        taxonomy = _taxonomy(conn, question_id)
        if taxonomy:
            document["taxonomy"] = taxonomy
        images = _images(conn, question_id)
        if images:
            document["images"] = images
        tags_entry = extensions.get(compat_ext.EXT_TAGS_KEY)
        if isinstance(tags_entry, dict) and tags_entry.get("tags"):
            document["tags"] = tags_entry["tags"]
        grade_entry = extensions.get(compat_ext.EXT_GRADE_KEY)
        if isinstance(grade_entry, dict) and grade_entry.get("grade"):
            document["grade"] = str(grade_entry["grade"])
        source = _source(conn, question_id)
        if source:
            document["source"] = source
        document["extensions"] = extensions
        document["meta"] = {
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "revision": int(row["revision"] or 1),
            "status": str(row["status"] or "published"),
        }
        if row["author"]:
            document["meta"]["author"] = str(row["author"])
        documents.append(document)
    return documents


__all__ = ["CHOICE_TYPES", "TYPE_BY_CODE", "assemble", "lookups", "type_of"]
