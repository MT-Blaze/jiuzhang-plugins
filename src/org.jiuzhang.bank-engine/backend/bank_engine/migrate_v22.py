"""引擎库 v21 → v22：dim_regions 补全国县级行政区划（level=3：市辖区 / 县 / 县级市 / 旗）。

派生口径与数据来源写在 seeds/region_county_seed.py 与同目录的 regions_county_raw.toml：
2844 行来自 GB/T 2260 六位代码的随包快照（MIT 许可），迁移期绝不联网，也不读外部文件。
- 父级按代码现查：先挂地级（230621 肇州县 → 230600 大庆），地级不存在的（直辖市下辖区、
  省直管县级市、新疆生产建设兵团市）挂省级（110101 东城区 → 110000 北京）；
- 既有 370 行的 id / code / 名称 / 顺序一个都不动，县级 id 从 371 起连续；
- 不加列：只把 level 的 CHECK 从 (0, 1, 2) 放开到 (0, 1, 2, 3)，parent 规则同步放宽到
  level 2 与 level 3 必须有父级。老库的 CHECK 改不动，只能整表重建（建新表 → 拷数据 →
  校验行数 → DROP → RENAME → 重建两个索引），重建期间必须关外键。

四律沿用 v21：先落 .pre-v22.bak、整段单事务、版本号最后才写、重复调用是空操作。
任何一步不符就整段回滚并抛 RuntimeError——绝不让 builder 当成「库坏了」去重建整库。
"""

from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .seeds import region_county_seed

VERSION = 22
BACKUP_SUFFIX = ".pre-v22.bak"
TABLE = "dim_regions"
TEMP_TABLE = "dim_regions_v22"
COLUMNS = "id, name, code, level, parent_id, sort_order"
INSERT_SQL = f"INSERT INTO {TABLE} ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)"
COUNTY_LEVEL = region_county_seed.COUNTY_LEVEL
FIRST_COUNTY_ID = region_county_seed.FIRST_COUNTY_ID
SKIP_KEYS = ("代码已存在", "父级缺失", "同父级同名")

# v22 形态：level 允许 0..3，level 2 / 3 必须有父级。与 bank/schema.sql 逐字一致。
CREATE_REGIONS_V22 = """
CREATE TABLE dim_regions (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    code       TEXT NOT NULL UNIQUE,
    level      INTEGER NOT NULL CHECK (level IN (0, 1, 2, 3)),
    parent_id  INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    CHECK (
        (level IN (0, 1) AND parent_id IS NULL)
        OR (level IN (2, 3) AND parent_id IS NOT NULL)
    )
)
"""

# v21 形态：只允许 0..2。回滚与测试夹具用它把库退回老结构。
CREATE_REGIONS_V21 = """
CREATE TABLE dim_regions (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    code       TEXT NOT NULL UNIQUE,
    level      INTEGER NOT NULL CHECK (level IN (0, 1, 2)),
    parent_id  INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    CHECK (
        (level IN (0, 1) AND parent_id IS NULL)
        OR (level = 2 AND parent_id IS NOT NULL)
    )
)
"""

_INDEXES = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_dim_regions_sibling_name "
    "ON dim_regions (COALESCE(parent_id, 0), name)",
    "CREATE INDEX IF NOT EXISTS ix_dim_regions_parent ON dim_regions (parent_id)",
)


@dataclass(frozen=True)
class MigrationReport:
    """一次 v22 迁移的账：重建没有、插了几行、跳过什么、父级挂在哪一级。"""

    version_from: int
    rows_before: int
    rows_after: int
    rebuilt: bool
    inserted: int = 0
    renumbered: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    parent_levels: dict[int, int] = field(default_factory=dict)

    def lines(self) -> list[str]:
        out = [
            f"[v22] 起点版本 {self.version_from} → {VERSION}",
            (
                "[v22] dim_regions 表结构：已重建，level CHECK 放开到 (0, 1, 2, 3)"
                if self.rebuilt
                else "[v22] dim_regions 表结构：已是 v22 形态，跳过重建"
            ),
            (
                f"[v22] dim_regions 行数：{self.rows_before} → {self.rows_after}"
                f"（新增县级 {self.inserted} 行）"
            ),
        ]
        for key in SKIP_KEYS:
            count = int(self.skipped.get(key, 0))
            if count:
                out.append(f"[v22] 跳过 {key}：{count} 行")
        if self.renumbered:
            out.append(f"[v22] 主键冲突改号：{self.renumbered} 行")
        for level, count in sorted(self.parent_levels.items()):
            out.append(f"[v22] 县级挂在 level{level} 父级下：{count} 行")
        return out


