"""考试字典与示例试卷种子：数据在 ``exam_seed.toml``（单一数据源）。"""

from __future__ import annotations

from ._rows import load_tables

(
    EXAM_TYPE_ROWS,
    EXAM_LEVEL_ROWS,
    EXAM_ORG_ROWS,
    EXAM_ROWS,
    EXAM_SCHOOL_ROWS,
) = load_tables(
    "exam_seed.toml", "exam_types", "exam_levels", "exam_orgs", "exams", "exam_schools"
)

__all__ = [
    "EXAM_LEVEL_ROWS", "EXAM_ORG_ROWS", "EXAM_ROWS", "EXAM_SCHOOL_ROWS",
    "EXAM_TYPE_ROWS",
]
