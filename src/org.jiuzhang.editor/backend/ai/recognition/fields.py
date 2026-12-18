"""AI 识别结果里的难度 / 模块 / 知识点字段归一。

模型只能从字典候选里选：难度落 L1–L5（旧口径经契约归一），缺省用中性 L3 并留
警告，不再偏 L2；模块与知识点只有在本次上下文给了候选字典时才认，候选外的值
一律丢弃并写警告，绝不把模型编的 code 落库。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

try:  # 底座契约是难度归一的单源；单测/离线场景退回最小口径。
    from jzo_plugin_sdk.contract import normalize_difficulty as _sdk_normalize
except Exception:  # noqa: BLE001
    _sdk_normalize = None

DIFFICULTIES = ("L1", "L2", "L3", "L4", "L5")
# 中性档：既不是最易也不是最难，也不是旧代码里偏置的 L2。
NEUTRAL_DIFFICULTY = "L3"
KNOWLEDGE_LIMIT = 4
# 与底座契约 app/core/contract.py 的 LEGACY_DIFFICULTY 同口径（medium→L2、hard→L3、
# novel→L4），另补中文旧叫法；SDK 可用时仍以 SDK 归一为第一优先。
_LEGACY_DIFFICULTY = {
    "basic": "L1", "easy": "L1", "基础": "L1",
    "medium": "L2", "普通": "L2",
    "hard": "L3", "困难": "L3",
    "novel": "L4", "新定义": "L4",
}
_TOKEN_SPLIT = re.compile(r"[,，、;；\s]+")


def _text(value: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).strip()


def _warn(warnings: list[str] | None, message: str) -> None:
    if warnings is not None and message:
        warnings.append(message)


def valid_difficulty(value: Any) -> str:
    """只认 L1–L5；不合法返回空串，不在这里兜底。"""
    text = _text(value).upper()
    return text if text in DIFFICULTIES else ""


def normalize_difficulty(raw: Any, context: dict[str, Any] | None = None,
                         warnings: list[str] | None = None) -> str:
    """模型难度（兼容旧口径）→ L1–L5；模型没给/不合法则上下文 → 中性 L3。"""
    value = raw
    if _sdk_normalize is not None:
        try:
            value = _sdk_normalize(raw)
        except Exception:  # noqa: BLE001
            value = raw
    text = _text(value).upper()
    if text not in DIFFICULTIES and isinstance(raw, str):
        legacy = _LEGACY_DIFFICULTY.get(_text(raw).lower())
        text = legacy or text
    if text in DIFFICULTIES:
        return text
    context_code = valid_difficulty((context or {}).get("difficulty"))
    if context_code:
        _warn(warnings, "AI 难度「%s」不合法，沿用上下文难度 %s"
              % (_text(raw)[:12] or "空", context_code))
        return context_code
    _warn(warnings, "AI 未给出有效难度（%s），暂按中性 %s，请人工核对"
          % (_text(raw)[:12] or "空", NEUTRAL_DIFFICULTY))
    return NEUTRAL_DIFFICULTY


def _candidate_list(context: dict[str, Any] | None, *keys: str) -> list[dict[str, Any]]:
    for key in keys:
        value = (context or {}).get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _module_candidates(context: dict[str, Any] | None) -> dict[str, str]:
    """规范 code / 中文名 → 规范 code 的映射；只收有 code 的候选。"""
    mapping: dict[str, str] = {}
    for item in _candidate_list(context, "modules", "module_options"):
        code = _text(item.get("code") or item.get("module_code") or item.get("id"))
        if not code:
            continue
        mapping[code.casefold()] = code
        name = _text(item.get("name"))
        if name:
            mapping.setdefault(name.casefold(), code)
    return mapping


def _is_chapter_row(row: dict[str, Any]) -> bool:
    code = _text(row.get("code") or row.get("id") or row.get("point_id"))
    return bool(re.search(r"\.M\d+$", code, re.I))


def _prefer_leaf_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """与 catalog.prefer_leaf 同口径：有末级知识点时只认末级，拒绝二级标签/章节节点。"""
    non_chapter = [row for row in rows if not _is_chapter_row(row)]
    base = non_chapter if non_chapter else rows
    codes = [_text(row.get("code") or row.get("id") or row.get("point_id")).casefold()
             for row in base]
    wanted = [code for code in codes if code]
    leaves: list[dict[str, Any]] = []
    for row, code in zip(base, codes):
        if code and any(other != code and other.startswith(code + ".")
                        for other in wanted):
            continue
        leaves.append(row)
    return leaves if leaves else base


def _knowledge_candidates(context: dict[str, Any] | None
                          ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    rows = _prefer_leaf_rows(_candidate_list(context, "knowledge_points", "knowledge_options"))
    index: dict[str, dict[str, Any]] = {}
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        point_id = _text(row.get("id") or row.get("code") or row.get("point_id"))
        code = _text(row.get("code") or row.get("id") or row.get("point_id"))
        name = _text(row.get("name"))
        if not point_id or not (code or name):
            continue
        modules = row.get("module_codes")
        module_codes = [str(item) for item in (modules if isinstance(modules, list) else [])
                        if _text(item)]
        entry = {"id": point_id, "code": code, "name": name or code or point_id,
                 "module_codes": module_codes}
        cleaned.append(entry)
        for token in (point_id, code, name):
            if token:
                index.setdefault(token.casefold(), entry)
    return index, cleaned


def _token_values(raw: Any) -> list[Any]:
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, dict):
        return [raw]
    text = _text(raw)
    if not text:
        return []
    return [part for part in _TOKEN_SPLIT.split(text) if part]


def normalize_ai_fields(document: dict[str, Any], context: dict[str, Any] | None = None,
                        warnings: list[str] | None = None) -> dict[str, Any]:
    """模型输出 → ``{difficulty, module_code, knowledge_point_ids, knowledge_names}``。"""
    source = document if isinstance(document, dict) else {}
    ctx = context if isinstance(context, dict) else {}
    warnings = warnings if warnings is not None else []

    difficulty = normalize_difficulty(source.get("difficulty"), ctx, warnings)

    raw_module = _text(source.get("module_code") or source.get("module") or "")
    module_map = _module_candidates(ctx)
    module_code = ""
    if raw_module:
        if not module_map:
            _warn(warnings, "AI 给出了模块「%s」，但本次没有模块候选字典，已忽略"
                  % raw_module[:24])
        else:
            module_code = module_map.get(raw_module.casefold(), "")
            if not module_code:
                _warn(warnings, "AI 模块「%s」不在候选模块里，已忽略" % raw_module[:24])

    knowledge_index, _rows = _knowledge_candidates(ctx)
    raw_points = source.get("knowledge_points")
    if raw_points is None and source.get("knowledge_point_ids") is not None:
        raw_points = source.get("knowledge_point_ids")
    point_ids: list[str] = []
    point_names: dict[str, str] = {}
    module_sets: list[list[str]] = []
    tokens = _token_values(raw_points)
    for raw_token in tokens:
        token_text = _text(raw_token)
        if isinstance(raw_token, dict):
            token_text = _text(raw_token.get("id") or raw_token.get("code")
                               or raw_token.get("name"))
        if not token_text:
            continue
        if not knowledge_index:
            _warn(warnings, "AI 给出了知识点「%s」，但本次没有知识点候选字典，已忽略"
                  % token_text[:24])
            break
        entry = knowledge_index.get(token_text.casefold())
        if entry is None:
            _warn(warnings, "AI 知识点「%s」不在候选字典里，已忽略" % token_text[:24])
            continue
        point_id = entry["id"]
        if point_id in point_ids:
            continue
        if len(point_ids) >= KNOWLEDGE_LIMIT:
            _warn(warnings, "AI 知识点超过 %d 个，多出的「%s」已忽略"
                  % (KNOWLEDGE_LIMIT, token_text[:24]))
            continue
        point_ids.append(point_id)
        point_names[point_id] = entry["name"]
        if entry["module_codes"]:
            module_sets.append(list(entry["module_codes"]))

    # 模型没给模块或给了候选外模块时，若所选知识点在字典里唯一指向一个模块，按
    # 桥表候选补出（仍只认候选模块，跨模块/没模块保持空串）。
    if not module_code and module_sets and module_map:
        common = module_sets[0][:]
        for extra in module_sets[1:]:
            common = [code for code in common if code in extra]
        if len(common) == 1:
            mapped = module_map.get(common[0].casefold(), "")
            if mapped:
                module_code = mapped

    return {
        "difficulty": difficulty,
        "module_code": module_code,
        "knowledge_point_ids": point_ids,
        "knowledge_names": point_names,
    }


__all__ = [
    "DIFFICULTIES",
    "KNOWLEDGE_LIMIT",
    "NEUTRAL_DIFFICULTY",
    "normalize_ai_fields",
    "normalize_difficulty",
    "valid_difficulty",
]