_last_report: MigrationReport | None = None


def last_report() -> MigrationReport | None:
    """最近一次真正执行过的迁移账目；幂等空跑不覆盖它。"""
    return _last_report


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _backup(conn: sqlite3.Connection) -> Path | None:
    """进事务前落 <db>.pre-v22.bak；内存库跳过，已有备份不覆盖（幂等）。"""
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


def _regions_sql(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)
    ).fetchone()
    return str(row[0] if row is not None else "")


def allows_county_level(conn: sqlite3.Connection) -> bool:
    """库里的 dim_regions 是否已经放开到 level=3（重建过就是 True）。"""
    return "IN (0, 1, 2, 3)" in _regions_sql(conn)


def _rebuild_regions(conn: sqlite3.Connection, ddl: str = CREATE_REGIONS_V22) -> None:
    """整表重建：CHECK 只能靠换表改。行数核对不过就抛，绝不带着半张表往下走。"""
    rows = [
        tuple(row)
        for row in conn.execute(
            "SELECT " + COLUMNS + " FROM " + TABLE + " ORDER BY id"
        ).fetchall()
    ]
    conn.execute("DROP TABLE IF EXISTS " + TEMP_TABLE)
    conn.execute(ddl.replace("CREATE TABLE dim_regions", "CREATE TABLE " + TEMP_TABLE))
    conn.executemany(
        f"INSERT INTO {TEMP_TABLE} ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)", rows
    )
    moved = _count(conn, TEMP_TABLE)
    if moved != len(rows):
        raise RuntimeError(f"v22 重建 dim_regions 行数不符：{len(rows)} → {moved}")
    conn.execute("DROP TABLE " + TABLE)
    conn.execute(f"ALTER TABLE {TEMP_TABLE} RENAME TO {TABLE}")
    for statement in _INDEXES:
        conn.execute(statement)


def _insert_counties(
    conn: sqlite3.Connection,
) -> tuple[int, dict[str, int], int, dict[int, int]]:
    """按快照逐行补 level=3：父级按 code 现查，重名、重复代码、主键冲突都跳过并计数。"""
    rows = [
        tuple(row)
        for row in conn.execute(
            "SELECT " + COLUMNS + " FROM " + TABLE + " ORDER BY id"
        ).fetchall()
    ]
    specs = region_county_seed.build_county_specs(rows)
    entries = len(region_county_seed.county_entries())
    skipped = {key: 0 for key in SKIP_KEYS}
    # 快照里没有重复代码，差出来的只可能是库里已经存在的（老师手工加过 / 直筒子市）。
    skipped["代码已存在"] = max(0, entries - len(specs))
    by_code = {str(row[2]): int(row[0]) for row in rows}
    level_by_id = {int(row[0]): int(row[3]) for row in rows}
    sibling = {
        (int(row[4]) if row[4] is not None else 0, str(row[1])) for row in rows
    }
    used_ids = set(level_by_id)
    # 种子 id 按行号排（371 起连续）。哪个号被老师占用了，就只有那一行改号，
    # 其余行仍拿自己的种子 id——绝不因为一个冲突把后面 2800 行整体平移。
    wanted_free = {
        FIRST_COUNTY_ID + offset
        for offset in range(len(specs))
        if FIRST_COUNTY_ID + offset not in used_ids
    }
    next_auto = (max(used_ids | wanted_free) if used_ids or wanted_free else 0) + 1
    planned: list[tuple[int, str, str, int, int, int]] = []
    parent_levels: dict[int, int] = {}
    renumbered = 0
    for offset, (code, name, parent_code, order) in enumerate(specs):
        parent_id = by_code.get(parent_code)
        if parent_id is None:
            skipped["父级缺失"] += 1
            continue
        if (parent_id, name) in sibling:
            skipped["同父级同名"] += 1
            continue
        wanted = FIRST_COUNTY_ID + offset
        if wanted in wanted_free:
            wanted_free.discard(wanted)
            row_id = wanted
        else:
            row_id = next_auto
            next_auto += 1
            renumbered += 1
        used_ids.add(row_id)
        sibling.add((parent_id, name))
        planned.append((row_id, name, code, COUNTY_LEVEL, parent_id, order))
        level = level_by_id.get(parent_id, 0)
        parent_levels[level] = parent_levels.get(level, 0) + 1
    conn.executemany(INSERT_SQL, planned)
    return len(planned), skipped, renumbered, parent_levels


