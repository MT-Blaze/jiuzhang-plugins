"""兼容面的宿主状态：题篮与工作区教材偏好。

题篮是宿主托管的跨插件选题集合；旧 ``/api/basket`` 现在由本插件承接，
仍落在当前工作区 ``basket.toml``，格式与上限不变。教材偏好读工作区登记表，
两份状态都走 SDK 的 TOML 门面，不直接 import 底座。
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from jzo_plugin_sdk import state as sdk_state

from . import runtime

MAX_BASKET = 200
LOCAL_TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()


class BasketError(Exception):
    pass


def now_iso() -> str:
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def _basket_path() -> Path:
    return runtime.workspace_data_dir() / "basket.toml"


def _read() -> dict[str, Any]:
    data = sdk_state.load_table(_basket_path(), {"items": []})
    if not isinstance(data.get("items"), list):
        return {"items": []}
    items = [
        item
        for item in data["items"]
        if isinstance(item, dict)
        and isinstance(item.get("question_id"), str) and item["question_id"]
        and isinstance(item.get("plugin_id"), str) and item["plugin_id"]
    ]
    return {"items": items[:MAX_BASKET]}


def _write(items: list[dict[str, Any]]) -> None:
    sdk_state.save(_basket_path(), {"updated_at": now_iso(), "items": items})


def list_items() -> list[dict[str, Any]]:
    with _lock:
        return _read()["items"]


def add(plugin_id: str, question_ids: Iterable[str]) -> list[dict[str, Any]]:
    wanted: list[str] = []
    for question_id in question_ids:
        if (isinstance(question_id, str) and question_id.startswith("q_")
                and question_id not in wanted):
            wanted.append(question_id)
    if not wanted:
        raise BasketError("至少给一个合法的题目 ID")
    with _lock:
        items = _read()["items"]
        existing = {item["question_id"] for item in items}
        for question_id in wanted:
            if question_id in existing:
                continue
            if len(items) >= MAX_BASKET:
                raise BasketError(f"题篮最多 {MAX_BASKET} 题，请先移除一些题目。")
            items.append({
                "question_id": question_id, "plugin_id": plugin_id, "added_at": now_iso(),
            })
            existing.add(question_id)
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


def replace(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        question_id = item.get("question_id")
        plugin_id = item.get("plugin_id")
        if not isinstance(question_id, str) or not isinstance(plugin_id, str):
            continue
        if question_id in seen:
            continue
        seen.add(question_id)
        cleaned.append({
            "question_id": question_id,
            "plugin_id": plugin_id,
            "added_at": item.get("added_at") or now_iso(),
        })
        if len(cleaned) >= MAX_BASKET:
            break
    with _lock:
        _write(cleaned)
        return cleaned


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
    "replace",
]
