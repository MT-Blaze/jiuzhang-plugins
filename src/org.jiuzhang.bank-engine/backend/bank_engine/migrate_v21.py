"""引擎库 v20 → v21：模块字典按高考题型板块重做，教材抓来的知识点整体作废。

v21 是第一次「删数据」的迁移，口径写死在这里：
- dim_modules 的旧 18 行整体替换为 10 行（id 连续 1..10）。旧模块号与新板块不复用
  同一含义，所以先清 stems.module_id——旧标记留着只会把题错算到别的板块；
- 知识点字典与它的映射表全清：dim_knowledge_points / chapter_knowledge_map /
  knowledge_module_map。question_knowledge_map 与 knowledge_exam_map 的外键也指向
  知识点，必须一起归零，否则父行删不掉（这两张表通常本来就是 0 行，仍照实计数）；
- 教材结构（dim_textbook_chapters / dim_textbooks / dim_textbook_versions 等）一行不动。

删除前逐表称重并打印；迁移后按结构验收，任何一项不符整段回滚。
四律沿用 v20：先落 .pre-v21.bak、整段 SAVEPOINT、版本号最后才写、重复调用是空操作。
"""

from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

SAVEPOINT = "migrate_v21"
VERSION = 21
BACKUP_SUFFIX = ".pre-v21.bak"
SUBJECT_MATH_ID = 2
# 单批删除行数：整表大 DELETE 会落临时语句日志，受限环境里直接 CANTOPEN，故拆小批。
_DELETE_CHUNK = 300

# v21 冻结口径：与 bank_engine/seeds/module_seed.py 逐字一致（有单测交叉核对）。
# 迁移里的行元组不许再回头 import 种子，否则以后改种子会改写历史迁移的含义。
# id / code / name / sort_order / subject_id
MODULE_ROWS: tuple[tuple[int, str, str, int, int], ...] = (
    (1, "set_logic", "集合与常用逻辑用语", 1, SUBJECT_MATH_ID),
    (2, "function_derivative", "函数与导数", 2, SUBJECT_MATH_ID),
    (3, "trigonometry", "三角函数与解三角形", 3, SUBJECT_MATH_ID),
    (4, "plane_vector", "平面向量", 4, SUBJECT_MATH_ID),
    (5, "sequence", "数列", 5, SUBJECT_MATH_ID),
    (6, "inequality", "等式与不等式", 6, SUBJECT_MATH_ID),
    (7, "solid_geometry", "立体几何", 7, SUBJECT_MATH_ID),
    (8, "analytic_geometry", "解析几何", 8, SUBJECT_MATH_ID),
    (9, "probability_stats", "计数原理与概率统计", 9, SUBJECT_MATH_ID),
    (10, "complex_number", "复数", 10, SUBJECT_MATH_ID),
)
MODULE_COUNT = len(MODULE_ROWS)

# 先清从表再删父表：外键全是 RESTRICT，顺序错了会被库自己挡下来。
CLEAR_TABLES = (
    "chapter_knowledge_map",
    "knowledge_module_map",
    "knowledge_exam_map",
    "question_knowledge_map",
)
KNOWLEDGE_TABLE = "dim_knowledge_points"
# 教材结构只做「一行没丢」的对比尺，迁移绝不写它们。
WATCH_TABLES = (
    "dim_textbook_versions",
    "dim_textbooks",
    "dim_textbook_chapters",
)


