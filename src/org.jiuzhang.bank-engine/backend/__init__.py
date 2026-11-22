"""题库引擎 v2 后端：35 表纯后台数据引擎，经 Host API 供录题、组卷、讲义调用。

本包只 import ``jzo_plugin_sdk``、标准库与三方库；库文件位置由 ``runtime`` 注入，
插件被装到哪个工作区，数据就落在哪个工作区的 ``data/banks/`` 下。
"""

from __future__ import annotations

from typing import Any

from jzo_plugin_sdk import PluginContext

from .bank_engine import builder, compat_api, runtime, service as engine_service
from .routes import router


class BankEngineService:
    """后端对象：路由由底座挂载，能力 ``bank.provider`` 由底座登记。"""

    def __init__(self, context: PluginContext) -> None:
        self.context = context
        self.router = router
        runtime.configure(
            plugin_dir=context.plugin_dir,
            workspace_data_dir=context.workspace_data_dir,
            workspace_id=context.workspace_id,
            root_data_dir=context.root_data_dir,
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

    def create_question(self, document: Any, *, sources: Any = None) -> Any:
        return compat_api.create_question(document, sources=sources)

    def update_question(self, question_id: str, patch: Any, *, sources: Any = None) -> Any:
        return compat_api.update_question(question_id, patch, sources=sources)

    def delete_question(self, question_id: str) -> Any:
        return compat_api.delete_question(question_id)

    def get_question(self, question_id: str) -> Any:
        return compat_api.get_question(question_id)

    def get_many(self, ids: Any) -> Any:
        return compat_api.get_many(ids)

    def question_sources(self, question_id: str) -> Any:
        return compat_api.question_sources(question_id)

    def list_questions(self, **filters: Any) -> Any:
        return compat_api.list_questions(**filters)

    def random_question(self, **filters: Any) -> Any:
        return compat_api.random_question(**filters)

    def stats(self) -> Any:
        return compat_api.stats()

    def metadata(self) -> Any:
        return compat_api.metadata()

    def set_metadata(self, values: Any) -> Any:
        return compat_api.set_metadata(values)

    def dashboard_stats(self) -> Any:
        return compat_api.dashboard_stats()

    def daily_counts(self, days: int = 365) -> Any:
        return compat_api.daily_counts(days)

    def review_summary(self) -> Any:
        return compat_api.review_summary()

    def textbooks(self) -> Any:
        return compat_api.textbooks()

    def textbook_id_for(self, legacy_id: str) -> Any:
        return compat_api.textbook_id_for(legacy_id)

    def topics(self, **filters: Any) -> Any:
        return compat_api.topics(**filters)

    def topic_notes(self, topic_id: str) -> Any:
        return compat_api.topic_notes(topic_id)

    def export_documents(self) -> Any:
        return compat_api.export_documents()

    def import_questions(self, documents: Any, *, mode: str = "upsert") -> Any:
        return compat_api.import_questions(documents, mode=mode)

    def bank_rows_snapshot(self) -> Any:
        return compat_api.bank_rows_snapshot()

    def bank_rows_for_candidates(self) -> Any:
        return compat_api.bank_rows_for_candidates()

    def duplicate_groups(self) -> Any:
        return compat_api.duplicate_groups()

    def merge_questions(self, primary_id: Any, copy_ids: Any) -> Any:
        return compat_api.merge_questions(primary_id, copy_ids)

    def upsert_school(self, school: Any, region: str = "") -> Any:
        return compat_api.upsert_school(school, region)

    def ensure_bank(self) -> Any:
        return compat_api.ensure_bank()

    def status(self) -> Any:
        return engine_service.status()


def create(context: PluginContext) -> BankEngineService:
    return BankEngineService(context)


__all__ = ["BankEngineService", "create", "router"]
