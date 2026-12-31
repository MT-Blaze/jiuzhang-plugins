"""学校字典出厂基线：数据在 ``school_seed.toml``（单一数据源）。"""

from __future__ import annotations

from ._rows import load_tables

(SCHOOL_ROWS,) = load_tables("school_seed.toml", "rows")

__all__ = ["SCHOOL_ROWS"]
