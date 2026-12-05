"""引擎字典载荷的进程内缓存：拼音只算一次，别让每个请求都重算七百多行。

拼音（initials / pinyin）是纯函数但很贵：347 所学校（全称 + 简称）+ 370 个地区
+ 18 个类型 / 层级，一次全量约 200 毫秒，而读一遍库只要 20 毫秒。录题端的预填
只有 100 毫秒软预算（autofill_store.DICT_BUDGET_SECONDS），每个请求都现算就会把
整批预填打成「降级」。所以这里按**整份载荷**缓存 60 秒：

- 命中直接回缓存（列表浅拷贝、行 dict 共享），**调用方只许读，不许改行**；
- 首算只发生在缓存空 / 过期 / 被 invalidate 之后，发生一次就够；
- 学校字典写入（新增、简称回写）后必须 invalidate，否则老师刚加的学校搜不到；
- 全空载荷（引擎还没建库 / 读失败）**不缓存**，别把一次故障冻 60 秒。

2026-12-05 用户军令：缓存要有失效钩子，命中必须 <5ms。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

DICT_TTL_SECONDS = 60.0

_LOCK = threading.Lock()
_DATA: dict[str, Any] | None = None
_AT = 0.0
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


def cached(builder: Callable[[], dict[str, Any]], *, ttl: float = DICT_TTL_SECONDS) -> dict[str, Any]:
    """取字典载荷：命中缓存直接回，未命中才调 builder 重算并缓存。"""
    global _DATA, _AT, LAST_BUILD_MS
    now = time.monotonic()
    if _DATA is not None and now - _AT < ttl:
        return _copy(_DATA)
    with _LOCK:
        if _DATA is not None and time.monotonic() - _AT < ttl:
            return _copy(_DATA)
        started = time.monotonic()
        built = builder()
        spent = (time.monotonic() - started) * 1000.0
        if _usable(built):
            _DATA = built
            _AT = time.monotonic()
            LAST_BUILD_MS = spent
        return _copy(built)


def invalidate() -> None:
    """丢掉缓存：字典写完立刻调一次，下一次读必须看到新内容。"""
    global _DATA, _AT
    with _LOCK:
        _DATA = None
        _AT = 0.0


def warm(builder: Callable[[], dict[str, Any]]) -> float:
    """启动时先算一遍塞进缓存，把首算从第一个请求里挪走；回本次耗时（毫秒）。"""
    cached(builder)
    return LAST_BUILD_MS


__all__ = ["DICT_TTL_SECONDS", "cached", "invalidate", "warm"]
