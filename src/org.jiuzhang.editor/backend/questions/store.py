"""题目仓储：契约校验、行 ↔ 标准结构转换与 SQLite 读写。

``jzo_plugin_sdk.questions`` 的校验与审计字段是唯一口径；本模块不另造字段规则。
"""

from __future__ import annotations

import copy
import sqlite3
from typing import Any

from jzo_plugin_sdk import wire
from jzo_plugin_sdk.contract import (
    DIFFICULTY_LEVELS,
    normalize_contract_version,
    normalize_difficulty,
)
from jzo_plugin_sdk.db import connect, transaction
from jzo_plugin_sdk.questions import (
    MAX_PAGE_SIZE,
    QuestionConflict,
    QuestionError,
    QuestionNotFound,
    QuestionValidationError,
    now_iso,
    prepare_new_question,
    validate_question,
)

JSON_FIELDS = {
    "options": "options_json",
    "answer": "answer_json",
    "tags": "tags_json",
    "taxonomy": "taxonomy_json",
    "source": "source_json",
    "images": "images_json",
    "extensions": "extensions_json",
}
COLUMN_ORDER = (
    "id",
    "schema_version",
    "type",
    "stem",
    "options_json",
    "answer_json",
    "solution",
    "difficulty",
    "tags_json",
    "taxonomy_json",
    "source_json",
    "images_json",
    "extensions_json",
    "status",
    "revision",
    "author",
    "created_at",
    "updated_at",
)
FILTER_FIELDS = {
    "type": ("single_choice", "multiple_choice", "fill_blank", "solution", "proof", "unknown"),
    "difficulty": DIFFICULTY_LEVELS,
    "status": ("draft", "published", "archived"),
}


def _encode_json(value: Any) -> str | None:
    if value is None:
        return None
    return wire.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _row_is_taken(con: sqlite3.Connection, question_id: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM questions WHERE id = ? UNION ALL SELECT 1 FROM question_tombstones WHERE id = ?",
        (question_id, question_id),
    ).fetchone()
    return row is not None


def _document_to_row(document: dict[str, Any]) -> dict[str, Any]:
    meta = document["meta"]
    row = {
        "id": document["id"],
        "schema_version": document["schema_version"],
        "type": document["type"],
        "stem": document["stem"],
        "solution": document.get("solution"),
        "difficulty": document["difficulty"],
        "status": meta["status"],
        "revision": int(meta["revision"]),
        "author": meta.get("author"),
        "created_at": meta["created_at"],
        "updated_at": meta["updated_at"],
    }
    for field, column in JSON_FIELDS.items():
        row[column] = _encode_json(document.get(field))
    return row


def _row_to_document(row: sqlite3.Row) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": row["schema_version"],
        "id": row["id"],
        "type": row["type"],
        "stem": row["stem"],
        "difficulty": row["difficulty"],
    }
    for field, column in JSON_FIELDS.items():
        raw = row[column]
        if raw is not None:
            document[field] = wire.loads(raw)
    if row["solution"] is not None:
        document["solution"] = row["solution"]

    meta: dict[str, Any] = {
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "revision": int(row["revision"]),
        "status": row["status"],
    }
    if row["author"] is not None:
        meta["author"] = row["author"]
    document["meta"] = meta
    return document


def create_question(payload: Any) -> dict[str, Any]:
    document = prepare_new_question(payload)
    validate_question(document)
    row = _document_to_row(document)

    with transaction() as con:
        if _row_is_taken(con, document["id"]):
            raise QuestionConflict(f"题目 ID {document['id']} 已存在或已被删除，按契约不得复用。")
        columns = ", ".join(COLUMN_ORDER)
        placeholders = ", ".join("?" for _ in COLUMN_ORDER)
        try:
            con.execute(
                f"INSERT INTO questions ({columns}) VALUES ({placeholders})",
                [row[column] for column in COLUMN_ORDER],
            )
        except sqlite3.IntegrityError as exc:
            raise QuestionConflict(f"题目 ID {document['id']} 已存在。") from exc
    return document


