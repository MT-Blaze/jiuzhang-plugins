"""录题工作台路由汇总：保持底座原挂载次序，路径与依赖一字不改。"""

from __future__ import annotations

from fastapi import APIRouter

from . import (
    agents,
    ai_center,
    assets,
    ingest,
    layout,
    meta,
    models,
    norm,
    norm_console,
    pending,
    pending_reidentify,
    pending_return,
    questions,
    tikz,
)

_MODULES = (
    questions,
    ai_center,
    agents,
    assets,
    pending,
    pending_reidentify,
    pending_return,
    meta,
    norm,
    norm_console,
    ingest,
    layout,
    models,
    tikz,
)


def build_router() -> APIRouter:
    router = APIRouter()
    for module in _MODULES:
        router.include_router(module.router)
    return router


__all__ = ["build_router"]
