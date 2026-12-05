"""引擎库 v19 → v20：新增知识点—模块桥表 knowledge_module_map。

v20 只加一张桥表（外加一条成员列索引），既不动已有列，也不搬任何业务值：
- 知识点从此可以挂到 dim_modules 上，一个知识点可挂多个模块，也可一个都不挂；
- 章节与模块不直接映射，二者关系由「章节 → 知识点 → 模块」派生，不建第三张映射表；
- 章节降级为可选：知识点不再必须挂在章节下（写入端自 v20 起接受无章节新建）。

迁移四律沿用 v19：先落文件备份、整段 SAVEPOINT 可回滚、版本号最后才写、重复调用是空操作。
回填不是迁移的一部分：backfill_v20.py 单独跑，只认能确定的章节 / 模块对应关系。
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

SAVEPOINT = "migrate_v20"
VERSION = 20
BACKUP_SUFFIX = ".pre-v20.bak"
TABLE = "knowledge_module_map"

# 与 bank/schema.sql 的 v20 定义逐字对齐：WITHOUT ROWID + 复合主键。
TABLE_DDL = """
CREATE TABLE IF NOT EXISTS knowledge_module_map (
    module_id          INTEGER NOT NULL
                       REFERENCES dim_modules(id) ON DELETE RESTRICT,
    knowledge_point_id INTEGER NOT NULL
                       REFERENCES dim_knowledge_points(id) ON DELETE RESTRICT,
    sort_order         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (module_id, knowledge_point_id)
) WITHOUT ROWID
"""

INDEXES = (
    (
        "ix_knowledge_module_map_knowledge_point",
        "CREATE INDEX IF NOT EXISTS ix_knowledge_module_map_knowledge_point "
        "ON knowledge_module_map (knowledge_point_id)",
    ),
)

EXPECTED_COLUMNS = {"module_id", "knowledge_point_id", "sort_order"}
PRIMARY_KEY = ["module_id", "knowledge_point_id"]

# 迁移不许改这两张表的行数：它们与 v20 无关，只用来做「一行没丢」的对比尺。
WATCH_TABLES = ("dim_knowledge_points", "chapter_knowledge_map")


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


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = _tables(conn)
    return {table: _count(conn, table) for table in WATCH_TABLES if table in tables}


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _backup(conn: sqlite3.Connection) -> Path | None:
    """进事务前落 <db>.pre-v20.bak；内存库跳过，已有备份不覆盖（幂等）。"""
    path = _database_file(conn)
    if path is None or not path.is_file():
        return None
    target = path.with_name(path.name + BACKUP_SUFFIX)
    if target.exists():
        return target
    try:
        # 显式 close：连接上下文管理器只提交不关闭，漏关会占住备份文件句柄。
        destination = sqlite3.connect(target)
        try:
            conn.backup(destination)
        finally:
            destination.close()
    except (sqlite3.Error, OSError):
        shutil.copy2(path, target)
    return target


def _validate(conn: sqlite3.Connection, before: dict[str, int]) -> None:
    if TABLE not in _tables(conn):
        raise RuntimeError("v20 迁移后缺 " + TABLE + " 表")
    missing = EXPECTED_COLUMNS - _columns(conn, TABLE)
    if missing:
        raise RuntimeError(f"{TABLE} 缺列：{'、'.join(sorted(missing))}")
    key = [str(row[1]) for row in conn.execute(f"PRAGMA table_info({TABLE})") if row[5]]
    if key != PRIMARY_KEY:
        raise RuntimeError(f"{TABLE} 主键口径不符：{key}")
    after = _counts(conn)
    for table, count in before.items():
        if after.get(table) != count:
            raise RuntimeError(
                f"v20 迁移改变了 {table} 行数：{count} → {after.get(table)}"
            )
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v20 迁移后 foreign_key_check 异常：{violations[:5]}")


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v19 库升到 v20；重复调用是空操作。返回是否发生了结构变更。"""
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version < VERSION and not conn.in_transaction:
        _backup(conn)
    was_in_transaction = conn.in_transaction
    conn.execute("SAVEPOINT " + SAVEPOINT)
    changed = False
    try:
        before = _counts(conn)
        if TABLE not in _tables(conn):
            conn.execute(TABLE_DDL)
            changed = True
        indexes = _indexes(conn)
        for name, ddl in INDEXES:
            if name not in indexes:
                conn.execute(ddl)
                changed = True
        _validate(conn, before)
        if version < VERSION:
            conn.execute(f"PRAGMA user_version = {VERSION}")
            changed = True
        conn.execute("RELEASE " + SAVEPOINT)
        if not was_in_transaction:
            conn.commit()
        return changed
    except BaseException:
        conn.execute("ROLLBACK TO " + SAVEPOINT)
        conn.execute("RELEASE " + SAVEPOINT)
        raise


__all__ = ["upgrade"]
