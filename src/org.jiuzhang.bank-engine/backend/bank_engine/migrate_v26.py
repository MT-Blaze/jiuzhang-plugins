"""引擎库 v25 → v26：考点/考向字典整体下线。

删除四张表：

- ``question_exam_map``（题目—考点）
- ``knowledge_exam_map``（知识点—考点）
- ``dim_exam_points``（考点字典）
- ``exam_focus_nodes``（同步 / 一轮 / 二轮考点树）

``dim_knowledge_points`` 及知识点相关桥表保留不动。删表前按子表 → 父表顺序
执行，整段一个事务；任一步失败整段回滚，原库保持 v25。DDL 备份见
``jiuzhang-plugins/backups/exam-dict-drop-2026-12-09.sql``。
"""

from __future__ import annotations

import sqlite3

VERSION = 26
TABLES: tuple[str, ...] = (
    "question_exam_map",
    "knowledge_exam_map",
    "dim_exam_points",
    "exam_focus_nodes",
)


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v25 库升到 v26；重复调用是空操作。返回是否发生了变更。"""
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if version < VERSION - 1:
        raise RuntimeError(f"v26 迁移要求先升到 v25（当前 {version}）")
    if conn.in_transaction:
        raise RuntimeError("v26 迁移需要不带事务的连接")

    previous_factory = conn.row_factory
    conn.isolation_level = None
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN")
        try:
            for table in TABLES:
                conn.execute("DROP TABLE IF EXISTS " + table)
            # 保留项自检：知识点表必须还在，防止误删扩散。
            kept = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table'"
                " AND name = 'dim_knowledge_points'"
            ).fetchone()
            if kept is None:
                raise RuntimeError("v26 迁移后 dim_knowledge_points 不见了，已回滚")
            integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
            if integrity != ["ok"]:
                raise RuntimeError(f"v26 迁移后 integrity_check 异常：{integrity}")
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise RuntimeError(f"v26 迁移后 foreign_key_check 异常：{violations[:5]}")
            conn.execute("PRAGMA user_version = " + str(VERSION))
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise RuntimeError(f"v26 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = ""
        conn.row_factory = previous_factory
    print(f"[v26] 考点字典下线：已删除 {'、'.join(TABLES)}；user_version = {VERSION}", flush=True)
    return True


__all__ = ["TABLES", "VERSION", "upgrade"]
