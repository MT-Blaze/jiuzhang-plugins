'手填留痕：哪些字段永不被自动预填覆盖，以及「被空值污染的留痕」怎么放开。'
from __future__ import annotations
from typing import Any
from ...questions import store as questions
from .autofill import ID_FIELDS, VALUE_FIELDS, _field
from .clears import cleared_fields_of
def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == 0
def _records(meta: Any) -> dict[str, Any]:
    block = meta.get("autofill") if isinstance(meta, dict) else None
    fields = block.get("fields") if isinstance(block, dict) else None
    return dict(fields) if isinstance(fields, dict) else {}
def _trace(record: dict[str, Any]) -> dict[str, Any]:
    """字段留痕：来源、命中的字典主键与冲突说明；**名称值不存**。"""
    return {
        "source": str(record.get("source") or ""),
        "id": record.get("id"),
        "id_source": str(record.get("id_source") or ""),
        "conflict": str(record.get("conflict") or ""),
        "note": str(record.get("note") or ""),
    }
def _derived_from_school(name: str, after: dict[str, Any]) -> bool:
    '该字段是不是刚由学校实体派生出来的（地区 / 简称）：留痕记 school，不封 manual。'
    ids = [str(item) for item in (after.get("school_ids") or []) if str(item)]
    if not ids:
        return False
    try:
        from .rules import _school_entity, _school_region
    except Exception:  # noqa: BLE001 - 规则模块不可用时按普通手填处理
        return False
    if name == "region":
        found = _school_region(ids)
        return bool(found and found[0] == after.get("region_id"))
    if name == "body":
        entity = _school_entity(ids)
        short = str((entity or {}).get("short_name") or "").strip()
        return bool(short and short == str(after.get("body") or "").strip())
    return False


def mark_manual(previous: Any, meta: Any) -> dict[str, Any]:
    '老师改过哪个字段，就在 meta 里记一条 source=manual；显式清空记 cleared（永不再自动回填）。'
    before = previous if isinstance(previous, dict) else {}
    after = dict(meta) if isinstance(meta, dict) else {}
    records = _records(before)
    cleared = cleared_fields_of(after)
    for name in VALUE_FIELDS:
        if name in cleared:
            records[name] = _trace(_field(after.get(name), "cleared"))
            continue
        if before.get(name) == after.get(name):
            continue
        if _is_empty(after.get(name)):
            continue
        if _derived_from_school(name, after):
            ident = after.get(ID_FIELDS.get(name, "")) if name in ID_FIELDS else None
            records[name] = _trace(_field(after.get(name), "school", ident=ident,
                                          id_source="school",
                                          note="来自所选学校实体，随学校变动"))
            continue
        records[name] = _trace(_field(after.get(name), "manual",
                                      ident=after.get(ID_FIELDS.get(name, ""))))
    school_ids = after.get("school_ids")
    if "body" in cleared:
        records.pop("school_ids", None)
        records["school"] = _trace(_field("", "cleared"))
        records["school_ids"] = _trace(_field([], "cleared"))
    elif (isinstance(school_ids, list) and school_ids
            and list(before.get("school_ids") or []) != list(school_ids)):
        records["school_ids"] = _trace(_field(school_ids, "manual"))
    block = before.get("autofill") if isinstance(before.get("autofill"), dict) else {}
    after["autofill"] = {
        "source_name": str(block.get("source_name") or ""),
        "applied_at": str(block.get("applied_at") or questions.now_iso()),
        "degraded": bool(block.get("degraded")),
        "dict_ms": block.get("dict_ms") or 0.0,
        "applied": [],
        "kept": [],
        "fields": records,
    }
    return after
POISONED_MANUAL_FIELDS = ("region", "grade", "subject", "exam_type", "exam_level")
def release_poisoned_manual(meta: Any) -> tuple[dict[str, Any], list[str]]:
    '数据修复：删掉「手填但没主键」的五类字典字段留痕，返回 (新 meta, 放开的字段)。'
    data = dict(meta) if isinstance(meta, dict) else {}
    block = data.get("autofill")
    fields = block.get("fields") if isinstance(block, dict) else None
    if not isinstance(fields, dict):
        return data, []
    kept = dict(fields)
    released: list[str] = []
    for name in POISONED_MANUAL_FIELDS:
        record = kept.get(name)
        if not isinstance(record, dict) or record.get("source") != "manual":
            continue
        if record.get("id") not in (None, ""):
            continue
        kept.pop(name, None)
        released.append(name)
    if not released:
        return data, []
    data["autofill"] = {**block, "fields": kept}
    return data, released
__all__ = [
    "POISONED_MANUAL_FIELDS",
    "_is_empty",
    "_records",
    "_trace",
    "mark_manual",
    "release_poisoned_manual",
]
