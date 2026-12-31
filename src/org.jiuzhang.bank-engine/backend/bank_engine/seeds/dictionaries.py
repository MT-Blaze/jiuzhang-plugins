"""质量分档与认知五阶字典：数据在 ``dictionaries.toml``（单一数据源）。"""

from __future__ import annotations

from ._rows import load_tables

QUALITY_SEED_ROWS, DIFFICULTY_SEED_ROWS = load_tables(
    "dictionaries.toml", "qualities", "difficulties"
)

__all__ = ["DIFFICULTY_SEED_ROWS", "QUALITY_SEED_ROWS"]
