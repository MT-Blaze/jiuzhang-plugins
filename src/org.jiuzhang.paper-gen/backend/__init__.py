"""组卷排版插件后端（org.jiuzhang.paper-gen）。

本包只 import ``jzo_plugin_sdk``、标准库与三方库；不 import 底座 ``app``。
- ``papergen.routes``：FastAPI 路由（配置/记录/成品预览/导出）；
- ``papergen.latex_gen``：exam-zh LaTeX 生成（学生/解析/原位/集中答案/答题卡）；
- ``papergen.latex_compile``：XeLaTeX 两遍编译、受限环境与 PDF 缓存；
- ``papergen.word_export``：Word 导出（pandoc 可用走 pandoc，缺失显式降级）；
- ``papergen.config_store`` / ``records_store``：工作区 TOML 持久化。

部分生成与渲染逻辑改编自 JudgePeach/math-question-bank（AGPL-3.0-only，已修改），
详见文件头与仓库 NOTICE。
"""

from __future__ import annotations

from fastapi import APIRouter

from jzo_plugin_sdk import PluginContext

from .papergen import routes, runtime


class PaperGenService:
    def __init__(self, context: PluginContext) -> None:
        self.context = context
        self.router: APIRouter = routes.build_router()

    def start(self) -> None:
        runtime.configure(self.context)


def create(context: PluginContext) -> PaperGenService:
    runtime.configure(context)
    return PaperGenService(context)


__all__ = ["PaperGenService", "create"]
