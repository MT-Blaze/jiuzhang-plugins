"""考点树 API：同步 / 一轮 / 二轮三棵树各自读写。

读接口开放；写接口（新增 / 改名 / 删除 / 排序）必须带一次性令牌。
三棵树互不相干，全部按 ``tree`` 路径参数落到 ``exam_focus_nodes`` 单表。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable

from fastapi import APIRouter, Body, Depends, HTTPException

from jzo_plugin_sdk import require_write_token

from .bank_engine import dao_focus, service

router = APIRouter(tags=["bank-engine"])


def _guard(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except dao_focus.FocusNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "not_found", "message": str(exc)},
        ) from exc
    except dao_focus.FocusConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "conflict", "message": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "bad_request", "message": str(exc)},
        ) from exc


def _parent_id(payload: dict[str, Any]) -> int | None:
    value = payload.get("parent_id")
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("parent_id 必须是正整数")
    try:
        parent = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("parent_id 必须是正整数") from exc
    if parent < 1:
        raise ValueError("parent_id 必须是正整数")
    return parent


@router.get(
    "/api/bank/engine/focus-trees/{tree}",
    summary="读一棵考点树的全部节点（扁平表，前端按 parent_id 合树）",
)
def focus_tree_list(tree: str) -> dict[str, Any]:
    with service.session() as conn:
        nodes = _guard(lambda: dao_focus.list_tree(conn, tree))
    return {
        "tree": tree,
        "label": dao_focus.TREE_LABELS.get(tree, tree),
        "nodes": [asdict(node) for node in nodes],
    }


@router.post(
    "/api/bank/engine/focus-trees/{tree}/nodes",
    summary="新增考点节点：parent_id 为空即根节点，position 给定则插到同级第 N 位",
    dependencies=[Depends(require_write_token)],
)
def focus_node_create(tree: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    parent = _parent_id(payload)
    with service.session() as conn:
        node = _guard(
            lambda: dao_focus.create_node(
                conn, tree, payload.get("name"), parent, payload.get("position")
            )
        )
    return asdict(node)


@router.put(
    "/api/bank/engine/focus-trees/{tree}/nodes/{node_id}",
    summary="重命名考点节点",
    dependencies=[Depends(require_write_token)],
)
def focus_node_rename(
    tree: str, node_id: int, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    with service.session() as conn:
        node = _guard(
            lambda: dao_focus.rename_node(conn, tree, node_id, payload.get("name"))
        )
    return asdict(node)


@router.put(
    "/api/bank/engine/focus-trees/{tree}/nodes/{node_id}/order",
    summary="调整考点在同一讲内的序号（1 起，越界夹到首 / 末位）",
    dependencies=[Depends(require_write_token)],
)
def focus_node_order(
    tree: str, node_id: int, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    with service.session() as conn:
        node = _guard(
            lambda: dao_focus.move_node(conn, tree, node_id, payload.get("position"))
        )
    return asdict(node)


@router.delete(
    "/api/bank/engine/focus-trees/{tree}/nodes/{node_id}",
    summary="删除考点节点：连同整棵子树一起删除",
    dependencies=[Depends(require_write_token)],
)
def focus_node_delete(tree: str, node_id: int) -> dict[str, Any]:
    with service.session() as conn:
        removed = _guard(lambda: dao_focus.delete_node(conn, tree, node_id))
    return {"deleted": True, "id": node_id, "removed": removed}


__all__ = ["router"]
