"""九章算子 MCP 助手的路径口径：独立进程与宿主插件共用，不 import app。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
路径从参考项目 ``mathbank/paths.py`` 的单一事实源思路改写为九章算子的
``JZO_DATA_DIR`` / ``current_workspace`` / ``banks/*.v2.db`` 布局。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

DEFAULT_WORKSPACE_ID = "default"
WORKSPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
BANK_FILENAME = "org.jiuzhang.bank-engine.v2.db"
MCP_WORKSPACE_FILENAME = "mcp_workspace.db"
MCP_SCRIPT_RELATIVE = ("scripts", "jiuzhang_mcp.py")
DEFAULT_PORT = 65496


def _looks_like_operator(path: Path) -> bool:
    return (path / "app" / "main.py").is_file() and (path / "scripts").is_dir()


def operator_root() -> Path:
    """定位九章算子底座根目录；可直接用 JZO_OPERATOR_ROOT 覆盖（测试用）。"""
    override = os.environ.get("JZO_OPERATOR_ROOT", "").strip()
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if _looks_like_operator(parent):
            return parent
        sibling = parent / "jiuzhang-operator"
        if _looks_like_operator(sibling):
            return sibling
    # 落单插件目录兜底：按开发布局回到兄弟底座仓。
    return here.parents[4] / "jiuzhang-operator"


def root_data_dir() -> Path:
    override = os.environ.get("JZO_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return operator_root() / "data"


def _valid_workspace(value: str) -> bool:
    return bool(WORKSPACE_ID_RE.fullmatch(value or ""))


def current_workspace_id(root: Path | None = None) -> str:
    base = Path(root) if root is not None else root_data_dir()
    try:
        pointer = (base / "current_workspace").read_text(encoding="utf-8").strip()
    except OSError:
        return DEFAULT_WORKSPACE_ID
    return pointer if _valid_workspace(pointer) else DEFAULT_WORKSPACE_ID


def workspace_storage_dir(workspace_id: str | None = None) -> Path:
    target = workspace_id or current_workspace_id()
    if not _valid_workspace(target):
        raise ValueError("工作区 ID 非法")
    return root_data_dir() / "workspaces" / target


def workspace_data_dir(workspace_id: str | None = None) -> Path:
    target = workspace_id or current_workspace_id()
    if target == DEFAULT_WORKSPACE_ID:
        return root_data_dir()
    return workspace_storage_dir(target)


def bank_db_path(workspace_id: str | None = None) -> Path:
    override = os.environ.get("JZO_BANK_DB", "").strip()
    if override:
        return Path(override)
    return workspace_data_dir(workspace_id) / "banks" / BANK_FILENAME


def uploads_dir(workspace_id: str | None = None) -> Path:
    return workspace_data_dir(workspace_id) / "uploads"


def mcp_workspace_db_path(workspace_id: str | None = None) -> Path:
    return workspace_data_dir(workspace_id) / MCP_WORKSPACE_FILENAME


def mcp_exports_dir(workspace_id: str | None = None) -> Path:
    return workspace_data_dir(workspace_id) / "mcp_exports"


def token_path() -> Path:
    return root_data_dir() / ".local_token"


def plugin_source_root() -> Path | None:
    """与底座 plugin_source_root() 同口径，但只读环境变量与目录。"""
    override = os.environ.get("JZO_PLUGIN_SOURCE_DIR", "").strip()
    if override:
        return Path(override)
    bundled = operator_root() / "plugins"
    if bundled.is_dir():
        return bundled
    sibling = operator_root().parent / "jiuzhang-plugins" / "src"
    if sibling.is_dir():
        return sibling
    return None


def plugins_dir() -> Path | None:
    override = os.environ.get("JZO_PLUGINS_DIR", "").strip()
    if override:
        return Path(override)
    return plugin_source_root()


def editor_backend_dir() -> Path | None:
    for base in (plugins_dir(), plugin_source_root()):
        if base is None:
            continue
        candidate = base / "org.jiuzhang.editor" / "backend"
        if candidate.is_dir():
            return candidate
    return None


def mcp_script_path() -> Path:
    return operator_root().joinpath(*MCP_SCRIPT_RELATIVE)


def _read_port_file(path: Path) -> int | None:
    try:
        if path.is_symlink() or path.stat().st_size > 32:
            return None
        value = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return value if 1 <= value <= 65535 else None


def current_port() -> int:
    env = os.environ.get("JZO_PORT", "").strip()
    if env:
        try:
            value = int(env)
        except ValueError:
            value = 0
        if 1 <= value <= 65535:
            return value
    for candidate in (root_data_dir() / ".current_port", operator_root() / "data" / ".current_port"):
        value = _read_port_file(candidate)
        if value is not None:
            return value
    return DEFAULT_PORT


def host_address() -> tuple[str, int]:
    host = os.environ.get("JZO_MCP_HOST", "").strip() or os.environ.get("JZO_HOST", "").strip()
    if host not in ("127.0.0.1", "localhost", "::1"):
        host = "127.0.0.1"
    return host, current_port()


__all__ = [
    "BANK_FILENAME",
    "DEFAULT_PORT",
    "DEFAULT_WORKSPACE_ID",
    "MCP_WORKSPACE_FILENAME",
    "bank_db_path",
    "current_port",
    "current_workspace_id",
    "editor_backend_dir",
    "host_address",
    "mcp_exports_dir",
    "mcp_script_path",
    "mcp_workspace_db_path",
    "operator_root",
    "plugin_source_root",
    "plugins_dir",
    "root_data_dir",
    "token_path",
    "uploads_dir",
    "workspace_data_dir",
    "workspace_storage_dir",
]
