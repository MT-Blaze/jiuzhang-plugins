"""学校字典的检索与回写：dim_schools（题库引擎）↔ 工作区 schools 表。

为什么要多这一层：工作区 schools 表只登记「这一批真用过的学校」，出厂 347 行
学校在 dim_schools 里。老师搜「哈三中」时若只查工作区表，候选是空的；所以
检索必须把引擎字典并进来，选中后再按 code（= sch_ 号）登记进工作区表。

读写口径：
- **读**：只看 bank.provider.dictionaries() 的现成只读快照（不新写 SQL、
  不碰题库库文件），进程内缓存 30 秒，写完字典立刻失效；
- **写**：简称回写走 bank.provider.upsert_school（code 与工作区 ID 同一个），
  真去动 dim_schools 的只有这一条既有写路径；
- **匹配**：包含即命中，前缀优先；空格与「市 / 省 / 区 / 县」、序数「第」在比较时
  一律抹平——「哈尔滨三中」要认得出「哈尔滨市第三中学校」；
- **拼音**：查询是纯字母时，再比一遍引擎给的四个串——`initials` / `pinyin`（全称）
  与 `short_initials` / `short_pinyin`（简称）。「hsz」「hasanzhong」「ha」都要认得出
  「哈三中」，「daqingshiyan」要认得出「大庆实验中学」。拼音由题库引擎在字典载荷里算好
  （跟着那份 60 秒缓存走），这里只做匹配，绝不在录题端重算一遍。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

from jzo_plugin_sdk import backends as backend_client

from .autofill_school import region_hit

logger = logging.getLogger("jzo.plugin.org.jiuzhang.editor")

PROVIDER = "bank.provider"
# 字典快照在进程里留多久：老师改完简称最多半分钟就对上；每次敲字不必重查引擎。
CACHE_TTL_SECONDS = 30.0
# 比较时抹平的字：空白 + 行政后缀 + 序数「第」。
_IGNORED = re.compile(r"[\s第省市县区]+")
# 只有纯字母查询才去比拼音首字母：中文 / 数字混着的查询照旧只比名字。
_LETTERS = re.compile(r"^[a-z]+$")

_lock = threading.Lock()
_catalog: dict[str, Any] | None = None
_loaded_at = 0.0


def _norm(value: Any) -> str:
    """比较用的规范形：小写、去空白、去行政后缀与「第」。"""
    return _IGNORED.sub("", str(value or "")).lower()


def _letters(value: Any) -> str:
    """引擎给的拼音串（首字母或全拼）：已经是小写，这里只做清洗，缺了就回空串。"""
    return str(value or "").strip().lower()


def _as_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def invalidate() -> None:
    """丢掉进程内快照：字典写完后必须调一次，下一位老师立刻看到新简称。"""
    global _catalog, _loaded_at
    with _lock:
        _catalog = None
        _loaded_at = 0.0


def _fetch() -> dict[str, Any] | None:
    """一次引擎字典读取；引擎没装 / 没起来时回 None（字典缺席是常态，绝不抛）。"""
    try:
        found = backend_client.call(PROVIDER, "dictionaries")
    except Exception:  # noqa: BLE001 - 题库不可用不该把录题面板带崩
        return None
    if not isinstance(found, dict):
        return None
    schools: list[dict[str, Any]] = []
    for row in found.get("schools") or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip()
        name = str(row.get("name") or "").strip()
        if not code or not name:
            continue
        schools.append({
            "id": code,
            "full_name": name,
            "short_name": str(row.get("short_name") or "").strip(),
            "region_id": _as_int(row.get("region_id")),
            "engine_id": _as_int(row.get("id")),
            # 拼音由引擎算（pinyin 只住在题库引擎里）：这里原样带过来，缺了就是空串。
            "initials": _letters(row.get("initials")),
            "pinyin": _letters(row.get("pinyin")),
            "short_initials": _letters(row.get("short_initials")),
            "short_pinyin": _letters(row.get("short_pinyin")),
        })
    regions: dict[int, dict[str, Any]] = {}
    for row in found.get("regions") or []:
        if not isinstance(row, dict):
            continue
        ident = _as_int(row.get("id"))
        if ident is None:
            continue
        regions[ident] = {
            "id": ident,
            "name": str(row.get("name") or ""),
            "level": int(row.get("level") or 0),
            "parent_id": _as_int(row.get("parent_id")),
        }
    return {"schools": schools, "regions": regions, "at": time.monotonic()}


def snapshot(*, force: bool = False) -> dict[str, Any]:
    """进程内缓存的字典快照；读不到时回空表而不是抛错。"""
    global _catalog, _loaded_at
    now = time.monotonic()
    if not force and _catalog is not None and now - _loaded_at < CACHE_TTL_SECONDS:
        return _catalog
    with _lock:
        if not force and _catalog is not None and time.monotonic() - _loaded_at < CACHE_TTL_SECONDS:
            return _catalog
        loaded = _fetch()
        if loaded is None:
            loaded = {"schools": [], "regions": {}, "at": now}
        _catalog = loaded
        _loaded_at = loaded["at"]
        return loaded


def places(region_id: Any, regions: dict[int, dict[str, Any]] | None = None) -> tuple[str, str, int | None]:
    """region_id → (市级名, 省级名, 省级 ID)。挂在省上的学校只回省名。"""
    pool = regions if regions is not None else snapshot()["regions"]
    ident = _as_int(region_id)
    if ident is None:
        return "", "", None
    city = pool.get(ident)
    if city is None:
        return "", "", None
    parent_id = city.get("parent_id")
    parent = pool.get(parent_id) if parent_id is not None else None
    if parent is None:
        # level=1 的省：市级一栏留空，省名照旧带出去。
        return "", str(city.get("name") or ""), ident
    return str(city.get("name") or ""), str(parent.get("name") or ""), int(parent["id"])


def has_short(row: dict[str, Any]) -> bool:
    """有没有「真简称」：空串或与全称一模一样都算没有（出厂种子里有 60 行这样）。"""
    short = str(row.get("short_name") or "").strip()
    full = str(row.get("full_name") or "").strip()
    return bool(short) and _norm(short) != _norm(full)


def _score(row: dict[str, Any], needle: str) -> int:
    """命中分：简称档压过全称档；相等 > 前缀 > 包含；纯字母再比一遍拼音。

    首字母档压在名字档之下：中文子串是老师最肯定的输法，不能被一个碰巧对上的
    字母串抢到前面。简称的首字母（`hsz`）仍压过全称的（`hebsdszxx`）。
    """
    best = 0
    for column, weight in (("short_name", 200), ("full_name", 100)):
        value = _norm(row.get(column))
        if not value:
            continue
        position = value.find(needle)
        if position < 0:
            continue
        if value == needle:
            best = max(best, weight + 60)
        elif position == 0:
            best = max(best, weight + 30)
        else:
            best = max(best, weight)
    if _LETTERS.match(needle):
        # 简称的两种写法都压过全称的：老师搜的是「哈三中」，不是「哈尔滨市第三中学校」。
        for column, weight in (("short_initials", 160), ("short_pinyin", 140),
                               ("initials", 80), ("pinyin", 60)):
            value = _letters(row.get(column))
            if not value:
                continue
            position = value.find(needle)
            if position < 0:
                continue
            if value == needle:
                best = max(best, weight + 60)
            elif position == 0:
                best = max(best, weight + 30)
            else:
                best = max(best, weight)
    return best


def rank(rows: list[dict[str, Any]], query: str, limit: int) -> list[dict[str, Any]]:
    """按规范形检索并排序；空查询原样放行（工作区在前，引擎在后）。"""
    needle = _norm(query)
    size = max(1, min(int(limit or 30), 100))
    if not needle:
        return rows[:size]
    scored: list[tuple[int, int, str, dict[str, Any]]] = []
    for row in rows:
        score = _score(row, needle)
        if not score:
            continue
        # 同一档里短名优先：命中字段越短，覆盖度越高（「哈三中」压过「哈三十二中」）。
        # 再按简称的**全拼**定先后：「哈三中」与「哈四中」的首字母都是 hsz（撞车是
        # 数据本身的常态），hasanzhong < hasizhong 让三中排在四中前面——这不是猜，
        # 只是给同分候选一个稳定、可解释的先手，绝不用它筛掉任何一条命中。
        scored.append((score, len(_norm(row.get("full_name"))),
                       _letters(row.get("short_pinyin")), str(row.get("id") or ""), row))
    scored.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    return [item[4] for item in scored[:size]]


def enrich(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """给每一行补地区三件套与「有没有简称」，界面一行就能画全。"""
    regions = snapshot()["regions"]
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        city, province, province_id = places(item.get("region_id"), regions)
        item["region"] = item.get("region") or city
        item["province"] = item.get("province") or province
        item["province_id"] = province_id
        item["has_short"] = has_short(item)
        out.append(item)
    return out


def by_codes(codes: list[str]) -> list[dict[str, Any]]:
    """按工作区 ID（sch_ 号 = dim_schools.code）取引擎行，顺序照入参。"""
    wanted = {str(item).strip() for item in codes if str(item).strip()}
    if not wanted:
        return []
    found = {row["id"]: row for row in snapshot()["schools"] if row["id"] in wanted}
    return [dict(found[code]) for code in codes if code in found]


def find_by_name(full_name: str) -> dict[str, Any] | None:
    """按全称精确认一行（先原文，再规范形）。"""
    wanted = str(full_name or "").strip()
    if not wanted:
        return None
    needle = _norm(wanted)
    for row in snapshot()["schools"]:
        if row["full_name"] == wanted:
            return dict(row)
    for row in snapshot()["schools"]:
        if _norm(row["full_name"]) == needle:
            return dict(row)
    return None


def conflict(region_id: Any, short_name: str, exclude_code: str = "") -> dict[str, Any] | None:
    """同一个 region 下这个简称是不是已经被别的学校占了。

    region 认不出时按「任何一所」算——宁可拦下，也不让一个简称指向两所学校。
    """
    needle = _norm(short_name)
    if not needle:
        return None
    wanted = _as_int(region_id)
    for row in snapshot()["schools"]:
        if exclude_code and row["id"] == exclude_code:
            continue
        if _norm(row["short_name"]) != needle:
            continue
        if wanted is None or _as_int(row["region_id"]) == wanted:
            return dict(row)
    return None


def upsert(school: dict[str, Any], region_text: str = "") -> bool:
    """把一行学校写进 dim_schools（code 沿用工作区 ID），写完立刻失效缓存。"""
    try:
        backend_client.call(PROVIDER, "upsert_school", school, str(region_text or ""))
    except Exception as exc:  # noqa: BLE001 - 题库暂时不可用时只记一笔，不拦老师
        logger.warning("学校字典没写进题库：%s", exc)
        return False
    invalidate()
    return True


def derive_region(full_name: str) -> tuple[str, int | None]:
    """从全称里认地区：「哈尔滨市第三中学校」→（哈尔滨, 66）。

    认不出就回空串，绝不按相近字猜。
    """
    rows = list(snapshot()["regions"].values())
    if not rows:
        return "", None
    hit = region_hit(str(full_name or ""), rows)
    if hit is None:
        return "", None
    row = hit[0]
    return str(row.get("name") or ""), _as_int(row.get("id"))


__all__ = [
    "by_codes",
    "conflict",
    "derive_region",
    "enrich",
    "has_short",
    "invalidate",
    "places",
    "rank",
    "snapshot",
    "upsert",
]
