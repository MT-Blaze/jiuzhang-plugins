'学校字典的检索与回写：dim_schools（题库引擎）↔ 工作区 schools 表。'
from __future__ import annotations
import logging
import re
import threading
import time
from typing import Any
from jzo_plugin_sdk import backends as backend_client
from .. import db as pending_db
from .autofill_school import is_subsequence, region_hit
logger = logging.getLogger("jzo.plugin.org.jiuzhang.editor")
PROVIDER = "bank.provider"
CACHE_TTL_SECONDS = 30.0
COLD_WAIT_SECONDS = 0.25
FORCE_WAIT_SECONDS = 5.0
_IGNORED = re.compile(r"[\s第省市县区]+")
_LETTERS = re.compile(r"^[a-z]+$")
SUBSEQ_MIN = 3
SUBSEQ_LIMIT = 5
SUBSEQ_SCORE_BASE = 40
_lock = threading.Lock()
_catalog: dict[str, Any] | None = None
_loaded_at = 0.0
_generation = 0
_job_done: threading.Event | None = None
_BOOT_ID = f"{int(time.time())}-{threading.get_ident()}"
PICK_TTL_SECONDS = 5.0
_pick_lock = threading.Lock()
_picks: dict[str, int] | None = None
_picks_at = 0.0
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
def cache_generation() -> str:
    """缓存代号：进程启动 + 字典写回次数；派生的展示快照据此自动作废。"""
    return f"{_BOOT_ID}:{_generation}"
def invalidate() -> None:
    """丢掉进程内快照：字典写完后必须调一次，下一位老师立刻看到新简称。"""
    global _catalog, _loaded_at, _generation, _job_done
    with _lock:
        _generation += 1
        _catalog = None
        _loaded_at = 0.0
        _job_done = None
def invalidate_picks() -> None:
    """丢掉频次快照：记过一次使用后立刻失效，下一次检索就按新次数排。"""
    global _picks, _picks_at
    with _pick_lock:
        _picks = None
        _picks_at = 0.0
def pick_counts(*, force: bool = False) -> dict[str, int]:
    '``code -> 被选中的次数``：读 pending.db 的频次表，读不到就回空表。'
    global _picks, _picks_at
    now = time.monotonic()
    if not force and _picks is not None and now - _picks_at < PICK_TTL_SECONDS:
        return _picks
    with _pick_lock:
        if not force and _picks is not None and time.monotonic() - _picks_at < PICK_TTL_SECONDS:
            return _picks
        loaded: dict[str, int] = {}
        try:
            con = pending_db.connect()
            try:
                rows = con.execute(
                    "SELECT code, pick_count FROM school_pick_stats WHERE pick_count > 0"
                ).fetchall()
                loaded = {str(row["code"]): int(row["pick_count"]) for row in rows}
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - 频次读不到只影响排序，绝不拦住检索
            loaded = {}
        _picks = loaded
        _picks_at = time.monotonic()
        return loaded
