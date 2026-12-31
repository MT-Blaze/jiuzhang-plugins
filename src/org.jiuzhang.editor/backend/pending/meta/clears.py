'公共元数据的「老师手动明确清空」标记：字段白名单与归一。'
from __future__ import annotations
from typing import Any

# 老师手动明确清空时允许携带的字段（cleared_fields）。空值本身仍是「没填」，
# 只有显式标记才表示「把批次上与题目里继承的旧值去掉」；学校一格统一记作 body。
CLEARABLE_FIELDS = (
    "year", "region", "grade", "body", "exam_type", "exam_level",
    "month", "mock_round", "semester",
)
_CLEAR_ALIASES = {
    "school": "body", "school_id": "body", "school_ids": "body",
    "schools": "body", "exam_org": "body", "exam_org_name": "body",
    "school_short_name": "body",
}


def cleared_fields_of(payload: Any) -> set[str]:
    '读取显式清空标记：只认白名单字段，学校各别名归一成 body。'
    if not isinstance(payload, dict):
        return set()
    raw = payload.get("cleared_fields")
    if raw is None:
        raw = payload.get("clear_fields")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple, set)):
        return set()
    found: set[str] = set()
    for item in raw:
        name = str(item or "").strip()
        if name in _CLEAR_ALIASES:
            name = _CLEAR_ALIASES[name]
        if name in CLEARABLE_FIELDS:
            found.add(name)
    return found


_FIELD_KEYS = CLEARABLE_FIELDS + (
    "school_ids", "schools", "school_id",
    "region_id", "exam_level_id", "exam_type_id", "grade_id", "exam_org_id",
)


def _filled(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple)):
        return bool(value)
    return True


def is_name_only(payload: Any) -> bool:
    """这次 PATCH 是不是只改卷名：显式 ``name_only``，或只带了 display_name。"""
    if not isinstance(payload, dict):
        return False
    if payload.get("name_only") is True or payload.get("name_only") == "true":
        return True
    if cleared_fields_of(payload) or not _filled(payload.get("display_name")):
        return False
    return not any(_filled(payload.get(key)) for key in _FIELD_KEYS)


__all__ = ["CLEARABLE_FIELDS", "cleared_fields_of", "is_name_only"]
