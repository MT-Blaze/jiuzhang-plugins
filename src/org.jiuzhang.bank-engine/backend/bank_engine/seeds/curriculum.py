"""国家课标基础字典：年级、学科、题型与教研方法（数据在 ``curriculum.toml``）。

思想与核心素养按学段分列，见 ``curriculum_standards.py``。
"""

from __future__ import annotations

from ._rows import load_tables
from .curriculum_standards import CORE_COMPETENCY_ROWS, SUBJECT_THOUGHT_ROWS

(
    SUBJECT_ROWS,
    GRADE_ROWS,
    QUESTION_TYPE_ROWS,
    SOLUTION_METHOD_ROWS,
) = load_tables(
    "curriculum.toml", "subjects", "grades", "question_types", "solution_methods"
)

SUBJECT_MATH_ID = 2
STAGE_PRIMARY = "小学"
STAGE_JUNIOR = "初中"
STAGE_SENIOR = "高中"
STAGE_ALL = "全学段"
QUESTION_TYPE_CHOICE_IDS = (1, 2)
QUESTION_TYPE_SOLUTION_ID = 4

CURRICULUM_COUNTS: dict[str, int] = {
    "dict_subjects": len(SUBJECT_ROWS),
    "dict_grades": len(GRADE_ROWS),
    "dict_question_types": len(QUESTION_TYPE_ROWS),
    "dict_subject_thoughts": len(SUBJECT_THOUGHT_ROWS),
    "dict_solution_methods": len(SOLUTION_METHOD_ROWS),
    "dict_core_competencies": len(CORE_COMPETENCY_ROWS),
    # v21：教材抓来的知识点种子整体作废，这个出口恒为 0（表结构保留）。
    "dim_knowledge_points": 0,
}

__all__ = [
    "CORE_COMPETENCY_ROWS", "CURRICULUM_COUNTS", "GRADE_ROWS",
    "QUESTION_TYPE_CHOICE_IDS", "QUESTION_TYPE_ROWS", "QUESTION_TYPE_SOLUTION_ID",
    "SOLUTION_METHOD_ROWS", "STAGE_ALL", "STAGE_JUNIOR", "STAGE_PRIMARY",
    "STAGE_SENIOR", "SUBJECT_MATH_ID", "SUBJECT_ROWS", "SUBJECT_THOUGHT_ROWS",
]