def bump(code: str) -> int:
    '给一所学校记一次使用：``pick_count + 1``、``last_used_at = 现在``，回新次数。'
    ident = str(code or "").strip()
    if not ident:
        raise ValueError("学校编号不能为空")
    stamp = pending_db.local_now().isoformat(timespec="seconds")
    con = pending_db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO school_pick_stats (code, pick_count, last_used_at)"
            " VALUES (?, 1, ?)"
            " ON CONFLICT(code) DO UPDATE SET"
            " pick_count = school_pick_stats.pick_count + 1,"
            " last_used_at = excluded.last_used_at",
            (ident, stamp),
        )
        row = con.execute(
            "SELECT pick_count FROM school_pick_stats WHERE code = ?", (ident,)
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
def _start_refresh_locked() -> threading.Event:
    """single-flight 起一个后台刷新线程（调用方持有 _lock，绝不在锁里调引擎）。"""
    global _job_done
    done = threading.Event()
    _job_done = done
    generation = _generation
    def work() -> None:
        global _catalog, _loaded_at, _job_done
        loaded = _fetch()
        with _lock:
            if generation == _generation:
                if loaded is not None:
                    _catalog = loaded
                    _loaded_at = loaded["at"]
                elif _catalog is None:
                    now = time.monotonic()
                    _catalog = {"schools": [], "regions": {}, "at": now}
                    _loaded_at = now
                if _job_done is done:
                    _job_done = None
            done.set()
    threading.Thread(target=work, name="jzo-school-catalog", daemon=True).start()
    return done
def snapshot(*, force: bool = False) -> dict[str, Any]:
    """进程内缓存的字典快照；过期先回旧快照并后台刷新，冷启最多等 0.25 秒。

    绝不持锁等引擎：题库 provider 慢或卡住时，调用方最多等 COLD_WAIT_SECONDS，
    拿不到就先回空表（后台线程仍会把真实字典写回来）。
    """
    global _catalog, _loaded_at
    now = time.monotonic()
    if not force and _catalog is not None and now - _loaded_at < CACHE_TTL_SECONDS:
        return _catalog
    with _lock:
        if not force and _catalog is not None and time.monotonic() - _loaded_at < CACHE_TTL_SECONDS:
            return _catalog
        if force:
            done = _start_refresh_locked()
            wait_for = FORCE_WAIT_SECONDS
        else:
            done = _job_done if _job_done is not None else _start_refresh_locked()
            wait_for = COLD_WAIT_SECONDS if _catalog is None else 0.0
    if wait_for > 0:
        done.wait(wait_for)
    with _lock:
        if _catalog is not None:
            return _catalog
    return {"schools": [], "regions": {}, "at": 0.0}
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
        return "", str(city.get("name") or ""), ident
    return str(city.get("name") or ""), str(parent.get("name") or ""), int(parent["id"])
def has_short(row: dict[str, Any]) -> bool:
    """有没有「真简称」：空串或与全称一模一样都算没有（出厂种子里有 60 行这样）。"""
    short = str(row.get("short_name") or "").strip()
    full = str(row.get("full_name") or "").strip()
    return bool(short) and _norm(short) != _norm(full)
def _score(row: dict[str, Any], needle: str) -> int:
    '命中分：简称档压过全称档；相等 > 前缀 > 包含；纯字母再比一遍拼音。'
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
def _subsequence_score(row: dict[str, Any], needle: str) -> int:
    '首字母子序列的命中分；不算命中就回 0。'
    best = 0
    for column in ("short_initials", "initials"):
        value = _letters(row.get(column))
        if not value or not is_subsequence(needle, value):
            continue
        best = max(best, max(1, SUBSEQ_SCORE_BASE - len(value)))
    return best
def _match_tier(row: dict[str, Any], needle: str) -> int:
    '命中档：0 = 精确 / 前缀（长度 ≥2），1 = 其余命中。'
    for column in ("full_name", "short_name", "initials", "pinyin",
                   "short_initials", "short_pinyin"):
        if column in ("full_name", "short_name"):
            value = _norm(row.get(column))
        else:
            value = _letters(row.get(column))
        if not value:
            continue
        if value == needle or (len(needle) >= 2 and value.startswith(needle)):
            return 0
    return 1
def rank(rows: list[dict[str, Any]], query: str, limit: int) -> list[dict[str, Any]]:
    '按规范形检索并排序；空查询原样放行（工作区在前，引擎在后）。'
    needle = _norm(query)
    size = max(1, min(int(limit or 30), 100))
    if not needle:
        return rows[:size]
    counts = pick_counts()
    loose = len(needle) >= SUBSEQ_MIN and bool(_LETTERS.match(needle))
    scored: list[tuple[int, int, int, int, str, str, dict[str, Any]]] = []
    for row in rows:
        score = _score(row, needle)
        if score:
            tier = _match_tier(row, needle)
        elif loose:
            score = _subsequence_score(row, needle)
            if not score:
                continue
            tier = 2
        else:
            continue
        ident = str(row.get("id") or "")
        scored.append((tier, int(counts.get(ident, 0)), score,
                       len(_norm(row.get("full_name"))),
                       _letters(row.get("short_pinyin")), ident, row))
    scored.sort(key=lambda item: (item[0], -item[1], -item[2], item[3], item[4], item[5]))
    out: list[dict[str, Any]] = []
    loose_rows = 0
    for tier, picks, _score_value, _length, _spell, _ident, row in scored:
        if len(out) >= size:
            break
        if tier >= 2:
            if loose_rows >= SUBSEQ_LIMIT:
                continue
            loose_rows += 1
        item = dict(row)
        item["pick_count"] = picks
        out.append(item)
    return out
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
    '同一个 region 下这个简称是不是已经被别的学校占了。'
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
    '从全称里认地区：「哈尔滨市第三中学校」→（哈尔滨, 66）。'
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
    "cache_generation",
    "conflict",
    "derive_region",
    "enrich",
    "has_short",
    "invalidate",
    "invalidate_picks",
    "pick_counts",
    "places",
    "rank",
    "snapshot",
    "bump",
    "upsert",
]
