"""录题工作台路由汇总：保持底座原挂载次序，路径与依赖一字不改。"""
from __future__ import annotations
from fastapi import APIRouter
from ..assistant_mcp import routes as assistant_mcp_routes
from . import (
    agents,
    ai_center,
    assets,
    evidence,
    ingest,
    meta,
    models,
    norm,
    norm_console,
    pending,
    pending_return,
)
_MODULES = (
    ai_center,
    agents,
    assets,
    pending,
    pending_return,
    meta,
    norm,
    norm_console,
    ingest,
    evidence,
    models,
)
def build_router() -> APIRouter:
    router = APIRouter()
    for module in _MODULES:
        router.include_router(module.router)
    router.include_router(assistant_mcp_routes.router)
    return router
__all__ = ["build_router"]
