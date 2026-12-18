"""解析池并发档：只认 1/2/4/8，默认单槽（改动前行为不变）。

前端随 ``ingest.files`` 带 ``parse_workers``；缺省、非数字、越界（含 16）
一律回 1。本地引擎（本地 OCR / YOLO / 本地 MinerU / 本地 VLM）与云端一样
认请求档：真正同时跑几份由 :class:`ParseGate` 限流，各本地引擎内部再用
``local_guard`` 把不可重入的共享实例串行化（见各引擎模块调用点）。

``JZO_LOCAL_ENGINE_CONCURRENCY=0`` 可把本地引擎退回旧的单槽硬锁，供排障用；
``set_local_concurrency`` 是同口径的进程内开关。默认开启。

``ParseGate`` 只做限流，不再给本地任务独占位；``exclusive`` 参数保留给
「整池独占」这类显式场景，当前解析链路不再使用。
"""

from __future__ import annotations

import os
import threading
from typing import Any

ALLOWED_WORKERS = (1, 2, 4, 8)
DEFAULT_WORKERS = 1
LOCAL_CONCURRENCY_ENV = "JZO_LOCAL_ENGINE_CONCURRENCY"


def _env_local_concurrency() -> bool:
    raw = os.environ.get(LOCAL_CONCURRENCY_ENV, "").strip().lower()
    return raw not in ("0", "false", "off", "no")


_LOCAL_CONCURRENCY = _env_local_concurrency()


def local_concurrency_enabled() -> bool:
    """本地引擎是否允许并发；关＝退回旧的单槽硬锁。"""
    return _LOCAL_CONCURRENCY


def set_local_concurrency(enabled: bool) -> None:
    """进程内开关（测试/排障用）；环境变量只在进程启动时读一次。"""
    global _LOCAL_CONCURRENCY
    _LOCAL_CONCURRENCY = bool(enabled)


# 计划步骤里只有这些真在云端；其余（ocr / yolo / mineru_local / vlm_local …）
# 一律按本地算，宁严勿松。
CLOUD_LAYOUT_STEPS = frozenset({"cloud"})
CLOUD_RECOGNIZE_STEPS = frozenset({"ai", "mineru"})


def normalize_workers(value: Any) -> int:
    """请求里的并发档 → 合法档。``True`` 不当 1 档，按非法值回 1。"""
    if isinstance(value, bool):
        return DEFAULT_WORKERS
    try:
        workers = int(value)
    except (TypeError, ValueError):
        return DEFAULT_WORKERS
    return workers if workers in ALLOWED_WORKERS else DEFAULT_WORKERS


def workers_for(value: Any, *, local: bool) -> int:
    """请求档 → 实际档；本地引擎默认同样认档，只有开关关掉才强制单槽。"""
    workers = normalize_workers(value)
    if local and not local_concurrency_enabled():
        return DEFAULT_WORKERS
    return workers


def _plan_local(steps: Any, cloud_steps: frozenset[str]) -> bool:
    """计划里只要有一级不是云端座就按本地算；空计划也保守算本地。"""
    rows = [str(step) for step in (steps or [])]
    if not rows:
        return True
    return any(step not in cloud_steps for step in rows)


def _layout_local(engine: Any) -> bool:
    from .layout import router

    picked = router.normalize_engine(engine)
    if picked == router.LAYOUT_AUTO:
        return True  # 自动先走本地 OCR / YOLO，失败才退云端
    return _plan_local(router.plan(picked), CLOUD_LAYOUT_STEPS)


def _recognize_local(engine: Any) -> bool:
    from . import registry
    from .recognize import router

    picked = router.normalize_engine(engine)
    if picked == router.RECOGNIZE_AUTO:
        try:
            seat = str(registry.auto_seats().get("auto_image_seat") or "")
        except Exception:  # noqa: BLE001 - 目录读不通就按本地保守处理
            return True
        if not seat or seat == router.RECOGNIZE_AUTO:
            return True
        picked = router.normalize_engine(seat)
    return _plan_local(router.plan(picked), CLOUD_RECOGNIZE_STEPS)


def engines_local(layout_engine: Any, recognize_engine: Any) -> bool:
    """任一颗引擎落在本地即 True；并发开关关掉时据此退回单槽。"""
    return _layout_local(layout_engine) or _recognize_local(recognize_engine)


def needs_load_guard(layout_engine: Any, recognize_engine: Any) -> bool:
    """解析任务是否受本机 CPU/内存负载自适应降档约束。

    MinerU 云端整卷主要是网络等待，8 个并发不应因本机瞬时 CPU 高被降档；
    只有真正吃本机算力的引擎链（本地 OCR / YOLO / 本地 MinerU / 本地 VLM 等）
    才进自适应降档。识别是否走 MinerU 云与正式派发共用 ``whole_binding``。
    """
    try:
        from .recognize import router as recognize_router

        if recognize_router.whole_binding(recognize_engine) is not None:
            return False
    except Exception:  # noqa: BLE001 - 判定失败时保守按本地重算处理
        return True
    return engines_local(layout_engine, recognize_engine)


class ParseGate:
    """解析池闸门：按档位限流，云端与本地走同一套排队规则。

    线程池固定按最大档（8）开，真正能同时跑几个由本闸门现算：
    ``set_limit`` 改档立即对排队中的任务生效；已经跑起来的任务不强行停。
    ``exclusive`` 保留给显式整池独占；当前解析链路不再使用。
    """

    def __init__(self, limit: int = DEFAULT_WORKERS) -> None:
        self._cond = threading.Condition()
        self._limit = normalize_workers(limit)
        self._active = 0
        self._active_guarded = 0
        self._waiting = 0
        self._exclusive = False
        self._waiting_exclusive = 0

    @property
    def limit(self) -> int:
        with self._cond:
            return self._limit

    def busy(self) -> bool:
        """有任务在跑或在排队＝解析池忙；空闲时不采样系统负载。"""
        with self._cond:
            return bool(self._active or self._waiting or self._waiting_exclusive
                        or self._exclusive)

    def guard_busy(self) -> bool:
        """有需要本机负载保护的任务在跑（云端 MinerU 任务不计入）。"""
        with self._cond:
            return self._active_guarded > 0

    def set_limit(self, limit: int) -> None:
        with self._cond:
            self._limit = normalize_workers(limit)
            self._cond.notify_all()

    def acquire(self, exclusive: bool = False, *, guard: bool = True) -> None:
        with self._cond:
            if exclusive:
                self._waiting_exclusive += 1
                try:
                    while self._active or self._exclusive:
                        self._cond.wait()
                    self._exclusive = True
                finally:
                    self._waiting_exclusive -= 1
                return
            self._waiting += 1
            try:
                while (self._active >= self._limit or self._exclusive
                       or self._waiting_exclusive):
                    self._cond.wait()
                self._active += 1
                if guard:
                    self._active_guarded += 1
            finally:
                self._waiting -= 1

    def release(self, exclusive: bool = False, *, guard: bool = True) -> None:
        with self._cond:
            if exclusive:
                self._exclusive = False
            else:
                self._active = max(0, self._active - 1)
                if guard:
                    self._active_guarded = max(0, self._active_guarded - 1)
            self._cond.notify_all()
