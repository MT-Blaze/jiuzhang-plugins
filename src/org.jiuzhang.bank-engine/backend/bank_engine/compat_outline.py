"""v2 教材/章节 → 旧大纲 ID 的兼容层（v26 后只保留教材版本清单与题量占位）。

旧大纲树 / 考点笔记 / 考点树接口已于 2026-12-15 随无前端入口功能整体退役；
v26 已删除考点表，题量统计恒为空。教材版本用 ``legacy_textbook_map`` 的
``tb_`` 前缀 ID，与工作区偏好同源。
"""

from __future__ import annotations

from typing import Any

from .compat_store import _session


def textbooks() -> list[dict[str, Any]]:
    """教材版本清单；默认标在「人教A版」第一条，没有就取第一条。"""
    with _session() as conn:
        versions = {
            int(row["id"]): str(row["name"])
            for row in conn.execute("SELECT id, name FROM dim_textbook_versions")
        }
        rows = conn.execute(
            "SELECT m.legacy_id, t.id, t.name, t.publisher, t.version_id"
            " FROM legacy_textbook_map m JOIN dim_textbooks t ON t.id = m.textbook_id"
            " ORDER BY t.sort_order, t.id"
        ).fetchall()
    items = [
        {
            "id": str(row["legacy_id"]),
            "name": str(row["name"]),
            "publisher": str(row["publisher"] or ""),
            "edition": versions.get(int(row["version_id"] or 0), ""),
            "is_default": False,
        }
        for row in rows
    ]
    if items:
        default = next(
            (item for item in items if "人教A" in item["name"] or "人教A" in item["edition"]),
            items[0],
        )
        default["is_default"] = True
    return items


def textbook_id_for(legacy_id: str) -> int | None:
    with _session() as conn:
        row = conn.execute(
            "SELECT textbook_id FROM legacy_textbook_map WHERE legacy_id = ?", (legacy_id,)
        ).fetchone()
    return int(row[0]) if row is not None else None


def group_counts() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """统计面板要的 (章节题量, 教材题量)：v26 考点表已删，题量口径恒为空。"""
    return [], []