def _validate(
    conn: sqlite3.Connection, *, rows_before: int, county_before: int, inserted: int
) -> None:
    rows_after = _count(conn, TABLE)
    if rows_after != rows_before + inserted:
        raise RuntimeError(
            f"v22 迁移后行数不符：{rows_before} + {inserted} != {rows_after}"
        )
    county_rows = int(
        conn.execute(
            "SELECT COUNT(*) FROM dim_regions WHERE level = ?", (COUNTY_LEVEL,)
        ).fetchone()[0]
    )
    if county_rows != county_before + inserted:
        raise RuntimeError(
            f"v22 迁移后 level=3 行数 {county_rows} != 原有 {county_before} + 新增 {inserted}"
        )
    null_parent = int(
        conn.execute(
            "SELECT COUNT(*) FROM dim_regions WHERE level = ? AND parent_id IS NULL",
            (COUNTY_LEVEL,),
        ).fetchone()[0]
    )
    if null_parent:
        raise RuntimeError(f"v22 迁移后有 {null_parent} 个县级区划没有父级")
    orphans = int(
        conn.execute(
            "SELECT COUNT(*) FROM dim_regions child WHERE child.level = ? "
            "AND NOT EXISTS (SELECT 1 FROM dim_regions parent "
            "WHERE parent.id = child.parent_id AND parent.level IN (1, 2))",
            (COUNTY_LEVEL,),
        ).fetchone()[0]
    )
    if orphans:
        raise RuntimeError(f"v22 迁移后有 {orphans} 个县级区划的父级不是省 / 地")
    if not allows_county_level(conn):
        raise RuntimeError("v22 迁移后 dim_regions 仍只允许 level 0..2")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v22 迁移后 foreign_key_check 异常：{violations[:5]}")
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v22 迁移后 integrity_check 异常：{integrity}")


def _run(conn: sqlite3.Connection, body, version: int) -> None:
    """关外键 → BEGIN → body → 落版本号 → COMMIT；任何异常整段回滚并转 RuntimeError。"""
    previous_factory = conn.row_factory
    conn.isolation_level = None
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        try:
            body(conn)
            conn.execute("PRAGMA user_version = " + str(version))
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise RuntimeError(f"v22 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.isolation_level = ""
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v21 库升到 v22；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if conn.in_transaction:
        raise RuntimeError("v22 迁移需要不带事务的连接：重建 dim_regions 必须先关外键")
    _backup(conn)
    outcome: dict[str, object] = {}

    def body(active: sqlite3.Connection) -> None:
        rows_before = _count(active, TABLE)
        county_before = int(
            active.execute(
                "SELECT COUNT(*) FROM dim_regions WHERE level = ?", (COUNTY_LEVEL,)
            ).fetchone()[0]
        )
        rebuilt = False
        if not allows_county_level(active):
            _rebuild_regions(active)
            rebuilt = True
        inserted, skipped, renumbered, parent_levels = _insert_counties(active)
        _validate(
            active,
            rows_before=rows_before,
            county_before=county_before,
            inserted=inserted,
        )
        outcome.update(
            rows_before=rows_before,
            rows_after=_count(active, TABLE),
            rebuilt=rebuilt,
            inserted=inserted,
            skipped=skipped,
            renumbered=renumbered,
            parent_levels=parent_levels,
        )

    _run(conn, body, VERSION)
    report = MigrationReport(
        version_from=version,
        rows_before=int(outcome["rows_before"]),
        rows_after=int(outcome["rows_after"]),
        rebuilt=bool(outcome["rebuilt"]),
        inserted=int(outcome["inserted"]),
        renumbered=int(outcome["renumbered"]),
        skipped=dict(outcome["skipped"]),
        parent_levels=dict(outcome["parent_levels"]),
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v22 → v21：删掉全部县级行，并把 dim_regions 退回只允许 level 0..2 的老 CHECK。

    只给测试与现场回滚用；老师自建的县级行也会被删，所以默认没人调它。
    """
    if conn.in_transaction:
        raise RuntimeError("v22 回滚需要不带事务的连接：重建 dim_regions 必须先关外键")

    def body(active: sqlite3.Connection) -> None:
        active.execute("DELETE FROM dim_regions WHERE level = ?", (COUNTY_LEVEL,))
        _rebuild_regions(active, ddl=CREATE_REGIONS_V21)

    _run(conn, body, VERSION - 1)


__all__ = [
    "MigrationReport",
    "VERSION",
    "allows_county_level",
    "last_report",
    "rollback",
    "upgrade",
]
