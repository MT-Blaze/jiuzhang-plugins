"""MCP 助手的宿主 HTTP 入口：录入事务、工作区状态与客户端配置。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
接口语义参照参考项目 ``mathbank/mcp_import_api.py`` / ``mcp_setup_api.py``，
路由按九章插件后端模式挂载；所有写接口走一次性 ``X-JZO-Token``
（``require_write_token``），并且只接受本机回环来源。
"""

from __future__ import annotations

import ipaddress
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from jzo_plugin_sdk.security import require_write_token

from . import config as setup_config
from . import prompts, service, workspace
from .schemas import SetupRequest

router = APIRouter(prefix="/api/assistant/mcp", tags=["assistant-mcp"])


def _loopback(request: Request) -> bool:
    host = getattr(getattr(request, "client", None), "host", "") or ""
    if host == "testclient":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _require_local(request: Request) -> None:
    if not _loopback(request):
        raise HTTPException(status_code=403, detail="请在运行九章算子的本机调用此接口。")


@router.post("/submit", summary="接收助手提交的题卡，暂存待审工作区（写令牌）",
              dependencies=[Depends(require_write_token)])
def assistant_submit(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _require_local(request)
    try:
        return service.submit(payload)
    except service.WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/preview", summary="预检批次：格式、契约与查重，通过项生成预检码（写令牌）",
              dependencies=[Depends(require_write_token)])
def assistant_preview(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _require_local(request)
    try:
        return service.preview(payload)
    except service.WorkspaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/import", summary="凭预检码把通过项写入主库，逐题回执幂等（写令牌）",
              dependencies=[Depends(require_write_token)])
def assistant_import(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _require_local(request)
    try:
        return service.commit(payload)
    except service.WorkspaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:  # noqa: BLE001 - 不把驱动/路径细节漏给客户端
        raise HTTPException(
            status_code=503, detail="入库未确认，请查询原批次状态，检查材料和本机存储。") from None


@router.get("/batches/{batch_id}", summary="按批次编号查询待审工作区状态与入库回执")
def assistant_batch(batch_id: str) -> dict[str, Any]:
    try:
        return service.status(batch_id)
    except service.WorkspaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/workspace", summary="列出助手待审工作区批次摘要")
def assistant_workspace() -> dict[str, Any]:
    return workspace.list_batches()


def _setup_payload(client: str, state: dict[str, Any], probe: dict[str, Any] | None) -> dict[str, Any]:
    return {
        **state,
        "probe": probe,
        "manual": setup_config.manual_config(client),
        "server": setup_config.server_command(),
        "examples": prompts.examples(),
        "clients": list(setup_config.CLIENTS),
    }


@router.get("/setup", summary="查询客户端 MCP 配置状态与配置片段（只读）")
def assistant_setup_status(client: str = "claude_code") -> dict[str, Any]:
    if client not in setup_config.CLIENTS:
        raise HTTPException(status_code=400, detail="不支持该助手。")
    probe = None
    try:
        state = setup_config.client_config(client, "status")
    except setup_config.SetupError as exc:
        state = {"state": "blocked", "warning": str(exc)}
    return _setup_payload(client, state, probe)


@router.post("/setup", summary="检测/写入/移除客户端 MCP 配置（写令牌，仅本机）",
              dependencies=[Depends(require_write_token)])
def assistant_setup_write(request: Request, payload: SetupRequest = Body(...)) -> dict[str, Any]:
    _require_local(request)
    client, action = payload.client, payload.action
    try:
        probe = setup_config.probe_server() if action in ("check", "configure") else None
        try:
            state = setup_config.client_config(client, "status" if action == "check" else action)
        except setup_config.SetupError as exc:
            if action not in ("status", "check"):
                raise
            state = {"state": "blocked", "warning": str(exc)}
        return _setup_payload(client, state, probe)
    except setup_config.SetupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


__all__ = ["router"]
