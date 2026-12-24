"""题目文档里一题多解字段的读写小工具（纯函数，不碰磁盘/网络）。

约定与契约 3.2 一致：``solutions`` 是解析数组，``solution`` 恒等于主解正文。
入题/OCR/手工保存/入库前都会对题干、解析做同一套文本变换；每次变换后都要
把主解同步回 ``solution``，否则契约会判「主解内容与 solution 不一致」。
"""

from __future__ import annotations

from typing import Any, Callable


def entries(document: Any) -> list[dict[str, Any]]:
    """文档里的 solutions 条目（只返回 dict 引用，不改结构）。"""
    if not isinstance(document, dict):
        return []
    raw = document.get("solutions")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def primary_index(document: dict[str, Any]) -> int:
    items = entries(document)
    for index, item in enumerate(items):
        if item.get("is_primary") is True:
            return index
    return 0


def sync_primary(document: dict[str, Any]) -> None:
    """把主解内容写回 ``solution``，并保证 is_primary 恰好落在一条上。"""
    if not isinstance(document, dict):
        return
    raw = document.get("solutions")
    if not isinstance(raw, list) or not raw:
        return
    dicts = [item for item in raw if isinstance(item, dict)]
    if not dicts:
        return
    primary = next(
        (item for item in dicts if item.get("is_primary") is True), dicts[0])
    for item in dicts:
        item["is_primary"] = item is primary
    content = str(primary.get("content") or "")
    if content.strip():
        document["solution"] = content
    else:
        document.pop("solution", None)


def _ordered(document: dict[str, Any]) -> list[dict[str, Any]]:
    """文档解析 → 主解在前的条目清单（空正文不保留）。"""
    raw = entries(document)
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        title = str(item.get("title") or "").strip()
        entry: dict[str, Any] = {"content": content}
        if title:
            entry["title"] = title
        entry["is_primary"] = bool(item.get("is_primary"))
        cleaned.append(entry)
    if cleaned:
        primary = next(
            (index for index, item in enumerate(cleaned) if item["is_primary"]), 0)
        if 0 < primary < len(cleaned):
            cleaned.insert(0, cleaned.pop(primary))
        return cleaned
    text = str(document.get("solution") or "").strip()
    return [{"content": text, "is_primary": True}] if text else []


def add_solutions(current: dict[str, Any], incoming: dict[str, Any]
                  ) -> tuple[dict[str, Any], int] | None:
    """把一条（或多条）新解析接到当前题后面，返回 ``(patch, 新解法序号)``。

    只有当前题或新题本身用了 ``solutions`` 数组时才返回结构化补丁；两边都是
    旧单解文档时返回 None，调用方继续走原来的字符串追加口径（旧行为不变）。
    """
    from jzo_plugin_sdk.dedupe import normalize_text, solution_label

    current_multi = isinstance(current.get("solutions"), list) and bool(current["solutions"])
    incoming_multi = isinstance(incoming.get("solutions"), list) and bool(incoming["solutions"])
    if not current_multi and not incoming_multi:
        return None
    base = _ordered(current)
    extra = _ordered(incoming)
    used = {normalize_text(item["content"]) for item in base} - {""}
    added: list[dict[str, Any]] = []
    for item in extra:
        mark = normalize_text(item["content"])
        if not mark or mark in used:
            continue
        used.add(mark)
        added.append(item)
    if not base and not added:
        return None
    if not base:
        merged: list[dict[str, Any]] = []
        for index, item in enumerate(added):
            title = item.get("title") or ("" if index == 0 else solution_label(index))
            entry: dict[str, Any] = {"content": item["content"], "is_primary": index == 0}
            if title:
                entry["title"] = title
            merged.append(entry)
        patch = {"solution": merged[0]["content"], "solutions": merged}
        return patch, 1
    merged = []
    for index, item in enumerate(base):
        entry = {"content": item["content"], "is_primary": index == 0}
        if item.get("title"):
            entry["title"] = item["title"]
        merged.append(entry)
    ordinal = len(base)
    for item in added:
        title = item.get("title") or solution_label(len(merged))
        merged.append({"title": title, "content": item["content"], "is_primary": False})
    patch = {"solution": merged[0]["content"], "solutions": merged}
    return patch, ordinal


def replace_primary(document: dict[str, Any], content: str) -> None:
    """把新的主解正文写回文档：多解题只替换主解，单解题写 solution。"""
    if not isinstance(document, dict):
        return
    value = str(content or "")
    raw = document.get("solutions")
    if isinstance(raw, list) and raw:
        dicts = [item for item in raw if isinstance(item, dict)]
        if dicts:
            primary = next(
                (item for item in dicts if item.get("is_primary") is True), dicts[0])
            if value.strip():
                primary["content"] = value
                sync_primary(document)
                return
    if value.strip():
        document["solution"] = value
    else:
        document.pop("solution", None)


def map_texts(document: dict[str, Any], transform: Callable[[str], str]) -> None:
    """对 ``solution`` 与每条 ``solutions[].content`` 应用同一变换，再同步主解。"""
    if not isinstance(document, dict):
        return
    solution = document.get("solution")
    if isinstance(solution, str) and solution:
        document["solution"] = transform(solution)
    for item in entries(document):
        content = item.get("content")
        if isinstance(content, str) and content:
            item["content"] = transform(content)
    sync_primary(document)


__all__ = ["add_solutions", "entries", "map_texts", "primary_index", "replace_primary", "sync_primary"]