def get_question(question_id: str) -> dict[str, Any]:
    con = connect()
    try:
        row = con.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    finally:
        con.close()
    if row is None:
        raise QuestionNotFound(question_id)
    return _row_to_document(row)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_questions(
    *,
    page: int = 1,
    page_size: int = 20,
    search: str = "",
    question_type: str | None = None,
    difficulty: str | None = None,
    status: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    page = max(1, int(page))
    where: list[str] = []
    params: list[Any] = []

    if search:
        pattern = f"%{_escape_like(search)}%"
        where.append("(stem LIKE ? ESCAPE '\\' OR id = ?)")
        params.extend([pattern, search])
    for column, value in (
        ("type", question_type),
        ("difficulty", difficulty),
        ("status", status),
    ):
        if value:
            if column == "difficulty":
                value = normalize_difficulty(value)
            if value not in FILTER_FIELDS[column]:
                raise QuestionValidationError([f"{column}: 不支持的值 {value!r}"])
            where.append(f"{column} = ?")
            params.append(value)

    clause = f"WHERE {' AND '.join(where)}" if where else ""
    con = connect()
    try:
        total = int(
            con.execute(f"SELECT COUNT(*) FROM questions {clause}", params).fetchone()[0]
        )
        rows = con.execute(
            f"SELECT * FROM questions {clause} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            [*params, page_size, (page - 1) * page_size],
        ).fetchall()
    finally:
        con.close()
    return [_row_to_document(row) for row in rows], total


def replace_question(question_id: str, payload: Any) -> dict[str, Any]:
    current = get_question(question_id)
    if not isinstance(payload, dict):
        raise QuestionValidationError(["(root): 请求体必须是 JSON 对象"])

    document = copy.deepcopy(payload)
    if document.get("id") and document["id"] != question_id:
        raise QuestionValidationError(["id: 不允许通过更新修改题目 ID"])
    document["id"] = question_id
    document["schema_version"] = normalize_contract_version(
        document.get("schema_version") or current["schema_version"]
    )
    if "difficulty" in document:
        document["difficulty"] = normalize_difficulty(document["difficulty"])

    incoming_meta = document.get("meta")
    if incoming_meta is None:
        incoming_meta = {}
    if not isinstance(incoming_meta, dict):
        raise QuestionValidationError(["meta: 必须是对象"])

    expected = incoming_meta.get("revision")
    if expected is not None:
        try:
            expected_revision = int(expected)
        except (TypeError, ValueError) as exc:
            raise QuestionValidationError(["meta.revision: 必须是整数"]) from exc
        if expected_revision != current["meta"]["revision"]:
            raise QuestionConflict(
                f"版本冲突：当前 revision={current['meta']['revision']}，请求为 {expected_revision}。"
            )

    meta: dict[str, Any] = {
        "created_at": current["meta"]["created_at"],
        "updated_at": now_iso(),
        "revision": current["meta"]["revision"] + 1,
        "status": incoming_meta.get("status", current["meta"]["status"]),
    }
    if "author" in incoming_meta:
        meta["author"] = incoming_meta["author"]
    document["meta"] = meta

    validate_question(document)
    row = _document_to_row(document)
    assignments = ", ".join(f"{column} = ?" for column in COLUMN_ORDER if column != "id")
    values = [row[column] for column in COLUMN_ORDER if column != "id"]

    with transaction() as con:
        cursor = con.execute(f"UPDATE questions SET {assignments} WHERE id = ?", [*values, question_id])
        if cursor.rowcount == 0:
            raise QuestionNotFound(question_id)
    return document


def delete_question(question_id: str) -> None:
    timestamp = now_iso()
    with transaction() as con:
        cursor = con.execute("DELETE FROM questions WHERE id = ?", (question_id,))
        if cursor.rowcount == 0:
            raise QuestionNotFound(question_id)
        con.execute(
            "INSERT INTO question_tombstones (id, deleted_at) VALUES (?, ?) "
            "ON CONFLICT(id) DO UPDATE SET deleted_at = excluded.deleted_at",
            (question_id, timestamp),
        )
