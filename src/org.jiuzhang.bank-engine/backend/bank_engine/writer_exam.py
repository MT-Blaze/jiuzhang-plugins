"""录题写入的卷侧落库：考试类型/层级/主体的懒创建与 exams 单表 upsert。

v18 口径：卷名落 ``exams.name``，地区按 ``exams.region_id`` 单值（可空），无分值。
"""

from __future__ import annotations

import secrets
import sqlite3
from typing import Any

from jzo_plugin_sdk import EntryRejected

from .exam_key import exam_natural_key, find_exam_id
from .exam_orgs import ensure_exam_org
from .writer_common import normalize_exam_type, now_iso


def ensure_exam_type_id(conn: sqlite3.Connection, name: str) -> int:
    """字典优先；字典里没有的新类型就地建档，绝不把老师填的类型丢掉或改名。"""
    text = normalize_exam_type(name)
    if not text:
        raise EntryRejected("考试类型不能为空")
    row = conn.execute(
        "SELECT id FROM dict_exam_types WHERE name = ? OR code = ?", (text, text)
    ).fetchone()
    if row is not None:
        return int(row[0])
    sort_order = int(
        conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM dict_exam_types"
        ).fetchone()[0]
    )
    cursor = conn.execute(
        "INSERT INTO dict_exam_types (name, code, sort_order) VALUES (?, ?, ?)",
        (text, "custom_" + secrets.token_hex(5), sort_order),
    )
    return int(cursor.lastrowid)


def _exam_level_id(conn: sqlite3.Connection, name: str | None) -> int | None:
    text = str(name or "").strip()
    if not text:
        return None
    row = conn.execute(
        "SELECT id FROM dict_exam_levels WHERE name = ? OR code = ?", (text, text)
    ).fetchone()
    return None if row is None else int(row[0])


def exam_name_for(question: Any) -> str | None:
    """卷名（3.0 的 source.paper_title）落 exams.name，最长 120。"""
    value = getattr(question, "exam_name", None)
    if value is None and question.exam is not None:
        value = getattr(question.exam, "name", None)
    text = str(value or "").strip()[:120]
    return text or None


def exam_volume_code_for(question: Any) -> str | None:
    """册次编码（契约题干层的 volume_code）落 exams.volume_code，最长 64。

    该列由后续 schema 版本补入；写入前用 PRAGMA 探测，列不存在时静默跳过，
    避免「schema 未加列就写」把整题写入打崩。
    """
    value = getattr(question, "volume_code", None)
    if value is None and question.exam is not None:
        value = getattr(question.exam, "volume_code", None)
    text = str(value or "").strip()[:64]
    return text or None


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(
        str(row[1]) == column for row in conn.execute("PRAGMA table_info(" + table + ")")
    )


def ensure_exam(
    conn: sqlite3.Connection,
    exam: Any,
    name: str | None,
    volume_code: str | None = None,
) -> int:
    """按自然键复用同一张卷；卷名/层级/地区/册次按最后一次口径更新。"""
    exam_type_id = ensure_exam_type_id(conn, exam.exam_type)
    exam_org_id = ensure_exam_org(
        conn, exam.exam_org, exam.exam_org_type, exam.school_ids
    )
    exam_level_id = _exam_level_id(conn, exam.exam_level)
    key = exam_natural_key(
        year=exam.year,
        month=exam.month,
        mock_round=exam.mock_round,
        semester=exam.semester,
        exam_org_id=exam_org_id,
        subject_id=exam.subject_id,
        grade_id=exam.grade_id,
        exam_type_id=exam_type_id,
    )
    exam_id = find_exam_id(conn, key)
    region_id = getattr(exam, "region_id", None)
    support_volume = _has_column(conn, "exams", "volume_code")
    if exam_id is not None:
        if support_volume:
            conn.execute(
                "UPDATE exams SET name = COALESCE(?, name), "
                "region_id = COALESCE(?, region_id), "
                "volume_code = COALESCE(?, volume_code), "
                "exam_level_id = COALESCE(?, exam_level_id) WHERE id = ?",
                (name, region_id, volume_code, exam_level_id, exam_id),
            )
        else:
            conn.execute(
                "UPDATE exams SET name = COALESCE(?, name), "
                "region_id = COALESCE(?, region_id), "
                "exam_level_id = COALESCE(?, exam_level_id) WHERE id = ?",
                (name, region_id, exam_level_id, exam_id),
            )
    else:
        columns = (
            "(name, year, region_id, exam_org_id, exam_level_id, month, exam_type_id, "
            "mock_round, grade_id, semester, subject_id)"
            if not support_volume
            else "(name, year, region_id, volume_code, exam_org_id, exam_level_id, month, "
                 "exam_type_id, mock_round, grade_id, semester, subject_id)"
        )
        marks = "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?" if not support_volume else "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?"
        values = [
            name,
            int(exam.year),
            region_id,
            exam_org_id,
            exam_level_id,
            exam.month,
            exam_type_id,
            exam.mock_round,
            exam.grade_id,
            exam.semester,
            exam.subject_id,
        ]
        if support_volume:
            values.insert(3, volume_code)
        cursor = conn.execute(
            "INSERT INTO exams " + columns + " VALUES (" + marks + ")", values
        )
        exam_id = int(cursor.lastrowid)
    for school_id in dict.fromkeys(exam.school_ids):
        conn.execute(
            "INSERT OR IGNORE INTO exam_school_map (exam_id, school_id) VALUES (?, ?)",
            (exam_id, school_id),
        )
    return exam_id


__all__ = [
    "ensure_exam",
    "ensure_exam_type_id",
    "exam_name_for",
    "exam_volume_code_for",
]
