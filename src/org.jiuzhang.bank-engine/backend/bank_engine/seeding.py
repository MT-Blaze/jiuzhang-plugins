"""把沙盒验收库的全量种子翻译成关系表插入语句。

只做单表 ``executemany``，不在 SQL 里拼跨表结构；父子顺序即插入顺序。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import regions, school_top100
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
from .seeds.math import (
    MATH_EXAM_POINT_ROWS,
    MATH_KNOWLEDGE_EXAM_ROWS,
)
from .seeds.migrated_textbook_seed import MIGRATED_CHAPTER_ROWS
from .seeds.module_seed import MODULE_ROWS
from .seeds.physics import (
    PHYSICS_EXAM_POINT_ROWS,
    PHYSICS_KNOWLEDGE_EXAM_ROWS,
)
from .seeds.region_seed import REGION_ROWS
from .seeds.school_seed import SCHOOL_ROWS
from .seeds.textbook_snapshot import (
    SNAPSHOT_BOOK_ROWS,
    SNAPSHOT_VERSION_ROWS,
)

# 中国百强中学（2023 第十届）：对出厂 347 行算一次落库计划，重名 / 同校异写 /
# 同地区简称冲突的行在这里就筛掉。新库与重建库一次带上这批全国学校；
# 现成库由 school_top100.import_schools 补（同一份 plan，二次执行 0 新增）。
_TOP100_BASELINE = tuple(
    (row[1], row[2], regions.match_region_id(row[4]), row[3]) for row in SCHOOL_ROWS
)
_TOP100_PLANNED, _TOP100_SKIPPED = school_top100.plan(_TOP100_BASELINE)
_TOP100_ROWS = tuple(
    (
        len(SCHOOL_ROWS) + index + 1,
        item.name,
        item.short_name,
        item.code,
        item.region,
        None,
        item.region_id,
    )
    for index, item in enumerate(_TOP100_PLANNED)
)
# 百强批在本库种子里的 (id, code) 指纹：id 由「基线行数 + 序」固定，code 由名字算出。
# v24 → v25 的迁移用它判断这批学校是否已经进过某个库——进过就是删了也不补，
# 没进过（老库）才整批导入。见 migrate_v25 与 school_top100.import_schools(batch=)。
TOP100_BATCH: tuple[tuple[int, str], ...] = tuple(
    (int(row[0]), str(row[3])) for row in _TOP100_ROWS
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
    # 2026-12-05 v21：教材抓来的知识点种子整体作废，出厂库与重建库的
    # 知识点字典及其桥表恒为 0 行；表结构保留，知识点改由老师在库里自建。
    "dim_knowledge_points": 0,
    # 2026-12-04 干净发版：考点数据整体下线（导出到本地 data/exports/），
    # 出厂库与重建库这三张表恒为 0 行；表结构与运行时 API 保留。
    "dim_exam_points": 0,
    "knowledge_exam_map": 0,
    "exam_focus_nodes": 0,
    "chapter_knowledge_map": 0,
    "dim_regions": len(REGION_ROWS),
    "dim_schools": len(SCHOOL_ROWS) + len(_TOP100_ROWS),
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
    schools = tuple((*row, regions.match_region_id(row[4])) for row in SCHOOL_ROWS) + _TOP100_ROWS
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
                "INSERT INTO dim_schools "
                "(id, name, short_name, code, region, textbook_id, region_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                schools,
            ),
            (
                "INSERT INTO exams "
                "(id, name, year, region_id, exam_org_id, exam_level_id, month, "
                "exam_type_id, mock_round, grade_id, semester, subject_id, "
                "file_sha256, file_name, file_size, imported_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
