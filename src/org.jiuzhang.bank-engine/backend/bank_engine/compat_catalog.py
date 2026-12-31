"""组卷筛选面板的级联目录：教材册次 → 章节 → 知识点，以及题型/难度/年级/模块。

只读单表与两张桥表的小查询，跨表在 Python 层组装：
- ``dim_textbooks`` 关联版本、年级（学段）；
- ``dim_textbook_chapters`` 用 ``parent_id`` 还原章 / 节；
- ``chapter_knowledge_map`` 给出章节下的知识点；
- ``dim_knowledge_points`` 是考点并集（v26 后由老师自建，可能为空）。

知识点即考点：没有主 / 辅角色列，任一关联命中即算。
"""

from __future__ import annotations

from typing import Any

from . import compat_cache, paths
from .compat_store import _session


def _rows(conn, sql: str, params: tuple | list = ()) -> list:
    try:
        return conn.execute(sql, params).fetchall()
    except Exception:  # noqa: BLE001 - 旧库缺表时按空目录处理，不拖垮筛选面板
        return []


def paper_catalog() -> dict[str, Any]:
    outer = compat_cache.file_signature(paths.engine_db_path())
    hit = compat_cache.get("catalog", (outer,))
    if hit is not None:
        return hit
    with _session() as conn:
        sig = compat_cache.signature(conn)
        if sig != outer:
            hit = compat_cache.get("catalog", (sig,))
            if hit is not None:
                return hit
        textbook_rows = _rows(
            conn,
            "SELECT t.id, t.name, t.code, t.volume_name, t.grade_id, t.subject_id, "
            "t.sort_order, g.name AS grade_name, g.stage AS stage, "
            "v.id AS version_id, v.name AS version_name "
            "FROM dim_textbooks t "
            "LEFT JOIN dict_grades g ON g.id = t.grade_id "
            "LEFT JOIN dim_textbook_versions v ON v.id = t.version_id "
            "ORDER BY COALESCE(t.sort_order, 0), t.id",
        )
        textbooks = [
            {
                "id": int(row["id"]),
                "name": str(row["name"] or ""),
                "code": str(row["code"] or ""),
                "volume_name": str(row["volume_name"] or ""),
                "grade_id": int(row["grade_id"]) if row["grade_id"] is not None else None,
                "grade_name": str(row["grade_name"] or ""),
                "stage": str(row["stage"] or ""),
                "version_id": int(row["version_id"]) if row["version_id"] is not None else None,
                "version_name": str(row["version_name"] or ""),
                "subject_id": int(row["subject_id"]) if row["subject_id"] is not None else None,
            }
            for row in textbook_rows
        ]
        chapter_rows = _rows(
            conn,
            "SELECT id, name, code, textbook_id, parent_id, sort_order "
            "FROM dim_textbook_chapters ORDER BY textbook_id, sort_order, id",
        )
        chapters = [
            {
                "id": int(row["id"]),
                "name": str(row["name"] or ""),
                "code": str(row["code"] or ""),
                "textbook_id": int(row["textbook_id"]),
                "parent_id": int(row["parent_id"]) if row["parent_id"] is not None else None,
            }
            for row in chapter_rows
        ]
        link_rows = _rows(
            conn,
            "SELECT chapter_id, knowledge_point_id FROM chapter_knowledge_map "
            "ORDER BY chapter_id, sort_order, knowledge_point_id",
        )
        chapter_knowledge = [
            {"chapter_id": int(row["chapter_id"]), "point_id": int(row["knowledge_point_id"])}
            for row in link_rows
        ]
        point_rows = _rows(
            conn,
            "SELECT id, code, name, parent_id, subject_id, sort_order "
            "FROM dim_knowledge_points ORDER BY sort_order, id",
        )
        knowledge = [
            {
                "id": int(row["id"]),
                "code": str(row["code"] or ""),
                "name": str(row["name"] or ""),
                "parent_id": int(row["parent_id"]) if row["parent_id"] is not None else None,
                "subject_id": int(row["subject_id"]) if row["subject_id"] is not None else None,
            }
            for row in point_rows
        ]
        types = [
            {"value": str(row["code"]), "label": str(row["name"])}
            for row in _rows(
                conn, "SELECT code, name FROM dict_question_types ORDER BY sort_order, id"
            )
        ]
        difficulties = [
            {"value": str(row["code"]), "label": str(row["name"])}
            for row in _rows(
                conn, "SELECT code, name FROM dict_difficulties ORDER BY sort_order, id"
            )
        ]
        grades = [
            {"value": str(row["name"]), "label": str(row["name"]), "stage": str(row["stage"] or "")}
            for row in _rows(
                conn, "SELECT name, stage FROM dict_grades ORDER BY sort_order, id"
            )
        ]
        modules = [
            {"id": int(row["id"]), "code": str(row["code"] or ""), "name": str(row["name"] or "")}
            for row in _rows(
                conn,
                "SELECT id, code, name FROM dim_modules ORDER BY sort_order, id",
            )
        ]
        result = {
            "textbooks": textbooks,
            "chapters": chapters,
            "chapter_knowledge": chapter_knowledge,
            "knowledge": knowledge,
            "types": types,
            "difficulties": difficulties,
            "grades": grades,
            "modules": modules,
        }
        compat_cache.put("catalog", (sig,), result)
        if sig != outer:
            compat_cache.put("catalog", (outer,), result)
        return result


__all__ = ["paper_catalog"]
