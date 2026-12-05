"""引擎库 v18 → v19：删掉 exams.volume_code（册次）。

v19 只动 exams 这一列：卷不再记录册次。优先 ``ALTER TABLE exams DROP COLUMN``
（SQLite ≥ 3.35）；运行环境的 SQLite 太老时退化为「建新表 → 拷数据 → 换名」的整表重建，
两条路都不丢行、不丢卷的其它字段。

迁移四律沿用 v18：先落文件备份、整段 SAVEPOINT 可回滚、版本号最后才写、重复调用是空操作。
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

SAVEPOINT = "migrate_v19"
VERSION = 19
BACKUP_SUFFIX = ".pre-v19.bak"
TEMP_TABLE = "v19_exams"
COLUMN = "volume_code"
MIN_ALTER_DROP_VERSION = (3, 35, 0)

# 与 bank/schema.sql 的 v19 定义对齐：v18 的 exams 去掉 volume_code。
EXAMS_DDL = """
CREATE TABLE exams (
    id            INTEGER PRIMARY KEY,
    name          TEXT,
    year          INTEGER NOT NULL CHECK (year BETWEEN 1900 AND 2100),
    region_id     INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    exam_org_id   INTEGER REFERENCES dict_exam_orgs(id) ON DELETE RESTRICT,
    exam_level_id INTEGER REFERENCES dict_exam_levels(id) ON DELETE RESTRICT,
    month         INTEGER CHECK (month IS NULL OR month BETWEEN 1 AND 12),
    exam_type_id  INTEGER NOT NULL REFERENCES dict_exam_types(id) ON DELETE RESTRICT,
    mock_round    INTEGER CHECK (mock_round IS NULL OR mock_round BETWEEN 1 AND 10),
    grade_id      INTEGER NOT NULL REFERENCES dict_grades(id) ON DELETE RESTRICT,
    semester      TEXT CHECK (semester IS NULL OR semester IN ('上学期', '下学期')),
    subject_id    INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    file_sha256   TEXT,
    file_name     TEXT,
    file_size     INTEGER,
    imported_at   TEXT
)
"""

COPY_COLUMNS: tuple[str, ...] = (
    "id", "name", "year", "region_id", "exam_org_id", "exam_level_id", "month",
    "exam_type_id", "mock_round", "grade_id", "semester", "subject_id",
    "file_sha256", "file_name", "file_size", "imported_at",
)


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _backup(conn: sqlite3.Connection) -> Path | None:
    """进事务前落 <db>.pre-v19.bak；内存库跳过，已有备份不覆盖（幂等）。"""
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


def _disable_foreign_keys(conn: sqlite3.Connection) -> bool:
    """重建父表需要关外键；事务中 PRAGMA 无效，此时返回 False。"""
    if conn.in_transaction:
        return False
    enabled = int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
    if not enabled:
        return False
    conn.execute("PRAGMA foreign_keys = OFF")
    return True


def _supports_alter_drop() -> bool:
    return tuple(sqlite3.sqlite_version_info) >= MIN_ALTER_DROP_VERSION


def _rebuild_exams(conn: sqlite3.Connection) -> None:
    """整表重建兜底：建新表 → 拷数据 → 校验行数 → 换名。"""
    before = _count(conn, "exams")
    foreign_keys = int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
    if foreign_keys and any(
        _count(conn, table)
        for table in ("exam_school_map", "stem_exams")
        if table in _tables(conn)
    ):
        raise RuntimeError(
            "v19 重建 exams 需要关闭外键；请在未开启事务的连接上重试"
        )
    if TEMP_TABLE in _tables(conn):
        conn.execute("DROP TABLE " + TEMP_TABLE)
    conn.execute(EXAMS_DDL.replace("CREATE TABLE exams", "CREATE TABLE " + TEMP_TABLE))
    columns = ", ".join(COPY_COLUMNS)
    conn.execute(
        f"INSERT INTO {TEMP_TABLE} ({columns}) SELECT {columns} FROM exams"
    )
    moved = _count(conn, TEMP_TABLE)
    if moved != before:
        raise RuntimeError(f"重建后 exams 行数不符：{before} → {moved}")
    conn.execute("DROP TABLE exams")
    conn.execute(f"ALTER TABLE {TEMP_TABLE} RENAME TO exams")


def _drop_column(conn: sqlite3.Connection) -> None:
    """优先 ALTER TABLE DROP COLUMN；SQLite 太老或该列被引用时退回整表重建。"""
    if _supports_alter_drop():
        try:
            conn.execute(f"ALTER TABLE exams DROP COLUMN {COLUMN}")
            return
        except sqlite3.OperationalError:
            pass
    _rebuild_exams(conn)


def _validate(conn: sqlite3.Connection, before: int) -> None:
    if "exams" not in _tables(conn):
        raise RuntimeError("v19 迁移后缺 exams 表")
    if COLUMN in _columns(conn, "exams"):
        raise RuntimeError(f"v19 迁移后 exams.{COLUMN} 仍存在")
    after = _count(conn, "exams")
    if after != before:
        raise RuntimeError(f"v19 迁移改变了 exams 行数：{before} → {after}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v19 迁移后 foreign_key_check 异常：{violations[:5]}")


def _read_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v18 库升到 v19；重复调用是空操作。返回是否发生了结构变更。"""
    version = _read_version(conn)
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if "exams" not in _tables(conn):
        raise RuntimeError("v19 迁移找不到 exams 表")
    if version < VERSION and not conn.in_transaction:
        _backup(conn)
    was_in_transaction = conn.in_transaction
    foreign_keys_off = _disable_foreign_keys(conn)
    conn.execute("SAVEPOINT " + SAVEPOINT)
    changed = False
    try:
        before = _count(conn, "exams")
        if COLUMN in _columns(conn, "exams"):
            _drop_column(conn)
            changed = True
        _validate(conn, before)
        if version < VERSION:
            conn.execute(f"PRAGMA user_version = {VERSION}")
            changed = True
        conn.execute("RELEASE " + SAVEPOINT)
        if not was_in_transaction:
            conn.commit()
        if foreign_keys_off:
            conn.execute("PRAGMA foreign_keys = ON")
        return changed
    except BaseException:
        conn.execute("ROLLBACK TO " + SAVEPOINT)
        conn.execute("RELEASE " + SAVEPOINT)
        if foreign_keys_off:
            conn.execute("PRAGMA foreign_keys = ON")
        raise


__all__ = ["upgrade"]
