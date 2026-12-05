"""引擎库 v22 → v23：区划与学校的拼音落库，运行时不再现算。

三步，只有加列、回填、建索引：

1. **加列**（只有 ALTER TABLE ADD COLUMN，既有列与约束一个不动）：
   dim_regions 补 ``initials`` / ``pinyin``；
   dim_schools 补 ``initials`` / ``pinyin`` / ``short_initials`` / ``short_pinyin``。
   全部允许 NULL——历史行先空着，等本迁移回填。
2. **回填**：用 ``pinyin_store``（底层 pypinyin 词组模式 + 词级覆盖表）把 3214 行区划、
   347 行学校一次算好写回自己那一行；只补空列，二次执行 0 行。
3. **建索引**：dim_regions.pinyin 与 dim_schools.pinyin 各一个普通索引，供前缀查询。

四律沿用 v21 / v22：先落 `.pre-v23.bak`、整段单事务、版本号最后才写、重复调用是空操作。
任何一步不符就整段回滚并抛 RuntimeError——绝不让 builder 当成「库坏了」去重建整库。
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import pinyin_store

VERSION = 23
BACKUP_SUFFIX = ".pre-v23.bak"
# 表名 → 要加的列；与 bank/schema.sql 的两段 DDL 逐列对应。
COLUMNS: dict[str, tuple[str, ...]] = {
    "dim_regions": pinyin_store.REGION_COLUMNS,
    "dim_schools": pinyin_store.SCHOOL_COLUMNS,
}
# 前缀查询索引：只建普通索引（等值 / 前缀 LIKE 都用得上，不抢 unique）。
INDEXES: tuple[tuple[str, str], ...] = (
    ("ix_dim_regions_pinyin", "dim_regions"),
    ("ix_dim_schools_pinyin", "dim_schools"),
)
INDEX_SQL = tuple(
    f"CREATE INDEX IF NOT EXISTS {name} ON {table} (pinyin)"
    for name, table in INDEXES
)


@dataclass(frozen=True)
class FillReport:
    """回填账：两张表各补了多少行、各花多久。"""

    regions_filled: int
    schools_filled: int
    regions_total: int
    schools_total: int
    regions_ms: float
    schools_ms: float

    @property
    def elapsed_ms(self) -> float:
        return self.regions_ms + self.schools_ms

    def lines(self) -> list[str]:
        return [
            f"[v23] dim_regions 回填拼音：{self.regions_filled} 行"
            f"（表内共 {self.regions_total} 行，耗时 {self.regions_ms:.0f} ms）",
            f"[v23] dim_schools 回填拼音：{self.schools_filled} 行"
            f"（表内共 {self.schools_total} 行，耗时 {self.schools_ms:.0f} ms）",
        ]


@dataclass(frozen=True)
class MigrationReport:
    """一次 v23 迁移的账：起点版本、加了几列、回填几行、建了哪些索引。"""

    version_from: int
    fill: FillReport
    columns_added: tuple[str, ...]
    indexes: tuple[str, ...]

    def lines(self) -> list[str]:
        out = [f"[v23] 起点版本 {self.version_from} → {VERSION}"]
        out.append(
            "[v23] 加列：" + ("、".join(self.columns_added) if self.columns_added
                              else "无（列已存在，跳过）")
        )
        out.extend(self.fill.lines())
        out.append(
            "[v23] 索引：" + ("、".join(self.indexes) if self.indexes else "无")
        )
        out.append(f"[v23] 回填总耗时：{self.fill.elapsed_ms:.0f} ms；user_version = {VERSION}")
        return out


_last_report: MigrationReport | None = None


def last_report() -> MigrationReport | None:
    """最近一次真正执行过的迁移账目；幂等空跑不覆盖它。"""
    return _last_report


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(row[1]).lower() for row in conn.execute("PRAGMA table_info(" + table + ")")
    }


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _backup(conn: sqlite3.Connection) -> Path | None:
    """进事务前落 <db>.pre-v23.bak；内存库跳过，已有备份不覆盖（幂等）。"""
    path = _database_file(conn)
    if path is None or not path.is_file():
        return None
    target = path.with_name(path.name + BACKUP_SUFFIX)
    if target.exists():
        return target
    try:
        destination = sqlite3.connect(target)
        try:
            conn.backup(destination)
        finally:
            destination.close()
    except (sqlite3.Error, OSError):
        shutil.copy2(path, target)
    return target


def _add_missing_columns(conn: sqlite3.Connection) -> tuple[str, ...]:
    """逐列检查再 ADD COLUMN：列已在就跳过（现场手工补过也不重复加）。"""
    added: list[str] = []
    for table, columns in COLUMNS.items():
        existing = _columns(conn, table)
        for column in columns:
            if column in existing:
                continue
            # 列名来自本模块白名单，绝无用户输入。
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
            added.append(f"{table}.{column}")
    return tuple(added)


def backfill(conn: sqlite3.Connection) -> FillReport:
    """只回填空列（不建索引、不写版本号）：建库收尾与迁移共用。"""
    regions_total = _count(conn, "dim_regions")
    schools_total = _count(conn, "dim_schools")
    started = time.perf_counter()
    regions_filled = pinyin_store.fill_regions(conn)
    regions_ms = (time.perf_counter() - started) * 1000.0
    started = time.perf_counter()
    schools_filled = pinyin_store.fill_schools(conn)
    schools_ms = (time.perf_counter() - started) * 1000.0
    return FillReport(
        regions_filled=regions_filled,
        schools_filled=schools_filled,
        regions_total=regions_total,
        schools_total=schools_total,
        regions_ms=regions_ms,
        schools_ms=schools_ms,
    )


def _validate(conn: sqlite3.Connection) -> None:
    """回填必须把两张表的空列清零；索引必须真的建起来。"""
    for table, columns, missing in (
        ("dim_regions", pinyin_store.REGION_COLUMNS, pinyin_store.REGION_MISSING),
        ("dim_schools", pinyin_store.SCHOOL_COLUMNS, pinyin_store.SCHOOL_MISSING),
    ):
        present = _columns(conn, table)
        absent = [column for column in columns if column not in present]
        if absent:
            raise RuntimeError(f"v23 迁移后 {table} 缺列：{absent}")
        left = int(
            conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {missing}").fetchone()[0]
        )
        if left:
            raise RuntimeError(f"v23 迁移后 {table} 还有 {left} 行拼音为空")
    names = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    }
    missing_indexes = [name for name, _ in INDEXES if name not in names]
    if missing_indexes:
        raise RuntimeError(f"v23 迁移后缺索引：{missing_indexes}")
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v23 迁移后 integrity_check 异常：{integrity}")


def _run(conn: sqlite3.Connection, body, version: int) -> None:
    """BEGIN → body → 落版本号 → COMMIT；任何异常整段回滚并转 RuntimeError。"""
    previous_factory = conn.row_factory
    conn.isolation_level = None
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN")
        try:
            body(conn)
            conn.execute("PRAGMA user_version = " + str(version))
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise RuntimeError(f"v23 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = ""
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v22 库升到 v23；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if conn.in_transaction:
        raise RuntimeError("v23 迁移需要不带事务的连接：加列、回填与版本号要同一段事务")
    for table in COLUMNS:
        if not _columns(conn, table):
            raise RuntimeError(f"v23 迁移找不到 {table}，拒绝在坏库上动手")
    _backup(conn)
    outcome: dict[str, object] = {}

    def body(active: sqlite3.Connection) -> None:
        added = _add_missing_columns(active)
        fill = backfill(active)
        for statement in INDEX_SQL:
            active.execute(statement)
        _validate(active)
        outcome.update(added=added, fill=fill)

    _run(conn, body, VERSION)
    fill = outcome["fill"]
    report = MigrationReport(
        version_from=version,
        fill=fill,  # type: ignore[arg-type]
        columns_added=tuple(outcome["added"]),  # type: ignore[arg-type]
        indexes=tuple(name for name, _ in INDEXES),
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v23 → v22：删掉两个索引与六个拼音列，版本号退回 22。

    只给测试与现场回滚用；删列是 SQLite 3.35+ 的能力，先删索引（有索引的列删不掉）。
    老师库里已经算好的拼音会一起没了——所以默认没人调它。
    """
    if conn.in_transaction:
        raise RuntimeError("v23 回滚需要不带事务的连接：删列与版本号要同一段事务")

    def body(active: sqlite3.Connection) -> None:
        for name, _ in INDEXES:
            active.execute("DROP INDEX IF EXISTS " + name)
        for table, columns in COLUMNS.items():
            existing = _columns(active, table)
            for column in columns:
                if column in existing:
                    active.execute(f"ALTER TABLE {table} DROP COLUMN {column}")

    # DROP COLUMN 是整表重写，WAL 下在写事务里会去开临时库文件并失败
    # （实测 OperationalError: unable to open database file）；临时库放内存就不碰文件。
    previous_store = int(conn.execute("PRAGMA temp_store").fetchone()[0])
    conn.execute("PRAGMA temp_store = MEMORY")
    try:
        _run(conn, body, VERSION - 1)
    finally:
        conn.execute("PRAGMA temp_store = " + str(previous_store))


__all__ = [
    "COLUMNS",
    "INDEXES",
    "FillReport",
    "MigrationReport",
    "VERSION",
    "backfill",
    "last_report",
    "rollback",
    "upgrade",
]
