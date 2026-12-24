"""题库引擎 v2 的两层录题写入：先 upsert 题干，再写问法与其从表。

铁律对照：
- 不拼多表 JOIN，每张表一条独立 INSERT / UPDATE / SELECT；
- 不写 JSON 列，教研杂项落 ``question_supplements`` 的命名空间行；
- 题目身份由底座签发（``q_``），题干身份优先用契约给的 ``stem_key``，
  否则由题目 id 派生 ``s_``（与 migrate_v18 的 1:1 搬运用同一口径）；
- v18 无分值：exams / stem_exams / questions 都不写 score；地区按 exams.region_id 单值写；
- 任一从表写失败整题回滚，绝不留下「有题干没问法」的半道题。

校验在 ``writer_validate``，卷侧落库在 ``writer_exam``，公共口径在 ``writer_common``
（同为该目录兄弟文件，只为守住 500 行红线，对外仍只从本模块导入）。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from jzo_plugin_sdk import EntryRejected

from .models import CreatedQuestion, NewImage
from .writer_common import (
    IMAGE_ROLES,
    STEM_SLOT_ROLES,
    answer_kind_of,
    clean_text,
    format_code,
    format_id,
    module_id,
    new_question_id,
    normalize_exam_type,
    now_iso,
    ordinal_of,
    prompt_text,
    stem_id_for,
    stem_text,
)
from .writer_exam import (
    ensure_exam,
    ensure_exam_type_id,
    exam_name_for,
)
from .writer_validate import validate_question


def _upsert_stem(
    conn: sqlite3.Connection,
    stem_id: str,
    question: Any,
    *,
    status: str,
    revision: int,
    author: str | None,
    schema_version: str | None,
    created_at: str | None,
) -> None:
    """题干按 stem_id upsert：同题干多问法共用一行，正文/格式/模块以最后一次写为准。"""
    now = now_iso()
    row = conn.execute("SELECT id FROM stems WHERE id = ?", (stem_id,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO stems "
            "(id, subject_id, stem, format_id, module_id, status, revision, author, "
            "schema_version, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stem_id,
                int(question.subject_id),
                stem_text(question),
                format_id(question),
                module_id(question),
                status,
                max(1, int(revision)),
                author,
                schema_version,
                created_at or now,
                now,
            ),
        )
    else:
        conn.execute(
            "UPDATE stems SET subject_id = ?, stem = ?, format_id = ?, "
            "module_id = COALESCE(?, module_id), status = ?, revision = ?, "
            "author = COALESCE(?, author), schema_version = COALESCE(?, schema_version), "
            "updated_at = ?, deleted_at = NULL WHERE id = ?",
            (
                int(question.subject_id),
                stem_text(question),
                format_id(question),
                module_id(question),
                status,
                max(1, int(revision)),
                author,
                schema_version,
                now,
                stem_id,
            ),
        )


def _replace_stem_options(
    conn: sqlite3.Connection, stem_id: str, question: Any
) -> dict[str, int]:
    """选项挂题干：先清后插，返回 选项标号 → stem_options.id（供选项配图外键）。"""
    conn.execute("DELETE FROM stem_options WHERE stem_id = ?", (stem_id,))
    option_ids: dict[str, int] = {}
    for position, option in enumerate(question.options):
        cursor = conn.execute(
            "INSERT INTO stem_options "
            "(stem_id, option_label, content, is_correct, sort_order) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                stem_id,
                option.label,
                option.content.strip(),
                1 if option.is_correct else 0,
                position,
            ),
        )
        option_ids[option.label] = int(cursor.lastrowid)
    return option_ids


def _insert_images(
    conn: sqlite3.Connection,
    stem_id: str,
    question_id: str,
    images: tuple[NewImage, ...],
    option_ids: dict[str, int],
) -> None:
    """题干图/选项图挂 stem_id，答案图/解析图挂 question_id（v18 按槽位分属两层）。"""
    for position, image in enumerate(images):
        belongs_to = image.belongs_to if image.belongs_to in IMAGE_ROLES else "stem"
        is_stem_slot = belongs_to in STEM_SLOT_ROLES
        option_id = None
        if belongs_to == "option":
            option_id = option_ids.get(image.option_label or "")
            if option_id is None:
                continue
        conn.execute(
            "INSERT INTO question_images "
            "(stem_id, question_id, belongs_to, option_id, path, tikz_code, alt, sort_order) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stem_id if is_stem_slot else None,
                None if is_stem_slot else question_id,
                belongs_to,
                option_id,
                image.path[:500],
                None if not image.tikz_code else image.tikz_code[:20000],
                image.alt,
                position,
            ),
        )


def _insert_text_tables(
    conn: sqlite3.Connection, question_id: str, question: Any, answer_kind: str
) -> None:
    answer = str(question.answer or "").strip()
    if answer:
        conn.execute(
            "INSERT INTO question_answers "
            "(question_id, answer_kind, answer_content, is_primary, sort_order) "
            "VALUES (?, ?, ?, 1, 0)",
            (question_id, answer_kind, answer),
        )
    rows = []
    for index, item in enumerate(getattr(question, "solutions", ()) or ()):
        content = str(item.content or "").strip()
        if not content:
            continue
        rows.append((
            int(getattr(item, "sort_order", index)),
            index,
            str(item.title or "").strip() or None,
            content,
            bool(item.is_primary),
        ))
    if not rows:
        legacy = str(question.solution or "").strip()
        if legacy:
            rows.append((0, 0, None, legacy, True))
    if rows:
        rows.sort(key=lambda row: (row[0], row[1]))
        primary_index = next(
            (index for index, row in enumerate(rows) if row[4]), 0)
        for order, (_sort, _index, title, content, _flag) in enumerate(rows):
            conn.execute(
                "INSERT INTO question_solutions "
                "(question_id, title, content, is_primary, sort_order) "
                "VALUES (?, ?, ?, ?, ?)",
                (question_id, title, content, 1 if order == primary_index else 0, order),
            )
    remark = str(question.remark or "").strip()
    if remark:
        conn.execute(
            "INSERT INTO question_remarks (question_id, remark) VALUES (?, ?)",
            (question_id, remark),
        )
    for supplement in question.supplements:
        conn.execute(
            "INSERT INTO question_supplements "
            "(question_id, namespace, field_key, field_value, sort_order) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                question_id,
                clean_text(supplement.namespace, 32),
                clean_text(supplement.field_key, 32),
                supplement.field_value,
                supplement.sort_order,
            ),
        )


def _insert_maps(
    conn: sqlite3.Connection,
    question_id: str,
    question: Any,
    *,
    include_knowledge: bool = True,
) -> None:
    """v26 考点链路已删表，只写问法层的知识点关系。"""
    if include_knowledge:
        for point_id in dict.fromkeys(question.knowledge_point_ids):
            conn.execute(
                "INSERT INTO question_knowledge_map (question_id, knowledge_point_id) "
                "VALUES (?, ?)",
                (question_id, point_id),
            )


def _link_stem_exam(
    conn: sqlite3.Connection,
    stem_id: str,
    exam: Any,
    name: str | None,
) -> None:
    """卷关系挂题干层：stem_exams；v18 无 score，只留卷内题号。"""
    if exam is None:
        return
    exam_id = ensure_exam(conn, exam, name)
    conn.execute(
        "INSERT OR REPLACE INTO stem_exams (stem_id, exam_id, question_no) "
        "VALUES (?, ?, ?)",
        (stem_id, exam_id, exam.question_no),
    )


def _link_exams(conn: sqlite3.Connection, stem_id: str, question: Any) -> None:
    """把这道题的全部来源事实写进 stem_exams：每条来源一张卷、一行关系，没有主次。"""
    links = getattr(question, "exams", None)
    if links:
        for exam, name in links:
            if exam is not None:
                _link_stem_exam(conn, stem_id, exam, name or exam_name_for(question))
        return
    _link_stem_exam(conn, stem_id, question.exam, exam_name_for(question))


def create_question(
    conn: sqlite3.Connection,
    question: Any,
    *,
    question_id: str | None = None,
    status: str = "published",
    revision: int = 1,
    author: str | None = None,
    schema_version: str | None = None,
    created_at: str | None = None,
    manage_transaction: bool = True,
) -> CreatedQuestion:
    """先 upsert 题干层（stems / stem_options / stem_exams），再写问法层（questions 与从表）。"""
    validate_question(conn, question)
    question_id = question_id or new_question_id()
    stem_id = stem_id_for(question_id, getattr(question, "stem_key", None))
    now = now_iso()
    try:
        if manage_transaction:
            conn.execute("BEGIN")
        _upsert_stem(
            conn, stem_id, question,
            status=status, revision=revision, author=author,
            schema_version=schema_version, created_at=created_at,
        )
        option_ids = _replace_stem_options(conn, stem_id, question)
        try:
            conn.execute(
                "INSERT INTO questions "
                "(id, stem_id, ordinal, prompt, difficulty_id, quality_id, "
                "status, revision, author, schema_version, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    question_id,
                    stem_id,
                    ordinal_of(question),
                    prompt_text(question),
                    question.difficulty_id,
                    question.quality_id,
                    status,
                    max(1, int(revision)),
                    author,
                    schema_version,
                    created_at or now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise EntryRejected(
                "同一题干下问法序号已存在：" + str(ordinal_of(question))
            ) from exc
        _insert_images(conn, stem_id, question_id, question.images, option_ids)
        _insert_text_tables(
            conn, question_id, question,
            answer_kind_of(format_code(conn, format_id(question))),
        )
        _insert_maps(conn, question_id, question)
        _link_exams(conn, stem_id, question)
        if manage_transaction:
            conn.commit()
    except Exception:
        if manage_transaction:
            conn.rollback()
        raise
    return CreatedQuestion(question_id)


def replace_question(
    conn: sqlite3.Connection,
    question_id: str,
    question: Any,
    *,
    status: str,
    revision: int,
    author: str | None,
    schema_version: str | None,
    manage_transaction: bool = True,
    replace_knowledge_points: bool = True,
    replace_sources: bool = True,
) -> None:
    """整题覆盖：题干层 upsert + 问法层先清后插；知识点关系按调用方显式授权才重建。

    调用方没在文档里提知识点时必须传 ``False``，否则编辑一次题干就会
    把老师挂好的知识点删空。导入与整档替换仍默认全量重建。
    """
    validate_question(conn, question)
    row = conn.execute(
        "SELECT stem_id FROM questions WHERE id = ?", (question_id,)
    ).fetchone()
    if row is None:
        raise EntryRejected("题目不存在：" + question_id)
    old_stem_id = str(row[0])
    stem_id = stem_id_for(question_id, getattr(question, "stem_key", None))
    try:
        if manage_transaction:
            conn.execute("BEGIN")
        _upsert_stem(
            conn, stem_id, question,
            status=status, revision=revision, author=author,
            schema_version=schema_version, created_at=None,
        )
        # 题干层从表先清后插：先删图（含引用选项的图），再删选项。
        conn.execute(
            "DELETE FROM question_images WHERE stem_id = ? OR question_id = ?",
            (old_stem_id, question_id),
        )
        if stem_id != old_stem_id:
            conn.execute("DELETE FROM question_images WHERE stem_id = ?", (stem_id,))
        conn.execute("DELETE FROM stem_options WHERE stem_id = ?", (old_stem_id,))
        if stem_id != old_stem_id:
            conn.execute("DELETE FROM stem_options WHERE stem_id = ?", (stem_id,))
        if replace_knowledge_points:
            conn.execute(
                "DELETE FROM question_knowledge_map WHERE question_id = ?", (question_id,)
            )
        for table in ("question_answers", "question_solutions", "question_remarks",
                      "question_supplements"):
            conn.execute("DELETE FROM " + table + " WHERE question_id = ?", (question_id,))
        try:
            conn.execute(
                "UPDATE questions SET stem_id = ?, ordinal = ?, prompt = ?, "
                "difficulty_id = ?, quality_id = ?, status = ?, revision = ?, "
                "author = ?, schema_version = ?, updated_at = ?, deleted_at = NULL "
                "WHERE id = ?",
                (
                    stem_id,
                    ordinal_of(question),
                    prompt_text(question),
                    question.difficulty_id,
                    question.quality_id,
                    status,
                    max(1, int(revision)),
                    author,
                    schema_version,
                    now_iso(),
                    question_id,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise EntryRejected(
                "同一题干下问法序号已存在：" + str(ordinal_of(question))
            ) from exc
        option_ids = _replace_stem_options(conn, stem_id, question)
        _insert_images(conn, stem_id, question_id, question.images, option_ids)
        _insert_text_tables(
            conn, question_id, question,
            answer_kind_of(format_code(conn, format_id(question))),
        )
        _insert_maps(conn, question_id, question,
                     include_knowledge=replace_knowledge_points)
        if replace_sources:
            conn.execute("DELETE FROM stem_exams WHERE stem_id = ?", (stem_id,))
            _link_exams(conn, stem_id, question)
        if manage_transaction:
            conn.commit()
    except Exception:
        if manage_transaction:
            conn.rollback()
        raise


__all__ = [
    "EntryRejected",
    "create_question",
    "ensure_exam_type_id",
    "new_question_id",
    "normalize_exam_type",
    "replace_question",
    "stem_id_for",
]
