"""题篮与题目包：跨插件共享的组卷选题集合、交换包解析。

题篮落在当前工作区 ``data/basket.toml``，原子写入，上限 200 题；
包格式与 ``app/core/question_contract.py`` 同源，导入校验由兼容存储层负责。
"""

from __future__ import annotations

import os
import tempfile
import threading
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from . import runtime
from jzo_plugin_sdk.transfer import (  # noqa: F401
    BUNDLE_FORMAT,
    BUNDLE_FORMAT_VERSION,
    MAX_BUNDLE_BYTES,
    TransferError,
    build_bundle,
    looks_like_zip,
    parse_bundle,
)

MAX_BASKET = 200
LOCAL_TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()


class BasketError(Exception):
    pass


def _path() -> Path:
    return runtime.workspace_data_dir() / "basket.toml"


def _now() -> str:
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def _read() -> list[dict[str, Any]]:
    path = _path()
    if not path.is_file():
        return []
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    items = data.get("items")
    if not isinstance(items, list):
        return []
    return [
        item for item in items
        if isinstance(item, dict)
        and isinstance(item.get("question_id"), str) and item["question_id"]
        and isinstance(item.get("plugin_id"), str) and item["plugin_id"]
    ][:MAX_BASKET]


def _quote(value: Any) -> str:
    text = str(value or "").replace("\\", "\\\\").replace('"', '\\"')
    return '"' + text.replace("\n", "\\n") + '"'


def _write(items: list[dict[str, Any]]) -> None:
    lines = [f"updated_at = {_quote(_now())}"]
    for item in items:
        lines.append("")
        lines.append("[[items]]")
        lines.append(f"question_id = {_quote(item.get('question_id'))}")
        lines.append(f"plugin_id = {_quote(item.get('plugin_id'))}")
        lines.append(f"added_at = {_quote(item.get('added_at') or _now())}")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=".basket-", suffix=".tmp", delete=False
    )
    try:
        handle.write("\n".join(lines) + "\n")
        handle.close()
        os.replace(handle.name, path)
    except BaseException:
        handle.close()
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def list_items() -> list[dict[str, Any]]:
    with _lock:
        return _read()


def add(plugin_id: str, question_ids: Iterable[str]) -> list[dict[str, Any]]:
    wanted: list[str] = []
    for question_id in question_ids:
        if isinstance(question_id, str) and question_id.startswith("q_") \
                and question_id not in wanted:
            wanted.append(question_id)
    if not wanted:
        raise BasketError("至少给一个合法的题目 ID")
    with _lock:
        items = _read()
        existing = {item["question_id"] for item in items}
        for question_id in wanted:
            if question_id in existing:
                continue
            if len(items) >= MAX_BASKET:
                raise BasketError(f"题篮最多 {MAX_BASKET} 题，请先移除一些题目。")
            items.append({"question_id": question_id, "plugin_id": plugin_id,
                          "added_at": _now()})
            existing.add(question_id)
        _write(items)
        return items


def remove(question_id: str) -> list[dict[str, Any]]:
    with _lock:
        items = _read()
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
        cleaned.append({"question_id": question_id, "plugin_id": plugin_id,
                        "added_at": item.get("added_at") or _now()})
        if len(cleaned) >= MAX_BASKET:
            break
    with _lock:
        _write(cleaned)
        return cleaned
