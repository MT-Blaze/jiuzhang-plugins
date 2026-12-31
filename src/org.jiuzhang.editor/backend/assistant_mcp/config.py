"""九章 MCP 本地客户端配置（仅本机设置入口调用；不读浏览器传来的路径）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
按参考项目 ``mathbank/mcp_config.py`` 的标记块、字节级保留合并与可逆移除
移植，服务键与标记块改为 ``jiuzhang``；命令指向九章底座 ``scripts/jiuzhang_mcp.py``。
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 便携运行
    import tomli as tomllib  # type: ignore

from . import paths

MAX_CONFIG_BYTES = 4 * 1024 * 1024
_EDIT_LOCK = threading.Lock()
_MANUAL = {"doubao", "other"}
_TOML_START = "# Jiuzhang MCP begin"
_TOML_END = "# Jiuzhang MCP end"
SERVER_NAME = "jiuzhang"
CLIENTS = ("workbuddy", "claude_code", "codex", "claude_desktop", "antigravity", "doubao", "other")


class SetupError(Exception):
    """可展示给用户的诊断，不含任何客户端文件内容。"""


def server_command(operator_root: Path | str | None = None) -> dict[str, object]:
    root = Path(operator_root) if operator_root is not None else paths.operator_root()
    script = root.joinpath(*paths.MCP_SCRIPT_RELATIVE)
    return {"command": str(Path(sys.executable).absolute()), "args": ["-IBu", str(script)]}


def _entry(client: str, root: Path | None) -> dict[str, object]:
    command = server_command(root)
    if client in ("workbuddy", "claude_code"):
        command["type"] = "stdio"
    return command


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _toml_block(root: Path | None) -> str:
    command = server_command(root)
    args = json.dumps(command["args"], ensure_ascii=False)
    return (f"{_TOML_START}\n[mcp_servers.{SERVER_NAME}]\n"
            f"command = {_json(command['command'])}\nargs = {args}\n{_TOML_END}\n")


def manual_config(client: str, *, operator_root: Path | str | None = None) -> str:
    root = Path(operator_root) if operator_root is not None else None
    if client == "codex":
        return _toml_block(root)
    return _json({"mcpServers": {SERVER_NAME: _entry(client, root)}})


def _safe_target(path: Path, home: Path) -> None:
    if not path.is_absolute() or not path.is_relative_to(home) or ".." in path.parts:
        raise SetupError("配置不在当前用户目录，请改用手动配置。")
    current = home
    for name in path.relative_to(home).parts:
        current /= name
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise SetupError("配置路径包含链接，请在助手内手动配置。")
        if current == path:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise SetupError("配置文件类型异常，请改用手动配置。")
        elif not stat.S_ISDIR(info.st_mode):
            raise SetupError("配置目录不可用，请改用手动配置。")


def _read(path: Path, home: Path) -> bytes | None:
    _safe_target(path, home)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        handle = os.fdopen(os.open(path, flags), "rb")
    except FileNotFoundError:
        return None
    with handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SetupError("该配置文件无法安全读取。")
        data = handle.read(MAX_CONFIG_BYTES + 1)
        if len(data) > MAX_CONFIG_BYTES:
            raise SetupError("配置文件过大，请改用手动配置。")
        return data


def _commit(path: Path, home: Path, previous: bytes | None, updated: bytes) -> None:
    if len(updated) > MAX_CONFIG_BYTES:
        raise SetupError("配置文件过大，请改用手动配置。")
    _safe_target(path, home)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _safe_target(path, home)
    if previous is not None and not (path.stat().st_mode & stat.S_IWUSR and os.access(path, os.W_OK)):
        raise SetupError("助手配置为只读，请在助手内手动配置。")
    fd, name = tempfile.mkstemp(prefix=".jiuzhang-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        if _read(path, home) != previous:
            raise SetupError("助手刚刚更新了配置，请关闭助手后重试。")
        if previous is not None:
            os.replace(name, path)
        elif os.name == "nt":
            os.rename(name, path)
        else:
            os.link(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    if _read(path, home) != updated:
        raise SetupError("配置已发生变化，请重新检查。")


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("Duplicate key")
    return result


def _invalid(_: object) -> None:
    raise ValueError("Invalid constant")


_DECODER = json.JSONDecoder(object_pairs_hook=_unique, parse_constant=_invalid)


def _space(text: str, pos: int) -> int:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def _member(text: str, start: int, name: str) -> tuple[int, int, int]:
    pos = _space(text, start + 1)
    last_comma = None
    while text[pos] != "}":
        key, colon = _DECODER.raw_decode(text, pos)
        value_start = _space(text, _space(text, colon) + 1)
        _, end = _DECODER.raw_decode(text, value_start)
        after = _space(text, end)
        if key == name:
            if text[after] == ",":
                return pos if last_comma is not None else start + 1, value_start, after + 1
            return last_comma if last_comma is not None else start + 1, value_start, after
        last_comma = after
        pos = _space(text, after + 1) if text[after] == "," else after
    raise ValueError("Missing key")


def _edit_json(text: str, current: dict[str, object], entry: dict[str, object], remove: bool, eol: str) -> str:
    start = _space(text, 0)
    if "mcpServers" in current:
        _, start, _ = _member(text, start, "mcpServers")
        key, value, others = SERVER_NAME, entry, current["mcpServers"]
    else:
        key, value, others = "mcpServers", {SERVER_NAME: entry}, current
    if remove:
        first, _, last = _member(text, start, key)
        return text[:first] + text[last:]
    indent = "    " if key == SERVER_NAME else "  "
    inserted = eol + indent + _json(key) + ": " + _json(value).replace("\n", eol + indent)
    return text[:start + 1] + inserted + ("," if others else eol + indent[:-2]) + text[start + 1:]


def _parse(text: str, codex: bool) -> tuple[dict[str, object], dict[str, object]]:
    value = tomllib.loads(text) if codex else _DECODER.decode(text)
    if not isinstance(value, dict):
        raise ValueError("Invalid root")
    servers = value.get("mcp_servers" if codex else "mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("Invalid servers")
    return value, servers


def _inspect(client: str, raw: bytes | None, action: str, root: Path | None) -> tuple[str, bytes | None]:
    codex = client == "codex"
    text = (raw or b"").decode("utf-8-sig")
    if not codex and not text.strip():
        text = "{}"
    current, servers = _parse(text, codex)
    entry = _entry(client, root)
    eol = "\r\n" if "\r\n" in text else "\n"
    block = _toml_block(root).replace("\n", eol)
    exists = SERVER_NAME in servers
    if any(key.casefold() == SERVER_NAME and key != SERVER_NAME for key in servers):
        return "conflict", None
    if exists and (servers[SERVER_NAME] != entry or (codex and text.count(block) != 1)):
        return "conflict", None
    if action == "status" or exists == (action == "configure"):
        return ("configured" if exists else "available"), None
    remove = action == "remove"
    if codex:
        if not remove and (_TOML_START in text or _TOML_END in text):
            raise SetupError("配置中已有其他 Jiuzhang 标记，请手动检查。")
        updated = text.replace(block, "", 1) if remove else (
            text + (eol if text and not text.endswith("\n") else "") + block)
    else:
        updated = _edit_json(text, current, entry, remove, eol)
    expected = dict(current)
    expected_servers = dict(servers)
    if remove:
        expected_servers.pop(SERVER_NAME)
    else:
        expected_servers[SERVER_NAME] = entry
    server_key = "mcp_servers" if codex else "mcpServers"
    expected[server_key] = expected_servers
    verified, _ = _parse(updated, codex)
    if codex and not expected_servers and server_key not in verified:
        expected.pop(server_key)
    if verified != expected:
        raise SetupError("无法只改动 Jiuzhang 这一项，请使用手动配置。")
    prefix = b"\xef\xbb\xbf" if raw and raw.startswith(b"\xef\xbb\xbf") else b""
    return ("available" if remove else "configured"), prefix + updated.encode("utf-8")


def windows_claude_package_configs(home: Path) -> tuple[Path, ...]:
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    families = ("Claude_pzs8sxrjxfjjc", "AnthropicPBC.Claude_fnn82j28hfe8t")
    return tuple(
        directory / "claude_desktop_config.json"
        for family in families
        for directory in (
            local / "Claude-Data" / family.lower(),
            local / "Packages" / family / "LocalCache" / "Roaming" / "Claude",
        )
    )


def assistant_config_paths(home: Path, platform: str) -> dict[str, Path]:
    if platform == "darwin":
        support = home / "Library" / "Application Support"
    elif platform == "win32":
        support = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        support = home / ".config"
    return {
        "workbuddy": home / ".workbuddy" / "mcp.json",
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
        "codex": home / ".codex" / "config.toml",
        "claude_desktop": support / "Claude" / "claude_desktop_config.json",
        "claude_code": home / ".claude.json",
    }


def _windows_desktop_target(standard: Path, home: Path) -> Path:
    candidates = (standard, *windows_claude_package_configs(home))
    for path in candidates:
        _safe_target(path, home)
    found = [p for p in candidates if p.is_file()]
    if not found:
        found = [p for p in candidates if p.parent.is_dir()]
    if len(found) > 1:
        raise SetupError("检测到多个 Claude Desktop 配置位置，请在客户端确认当前目录并手动合并。")
    return found[0] if found else standard


def client_config(client: str, action: str = "status", *, home: Path | str | None = None,
                  platform: str | None = None, operator_root: Path | str | None = None) -> dict[str, object]:
    if action not in ("status", "configure", "remove"):
        raise SetupError("未知操作。")
    if client not in CLIENTS:
        raise SetupError("不支持该助手。")
    if client in _MANUAL:
        if action != "status":
            raise SetupError("请在助手的连接器设置中管理此连接。")
        return {"state": "manual"}
    if home is None:
        if client == "codex" and os.environ.get("CODEX_HOME") and Path(os.environ["CODEX_HOME"]) != Path.home() / ".codex":
            raise SetupError("当前使用自定义 CODEX_HOME，请将下方配置合并到对应的 config.toml。")
        if client == "claude_code" and os.environ.get("CLAUDE_CONFIG_DIR"):
            raise SetupError("当前使用自定义 CLAUDE_CONFIG_DIR，请在 Claude Code 中手动添加本地服务。")
    home_path = Path(home or Path.home())
    plat = platform or sys.platform
    path = assistant_config_paths(home_path, plat).get(client)
    root = Path(operator_root) if operator_root is not None else None
    if path is None:
        raise SetupError("不支持该助手。")
    try:
        with _EDIT_LOCK:
            if client == "claude_desktop" and plat == "win32":
                path = _windows_desktop_target(path, home_path)
            raw = _read(path, home_path)
            state, updated = _inspect(client, raw, action, root)
            if state == "conflict" and action != "status":
                raise SetupError("已存在不同的同名配置，已保留原内容。请在助手内核对。")
            if updated is not None:
                _commit(path, home_path, raw, updated)
            return {"state": state, "target": "~/" + path.relative_to(home_path).as_posix()}
    except (ValueError, RecursionError, OverflowError):
        raise SetupError("配置格式无法安全合并，原文件已保留。请在助手内手动配置。") from None
    except (OSError, RuntimeError):
        raise SetupError("无法访问配置文件，请检查权限、退出助手后重试或手动配置。") from None


def _probe_environment() -> dict[str, str]:
    keys = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL",
            "JZO_DATA_DIR", "JZO_PLUGINS_DIR", "JZO_PLUGIN_SOURCE_DIR", "JZO_OPERATOR_ROOT",
            "JZO_PORT", "JZO_HOST", "JZO_MCP_HOST", "JZO_BANK_DB")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env["PYTHONUTF8"] = "1"
    return env


def probe_server(*, operator_root: Path | str | None = None, timeout: int = 30) -> dict[str, object]:
    """用同一解释器拉起 stdio 服务自检：握手、工具/提示词清单与只读能力。"""
    from .prompts import list_prompts
    from .tools import list_tools

    root = Path(operator_root) if operator_root is not None else paths.operator_root()
    command = server_command(root)
    messages = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25",
         "capabilities": {}, "clientInfo": {"name": "jiuzhang-check", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 4, "method": "prompts/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "get_capabilities", "arguments": {}}},
    ]
    frames = "".join(json.dumps({"jsonrpc": "2.0", **msg}) + "\n" for msg in messages)
    try:
        result = subprocess.run(
            [str(command["command"]), *list(command["args"])], cwd=str(root),
            env=_probe_environment(), input=frames.encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
        replies = [json.loads(line) for line in result.stdout.decode("utf-8").splitlines() if line.strip()]
        if len(replies) != 4 or any(r.get("jsonrpc") != "2.0" or "error" in r for r in replies):
            raise ValueError("probe replies malformed")
        results = {r["id"]: r["result"] for r in replies}
        names = [(t["name"], t["annotations"]["readOnlyHint"]) for t in results[2]["tools"]]
        expected = [(t["name"], t["annotations"]["readOnlyHint"]) for t in list_tools()]
        if (results[1]["protocolVersion"] != "2025-11-25"
                or results[1]["serverInfo"]["name"] != "jiuzhang"
                or names != expected or results[4]["prompts"] != list_prompts()):
            raise ValueError("probe contract mismatch")
        if results[3].get("isError") or results[3]["structuredContent"]["query_read_only"] is not True:
            raise SetupError("服务已启动，但题库暂不可读。请确认题库已初始化且文件可读。")
        return {"tools": len(names), "prompts": len(results[4]["prompts"]), "read_only": False}
    except SetupError:
        raise
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
        raise SetupError("本机检测未通过。请检查九章目录和运行环境，重新启动九章后再试。") from None


__all__ = ["CLIENTS", "SERVER_NAME", "SetupError", "assistant_config_paths", "client_config",
           "manual_config", "probe_server", "server_command", "windows_claude_package_configs"]
