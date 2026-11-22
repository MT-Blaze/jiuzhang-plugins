"""v2 教材/章节/考向 → 旧大纲树 ID 的兼容层。

旧树节点 ID 固定 13 位：``tp_bo``/``tp_ch``/``tp_se`` + 8 位整数；
考向直接用 v2 的 ``dim_exam_directions.code``（本来就是 ``tp_kx`` + 8 位）。
教材版本用 ``legacy_textbook_map`` 的 ``tb_`` 前缀 ID，与工作区偏好同源。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from jzo_plugin_sdk.errors import BankNotFound

from .compat_store import _session

MAX_SEARCH_NODES = 100


def _node_id(prefix: str, value: int) -> str:
    return f"tp_{prefix}{value:08d}"


def _parse(node_id: str) -> tuple[str, int | str] | None:
    if len(node_id) != 13 or not node_id.startswith("tp_"):
        return None
    prefix = node_id[3:5]
    if prefix not in ("bo", "ch", "se", "kx"):
        return None
    value = node_id[5:]
    # 旧库考向编码是 8 位十六进制，只能按编码查；册/章/节仍是 v15 数字 ID。
    if prefix == "kx":
        return prefix, value
    if not value.isdigit():
        return None
    return prefix, int(value)


class _Tree:
    """一次读到内存的维度快照：书、章、考向、题量与路径。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.books = {
            int(row["id"]): str(row["name"])
            for row in conn.execute("SELECT id, name FROM dim_textbooks")
        }
        self.legacy = {
            int(row["textbook_id"]): str(row["legacy_id"])
            for row in conn.execute(
                "SELECT textbook_id, legacy_id FROM legacy_textbook_map"
            )
        }
        self.chapters = {
            int(row["id"]): row
            for row in conn.execute(
                "SELECT id, name, parent_id, textbook_id, sort_order"
                " FROM dim_textbook_chapters"
            )
        }
        self.directions = [
            row for row in conn.execute(
                "SELECT id, code, name, chapter_id FROM dim_exam_directions"
            )
        ]
        self.mounted: dict[int, set[str]] = {}
        for row in conn.execute(
            "SELECT exam_direction_id, question_id FROM question_exam_map"
        ):
            self.mounted.setdefault(int(row[0]), set()).add(str(row[1]))
        self.by_chapter: dict[int, list[sqlite3.Row]] = {}
        for row in self.directions:
            if row["chapter_id"] is not None:
                self.by_chapter.setdefault(int(row["chapter_id"]), []).append(row)

    def book_node_id(self, book_id: int) -> str:
        return _node_id("bo", book_id)

    def chapter_node_id(self, chapter_id: int) -> str:
        row = self.chapters[chapter_id]
        return _node_id("ch" if row["parent_id"] is None else "se", chapter_id)

    def chapter_path(self, chapter_id: int) -> str:
        row = self.chapters[chapter_id]
        parts = [self.book_node_id(int(row["textbook_id"])), self.chapter_node_id(chapter_id)]
        parent = row["parent_id"]
        while parent is not None and int(parent) in self.chapters:
            parent_row = self.chapters[int(parent)]
            parts.insert(1, self.chapter_node_id(int(parent)))
            parent = parent_row["parent_id"]
        return "/".join(parts)

    def direction_path(self, row: sqlite3.Row) -> str:
        if row["chapter_id"] is None:
            return str(row["code"])
        return self.chapter_path(int(row["chapter_id"])) + "/" + str(row["code"])

    def child_chapters(self, parent: int | None, *, textbook_id: int | None = None
                       ) -> list[sqlite3.Row]:
        return [
            row for row in self.chapters.values()
            if (row["parent_id"] is None if parent is None else
                row["parent_id"] is not None and int(row["parent_id"]) == parent)
            and (textbook_id is None or int(row["textbook_id"]) == textbook_id)
        ]

    def subtree(self, chapter_id: int) -> set[int]:
        """章节子树内所有考向 id。"""
        row = self.chapters.get(chapter_id)
        if row is None:
            return set()
        book_id = int(row["textbook_id"])
        ids: set[int] = set()
        stack = [chapter_id]
        while stack:
            current = stack.pop()
            ids.update(int(item["id"]) for item in self.by_chapter.get(current, []))
            stack.extend(int(child) for child, item in self.chapters.items()
                         if item["parent_id"] is not None
                         and int(item["parent_id"]) == current)
        # 只看同书子树，避免跨书串挂
        if book_id not in self.books:
            return set()
        return ids

    def count(self, direction_ids: set[int]) -> int:
        mounted: set[str] = set()
        for item in direction_ids:
            mounted |= self.mounted.get(item, set())
        return len(mounted)

    def book_count(self, book_id: int) -> int:
        return self.count({
            int(row["id"]) for row in self.directions
            if row["chapter_id"] is not None
            and int(self.chapters[int(row["chapter_id"])]["textbook_id"]) == book_id
        })


