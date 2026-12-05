"""DAO 地基：连接、分片、字典映射与维度行装载。所有 SQL 只碰单表。"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import paths
from .models import ExamPoint, KnowledgePoint

ASSEMBLE_CHUNK = 300

# 空库首启并发读（看板/编辑器同开）会各自触发懒建库，.part 与 WAL/SHM 互删致
# database is locked；进程内串行化，双检避免热路径拿锁。
_BUILD_LOCK = threading.Lock()


class EngineNotReady(RuntimeError):
    pass


class QuestionNotFound(EngineNotReady):
    pass


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else paths.engine_db_path()
    if not path.is_file():
        with _BUILD_LOCK:
            if not path.is_file():
                from .builder import build_engine

                build_engine(db_path=path)
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """一次读写一个短连接：进 with 拿连接，退出即关，不把句柄漏给调用方。"""
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


def chunks(values: list[Any] | tuple[Any, ...], size: int = ASSEMBLE_CHUNK) -> Iterator[list[Any]]:
    for start in range(0, len(values), size):
        yield list(values[start:start + size])


def in_sql(column: str, values: list[Any]) -> tuple[str, list[Any]]:
    placeholders = ",".join("?" for _ in values)
    return column + " IN (" + placeholders + ")", list(values)


def load_rows_by_ids(
    conn: sqlite3.Connection,
    sql_prefix: str,
    ids: Iterable[int | str],
    *,
    key: str = "id",
) -> dict[Any, sqlite3.Row]:
    unique = list(dict.fromkeys(ids))
    found: dict[Any, sqlite3.Row] = {}
    for part in chunks(unique):
        clause, params = in_sql(key, part)
        sql = sql_prefix + " WHERE " + clause
        for row in conn.execute(sql, params):
            found[row[key]] = row
    return found


def dictionary_codes(conn: sqlite3.Connection) -> dict[str, dict[int, str]]:
    def load(table: str) -> dict[int, str]:
        return {int(row["id"]): str(row["code"]) for row in conn.execute(
            "SELECT id, code FROM " + table)}

    return {
        "subjects": load("dict_subjects"),
        "question_types": load("dict_question_types"),
        "difficulties": load("dict_difficulties"),
        "qualities": load("dict_question_qualities"),
    }


def dictionary_names(conn: sqlite3.Connection) -> dict[str, dict[int, str]]:
    def load(table: str) -> dict[int, str]:
        return {int(row["id"]): str(row["name"]) for row in conn.execute(
            "SELECT id, name FROM " + table)}

    return {
        "subjects": load("dict_subjects"),
        "grades": load("dict_grades"),
        "question_types": load("dict_question_types"),
        "difficulties": load("dict_difficulties"),
        "qualities": load("dict_question_qualities"),
    }


def load_exam_points(
    conn: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, ExamPoint]:
    rows = load_rows_by_ids(
        conn,
        "SELECT id, name, code, sort_order, subject_id, chapter_id, description "
        "FROM dim_exam_points",
        ids,
    )
    return {
        int(row["id"]): ExamPoint(
            id=int(row["id"]),
            name=str(row["name"]),
            code=str(row["code"]),
            sort_order=int(row["sort_order"]),
            subject_id=int(row["subject_id"]),
            chapter_id=None if row["chapter_id"] is None else int(row["chapter_id"]),
            description=None if row["description"] is None else str(row["description"]),
        )
        for row in rows.values()
    }


def load_knowledge_points(
    conn: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, KnowledgePoint]:
    rows = load_rows_by_ids(
        conn,
        "SELECT id, name, code, sort_order, subject_id, parent_id "
        "FROM dim_knowledge_points",
        ids,
    )
    return {
        int(row["id"]): KnowledgePoint(
            id=int(row["id"]),
            name=str(row["name"]),
            code=str(row["code"]),
            sort_order=int(row["sort_order"]),
            subject_id=int(row["subject_id"]),
            parent_id=None if row["parent_id"] is None else int(row["parent_id"]),
        )
        for row in rows.values()
    }