@dataclass(frozen=True)
class MigrationReport:
    """一次 v21 迁移的账：删了多少、换了几行、教材结构有没有动。"""

    version_from: int
    deleted: dict[str, int] = field(default_factory=dict)
    stems_module_cleared: int = 0
    modules_before: int = 0
    modules_after: int = 0
    watch_before: dict[str, int] = field(default_factory=dict)
    watch_after: dict[str, int] = field(default_factory=dict)

    def lines(self) -> list[str]:
        out = [
            f"[v21] 起点版本 {self.version_from} → {VERSION}",
            f"[v21] dim_modules：删 {self.modules_before} 行 → 写 {self.modules_after} 行",
            f"[v21] stems.module_id 清空 {self.stems_module_cleared} 行",
        ]
        for table, count in self.deleted.items():
            out.append(f"[v21] {table}：删 {count} 行")
        for table in sorted(self.watch_after):
            before = self.watch_before.get(table)
            after = self.watch_after[table]
            kept = "保持不变" if before == after else f"{before} → {after}（异常）"
            out.append(f"[v21] {table}：{after} 行（{kept}）")
        return out


_last_report: MigrationReport | None = None


def last_report() -> MigrationReport | None:
    """最近一次真正执行过的迁移账目；幂等空跑不覆盖它。"""
    return _last_report


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])


def _watch_counts(conn: sqlite3.Connection, tables: set[str]) -> dict[str, int]:
    return {table: _count(conn, table) for table in WATCH_TABLES if table in tables}


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _backup(conn: sqlite3.Connection) -> Path | None:
    """进事务前落 <db>.pre-v21.bak；内存库跳过，已有备份不覆盖（幂等）。"""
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


def _clear_knowledge(conn: sqlite3.Connection, tables: set[str]) -> dict[str, int]:
    """先称重、再从表到父表逐张清空；返回每张表删前的行数。"""
    deleted = {
        table: _count(conn, table)
        for table in (*CLEAR_TABLES, KNOWLEDGE_TABLE)
        if table in tables
    }
    for table in CLEAR_TABLES:
        if table in tables:
            conn.execute("DELETE FROM " + table)
    if KNOWLEDGE_TABLE in tables:
        _delete_knowledge_rows(conn)
    return deleted


def _knowledge_depth_order(conn: sqlite3.Connection) -> list[int]:
    """按树深从深到浅排知识点 id：子行先删，父行的 ON DELETE RESTRICT 才不会挡路。

    不把 parent_id 统一置空来绕约束——同级同名的唯一索引会当场撞车；
    也不做自引用子查询的大 DELETE——单条语句过大时要落临时语句日志，
    在受限环境里会直接 SQLITE_CANTOPEN。这里只在 Python 里算深度，写库分批走。
    """
    parent = {
        int(row[0]): (int(row[1]) if row[1] is not None else None)
        for row in conn.execute("SELECT id, parent_id FROM " + KNOWLEDGE_TABLE)
    }
    depth: dict[int, int] = {}
    for point_id in parent:
        chain: list[int] = []
        current: int | None = point_id
        while current is not None and current not in depth:
            if len(chain) > len(parent):
                raise RuntimeError("知识点 parent_id 成环，v21 迁移放弃")
            chain.append(current)
            current = parent.get(current)
        level = depth.get(current, 0) if current is not None else 0
        for node in reversed(chain):
            level += 1
            depth[node] = level
    return sorted(parent, key=lambda point_id: (-depth[point_id], point_id))


def _delete_knowledge_rows(conn: sqlite3.Connection) -> None:
    order = _knowledge_depth_order(conn)
    for start in range(0, len(order), _DELETE_CHUNK):
        conn.executemany(
            "DELETE FROM " + KNOWLEDGE_TABLE + " WHERE id = ?",
            [(point_id,) for point_id in order[start:start + _DELETE_CHUNK]],
        )


def _clear_stem_modules(conn: sqlite3.Connection, tables: set[str]) -> int:
    """旧模块号不再指向同一件事：换字典前先把题干上的旧标记摘掉。"""
    if "stems" not in tables:
        return 0
    cursor = conn.execute("UPDATE stems SET module_id = NULL WHERE module_id IS NOT NULL")
    return int(cursor.rowcount if cursor.rowcount is not None else 0)


