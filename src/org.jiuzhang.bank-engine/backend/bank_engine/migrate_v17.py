"""引擎库 v16 → v17：新增考点树表 ``exam_focus_nodes``。

同步 / 一轮 / 二轮三棵考点树共用一张表，用 ``tree`` 列区分归属，
``parent_id`` 自引用合树；所有节点都落在关系行里，不塞 JSON 文本。

迁移三律：幂等（表/索引存在就跳过）、整段可回滚（SAVEPOINT）、版本最后才写。
"""

from __future__ import annotations

import sqlite3

TABLE = "exam_focus_nodes"

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS exam_focus_nodes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tree       TEXT NOT NULL
               CHECK (tree IN ('sync', 'round1', 'round2')),
    parent_id  INTEGER REFERENCES exam_focus_nodes(id) ON DELETE CASCADE,
    name       TEXT NOT NULL
               CHECK (length(trim(name)) BETWEEN 1 AND 120),
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
)
"""

INDEXES = (
    (
        "ix_exam_focus_nodes_tree_parent",
        "CREATE INDEX IF NOT EXISTS ix_exam_focus_nodes_tree_parent "
        "ON exam_focus_nodes (tree, parent_id, sort_order, id)",
    ),
    (
        "ux_exam_focus_nodes_tree_sibling_name",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_exam_focus_nodes_tree_sibling_name "
        "ON exam_focus_nodes (tree, coalesce(parent_id, 0), name)",
    ),
)

EXPECTED_COLUMNS = {
    "id", "tree", "parent_id", "name", "sort_order", "created_at", "updated_at",
}


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _indexes(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    }


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v16 库升到 v17；重复调用是空操作。返回是否发生了结构变更。"""
    was_in_transaction = conn.in_transaction
    conn.execute("SAVEPOINT migrate_v17")
    changed = False
    try:
        if TABLE not in _tables(conn):
            conn.execute(TABLE_DDL)
            changed = True
        else:
            missing = EXPECTED_COLUMNS - _columns(conn, TABLE)
            if missing:
                raise RuntimeError(
                    f"{TABLE} 已存在但缺列：{'、'.join(sorted(missing))}"
                )
        indexes = _indexes(conn)
        for name, ddl in INDEXES:
            if name not in indexes:
                conn.execute(ddl)
                changed = True
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version < 17:
            conn.execute("PRAGMA user_version = 17")
            changed = True
        conn.execute("RELEASE migrate_v17")
        if not was_in_transaction:
            conn.commit()
        return changed
    except BaseException:
        conn.execute("ROLLBACK TO migrate_v17")
        conn.execute("RELEASE migrate_v17")
        raise


__all__ = ["upgrade"]
