"""学校字典的检索与回写：dim_schools（题库引擎）↔ 工作区 schools 表。

为什么要多这一层：工作区 schools 表只登记「这一批真用过的学校」，出厂 347 行
学校在 dim_schools 里。老师搜「哈三中」时若只查工作区表，候选是空的；所以
检索必须把引擎字典并进来，选中后再按 code（= sch_ 号）登记进工作区表。

读写口径：
- **读**：只看 bank.provider.dictionaries() 的现成只读快照（不新写 SQL、
  不碰题库库文件），进程内缓存 30 秒，写完字典立刻失效；
- **频次**：学校被选中的次数住录题端自己的 ``pending.db``（``school_pick_stats``），
  只用来排**同一档**内的次序；它**不参与命中判定**，搜不到的学校仍然搜不到；
- **排序**：精确 / 前缀命中（0 档）压在其余子串命中（1 档）之上，**首字母子序列**
  命中单独算最低的 2 档（最多回 5 条）；档内才看频次、命中分、短名、全拼与编号——
  常用的模糊命中绝不盖过冷门的精确命中，子序列命中绝不盖过任何真命中；
- **写**：简称回写走 bank.provider.upsert_school（code 与工作区 ID 同一个），
  真去动 dim_schools 的只有这一条既有写路径；
- **匹配**：包含即命中；精确 / 前缀（≥2 字）先成档，其余命中再按命中分排；
  空格与「市 / 省 / 区 / 县」、序数「第」在比较时一律抹平——
  「哈尔滨三中」要认得出「哈尔滨市第三中学校」；
- **拼音**：查询是纯字母时，再比一遍引擎给的四个串——`initials` / `pinyin`（全称）
  与 `short_initials` / `short_pinyin`（简称）。「hsz」「hasanzhong」「ha」都要认得出
  「哈三中」，「daqingshiyan」要认得出「大庆实验中学」。拼音由题库引擎在字典载荷里算好
  （跟着那份 60 秒缓存走），这里只做匹配，绝不在录题端重算一遍；
- **首字母子序列**：纯字母、≥3 位的查询在四个串上一个都没落着（精确 / 前缀 / 子串全空）时，
  再按「首字母子序列」比一遍——`hsdfz` 依次出现在 `hebsfdxfszx` 里（不要求连续），
  于是认得「哈尔滨师范大学附属中学」。这一档**永远最靠后**（2 档），且最多回 5 条：
  短拼音串在 347 行字典里撞车是常态，不能让它把真命中挤下去。中文查询不走这一档。
"""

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
# 字典快照在进程里留多久：老师改完简称最多半分钟就对上；每次敲字不必重查引擎。
CACHE_TTL_SECONDS = 30.0
# 比较时抹平的字：空白 + 行政后缀 + 序数「第」。
_IGNORED = re.compile(r"[\s第省市县区]+")
# 只有纯字母查询才去比拼音首字母：中文 / 数字混着的查询照旧只比名字。
_LETTERS = re.compile(r"^[a-z]+$")
# 首字母子序列档的门槛：纯字母且够 3 位。两字母串（hs / dz）在 347 行字典里几乎
# 每个字母都有人用，「hsdfz」这种「哈师大附中」式缩写才是这一档真正要救的场景。
SUBSEQ_MIN = 3
# 子序列命中最多回几条：「hsz」走子序列能对出 60 多所（首字母撞车是数据常态），
# 全放出来等于没排序；只留 5 条备选，老师在候选项里再认一眼。
SUBSEQ_LIMIT = 5
# 子序列档的分数基准：只在这档**内部**定先后（首字母串越短越像缩写），
# 绝对值压在任何子串分（最低 60）之下，档位由 rank 的档序负责。
SUBSEQ_SCORE_BASE = 40

_lock = threading.Lock()
_catalog: dict[str, Any] | None = None
_loaded_at = 0.0
# 频次只影响排序：短缓存让连续敲字不必每次读表，写完立刻失效。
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


def invalidate() -> None:
    """丢掉进程内快照：字典写完后必须调一次，下一位老师立刻看到新简称。"""
    global _catalog, _loaded_at
    with _lock:
        _catalog = None
        _loaded_at = 0.0


