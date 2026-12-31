"""国家课标原文清单：学科思想与核心素养，数据在 ``curriculum_standards.toml``。

行形状：id / code / name / sort_order / subject_id / stage。
硬口径：照抄课标原文，不合并、不写「全学段」；未整理的学段留空。
"""

from __future__ import annotations

from ._rows import load_tables

SUBJECT_THOUGHT_ROWS, CORE_COMPETENCY_ROWS = load_tables(
    "curriculum_standards.toml", "subject_thoughts", "core_competencies"
)

__all__ = ["CORE_COMPETENCY_ROWS", "SUBJECT_THOUGHT_ROWS"]
