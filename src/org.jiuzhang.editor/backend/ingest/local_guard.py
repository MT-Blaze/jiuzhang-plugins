"""本地引擎并发安全闸：共享实例/单活座引擎一律串行，按引擎各用一把锁。

解析池放开本地并发后，同一台机器上会同时跑多份卷子。本地引擎分两类：

- **共享实例**：RapidOCR 的 ``RapidOCR`` 对象缓存在模块里，内部流水线不是
  可重入实现；两个线程同时 ``engine(arr)`` 会抢同一份中间状态。→ ``ocr`` 锁。
- **单活座服务**：本地 MinerU（起服时钉死 ``--concurrency 1``）与本地 VLM
  （llama-server 默认单槽，且失败重起逻辑不能并发）共用一份进程与端口。
  客户端并发只会把请求堆在服务队列里，还容易撞上等待超时。→ ``mineru_local``
  / ``vlm_local`` 锁，把一次完整调用串行化。
- **每次独立实例**：YOLO 每次 ``detect`` 自行加载 ONNX 会话，实例本身不共享；
  但并发加载会成倍占显存/内存，GPU 机器最容易一起 OOM。→ ``yolo`` 锁，
  把「选档 + 加载 + 推理」串行，失败照旧显性交云端。

版面 ``python`` 与页图渲染走 PDFium 子进程隔离（一份卷一个进程），不进这把
闸；OCR 之外的切题计算是纯函数，也不进闸。

锁按引擎名分开，互不阻塞：OCR 忙时不挡 VLM；同一引擎内再嵌套调用用
``RLock``，不会自锁。``set_enabled(False)`` 只用于排障对照——退回无锁直通，
正常运行时必须保持开启。
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

_ENGINE_LOCKS = {name: threading.RLock()
                 for name in ("ocr", "yolo", "mineru_local", "vlm_local")}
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
