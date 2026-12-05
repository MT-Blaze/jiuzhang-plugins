"""题库引擎 v2 的路径口径：schema 来自本插件包，数据库落在当前工作区。"""

from __future__ import annotations

from pathlib import Path

from . import runtime

PLUGIN_ID = "org.jiuzhang.bank-engine"
ENGINE_DB_FILENAME = f"{PLUGIN_ID}.v2.db"
SCHEMA_VERSION = 23


def schema_path() -> Path:
    return runtime.plugin_dir() / "bank" / "schema.sql"


def engine_db_path() -> Path:
    return runtime.workspace_data_dir() / "banks" / ENGINE_DB_FILENAME
