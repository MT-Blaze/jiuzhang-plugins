"""录题工作台后端运行时：绑定宿主路径、自举笔记字典、断点续跑、收口本地识别服务。"""
from __future__ import annotations
import asyncio
from typing import Any
from jzo_plugin_sdk import config
def bind(context: Any) -> None:
    """把插件上下文的数据目录接到 SDK 路径门面上。"""
    config.bind_context(context)
def seed_host_state(logger: Any = None) -> None:
    """记号标准字典闭集种子自举：幂等补差，老师选择永不覆盖。"""
    try:
        from jzo_plugin_sdk.content import latex_norm
        report = latex_norm.import_seed()
    except Exception:  # noqa: BLE001 - 种子自举失败不得挡住底座启动
        if logger is not None:
            logger.exception("记号标准字典种子自举失败，已跳过；清洗回落冻结基线")
        return
    if logger is not None:
        logger.info(
            "记号标准字典就绪：新增条目=%s 跳过=%s",
            report["entries_added"], report["entries_skipped"],
        )
async def stop_local_services() -> None:
    """本地 MinerU 是懒起服的子进程：收口必须显式停＋端口复验。"""
    from .ingest.recognize import mineru_service
    await asyncio.to_thread(mineru_service.stop)
def resume_ingest(logger: Any = None) -> dict[str, Any]:
    """服务启动时扫一遍解析作业表：恢复排队/中断批次（同步扫库，解析本身仍排队异步跑）。"""
    try:
        from .api import ingest as ingest_api
        report = ingest_api.resume_ingest_jobs()
    except Exception:  # noqa: BLE001 - 恢复失败只记日志，不拖垮底座启动
        if logger is not None:
            logger.exception("解析断点续跑扫描失败，已跳过")
        return {"reset": [], "dropped": [], "queued": 0, "scheduled": []}
    if logger is not None and (report.get("reset") or report.get("scheduled")):
        logger.info(
            "解析断点续跑：复位 %d 批，重新入队 %d 批",
            len(report.get("reset") or []), len(report.get("scheduled") or []))
    return report
__all__ = ["bind", "seed_host_state", "stop_local_services", "resume_ingest"]
