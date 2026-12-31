"""引擎库 v27 → v28：exams 增加来源批次关联列，并尽力回填历史批次溯源。

本迁移做两件事（同一段事务）：
1. 给 ``exams`` 补可空列 ``source_batch_id TEXT`` 与索引 ``ix_exams_source_batch``；
2. **尽力回填**：把同工作区 ``pending.db`` 的批次按归一后的卷名/原文件名唯一匹配到
   ``exams``，补 ``source_batch_id``、``file_name`` / ``file_sha256`` / ``imported_at``，
   以及 ``exams`` 上为空的公共元数据列（地区 / 层级 / 月份 / 轮次 / 学期 / 主体）；
   已有非空列一律主源优先、绝不覆盖；对不上的留空并如实报覆盖率。

四律沿用 v24 / v25 / v27：
1. **备份优先**：动结构前先落 ``<db>.pre-v28.bak``（幂等，内存库跳过，已有备份不覆盖）；
2. **整段单事务**：BEGIN → 加列/加索引/回填 → 校验 → ``PRAGMA user_version = 28`` → COMMIT；
3. **重复调用空操作**：列已在就跳过，版本已是 28 直接返回 False；
4. **失败整段回滚**：任何一步不符就回滚并抛 RuntimeError，绝不重建整库。
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import compat_batch, compat_exam_meta
from .dao_base import chunks, in_sql

VERSION = 28
BACKUP_SUFFIX = ".pre-v28.bak"
TABLE = "exams"
COLUMN = "source_batch_id"
INDEX = "ix_exams_source_batch"


@dataclass(frozen=True)
class BackfillReport:
    total_exams: int
    matched: int
    linked: int
    filled_columns: dict[str, int]
    active_exams: int
    active_matched: int

    def lines(self) -> list[str]:
        percent = (100.0 * self.matched / self.total_exams) if self.total_exams else 0.0
        active_percent = (100.0 * self.active_matched / self.active_exams
                          if self.active_exams else 0.0)
        filled = "、".join(f"{key}={value}" for key, value in sorted(self.filled_columns.items())
                          if value) or "无"
        return [
            f"[v28] 批次回填：exams {self.matched}/{self.total_exams} 匹配批次"
            f"（{percent:.1f}%）；有在册题的卷 {self.active_matched}/{self.active_exams}"
            f"（{active_percent:.1f}%）；新写 source_batch_id {self.linked} 张",
            f"[v28] 空列回填计数：{filled}",
        ]


@dataclass(frozen=True)
class MigrationReport:
    version_from: int
    column_added: bool
    backfill: BackfillReport
    elapsed_ms: float
    backup: str

    def lines(self) -> list[str]:
        return [
            f"[v28] 起点版本 {self.version_from} → {VERSION}",
            f"[v28] 加列：{TABLE}.{COLUMN}（{'已加' if self.column_added else '已存在，跳过'}）；索引 {INDEX}",
            *self.backfill.lines(),
            f"[v28] 备份：{self.backup or '内存库跳过'}",
            f"[v28] 耗时 {self.elapsed_ms:.0f} ms；user_version = {VERSION}",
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


def _value(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return None


def _empty(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _active_exam_ids(conn: sqlite3.Connection) -> set[int]:
    """有在册题挂在 stem_exams 上的 exam_id 集合（分步查询，不连级 JOIN）。"""
    stem_ids = [
        str(row[0]) for row in conn.execute(
            "SELECT DISTINCT stem_id FROM questions WHERE deleted_at IS NULL")
    ]
    found: set[int] = set()
    for part in chunks(stem_ids, 300):
        clause, params = in_sql("stem_id", part)
        for row in conn.execute(
                "SELECT DISTINCT exam_id FROM stem_exams WHERE " + clause, params):
            found.add(int(row[0]))
    return found


def _pick_id(index: dict[str, Any], exam_value: Any, raw_id: Any, raw_text: Any,
             key: str) -> int | None:
    table = index.get(key) or {}
    for candidate in (exam_value, raw_id):
        if _empty(candidate):
            continue
        try:
            number = int(candidate)
        except (TypeError, ValueError):
            continue
        if number in table:
            return number
    text = str(raw_text or "").strip()
    if text:
        mapped = (index.get("name_to_id") or {}).get(key, {}).get(text)
        if mapped is not None and mapped in table:
            return int(mapped)
    return None


def _resolve_fallback(conn: sqlite3.Connection, exam_row: Any,
                      batch: dict[str, Any] | None) -> dict[str, Any]:
    raw = compat_batch.raw_fields(batch)
    index = compat_exam_meta.dict_index(conn)
    values: dict[str, Any] = {}

    if not raw:
        return values
    if _empty(_value(exam_row, "source_batch_id")) and raw.get("source_batch_id"):
        values["source_batch_id"] = raw["source_batch_id"]
    if _empty(_value(exam_row, "file_name")) and raw.get("file_name"):
        values["file_name"] = raw["file_name"]
    if _empty(_value(exam_row, "file_sha256")) and raw.get("file_sha256"):
        values["file_sha256"] = raw["file_sha256"]
    if _empty(_value(exam_row, "imported_at")) and raw.get("created_at"):
        values["imported_at"] = raw["created_at"]

    if _empty(_value(exam_row, "region_id")):
        region_id = _pick_id(index, None, raw.get("region_id"),
                             raw.get("region_text"), "region")
        if region_id is None:
            schools = index.get("schools") or {}
            for code in raw.get("school_ids") or []:
                school = schools.get(code)
                if school and school.get("region_id") is not None:
                    try:
                        candidate = int(school["region_id"])
                    except (TypeError, ValueError):
                        continue
                    if candidate in index["region"]:
                        region_id = candidate
                        break
        if region_id is not None:
            values["region_id"] = region_id
    if _empty(_value(exam_row, "exam_level_id")):
        level_id = _pick_id(index, None, raw.get("exam_level_id"),
                            raw.get("exam_level_text"), "exam_level")
        if level_id is not None:
            values["exam_level_id"] = level_id
    for column, key in (("month", "month"), ("mock_round", "mock_round"),
                        ("semester", "semester")):
        if _empty(_value(exam_row, column)) and raw.get(key) not in (None, ""):
            values[column] = raw[key]
    if _empty(_value(exam_row, "exam_org_id")):
        org_id = raw.get("exam_org_id")
        if org_id is not None and int(org_id) in (index.get("org") or {}):
            values["exam_org_id"] = int(org_id)
    return values


def backfill(conn: sqlite3.Connection) -> BackfillReport:
    """按 pending.db 批次尽力回填 exams；非空列主源优先，对不上留空。"""
    rows = conn.execute("SELECT * FROM exams ORDER BY id").fetchall()
    store = compat_batch.load(conn)
    active = _active_exam_ids(conn)
    matched = 0
    linked = 0
    active_matched = 0
    filled: dict[str, int] = {}
    if not store.get("ready"):
        return BackfillReport(len(rows), 0, 0, filled, len(active), 0)
    for row in rows:
        exam_id = int(row["id"])
        batch = compat_batch.match_exam(row, store)
        if batch is None:
            continue
        matched += 1
        if exam_id in active:
            active_matched += 1
        values = _resolve_fallback(conn, row, batch)
        if not values:
            continue
        if "source_batch_id" in values:
            linked += 1
        for key in values:
            filled[key] = filled.get(key, 0) + 1
        assignments = ", ".join(key + " = ?" for key in values)
        conn.execute(
            "UPDATE exams SET " + assignments + " WHERE id = ?",
            [*values.values(), exam_id],
        )
    return BackfillReport(
        total_exams=len(rows), matched=matched, linked=linked,
        filled_columns=filled, active_exams=len(active), active_matched=active_matched,
    )


def _validate(conn: sqlite3.Connection) -> None:
    if COLUMN not in _columns(conn, TABLE):
        raise RuntimeError(f"v28 迁移后 {TABLE} 仍缺列 {COLUMN}")
    indexes = {
        str(row[1]) for row in conn.execute("PRAGMA index_list(" + TABLE + ")")
    }
    if INDEX not in indexes:
        raise RuntimeError(f"v28 迁移后缺索引 {INDEX}")
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v28 迁移后 integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v28 迁移后 foreign_key_check 异常：{violations[:5]}")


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
            raise RuntimeError(f"v28 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = ""
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v27 库升到 v28；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if version < VERSION - 1:
        raise RuntimeError(f"v28 迁移要求先升到 v27（当前 {version}）")
    if not _columns(conn, TABLE):
        raise RuntimeError(f"v28 迁移找不到 {TABLE}，拒绝在坏库上动手")
    if conn.in_transaction:
        raise RuntimeError("v28 迁移需要不带事务的连接：加列与版本号要同一段事务")

    backup = _backup(conn)
    started = time.perf_counter()
    outcome: dict[str, object] = {}

    def body(active: sqlite3.Connection) -> None:
        added = False
        if COLUMN not in _columns(active, TABLE):
            active.execute(f"ALTER TABLE {TABLE} ADD COLUMN {COLUMN} TEXT")
            added = True
        active.execute(f"CREATE INDEX IF NOT EXISTS {INDEX} ON {TABLE} ({COLUMN})")
        report = backfill(active)
        _validate(active)
        outcome["added"] = added
        outcome["backfill"] = report

    _run(conn, body, VERSION)
    report = MigrationReport(
        version_from=version,
        column_added=bool(outcome["added"]),
        backfill=outcome["backfill"],  # type: ignore[arg-type]
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        backup=str(backup) if backup else "",
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v28 → v27：删索引与 source_batch_id 列，版本号退回 27（只给测试与现场回滚用）。

    回填过的业务列（file_name / region_id 等）不在这里逆向撤销；需要完整还原时
    用迁移前落下的 ``.pre-v28.bak``。
    """
    if conn.in_transaction:
        raise RuntimeError("v28 回滚需要不带事务的连接")

    def body(active: sqlite3.Connection) -> None:
        active.execute(f"DROP INDEX IF EXISTS {INDEX}")
        if COLUMN in _columns(active, TABLE):
            active.execute(f"ALTER TABLE {TABLE} DROP COLUMN {COLUMN}")
        active.execute("PRAGMA user_version = 27")

    _run(conn, body, 27)


__all__ = [
    "BACKUP_SUFFIX", "COLUMN", "INDEX", "MigrationReport", "TABLE", "VERSION",
    "BackfillReport", "backfill", "last_report", "rollback", "upgrade",
]
