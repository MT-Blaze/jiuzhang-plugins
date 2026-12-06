"""参考地区的使用频次：pending.db 的 region_pick_stats，只影响候选排序。

与学校那套（school_pick_stats / school_catalog）同一套规矩：

- **只住录题端自己的库**：region_id 与 dim_regions.id 同号，题库引擎的 schema
  与区划字典一个字节都不动；
- **选中一次 = pick_count + 1**：last_used_at 同步更新，同一 id 连续调用就是累加；
- **频次不参与命中判定**：它只在同一命中档内换次序，搜不到的地区仍然搜不到；
- **读不到就不排频次**：表还没建、库暂时锁住，都只当「这次一律 0 次」，
  绝不让地区选择框跟着挂掉；
- **未知 id 静默忽略**：回 recorded=false 并由调用方记日志，绝不 500，
  也不落一行指向不存在的区划。

区划本体由 bank.provider.dictionaries 的只读快照提供（school_catalog.snapshot），
本模块只读它来确认「这个 region_id 真的存在」。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .. import db as pending_db
from . import school_catalog

logger = logging.getLogger("jzo.plugin.org.jiuzhang.editor")

# 频次只影响排序：短缓存让连续敲字不必每次读表，写完立刻失效。
PICK_TTL_SECONDS = 5.0

_lock = threading.Lock()
_picks: dict[int, int] | None = None
_picks_at = 0.0


def invalidate_picks() -> None:
    """丢掉频次快照：记过一次使用后立刻失效，下一次读就是新次数。"""
    global _picks, _picks_at
    with _lock:
        _picks = None
        _picks_at = 0.0


def pick_counts(*, force: bool = False) -> dict[int, int]:
    """region_id -> 被选中的次数：只回 pick_count > 0 的稀疏表。

    频次是排序的锦上添花：表还没建、库锁住、行是脏值，一律当这一条没记过，
    绝不让地区候选跟着失败。
    """
    global _picks, _picks_at
    now = time.monotonic()
    if not force and _picks is not None and now - _picks_at < PICK_TTL_SECONDS:
        return _picks
    with _lock:
        if not force and _picks is not None and time.monotonic() - _picks_at < PICK_TTL_SECONDS:
            return _picks
        loaded: dict[int, int] = {}
        try:
            con = pending_db.connect()
            try:
                rows = con.execute(
                    "SELECT region_id, pick_count FROM region_pick_stats"
                    " WHERE pick_count > 0"
                ).fetchall()
                for row in rows:
                    try:
                        ident = int(row["region_id"])
                        count = int(row["pick_count"])
                    except (TypeError, ValueError):
                        continue
                    if ident > 0 and count > 0:
                        loaded[ident] = count
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - 频次读不到只影响排序，绝不拦住选择
            loaded = {}
        _picks = loaded
        _picks_at = time.monotonic()
        return loaded


def bump(region_id: int) -> int:
    """给一个地区记一次使用：pick_count + 1、last_used_at = 现在，回新次数。"""
    ident = _as_region_id(region_id)
    if ident is None:
        raise ValueError("地区编号必须是正整数")
    stamp = pending_db.local_now().isoformat(timespec="seconds")
    con = pending_db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO region_pick_stats (region_id, pick_count, last_used_at)"
            " VALUES (?, 1, ?)"
            " ON CONFLICT(region_id) DO UPDATE SET"
            " pick_count = region_pick_stats.pick_count + 1,"
            " last_used_at = excluded.last_used_at",
            (ident, stamp),
        )
        row = con.execute(
            "SELECT pick_count FROM region_pick_stats WHERE region_id = ?", (ident,)
        ).fetchone()
        count = int(row["pick_count"]) if row is not None else 0
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    invalidate_picks()
    return count


def record_pick(region_id: Any) -> dict[str, Any]:
    """记一次「老师选中了这个地区」：只累加频次与时间，区划字典一个字节都不动。

    编号不合法、字典里没有这个区划、频次表暂时写不进去——三种情况都**静默忽略**
    并记一笔日志：频次只是排序的锦上添花，绝不能让一次选择因为记频次而失败。
    """
    ident = _as_region_id(region_id)
    if ident is None:
        logger.warning("地区频次回执的编号不合法：%s", str(region_id)[:40])
        return {"region_id": _raw_id(region_id), "recorded": False, "pick_count": 0}
    try:
        known = school_catalog.snapshot()["regions"]
        if ident not in known:
            logger.warning("地区频次回执指向区划字典里没有的编号：%s", ident)
            return {"region_id": ident, "recorded": False, "pick_count": 0}
        count = bump(ident)
    except Exception as exc:  # noqa: BLE001 - 频次失败只记日志，绝不升级成 500
        logger.warning("地区频次没记上（%s）：%s", ident, exc)
        return {"region_id": ident, "recorded": False, "pick_count": 0}
    return {"region_id": ident, "recorded": True, "pick_count": count}


def _raw_id(value: Any) -> int:
    """回执里的 region_id：能原样给整数就给，给不了就回 0（不编造编号）。"""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _as_region_id(value: Any) -> int | None:
    """严格解析区划主键：只认正整数，布尔 / 小数 / 负数 / 空串一律 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        if value != value or value != int(value) or value <= 0:
            return None
        return int(value)
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    try:
        number = int(text)
    except ValueError:
        return None
    return number if number > 0 else None


__all__ = ["bump", "invalidate_picks", "pick_counts", "record_pick"]
