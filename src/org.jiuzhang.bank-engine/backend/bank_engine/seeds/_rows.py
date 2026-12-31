"""TOML 种子表加载：``__none__`` 占位还原为 ``None``，行转不可变元组。"""

from __future__ import annotations

import tomllib
from pathlib import Path

NULL = "__none__"


def load_tables(filename: str, *keys: str) -> tuple[tuple, ...]:
    path = Path(__file__).with_name(filename)
    with path.open("rb") as handle:
        payload = tomllib.load(handle)
    result: list[tuple] = []
    for key in keys:
        rows = payload[key]
        result.append(tuple(
            tuple(None if cell == NULL else cell for cell in row) for row in rows
        ))
    return tuple(result)


__all__ = ["NULL", "load_tables"]
