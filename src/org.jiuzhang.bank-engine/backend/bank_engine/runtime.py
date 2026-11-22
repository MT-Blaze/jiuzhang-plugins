"""运行时路径注入：底座创建插件时给出插件目录与当前工作区数据目录。

开发脚本与单测直接 import 本包时，未注入也能工作：
插件目录按 ``paths.py`` 的位置反推，数据目录优先 ``JZO_DATA_DIR``。
"""

from __future__ import annotations

import os
from pathlib import Path

_plugin_dir: Path | None = None
_workspace_data_dir: Path | None = None
_workspace_id = "default"
_root_data_dir: Path | None = None


def configure(*, plugin_dir: Path | str | None = None,
              workspace_data_dir: Path | str | None = None,
              workspace_id: str | None = None,
              root_data_dir: Path | str | None = None) -> None:
    global _plugin_dir, _workspace_data_dir, _workspace_id, _root_data_dir
    if plugin_dir is not None:
        _plugin_dir = Path(plugin_dir)
    if workspace_data_dir is not None:
        _workspace_data_dir = Path(workspace_data_dir)
    if workspace_id is not None:
        _workspace_id = workspace_id
    if root_data_dir is not None:
        _root_data_dir = Path(root_data_dir)


def reset() -> None:
    global _plugin_dir, _workspace_data_dir, _workspace_id, _root_data_dir
    _plugin_dir = None
    _workspace_data_dir = None
    _workspace_id = "default"
    _root_data_dir = None


def plugin_dir() -> Path:
    if _plugin_dir is not None:
        return _plugin_dir
    # …/<插件 id>/backend/bank_engine/runtime.py → parents[2] = <插件 id>
    return Path(__file__).resolve().parents[2]


def workspace_data_dir() -> Path:
    if _workspace_data_dir is not None:
        return _workspace_data_dir
    override = os.environ.get("JZO_DATA_DIR", "").strip()
    if override:
        return Path(override)
    # 开发树：插件仓与底座仓是兄弟目录，落到底座 data/。
    return plugin_dir().resolve().parents[2] / "jiuzhang-operator" / "data"


def workspace_id() -> str:
    return _workspace_id


def root_data_dir() -> Path:
    if _root_data_dir is not None:
        return _root_data_dir
    override = os.environ.get("JZO_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return workspace_data_dir()


__all__ = [
    "configure", "plugin_dir", "reset", "root_data_dir", "workspace_data_dir",
    "workspace_id",
]
