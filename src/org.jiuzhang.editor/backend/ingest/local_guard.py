'本地引擎并发安全闸：共享实例/单活座引擎一律串行，按引擎各用一把锁。'
from __future__ import annotations
import threading
from contextlib import contextmanager
from typing import Iterator
_ENGINE_LOCKS = {name: threading.RLock()
                 for name in ("mineru_local",)}
_ENABLED = True
def enabled() -> bool:
    return _ENABLED
def set_enabled(value: bool) -> None:
    """排障开关：关掉后所有本地引擎锁直通（默认开，不随请求变化）。"""
    global _ENABLED
    _ENABLED = bool(value)
def lock_for(engine: str) -> threading.RLock:
    """取某本地引擎的锁；引擎名不在名单里就新建一把并登记。"""
    lock = _ENGINE_LOCKS.get(str(engine))
    if lock is None:
        lock = _ENGINE_LOCKS[str(engine)] = threading.RLock()
    return lock
@contextmanager
def serialized(engine: str) -> Iterator[None]:
    """本地引擎调用边界：同一引擎同一时刻只允许一个线程进出。"""
    if not _ENABLED:
        yield
        return
    with lock_for(engine):
        yield
__all__ = ["enabled", "set_enabled", "lock_for", "serialized"]
