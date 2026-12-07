"""引擎库 v24 → v25：百强中学一次性并入现成库，升级后自动出现。

之前老师得手跑 ``school_top100_import``；v25 起由本迁移代劳，口径一字不改：

1. **备份**：进事务前落 ``<db>.pre-v25.bak``（已有不覆盖，内存库跳过）。
2. **导入**：复用 ``school_top100.import_schools``——同一份 plan、同一个 code 算法、
   同一套 pinyin_store / regions 写入口，只做 INSERT OR IGNORE。全称已在、同校异写、
   同地区简称冲突的行照旧跳过，老师改过的行一个字节不动。
3. **不复活**：把建库种子那批的 (id, code) 指纹（``seeding.TOP100_BATCH``）交给导入；
   库里只要还留着其中一条，就说明这批曾经进过库，计划里缺的那些是老师删掉的，
   一律不补。整批 89 所全被删光时指纹失效，会重新导入一次——这是与 id 槽位绑定的
   已知边界，写在这里不藏着。
4. **单事务**：BEGIN → 导入 → 校验 → ``PRAGMA user_version = 25`` → COMMIT。
   任何一步不符整段回滚并抛 RuntimeError，绝不让 builder 当「库坏了」去重建整库。

回滚只有一条路：停服后把 ``.pre-v25.bak`` 拷回去。SQLite 没法把「刚被插进来的行」
与老师自己建的学校区分开，所以本模块不提供 DELETE 式 rollback。
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import pinyin_store, school_top100, seeding

VERSION = 25
BACKUP_SUFFIX = ".pre-v25.bak"
# 建库种子那批百强校的 (id, code) 指纹：判断「这批是否进过这个库」的唯一依据。
BATCH: tuple[tuple[int, str], ...] = seeding.TOP100_BATCH


@dataclass(frozen=True)
class MigrationReport:
    """一次 v25 迁移的账：起点版本、学校行数前后、新增 / 跳过、耗时、备份。"""

    version_from: int
    total_before: int
    total_after: int
    imported: school_top100.ImportReport
    elapsed_ms: float
    backup: str

    def reason_counts(self) -> dict[str, int]:
        """按原因归类跳过数：键是跳过原因里冒号前的那一段。"""
        counts: dict[str, int] = {}
        for row in self.imported.skipped:
            key = row.reason.split("：", 1)[0]
            counts[key] = counts.get(key, 0) + 1
        return counts

    def lines(self) -> list[str]:
        out = [f"[v25] 起点版本 {self.version_from} → {VERSION}"]
        counts = self.reason_counts()
        detail = "、".join(f"{key} {value}" for key, value in counts.items())
        out.append(
            f"[v25] 百强中学：新增 {self.imported.inserted_count}，"
            f"跳过 {self.imported.skipped_count}" + (f"（{detail}）" if detail else "")
        )
        out.append(f"[v25] 备份：{self.backup}")
        out.append(
            f"[v25] dim_schools：{self.total_before} → {self.total_after}，"
            f"耗时 {self.elapsed_ms:.0f} ms；user_version = {VERSION}"
        )
        return out

    def detail_lines(self) -> list[str]:
        """逐条跳过清单：现场核对「哪所学校因为什么没进来」时用。"""
        return [f"  - {row.name}：{row.reason}" for row in self.imported.skipped]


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
    """进事务前落 <db>.pre-v25.bak；内存库跳过，已有备份不覆盖（幂等）。"""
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


def _validate(
    conn: sqlite3.Connection,
    *,
    before: int,
    after: int,
    report: school_top100.ImportReport,
) -> None:
    """行数增量必须正好等于导入数；新插进来的行四个拼音列都得有值。"""
    added = after - before
    if added != report.inserted_count:
        raise RuntimeError(
            f"v25 迁移后 dim_schools 增量 {added} != 报告新增 {report.inserted_count}"
        )
    codes = [row.code for row in report.inserted]
    if codes:
        # 只查这次插进来的行：历史行缺拼音是别人的账，不该拦这次升级。
        marks = ",".join("?" * len(codes))
        left = int(
            conn.execute(
                "SELECT COUNT(*) FROM dim_schools WHERE code IN (" + marks + ") AND "
                + pinyin_store.SCHOOL_MISSING,
                codes,
            ).fetchone()[0]
        )
        if left:
            raise RuntimeError(f"v25 迁移后新插入的学校还有 {left} 行拼音为空")
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v25 迁移后 integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v25 迁移后 foreign_key_check 异常：{violations[:5]}")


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
            raise RuntimeError(f"v25 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = ""
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v24 库升到 v25；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if version < VERSION - 1:
        raise RuntimeError(f"v25 迁移要求先升到 v24（当前 {version}），不越级补学校")
    if conn.in_transaction:
        raise RuntimeError("v25 迁移需要不带事务的连接：导入与版本号要同一段事务")
    columns = _columns(conn, "dim_schools")
    if not columns:
        raise RuntimeError("v25 迁移找不到 dim_schools，拒绝在坏库上动手")
    absent = sorted(
        column
        for column in ("name", "short_name", "code", "region_id")
        + pinyin_store.SCHOOL_COLUMNS
        if column not in columns
    )
    if absent:
        raise RuntimeError(f"v25 迁移前 dim_schools 缺列：{absent}")
    backup = _backup(conn)
    outcome: dict[str, object] = {}

    def body(active: sqlite3.Connection) -> None:
        before = _count(active, "dim_schools")
        report = school_top100.import_schools(active, batch=BATCH)
        after = _count(active, "dim_schools")
        _validate(active, before=before, after=after, report=report)
        outcome.update(before=before, after=after, report=report)

    started = time.perf_counter()
    _run(conn, body, VERSION)
    elapsed = (time.perf_counter() - started) * 1000.0
    report = outcome["report"]
    migration = MigrationReport(
        version_from=version,
        total_before=int(outcome["before"]),  # type: ignore[arg-type]
        total_after=int(outcome["after"]),  # type: ignore[arg-type]
        imported=report,  # type: ignore[arg-type]
        elapsed_ms=elapsed,
        backup=str(backup) if backup is not None else "无（内存库跳过）",
    )
    _last_report = migration
    for line in migration.lines():
        print(line, flush=True)
    return True


__all__ = [
    "BACKUP_SUFFIX",
    "BATCH",
    "MigrationReport",
    "VERSION",
    "last_report",
    "upgrade",
]
