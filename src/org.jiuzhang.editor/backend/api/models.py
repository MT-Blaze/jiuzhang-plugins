"""模型注册表的 HTTP 口子：只读聚合＋本地 MinerU 一键装＋配置勾选代笔。

注册表状态每次现算（插件目录 × 通用规则 × 运行时体检），不出网、不碰库；
本地模型接口只保留 MinerU·本地（mineru_local）一个，本地 VLM 与 RapidOCR/YOLO
已下架。启用/停用＋默认选择用请求插件自身 id 代笔进其插件目录 model_prefs.toml，
绝不落宿主 data/；未声明 models.catalog 的插件没有目录就没有勾选语义，一律 403。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ..ingest import mineru_setup, model_prefs, registry
from jzo_plugin_sdk.security import require_write_token

router = APIRouter(tags=["models"])


@router.get("/api/models/registry", summary="模型目录 × 运行时三态（ready/degraded/blocked）")
def models_registry(probe: int = Query(1)) -> dict[str, Any]:
    # probe=0＝启动注入下拉：复用上次硬件快照，不跑探针（2.20.0 卡§1）。
    return registry.status(probe_hardware=bool(probe))


@router.get("/api/models/mineru/status", summary="本地 MinerU 安装进度（只读）")
def mineru_status() -> dict[str, Any]:
    return mineru_setup.status()


@router.post(
    "/api/models/mineru/install",
    status_code=202,
    summary="一键安装本地 MinerU（engines/mineru/ 隔离环境，国内镜像）",
    dependencies=[Depends(require_write_token)],
)
def mineru_install() -> dict[str, Any]:
    try:
        return mineru_setup.start_install()
    except mineru_setup.MineruSetupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/api/models/mineru/uninstall",
    summary="卸载本地 MinerU（先停服再删 engines/mineru/，老师点击＋确认发起）",
    dependencies=[Depends(require_write_token)],
)
def mineru_uninstall() -> dict[str, Any]:
    from ..ingest.recognize import mineru_service

    mineru_service.stop()
    try:
        return mineru_setup.uninstall()
    except mineru_setup.MineruSetupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _catalog_plugin(plugin_id: str) -> None:
    """代笔资格：已安装、启用且声明 models.catalog；不合格一律 403。"""
    from jzo_plugin_sdk.plugins import discover_plugins

    for info in discover_plugins().get("plugins", []):
        if info["id"] != plugin_id:
            continue
        if registry.CATALOG_CAPABILITY not in (info.get("capabilities") or []):
            raise HTTPException(
                status_code=403,
                detail="插件未声明 models.catalog 能力，没有模型目录就没有勾选语义")
        if not info.get("enabled"):
            raise HTTPException(status_code=403, detail="插件已停用，不能改模型配置")
        return
    raise HTTPException(status_code=403, detail="插件未安装，不能代笔模型配置")


@router.post(
    "/api/models/prefs",
    summary="启用/停用＋默认选择（代笔进请求插件自身目录，不落 data/）",
    dependencies=[Depends(require_write_token)],
)
def models_prefs(payload: dict[str, Any] = Body(...),
                 plugin_id: str = Query("")) -> dict[str, Any]:
    _catalog_plugin(plugin_id)
    try:
        return model_prefs.save(
            payload, [item["id"] for item in registry.catalog(plugin_id)], plugin_id)
    except model_prefs.PrefsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
