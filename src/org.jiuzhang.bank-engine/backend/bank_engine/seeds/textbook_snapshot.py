"""教材版本与册次出厂快照：数据在 ``textbook_snapshot.toml``（单一数据源）。"""

from __future__ import annotations

from ._rows import load_tables

SNAPSHOT_VERSION_ROWS, SNAPSHOT_BOOK_ROWS = load_tables(
    "textbook_snapshot.toml", "versions", "books"
)

__all__ = ["SNAPSHOT_BOOK_ROWS", "SNAPSHOT_VERSION_ROWS"]
