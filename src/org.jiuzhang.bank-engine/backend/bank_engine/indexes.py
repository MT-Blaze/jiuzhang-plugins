"""读路径补充索引：新库由 schema.sql 一次建好，存量库在首次连接时补齐。"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

INDEX_SQL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_questions_active_id "
    "ON questions (id) WHERE deleted_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_questions_difficulty_active "
    "ON questions (difficulty_id, id) WHERE deleted_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_questions_stem_active "
    "ON questions (stem_id, id) WHERE deleted_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_stems_format_active "
    "ON stems (format_id, id) WHERE deleted_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_stems_module_active "
    "ON stems (module_id, id) WHERE deleted_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_stems_inactive "
    "ON stems (id) WHERE deleted_at IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_question_knowledge_map_point_question "
    "ON question_knowledge_map (knowledge_point_id, question_id)",
    "CREATE INDEX IF NOT EXISTS ix_stem_exams_question_no "
    "ON stem_exams (question_no, stem_id)",
    "CREATE INDEX IF NOT EXISTS ix_question_extensions_ns_key_val "
    "ON question_extensions (namespace, ext_key, ext_value, question_id)",
)

_LOCK = threading.Lock()
_DONE: set[str] = set()


def ensure_indexes(conn: sqlite3.Connection) -> None:
    """每个库文件在每个进程内只补一次索引；表缺失时静默跳过（旧库半迁移）。"""
    path = ""
    try:
        for row in conn.execute("PRAGMA database_list"):
            if str(row[1]) == "main":
                path = str(row[2] or "")
                break
    except sqlite3.Error:
        return
    key = path or f"mem:{id(conn)}"
    if key in _DONE:
        return
    with _LOCK:
        if key in _DONE:
            return
        try:
            for statement in INDEX_SQL:
                conn.execute(statement)
            conn.commit()
        except sqlite3.Error:
            # 老库缺表 / 只读库：不因补索引打断读路径，查询仍能按原计划跑。
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        _DONE.add(key)


__all__ = ["INDEX_SQL", "ensure_indexes"]
