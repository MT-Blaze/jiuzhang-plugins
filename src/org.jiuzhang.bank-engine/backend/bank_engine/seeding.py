"""把沙盒验收库的全量种子翻译成关系表插入语句。

只做单表 ``executemany``，不在 SQL 里拼跨表结构；父子顺序即插入顺序。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import regions
from .seeds.books.registry import CHAPTER_ROWS
from .seeds.curriculum import (
    CORE_COMPETENCY_ROWS,
    CURRICULUM_COUNTS,
    GRADE_ROWS,
    QUESTION_TYPE_ROWS,
    SOLUTION_METHOD_ROWS,
    SUBJECT_ROWS,
    SUBJECT_THOUGHT_ROWS,
)
from .seeds.dictionaries import DIFFICULTY_SEED_ROWS, QUALITY_SEED_ROWS
from .seeds.exam_seed import (
    EXAM_LEVEL_ROWS,
    EXAM_ORG_ROWS,
    EXAM_ROWS,
    EXAM_SCHOOL_ROWS,
    EXAM_TYPE_ROWS,
)
from .seeds.exam_point_seed import EXAM_POINT_ROWS
from .seeds.knowledge_seed import KNOWLEDGE_POINT_ROWS
from .seeds.math import (
    MATH_CHAPTER_KNOWLEDGE_ROWS,
    MATH_EXAM_POINT_ROWS,
    MATH_KNOWLEDGE_EXAM_ROWS,
    MATH_KNOWLEDGE_ROWS,
)
from .seeds.migrated_textbook_seed import MIGRATED_CHAPTER_ROWS
from .seeds.module_seed import MODULE_ROWS
from .seeds.physics import (
    PHYSICS_CHAPTER_KNOWLEDGE_ROWS,
    PHYSICS_EXAM_POINT_ROWS,
    PHYSICS_KNOWLEDGE_EXAM_ROWS,
)
from .seeds.region_seed import REGION_ROWS
from .seeds.school_seed import SCHOOL_ROWS
from .seeds.textbook_snapshot import (
    SNAPSHOT_BOOK_ROWS,
    SNAPSHOT_VERSION_ROWS,
)

# 版本与册次以出厂快照为准：库里沿用了历史签发编号（含已删号的空档），
# 重新按 spec 推演无法复刻，故 2026-11-12 已从活跃库反向固化为字面量表。
ALL_VERSION_ROWS = SNAPSHOT_VERSION_ROWS
ALL_BOOK_ROWS = SNAPSHOT_BOOK_ROWS

EXPECTED_COUNTS: dict[str, int] = {
    "dict_subjects": len(SUBJECT_ROWS),
    "dict_grades": 12,
    "dict_question_types": len(QUESTION_TYPE_ROWS),
    "dict_difficulties": 5,
    "dict_question_qualities": 3,
    "dict_exam_types": len(EXAM_TYPE_ROWS),
    "dict_exam_levels": 7,
    "dict_exam_orgs": 1,
    "dict_subject_thoughts": CURRICULUM_COUNTS["dict_subject_thoughts"],
    "dict_solution_methods": CURRICULUM_COUNTS["dict_solution_methods"],
    "dict_core_competencies": CURRICULUM_COUNTS["dict_core_competencies"],
    "dim_textbook_versions": len(ALL_VERSION_ROWS),
    "dim_textbooks": len(ALL_BOOK_ROWS),
    "dim_textbook_chapters": 3519,
    "dim_knowledge_points": len(KNOWLEDGE_POINT_ROWS) + len(MATH_KNOWLEDGE_ROWS),
    "dim_exam_points": len(EXAM_POINT_ROWS) + len(MATH_EXAM_POINT_ROWS)
    + len(PHYSICS_EXAM_POINT_ROWS),
    "knowledge_exam_map": len(MATH_KNOWLEDGE_EXAM_ROWS)
    + len(PHYSICS_KNOWLEDGE_EXAM_ROWS),
    "chapter_knowledge_map": len(MATH_CHAPTER_KNOWLEDGE_ROWS)
    + len(PHYSICS_CHAPTER_KNOWLEDGE_ROWS),
    "dim_regions": len(REGION_ROWS),
    "dim_schools": 347,
    "dim_modules": len(MODULE_ROWS),
    "exams": 1,
    "exam_school_map": 2,
}

_TEACHING_DICTIONARIES = (
    ("dict_subject_thoughts", SUBJECT_THOUGHT_ROWS),
    ("dict_solution_methods", SOLUTION_METHOD_ROWS),
    ("dict_core_competencies", CORE_COMPETENCY_ROWS),
)


def _statements() -> tuple[tuple[str, tuple[tuple[Any, ...], ...]], ...]:
    subjects = tuple((row[0], row[1], row[2], row[0]) for row in SUBJECT_ROWS)
    qualities = tuple((row[0], row[1], row[2], row[0]) for row in QUALITY_SEED_ROWS)
    textbooks = ALL_BOOK_ROWS
    chapters = tuple(CHAPTER_ROWS) + tuple(MIGRATED_CHAPTER_ROWS)
    knowledge = tuple(KNOWLEDGE_POINT_ROWS) + tuple(MATH_KNOWLEDGE_ROWS)
    schools = tuple((*row, regions.match_region_id(row[4])) for row in SCHOOL_ROWS)
    exam_points = (
        tuple(EXAM_POINT_ROWS)
        + tuple(MATH_EXAM_POINT_ROWS)
        + tuple(PHYSICS_EXAM_POINT_ROWS)
    )
    statements: list[tuple[str, tuple[tuple[Any, ...], ...]]] = [
        (
            "INSERT INTO dict_subjects (id, code, name, sort_order) "
            "VALUES (?, ?, ?, ?)",
            subjects,
        ),
        (
            "INSERT INTO dict_grades (id, code, name, sort_order, stage) "
            "VALUES (?, ?, ?, ?, ?)",
            tuple(GRADE_ROWS),
        ),
        (
            "INSERT INTO dict_question_types (id, code, name, sort_order) "
            "VALUES (?, ?, ?, ?)",
            tuple(QUESTION_TYPE_ROWS),
        ),
        (
            "INSERT INTO dict_difficulties "
            "(id, code, name, sort_order, level, description, ai_prompt) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            tuple(DIFFICULTY_SEED_ROWS),
        ),
        (
            "INSERT INTO dict_question_qualities (id, code, name, sort_order) "
            "VALUES (?, ?, ?, ?)",
            qualities,
        ),
        (
            "INSERT INTO dict_exam_types (id, name, code, sort_order) "
            "VALUES (?, ?, ?, ?)",
            tuple(EXAM_TYPE_ROWS),
        ),
        (
            "INSERT INTO dict_exam_levels (id, name, code, sort_order) "
            "VALUES (?, ?, ?, ?)",
            tuple(EXAM_LEVEL_ROWS),
        ),
        (
            "INSERT INTO dict_exam_orgs (id, name, org_type, school_id) "
            "VALUES (?, ?, ?, ?)",
            tuple(EXAM_ORG_ROWS),
        ),
        (
            "INSERT INTO dim_modules (id, code, name, sort_order, subject_id) "
            "VALUES (?, ?, ?, ?, ?)",
            tuple(MODULE_ROWS),
        ),
    ]
    for table, rows in _TEACHING_DICTIONARIES:
        statements.append(
            (
                f"INSERT INTO {table} "
                "(id, code, name, sort_order, subject_id, stage) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                tuple(rows),
            )
        )
    statements.extend(
        (
            (
                "INSERT INTO dim_regions "
                "(id, name, code, level, parent_id, sort_order) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                tuple(REGION_ROWS),
            ),
            (
                "INSERT INTO dim_textbook_versions "
                "(id, name, code, sort_order, publisher, subject_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ALL_VERSION_ROWS,
            ),
            (
                "INSERT INTO dim_textbooks "
                "(id, name, code, sort_order, publisher, subject_id, grade_id, "
                "version_id, volume_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                textbooks,
            ),
            (
                "INSERT INTO dim_textbook_chapters "
                "(id, name, code, sort_order, textbook_id, parent_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                chapters,
            ),
            (
                "INSERT INTO dim_knowledge_points "
                "(id, code, name, sort_order, subject_id, parent_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                knowledge,
            ),
            (
                "INSERT INTO dim_exam_points "
                "(id, name, code, sort_order, subject_id, chapter_id, description) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                exam_points,
            ),
            (
                "INSERT INTO knowledge_exam_map "
                "(knowledge_point_id, exam_point_id, sort_order) "
                "VALUES (?, ?, ?)",
                tuple(MATH_KNOWLEDGE_EXAM_ROWS) + tuple(PHYSICS_KNOWLEDGE_EXAM_ROWS),
            ),
            (
                "INSERT INTO chapter_knowledge_map "
                "(chapter_id, knowledge_point_id, sort_order) "
                "VALUES (?, ?, ?)",
                tuple(MATH_CHAPTER_KNOWLEDGE_ROWS)
                + tuple(PHYSICS_CHAPTER_KNOWLEDGE_ROWS),
            ),
            (
                "INSERT INTO dim_schools "
                "(id, name, short_name, code, region, textbook_id, region_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                schools,
            ),
            (
                "INSERT INTO exams "
                "(id, name, year, region_id, exam_org_id, exam_level_id, month, "
                "exam_type_id, mock_round, grade_id, semester, subject_id, "
                "volume_code, file_sha256, file_name, file_size, imported_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(EXAM_ROWS),
            ),
            (
                "INSERT INTO exam_school_map (exam_id, school_id) VALUES (?, ?)",
                tuple(EXAM_SCHOOL_ROWS),
            ),
        )
    )
    return tuple(statements)


def apply_seeds(conn: sqlite3.Connection) -> dict[str, int]:
    for sql, rows in _statements():
        conn.executemany(sql, rows)
    counts = {
        table: int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])
        for table in EXPECTED_COUNTS
    }
    mismatched = {
        table: (counts[table], expected)
        for table, expected in EXPECTED_COUNTS.items()
        if counts[table] != expected
    }
    if mismatched:
        raise ValueError(f"种子计数不符：{mismatched}")
    return counts
