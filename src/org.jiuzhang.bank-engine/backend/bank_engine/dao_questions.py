"""题目 DAO：v18 两层模型（stems + questions）的分页与整题装配。

每次只让一张表当驱动表：先取关系表里的问法 id，再分片回 ``questions``，
再按 stem_id 分片回 ``stems``；选项在题干侧（stem_options），答案解析仍挂问法侧，
所有跨表拼装留在 Python 层。题干正文/学科/题型格式从 stems 继承，questions 不再冗余。
"""

from __future__ import annotations

import sqlite3
from typing import Iterable

from . import dao_base
from .models import (
    QuestionAnswer,
    QuestionExam,
    QuestionImage,
    QuestionOption,
    QuestionPage,
    QuestionRecord,
    QuestionSolution,
    QuestionSummary,
    QuestionSupplement,
)
from jzo_plugin_sdk.naming import compose_exam_name

# v18：questions 只有问法级属性；题干正文/学科/题型格式在 stems。
QUESTION_COLUMNS = (
    "id, stem_id, ordinal, prompt, difficulty_id, quality_id, usage_count, "
    "deleted_at, created_at, updated_at"
)
STEM_COLUMNS = "id, subject_id, stem, format_id, module_id, deleted_at"


def _optional_int(value: object) -> int | None:
    return None if value is None else int(value)


