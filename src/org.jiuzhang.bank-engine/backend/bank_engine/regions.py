"""行政区划的落库、匹配与学校回填：只做单表读写与 Python 层字符串匹配。

匹配口径与 ``dim_schools.region`` 一致：省级核心名 + 最深一级核心名，如
“黑龙江哈尔滨”“黑龙江肇州”。级次由深到浅逐档退：县区 → 地级 → 省级；
连省级都认不出才留空，绝不瞎猜。

v22 起 dim_regions 多了 2844 个县区（level=3）：它们不完全挂在市下面——
直辖市的区与省直管县直接挂省级（parent 是 level1）。所以县区索引按**所属省**
建：不管中间隔没隔地级，都能从「省 + 县」这种写法反查回县区主键。
县区索引是懒加载的（真去读那份 208KB 的随包快照）：只有省 / 市两级都匹配不上
的写法才会走到它，学校名、地区名这些高频匹配一次都不用付这份代价。
"""

from __future__ import annotations

import sqlite3

from .seeds.region_seed import REGION_ROWS

REGION_DDL = """
CREATE TABLE IF NOT EXISTS dim_regions (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    code       TEXT NOT NULL UNIQUE,
    level      INTEGER NOT NULL CHECK (level IN (0, 1, 2, 3)),
    parent_id  INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    CHECK (
        (level IN (0, 1) AND parent_id IS NULL)
        OR (level IN (2, 3) AND parent_id IS NOT NULL)
    )
)
"""

_MACRO: tuple[tuple[int, str], ...] = tuple(
    (row[0], row[1]) for row in REGION_ROWS if row[3] == 0
)
_PROVINCES: tuple[tuple[int, str], ...] = tuple(
    (row[0], row[1]) for row in REGION_ROWS if row[3] == 1
)
_CHILDREN: dict[int, tuple[tuple[int, str], ...]] = {
    province_id: tuple(
        (row[0], row[1]) for row in REGION_ROWS if row[3] == 2 and row[4] == province_id
    )
    for province_id, _ in _PROVINCES
}
# 与前端 ui_meta_school_region.REGION_SUFFIXES 同一份、同一顺序：两边拼出来的
# region 文本必须逐字相同，否则 upsert_school 反查回来的层级会不一样。
_SUFFIXES = ("特别行政区", "自治区", "自治州", "地区", "省", "市", "盟", "县", "区")


def _strip_suffix(text: str) -> str:
    for suffix in _SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


# ---------------------------------------------------------------- 县区索引
# level=3 的行由 seeds.region_county_seed 从随包快照派生，region_seed 已经把
# 「370 行基线 + 县区行」拼进 REGION_ROWS 了，这里只按省重组一次。
# 县区的父级不完全一样：直辖市下辖区与省直管县的父级是省级（北京 → 东城区），
# 其余挂在地级下（大庆 → 肇州县），所以索引按**所属省**建，不看隔了几层。
_COUNTY_INDEX: dict[str, object] | None = None
_CITY_PROVINCE: dict[int, int] = {
    int(row[0]): int(row[4])
    for row in REGION_ROWS
    if int(row[3]) == 2 and row[4] is not None
}


def _province_of(parent_id: int | None) -> int | None:
    """县区挂在哪一省下：父级是省就直接用，父级是市就查它的省。"""
    if parent_id is None:
        return None
    if any(pid == parent_id for pid, _ in _PROVINCES):
        return int(parent_id)
    return _CITY_PROVINCE.get(int(parent_id))


def _county_index() -> dict[str, object]:
    """按省分组的县区索引：{省 id: ((县区 id, 核心名), ...)} 与全国裸名表。

    只建一次（3214 行扫一遍两毫秒上下），之后所有匹配都读这一份。
    """
    global _COUNTY_INDEX
    if _COUNTY_INDEX is not None:
        return _COUNTY_INDEX
    by_province: dict[int, list[tuple[int, str]]] = {}
    bare: list[tuple[int, str, int]] = []
    for row in REGION_ROWS:
        if int(row[3]) != 3:
            continue
        province_id = _province_of(row[4])
        if province_id is None:
            continue
        core = _strip_suffix(str(row[1]))
        by_province.setdefault(province_id, []).append((int(row[0]), core))
        bare.append((int(row[0]), core, province_id))
    _COUNTY_INDEX = {
        "by_province": {pid: tuple(rows) for pid, rows in by_province.items()},
        "bare": tuple(bare),
    }
    return _COUNTY_INDEX


