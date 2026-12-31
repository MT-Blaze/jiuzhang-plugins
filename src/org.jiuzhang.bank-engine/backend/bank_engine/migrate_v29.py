"""引擎库 v28 → v29：存量题目内容列里的 ``\\fillin`` 统一补半角句点。

口径与入库规范化链共用 SDK 的 ``math_markdown.ensure_fillin_period``：
- ``\\fillin`` 后跟 ``.``/``。``/``．``（允许隔空白）统一成 ``\\fillin.``；
- 后跟分号/逗号/汉字/其它字符不动；句末/行尾/只剩空白补 ``.``；
- 只改内容文本列（题干/选项/答案/解析/备注/补充/扩展文本/TikZ 源码），
  元数据与字典表不动；``stems_fts`` 由既有 UPDATE 触发器同步，不直接写虚表。

四律沿用 v24/v25/v27/v28：
1. 备份优先：动数据前落 ``<db>.pre-v29.bak``（内存库跳过，已有备份不覆盖）；
2. 整段单事务：BEGIN → 逐列改写 → 校验 → ``PRAGMA user_version = 29`` → COMMIT；
3. 重复调用空操作：版本已是 29 直接返回 False；第二遍扫描 0 改动；
4. 失败整段回滚：任何一步不符就回滚并抛 RuntimeError，不重建整库。
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jzo_plugin_sdk.content import math_markdown

VERSION = 29
BACKUP_SUFFIX = ".pre-v29.bak"
_FILLIN_RE = re.compile(r"\\fillin(?![A-Za-z])")
# (表, 文本列, 主键列)
TEXT_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("stems", "stem", "id"),
    ("stem_options", "content", "id"),
    ("questions", "prompt", "id"),
    ("question_answers", "answer_content", "id"),
    ("question_solutions", "content", "id"),
    ("question_remarks", "remark", "question_id"),
    ("question_supplements", "field_value", "id"),
    ("question_images", "tikz_code", "id"),
)
EXTENSION_TABLE = "question_extensions"
EXTENSION_KEY = ("question_id", "namespace", "ext_key")


@dataclass(frozen=True)
class TableReport:
    table: str
    column: str
    rows_scanned: int = 0
    rows_hit: int = 0
    hits_found: int = 0
    rows_changed: int = 0
    edits: int = 0

    def label(self) -> str:
        return f"{self.table}.{self.column}"

    def line(self) -> str:
        return (
            f"[v29] {self.label()}：扫描 {self.rows_scanned} 行，"
            f"命中 {self.rows_hit} 行 / {self.hits_found} 处，"
            f"改动 {self.rows_changed} 行 / {self.edits} 处"
        )


@dataclass(frozen=True)
class MigrationReport:
    version_from: int
    tables: tuple[TableReport, ...] = ()
    elapsed_ms: float = 0.0
    backup: str = ""

    @property
    def rows_scanned(self) -> int:
        return sum(item.rows_scanned for item in self.tables)

    @property
    def rows_changed(self) -> int:
        return sum(item.rows_changed for item in self.tables)

    @property
    def hits_found(self) -> int:
        return sum(item.hits_found for item in self.tables)

    @property
    def edits(self) -> int:
        return sum(item.edits for item in self.tables)

    def lines(self) -> list[str]:
        lines = [
            f"[v29] 起点版本 {self.version_from} → {VERSION}",
            f"[v29] 扫描 {len(self.tables)} 个文本列 / {self.rows_scanned} 行；"
            f"命中 \\fillin {self.hits_found} 处；"
            f"改动 {self.rows_changed} 行 / {self.edits} 处",
        ]
        lines.extend(item.line() for item in self.tables
                     if item.hits_found or item.rows_changed)
        lines.extend([
            f"[v29] 备份：{self.backup or '内存库跳过'}",
            f"[v29] 耗时 {self.elapsed_ms:.0f} ms；user_version = {VERSION}",
        ])
        return lines


_last_report: MigrationReport | None = None


def last_report() -> MigrationReport | None:
    """最近一次真正执行过的迁移账目；幂等空跑不覆盖。"""
    return _last_report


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
        try:
            shutil.copy2(path, target)
        except OSError:
            return None
    return target


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%'")
    }


def _scan_text_table(conn: sqlite3.Connection, table: str, column: str,
                     key: str) -> tuple[TableReport, list[tuple[Any, str]]]:
    scanned = hit_rows = hits = changed_rows = edits = 0
    updates: list[tuple[Any, str]] = []
    rows = conn.execute(
        f'SELECT "{key}", "{column}" FROM "{table}" '
        f'WHERE "{column}" IS NOT NULL ORDER BY "{key}"'
    ).fetchall()
    for row in rows:
        scanned += 1
        text = row[1]
        if not isinstance(text, str) or "\\fillin" not in text:
            continue
        found = len(_FILLIN_RE.findall(text))
        if not found:
            continue
        hit_rows += 1
        hits += found
        updated = math_markdown.ensure_fillin_period(text)
        if updated != text:
            changed_rows += 1
            edits += math_markdown.fillin_period_edit_count(text)
            updates.append((row[0], updated))
    return TableReport(
        table=table, column=column, rows_scanned=scanned, rows_hit=hit_rows,
        hits_found=hits, rows_changed=changed_rows, edits=edits,
    ), updates


def _scan_extensions(conn: sqlite3.Connection) -> tuple[TableReport, list[tuple[Any, ...]]]:
    scanned = hit_rows = hits = changed_rows = edits = 0
    updates: list[tuple[Any, ...]] = []
    rows = conn.execute(
        'SELECT "question_id", "namespace", "ext_key", "ext_value" '
        f'FROM "{EXTENSION_TABLE}" WHERE "ext_type" = ? '
        'AND "ext_value" IS NOT NULL ORDER BY "question_id", "namespace", "ext_key"',
        ("str",),
    ).fetchall()
    for row in rows:
        scanned += 1
        text = row[3]
        if not isinstance(text, str) or "\\fillin" not in text:
            continue
        found = len(_FILLIN_RE.findall(text))
        if not found:
            continue
        hit_rows += 1
        hits += found
        updated = math_markdown.ensure_fillin_period(text)
        if updated != text:
            changed_rows += 1
            edits += math_markdown.fillin_period_edit_count(text)
            updates.append((updated, row[0], row[1], row[2]))
    return TableReport(
        table=EXTENSION_TABLE, column="ext_value", rows_scanned=scanned,
        rows_hit=hit_rows, hits_found=hits, rows_changed=changed_rows, edits=edits,
    ), updates


def _rewrite_all(conn: sqlite3.Connection) -> tuple[TableReport, ...]:
    names = _table_names(conn)
    reports: list[TableReport] = []
    for table, column, key in TEXT_COLUMNS:
        if table not in names:
            continue
        report, updates = _scan_text_table(conn, table, column, key)
        reports.append(report)
        for key_value, updated in updates:
            conn.execute(
                f'UPDATE "{table}" SET "{column}" = ? WHERE "{key}" = ?',
                (updated, key_value),
            )
    if EXTENSION_TABLE in names:
        report, updates = _scan_extensions(conn)
        reports.append(report)
        for updated, question_id, namespace, ext_key in updates:
            conn.execute(
                f'UPDATE "{EXTENSION_TABLE}" SET "ext_value" = ? '
                'WHERE "question_id" = ? AND "namespace" = ? AND "ext_key" = ?',
                (updated, question_id, namespace, ext_key),
            )
    return tuple(reports)


def _validate(conn: sqlite3.Connection) -> None:
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v29 迁移后 integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v29 迁移后 foreign_key_check 异常：{violations[:5]}")


def _run(conn: sqlite3.Connection, body, version: int) -> None:
    previous_factory = conn.row_factory
    previous_isolation = conn.isolation_level
    conn.isolation_level = None
    try:
        conn.execute("BEGIN")
        try:
            body(conn)
            conn.execute("PRAGMA user_version = " + str(version))
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise RuntimeError(f"v29 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = previous_isolation
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v28 库升到 v29；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if version < VERSION - 1:
        raise RuntimeError(f"v29 迁移要求先升到 v28（当前 {version}）")
    if "stems" not in _table_names(conn):
        raise RuntimeError("v29 迁移找不到 stems，拒绝在坏库上动手")
    if conn.in_transaction:
        raise RuntimeError("v29 迁移需要不带事务的连接")

    backup = _backup(conn)
    started = time.perf_counter()
    outcome: dict[str, Any] = {}

    def body(active: sqlite3.Connection) -> None:
        reports = _rewrite_all(active)
        _validate(active)
        outcome["tables"] = reports

    _run(conn, body, VERSION)
    report = MigrationReport(
        version_from=version,
        tables=outcome["tables"],  # type: ignore[arg-type]
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        backup=str(backup) if backup else "",
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v29 → v28：只退回版本号；已规范的正文不逆向删点，真还原请用 ``.pre-v29.bak``。"""
    if conn.in_transaction:
        raise RuntimeError("v29 回滚需要不带事务的连接")
    _run(conn, lambda active: None, 28)


__all__ = [
    "BACKUP_SUFFIX", "EXTENSION_TABLE", "MigrationReport", "TEXT_COLUMNS",
    "TableReport", "VERSION", "last_report", "rollback", "upgrade",
]
