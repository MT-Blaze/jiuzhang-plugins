"""旧大纲教材 ID（``tb_``）与 v2 教材主键的稳定换算。

旧引擎把教材 ID 定为 ``tb_`` + 名称 sha256 前 8 位；v2 用整数主键。
三个入口（教材清单 / 大纲树 / 工作区偏好）都走这一份换算与映射表，
避免同一本教材在不同页面对不上号。
"""

from __future__ import annotations

import hashlib
import sqlite3

CREATE_LEGACY_MAP = """
CREATE TABLE IF NOT EXISTS legacy_textbook_map (
    legacy_id   TEXT PRIMARY KEY,
    textbook_id INTEGER NOT NULL
                REFERENCES dim_textbooks(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (textbook_id)
)
"""


def legacy_id_for(name: str, textbook_id: int | None = None, attempt: int = 0) -> str:
    """名称摘要为主键；同名多册再按主键加盐，保证每本教材都有唯一旧 ID。

    第一轮（不加盐）与旧引擎 ``textbook_id_of(name)`` 完全一致，老工作区偏好
    ``tb_<hash>`` 能对上的仍是同一本；同名重复册次才用 ``name#id`` 的摘要。
    """
    seed = str(name or "")
    if textbook_id is not None and attempt:
        seed = f"{seed}\x1f{textbook_id}\x1f{attempt}"
    return "tb_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]


def ensure_mapping(conn: sqlite3.Connection) -> int:
    """补齐所有 v2 教材的旧 ID 映射，返回新补行数（同名册次逐本区分，不丢行）。"""
    rows = conn.execute("SELECT id, name FROM dim_textbooks ORDER BY id").fetchall()
    mapped = {
        str(row[0]): int(row[1])
        for row in conn.execute("SELECT legacy_id, textbook_id FROM legacy_textbook_map")
    }
    taken = dict(mapped)
    done = set(mapped.values())
    pending: list[tuple[str, int]] = []
    for row in rows:
        textbook_id = int(row[0])
        if textbook_id in done:
            continue
        attempt = 0
        while True:
            legacy_id = legacy_id_for(row[1], textbook_id, attempt)
            owner = taken.get(legacy_id)
            if owner is None or owner == textbook_id:
                break
            attempt += 1
        taken[legacy_id] = textbook_id
        pending.append((legacy_id, textbook_id))
    if pending:
        conn.executemany(
            "INSERT INTO legacy_textbook_map (legacy_id, textbook_id) VALUES (?, ?)",
            pending,
        )
    return len(pending)
