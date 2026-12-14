"""章节树 / 模块树 → 知识点联动 DAO（v26 起考点链路已下线）。

铁律对照：
- 每条 SQL 只碰一张表；桥表查关联、维度表查本体，跨表拼装在 Python 层完成；
- 表名 / 列名全部来自下方白名单常量，值一律 ``?`` 占位，不用 f-string 拼 SQL。

sort_order 口径（v9 起）：
- chapter_knowledge_map.sort_order：章节内知识点顺序，按 chapter_id 分组，0..n-1；
- knowledge_module_map.sort_order：模块内知识点顺序，按 module_id 分组，0..n-1（v20 起）；
- 拖拽排序提交完整成员清单，集合不一致即拒绝，防止误丢关联。
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from . import dao_base, dao_dimensions, pinyin_store
from .dao_console import ConflictError, ConsoleLookupError
from .models import (
    ChapterNode,
    LinkedKnowledgePoint,
    TextbookTree,
)

# 联动键 → (桥表, 分组列, 成员列)：白名单常量，排序 API 只认这两个键。
LINK_MAPS: dict[str, tuple[str, str, str]] = {
    "chapter_points": ("chapter_knowledge_map", "chapter_id", "knowledge_point_id"),
    "module_points": ("knowledge_module_map", "module_id", "knowledge_point_id"),
}


def _map_spec(map_key: str) -> tuple[str, str, str]:
    spec = LINK_MAPS.get(map_key)
    if spec is None:
        raise ConsoleLookupError("未知的联动表：" + str(map_key))
    return spec


def _require(conn: sqlite3.Connection, table: str, row_id: int) -> None:
    row = conn.execute("SELECT 1 FROM " + table + " WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        raise ConsoleLookupError("行不存在：" + table + "#" + str(row_id))


def chapter_tree(conn: sqlite3.Connection, textbook_id: int) -> tuple[ChapterNode, ...]:
    """整本教材的章节一次单表读出，父子层级在 Python 层组装。"""
    _require(conn, "dim_textbooks", textbook_id)
    chapters = dao_dimensions.list_chapters(conn, textbook_id, roots_only=False)
    children: dict[int | None, list[Any]] = {}
    for chapter in chapters:
        children.setdefault(chapter.parent_id, []).append(chapter)

    def build(chapter: Any) -> ChapterNode:
        return ChapterNode(chapter, tuple(build(child) for child in children.get(chapter.id, ())))

    return tuple(build(root) for root in children.get(None, ()))


def version_tree(
    conn: sqlite3.Connection,
    version_id: int,
    *,
    stage: str | None = None,
    subject_id: int | None = None,
) -> tuple[TextbookTree, ...]:
    """版本 → 册次 → 章 → 节：每册单表读章节，层级在 Python 层组装。

    ``stage`` / ``subject_id`` 收口跨学段版本（如人教A版）：只出当前学段、学科的册次。
    """
    _require(conn, "dim_textbook_versions", version_id)
    books = dao_dimensions.list_textbooks(
        conn, version_id=version_id, stage=stage, subject_id=subject_id
    )
    return tuple(
        TextbookTree(textbook=book, chapters=chapter_tree(conn, book.id))
        for book in books
    )


def _linked_points(
    conn: sqlite3.Connection,
    map_key: str,
    group_id: int,
) -> tuple[LinkedKnowledgePoint, ...]:
    table, group_col, member_col = _map_spec(map_key)
    clauses = [group_col + " = ?"]
    params: list[Any] = [group_id]
    rows = conn.execute(
        "SELECT " + member_col + ", sort_order FROM " + table
        + " WHERE " + " AND ".join(clauses)
        + " ORDER BY sort_order, " + member_col,
        params,
    ).fetchall()
    points = dao_base.load_knowledge_points(conn, [int(row[0]) for row in rows])
    out: list[LinkedKnowledgePoint] = []
    for row in rows:
        point = points.get(int(row[0]))
        if point is None:
            continue
        out.append(LinkedKnowledgePoint(
            id=point.id, name=point.name, code=point.code,
            subject_id=point.subject_id, parent_id=point.parent_id,
            sort_order=int(row[1]),
        ))
    return tuple(out)


def chapter_points(conn: sqlite3.Connection, chapter_id: int) -> tuple[LinkedKnowledgePoint, ...]:
    _require(conn, "dim_textbook_chapters", chapter_id)
    return _linked_points(conn, "chapter_points", chapter_id)


def _order_members(
    conn: sqlite3.Connection, map_key: str, group_id: int
) -> list[tuple[int, int]]:
    """排序分组的现有成员（成员 id, sort_order）。"""
    table, group_col, member_col = _map_spec(map_key)
    clauses = [group_col + " = ?"]
    params: list[Any] = [group_id]
    rows = conn.execute(
        "SELECT " + member_col + ", sort_order FROM " + table
        + " WHERE " + " AND ".join(clauses)
        + " ORDER BY sort_order, " + member_col,
        params,
    ).fetchall()
    return [(int(row[0]), int(row[1])) for row in rows]


def reorder(
    conn: sqlite3.Connection,
    map_key: str,
    group_id: int,
    member_ids: list[int],
) -> None:
    """拖拽排序落库：提交的清单必须与现有成员完全一致（不多不少不重）。"""
    _map_spec(map_key)
    if not isinstance(member_ids, list) or any(
        not isinstance(value, int) or isinstance(value, bool) for value in member_ids
    ):
        raise ValueError("排序清单必须是整数 id 数组")
    members = _order_members(conn, map_key, group_id)
    existing = {member for member, _ in members}
    if len(member_ids) != len(existing) or set(member_ids) != existing:
        raise ValueError("排序清单与现有条目不一致：请先刷新再拖拽")
    table, group_col, member_col = _map_spec(map_key)
    try:
        conn.executemany(
            "UPDATE " + table + " SET sort_order = ? WHERE "
            + group_col + " = ? AND " + member_col + " = ?",
            [(order, group_id, member)
             for order, member in enumerate(member_ids)],
        )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise


def _clean_sort_order(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("排序号必须是 0 或正整数")
    return value


def _next_point_order(conn: sqlite3.Connection, subject_id: int) -> int:
    """同科顶层知识点的下一个序号：平铺建点一律取同级最大值 + 1。"""
    return int(conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM dim_knowledge_points "
        "WHERE subject_id = ? AND parent_id IS NULL",
        (subject_id,),
    ).fetchone()[0])


def _next_bridge_order(
    conn: sqlite3.Connection, table: str, group_col: str, group_id: int
) -> int:
    """桥表分组内的下一个展示序号：表名 / 列名只来自内部白名单调用方。"""
    return int(conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM " + table
        + " WHERE " + group_col + " = ?",
        (group_id,),
    ).fetchone()[0])


def _subject_of_chapter(conn: sqlite3.Connection, chapter_id: int) -> int:
    chapter = conn.execute(
        "SELECT textbook_id FROM dim_textbook_chapters WHERE id = ?", (chapter_id,)
    ).fetchone()
    book = conn.execute(
        "SELECT subject_id FROM dim_textbooks WHERE id = ?", (int(chapter[0]),)
    ).fetchone()
    if book is None:
        raise ConsoleLookupError("章节所属册次不存在：" + str(chapter[0]))
    return int(book[0])


def _new_point_code(code: str | None) -> str:
    clean = str(code or "").strip()
    return clean or ("kp_u" + uuid.uuid4().hex[:12])


def _insert_point(
    conn: sqlite3.Connection, name: str, code: str, subject_id: int, sort_order: int
) -> int:
    """知识点本体落库：编码已签发、学科已确定；v20 起 parent 一律留空（平铺建点）。"""
    cursor = conn.execute(
        "INSERT INTO dim_knowledge_points "
        "(name, code, sort_order, subject_id, parent_id) VALUES (?, ?, ?, ?, NULL)",
        (name, code, sort_order, subject_id),
    )
    point_id = int(cursor.lastrowid)
    # v24：建点就把拼音算好写进这一行；同一条事务里落库，回滚一起回滚。
    pinyin_store.refresh_row(conn, "dim_knowledge_points", point_id)
    return point_id


def add_point(
    conn: sqlite3.Connection,
    chapter_id: int | None,
    name: str,
    code: str | None = None,
    sort_order: int | None = None,
    *,
    subject_id: int | None = None,
) -> LinkedKnowledgePoint:
    """新建知识点：挂章节时学科从章节所属册次继承，不挂章节时必须显式给学科。

    v20 起章节降级为可选——知识点可以直接建在模块下（add_point_to_module），
    也可以先建一条与章节无关的知识点，之后再挂模块。
    """
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("知识点名称不能为空")
    if chapter_id is None:
        if subject_id is None:
            raise ValueError("不指定章节时必须指定学科")
        _require(conn, "dict_subjects", subject_id)
        owner_subject = int(subject_id)
    else:
        _require(conn, "dim_textbook_chapters", chapter_id)
        owner_subject = _subject_of_chapter(conn, chapter_id)
    clean_code = _new_point_code(code)
    if sort_order is None:
        point_order = _next_point_order(conn, owner_subject)
        bridge_order = (
            None if chapter_id is None
            else _next_bridge_order(conn, "chapter_knowledge_map", "chapter_id", chapter_id)
        )
    else:
        point_order = bridge_order = _clean_sort_order(sort_order)
    try:
        point_id = _insert_point(conn, clean, clean_code, owner_subject, point_order)
        if chapter_id is not None:
            conn.execute(
                "INSERT INTO chapter_knowledge_map "
                "(chapter_id, knowledge_point_id, sort_order) VALUES (?, ?, ?)",
                (chapter_id, point_id, bridge_order),
            )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ConflictError("知识点名称同学科内已存在，或编码重复（" + str(exc) + "）") from exc
    except sqlite3.Error:
        conn.rollback()
        raise
    return LinkedKnowledgePoint(
        id=point_id, name=clean, code=clean_code, subject_id=owner_subject,
        parent_id=None,
        sort_order=point_order if chapter_id is None else int(bridge_order),
    )



__all__ = [
    "LINK_MAPS",
    "add_point",
    "chapter_points",
    "chapter_tree",
    "reorder",
    "version_tree",
]