"""手填留痕：哪些字段永不被自动预填覆盖，以及「被空值污染的留痕」怎么放开。

从 ``autofill_store`` 拆出的同目录兄弟文件（AGENTS §9 的 550 行红线）：那边管
「文件名建议怎么并进 meta」，这里只管「留痕怎么记、怎么修」；``_is_empty`` /
``_records`` / ``_trace`` 三个小工具也住这里，两边共用一份，避免循环 import。
"""

from __future__ import annotations

from typing import Any

from ...questions import store as questions
from .autofill import ID_FIELDS, VALUE_FIELDS, _field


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


def mark_manual(previous: Any, meta: Any) -> dict[str, Any]:
    """老师改过哪个字段，就在 meta 里记一条 source=manual。

    逐字段比对：值变了的算老师改的；值没变的自动值留痕原样保留。

    **空值不封 manual**（2026-12-06 主公定稿）：读回链路还没把字典主键反查成名字时，
    前端首帧只会把输入框写成空、再把这版空值回传上来——那不是老师清空，只是这一帧
    没读到名字。照旧记 source=manual 的话，一次渲染就把整批字段永久废掉，以后任何
    自动预填都再也覆盖不进来。只有**非空的新值**才落手填留痕；老师真要清空，删掉的
    是值本身，不必再钉一条手填标记（旧的手填留痕原样保留，不在这里抹掉）。
    """
    before = previous if isinstance(previous, dict) else {}
    after = dict(meta) if isinstance(meta, dict) else {}
    records = _records(before)
    for name in VALUE_FIELDS:
        if before.get(name) == after.get(name):
            continue
        if _is_empty(after.get(name)):
            continue
        records[name] = _trace(_field(after.get(name), "manual",
                                      ident=after.get(ID_FIELDS.get(name, ""))))
    school_ids = after.get("school_ids")
    if (isinstance(school_ids, list) and school_ids
            and list(before.get("school_ids") or []) != list(school_ids)):
        records["school_ids"] = _trace(_field(school_ids, "manual"))
    block = before.get("autofill") if isinstance(before.get("autofill"), dict) else {}
    after["autofill"] = {
        "source_name": str(block.get("source_name") or ""),
        "applied_at": str(block.get("applied_at") or questions.now_iso()),
        # 降级标记跟着上一版走：老师先手填了层级 / 年份时，后台补写还要继续把
        # 空着的地区、学校补上。把它抹成 False，has_user_meta 的幂等闸就会把
        # 这一批当成「已填满」，降级时丢掉的那些字段从此再也补不回来。
        "degraded": bool(block.get("degraded")),
        "dict_ms": block.get("dict_ms") or 0.0,
        "applied": [],
        "kept": [],
        "fields": records,
    }
    return after


# 被空值污染过的手填留痕：source=manual 但没有任何字典主键。2026-12-06 事故里
# 前端首帧把五个字典字段回传成空名，mark_manual 一次就把它们钉成「老师手填过」，
# 预填从此再也覆盖不进来。修复数据时只放开这五个字段，其余手填留痕一个字不碰。
POISONED_MANUAL_FIELDS = ("region", "grade", "subject", "exam_type", "exam_level")


def release_poisoned_manual(meta: Any) -> tuple[dict[str, Any], list[str]]:
    """数据修复：删掉「手填但没主键」的五类字典字段留痕，返回 (新 meta, 放开的字段)。

    判据只有一条：``source=manual`` **且** ``id`` 为空。那是首帧空值回传留下的疤；
    老师真从字典行里选过的手填留痕带着正数主键，一个字都不动。放开之后由
    ``prefill_batch(..., force=True)`` 按当前字典重算，手填保护仍由本模块的
    ``mark_manual`` / autofill_store 的 ``merge_into_meta`` 把着。
    """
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
