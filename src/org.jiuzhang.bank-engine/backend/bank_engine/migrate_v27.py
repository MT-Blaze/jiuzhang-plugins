"""引擎库 v26 → v27：`question_solutions` 增加解法标题列 ``title``。

一题多解需要每条解析可选标题（如「解法一」）。只做一件事：给
``question_solutions`` 补一列可空的 ``title TEXT``，既有行一律 NULL（旧单解
读路径不变）。

四律沿用 v24 / v25：

1. **备份优先**：动结构前先落 ``<db>.pre-v27.bak``（sqlite backup API，幂等，
   内存库跳过，已有备份不覆盖）；
2. **整段单事务**：BEGIN → 加列 → 校验 → ``PRAGMA user_version = 27`` → COMMIT；
3. **重复调用空操作**：列已在就跳过，版本已是 27 直接返回 False；
4. **失败整段回滚**：任何一步不符就回滚并抛 RuntimeError，绝不让 builder 当
   成坏库去重建整库。
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

VERSION = 27
BACKUP_SUFFIX = ".pre-v27.bak"
TABLE = "question_solutions"
COLUMN = "title"


@dataclass(frozen=True)
class MigrationReport:
    version_from: int
    column_added: bool
    elapsed_ms: float
    backup: str

    def lines(self) -> list[str]:
        return [
            f"[v27] 起点版本 {self.version_from} → {VERSION}",
            f"[v27] 加列：{TABLE}.{COLUMN}（{'已加' if self.column_added else '已存在，跳过'}）",
            f"[v27] 备份：{self.backup or '内存库跳过'}",
            f"[v27] 耗时 {self.elapsed_ms:.0f} ms；user_version = {VERSION}",
        ]


_last_report: MigrationReport | None = None


def last_report() -> MigrationReport | None:
    """最近一次真正执行过的迁移账目；幂等空跑不覆盖它。"""
    return _last_report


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
    """进事务前落 <db>.pre-v27.bak；内存库跳过，已有备份不覆盖（幂等）。"""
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


def _validate(conn: sqlite3.Connection) -> None:
    if COLUMN not in _columns(conn, TABLE):
        raise RuntimeError(f"v27 迁移后 {TABLE} 仍缺列 {COLUMN}")
    # 唯一主解索引必须还在：多解写入靠它兜底「每题最多一条主解」。
    indexes = {
        str(row[1])
        for row in conn.execute("PRAGMA index_list(" + TABLE + ")")
    }
    if "ux_question_solutions_primary" not in indexes:
        raise RuntimeError("v27 迁移后 ux_question_solutions_primary 不见了")
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v27 迁移后 integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v27 迁移后 foreign_key_check 异常：{violations[:5]}")


def _run(conn: sqlite3.Connection, body, version: int) -> None:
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
            raise RuntimeError(f"v27 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = ""
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v26 库升到 v27；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if version < VERSION - 1:
        raise RuntimeError(f"v27 迁移要求先升到 v26（当前 {version}）")
    if not _columns(conn, TABLE):
        raise RuntimeError(f"v27 迁移找不到 {TABLE}，拒绝在坏库上动手")
    if conn.in_transaction:
        raise RuntimeError("v27 迁移需要不带事务的连接：加列与版本号要同一段事务")

    backup = _backup(conn)
    started = time.perf_counter()
    outcome: dict[str, object] = {}

    def body(active: sqlite3.Connection) -> None:
        added = False
        if COLUMN not in _columns(active, TABLE):
            active.execute(f"ALTER TABLE {TABLE} ADD COLUMN {COLUMN} TEXT")
            added = True
        _validate(active)
        outcome["added"] = added

    _run(conn, body, VERSION)
    report = MigrationReport(
        version_from=version,
        column_added=bool(outcome["added"]),
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        backup=str(backup) if backup else "",
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v27 → v26：删掉 title 列，版本号退回 26（只给测试与现场回滚用）。"""
    if conn.in_transaction:
        raise RuntimeError("v27 回滚需要不带事务的连接")

    def body(active: sqlite3.Connection) -> None:
        if COLUMN in _columns(active, TABLE):
            active.execute(f"ALTER TABLE {TABLE} DROP COLUMN {COLUMN}")
        active.execute("PRAGMA user_version = 26")

    _run(conn, body, 26)


__all__ = ["BACKUP_SUFFIX", "COLUMN", "MigrationReport", "TABLE", "VERSION",
           "last_report", "rollback", "upgrade"]
