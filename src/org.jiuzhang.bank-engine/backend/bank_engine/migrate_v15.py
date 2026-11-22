"""引擎库 v14 → v15：契约 2.0 的审核字段、扩展关系表与教材旧 ID 映射落地。

v15 把旧 core-bank 引擎真正退役所需的四类事实搬进 v2：
- ``questions`` 增加 status / revision / author / schema_version 四列；
- 新增 ``question_extensions``（按命名空间 + 点分叶子逐行展开，不用 JSON 文本列）；
- 新增 ``legacy_textbook_map``（``tb_`` 旧 ID → v2 整数主键）；
- 新增 ``bank_meta``（导入来源等键值信息），并补契约六型与「未分学科」字典行。

迁移三律：幂等（表存在/列存在都跳过）、整段可回滚（SAVEPOINT）、版本最后才写。
"""

from __future__ import annotations

import sqlite3

from . import legacy_textbook
from .seeds.curriculum import QUESTION_TYPE_ROWS, SUBJECT_ROWS

NEW_QUESTION_COLUMNS = (
    ("status", "TEXT NOT NULL DEFAULT 'published' "
               "CHECK (status IN ('draft', 'published', 'archived'))"),
    ("revision", "INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1)"),
    ("author", "TEXT"),
    ("schema_version", "TEXT"),
)

CREATE_EXTENSIONS = """
CREATE TABLE IF NOT EXISTS question_extensions (
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    namespace   TEXT NOT NULL,
    ext_key     TEXT NOT NULL,
    ext_type    TEXT NOT NULL
                CHECK (ext_type IN ('str', 'int', 'float', 'bool', 'null', 'dict', 'list')),
    ext_value   TEXT,
    PRIMARY KEY (question_id, namespace, ext_key)
)
"""
CREATE_EXTENSIONS_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_question_extensions_ns_key "
    "ON question_extensions (namespace, ext_key)"
)
CREATE_META = (
    "CREATE TABLE IF NOT EXISTS bank_meta ("
    " key TEXT PRIMARY KEY, value TEXT NOT NULL)"
)


def _add_columns(conn: sqlite3.Connection) -> None:
    names = {str(row[1]) for row in conn.execute("PRAGMA table_info(questions)")}
    for name, ddl in NEW_QUESTION_COLUMNS:
        if name not in names:
            conn.execute(f"ALTER TABLE questions ADD COLUMN {name} {ddl}")
    conn.execute("UPDATE questions SET status = 'published' WHERE status IS NULL OR status = ''")
    conn.execute("UPDATE questions SET revision = 1 WHERE revision IS NULL OR revision < 1")


def _add_dictionaries(conn: sqlite3.Connection) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO dict_subjects (id, code, name, sort_order) VALUES (?, ?, ?, ?)",
        tuple((row[0], row[1], row[2], row[0]) for row in SUBJECT_ROWS),
    )
    conn.executemany(
        "INSERT OR IGNORE INTO dict_question_types (id, code, name, sort_order) "
        "VALUES (?, ?, ?, ?)",
        tuple(QUESTION_TYPE_ROWS),
    )


def upgrade(conn: sqlite3.Connection) -> int:
    """把 v14 库升到 v15；重复调用是空操作。返回补充的教材映射行数。"""
    was_in_transaction = conn.in_transaction
    conn.execute("SAVEPOINT migrate_v15")
    try:
        _add_columns(conn)
        conn.execute(CREATE_EXTENSIONS)
        conn.execute(CREATE_EXTENSIONS_INDEX)
        conn.execute(CREATE_META)
        conn.execute(legacy_textbook.CREATE_LEGACY_MAP)
        _add_dictionaries(conn)
        added = legacy_textbook.ensure_mapping(conn)
        conn.execute("PRAGMA user_version = 15")
        conn.execute("RELEASE migrate_v15")
        if not was_in_transaction:
            conn.commit()
        return added
    except BaseException:
        conn.execute("ROLLBACK TO migrate_v15")
        conn.execute("RELEASE migrate_v15")
        raise
