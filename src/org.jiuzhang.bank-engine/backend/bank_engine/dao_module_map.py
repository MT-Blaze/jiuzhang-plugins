"""知识点—模块桥表 DAO（v20）：模块树、模块内排序与录题端「自动带出模块」共用这一份。

铁律对照：每条 SQL 只碰一张表；桥表、模块本体、知识点本体分三步读，
跨表拼装全部留在本层；表名 / 列名来自白名单常量，值一律 ``?`` 占位。
知识点建点那套小工具（编码签发 / 序号续排 / 本体落库）在 ``dao_linkage``，这里直接复用，
免得两处各写一份「下一个序号」的口径。
"""

from __future__ import annotations

import sqlite3

from . import dao_base
from .dao_console import ConflictError
from .dao_linkage import (
    _clean_sort_order,
    _insert_point,
    _linked_points,
    _new_point_code,
    _next_bridge_order,
    _next_point_order,
    _require,
)
from .models import LinkedKnowledgePoint, Module

BRIDGE_TABLE = "knowledge_module_map"


def module_points(conn: sqlite3.Connection, module_id: int) -> tuple[LinkedKnowledgePoint, ...]:
    """模块下挂的知识点：走 v20 桥表，顺序认模块内的 sort_order。"""
    _require(conn, "dim_modules", module_id)
    return _linked_points(conn, "module_points", module_id)


def module_point_counts(
    conn: sqlite3.Connection, *, subject_id: int | None = None
) -> dict[int, int]:
    """每个模块挂了多少个知识点：先单表取模块 id，再单表按模块分组计数。"""
    sql = "SELECT id FROM dim_modules"
    params: list[int] = []
    if subject_id is not None:
        sql += " WHERE subject_id = ?"
        params.append(int(subject_id))
    ids = [int(row[0]) for row in conn.execute(sql, params)]
    counts: dict[int, int] = {}
    for part in dao_base.chunks(ids):
        clause, chunk_params = dao_base.in_sql("module_id", part)
        for row in conn.execute(
            "SELECT module_id, COUNT(*) FROM " + BRIDGE_TABLE + " WHERE " + clause
            + " GROUP BY module_id",
            chunk_params,
        ):
            counts[int(row[0])] = int(row[1])
    return counts


def point_modules_map(
    conn: sqlite3.Connection, point_ids: list[int]
) -> dict[int, tuple[Module, ...]]:
    """一批知识点各挂哪些模块：先单表取桥表行，再单表取模块本体，应用层组装。"""
    wanted = [int(value) for value in dict.fromkeys(point_ids)]
    if not wanted:
        return {}
    links: dict[int, list[int]] = {point_id: [] for point_id in wanted}
    for part in dao_base.chunks(wanted):
        clause, params = dao_base.in_sql("knowledge_point_id", part)
        for row in conn.execute(
            "SELECT knowledge_point_id, module_id FROM " + BRIDGE_TABLE + " WHERE "
            + clause + " ORDER BY sort_order, module_id",
            params,
        ):
            links[int(row[0])].append(int(row[1]))
    module_ids = list(dict.fromkeys(
        module_id for ids in links.values() for module_id in ids
    ))
    rows = dao_base.load_rows_by_ids(
        conn,
        "SELECT id, code, name, sort_order, subject_id FROM dim_modules",
        module_ids,
    )
    modules = {
        int(row["id"]): Module(
            id=int(row["id"]),
            code=str(row["code"]),
            name=str(row["name"]),
            sort_order=int(row["sort_order"]),
            subject_id=int(row["subject_id"]),
        )
        for row in rows.values()
    }
    out: dict[int, tuple[Module, ...]] = {}
    for point_id, ids in links.items():
        out[point_id] = tuple(
            modules[module_id] for module_id in ids if module_id in modules
        )
    return out


def point_modules(conn: sqlite3.Connection, point_id: int) -> tuple[Module, ...]:
    """一个知识点挂在哪些模块下：一个点可挂多个模块，也可一个都不挂。"""
    _require(conn, "dim_knowledge_points", point_id)
    return point_modules_map(conn, [point_id]).get(point_id, ())


def derived_module_id(
    conn: sqlite3.Connection, point_ids: list[int]
) -> int | None:
    """知识点能不能唯一带出一个模块：每个点都有模块，且交集恰好一个才返回。"""
    unique = [int(value) for value in dict.fromkeys(point_ids)]
    if not unique:
        return None
    common: set[int] | None = None
    for part in dao_base.chunks(unique):
        clause, params = dao_base.in_sql("knowledge_point_id", part)
        seen: dict[int, set[int]] = {point: set() for point in part}
        for row in conn.execute(
            "SELECT knowledge_point_id, module_id FROM " + BRIDGE_TABLE + " WHERE " + clause,
            params,
        ):
            seen[int(row[0])].add(int(row[1]))
        if any(not modules for modules in seen.values()):
            return None
        for modules in seen.values():
            common = set(modules) if common is None else common & modules
            if not common:
                return None
    return next(iter(common)) if common is not None and len(common) == 1 else None


def add_point_to_module(
    conn: sqlite3.Connection,
    module_id: int,
    name: str,
    code: str | None = None,
    sort_order: int | None = None,
) -> LinkedKnowledgePoint:
    """在模块下新建知识点并挂桥表：学科继承模块，章节可留空（v20 起章节可选）。"""
    _require(conn, "dim_modules", module_id)
    module = conn.execute(
        "SELECT subject_id FROM dim_modules WHERE id = ?", (module_id,)
    ).fetchone()
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("知识点名称不能为空")
    subject_id = int(module[0])
    clean_code = _new_point_code(code)
    if sort_order is None:
        point_order = _next_point_order(conn, subject_id)
        bridge_order = _next_bridge_order(conn, BRIDGE_TABLE, "module_id", module_id)
    else:
        point_order = bridge_order = _clean_sort_order(sort_order)
    try:
        point_id = _insert_point(conn, clean, clean_code, subject_id, point_order)
        conn.execute(
            "INSERT INTO " + BRIDGE_TABLE
            + " (module_id, knowledge_point_id, sort_order) VALUES (?, ?, ?)",
            (module_id, point_id, bridge_order),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ConflictError("知识点名称同学科内已存在，或编码重复（" + str(exc) + "）") from exc
    except sqlite3.Error:
        conn.rollback()
        raise
    return LinkedKnowledgePoint(
        id=point_id, name=clean, code=clean_code, subject_id=subject_id,
        parent_id=None, sort_order=bridge_order,
    )


__all__ = [
    "add_point_to_module",
    "derived_module_id",
    "module_point_counts",
    "module_points",
    "point_modules",
    "point_modules_map",
]
