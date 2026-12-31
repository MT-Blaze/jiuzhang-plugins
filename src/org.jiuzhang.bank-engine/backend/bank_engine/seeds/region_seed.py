"""全国行政区划国标种子：省 / 地级树 + 宏观节点 + 县级，共 3214 条。

省 / 地级树与宏观节点在 ``region_tree.toml``（单一数据源）；县级行由
``region_county_seed`` 从国标快照派生。前 370 行的 id / code 是历史契约，不改排。
"""

from __future__ import annotations

from ._rows import load_tables
from .region_county_seed import build_county_rows

_PROVINCES, _CITIES, EXTRA_CITIES, MACRO_REGIONS = load_tables(
    "region_tree.toml", "provinces", "cities", "extra_cities", "macro_regions"
)

_cities_by_province: dict[str, list[tuple[str, str]]] = {}
for _province_code, _name, _code in _CITIES:
    _cities_by_province.setdefault(str(_province_code), []).append((str(_name), str(_code)))

PROVINCE_TREE: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = tuple(
    (str(name), str(code), tuple(_cities_by_province.get(str(code), ())))
    for name, code in _PROVINCES
)


def _build_rows() -> tuple[tuple[int, str, str, int, int | None, int], ...]:
    rows: list[tuple[int, str, str, int, int | None, int]] = []
    province_ids: dict[str, int] = {}
    next_id = 1
    for province_order, (name, code, children) in enumerate(PROVINCE_TREE, start=1):
        province_id = next_id
        rows.append((province_id, name, code, 1, None, province_order))
        province_ids[name] = province_id
        next_id += 1
        for city_order, (city_name, city_code) in enumerate(children, start=1):
            rows.append((next_id, city_name, city_code, 2, province_id, city_order))
            next_id += 1
    for province_name, city_name, city_code, city_order in EXTRA_CITIES:
        rows.append((next_id, city_name, city_code, 2, province_ids[province_name], city_order))
        next_id += 1
    for name, code, order in MACRO_REGIONS:
        rows.append((next_id, name, code, 0, None, order))
        next_id += 1
    return tuple(rows)


# 省 / 市 / 宏观节点出厂基线（370 行）；level=3 县级行 id 371 起连续。
BASE_REGION_ROWS = _build_rows()
COUNTY_ROWS = build_county_rows(BASE_REGION_ROWS)
REGION_ROWS = BASE_REGION_ROWS + COUNTY_ROWS

__all__ = [
    "BASE_REGION_ROWS", "COUNTY_ROWS", "EXTRA_CITIES", "MACRO_REGIONS",
    "PROVINCE_TREE", "REGION_ROWS",
]
