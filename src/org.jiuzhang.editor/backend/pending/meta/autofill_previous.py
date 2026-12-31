'建批兜底：原本空着的公共字段，用最近一个已存在批次的同名字段值填上。'
from __future__ import annotations
from typing import Any
from jzo_plugin_sdk import wire
from jzo_plugin_sdk.naming import parse_mock_round, semester_applies
from .autofill import ID_FIELDS
from .autofill_school import academic_year_of
from .manual import _is_empty, _records, _trace
_MONTH_TYPES = frozenset({"月考", "学业水平", "竞赛", "自主招生", "强基计划"})
_BORROW_FIELDS = (
    "grade", "exam_type",
    "year", "semester", "month", "mock_round", "academic_year",
)
def _name_by_id(dicts: dict[str, Any] | None, key: str, ident: Any) -> str:
    if ident in (None, ""):
        return ""
    for row in (dicts or {}).get(key) or []:
        if isinstance(row, dict) and str(row.get("id")) == str(ident):
            return str(row.get("name") or "")
    return ""
def _is_mock_type(name: Any) -> bool:
    text = str(name or "").strip()
    return text in ("模拟考", "模考") or parse_mock_round(text) is not None
def _previous_metas(con: Any, batch_id: str) -> list[dict[str, Any]]:
    '建批兜底：其它批次按新→旧排，逐字段取最近一个非空值（没有就不填）。'
    rows = con.execute(
        "SELECT meta_json FROM batches WHERE batch_id <> ?"
        " ORDER BY created_at DESC, batch_id DESC", (batch_id,),
    ).fetchall()
    found: list[dict[str, Any]] = []
    for row in rows:
        try:
            data = wire.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or not data:
            continue
        if any(not _is_empty(data.get(name)) for name in
               _BORROW_FIELDS + ("school_id", "school_ids")):
            found.append(data)
    return found
def _previous_dict(metas: list[dict[str, Any]], name: str,
                   id_key: str) -> tuple[Any, Any]:
    for meta in metas:
        ident = meta.get(id_key)
        value = meta.get(name)
        if not _is_empty(ident) or not _is_empty(value):
            return ident, value
    return None, ""
def _previous_scalar(metas: list[dict[str, Any]], name: str) -> Any:
    for meta in metas:
        value = meta.get(name)
        if not _is_empty(value):
            return value
    return None
def _previous_school(metas: list[dict[str, Any]]) -> tuple[str, str]:
    for meta in metas:
        primary = str(meta.get("school_id") or "").strip()
        ids = meta.get("school_ids")
        if not primary and isinstance(ids, list) and ids:
            primary = str(ids[0] or "").strip()
        if primary:
            return primary, ""
        body = str(meta.get("body") or "").strip()
        if body:
            return "", body
    return "", ""
def _meta_filled(meta: dict[str, Any], name: str) -> bool:
    if name in ID_FIELDS:
        return (not _is_empty(meta.get(name))
                or not _is_empty(meta.get(ID_FIELDS[name])))
    if name == "school":
        return (not _is_empty(meta.get("school_ids"))
                or not _is_empty(meta.get("school_id"))
                or not _is_empty(meta.get("body")))
    return not _is_empty(meta.get(name))
def _record_is_manual(records: dict[str, Any], name: str) -> bool:
    record = records.get(name) if isinstance(records.get(name), dict) else None
    if record is None and name == "school" and isinstance(records.get("school_ids"), dict):
        record = records.get("school_ids")
    return bool(record and str(record.get("source") or "") in ("manual", "cleared"))
def _scalar_value(name: str, value: Any) -> Any:
    if name in ("year", "month", "mock_round"):
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return value
    return str(value).strip()
def apply_previous_defaults(meta: Any, metas: list[dict[str, Any]],
                            dicts: dict[str, Any] | None = None,
                            skip: set[str] | frozenset[str] | None = None) -> dict[str, Any]:
    '只补原本空着的公共字段：已识别、已手填、以及该类型不适用的一律不碰。'
    data = dict(meta) if isinstance(meta, dict) else {}
    if not metas:
        return data
    given = set(skip or ())
    records = _records(data)
    applied: list[str] = []
    def borrow_dict(name: str) -> None:
        if name in given or _meta_filled(data, name) or _record_is_manual(records, name):
            return
        ident, value = _previous_dict(metas, name, ID_FIELDS[name])
        if _is_empty(ident) and _is_empty(value):
            return
        if not _is_empty(ident):
            try:
                number = int(str(ident).strip())
            except (TypeError, ValueError):
                number = 0
            if number > 0:
                data[ID_FIELDS[name]] = number
                records[name] = _trace({"source": "previous", "id": number,
                                        "id_source": "previous"})
                applied.append(name)
                return
        if not _is_empty(value):
            data[name] = str(value).strip()
            records[name] = _trace({"source": "previous"})
            applied.append(name)
    for name in ("grade", "exam_type"):
        borrow_dict(name)
    # 地区 / 学校（body、school_id）/ 考试层级都是「身份字段」：上一批是东北育才，
    # 下一批可能是东三省联考，跨批借用会张冠李戴。识别不出就留空，不借上一批。
    type_name = _name_by_id(dicts, "exam_types", data.get("exam_type_id"))
    if not type_name:
        type_name = str(data.get("exam_type") or "").strip()
    allowed = {
        "year": True,
        "semester": semester_applies(type_name) if (type_name or dicts is not None) else False,
        "month": type_name in _MONTH_TYPES,
        "mock_round": _is_mock_type(type_name),
    }
    for name in ("year", "semester", "month", "mock_round"):
        if (not allowed[name] or name in given or _meta_filled(data, name)
                or _record_is_manual(records, name)):
            continue
        value = _previous_scalar(metas, name)
        if _is_empty(value):
            continue
        data[name] = _scalar_value(name, value)
        records[name] = _trace({"source": "previous"})
        applied.append(name)
    derived = academic_year_of(data.get("year"), data.get("semester"))
    if derived:
        data["academic_year"] = derived
    else:
        prior_ay = _previous_scalar(metas, "academic_year")
        if (_is_empty(data.get("academic_year")) and _is_empty(data.get("year"))
                and _is_empty(data.get("semester")) and not _is_empty(prior_ay)):
            data["academic_year"] = str(prior_ay).strip()
            records["academic_year"] = _trace({"source": "previous"})
            applied.append("academic_year")
    if applied:
        block = data.get("autofill") if isinstance(data.get("autofill"), dict) else {}
        names = list(block.get("applied") or [])
        names.extend(name for name in applied if name not in names)
        data["autofill"] = {**block, "applied": names, "fields": records}
    return data
