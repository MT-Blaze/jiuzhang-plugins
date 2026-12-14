"""考点树 DAO 的 v26 下线壳。

``exam_focus_nodes`` 已在 v26 迁移中删除；本模块仅保留常量与异常类型，
供旧调用方 import 不炸。任何真正的读写都抛 ``RuntimeError``，提示功能已下线。
"""

from __future__ import annotations

from dataclasses import dataclass

TREES: tuple[str, ...] = ("sync", "round1", "round2")
TREE_LABELS: dict[str, str] = {
    "sync": "同步树",
    "round1": "一轮树",
    "round2": "二轮树",
}
MAX_NAME_LENGTH = 120
DEFAULT_POINT_NAME = "考点一"
_GONE = "考点/考向字典已下线（v26 已删除 exam_focus_nodes）"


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


def _gone() -> None:
    raise RuntimeError(_GONE)


def get_node(*args, **kwargs) -> FocusNode:
    _gone()


def list_tree(*args, **kwargs) -> list[FocusNode]:
    return []


def create_node(*args, **kwargs) -> FocusNode:
    _gone()


def rename_node(*args, **kwargs) -> FocusNode:
    _gone()


def move_node(*args, **kwargs) -> FocusNode:
    _gone()


def delete_node(*args, **kwargs) -> int:
    _gone()


def import_tree(*args, **kwargs) -> FocusImportReport:
    _gone()


__all__ = [
    "DEFAULT_POINT_NAME",
    "FocusConflictError",
    "FocusImportReport",
    "FocusNode",
    "FocusNotFoundError",
    "MAX_NAME_LENGTH",
    "TREES",
    "TREE_LABELS",
    "create_node",
    "delete_node",
    "ensure_tree",
    "get_node",
    "import_tree",
    "list_tree",
    "move_node",
    "rename_node",
]
