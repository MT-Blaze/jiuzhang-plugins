"""v2 兼容层的统计、看板、待审概览与查重快照。

口径逐条对齐旧 core-bank：看板四数、逐日补零热力图、审核标记分组、
以及查重比需要的「主库行快照」（答案给存储文本，配图仍在 extensions 里）。
v18 起题型/模块直接查 ``stems``，难度与问法查 ``questions``；不再有
任何预聚合统计表可依赖，计数一律现场聚合。
"""

from __future__ import annotations

import ast
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from . import compat_doc, compat_ext, compat_outline
from .compat_store import _document, _session, connect

LOCAL_TZ = timezone(timedelta(hours=8))
MAX_SEARCH = 100


def _today() -> str:
    return datetime.now(LOCAL_TZ).date().isoformat()


def _grouped(rows: list[tuple[Any, Any]]) -> list[dict[str, Any]]:
    return [{"id": str(key or ""), "name": str(name or ""), "count": int(count)}
            for key, name, count in rows]


def _codes(conn: sqlite3.Connection, table: str) -> dict[int, str]:
    return {int(row["id"]): str(row["code"]) for row in conn.execute(
        "SELECT id, code FROM " + table)}


def stats() -> dict[str, Any]:
    with _session() as conn:
        total = int(conn.execute(
            "SELECT COUNT(*) FROM questions WHERE deleted_at IS NULL"
        ).fetchone()[0])
        grades = _grouped([
            (row["ext_value"], row["ext_value"], int(row["n"]))
            for row in conn.execute(
                "SELECT ext_value, COUNT(DISTINCT question_id) AS n"
                " FROM question_extensions WHERE namespace = ? AND ext_key = 'grade'"
                " GROUP BY ext_value ORDER BY n DESC, ext_value LIMIT 40",
                (compat_ext.EXT_GRADE_KEY,),
            )
        ])
        difficulty = _codes(conn, "dict_difficulties")
        difficulties = _grouped([
            (difficulty.get(int(row[0]), ""), difficulty.get(int(row[0]), ""), int(row[1]))
            for row in conn.execute(
                "SELECT difficulty_id, COUNT(*) FROM questions WHERE deleted_at IS NULL"
                " GROUP BY difficulty_id ORDER BY 2 DESC LIMIT 40"
            )
        ])
        type_rows: list[dict[str, Any]] = []
        if compat_doc.has_stems(conn):
            types = _codes(conn, "dict_question_types")
            type_rows = _grouped([
                (types.get(int(row[0]), ""), types.get(int(row[0]), ""), int(row[1]))
                for row in conn.execute(
                    "SELECT s.format_id, COUNT(*) FROM questions q"
                    " JOIN stems s ON s.id = q.stem_id"
                    " WHERE q.deleted_at IS NULL AND s.deleted_at IS NULL"
                    " GROUP BY s.format_id ORDER BY 2 DESC LIMIT 40"
                )
            ])
    chapters, textbooks = compat_outline.group_counts()
    return {
        "total": total,
        "grades": grades,
        "difficulties": difficulties,
        "types": type_rows,
        "chapters": chapters,
        "textbooks": textbooks,
    }


def dashboard_stats() -> dict[str, Any]:
    today = _today()
    with _session() as conn:
        total = int(conn.execute(
            "SELECT COUNT(*) FROM questions WHERE deleted_at IS NULL"
        ).fetchone()[0])
        today_added = int(conn.execute(
            "SELECT COUNT(*) FROM questions WHERE deleted_at IS NULL"
            " AND substr(created_at, 1, 10) = ?", (today,)
        ).fetchone()[0])
        pending = int(conn.execute(
            "SELECT COUNT(DISTINCT question_id) FROM question_extensions"
            " WHERE namespace = ? AND ext_key LIKE 'flags.%'",
            (compat_ext.EXT_MIGRATION_KEY,),
        ).fetchone()[0])
        rows = conn.execute(
            "SELECT * FROM questions WHERE deleted_at IS NULL"
            " ORDER BY created_at DESC, id DESC LIMIT 5"
        ).fetchall()
        recent = compat_doc.assemble(conn, rows)
    return {
        "date": today,
        "total_questions": total,
        "today_added": today_added,
        "pending_review": pending,
        "stored_total": total - pending,
        "recent": [
            {
                "id": item["id"],
                "type": item["type"],
                "difficulty": item["difficulty"],
                "stem": str(item["stem"])[:80],
                "created_at": item["meta"]["created_at"],
                # v18 只读透传：模块 / 卷别 / 引用次数 / 题源在 extensions 回显命名空间里，
                # 看板原样带出，由前端「先读根部、读不到再读 extensions」。
                "extensions": item.get("extensions") or {},
            }
            for item in recent
        ],
    }


