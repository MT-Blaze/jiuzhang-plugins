"""考点树 DAO：同步 / 一轮 / 二轮三棵独立树的读写与幂等导入。

铁律对照：
- 只碰 ``exam_focus_nodes`` 一张表，树之间靠 ``tree`` 列隔离，不建跨树映射；
- 层级由 ``parent_id`` 自引用表达，删除父节点按 CASCADE 收走整棵子树；
- 同一棵树同一层级禁止重名，导入按「父节点 + 名称」逐级查重，重复执行不产生新节点。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

TREES: tuple[str, ...] = ("sync", "round1", "round2")
# 中性显示名：字典控制台的三棵考点树页签已下架，接口仍按 tree 键回 label（契约不变）
TREE_LABELS: dict[str, str] = {
    "sync": "同步树",
    "round1": "一轮树",
    "round2": "二轮树",
}
MAX_NAME_LENGTH = 120
DEFAULT_POINT_NAME = "考点一"


class FocusNotFoundError(KeyError):
    """树或节点不存在。"""


class FocusConflictError(RuntimeError):
    """同一层级已有同名节点。"""


@dataclass(frozen=True)
class FocusNode:
    id: int
    tree: str
    parent_id: int | None
    name: str
    sort_order: int


@dataclass(frozen=True)
class FocusImportReport:
    tree: str
    chapters: int
    talks: int
    points: int
    created: int
    existing: int

def ensure_tree(tree: str) -> str:
    if tree not in TREES:
        raise ValueError("未知考点树：" + str(tree) + "（可选 " + " / ".join(TREES) + "）")
    return tree


def _clean_name(name: object) -> str:
    text = str(name or "").strip()
    if not text:
        raise ValueError("节点名称不能为空")
    if len(text) > MAX_NAME_LENGTH:
        raise ValueError(f"节点名称不能超过 {MAX_NAME_LENGTH} 字")
    return text


def _node(row: sqlite3.Row) -> FocusNode:
    return FocusNode(
        id=int(row["id"]),
        tree=str(row["tree"]),
        parent_id=None if row["parent_id"] is None else int(row["parent_id"]),
        name=str(row["name"]),
        sort_order=int(row["sort_order"]),
    )


_COLUMNS = "id, tree, parent_id, name, sort_order"


def get_node(conn: sqlite3.Connection, tree: str, node_id: int) -> FocusNode:
    ensure_tree(tree)
    row = conn.execute(
        "SELECT " + _COLUMNS + " FROM exam_focus_nodes WHERE id = ? AND tree = ?",
        (node_id, tree),
    ).fetchone()
    if row is None:
        raise FocusNotFoundError(f"考点节点 {node_id} 不存在")
    return _node(row)


def list_tree(conn: sqlite3.Connection, tree: str) -> list[FocusNode]:
    ensure_tree(tree)
    rows = conn.execute(
        "SELECT " + _COLUMNS + " FROM exam_focus_nodes WHERE tree = ? "
        "ORDER BY sort_order, id",
        (tree,),
    ).fetchall()
    return [_node(row) for row in rows]


def _parent_id(conn: sqlite3.Connection, tree: str, parent_id: int | None) -> int | None:
    if parent_id is None:
        return None
    parent = conn.execute(
        "SELECT tree FROM exam_focus_nodes WHERE id = ?", (parent_id,)
    ).fetchone()
    if parent is None:
        raise FocusNotFoundError(f"父节点 {parent_id} 不存在")
    if str(parent["tree"]) != tree:
        raise ValueError("父节点不属于这棵树")
    return int(parent_id)


def _is_talk(conn: sqlite3.Connection, parent_id: int) -> bool:
    """根章的直接子节点就是「讲」，只有讲需要自动补一条默认考点。"""
    row = conn.execute(
        "SELECT parent_id FROM exam_focus_nodes WHERE id = ?", (parent_id,)
    ).fetchone()
    return row is not None and row["parent_id"] is None


def _next_sort(conn: sqlite3.Connection, tree: str, parent_id: int | None) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM exam_focus_nodes "
        "WHERE tree = ? AND parent_id IS ?",
        (tree, parent_id),
    ).fetchone()
    return int(row[0])


def _sibling_count(conn: sqlite3.Connection, tree: str, parent_id: int | None) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM exam_focus_nodes WHERE tree = ? AND parent_id IS ?",
        (tree, parent_id),
    ).fetchone()
    return int(row[0])


def _insert_index(position: object, count: int) -> int:
    """``position`` 为同级第几位（1 起），越界夹到 [1, count + 1]，返回 0 起下标。"""
    if isinstance(position, bool):
        raise ValueError("插入位置必须是正整数")
    try:
        target = int(str(position).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("插入位置必须是正整数") from exc
    return min(max(target, 1), count + 1) - 1


def create_node(
    conn: sqlite3.Connection,
    tree: str,
    name: object,
    parent_id: int | None = None,
    position: object = None,
) -> FocusNode:
    """新增节点；``position`` 为空追加到末尾，给定则插到同级第 N 位（1 起）。

    在根章下新建「讲」时，同一事务内自动补一条默认考点「考点一」，
    新建完就是可用状态；章、考点级别的创建不变。
    """
    ensure_tree(tree)
    text = _clean_name(name)
    parent = _parent_id(conn, tree, parent_id)
    try:
        with conn:
            if position is None:
                sort_order = _next_sort(conn, tree, parent)
            else:
                sort_order = _insert_index(position, _sibling_count(conn, tree, parent))
                conn.execute(
                    "UPDATE exam_focus_nodes SET sort_order = sort_order + 1 "
                    "WHERE tree = ? AND parent_id IS ? AND sort_order >= ?",
                    (tree, parent, sort_order),
                )
            cursor = conn.execute(
                "INSERT INTO exam_focus_nodes (tree, parent_id, name, sort_order) "
                "VALUES (?, ?, ?, ?)",
                (tree, parent, text, sort_order),
            )
            node_id = int(cursor.lastrowid)
            if parent is not None and _is_talk(conn, parent):
                conn.execute(
                    "INSERT INTO exam_focus_nodes (tree, parent_id, name, sort_order) "
                    "VALUES (?, ?, ?, 0)",
                    (tree, node_id, DEFAULT_POINT_NAME),
                )
    except sqlite3.IntegrityError as exc:
        raise FocusConflictError("同一层级已有同名节点：" + text) from exc
    return get_node(conn, tree, node_id)


def rename_node(
    conn: sqlite3.Connection, tree: str, node_id: int, name: object
) -> FocusNode:
    get_node(conn, tree, node_id)
    text = _clean_name(name)
    try:
        conn.execute(
            "UPDATE exam_focus_nodes SET name = ?, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
            "WHERE id = ? AND tree = ?",
            (text, node_id, tree),
        )
    except sqlite3.IntegrityError as exc:
        raise FocusConflictError("同一层级已有同名节点：" + text) from exc
    conn.commit()
    return get_node(conn, tree, node_id)


def delete_node(conn: sqlite3.Connection, tree: str, node_id: int) -> int:
    """删除节点及其整棵子树，返回被删掉的节点数。

    显式按递归子查询删整棵子树，不单靠连接级 ``PRAGMA foreign_keys``；
    连接忘了开外键时也不会留下孤儿节点。
    """
    get_node(conn, tree, node_id)
    subtree = (
        "WITH RECURSIVE subtree(id) AS ("
        "  SELECT id FROM exam_focus_nodes WHERE id = ? AND tree = ?"
        "  UNION ALL"
        "  SELECT n.id FROM exam_focus_nodes n JOIN subtree s ON n.parent_id = s.id"
        ") "
    )
    removed = int(conn.execute(
        subtree + "SELECT COUNT(*) FROM subtree", (node_id, tree)
    ).fetchone()[0])
    conn.execute(
        subtree + "DELETE FROM exam_focus_nodes WHERE id IN (SELECT id FROM subtree)",
        (node_id, tree),
    )
    conn.commit()
    return removed


def move_node(
    conn: sqlite3.Connection, tree: str, node_id: int, position: object
) -> FocusNode:
    """把节点移动到同一父级下的第 ``position`` 位（1 起，越界夹到首 / 末位）。

    只重排兄弟节点的 ``sort_order``，不改变 ``parent_id``，章 / 讲 / 考点层级不动；
    重排后同一父级下的序号压缩为 0..N-1，后续新建继续从末尾追加。
    """
    node = get_node(conn, tree, node_id)
    if isinstance(position, bool):
        raise ValueError("序号必须是正整数")
    try:
        target = int(str(position).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("序号必须是正整数") from exc
    rows = conn.execute(
        "SELECT id FROM exam_focus_nodes WHERE tree = ? AND parent_id IS ? "
        "ORDER BY sort_order, id",
        (tree, node.parent_id),
    ).fetchall()
    ids = [int(row["id"]) for row in rows]
    if not ids:
        return node
    target = min(max(target, 1), len(ids))
    current = ids.index(node_id)
    if current == target - 1:
        return node
    ids.pop(current)
    ids.insert(target - 1, node_id)
    with conn:
        for index, sibling_id in enumerate(ids):
            conn.execute(
                "UPDATE exam_focus_nodes SET sort_order = ?, "
                "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                "WHERE id = ? AND tree = ?",
                (index, sibling_id, tree),
            )
    return get_node(conn, tree, node_id)


def import_tree(
    conn: sqlite3.Connection, tree: str, triples: list[tuple[str, str, str]]
) -> FocusImportReport:
    """按 章 → 讲 → 考点 三级幂等导入：同路径已存在就复用，重复执行不新增。"""
    ensure_tree(tree)
    cache: dict[tuple[int, str], int] = {}
    next_sort: dict[int, int] = {}
    counters = {"created": 0, "existing": 0}

    def child(parent: int | None, raw_name: object) -> int:
        name = _clean_name(raw_name)
        key_parent = 0 if parent is None else parent
        key = (key_parent, name)
        cached = cache.get(key)
        if cached is not None:
            return cached
        row = conn.execute(
            "SELECT id FROM exam_focus_nodes WHERE tree = ? AND parent_id IS ? AND name = ?",
            (tree, parent, name),
        ).fetchone()
        if row is not None:
            node_id = int(row["id"])
            cache[key] = node_id
            counters["existing"] += 1
            return node_id
        if key_parent not in next_sort:
            next_sort[key_parent] = _next_sort(conn, tree, parent)
        sort_order = next_sort[key_parent]
        next_sort[key_parent] = sort_order + 1
        cursor = conn.execute(
            "INSERT INTO exam_focus_nodes (tree, parent_id, name, sort_order) "
            "VALUES (?, ?, ?, ?)",
            (tree, parent, name, sort_order),
        )
        node_id = int(cursor.lastrowid)
        cache[key] = node_id
        counters["created"] += 1
        return node_id

    chapters: set[int] = set()
    talks: set[int] = set()
    points: set[int] = set()
    triples = [(str(a), str(b), str(c)) for a, b, c in triples]
    try:
        for chapter, talk, point in triples:
            chapter_id = child(None, chapter)
            talk_id = child(chapter_id, talk)
            point_id = child(talk_id, point)
            chapters.add(int(chapter_id))
            talks.add(int(talk_id))
            points.add(int(point_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return FocusImportReport(
        tree=tree,
        chapters=len(chapters),
        talks=len(talks),
        points=len(points),
        created=counters["created"],
        existing=counters["existing"],
    )


__all__ = [
    "TREES", "TREE_LABELS", "DEFAULT_POINT_NAME", "FocusNode", "FocusImportReport",
    "FocusNotFoundError", "FocusConflictError",
    "ensure_tree", "get_node", "list_tree", "create_node", "rename_node",
    "delete_node", "move_node", "import_tree",
]
