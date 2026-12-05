"""引擎字典载荷的进程内缓存：拼音只算一次，别让每个请求都重算上千行。

拼音（initials / pinyin）是纯函数但很贵：347 所学校（全称 + 简称）+ 3214 个地区
+ 18 个类型 / 层级，一次全量 300 毫秒上下，而读一遍库只要 20 毫秒。录题端的预填
只有 100 毫秒软预算（autofill_store.DICT_BUDGET_SECONDS），每个请求都现算就会把
整批预填打成「降级」。所以这里按**整份载荷**缓存 60 秒。

两个调用方、两套载荷、同一套缓存与失效钩子（2026-12-05 性能军令）：
- 录题端预填要的 bank.provider.dictionaries()（学校 + 地区 + 两级字典）；
- 录题面板要的 /api/bank/engine/meta（五张基础表 + 类型 / 层级 / 地区 + 模块）。
两份载荷各自的拼音都只在**缓存未命中时**算一次，互不覆盖，失效一起失效——
键就是 cached(builder, key=...) 的那个字符串，两个键同一把锁、同一个 TTL。

- 命中直接回缓存（列表浅拷贝、行 dict 共享），**调用方只许读，不许改行**；
- 首算只发生在缓存空 / 过期 / 被 invalidate 之后，发生一次就够；
- 学校字典写入（新增、简称回写）与字典控制台写入后必须 invalidate，
  否则老师刚改的字要等 60 秒才看得见；
- 全空载荷（引擎还没建库 / 读失败）**不缓存**，别把一次故障冻 60 秒。

2026-12-05 用户军令：缓存要有失效钩子，命中必须 <5ms。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

DICT_TTL_SECONDS = 60.0
# 两份载荷的键：预填字典与面板 meta 各占一格，互不覆盖，失效一起失效。
DICT_KEY = "dict"
META_KEY = "meta"

_LOCK = threading.Lock()
# 键 → （载荷, 落缓存的时刻）。时刻用 monotonic，墙钟跳变不算过期。
_SLOTS: dict[str, tuple[dict[str, Any], float]] = {}
# 首算耗时：给日志与验收留个实测数字，不参与判定。
LAST_BUILD_MS = 0.0


def _copy(data: dict[str, Any]) -> dict[str, Any]:
    """浅拷贝一层：列表换新的壳，行 dict 共享（行只读，绝不回写字典）。"""
    return {
        key: list(value) if isinstance(value, list) else value
        for key, value in data.items()
    }


def _usable(data: Any) -> bool:
    """有没有真内容：六类字典全空就当没读到，不往缓存里放。"""
    if not isinstance(data, dict) or not data:
        return False
    return any(bool(value) for value in data.values())


def _fresh(key: str, ttl: float) -> tuple[dict[str, Any], float] | None:
    """这一格还在保质期内就回它；没有 / 过期回 None。"""
    slot = _SLOTS.get(key)
    if slot is None or time.monotonic() - slot[1] >= ttl:
        return None
    return slot


def cached(
    builder: Callable[[], dict[str, Any]],
    *,
    ttl: float = DICT_TTL_SECONDS,
    key: str = DICT_KEY,
) -> dict[str, Any]:
    """取字典载荷：命中缓存直接回，未命中才调 builder 重算并缓存。"""
    global LAST_BUILD_MS
    hit = _fresh(key, ttl)
    if hit is not None:
        return _copy(hit[0])
    with _LOCK:
        hit = _fresh(key, ttl)
        if hit is not None:
            return _copy(hit[0])
        started = time.monotonic()
        built = builder()
        spent = (time.monotonic() - started) * 1000.0
        if _usable(built):
            _SLOTS[key] = (built, time.monotonic())
            LAST_BUILD_MS = spent
        return _copy(built)


def invalidate(key: str | None = None) -> None:
    """丢掉缓存：字典写完立刻调一次，下一次读必须看到新内容。

    不给 key 就清所有格——学校 / 地区 / 字典控制台是一份数据的几面，
    只清一格会让两份载荷对不上。
    """
    with _LOCK:
        if key is None:
            _SLOTS.clear()
            return
        _SLOTS.pop(key, None)


def warm(
    builder: Callable[[], dict[str, Any]],
    *,
    key: str = DICT_KEY,
) -> float:
    """启动时先算一遍塞进缓存，把首算从第一个请求里挪走；回本次耗时（毫秒）。"""
    cached(builder, key=key)
    return LAST_BUILD_MS


def build_ms(key: str) -> float:
    """读最近一次首算的耗时（毫秒）；只给日志与验收，不参与判定。"""
    return LAST_BUILD_MS if key in _SLOTS else 0.0


__all__ = [
    "DICT_KEY",
    "DICT_TTL_SECONDS",
    "LAST_BUILD_MS",
    "META_KEY",
    "build_ms",
    "cached",
    "invalidate",
    "warm",
]
