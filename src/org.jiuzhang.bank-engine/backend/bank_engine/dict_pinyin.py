"""字典载荷补拼音：initials（首字母）与 pinyin（全拼）两项字段。

载荷里每一项多两个**字符串**字段，多音字都不出数组：

```
{"id": 7, "name": "学校统考", "initials": "xxtk", "pinyin": "xuexiaotongkao"}
{"id": 258, "name": "哈尔滨市第三中学校", "short_name": "哈三中",
 "initials": "hebsdszxx", "short_initials": "hsz",
 "pinyin": "haerbinshidisanzhongxuexiao", "short_pinyin": "hasanzhong"}
```

v23（2026-12-05 拼音落库）之后这一层分成两档：

- **区划与学校读库里的列**（with_stored_pinyin / with_stored_school_pinyin）：
  拼音在写入时就算好存进了 dim_regions / dim_schools 的行上，这里只搬字段，
  绝不对 3214 行区划现算——否则缓存过期一次就要多花 290 毫秒；
- **考试类型 / 层级仍然现算**（with_pinyin）：7 行 + 11 行，代价可以忽略，
  不值得为它们再改两张表。

旧行拼音列为 NULL（理论上迁移之后不该有）时回退现算一次，并记一条 warning：
宁可多算一次，也不让老师搜不到东西。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Mapping

from .pinyin import pinyin_pair

logger = logging.getLogger("jzo.plugin.org.jiuzhang.bank-engine")

# 行上承载拼音的列名：区划两列、学校四列。
SPELLING_KEYS: tuple[str, ...] = ("initials", "pinyin")
SCHOOL_SPELLING_KEYS: tuple[str, ...] = (
    "initials",
    "pinyin",
    "short_initials",
    "short_pinyin",
)


def spellings_of(value: Any) -> tuple[str, str]:
    """单个名字 → （首字母, 全拼）；空值回两个空串（没有名字就没有拼音）。"""
    return pinyin_pair(value) if value else ("", "")


def with_pinyin(rows: Iterable[Mapping[str, Any]] | None,
                name_key: str = "name") -> list[dict[str, Any]]:
    """现算：给行逐条补 `initials` 与 `pinyin`；行本身不动，回新列表。"""
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        item = dict(row)
        item["initials"], item["pinyin"] = spellings_of(item.get(name_key))
        out.append(item)
    return out


def _stored(item: Mapping[str, Any], key: str) -> str | None:
    """取行上的拼音列：不是字符串（NULL 或字段缺席）回 None。"""
    value = item.get(key)
    return value if isinstance(value, str) else None


def with_stored_pinyin(
    rows: Iterable[Mapping[str, Any]] | None,
    name_key: str = "name",
    *,
    label: str = "regions",
) -> list[dict[str, Any]]:
    """区划行：直接取库里的 `initials` / `pinyin` 列，NULL 才回退现算一次。

    `label` 只用于 warning 文案（"regions 有 N 行拼音列为空"），
    方便从日志里看出是哪份载荷漏了回填。
    """
    out: list[dict[str, Any]] = []
    missing = 0
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        item = dict(row)
        initials = _stored(item, "initials")
        pinyin = _stored(item, "pinyin")
        if not initials and not pinyin:
            missing += 1
            initials, pinyin = spellings_of(item.get(name_key))
        item["initials"] = initials or ""
        item["pinyin"] = pinyin or ""
        out.append(item)
    if missing:
        logger.warning(
            "%s 有 %d 行拼音列为空（应在写入 / 迁移时落库），已回退现算一次",
            label, missing,
        )
    return out


def with_stored_school_pinyin(
    rows: Iterable[Mapping[str, Any]] | None,
    *,
    label: str = "schools",
) -> list[dict[str, Any]]:
    """学校行：全称两列 + 简称两列都取库里的值，缺哪列就只补哪列。

    老师搜的是「哈三中」，只算全称就搜不到；四列任意一列为 NULL 都算没回填完，
    这时按当前的名字现算补齐（并记一条 warning），不让检索缺一半。
    """
    out: list[dict[str, Any]] = []
    missing = 0
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        item = dict(row)
        stored = {key: _stored(item, key) for key in SCHOOL_SPELLING_KEYS}
        if any(value is None for value in stored.values()):
            missing += 1
            computed = (
                *spellings_of(item.get("name")),
                *spellings_of(item.get("short_name")),
            )
            for key, value in zip(SCHOOL_SPELLING_KEYS, computed):
                if stored[key] is None:
                    stored[key] = value
        for key, value in stored.items():
            item[key] = value or ""
        out.append(item)
    if missing:
        logger.warning(
            "%s 有 %d 行拼音列为空（应在建校 / 改名时落库），已回退现算一次",
            label, missing,
        )
    return out


__all__ = [
    "SCHOOL_SPELLING_KEYS",
    "SPELLING_KEYS",
    "spellings_of",
    "with_pinyin",
    "with_stored_pinyin",
    "with_stored_school_pinyin",
]
