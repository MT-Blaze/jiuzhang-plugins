"""拼音落库：把区划、学校与知识点的 initials / pinyin 写进它们自己的行上。

口径与 ``pinyin.pinyin_pair`` 逐字一致（一个词一个首字母串、一个全拼串，小写无声调），
这一层只决定「什么时候算、写到哪几列」，不另写一套算法：

- ``fill_regions`` / ``fill_schools`` / ``fill_knowledge_points``：只补空列
  （``WHERE pinyin IS NULL`` 之类），建库收尾与 v23 / v24 迁移都调它，二次执行 0 行；
- ``refresh_row``：字典控制台新增 / 改名、``upsert_school`` 建校、``add_point`` 建点
  之后立刻重算，改名后拼音绝不留在旧值上；
- 读侧零计算：``dict_pinyin`` 只读这几列，只有旧行是 NULL 时才回退现算并记 warning。

区划是静态种子（3214 行，建库 / 迁移各算一次就够）；学校天天新增（347 行起），
每建一所算一次；知识点（建点 / 改名时算）与学校同理，代价是一次字符串转换，
不是一次全表扫描。
"""

from __future__ import annotations

import sqlite3

from .pinyin import pinyin_pair

# 两张表的拼音列：顺序与 SQL 的 SET / INSERT 列表一一对应，别改顺序。
REGION_COLUMNS: tuple[str, ...] = ("initials", "pinyin")
SCHOOL_COLUMNS: tuple[str, ...] = (
    "initials",
    "pinyin",
    "short_initials",
    "short_pinyin",
)
# v24：知识点只有一列名字，与区划同一套两列。
KNOWLEDGE_COLUMNS: tuple[str, ...] = ("initials", "pinyin")
# 空列判定：两列里任意一列为空都算没回填完（迁移中途失败也不留半行）。
REGION_MISSING = "initials IS NULL OR pinyin IS NULL"
SCHOOL_MISSING = (
    "initials IS NULL OR pinyin IS NULL "
    "OR short_initials IS NULL OR short_pinyin IS NULL"
)
KNOWLEDGE_MISSING = "initials IS NULL OR pinyin IS NULL"


def region_values(name: object) -> tuple[str, str]:
    """区划名 → （首字母, 全拼）。"""
    return pinyin_pair(name)


def knowledge_values(name: object) -> tuple[str, str]:
    """知识点名 → （首字母, 全拼）。"""
    return pinyin_pair(name)


def school_values(name: object, short_name: object) -> tuple[str, str, str, str]:
    """学校全称 + 简称 → （首字母, 全拼, 简称首字母, 简称全拼）。"""
    initials, full = pinyin_pair(name)
    short_initials, short_full = pinyin_pair(short_name)
    return initials, full, short_initials, short_full


def fill_regions(conn: sqlite3.Connection) -> int:
    """给 dim_regions 里拼音还空着的行补上；回填了多少行。"""
    rows = [
        tuple(row)
        for row in conn.execute(
            "SELECT id, name FROM dim_regions WHERE " + REGION_MISSING + " ORDER BY id"
        ).fetchall()
    ]
    if not rows:
        return 0
    updates = [(*region_values(row[1]), int(row[0])) for row in rows]
    conn.executemany(
        "UPDATE dim_regions SET initials = ?, pinyin = ? WHERE id = ?", updates
    )
    return len(updates)


def fill_schools(conn: sqlite3.Connection) -> int:
    """给 dim_schools 里拼音还空着的行补上（全称一份、简称一份）；回填了多少行。"""
    rows = [
        tuple(row)
        for row in conn.execute(
            "SELECT id, name, short_name FROM dim_schools WHERE "
            + SCHOOL_MISSING
            + " ORDER BY id"
        ).fetchall()
    ]
    if not rows:
        return 0
    updates = [(*school_values(row[1], row[2]), int(row[0])) for row in rows]
    conn.executemany(
        "UPDATE dim_schools SET initials = ?, pinyin = ?, "
        "short_initials = ?, short_pinyin = ? WHERE id = ?",
        updates,
    )
    return len(updates)


def fill_knowledge_points(conn: sqlite3.Connection) -> int:
    """给 dim_knowledge_points 里拼音还空着的行补上；回填了多少行。"""
    rows = [
        tuple(row)
        for row in conn.execute(
            "SELECT id, name FROM dim_knowledge_points WHERE "
            + KNOWLEDGE_MISSING
            + " ORDER BY id"
        ).fetchall()
    ]
    if not rows:
        return 0
    updates = [(*knowledge_values(row[1]), int(row[0])) for row in rows]
    conn.executemany(
        "UPDATE dim_knowledge_points SET initials = ?, pinyin = ? WHERE id = ?",
        updates,
    )
    return len(updates)


def refresh_region(conn: sqlite3.Connection, region_id: int) -> None:
    """按库里当前的区划名重算并写回两列；行不存在就什么也不做。"""
    row = conn.execute(
        "SELECT name FROM dim_regions WHERE id = ?", (int(region_id),)
    ).fetchone()
    if row is None:
        return
    conn.execute(
        "UPDATE dim_regions SET initials = ?, pinyin = ? WHERE id = ?",
        (*region_values(row[0]), int(region_id)),
    )


def refresh_school(conn: sqlite3.Connection, school_id: int) -> None:
    """按库里当前的全称与简称重算并写回四列；改名 / 改简称后必须调它。"""
    row = conn.execute(
        "SELECT name, short_name FROM dim_schools WHERE id = ?", (int(school_id),)
    ).fetchone()
    if row is None:
        return
    conn.execute(
        "UPDATE dim_schools SET initials = ?, pinyin = ?, "
        "short_initials = ?, short_pinyin = ? WHERE id = ?",
        (*school_values(row[0], row[1]), int(school_id)),
    )


def refresh_knowledge_point(conn: sqlite3.Connection, point_id: int) -> None:
    """按库里当前的知识点名重算并写回两列；改名后必须调它。"""
    row = conn.execute(
        "SELECT name FROM dim_knowledge_points WHERE id = ?", (int(point_id),)
    ).fetchone()
    if row is None:
        return
    conn.execute(
        "UPDATE dim_knowledge_points SET initials = ?, pinyin = ? WHERE id = ?",
        (*knowledge_values(row[0]), int(point_id)),
    )


# 表名 → 刷新函数：控制台 CRUD 是一套通用代码，这里只认这三张表，其余表直接跳过
# （不查库、不增开销）。
_REFRESH = {
    "dim_regions": refresh_region,
    "dim_schools": refresh_school,
    "dim_knowledge_points": refresh_knowledge_point,
}


def refresh_row(conn: sqlite3.Connection, table: str, row_id: int) -> None:
    """写入后挂钩：这两张表按主键重算拼音，其它表是不动声色的空操作。"""
    handler = _REFRESH.get(table)
    if handler is not None:
        handler(conn, int(row_id))


__all__ = [
    "KNOWLEDGE_COLUMNS",
    "REGION_COLUMNS",
    "SCHOOL_COLUMNS",
    "fill_knowledge_points",
    "fill_regions",
    "fill_schools",
    "knowledge_values",
    "refresh_knowledge_point",
    "refresh_region",
    "refresh_row",
    "refresh_school",
    "region_values",
    "school_values",
]
