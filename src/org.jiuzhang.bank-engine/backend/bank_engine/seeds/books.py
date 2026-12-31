"""教材册 / 章节 / 知识点种子：单一数据源 ``books.toml`` → 关系行元组。

数据内容与顺序由原 ``seeds/books/book_*.py`` 等价合并而来；``parent_id = 0``
在 TOML 里表示无父级（None）。导入时校验册 / 章节的 ID、编码、同学科重名与父子归属。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

DATA_PATH = Path(__file__).with_name("books.toml")


def _load():
    with DATA_PATH.open("rb") as handle:
        payload = tomllib.load(handle)
    books: list[tuple[int, str, str, int, str, int, int]] = []
    chapters: list[tuple[int, str, str, int, int, int | None]] = []
    knowledge: list[tuple[int, str, str, int, int, int | None]] = []
    for item in payload["books"]:
        books.append((
            int(item["id"]), str(item["name"]), str(item["code"]),
            int(item["sort_order"]), str(item["publisher"]),
            int(item["subject_id"]), int(item["grade_id"]),
        ))
        for row in item["chapters"]:
            chapters.append((
                int(row[0]), str(row[1]), str(row[2]), int(row[3]),
                int(row[4]), None if int(row[5]) == 0 else int(row[5]),
            ))
        for row in item["knowledge"]:
            knowledge.append((
                int(row[0]), str(row[1]), str(row[2]), int(row[3]),
                int(row[4]), None if int(row[5]) == 0 else int(row[5]),
            ))
    return tuple(books), tuple(chapters), tuple(knowledge)


BOOK_ROWS, CHAPTER_ROWS, KNOWLEDGE_ROWS = _load()


def validate_book_rows() -> None:
    book_ids: set[int] = set()
    book_codes: set[str] = set()
    book_names: set[tuple[int, str]] = set()
    for book_id, name, code, _sort, _publisher, subject_id, _grade in BOOK_ROWS:
        if book_id in book_ids:
            raise ValueError(f"教材册 ID 重复：{book_id}")
        if code in book_codes:
            raise ValueError(f"教材册编码重复：{code}")
        if (subject_id, name) in book_names:
            raise ValueError(f"同学科教材册重名：{subject_id}/{name}")
        book_ids.add(book_id)
        book_codes.add(code)
        book_names.add((subject_id, name))

    chapter_ids: set[int] = set()
    chapter_codes: set[str] = set()
    chapter_book: dict[int, int] = {}
    chapter_siblings: set[tuple[int, int, str]] = set()
    for chapter_id, name, code, _sort, textbook_id, parent_id in CHAPTER_ROWS:
        if chapter_id in chapter_ids:
            raise ValueError(f"章节 ID 重复：{chapter_id}")
        if code in chapter_codes:
            raise ValueError(f"章节编码重复：{code}")
        if textbook_id not in book_ids:
            raise ValueError(f"章节 {chapter_id} 挂到不存在的教材册 {textbook_id}")
        if parent_id is not None:
            parent_book = chapter_book.get(parent_id)
            if parent_book is None:
                raise ValueError(f"章节 {chapter_id} 的父章节 {parent_id} 尚未登记")
            if parent_book != textbook_id:
                raise ValueError(f"章节 {chapter_id} 与父章节不属于同一册教材")
        key = (textbook_id, parent_id or 0, name)
        if key in chapter_siblings:
            raise ValueError(f"同册同父章节重名：{textbook_id}/{parent_id}/{name}")
        chapter_ids.add(chapter_id)
        chapter_codes.add(code)
        chapter_book[chapter_id] = textbook_id
        chapter_siblings.add(key)


validate_book_rows()

__all__ = ["BOOK_ROWS", "CHAPTER_ROWS", "DATA_PATH", "KNOWLEDGE_ROWS", "validate_book_rows"]
