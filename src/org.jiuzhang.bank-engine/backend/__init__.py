"""题库引擎 v2 后端：35 表纯后台数据引擎，经 Host API 供录题、组卷、讲义调用。

本包只 import ``jzo_plugin_sdk``、标准库与三方库；库文件位置由 ``runtime`` 注入，
插件被装到哪个工作区，数据就落在哪个工作区的 ``data/banks/`` 下。
"""

from __future__ import annotations

from typing import Any

from jzo_plugin_sdk import PluginContext

from .bank_engine import builder, runtime, service as engine_service
from .routes import router


class BankEngineService:
    """后端对象：路由由底座挂载，能力 ``bank.provider`` 由底座登记。"""

    def __init__(self, context: PluginContext) -> None:
        self.context = context
        self.router = router
        runtime.configure(
            plugin_dir=context.plugin_dir,
            workspace_data_dir=context.workspace_data_dir,
        )
        self.ready = False

    def start(self) -> None:
        """幂等自举：已有合法库直接复用，首次启动建 35 表并落种子。"""
        report = builder.build_engine()
        self.ready = True
        self.context.logger.info(
            "题库引擎 v2 就绪：%s（本次新建=%s）", report.db_path, report.created
        )

    def stop(self) -> None:
        self.ready = False

    def create_question(self, document: Any) -> Any:
        return engine_service.create_question(document)

    def status(self) -> Any:
        return engine_service.status()


def create(context: PluginContext) -> BankEngineService:
    return BankEngineService(context)


__all__ = ["BankEngineService", "create", "router"]
