'批次查重清单的归并与剔除计划（军令 #32 · S5b 拆出）。'
from __future__ import annotations
from jzo_plugin_sdk import wire  # noqa: E402
from jzo_plugin_sdk import dedupe as bank_dedupe  # noqa: E402
from typing import Any
from .compare import (
    _bank_image_hashes,
    _fingerprint,
    _pending_image_hashes,
    _text_key,
)
def bank_fingerprint_map(main_rows: list[Any],
                         text_keys: set[tuple[str, str, tuple[str, ...]]]) -> dict[str, list[str]]:
    '主库侧指纹表 ``{指纹: [题号升序]}``，只算**文字键命中池内题**的那些行。'
    mapping: dict[str, list[str]] = {}
    for row in main_rows:
        row_key = _text_key(row["type"], row["stem"], row["options"])
        if row_key not in text_keys:
            continue
        fingerprint = _fingerprint(row_key, _bank_image_hashes(row["extensions"]))
        mapping.setdefault(fingerprint, []).append(str(row["id"]))
    return {fingerprint: sorted(ids) for fingerprint, ids in mapping.items()}
def _pool_entry(row: Any) -> dict[str, Any]:
    '池内一行算成「id + 录入次序 + 文字键 + 指纹 + 候选比对所需题面」。'
    document = wire.loads(row["doc_json"] or "{}")
    if not isinstance(document, dict):
        document = {}
    assets = wire.loads(row["assets_json"] or "[]") if row["assets_json"] else []
    text_key = _text_key(document.get("type"), document.get("stem"), document.get("options"))
    return {
        "id": str(row["id"]),
        "seq": int(row["seq"] or 0),
        "text_key": text_key,
        "fingerprint": _fingerprint(text_key, _pending_image_hashes(document, assets)),
        "type": str(document.get("type") or ""),
        "surface": bank_dedupe.surface_text(document.get("stem"), document.get("options")),
        "answer": document.get("answer"),
    }
def group_duplicates(pool_rows: list[Any], main_rows: list[Any]) -> dict[str, Any]:
    '纯计算：池内行 + 主库行快照 → 重复组。**dry-run 与执行口共用这一份逻辑。**'
    return _group_from_entries([_pool_entry(row) for row in pool_rows], main_rows)
def _group_from_entries(pool: list[dict[str, Any]],
                        main_rows: list[Any],
                        main_map: dict[str, list[str]] | None = None
                        ) -> dict[str, Any]:
    """纯计算核心：已算好的池内条目 + 主库行/指纹表 → 重复组。"""
    by_fingerprint: dict[str, list[dict[str, Any]]] = {}
    for entry in pool:
        by_fingerprint.setdefault(entry["fingerprint"], []).append(entry)
    batch_groups: list[dict[str, Any]] = []
    covered: set[str] = set()
    for fingerprint, entries in by_fingerprint.items():
        if len(entries) < 2:
            continue
        ordered = sorted(entries, key=lambda item: (item["seq"], item["id"]))
        keep = ordered[0]
        batch_groups.append({
            "reason": "batch",
            "keep": keep["id"],
            "drop": [item["id"] for item in ordered[1:]],
            "fingerprint": fingerprint,
            "seq_keep": keep["seq"],
        })
        covered.update(item["id"] for item in ordered)
    batch_groups.sort(key=lambda group: (group["seq_keep"], group["keep"]))
    if main_map is None:
        main_map = bank_fingerprint_map(main_rows, {entry["text_key"] for entry in pool})
    bank_groups: list[dict[str, Any]] = []
    for entry in pool:
        if entry["id"] in covered:
            continue
        existing = main_map.get(entry["fingerprint"])
        if not existing:
            continue
        bank_groups.append({
            "reason": "bank",
            "keep": "",
            "drop": [entry["id"]],
            "fingerprint": entry["fingerprint"],
            "existing_id": existing[0],
        })
    bank_groups.sort(key=lambda group: group["drop"][0])
    batch_drop = sorted({item_id for group in batch_groups for item_id in group["drop"]})
    recompute = sorted(set(batch_drop)
                       | {item_id for group in bank_groups for item_id in group["drop"]})
    return {
        "groups": batch_groups + bank_groups,
        "drop_ids": batch_drop,
        "recompute": recompute,
        "keep_ids": sorted(group["keep"] for group in batch_groups),
        "redundant": len(recompute),
        "scanned": len(pool),
        "drop_fingerprints": drop_fingerprints(batch_groups, bank_groups, pool),
    }
def drop_fingerprints(batch_groups: list[dict[str, Any]],
                      bank_groups: list[dict[str, Any]],
                      pool: list[dict[str, Any]]) -> dict[str, str]:
    '``{池内题号: 匹配上的那枚指纹}``，只给已经成组的剔除项。'
    marks: dict[str, str] = {}
    for group in batch_groups:
        for item_id in group["drop"]:
            marks[str(item_id)] = str(group.get("fingerprint") or "")
    by_id = {str(entry["id"]): str(entry["fingerprint"]) for entry in pool}
    for group in bank_groups:
        for item_id in group["drop"]:
            marks[str(item_id)] = by_id.get(str(item_id), "")
    return marks
