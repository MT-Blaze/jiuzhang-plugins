"""县级行政区划种子：从随包快照派生 level=3 行（市辖区 / 县 / 县级市 / 旗）。

数据来源见同目录 regions_county_raw.toml 的 [meta] 段：GB/T 2260 六位区划代码，
MIT 许可（xiangyuecn/AreaCity-JsSpider-StatsGov），2026-12-05 拉取后随包落盘，
运行期绝不联网。派生口径只有三条，写死在这里：

1. 取源数据 deep=2（县级）且代码为六位数字的行；台湾 / 香港 / 澳门（71 / 81 / 82）
   在 GB/T 2260 里只有省级占位码，没有法定县级代码，一律不进 level=3；
2. 父级先按代码前四位找地级（230621 → 230600 大庆）；地级不存在的（直辖市下辖区、
   省直管县级市、新疆生产建设兵团市）退回省级（110101 → 110000 北京，429004 → 420000 湖北），
   这两类都是合法的 level=3（parent 可以是 level1 或 level2）；
3. 名称一律用原行政区划名（"肇州县" "让胡路区" "石柱土家族自治县"），不裁剪后缀、
   不改写民族名——老师挂题时认的就是这个名字。

代码已在地级种子里出现的行跳过，不覆盖既有 370 行的 id：梅河口市（220581）、东莞市
（441900）、中山市（442000）、儋州市（460400）、嘉峪关市（620200）这几个"直筒子市"
在库里已经是 level=2，再挂一个同名 level=3 只会让学校的 region_id 两处都能指向。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

RAW_PATH = Path(__file__).with_name("regions_county_raw.toml")
COUNTY_DEPTH = 2
COUNTY_LEVEL = 3
# 县级 id 从 371 起，紧接 base 种子的 id 370，绝不改写既有 370 行的 id。
FIRST_COUNTY_ID = 371
# 全国县级行政区划总数：国标 2023 口径 2844，留出区划调整的余量做断言区间。
MIN_COUNTY_ROWS = 2800
MAX_COUNTY_ROWS = 2900
# 台湾 / 香港 / 澳门：只有省级占位码，没有法定县级代码。
EXCLUDED_PREFIXES = ("71", "81", "82")
BASE_CITY_LEVEL = 2


def _load_raw() -> tuple[dict[str, object], tuple[tuple[int, int, int, str, str, str], ...]]:
    """读一次快照：元数据按原样返回，行统一成 (id, pid, deep, name, code, full_name)。"""
    with RAW_PATH.open("rb") as handle:
        payload = tomllib.load(handle)
    meta = {str(key): value for key, value in dict(payload["meta"]).items()}
    rows = tuple(
        (int(row[0]), int(row[1]), int(row[2]), str(row[3]), str(row[4]), str(row[5]))
        for row in payload["rows"]
    )
    return meta, rows


RAW_META, RAW_ROWS = _load_raw()


def county_entries() -> tuple[tuple[str, str], ...]:
    """按源数据顺序取县级行：返回 (六位代码, 原行政区划名)，保持统计局给的排列。"""
    picked: list[tuple[str, str]] = []
    for _id, _pid, deep, _name, code, full_name in RAW_ROWS:
        if deep != COUNTY_DEPTH:
            continue
        if len(code) != 6 or not code.isdigit():
            continue
        if code[:2] in EXCLUDED_PREFIXES:
            continue
        picked.append((code, full_name))
    return tuple(picked)


def build_county_specs(base_rows: object) -> tuple[tuple[str, str, str, int], ...]:
    """把县级行挂到父级代码上，返回 (code, name, parent_code, sort_order)。

    base_rows 与 REGION_ROWS 同构（id / name / code / level / parent_id / sort_order）；
    迁移直接喂库里的现有行——父级按代码现查，不认死种子 id。
    """
    codes = {str(row[2]) for row in base_rows}  # type: ignore[union-attr]
    city_codes = {
        str(row[2])
        for row in base_rows  # type: ignore[union-attr]
        if int(row[3]) == BASE_CITY_LEVEL
    }
    province_codes = {
        str(row[2])
        for row in base_rows  # type: ignore[union-attr]
        if int(row[3]) == 1
    }
    specs: list[tuple[str, str, str, int]] = []
    seen: set[str] = set()
    order_by_parent: dict[str, int] = {}
    for code, name in county_entries():
        if code in seen or code in codes:
            continue
        seen.add(code)
        parent_code = code[:4] + "00"
        if parent_code not in city_codes:
            parent_code = code[:2] + "0000"
            if parent_code not in province_codes:
                raise RuntimeError(
                    f"区县 {code}{name} 找不到父级区划，快照与地级种子不匹配"
                )
        order = order_by_parent.get(parent_code, 0) + 1
        order_by_parent[parent_code] = order
        specs.append((code, name, parent_code, order))
    return tuple(specs)


def build_county_rows(base_rows: object) -> tuple[tuple[int, str, str, int, int, int], ...]:
    """派生 level=3 落库行：(id, name, code, level, parent_id, sort_order)。"""
    parent_ids = {str(row[2]): int(row[0]) for row in base_rows}  # type: ignore[union-attr]
    rows: list[tuple[int, str, str, int, int, int]] = []
    for offset, (code, name, parent_code, order) in enumerate(build_county_specs(base_rows)):
        rows.append(
            (
                FIRST_COUNTY_ID + offset,
                name,
                code,
                COUNTY_LEVEL,
                parent_ids[parent_code],
                order,
            )
        )
    return tuple(rows)


__all__ = [
    "COUNTY_LEVEL",
    "EXCLUDED_PREFIXES",
    "FIRST_COUNTY_ID",
    "MAX_COUNTY_ROWS",
    "MIN_COUNTY_ROWS",
    "RAW_META",
    "RAW_PATH",
    "RAW_ROWS",
    "build_county_rows",
    "build_county_specs",
    "county_entries",
]