def _summary(
    row: sqlite3.Row,
    stem: sqlite3.Row | None,
    codes: dict[str, dict[int, str]],
) -> QuestionSummary:
    return QuestionSummary(
        id=str(row["id"]),
        stem="" if stem is None else str(stem["stem"]),
        subject_id=0 if stem is None else int(stem["subject_id"]),
        question_type=(
            "" if stem is None else codes["question_types"].get(int(stem["format_id"]), "")
        ),
        difficulty=codes["difficulties"].get(int(row["difficulty_id"]), ""),
        quality=codes["qualities"].get(int(row["quality_id"]), ""),
        deleted_at=None if row["deleted_at"] is None else str(row["deleted_at"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _count(conn: sqlite3.Connection, table: str, column: str, value: int) -> int:
    sql = "SELECT COUNT(*) FROM " + table + " WHERE " + column + " = ?"
    return int(conn.execute(sql, (value,)).fetchone()[0])


def _driver_ids(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    value: int,
    limit: int,
    offset: int,
) -> list[str]:
    sql = (
        "SELECT question_id FROM " + table + " WHERE " + column + " = ? "
        "ORDER BY question_id LIMIT ? OFFSET ?"
    )
    return [str(row[0]) for row in conn.execute(sql, (value, limit, offset))]


def _load_questions(
    conn: sqlite3.Connection, ids: list[str]
) -> dict[str, sqlite3.Row]:
    return dao_base.load_rows_by_ids(
        conn, "SELECT " + QUESTION_COLUMNS + " FROM questions", ids
    )


def _load_stems(
    conn: sqlite3.Connection, stem_ids: Iterable[str]
) -> dict[str, sqlite3.Row]:
    return dao_base.load_rows_by_ids(
        conn, "SELECT " + STEM_COLUMNS + " FROM stems", stem_ids
    )


def _page(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    value: int,
    limit: int,
    offset: int,
) -> QuestionPage:
    total = _count(conn, table, column, value)
    ids = _driver_ids(conn, table, column, value, limit, offset)
    if not ids:
        return QuestionPage((), total, limit, offset)
    rows = _load_questions(conn, ids)
    stems = _load_stems(conn, [str(row["stem_id"]) for row in rows.values()])
    codes = dao_base.dictionary_codes(conn)
    items = tuple(
        _summary(rows[qid], stems.get(str(rows[qid]["stem_id"])), codes)
        for qid in ids
        if qid in rows
    )
    return QuestionPage(items, total, limit, offset)


def questions_by_exam_point(
    conn: sqlite3.Connection,
    exam_point_id: int,
    limit: int = 20,
    offset: int = 0,
) -> QuestionPage:
    return _page(conn, "question_exam_map", "exam_point_id", exam_point_id, limit, offset)


def questions_by_knowledge_point(
    conn: sqlite3.Connection,
    knowledge_point_id: int,
    limit: int = 20,
    offset: int = 0,
) -> QuestionPage:
    return _page(
        conn, "question_knowledge_map", "knowledge_point_id", knowledge_point_id, limit, offset
    )


def _children(conn: sqlite3.Connection, table: str, question_id: str, order: str) -> list[sqlite3.Row]:
    sql = "SELECT * FROM " + table + " WHERE question_id = ? ORDER BY " + order
    return list(conn.execute(sql, (question_id,)))


def _options(conn: sqlite3.Connection, stem_id: str) -> tuple[QuestionOption, ...]:
    rows = conn.execute(
        "SELECT id, option_label, content, is_correct FROM stem_options "
        "WHERE stem_id = ? ORDER BY sort_order, option_label",
        (stem_id,),
    )
    return tuple(
        QuestionOption(
            id=int(row["id"]),
            label=str(row["option_label"]),
            content=str(row["content"]),
            is_correct=bool(row["is_correct"]),
        )
        for row in rows
    )


def _answers(conn: sqlite3.Connection, question_id: str) -> tuple[QuestionAnswer, ...]:
    rows = _children(conn, "question_answers", question_id, "sort_order, id")
    return tuple(
        QuestionAnswer(str(row["answer_content"]), bool(row["is_primary"]), int(row["sort_order"]))
        for row in rows
    )


def _solutions(conn: sqlite3.Connection, question_id: str) -> tuple[QuestionSolution, ...]:
    rows = _children(conn, "question_solutions", question_id, "sort_order, id")
    return tuple(
        QuestionSolution(str(row["content"]), bool(row["is_primary"]), int(row["sort_order"]))
        for row in rows
    )


def _remarks(conn: sqlite3.Connection, question_id: str) -> tuple[str, ...]:
    row = conn.execute(
        "SELECT remark FROM question_remarks WHERE question_id = ?", (question_id,)
    ).fetchone()
    return () if row is None else (str(row["remark"]),)


def _supplements(conn: sqlite3.Connection, question_id: str) -> tuple[QuestionSupplement, ...]:
    rows = _children(conn, "question_supplements", question_id, "namespace, sort_order, id")
    return tuple(
        QuestionSupplement(
            str(row["namespace"]),
            str(row["field_key"]),
            str(row["field_value"]),
            int(row["sort_order"]),
        )
        for row in rows
    )


def _images(
    conn: sqlite3.Connection, stem_id: str, question_id: str
) -> tuple[QuestionImage, ...]:
    """题干图/选项图按 stem_id，答案图/解析图按 question_id；一张表分两槽位取回。"""
    rows = conn.execute(
        "SELECT belongs_to, path, alt, sort_order, option_id, tikz_code "
        "FROM question_images WHERE stem_id = ? OR question_id = ? "
        "ORDER BY belongs_to, sort_order, id",
        (stem_id, question_id),
    )
    return tuple(
        QuestionImage(
            str(row["belongs_to"]),
            str(row["path"]),
            None if row["alt"] is None else str(row["alt"]),
            int(row["sort_order"]),
            _optional_int(row["option_id"]),
            None if row["tikz_code"] is None else str(row["tikz_code"]),
        )
        for row in rows
    )


def _schools_by_exam(
    conn: sqlite3.Connection, exam_ids: list[int]
) -> dict[int, tuple[tuple[int, str], ...]]:
    links: dict[int, list[int]] = {}
    for part in dao_base.chunks(exam_ids):
        clause, params = dao_base.in_sql("exam_id", part)
        for row in conn.execute(
            "SELECT exam_id, school_id FROM exam_school_map WHERE " + clause
            + " ORDER BY exam_id, school_id",
            params,
        ):
            links.setdefault(int(row["exam_id"]), []).append(int(row["school_id"]))
    school_ids = [school_id for values in links.values() for school_id in values]
    schools = dao_base.load_rows_by_ids(conn, "SELECT id, name FROM dim_schools", school_ids)
    return {
        exam_id: tuple(
            (school_id, str(schools[school_id]["name"]))
            for school_id in school_ids_of_exam
            if school_id in schools
        )
        for exam_id, school_ids_of_exam in links.items()
    }


def _exams(conn: sqlite3.Connection, stem_id: str) -> tuple[QuestionExam, ...]:
    maps = conn.execute(
        "SELECT exam_id, question_no FROM stem_exams WHERE stem_id = ? ORDER BY exam_id",
        (stem_id,),
    ).fetchall()
    if not maps:
        return ()
    exam_ids = [int(row["exam_id"]) for row in maps]
    rows = dao_base.load_rows_by_ids(
        conn,
        "SELECT id, year, region_id, exam_org_id, exam_level_id, month, exam_type_id, "
        "mock_round, grade_id, semester, subject_id FROM exams",
        exam_ids,
    )
    type_ids = [int(row["exam_type_id"]) for row in rows.values()]
    types = dao_base.load_rows_by_ids(
        conn, "SELECT id, name FROM dict_exam_types", type_ids
    )
    org_ids = [
        int(row["exam_org_id"]) for row in rows.values() if row["exam_org_id"] is not None
    ]
    orgs = dao_base.load_rows_by_ids(
        conn, "SELECT id, name FROM dict_exam_orgs", org_ids
    )
    level_ids = [
        int(row["exam_level_id"]) for row in rows.values() if row["exam_level_id"] is not None
    ]
    levels = dao_base.load_rows_by_ids(
        conn, "SELECT id, name FROM dict_exam_levels", level_ids
    )
    names = dao_base.dictionary_names(conn)
    schools = _schools_by_exam(conn, exam_ids)
    items: list[QuestionExam] = []
    for row in maps:
        exam = rows.get(int(row["exam_id"]))
        if exam is None:
            continue
        exam_id = int(exam["id"])
        exam_schools = list(schools.get(exam_id, ()))
        exam_type = (
            str(types[int(exam["exam_type_id"])]["name"])
            if int(exam["exam_type_id"]) in types else ""
        )
        exam_org_id = None if exam["exam_org_id"] is None else int(exam["exam_org_id"])
        exam_org_name = (
            str(orgs[exam_org_id]["name"]) if exam_org_id in orgs else None
        )
        exam_level_id = (
            None if exam["exam_level_id"] is None else int(exam["exam_level_id"])
        )
        exam_level = (
            str(levels[exam_level_id]["name"]) if exam_level_id in levels else None
        )
        grade_id = int(exam["grade_id"])
        subject_id = int(exam["subject_id"])
        grade_name = names["grades"].get(grade_id, "")
        subject_name = names["subjects"].get(subject_id, "")
        school_name = next((name for _, name in exam_schools if name), None)
        mock_round = None if exam["mock_round"] is None else int(exam["mock_round"])
        month = None if exam["month"] is None else int(exam["month"])
        semester = None if exam["semester"] is None else str(exam["semester"])
        items.append(
            QuestionExam(
                id=exam_id,
                year=int(exam["year"]),
                month=month,
                subject_id=subject_id,
                grade_id=grade_id,
                exam_type=exam_type,
                exam_level=exam_level,
                exam_org_id=exam_org_id,
                exam_org_name=exam_org_name,
                region_id=None if exam["region_id"] is None else int(exam["region_id"]),
                mock_round=mock_round,
                semester=semester,
                display_name=compose_exam_name(
                    year=int(exam["year"]),
                    exam_type=exam_type,
                    exam_org_name=exam_org_name,
                    school_name=school_name,
                    grade_name=grade_name,
                    month=month,
                    mock_round=mock_round,
                    semester=semester,
                    subject_name=subject_name,
                ),
                question_no=None if row["question_no"] is None else str(row["question_no"]),
                school_ids=tuple(school_id for school_id, _ in exam_schools),
                school_names=tuple(name for _, name in exam_schools),
            )
        )
    return tuple(items)


def _exam_point_ids(conn: sqlite3.Connection, question_id: str) -> list[int]:
    rows = conn.execute(
        "SELECT exam_point_id FROM question_exam_map "
        "WHERE question_id = ? ORDER BY exam_point_id",
        (question_id,),
    )
    return [int(row[0]) for row in rows]


def _point_ids(conn: sqlite3.Connection, question_id: str) -> list[int]:
    rows = conn.execute(
        "SELECT knowledge_point_id FROM question_knowledge_map "
        "WHERE question_id = ? ORDER BY knowledge_point_id",
        (question_id,),
    )
    return [int(row[0]) for row in rows]


def get_question(conn: sqlite3.Connection, question_id: str) -> QuestionRecord | None:
    row = conn.execute(
        "SELECT " + QUESTION_COLUMNS + " FROM questions WHERE id = ?", (question_id,)
    ).fetchone()
    if row is None:
        return None
    stem_id = str(row["stem_id"])
    stem = _load_stems(conn, [stem_id]).get(stem_id)
    codes = dao_base.dictionary_codes(conn)
    exam_points = dao_base.load_exam_points(conn, _exam_point_ids(conn, question_id))
    points = dao_base.load_knowledge_points(conn, _point_ids(conn, question_id))
    summary = _summary(row, stem, codes)
    return QuestionRecord(
        id=summary.id,
        stem=summary.stem,
        subject_id=summary.subject_id,
        question_type=summary.question_type,
        difficulty=summary.difficulty,
        quality=summary.quality,
        deleted_at=summary.deleted_at,
        created_at=summary.created_at,
        updated_at=summary.updated_at,
        options=_options(conn, stem_id),
        answers=_answers(conn, question_id),
        solutions=_solutions(conn, question_id),
        remarks=_remarks(conn, question_id),
        supplements=_supplements(conn, question_id),
        images=_images(conn, stem_id, question_id),
        exams=_exams(conn, stem_id),
        exam_points=tuple(
            exam_points[key] for key in sorted(exam_points)
        ),
        knowledge_points=tuple(points[key] for key in sorted(points)),
        stem_id=stem_id,
        ordinal=int(row["ordinal"]),
        prompt=str(row["prompt"] or ""),
        usage_count=int(row["usage_count"]),
    )


def exam_point_question_counts(
    conn: sqlite3.Connection, exam_point_ids: Iterable[int]
) -> dict[int, int]:
    ids = list(dict.fromkeys(exam_point_ids))
    counts: dict[int, int] = {}
    for part in dao_base.chunks(ids):
        clause, params = dao_base.in_sql("exam_point_id", part)
        sql = "SELECT exam_point_id, COUNT(*) FROM question_exam_map WHERE " + clause
        rows = conn.execute(sql, params)
        counts.update({int(row[0]): int(row[1]) for row in rows if row[0] is not None})
    return counts


def point_question_counts(
    conn: sqlite3.Connection, point_ids: Iterable[int]
) -> dict[int, int]:
    ids = list(dict.fromkeys(point_ids))
    counts: dict[int, int] = {}
    for part in dao_base.chunks(ids):
        clause, params = dao_base.in_sql("knowledge_point_id", part)
        sql = "SELECT knowledge_point_id, COUNT(*) FROM question_knowledge_map WHERE " + clause
        rows = conn.execute(sql, params)
        counts.update({int(row[0]): int(row[1]) for row in rows if row[0] is not None})
    return counts


__all__ = [
    "exam_point_question_counts",
    "get_question",
    "point_question_counts",
    "questions_by_exam_point",
    "questions_by_knowledge_point",
]