def _county_in_province(province_id: int, rest: str) -> int | None:
    """省内的县区：先精确（去后缀），再前缀（至少两个字才敢认）。"""
    rows = _county_index()["by_province"].get(province_id) or ()  # type: ignore[index]
    for county_id, core in rows:
        if rest == core:
            return county_id
    if len(rest) < 2:
        return None
    for county_id, core in rows:
        if rest.startswith(core) or core.startswith(rest):
            return county_id
    return None


def _county_by_bare(bare: str) -> int | None:
    """全国范围按核心名找县区：唯一才算数（同名区县太多，绝不猜一个）。"""
    hits = [county_id for county_id, core, _pid in _county_index()["bare"]  # type: ignore[index]
            if core == bare]
    return hits[0] if len(hits) == 1 else None


def match_region_id(text: str | None) -> int | None:
    """区划文本 → 主键：级次由深到浅，先县区、再地级、最后省级。

    ```
    match_region_id("黑龙江哈尔滨")  -> 66    （地级）
    match_region_id("黑龙江肇州")    -> 1013  （县区，省 + 县）
    match_region_id("北京东城")      -> 371   （直辖市的区，父级是省级）
    match_region_id("大庆")          -> 71    （只写市名）
    ```
    """
    value = str(text or "").strip()
    if not value:
        return None
    if value in {name for _, name in _MACRO}:
        return next(rid for rid, name in _MACRO if name == value)
    if value in {name for _, name in _PROVINCES}:
        return next(pid for pid, name in _PROVINCES if name == value)
    province = max(
        ((pid, name) for pid, name in _PROVINCES if value.startswith(name)),
        key=lambda item: len(item[1]),
        default=None,
    )
    if province is not None:
        rest = _strip_suffix(value[len(province[1]):].strip())
        if not rest:
            return province[0]
        for city_id, city_name in _CHILDREN[province[0]]:
            if rest == city_name:
                return city_id
        # 县区在下：直辖市与省直管县的县区压根不挂在地级下，只按「省 + 县」才认得回来。
        county_id = _county_in_province(province[0], rest)
        if county_id is not None:
            return county_id
        for city_id, city_name in _CHILDREN[province[0]]:
            if rest.startswith(city_name) or city_name.startswith(rest):
                return city_id
        return province[0]
    bare = _strip_suffix(value)
    hits = [
        city_id
        for children in _CHILDREN.values()
        for city_id, city_name in children
        if city_name == bare
    ]
    if len(hits) == 1:
        return hits[0]
    # 市名对不上再找县区：县区最多只认全名唯一的那一条（同名区县遍布全国）。
    return _county_by_bare(bare)


def ensure_regions(conn: sqlite3.Connection) -> int:
    conn.execute(REGION_DDL)
    count = int(conn.execute("SELECT COUNT(*) FROM dim_regions").fetchone()[0])
    if count == 0:
        conn.executemany(
            "INSERT INTO dim_regions (id, name, code, level, parent_id, sort_order) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            REGION_ROWS,
        )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_dim_regions_sibling_name "
        "ON dim_regions (COALESCE(parent_id, 0), name)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_dim_regions_parent ON dim_regions (parent_id)"
    )
    return int(conn.execute("SELECT COUNT(*) FROM dim_regions").fetchone()[0])


def backfill_schools(conn: sqlite3.Connection) -> dict[str, object]:
    """按学校现有 region 文本回填 region_id，返回总数 / 命中数 / 未识别地区。"""
    cache: dict[str, int | None] = {}
    total = 0
    filled = 0
    unmatched: set[str] = set()
    updates: list[tuple[int | None, int]] = []
    for school_id, region in conn.execute(
        "SELECT id, region FROM dim_schools ORDER BY id"
    ):
        total += 1
        text = str(region or "").strip()
        if text and text not in cache:
            cache[text] = match_region_id(text)
        region_id = cache.get(text)
        updates.append((region_id, int(school_id)))
        if region_id is not None:
            filled += 1
        elif text:
            unmatched.add(text)
    conn.executemany("UPDATE dim_schools SET region_id = ? WHERE id = ?", updates)
    return {
        "total": total,
        "filled": filled,
        "unmatched": sorted(unmatched),
    }


__all__ = ["REGION_DDL", "backfill_schools", "ensure_regions", "match_region_id"]
