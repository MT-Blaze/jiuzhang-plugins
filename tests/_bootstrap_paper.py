"""组卷排版插件测试引导：插件仓库与底座 SDK 同处一个解释器。

插件仓的 Python 测试统一用底座 ``.venv`` 解释器运行，例如：
    ../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_paper_gen_backend
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_DIR = REPO_ROOT / "src"
PAPER_ROOT = PLUGIN_SOURCE_DIR / "org.jiuzhang.paper-gen"
BANK_ROOT = PLUGIN_SOURCE_DIR / "org.jiuzhang.bank-engine"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"

for _path in (PAPER_ROOT, OPERATOR_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


def load_paper_backend():
    """以独立包名装载 paper-gen 的 ``backend``，避免与 bank-engine 的 ``backend`` 撞名。"""
    base = PAPER_ROOT / "backend"
    name = "jzo_papergen_test_backend"
    for key in [key for key in sys.modules if key == name or key.startswith(name + ".")]:
        del sys.modules[key]
    spec = importlib.util.spec_from_file_location(
        name, base / "__init__.py", submodule_search_locations=[str(base)]
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法装载 {base}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_bank_backend():
    """以独立包名装载 bank-engine 的 ``backend``，用于筛选/题篮后端测试。"""
    base = BANK_ROOT / "backend"
    name = "jzo_bankengine_test_backend"
    for key in [key for key in sys.modules if key == name or key.startswith(name + ".")]:
        del sys.modules[key]
    spec = importlib.util.spec_from_file_location(
        name, base / "__init__.py", submodule_search_locations=[str(base)]
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法装载 {base}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def make_context(plugin_id: str, plugin_dir: Path, data_dir: Path, workspace_id: str = "default"):
    from jzo_plugin_sdk import PluginContext

    return PluginContext(
        plugin_id=plugin_id,
        plugin_dir=plugin_dir,
        workspace_data_dir=data_dir,
        workspace_id=workspace_id,
        host_version="test",
        logger=logging.getLogger(f"test.papergen.{plugin_id}"),
        root_data_dir=data_dir,
    )


__all__ = [
    "BANK_ROOT",
    "OPERATOR_ROOT",
    "PAPER_ROOT",
    "PLUGIN_SOURCE_DIR",
    "REPO_ROOT",
    "load_bank_backend",
    "load_paper_backend",
    "make_context",
]
