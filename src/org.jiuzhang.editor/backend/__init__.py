'录题工作台后端：录题、中转站、清洗、题库 CRUD 与 AI 座全部归插件。'
from __future__ import annotations
from fastapi import APIRouter
from jzo_plugin_sdk import PluginContext
from . import runtime
from .api import build_router
class EditorService:
    def __init__(self, context: PluginContext) -> None:
        self.context = context
        self.router: APIRouter = build_router()
    def start(self) -> None:
        runtime.seed_host_state(self.context.logger)
        runtime.resume_ingest(self.context.logger)
    async def stop(self) -> None:
        await runtime.stop_local_services()
def create(context: PluginContext) -> EditorService:
    runtime.bind(context)
    return EditorService(context)
__all__ = ["EditorService", "create"]
