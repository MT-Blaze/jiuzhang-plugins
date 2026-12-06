"""维度 DAO：考点、知识点树、教材与章节。每次只读一张表，树形结构在 Python 层组装。"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from . import dao_base
from .dao_questions import exam_point_question_counts, point_question_counts
from .models import (
    Chapter,
    ExamPoint,
    KnowledgeNode,
    KnowledgePoint,
    Module,
    Region,
    School,
    Textbook,
    TextbookVersion,
)

EXAM_POINT_COLUMNS = "id, name, code, sort_order, subject_id, chapter_id, description"
# v24：拼音两列跟着行一起读出来，读侧不再现算。
POINT_COLUMNS = "id, name, code, sort_order, subject_id, parent_id, initials, pinyin"
# v23：拼音两列跟着行一起读出来，读侧不再现算。
REGION_COLUMNS = "id, name, code, level, parent_id, sort_order, initials, pinyin"
SCHOOL_DICT_COLUMNS = (
    "id, name, short_name, code, region_id, "
    "initials, pinyin, short_initials, short_pinyin"
)
TEXTBOOK_COLUMNS = (
    "id, name, code, sort_order, publisher, subject_id, grade_id, version_id, volume_name"
)
VERSION_COLUMNS = "id, name, code, sort_order, publisher, subject_id"
CHAPTER_COLUMNS = "id, name, code, sort_order, textbook_id, parent_id"


def _where(clauses: list[str], params: list[Any]) -> str:
    return "" if not clauses else " WHERE " + " AND ".join(clauses)


def _exam_point(row: sqlite3.Row, counts: dict[int, int]) -> ExamPoint:
    exam_point_id = int(row["id"])
    return ExamPoint(
        id=exam_point_id,
        name=str(row["name"]),
        code=str(row["code"]),
        sort_order=int(row["sort_order"]),
        subject_id=int(row["subject_id"]),
        chapter_id=None if row["chapter_id"] is None else int(row["chapter_id"]),
        description=None if row["description"] is None else str(row["description"]),
        question_count=counts.get(exam_point_id, 0),
    )


def _point(row: sqlite3.Row, counts: dict[int, int]) -> KnowledgePoint:
    point_id = int(row["id"])
    return KnowledgePoint(
        id=point_id,
        name=str(row["name"]),
        code=str(row["code"]),
        sort_order=int(row["sort_order"]),
        subject_id=int(row["subject_id"]),
        parent_id=None if row["parent_id"] is None else int(row["parent_id"]),
        question_count=counts.get(point_id, 0),
        initials=None if row["initials"] is None else str(row["initials"]),
        pinyin=None if row["pinyin"] is None else str(row["pinyin"]),
    )


def count_exam_points(
    conn: sqlite3.Connection,
    *,
    subject_id: int | None = None,
    chapter_id: int | None = None,
    keyword: str | None = None,
) -> int:
    clauses: list[str] = []
    params: list[Any] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    if chapter_id is not None:
        clauses.append("chapter_id = ?")
        params.append(chapter_id)
    if keyword:
        clauses.append("name LIKE ?")
        params.append("%" + keyword + "%")
    sql = "SELECT COUNT(*) FROM dim_exam_points" + _where(clauses, params)
    return int(conn.execute(sql, params).fetchone()[0])


def list_exam_points(
    conn: sqlite3.Connection,
    *,
    subject_id: int | None = None,
    chapter_id: int | None = None,
    keyword: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[ExamPoint, ...]:
    clauses: list[str] = []
    params: list[Any] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    if chapter_id is not None:
        clauses.append("chapter_id = ?")
        params.append(chapter_id)
    if keyword:
        clauses.append("name LIKE ?")
        params.append("%" + keyword + "%")
    sql = (
        "SELECT " + EXAM_POINT_COLUMNS + " FROM dim_exam_points"
        + _where(clauses, params)
        + " ORDER BY subject_id, sort_order, id LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, params + [limit, offset]).fetchall()
    counts = exam_point_question_counts(conn, [int(row["id"]) for row in rows])
    return tuple(_exam_point(row, counts) for row in rows)


def get_exam_point(
    conn: sqlite3.Connection, exam_point_id: int
) -> ExamPoint | None:
    row = conn.execute(
        "SELECT " + EXAM_POINT_COLUMNS + " FROM dim_exam_points WHERE id = ?",
        (exam_point_id,),
    ).fetchone()
    if row is None:
        return None
    counts = exam_point_question_counts(conn, [exam_point_id])
    return _exam_point(row, counts)


def count_knowledge_points(
    conn: sqlite3.Connection,
    *,
    subject_id: int | None = None,
    parent_id: int | None = None,
    roots_only: bool = False,
    keyword: str | None = None,
) -> int:
    clauses, params = _point_filters(subject_id, parent_id, roots_only, keyword)
    sql = "SELECT COUNT(*) FROM dim_knowledge_points" + _where(clauses, params)
    return int(conn.execute(sql, params).fetchone()[0])


# 纯字母输入才去比拼音：中文 / 数字混着的查询照旧只比名字（与录题端 combo 同口径）。
_LETTERS = re.compile(r"^[a-z]+$")


def _point_filters(
    subject_id: int | None,
    parent_id: int | None,
    roots_only: bool,
    keyword: str | None,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    if roots_only:
        clauses.append("parent_id IS NULL")
    elif parent_id is not None:
        clauses.append("parent_id = ?")
        params.append(parent_id)
    needle = (keyword or "").strip()
    if needle:
        letters = needle.lower()
        if _LETTERS.match(letters):
            # v24：拼音两列与名字同权命中；中文名里不会有纯字母，多带两列不影响旧结果。
            clauses.append("(name LIKE ? OR initials LIKE ? OR pinyin LIKE ?)")
            params.extend(["%" + needle + "%", "%" + letters + "%", "%" + letters + "%"])
        else:
            clauses.append("name LIKE ?")
            params.append("%" + needle + "%")
    return clauses, params


def _point_order(keyword: str | None) -> tuple[str, list[Any]]:
    """命中档（精确 0 / 前缀 1 / 子串 2）在前，档内仍按大纲序。

    档位与学校 / 地区候选框一致：名字或拼音完全相等的排最前，打头的次之，
    只是中间碰上的排最后；没有关键字就退回纯大纲序。
    """
    needle = (keyword or "").strip()
    if not needle:
        return "subject_id, sort_order, id", []
    letters = needle.lower()
    if _LETTERS.match(letters):
        sql = (
            "CASE "
            "WHEN name = ? THEN 0 "
            "WHEN initials = ? OR pinyin = ? THEN 0 "
            "WHEN name LIKE ? OR initials LIKE ? OR pinyin LIKE ? THEN 1 "
            "ELSE 2 END, subject_id, sort_order, id"
        )
        params = [
            needle,
            letters,
            letters,
            needle + "%",
            letters + "%",
            letters + "%",
        ]
        return sql, params
    sql = (
        "CASE WHEN name = ? THEN 0 WHEN name LIKE ? THEN 1 ELSE 2 END, "
        "subject_id, sort_order, id"
    )
    return sql, [needle, needle + "%"]


def list_knowledge_points(
    conn: sqlite3.Connection,
    *,
    subject_id: int | None = None,
    parent_id: int | None = None,
    roots_only: bool = False,
    keyword: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> tuple[KnowledgePoint, ...]:
    clauses, params = _point_filters(subject_id, parent_id, roots_only, keyword)
    order, order_params = _point_order(keyword)
    sql = (
        "SELECT " + POINT_COLUMNS + " FROM dim_knowledge_points"
        + _where(clauses, params)
        + " ORDER BY " + order + " LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, params + order_params + [limit, offset]).fetchall()
    counts = point_question_counts(conn, [int(row["id"]) for row in rows])
    return tuple(_point(row, counts) for row in rows)


def get_knowledge_point(
    conn: sqlite3.Connection, point_id: int
) -> KnowledgePoint | None:
    row = conn.execute(
        "SELECT " + POINT_COLUMNS + " FROM dim_knowledge_points WHERE id = ?",
        (point_id,),
    ).fetchone()
    if row is None:
        return None
    counts = point_question_counts(conn, [point_id])
    return _point(row, counts)


def knowledge_tree(
    conn: sqlite3.Connection,
    *,
    subject_id: int,
) -> tuple[KnowledgeNode, ...]:
    clauses = ["subject_id = ?"]
    params: list[Any] = [subject_id]
    sql = (
        "SELECT " + POINT_COLUMNS + " FROM dim_knowledge_points WHERE "
        + " AND ".join(clauses)
        + " ORDER BY sort_order, id"
    )
    rows = conn.execute(sql, params).fetchall()
    counts = point_question_counts(conn, [int(row["id"]) for row in rows])
    children: dict[int | None, list[KnowledgePoint]] = {}
    for row in rows:
        point = _point(row, counts)
        children.setdefault(point.parent_id, []).append(point)

    def build(point: KnowledgePoint) -> KnowledgeNode:
        return KnowledgeNode(point, tuple(build(child) for child in children.get(point.id, ())))

    return tuple(build(root) for root in children.get(None, ()))


STAGE_ORDER = ("小学", "初中", "高中")


def grade_stages(conn: sqlite3.Connection) -> dict[int, str]:
    """年级 → 学段：单表读 dict_grades，教材册的学段由 grade_id 反查。"""
    return {
        int(row["id"]): str(row["stage"])
        for row in conn.execute("SELECT id, stage FROM dict_grades WHERE stage IS NOT NULL")
    }


def version_stages(conn: sqlite3.Connection) -> dict[int, tuple[str, ...]]:
    """版本 → 学段集合：由该版本下教材册的年级反推，分步查三张表后在应用层组装。"""
    grade_stage = grade_stages(conn)
    buckets: dict[int, list[str]] = {}
    for row in conn.execute(
        "SELECT version_id, grade_id FROM dim_textbooks WHERE version_id IS NOT NULL"
    ):
        stage = grade_stage.get(int(row["grade_id"])) if row["grade_id"] is not None else None
        if stage is None:
            continue
        filled = buckets.setdefault(int(row["version_id"]), [])
        if stage not in filled:
            filled.append(stage)
    return {
        version_id: tuple(sorted(stages, key=STAGE_ORDER.index))
        for version_id, stages in buckets.items()
    }


def list_textbook_versions(
    conn: sqlite3.Connection,
    *,
    subject_id: int | None = None,
    stage: str | None = None,
) -> tuple[TextbookVersion, ...]:
    """版本下拉框的唯一数据源：只出纯净版本名，绝不混入册次。

    ``stage`` 按教材册所属年级的学段收口：选高中时不把小学/初中版本混进来。
    """
    clauses: list[str] = []
    params: list[Any] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    sql = (
        "SELECT " + VERSION_COLUMNS + " FROM dim_textbook_versions"
        + _where(clauses, params)
        + " ORDER BY subject_id, sort_order, id"
    )
    stages_by_version = version_stages(conn)
    items: list[TextbookVersion] = []
    for row in conn.execute(sql, params):
        stages = stages_by_version.get(int(row["id"]), ())
        if stage and stage not in stages:
            continue
        items.append(
            TextbookVersion(
                id=int(row["id"]),
                name=str(row["name"]),
                code=str(row["code"]),
                sort_order=int(row["sort_order"]),
                publisher=None if row["publisher"] is None else str(row["publisher"]),
                subject_id=int(row["subject_id"]),
                stages=stages,
            )
        )
    return tuple(items)


def list_textbooks(
    conn: sqlite3.Connection,
    *,
    subject_id: int | None = None,
    grade_id: int | None = None,
    version_id: int | None = None,
    stage: str | None = None,
) -> tuple[Textbook, ...]:
    clauses: list[str] = []
    params: list[Any] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    if grade_id is not None:
        clauses.append("grade_id = ?")
        params.append(grade_id)
    if version_id is not None:
        clauses.append("version_id = ?")
        params.append(version_id)
    if stage is not None:
        # 学段收口：册次按 grade_id 反查年级学段，跨学段版本只出当前学段的册。
        grade_ids = [gid for gid, name in grade_stages(conn).items() if name == stage]
        if not grade_ids:
            return ()
        clauses.append("grade_id IN (" + ", ".join("?" * len(grade_ids)) + ")")
        params.extend(grade_ids)
    sql = (
        "SELECT " + TEXTBOOK_COLUMNS + " FROM dim_textbooks"
        + _where(clauses, params)
        + " ORDER BY subject_id, grade_id, sort_order, id"
    )
    return tuple(
        Textbook(
            id=int(row["id"]),
            name=str(row["name"]),
            code=str(row["code"]),
            sort_order=int(row["sort_order"]),
            publisher=None if row["publisher"] is None else str(row["publisher"]),
            subject_id=int(row["subject_id"]),
            grade_id=None if row["grade_id"] is None else int(row["grade_id"]),
            version_id=None if row["version_id"] is None else int(row["version_id"]),
            volume_name=None if row["volume_name"] is None else str(row["volume_name"]),
        )
        for row in conn.execute(sql, params)
    )


def list_modules(
    conn: sqlite3.Connection,
    *,
    subject_id: int | None = None,
    keyword: str | None = None,
) -> tuple[Module, ...]:
    """模块字典：v18 新增的平级维度，单表读，供录题端 module_code 下拉。"""
    clauses: list[str] = []
    params: list[Any] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    if keyword:
        clauses.append("(name LIKE ? OR code LIKE ?)")
        params.extend(["%" + keyword + "%", "%" + keyword + "%"])
    sql = (
        "SELECT id, code, name, sort_order, subject_id FROM dim_modules"
        + _where(clauses, params)
        + " ORDER BY subject_id, sort_order, id"
    )
    return tuple(
        Module(
            id=int(row["id"]),
            code=str(row["code"]),
            name=str(row["name"]),
            sort_order=int(row["sort_order"]),
            subject_id=int(row["subject_id"]),
        )
        for row in conn.execute(sql, params)
    )


def list_regions(
    conn: sqlite3.Connection,
    *,
    keyword: str | None = None,
    level: int | None = None,
) -> tuple[Region, ...]:
    """行政区划字典：省 / 市两级，做参考地区的模糊搜索。"""
    clauses: list[str] = []
    params: list[Any] = []
    if keyword:
        clauses.append("name LIKE ?")
        params.append("%" + keyword + "%")
    if level is not None:
        clauses.append("level = ?")
        params.append(level)
    sql = (
        "SELECT " + REGION_COLUMNS + " FROM dim_regions" + _where(clauses, params)
        + " ORDER BY sort_order, id"
    )
    return tuple(
        Region(
            id=int(row["id"]),
            name=str(row["name"]),
            code=str(row["code"]),
            level=int(row["level"]),
            parent_id=None if row["parent_id"] is None else int(row["parent_id"]),
            sort_order=int(row["sort_order"]),
            initials=None if row["initials"] is None else str(row["initials"]),
            pinyin=None if row["pinyin"] is None else str(row["pinyin"]),
        )
        for row in conn.execute(sql, params)
    )


def list_school_dict(conn: sqlite3.Connection) -> tuple[School, ...]:
    """学校字典（录题端预填用）：单表一把读完，拼音直接取库里的列。

    与字典控制台的 list_rows 刻意分开：控制台要分页、要按全局设置过滤，
    预填要的是「一所不漏 + 带拼音」，整份缓存着读，不分页。出厂 347 行，
    单表顺序读一次就够，少一次翻页循环也就少一次漏学校的可能。
    """
    return tuple(
        School(
            id=int(row["id"]),
            name=str(row["name"]),
            short_name=str(row["short_name"]),
            code=str(row["code"]),
            region=None,
            region_id=None if row["region_id"] is None else int(row["region_id"]),
            textbook_id=None,
            initials=None if row["initials"] is None else str(row["initials"]),
            pinyin=None if row["pinyin"] is None else str(row["pinyin"]),
            short_initials=(
                None if row["short_initials"] is None else str(row["short_initials"])
            ),
            short_pinyin=(
                None if row["short_pinyin"] is None else str(row["short_pinyin"])
            ),
        )
        for row in conn.execute(
            "SELECT " + SCHOOL_DICT_COLUMNS + " FROM dim_schools ORDER BY id"
        )
    )


def list_chapters(
    conn: sqlite3.Connection,
    textbook_id: int,
    *,
    parent_id: int | None = None,
    roots_only: bool = True,
) -> tuple[Chapter, ...]:
    clauses = ["textbook_id = ?"]
    params: list[Any] = [textbook_id]
    if roots_only:
        clauses.append("parent_id IS NULL")
    elif parent_id is not None:
        clauses.append("parent_id = ?")
        params.append(parent_id)
    sql = (
        "SELECT " + CHAPTER_COLUMNS + " FROM dim_textbook_chapters WHERE "
        + " AND ".join(clauses)
        + " ORDER BY sort_order, id"
    )
    return tuple(
        Chapter(
            id=int(row["id"]),
            name=str(row["name"]),
            code=str(row["code"]),
            sort_order=int(row["sort_order"]),
            textbook_id=int(row["textbook_id"]),
            parent_id=None if row["parent_id"] is None else int(row["parent_id"]),
        )
        for row in conn.execute(sql, params)
    )


__all__ = [
    "count_exam_points",
    "count_knowledge_points",
    "get_exam_point",
    "get_knowledge_point",
    "knowledge_tree",
    "list_chapters",
    "list_exam_points",
    "list_knowledge_points",
    "list_modules",
    "list_regions",
    "list_textbook_versions",
    "list_textbooks",
    "version_stages",
]