def _row(node_id: str, parent_id: str | None, textbook_id: str | None, name: str,
         layer: str, path: str, sort_order: int, has_children: bool,
         question_count: int) -> dict[str, Any]:
    return {
        "id": node_id,
        "parent_id": parent_id,
        "textbook_id": textbook_id,
        "name": name,
        "layer": layer,
        "path": path,
        "sort_order": sort_order,
        "status": "active",
        "has_children": has_children,
        "question_count": question_count,
        "note_count": 0,
    }


def _book(tree: _Tree, book_id: int) -> dict[str, Any]:
    node_id = tree.book_node_id(book_id)
    return _row(node_id, None, tree.legacy.get(book_id), tree.books[book_id],
                "textbook", node_id, 0,
                bool(tree.child_chapters(None, textbook_id=book_id)),
                tree.book_count(book_id))


def _chapter(tree: _Tree, chapter_id: int) -> dict[str, Any]:
    row = tree.chapters[chapter_id]
    top = row["parent_id"] is None
    parent_id = (tree.book_node_id(int(row["textbook_id"])) if top
                 else tree.chapter_node_id(int(row["parent_id"])))
    children = bool(tree.child_chapters(chapter_id)
                    or tree.by_chapter.get(chapter_id))
    return _row(tree.chapter_node_id(chapter_id), parent_id, None, str(row["name"]),
                "chapter" if top else "section", tree.chapter_path(chapter_id),
                int(row["sort_order"]), children, tree.count(tree.subtree(chapter_id)))


def _direction(tree: _Tree, row: sqlite3.Row, parent_id: str) -> dict[str, Any]:
    return _row(str(row["code"]), parent_id, None, str(row["name"]), "topic",
                tree.direction_path(row), 0, False,
                len(tree.mounted.get(int(row["id"]), set())))


def _children(tree: _Tree, parent_id: str) -> list[dict[str, Any]]:
    parsed = _parse(parent_id)
    if parsed is None:
        raise BankNotFound(f"大纲里没有节点 {parent_id}")
    prefix, value = parsed
    if prefix == "kx":
        return []
    if prefix == "bo":
        if value not in tree.books:
            raise BankNotFound(f"大纲里没有节点 {parent_id}")
        rows = sorted(tree.child_chapters(None, textbook_id=value),
                      key=lambda item: (item["sort_order"], item["name"]))
        return [_chapter(tree, int(row["id"])) for row in rows]
    if value not in tree.chapters:
        raise BankNotFound(f"大纲里没有节点 {parent_id}")
    if prefix == "ch":
        rows = sorted(tree.child_chapters(value),
                      key=lambda item: (item["sort_order"], item["name"]))
        return [_chapter(tree, int(row["id"])) for row in rows]
    rows = sorted(tree.by_chapter.get(value, []), key=lambda item: str(item["name"]))
    return [_direction(tree, row, parent_id) for row in rows]


def _search(tree: _Tree, term: str, book_filter: int | None) -> list[dict[str, Any]]:
    like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    result: list[dict[str, Any]] = []
    for row in tree.chapters.values():
        if term not in str(row["name"]):
            continue
        if book_filter is not None and int(row["textbook_id"]) != book_filter:
            continue
        result.append(_chapter(tree, int(row["id"])))
    for row in tree.directions:
        if term not in str(row["name"]):
            continue
        book_id = None
        if row["chapter_id"] is not None:
            book_id = int(tree.chapters[int(row["chapter_id"])]["textbook_id"])
        if book_filter is not None and book_id not in (None, book_filter):
            continue
        parent = (tree.chapter_node_id(int(row["chapter_id"]))
                  if row["chapter_id"] is not None else "")
        result.append(_direction(tree, row, parent))
    return result[:MAX_SEARCH_NODES]


