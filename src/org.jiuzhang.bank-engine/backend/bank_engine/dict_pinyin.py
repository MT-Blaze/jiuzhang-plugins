"""字典载荷补拼音：initials（首字母）与 pinyin（全拼）在服务端一次算好。

载荷里每一项多两个**字符串**字段，多音多音都不出数组：

```
{"id": 7, "name": "学校统考", "initials": "xxtk", "pinyin": "xuexiaotongkao"}
{"id": 258, "name": "哈尔滨市第三中学校", "short_name": "哈三中",
 "initials": "hebsdszxx", "short_initials": "hsz",
 "pinyin": "haerbinshidisanzhongxuexiao", "short_pinyin": "hasanzhong"}
```

学校多算一份简称的（`short_initials` / `short_pinyin`）：老师搜的是「哈三中」，
只算全称就搜不到。算法在 `pinyin`，这一层只负责把结果贴到载荷上，不碰缓存——
60 秒缓存在调用方（录题端 autofill_store.dict_snapshot），拼音跟载荷一起缓存，
绝不留给前端每个按键现算。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .pinyin import pinyin_pair


def spellings_of(value: Any) -> tuple[str, str]:
    """单个名字 → （首字母, 全拼）；空值回两个空串（没有名字就没有拼音）。"""
    return pinyin_pair(value) if value else ("", "")


def with_pinyin(rows: Iterable[Mapping[str, Any]] | None,
                name_key: str = "name") -> list[dict[str, Any]]:
    """给字典行逐条补 `initials` 与 `pinyin`；行本身不动，回新列表。"""
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        item = dict(row)
        item["initials"], item["pinyin"] = spellings_of(item.get(name_key))
        out.append(item)
    return out


def with_school_pinyin(rows: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """学校行：全称算一份，简称再算一份（`short_initials` / `short_pinyin`）。"""
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        item = dict(row)
        item["initials"], item["pinyin"] = spellings_of(item.get("name"))
        item["short_initials"], item["short_pinyin"] = spellings_of(item.get("short_name"))
        out.append(item)
    return out


__all__ = ["spellings_of", "with_pinyin", "with_school_pinyin"]