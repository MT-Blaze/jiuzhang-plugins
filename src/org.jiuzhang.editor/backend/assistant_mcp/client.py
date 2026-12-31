"""MCP stdio 进程到本机九章宿主的窄桥（只走 127.0.0.1，不读工具入参里的地址）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
参照参考项目 ``mathbank/mcp_commit_client.py`` 的「无代理、先验身份、令牌只来自
本机文件」思路；九章写令牌在 ``data/.local_token`` 且用后即焚，因此每次写请求
前重新读盘，绝不缓存、打印或写入错误信息。
"""

from __future__ import annotations

import http.client
import json
import os
import re
from typing import Any

from . import paths

MAX_REPLY = 2 * 1024 * 1024


class ClientError(ValueError):
    """可展示给用户的调用错误，不含令牌或磁盘路径。"""


class HostUnavailable(ClientError):
    """本机宿主未启动或连接中断。"""


def _read_token() -> str:
    env_token = os.environ.get("JZO_LOCAL_TOKEN", "").strip()
    if env_token:
        return env_token
    path = paths.token_path()
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if not token:
        raise ClientError("未找到本机写令牌，请先启动一次九章算子（data/.local_token）。")
    return token


def _detail_message(payload: Any) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, dict):
            message = detail.get("message")
            errors = detail.get("errors")
            if isinstance(errors, list) and errors:
                extra = "；".join(str(item) for item in errors[:5])
                return (str(message) + "：" + extra) if message else extra
            if isinstance(message, str):
                return message
    return "本机九章未能处理请求，请检查题库与批次状态。"


def _healthy(host: str, port: int) -> None:
    try:
        connection = http.client.HTTPConnection(host, port, timeout=3)
        connection.request("GET", "/healthz")
        response = connection.getresponse()
        raw = response.read(8192)
        connection.close()
    except (OSError, http.client.HTTPException):
        raise HostUnavailable("请先启动九章算子，保持本机服务运行后再用本批预检或入库。") from None
    try:
        health = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise HostUnavailable("本机端口没有运行九章算子，请用本目录的启动器启动后再试。") from None
    if response.status != 200 or health.get("service") != "jiuzhang-operator":
        raise HostUnavailable("本机端口没有运行九章算子，请用本目录的启动器启动后再试。")


def request(method: str, path: str, body: dict[str, Any] | None = None, *, write: bool = False,
            timeout: float = 120.0) -> Any:
    host, port = paths.host_address()
    _healthy(host, port)
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if write:
        headers["X-JZO-Token"] = _read_token()
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read(MAX_REPLY + 1)
    except (OSError, http.client.HTTPException):
        raise HostUnavailable("本机九章连接中断，请检查服务是否仍在运行。") from None
    finally:
        connection.close()
    if len(raw) > MAX_REPLY:
        raise ClientError("本机九章返回过长，请缩小范围后重试。")
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeError):
        raise ClientError("本机九章返回无法解析，请检查服务版本。") from None
    if response.status == 401:
        raise ClientError("写令牌无效或已过期；令牌见 data/.local_token 且用后即焚，请重试（每次写请求前需重新读取）。")
    if response.status == 403:
        raise ClientError(_detail_message(payload) if payload else "请求被本机九章拒绝。")
    if response.status not in (200, 201):
        raise ClientError(_detail_message(payload))
    return payload


def submit(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return request("POST", "/api/assistant/mcp/submit", payload, write=True, timeout=120)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None


def status(batch_id: str) -> dict[str, Any]:
    try:
        return request("GET", "/api/assistant/mcp/batches/" + batch_id, timeout=30)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None


def preview(batch_id: str) -> dict[str, Any]:
    try:
        return request("POST", "/api/assistant/mcp/preview", {"batch_id": batch_id},
                       write=True, timeout=300)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None


def commit(batch_id: str, preview_token: str) -> dict[str, Any]:
    host, port = paths.host_address()
    try:
        _healthy(host, port)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None
    try:
        return request("POST", "/api/assistant/mcp/import",
                       {"batch_id": batch_id, "preview_token": preview_token},
                       write=True, timeout=600)
    except HostUnavailable:
        raise ClientError(
            "尚未收到入库回执，请先用 get_submission_status 查询原批次，切勿新建批次重试。") from None
    except ClientError:
        raise


def workspace_batches() -> dict[str, Any]:
    try:
        return request("GET", "/api/assistant/mcp/workspace", timeout=30)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None


def setup_get(client: str) -> dict[str, Any]:
    try:
        return request("GET", "/api/assistant/mcp/setup?client=" + client, timeout=60)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None


def setup_post(client: str, action: str) -> dict[str, Any]:
    try:
        return request("POST", "/api/assistant/mcp/setup",
                       {"client": client, "action": action}, write=True, timeout=120)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None


def papergen_config() -> dict[str, Any]:
    try:
        return request("GET", "/api/paper-gen/config", timeout=30)
    except HostUnavailable as exc:
        raise ClientError(str(exc)) from None


def papergen_export(payload: dict[str, Any], target: str) -> tuple[bytes, dict[str, str]]:
    host, port = paths.host_address()
    _healthy(host, port)
    body = json.dumps({**payload, "target": target}, ensure_ascii=False, allow_nan=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "*/*", "X-JZO-Token": _read_token()}
    connection = http.client.HTTPConnection(host, port, timeout=600)
    try:
        connection.request("POST", "/api/paper-gen/export", body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read(32 * 1024 * 1024 + 1)
        meta = {key: response.getheader(key) or "" for key in
                ("Content-Disposition", "X-Export-Filename", "X-Export-Engine",
                 "X-Export-Warning", "X-Export-Warnings", "Content-Type")}
    except (OSError, http.client.HTTPException):
        raise HostUnavailable("本机九章连接中断，未完成导出。") from None
    finally:
        connection.close()
    if len(raw) > 32 * 1024 * 1024:
        raise ClientError("导出文件过大，请在组卷页导出。")
    if response.status == 401:
        raise ClientError("写令牌无效或已过期，请重试。")
    if response.status != 200:
        try:
            payload_err = json.loads(raw.decode("utf-8"))
            message = _detail_message(payload_err)
        except (ValueError, UnicodeError):
            message = "导出失败，请检查原题、配图与本地排版组件。"
        raise ClientError(message)
    return raw, meta


def sanitize_filename(value: str) -> str:
    name = re.sub(r'[/\\:*?"<>|\r\n\t]+', "_", str(value or "")).strip(" ._")[:120]
    return name or "export.zip"


__all__ = ["ClientError", "HostUnavailable", "commit", "papergen_config", "papergen_export",
           "preview", "request", "sanitize_filename", "setup_get", "setup_post", "status", "submit",
           "workspace_batches"]
