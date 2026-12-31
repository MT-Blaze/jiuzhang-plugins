'中转站 → 题库引擎 v2 的入库分支：只做新题落库，旧主库的查重/覆盖不参与。'
from __future__ import annotations
import copy
from typing import Any
from ..assets import move_assets_to_uploads, restore_assets, rewrite_asset_uris
from .batches import attach_batch_source
from .finish import finish_pending
from jzo_plugin_sdk import backends as backend_client
_MANAGED_KEYS = (
    "schema_version", "type", "stem", "stem_key", "prompt", "ordinal",
    "options", "answer", "solution", "solutions", "difficulty", "grade",
    "taxonomy", "source", "images", "extensions",
)
_TAXONOMY_KEYS = ("textbook", "chapter", "section", "knowledge_point_ids")
_SOURCE_KEYS = ("paper_title", "question_no", "exam_type", "year")
def _overlay_part(base: Any, incoming: Any, owned: tuple[str, ...]) -> dict[str, Any]:
    out = copy.deepcopy(base) if isinstance(base, dict) else {}
    for key in owned:
        if isinstance(incoming, dict) and key in incoming:
            out[key] = copy.deepcopy(incoming[key])
        else:
            out.pop(key, None)
    return out
def _merge_pool_base(base: Any, incoming: Any) -> dict[str, Any]:
    import copy as _copy
    if not isinstance(base, dict):
        return _copy.deepcopy(incoming) if isinstance(incoming, dict) else {}
    if not isinstance(incoming, dict):
        return _copy.deepcopy(base)
    doc = _copy.deepcopy(base)
    for key in _MANAGED_KEYS:
        if key == "taxonomy":
            part = _overlay_part(base.get("taxonomy"), incoming.get("taxonomy"), _TAXONOMY_KEYS)
            if part: doc["taxonomy"] = part
            else: doc.pop("taxonomy", None)
        elif key == "source":
            part = _overlay_part(base.get("source"), incoming.get("source"), _SOURCE_KEYS)
            if part: doc["source"] = part
            else: doc.pop("source", None)
        elif key in incoming:
            doc[key] = _copy.deepcopy(incoming[key])
        else:
            doc.pop(key, None)
    for key, value in incoming.items():
        if key not in _MANAGED_KEYS:
            doc[key] = _copy.deepcopy(value)
    return doc
def approve_engine(
    pending_id: str,
    item: dict[str, Any],
    document: dict[str, Any] | None,
) -> dict[str, Any]:
    assets = item.get("assets") or []
    doc = _merge_pool_base(item.get("question"), document)
    from ..meta.rules import ensure_contract_defaults
    from ..meta import workspace_globals
    doc = ensure_contract_defaults(doc)
    workspace_globals.inherit_subject(doc)
    doc = attach_batch_source(doc, item.get("batch_id"))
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
