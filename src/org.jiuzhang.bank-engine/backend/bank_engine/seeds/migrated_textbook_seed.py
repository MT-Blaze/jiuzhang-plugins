"""人教A版高中数学 2019 五册骨架：数据在 ``migrated_textbook_seed.toml``。"""

from __future__ import annotations

from ._rows import load_tables

MIGRATED_BOOK_ROWS, MIGRATED_CHAPTER_ROWS = load_tables(
    "migrated_textbook_seed.toml", "books", "chapters"
)

__all__ = ["MIGRATED_BOOK_ROWS", "MIGRATED_CHAPTER_ROWS"]
