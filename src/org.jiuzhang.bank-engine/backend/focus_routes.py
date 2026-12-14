"""考点树 API 的 v26 兼容壳：读取恒为空，写入明确报「已下线」。

考点/考向字典在 v26 整体删表（``exam_focus_nodes`` 已不存在），但宿主与字典
控制台仍可能请求旧路径。读接口保留原形状返回空节点，写接口返回 410，避免前端
因 404 直接抛错；彻底移除入口待用户确认后再做。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from jzo_plugin_sdk import require_write_token

router = APIRouter(tags=["bank-engine"])

TREES: tuple[str, ...] = ("sync", "round1", "round2")
TREE_LABELS: dict[str, str] = {
    "sync": "同步树",
    "round1": "一轮树",
    "round2": "二轮树",
}


def _ensure_tree(tree: str) -> None:
    if tree not in TREES:
        raise HTTPException(
            status_code=400,
            detail={"code": "bad_request",
                    "message": "未知考点树：" + str(tree) + "（可选 " + " / ".join(TREES) + "）"},
        )


def _gone() -> None:
    raise HTTPException(
        status_code=410,
        detail={"code": "gone", "message": "考点/考向字典已下线（v26 已删除相关表）"},
    )


@router.get(
    "/api/bank/engine/focus-trees/{tree}",
    summary="读一棵考点树的全部节点（v26 后恒为空）",
)
def focus_tree_list(tree: str) -> dict[str, Any]:
    _ensure_tree(tree)
    return {"tree": tree, "label": TREE_LABELS.get(tree, tree), "nodes": []}


@router.post(
    "/api/bank/engine/focus-trees/{tree}/nodes",
    summary="新增考点节点（v26 已下线）",
    dependencies=[Depends(require_write_token)],
)
def focus_node_create(tree: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _ensure_tree(tree)
    _gone()


@router.put(
    "/api/bank/engine/focus-trees/{tree}/nodes/{node_id}",
    summary="重命名考点节点（v26 已下线）",
    dependencies=[Depends(require_write_token)],
)
def focus_node_rename(
    tree: str, node_id: int, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    _ensure_tree(tree)
    _gone()


@router.put(
    "/api/bank/engine/focus-trees/{tree}/nodes/{node_id}/order",
    summary="调整考点序号（v26 已下线）",
    dependencies=[Depends(require_write_token)],
)
def focus_node_order(
    tree: str, node_id: int, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    _ensure_tree(tree)
    _gone()


@router.delete(
    "/api/bank/engine/focus-trees/{tree}/nodes/{node_id}",
    summary="删除考点节点（v26 已下线）",
    dependencies=[Depends(require_write_token)],
)
def focus_node_delete(tree: str, node_id: int) -> dict[str, Any]:
    _ensure_tree(tree)
    _gone()


__all__ = ["router"]
