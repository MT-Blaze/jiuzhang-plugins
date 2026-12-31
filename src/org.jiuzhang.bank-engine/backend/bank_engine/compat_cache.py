"""按库文件指纹失效的进程内读缓存。

题库读多写少：目录、筛选结果、筛选计数与字典映射在库未变时可安全复用。
指纹取库文件（含 WAL）的 mtime_ns + size；任何写提交后指纹变化，旧键自然失效，
不需要调用方手工清缓存。进程内显式 ``invalidate()`` 供写路径立即清空。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Hashable

MAX_ENTRIES = 256
_LOCK = threading.Lock()
_CACHES: dict[str, OrderedDict[Hashable, Any]] = {}


def file_signature(path: Path | str) -> tuple:
    """库文件指纹；文件暂时不存在时返回稳定哨兵。

    WAL 在「最后一个连接关闭」时会被删除 / 清空，空 WAL 的 mtime 随每次连接抖动，
    不能进指纹；只有存在未 checkpoint 的非空 WAL 时才把它并入（外部长连接写入场景）。
    """
    base = str(path)
    try:
        stat = os.stat(base)
        parts: list[tuple] = [(base, stat.st_mtime_ns, stat.st_size)]
    except OSError:
        parts = [(base, None, None)]
    wal = base + "-wal"
    try:
        stat = os.stat(wal)
        if stat.st_size > 0:
            parts.append((wal, stat.st_mtime_ns, stat.st_size))
    except OSError:
        pass
    return tuple(parts)


def signature(conn: sqlite3.Connection) -> tuple:
    """当前连接主库的文件指纹；内存库退化为连接对象（不跨连接复用）。"""
    try:
        for row in conn.execute("PRAGMA database_list"):
            if str(row[1]) == "main" and row[2]:
                return file_signature(str(row[2]))
    except sqlite3.Error:
        pass
    return ("memory", id(conn))


def get(name: str, key: Hashable) -> Any:
    with _LOCK:
        table = _CACHES.get(name)
        if table is not None and key in table:
            table.move_to_end(key)
            return table[key]
    return None


def put(name: str, key: Hashable, value: Any, *,
        max_entries: int = MAX_ENTRIES) -> None:
    with _LOCK:
        table = _CACHES.setdefault(name, OrderedDict())
        table[key] = value
        table.move_to_end(key)
        while len(table) > max_entries:
            table.popitem(last=False)


def cached(name: str, key: Hashable, builder: Callable[[], Any], *,
           max_entries: int = MAX_ENTRIES) -> Any:
    """取缓存或计算一次；key 必须已包含 :func:`signature` 结果。"""
    hit = get(name, key)
    if hit is not None:
        return hit
    value = builder()
    put(name, key, value, max_entries=max_entries)
    return value


def invalidate(name: str | None = None) -> None:
    """清空全部或某个命名缓存；写路径提交后调用。"""
    with _LOCK:
        if name is None:
            _CACHES.clear()
        else:
            _CACHES.pop(name, None)


__all__ = [
    "cached", "file_signature", "get", "invalidate", "put", "signature",
]
