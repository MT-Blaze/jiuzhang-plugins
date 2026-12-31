"""兼容面的宿主状态：题篮与工作区教材偏好。

题篮是宿主托管的跨插件选题集合；旧 ``/api/basket`` 现在由本插件承接，
仍落在当前工作区 ``basket.toml``，格式与上限不变。教材偏好读工作区登记表，
两份状态都走 SDK 的 TOML 门面，不直接 import 底座。
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jzo_plugin_sdk import state as sdk_state

from . import runtime

MAX_BASKET = 200
LOCAL_TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()
# 题篮文件指纹 → 行列表；任何写入（含外部改文件）指纹变化即失效。
_cache: tuple[tuple | None, list[dict[str, Any]]] | None = None


def _file_sig(path: Path) -> tuple | None:
    try:
        stat = os.stat(path)
        return (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


class BasketError(Exception):
    pass


def now_iso() -> str:
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def _basket_path() -> Path:
    return runtime.workspace_data_dir() / "basket.toml"


def _read() -> dict[str, Any]:
    global _cache
    path = _basket_path()
    sig = _file_sig(path)
    if _cache is not None and _cache[0] == sig:
        return {"items": list(_cache[1])}
    data = sdk_state.load_table(path, {"items": []})
    if not isinstance(data.get("items"), list):
        items: list[dict[str, Any]] = []
    else:
        items = [
            item
            for item in data["items"]
            if isinstance(item, dict)
            and isinstance(item.get("question_id"), str) and item["question_id"]
            and isinstance(item.get("plugin_id"), str) and item["plugin_id"]
        ][:MAX_BASKET]
    _cache = (sig, items)
    return {"items": list(items)}


def _write(items: list[dict[str, Any]]) -> None:
    global _cache
    path = _basket_path()
    sdk_state.save(path, {"updated_at": now_iso(), "items": items})
    _cache = (_file_sig(path), list(items))


def list_items() -> list[dict[str, Any]]:
    with _lock:
        return _read()["items"]


def add(question_id: str, plugin_id: str) -> list[dict[str, Any]]:
    """加入题篮：同题已在篮里时幂等返回，不改动原有顺序。"""
    with _lock:
        items = _read()["items"]
        if any(item.get("question_id") == question_id for item in items):
            return items
        if len(items) >= MAX_BASKET:
            raise BasketError(f"题篮最多 {MAX_BASKET} 题，请先移除部分题目")
        items.append({"question_id": question_id, "plugin_id": plugin_id})
        _write(items)
        return items


def remove(question_id: str) -> list[dict[str, Any]]:
    with _lock:
        items = _read()["items"]
        kept = [item for item in items if item.get("question_id") != question_id]
        if len(kept) == len(items):
            raise BasketError(f"题篮里没有 {question_id}")
        _write(kept)
        return kept


def clear() -> list[dict[str, Any]]:
    with _lock:
        _write([])
        return []


def _workspaces_path() -> Path:
    return runtime.root_data_dir() / "workspaces.toml"


def active_textbook_id(items: list[dict[str, Any]]) -> str:
    """工作区偏好优先；失效或未选时回落题库默认版本。"""
    data = sdk_state.load_table(_workspaces_path())
    rows = data.get("workspaces")
    entry = next(
        (row for row in rows if isinstance(row, dict)
         and row.get("id") == runtime.workspace_id()),
        None,
    ) if isinstance(rows, list) else None
    chosen = str((entry or {}).get("textbook_id") or "").strip()
    known = {str(item["id"]) for item in items}
    if chosen and chosen in known:
        return chosen
    return next((str(item["id"]) for item in items if item.get("is_default")), "")


__all__ = [
    "BasketError",
    "LOCAL_TZ",
    "MAX_BASKET",
    "active_textbook_id",
    "add",
    "clear",
    "list_items",
    "now_iso",
    "remove",
]
