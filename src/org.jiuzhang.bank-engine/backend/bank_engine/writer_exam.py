"""录题写入的卷侧落库：考试类型/层级/主体的懒创建与 exams 单表 upsert。

v18 口径：卷名落 ``exams.name``，地区按 ``exams.region_id`` 单值（可空），无分值。
v19 口径：``exams.volume_code``（册次）整列删除，卷不再记录册次。

两条归一（2026-12-04，用户拍板）：
- **考试类型去重**：老师手打的「模拟考试」「 模拟考 」都要落成字典里那一条
  ``模拟考``，不许每换一种写法就在 ``dict_exam_types`` 里长出一行新档；
- **主体是学校就回挂学校**：主体名认得 ``dim_schools`` 时，``dict_exam_orgs.school_id``
  一律补上，并往 ``exam_school_map`` 补一行——卷子按学校检索才搜得到。
"""

from __future__ import annotations

import logging
import re
import secrets
import sqlite3
from typing import Any

from jzo_plugin_sdk import EntryRejected

from .exam_key import exam_natural_key, find_exam_id
from .exam_orgs import ensure_exam_org_with_school
from .writer_common import now_iso

_SPACE_RE = re.compile(r"\s+")

_LOGGER = logging.getLogger(__name__)
# 「模拟考试」是老师最常写的别名，字典里那一条叫「模拟考」；先换字再谈去重。
_EXAM_TYPE_ALIASES = (("模拟考试", "模拟考"), ("模拟考考试", "模拟考"))


def normalize_exam_type_name(value: Any) -> str:
    """考试类型归一：去空白 → 认别名 → 去「考试」后缀。

    只做这三种机械归一，绝不把老师写的类型悄悄改成另一个类别：
    ``高三联考`` 原样保留，``学业水平考试`` 落 ``学业水平``（字典里就是这四个字）。
    """
    text = _SPACE_RE.sub("", str(value or ""))
    for alias, canonical in _EXAM_TYPE_ALIASES:
        if alias in text:
            text = text.replace(alias, canonical)
    # 去尾部「考试」：至少留两个字，否则「考试」本身会被抹成空串。
    while text.endswith("考试") and len(text) > 2:
        text = text[:-2]
    return text[:64]


def ensure_exam_type_id(conn: sqlite3.Connection, name: str) -> int:
    """字典优先；字典里没有的新类型就地建档，绝不把老师填的类型丢掉或改名。

    去重口径见 ``normalize_exam_type_name``：库里的行与老师这次的输入都先归一，
    归一后相同即视为同一条，直接复用那一行的 ID——同一个类型只许有一行。
    """
    text = normalize_exam_type_name(name)
    if not text:
        raise EntryRejected("考试类型不能为空")
    rows = conn.execute("SELECT id, name, code FROM dict_exam_types").fetchall()
    for row in rows:
        if str(row["code"]) == text or normalize_exam_type_name(row["name"]) == text:
            return int(row["id"])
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
    """考试层级：7 条字典行只认名字/编码，也收数字 ID；认不出就留空，不硬编。

    名字里的空格一律抹掉再比（老师从别处粘过来的「省内 统考」也要认成「省内统考」）。
    批次面板选的 ``exam_level_id`` 由入口从 ``extensions`` 提升成数字串传进来，这里按
    主键命中就写 ``exams.exam_level_id``——不依赖 ``source`` 里是否还有层级名字。
    字典里查不到的脏 ID 记警告后留空，绝不抛异常打断整批入库。
    """
    text = str(name or "").strip()
    if not text:
        return None
    if text.isdigit():
        row = conn.execute(
            "SELECT id FROM dict_exam_levels WHERE id = ?", (int(text),)
        ).fetchone()
        if row is None:
            _LOGGER.warning(
                "考试层级 ID 不在字典里，exams.exam_level_id 置空：%s", text
            )
            return None
        return int(row[0])
    needle = _SPACE_RE.sub("", text)
    for row in conn.execute("SELECT id, name, code FROM dict_exam_levels").fetchall():
        if str(row["code"]) == text or _SPACE_RE.sub("", str(row["name"])) == needle:
            return int(row["id"])
    return None


def exam_name_for(question: Any) -> str | None:
    """卷名落 exams.name，最长 120。

    3.0 的 source.paper_title 已经是老师定过的 display_name（默认原文件名，可改）；
    这里只做归一与截断，绝不再按元数据拼一个名字出来。
    """
    value = getattr(question, "exam_name", None)
    if value is None and question.exam is not None:
        value = getattr(question.exam, "name", None)
    text = str(value or "").strip()[:120]
    return text or None


def _region_id_of(exam: Any) -> int | None:
    """参考地区：外键写 ``exams.region_id``；非数字/不存在的值一律当没填。"""
    value = getattr(exam, "region_id", None)
    try:
        region_id = int(value)
    except (TypeError, ValueError):
        return None
    return region_id if region_id > 0 else None


def ensure_exam(
    conn: sqlite3.Connection,
    exam: Any,
    name: str | None,
) -> int:
    """按自然键复用同一张卷；卷名/层级/地区按最后一次口径更新。"""
    exam_type_id = ensure_exam_type_id(conn, exam.exam_type)
    exam_org_id, org_school_id = ensure_exam_org_with_school(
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
    region_id = _region_id_of(exam)
    file_sha256 = str(getattr(exam, "file_sha256", None) or "").strip() or None
    file_name = str(getattr(exam, "file_name", None) or "").strip()[:200] or None
    file_size = getattr(exam, "file_size", None)
    imported_at = str(getattr(exam, "imported_at", None) or "").strip() or None
    source_batch_id = str(getattr(exam, "source_batch_id", None) or "").strip()[:64] or None
    if exam_id is not None:
        conn.execute(
            "UPDATE exams SET name = COALESCE(?, name), "
            "region_id = COALESCE(?, region_id), "
            "exam_level_id = COALESCE(?, exam_level_id), "
            "file_sha256 = COALESCE(?, file_sha256), "
            "file_name = COALESCE(?, file_name), "
            "file_size = COALESCE(?, file_size), "
            "imported_at = COALESCE(imported_at, ?), "
            "source_batch_id = COALESCE(source_batch_id, ?) WHERE id = ?",
            (name, region_id, exam_level_id, file_sha256, file_name, file_size,
             imported_at or now_iso(), source_batch_id, exam_id),
        )
    else:
        columns = (
            "(name, year, region_id, exam_org_id, exam_level_id, month, exam_type_id, "
            "mock_round, grade_id, semester, subject_id, file_sha256, file_name, "
            "file_size, imported_at, source_batch_id)"
        )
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
            file_sha256,
            file_name,
            file_size,
            imported_at or now_iso(),
            source_batch_id,
        ]
        cursor = conn.execute(
            "INSERT INTO exams " + columns
            + " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            values,
        )
        exam_id = int(cursor.lastrowid)
    # 主体本身就是一所学校时，卷子也要挂进学校映射表：只挂 dict_exam_orgs 的话，
    # 「按学校查卷」在 exam_school_map 上永远查不到这张卷。
    linked = [int(org_school_id)] if org_school_id else []
    for school_id in dict.fromkeys([*linked, *exam.school_ids]):
        conn.execute(
            "INSERT OR IGNORE INTO exam_school_map (exam_id, school_id) VALUES (?, ?)",
            (exam_id, school_id),
        )
    return exam_id


__all__ = [
    "ensure_exam",
    "ensure_exam_type_id",
    "exam_name_for",
    "normalize_exam_type_name",
]