def _replace_modules(conn: sqlite3.Connection) -> int:
    if "dim_modules" not in _tables(conn):
        raise RuntimeError("v21 迁移缺 dim_modules 表：请先升到 v18")
    conn.execute("DELETE FROM dim_modules")
    conn.executemany(
        "INSERT INTO dim_modules (id, code, name, sort_order, subject_id) "
        "VALUES (?, ?, ?, ?, ?)",
        MODULE_ROWS,
    )
    return _count(conn, "dim_modules")


def _validate(
    conn: sqlite3.Connection,
    *,
    deleted: dict[str, int],
    watch_before: dict[str, int],
) -> None:
    rows = tuple(
        (int(row[0]), str(row[1]), str(row[2]), int(row[3]), int(row[4]))
        for row in conn.execute(
            "SELECT id, code, name, sort_order, subject_id FROM dim_modules ORDER BY id"
        )
    )
    if rows != MODULE_ROWS:
        raise RuntimeError(f"v21 模块字典不符：{rows}")
    tables = _tables(conn)
    for table in (*CLEAR_TABLES, KNOWLEDGE_TABLE):
        if table in tables and _count(conn, table):
            raise RuntimeError(f"v21 迁移后 {table} 仍有 {_count(conn, table)} 行")
    watch_after = _watch_counts(conn, tables)
    if watch_after != watch_before:
        raise RuntimeError(f"v21 迁移动了教材结构：{watch_before} → {watch_after}")
    if "stems" in tables:
        left = int(conn.execute(
            "SELECT COUNT(*) FROM stems WHERE module_id IS NOT NULL"
        ).fetchone()[0])
        if left:
            raise RuntimeError(f"v21 迁移后仍有 {left} 条题干挂着模块")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v21 迁移后 foreign_key_check 异常：{violations[:5]}")
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v21 迁移后 integrity_check 异常：{integrity}")
    if not deleted:
        raise RuntimeError("v21 迁移没称到任何待删行，口径可疑")


def _rollback(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("ROLLBACK TO " + SAVEPOINT)
        conn.execute("RELEASE " + SAVEPOINT)
    except sqlite3.Error:
        # 回滚本身失败时保留原始异常，别把现场盖掉。
        pass


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v20 库升到 v21；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if not conn.in_transaction:
        _backup(conn)
    was_in_transaction = conn.in_transaction
    conn.execute("SAVEPOINT " + SAVEPOINT)
    try:
        tables = _tables(conn)
        modules_before = _count(conn, "dim_modules") if "dim_modules" in tables else 0
        watch_before = _watch_counts(conn, tables)
        stems_cleared = _clear_stem_modules(conn, tables)
        deleted = _clear_knowledge(conn, tables)
        modules_after = _replace_modules(conn)
        _validate(conn, deleted=deleted, watch_before=watch_before)
        conn.execute(f"PRAGMA user_version = {VERSION}")
        conn.execute("RELEASE " + SAVEPOINT)
        if not was_in_transaction:
            conn.commit()
        report = MigrationReport(
            version_from=version,
            deleted=deleted,
            stems_module_cleared=stems_cleared,
            modules_before=modules_before,
            modules_after=modules_after,
            watch_before=watch_before,
            watch_after=_watch_counts(conn, _tables(conn)),
        )
        _last_report = report
        for line in report.lines():
            print(line, flush=True)
        return True
    except sqlite3.Error as exc:
        # 删数据的迁移不许被 builder 当成「库坏了」去重建：一律转 RuntimeError 中止，
        # 原库保持 v20（整段已回滚），由人看过 .pre-v21.bak 再决定下一步。
        _rollback(conn)
        raise RuntimeError(f"v21 迁移失败（已回滚，原库未动）：{exc}") from exc
    except BaseException:
        _rollback(conn)
        raise


__all__ = [
    "MODULE_COUNT",
    "MODULE_ROWS",
    "MigrationReport",
    "last_report",
    "upgrade",
]
