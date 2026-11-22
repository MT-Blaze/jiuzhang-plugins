"""插件深测试的路径引导：插件 backend 与底座 SDK 同处一个解释器。

测试在插件仓根目录运行，import ``backend`` 之前在 sys.path 里放两项：
- 插件目录：让 ``backend.bank_engine`` 能被导入；
- 底座仓：让 ``jzo_plugin_sdk`` 与底座模块能被导入。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_DIR = REPO_ROOT / "src"
PLUGIN_ROOT = PLUGIN_SOURCE_DIR / "org.jiuzhang.bank-engine"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"

for _path in (PLUGIN_ROOT, OPERATOR_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

SCHEMA = PLUGIN_ROOT / "bank" / "schema.sql"

__all__ = [
    "OPERATOR_ROOT",
    "PLUGIN_ROOT",
    "PLUGIN_SOURCE_DIR",
    "REPO_ROOT",
    "SCHEMA",
]
