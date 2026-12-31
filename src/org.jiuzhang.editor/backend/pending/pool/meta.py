'重题池的元数据差异账（军令·查重三栏）。'
from __future__ import annotations
from typing import Any
from jzo_plugin_sdk.documents import SOURCE_FIELDS
from ..db import PendingError
SOURCE_TITLE_FIELD = "paper_title"
REQUIRED_UNIQUE_FIELDS = ("type", "difficulty")
FIELD_LABELS = {
    "type": "题型",
    "difficulty": "难度",
    "source": "来源",
    "grade": "年级",
}
TYPE_LABELS = {
    "single_choice": "单选题",
    "multiple_choice": "多选题",
    "fill_blank": "填空题",
    "solution": "解答题",
    "proof": "证明题",
}
def source_view(document: dict[str, Any]) -> dict[str, Any] | None:
    raw = document.get("source")
    if not isinstance(raw, dict):
        return None
    entry = {key: raw.get(key) for key in SOURCE_FIELDS
             if raw.get(key) not in (None, "")}
    return entry or None
def source_key(entry: dict[str, Any]) -> tuple[str, str]:
    return (str(entry.get(SOURCE_TITLE_FIELD) or ""), str(entry.get("question_no") or ""))
def meta_value(document: dict[str, Any], field: str) -> str:
    return str(document.get(field) or "").strip()
def meta_diff(main: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    '只列两侧**确实不同**的元数据，供裁判台一眼看完。'
    multi: list[dict[str, Any]] = []
    main_source = source_view(main)
    incoming_source = source_view(incoming)
    source_union: list[dict[str, Any]] = []
    for source in (main_source, incoming_source):
        if source and source_key(source) not in {source_key(item) for item in source_union}:
            source_union.append(source)
    if main_source != incoming_source:
        multi.append({
            "field": "source", "label": FIELD_LABELS["source"],
            "main": main_source, "incoming": incoming_source, "union": source_union,
            "added": ([incoming_source] if incoming_source
                      and source_key(incoming_source)
                      != source_key(main_source or {}) else []),
        })
    unique: list[dict[str, Any]] = []
    requires: list[str] = []
    conflicts: list[dict[str, Any]] = []
    for field in REQUIRED_UNIQUE_FIELDS:
        main_value = meta_value(main, field)
        incoming_value = meta_value(incoming, field)
        if main_value == incoming_value:
            continue
        conflict = bool(main_value and incoming_value)
        item = {
            "field": field, "label": FIELD_LABELS[field],
            "main": main_value, "incoming": incoming_value, "conflict": conflict,
        }
        if field == "type":
            item["main_label"] = TYPE_LABELS.get(main_value, main_value)
            item["incoming_label"] = TYPE_LABELS.get(incoming_value, incoming_value)
        unique.append(item)
        if conflict:
            requires.append(field)
            conflicts.append({"field": field, "main": main_value,
                              "incoming": incoming_value})
    return {
        "multi": multi,
        "unique": unique,
        "conflicts": conflicts,
        "requires_resolution": requires,
        "has_difference": bool(multi or unique),
    }
def resolutions(raw: Any) -> dict[str, str]:
    """只认 ``{"type": "main"|"incoming", "difficulty": ...}``；别的键一律不收。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PendingError("冲突裁决参数必须是对象")
    picked: dict[str, str] = {}
    for field in REQUIRED_UNIQUE_FIELDS:
        value = str(raw.get(field) or "").strip()
        if value in ("main", "incoming"):
            picked[field] = value
        elif value:
            raise PendingError(f"「{FIELD_LABELS[field]}」冲突只能选主库或新题")
    return picked
