"""运行时路径注入：插件目录、当前工作区与根数据目录。

开发脚本/单测直接 import 本包时可以不调 ``configure``：默认按 ``__file__``
反推插件目录，数据目录优先 ``JZO_DATA_DIR``，工作区为 ``default``。
"""

from __future__ import annotations

import os
from pathlib import Path

_plugin_dir: Path | None = None
_workspace_data_dir: Path | None = None
_workspace_id = "default"
_root_data_dir: Path | None = None


def configure(context: object | None = None, *, plugin_dir: Path | str | None = None,
              workspace_data_dir: Path | str | None = None,
              workspace_id: str | None = None,
              root_data_dir: Path | str | None = None) -> None:
    global _plugin_dir, _workspace_data_dir, _workspace_id, _root_data_dir
    if context is not None:
        plugin_dir = getattr(context, "plugin_dir", plugin_dir)
        workspace_data_dir = getattr(context, "workspace_data_dir", workspace_data_dir)
        workspace_id = getattr(context, "workspace_id", workspace_id)
        root_data_dir = getattr(context, "root_data_dir", root_data_dir) or root_data_dir
    if plugin_dir is not None:
        _plugin_dir = Path(plugin_dir)
    if workspace_data_dir is not None:
        _workspace_data_dir = Path(workspace_data_dir)
    if workspace_id is not None:
        _workspace_id = str(workspace_id)
    if root_data_dir is not None:
        _root_data_dir = Path(root_data_dir)
    elif _workspace_data_dir is not None and _root_data_dir is None:
        _root_data_dir = _workspace_data_dir


def reset() -> None:
    global _plugin_dir, _workspace_data_dir, _workspace_id, _root_data_dir
    _plugin_dir = None
    _workspace_data_dir = None
    _workspace_id = "default"
    _root_data_dir = None


def plugin_dir() -> Path:
    if _plugin_dir is not None:
        return _plugin_dir
    return Path(__file__).resolve().parents[2]


def root_data_dir() -> Path:
    if _root_data_dir is not None:
        return _root_data_dir
    override = os.environ.get("JZO_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return plugin_dir().resolve().parents[2] / "jiuzhang-operator" / "data"


def workspace_data_dir() -> Path:
    if _workspace_data_dir is not None:
        return _workspace_data_dir
    if workspace_id() == "default":
        return root_data_dir()
    return workspace_storage_dir()


def workspace_id() -> str:
    return _workspace_id


def workspace_storage_dir() -> Path:
    """工作区配置目录：``<root_data>/workspaces/<id>``（default 也走这里）。"""
    safe = _workspace_id if _workspace_id and all(
        ch.isalnum() or ch in "_-" for ch in _workspace_id) else "default"
    return root_data_dir() / "workspaces" / safe


def uploads_dir() -> Path:
    return workspace_data_dir() / "uploads"


def config_path() -> Path:
    return workspace_storage_dir() / "paper_gen_config.toml"


def records_path() -> Path:
    return workspace_storage_dir() / "paper_gen_records.toml"


__all__ = [
    "config_path",
    "configure",
    "plugin_dir",
    "records_path",
    "reset",
    "root_data_dir",
    "uploads_dir",
    "workspace_data_dir",
    "workspace_id",
    "workspace_storage_dir",
]
