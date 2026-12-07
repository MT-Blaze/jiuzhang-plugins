"""中转站 → 题库引擎 v2 的入库分支：只做新题落库，旧主库的查重/覆盖不参与。

引擎库与旧 17 表库是两个物理文件；这里守住与新题入库相同的顺序：
先把配图搬进 ``uploads/``，再写引擎库，写库失败就把配图搬回去，
池子里那一条原样留着。
"""

from __future__ import annotations

import copy
from typing import Any

from ..assets import move_assets_to_uploads, restore_assets, rewrite_asset_uris
from .finish import finish_pending
from jzo_plugin_sdk import backends as backend_client


def approve_engine(
    pending_id: str,
    item: dict[str, Any],
    document: dict[str, Any] | None,
) -> dict[str, Any]:
    assets = item.get("assets") or []
    doc = copy.deepcopy(document) if isinstance(document, dict) else copy.deepcopy(item["question"])
    # 旧中转文档没有 3.0 必填的 stem_key/prompt/ordinal：写库端会归一成 3.0 再校验，先补齐再抹池号。
    from ..meta.rules import ensure_contract_defaults

    doc = ensure_contract_defaults(doc)
    doc.pop("id", None)
    mapping = move_assets_to_uploads(assets, pending_id)
    rewrite_asset_uris(doc, mapping)
    try:
        created = backend_client.call("bank.provider", "create_question", doc)
    except BaseException:
        restore_assets(mapping)
        raise
    question_id = str(created["id"])
    finished = finish_pending(item, pending_id, question_id)
    return {
        "pending_id": pending_id,
        "question_id": question_id,
        "created": True,
        "overwritten": False,
        "merged_solution": False,
        "engine": 2,
        "batch": finished,
        "question": doc,
    }


__all__ = ["approve_engine"]
