"""引擎库 v15 → v16：把「考向」相关表名与列名统一为「考点」。

只改标识符，不改任何业务值：
- ``dim_exam_directions`` → ``dim_exam_points``；
- ``knowledge_exam_map.exam_direction_id`` → ``exam_point_id``；
- ``question_exam_map.exam_direction_id`` → ``exam_point_id``；
- 四个索引同步换成新名字。

迁移三律：幂等（表/列/索引存在就跳过）、整段可回滚（SAVEPOINT）、版本最后才写。
"""

from __future__ import annotations

import sqlite3

TABLE_OLD = "dim_exam_directions"
TABLE_NEW = "dim_exam_points"

COLUMN_RENAMES = (
    ("knowledge_exam_map", "exam_direction_id", "exam_point_id"),
    ("question_exam_map", "exam_direction_id", "exam_point_id"),
)

INDEX_RENAMES = (
    (
        "ix_dim_exam_directions_subject",
        "ix_dim_exam_points_subject",
        "CREATE INDEX IF NOT EXISTS ix_dim_exam_points_subject "
        "ON dim_exam_points (subject_id)",
    ),
    (
        "ix_dim_exam_directions_chapter",
        "ix_dim_exam_points_chapter",
        "CREATE INDEX IF NOT EXISTS ix_dim_exam_points_chapter "
        "ON dim_exam_points (chapter_id)",
    ),
    (
        "ix_knowledge_exam_map_exam_direction",
        "ix_knowledge_exam_map_exam_point",
        "CREATE INDEX IF NOT EXISTS ix_knowledge_exam_map_exam_point "
        "ON knowledge_exam_map (exam_point_id)",
    ),
    (
        "ix_question_exam_map_exam_direction",
        "ix_question_exam_map_exam_point",
        "CREATE INDEX IF NOT EXISTS ix_question_exam_map_exam_point "
        "ON question_exam_map (exam_point_id)",
    ),
)


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _indexes(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    }


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v15 库升到 v16；重复调用是空操作。返回是否发生了结构变更。"""
    was_in_transaction = conn.in_transaction
    conn.execute("SAVEPOINT migrate_v16")
    changed = False
    try:
        tables = _tables(conn)
        if TABLE_OLD in tables and TABLE_NEW not in tables:
            conn.execute(f"ALTER TABLE {TABLE_OLD} RENAME TO {TABLE_NEW}")
            changed = True

        for table, old_column, new_column in COLUMN_RENAMES:
            if table not in _tables(conn):
                continue
            columns = _columns(conn, table)
            if old_column in columns and new_column not in columns:
                conn.execute(
                    f"ALTER TABLE {table} RENAME COLUMN {old_column} TO {new_column}"
                )
                changed = True

        indexes = _indexes(conn)
        for old_name, _new_name, ddl in INDEX_RENAMES:
            if old_name in indexes:
                conn.execute(f"DROP INDEX IF EXISTS {old_name}")
                conn.execute(ddl)
                changed = True
            else:
                conn.execute(ddl)

        conn.execute("PRAGMA user_version = 16")
        conn.execute("RELEASE migrate_v16")
        if not was_in_transaction:
            conn.commit()
        return changed
    except BaseException:
        conn.execute("ROLLBACK TO migrate_v16")
        conn.execute("RELEASE migrate_v16")
        raise


__all__ = ["upgrade"]