def daily_counts(days: int = 365) -> list[dict[str, Any]]:
    days = max(1, min(int(days), 3650))
    start = datetime.now(LOCAL_TZ).date() - timedelta(days=days - 1)
    with _session() as conn:
        rows = conn.execute(
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS count FROM questions"
            " WHERE deleted_at IS NULL AND substr(created_at, 1, 10) >= ? GROUP BY day",
            (start.isoformat(),),
        ).fetchall()
    counts = {str(row["day"]): int(row["count"]) for row in rows}
    return [
        {"date": (start + timedelta(days=offset)).isoformat(),
         "count": counts.get((start + timedelta(days=offset)).isoformat(), 0)}
        for offset in range(days)
    ]


def review_summary() -> dict[str, Any]:
    with _session() as conn:
        total = int(conn.execute(
            "SELECT COUNT(DISTINCT question_id) FROM question_extensions"
            " WHERE namespace = ? AND ext_key LIKE 'flags.%'",
            (compat_ext.EXT_MIGRATION_KEY,),
        ).fetchone()[0])
        rows = conn.execute(
            "SELECT ext_value AS name, COUNT(DISTINCT question_id) AS count"
            " FROM question_extensions WHERE namespace = ? AND ext_key LIKE 'flags.%'"
            " GROUP BY ext_value ORDER BY count DESC, name ASC",
            (compat_ext.EXT_MIGRATION_KEY,),
        ).fetchall()
    return {
        "total": total,
        "flags": [{"name": str(row["name"]), "count": int(row["count"])} for row in rows],
        "known_flags": list(compat_ext.REVIEW_FLAGS),
    }


def metadata() -> dict[str, Any]:
    with _session() as conn:
        rows = conn.execute("SELECT key, value FROM bank_meta").fetchall()
    result: dict[str, Any] = {}
    for row in rows:
        try:
            result[str(row["key"])] = ast.literal_eval(str(row["value"]))
        except (ValueError, SyntaxError, TypeError):
            result[str(row["key"])] = str(row["value"])
    return result


def set_metadata(values: dict[str, Any]) -> None:
    with _session() as conn:
        for key, value in values.items():
            conn.execute(
                "INSERT INTO bank_meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(key), repr(value)),
            )
        conn.commit()


def _answer_text(document: dict[str, Any]) -> str:
    answer = document.get("answer")
    if not isinstance(answer, dict):
        return ""
    if answer.get("kind") == "choice":
        return ",".join(str(item) for item in (answer.get("choice_keys") or []))
    return str(answer.get("content") or answer.get("final") or "")


def _extensions_row(document: dict[str, Any]) -> dict[str, Any]:
    extensions = dict(document.get("extensions") or {})
    images = document.get("images")
    if images:
        extensions[compat_ext.EXT_IMAGES_KEY] = {"images": images}
    return extensions


def bank_rows_snapshot() -> list[dict[str, Any]]:
    """查重快照：契约装配后的轻行，答案给存储文本，配图/年级仍在 extensions。"""
    with _session() as conn:
        rows = conn.execute(
            "SELECT * FROM questions WHERE deleted_at IS NULL ORDER BY id"
        ).fetchall()
        documents = compat_doc.assemble(conn, rows)
    return [
        {
            "id": item["id"],
            "type": item["type"],
            "stem": item["stem"],
            "options": item.get("options") or [],
            "extensions": _extensions_row(item),
            "answer": _answer_text(item),
            "solution": item.get("solution") or "",
            "difficulty": item.get("difficulty") or "",
        }
        for item in documents
    ]


def bank_rows_for_candidates() -> list[dict[str, Any]]:
    return bank_rows_snapshot()


def question_flags(question_id: str) -> list[str]:
    with _session() as conn:
        _document(conn, question_id)
        return compat_ext.flags_of(conn, question_id)


def set_question_flags(question_id: str, flags: list[str]) -> list[str]:
    """合并打进新标记（不清旧标记）；未知标记直接拒。"""
    unknown = [item for item in flags if item not in compat_ext.REVIEW_FLAGS]
    if unknown:
        raise ValueError(f"未知审核标记：{', '.join(map(repr, unknown))}")
    with _session() as conn:
        _document(conn, question_id)
        current = compat_ext.flags_of(conn, question_id)
        merged = list(dict.fromkeys([*current, *flags]))
        compat_ext.replace_namespace(
            conn, question_id, compat_ext.EXT_MIGRATION_KEY, {"flags": merged}
        )
        conn.commit()
    return merged