def textbooks() -> list[dict[str, Any]]:
    """教材版本清单；默认标在「人教A版」第一条，没有就取第一条。"""
    with _session() as conn:
        versions = {
            int(row["id"]): str(row["name"])
            for row in conn.execute("SELECT id, name FROM dim_textbook_versions")
        }
        rows = conn.execute(
            "SELECT m.legacy_id, t.id, t.name, t.publisher, t.version_id"
            " FROM legacy_textbook_map m JOIN dim_textbooks t ON t.id = m.textbook_id"
            " ORDER BY t.sort_order, t.id"
        ).fetchall()
    items = [
        {
            "id": str(row["legacy_id"]),
            "name": str(row["name"]),
            "publisher": str(row["publisher"] or ""),
            "edition": versions.get(int(row["version_id"] or 0), ""),
            "is_default": False,
        }
        for row in rows
    ]
    if items:
        default = next(
            (item for item in items if "人教A" in item["name"] or "人教A" in item["edition"]),
            items[0],
        )
        default["is_default"] = True
    return items


def default_textbook_id() -> str:
    return next((str(item["id"]) for item in textbooks() if item["is_default"]), "")


def textbook_id_for(legacy_id: str) -> int | None:
    with _session() as conn:
        row = conn.execute(
            "SELECT textbook_id FROM legacy_textbook_map WHERE legacy_id = ?", (legacy_id,)
        ).fetchone()
    return int(row[0]) if row is not None else None


def topics(*, parent_id: str = "", search: str = "", textbook_id: str = "") -> list[dict[str, Any]]:
    term = str(search or "").strip()[:100]
    with _session() as conn:
        tree = _Tree(conn)
        book_filter = textbook_id_for(textbook_id) if textbook_id else None
        if textbook_id and book_filter is None:
            raise BankNotFound(f"教材版本 {textbook_id} 不存在")
        if term:
            return _search(tree, term, book_filter)
        if parent_id:
            return _children(tree, parent_id)
        return [
            _book(tree, book_id) for book_id in sorted(tree.books)
            if book_filter is None or book_id == book_filter
        ]


def topic_notes(topic_id: str) -> dict[str, Any]:
    parsed = _parse(topic_id)
    if parsed is None:
        raise BankNotFound(f"大纲里没有节点 {topic_id}")
    with _session() as conn:
        if parsed[0] == "kx":
            row = conn.execute(
                "SELECT code, name FROM dim_exam_directions WHERE code = ?", (topic_id,)
            ).fetchone()
            if row is not None:
                return {"topic": {"id": str(row["code"]), "name": str(row["name"]),
                                  "path": str(row["code"]), "status": "active"}, "notes": []}
        elif parsed[0] in ("ch", "se"):
            row = conn.execute(
                "SELECT id, name FROM dim_textbook_chapters WHERE id = ?", (parsed[1],)
            ).fetchone()
            if row is not None:
                return {"topic": {"id": topic_id, "name": str(row["name"]),
                                  "path": topic_id, "status": "active"}, "notes": []}
    raise BankNotFound(f"大纲里没有节点 {topic_id}")


def direction_ids_under(conn: sqlite3.Connection, node_id: str) -> list[int]:
    """把册/章/节/考向节点展开成考向 id 列表；未知节点抛 BankNotFound。"""
    parsed = _parse(node_id)
    if parsed is None:
        raise BankNotFound(f"大纲里没有节点 {node_id}")
    prefix, value = parsed
    if prefix == "kx":
        row = conn.execute(
            "SELECT id FROM dim_exam_directions WHERE code = ?", (node_id,)
        ).fetchone()
        if row is None:
            raise BankNotFound(f"大纲里没有节点 {node_id}")
        return [int(row[0])]
    tree = _Tree(conn)
    if prefix == "bo":
        if value not in tree.books:
            raise BankNotFound(f"大纲里没有节点 {node_id}")
        return [
            int(row["id"]) for row in tree.directions
            if row["chapter_id"] is not None
            and int(tree.chapters[int(row["chapter_id"])]["textbook_id"]) == value
        ]
    if value not in tree.chapters:
        raise BankNotFound(f"大纲里没有节点 {node_id}")
    return sorted(tree.subtree(value))


def group_counts() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """统计面板要的 (章节题量, 教材题量)，口径与大纲子树一致。"""
    with _session() as conn:
        tree = _Tree(conn)
        chapters = []
        for chapter_id, row in tree.chapters.items():
            count = tree.count(tree.subtree(chapter_id))
            if count:
                chapters.append({"id": tree.chapter_node_id(chapter_id),
                                 "name": str(row["name"]), "count": count})
        books = [
            {"id": tree.book_node_id(book_id), "name": name,
             "count": tree.book_count(book_id)}
            for book_id, name in tree.books.items()
        ]
    chapters.sort(key=lambda item: (-item["count"], item["name"]))
    books.sort(key=lambda item: (-item["count"], item["name"]))
    return chapters[:30], books[:40]