def invalidate_picks() -> None:
    """丢掉频次快照：记过一次使用后立刻失效，下一次检索就按新次数排。"""
    global _picks, _picks_at
    with _pick_lock:
        _picks = None
        _picks_at = 0.0


def pick_counts(*, force: bool = False) -> dict[str, int]:
    """``code -> 被选中的次数``：读 pending.db 的频次表，读不到就回空表。

    频次是排序的锦上添花，不是检索的前提：表还没建、库暂时锁住，都只是
    「这次按 0 次排」，绝不让学校选择框跟着挂掉。
    """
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
    """给一所学校记一次使用：``pick_count + 1``、``last_used_at = 现在``，回新次数。

    同一个 code 连续调用就是连续累加；调用方负责先确认这所学校真的存在。
    """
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


def _subsequence_score(row: dict[str, Any], needle: str) -> int:
    """首字母子序列的命中分；不算命中就回 0。

    只比 ``short_initials`` / ``initials``（学校名的首字母串），不比全拼：全拼长得多，
    子序列就成了「随便几个字母散着配」，那是误命中工厂。分数只在这档**内部**说话——
    首字母串越短、留的空隙越少，越像这所学校的缩写（``hsdfz`` 对 ``hebsfdxfszx``
    就比对一串 20 个字母更像）。
    """
    best = 0
    for column in ("short_initials", "initials"):
        value = _letters(row.get(column))
        if not value or not is_subsequence(needle, value):
            continue
        best = max(best, max(1, SUBSEQ_SCORE_BASE - len(value)))
    return best


def _match_tier(row: dict[str, Any], needle: str) -> int:
    """命中档：0 = 精确 / 前缀（长度 ≥2），1 = 其余命中。

    只看名字与四个拼音串：输入与其中任一个**完全相等**（大小写已由 ``_norm`` /
    ``_letters`` 抹平），或输入是它的前缀且够两个字，就算 0 档。
    单字前缀不升级：「哈」这种一字查询命中面太宽，抬进 0 档等于把整档都当精确，
    仍旧留在 1 档，由命中分自己排前后。
    """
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
    """按规范形检索并排序；空查询原样放行（工作区在前，引擎在后）。

    排序第一关键字是**命中档**：精确 / 前缀（0）压过其余子串命中（1），子串命中再
    压过「首字母子序列」命中（2，最多回 ``SUBSEQ_LIMIT`` 条）；同一档里才看
    **被选中的次数**（降序），次数相同再回到「命中分 → 短名 → 全拼 → 编号」。
    频次只在命中集合内部、且只在同档内换次序：它既不扩大命中面，也不能把
    一所模糊命中的常用学校抬到精确命中的学校前面；子序列档同理，永远排在最后。
    """
    needle = _norm(query)
    size = max(1, min(int(limit or 30), 100))
    if not needle:
        return rows[:size]
    counts = pick_counts()
    # 子序列档只对纯字母、≥3 位的查询开放：中文有自己的缩略口径（见
    # autofill_school.school_hit），两字母串的命中面宽到没有排序意义。
    loose = len(needle) >= SUBSEQ_MIN and bool(_LETTERS.match(needle))
    scored: list[tuple[int, int, int, int, str, str, dict[str, Any]]] = []
    for row in rows:
        score = _score(row, needle)
        if score:
            tier = _match_tier(row, needle)
        elif loose:
            # 精确 / 前缀 / 子串一个都没落上，才轮到首字母子序列；档位固定 2，
            # 永远排在 0 / 1 档之后，档内才看频次。
            score = _subsequence_score(row, needle)
            if not score:
                continue
            tier = 2
        else:
            continue
        ident = str(row.get("id") or "")
        # 同一档里短名优先：命中字段越短，覆盖度越高（「哈三中」压过「哈三十二中」）。
        # 再按简称的**全拼**定先后：「哈三中」与「哈四中」的首字母都是 hsz（撞车是
        # 数据本身的常态），hasanzhong < hasizhong 让三中排在四中前面——这不是猜，
        # 只是给同分候选一个稳定、可解释的先手，绝不用它筛掉任何一条命中。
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
            # 子序列命中封顶：短串能对出几十所，回满一屏等于把真命中淹掉。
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
    "invalidate_picks",
    "pick_counts",
    "places",
    "rank",
    "snapshot",
    "bump",
    "upsert",
]
