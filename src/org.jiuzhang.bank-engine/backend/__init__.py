"""题库引擎 v2 后端：35 表纯后台数据引擎，经 Host API 供录题、组卷、讲义调用。

本包只 import ``jzo_plugin_sdk``、标准库与三方库；库文件位置由 ``runtime`` 注入，
插件被装到哪个工作区，数据就落在哪个工作区的 ``data/banks/`` 下。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from jzo_plugin_sdk import PluginContext

from .bank_engine import (
    builder,
    compat_api,
    dict_cache,
    dict_pinyin,
    runtime,
    service as engine_service,
)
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
        # v23 起拼音是库里的列，载荷首算只剩「读库 + 搬 dataclass」（十几毫秒）；
        # 启动时仍然先热一遍，把这点成本挪出第一个请求——录题端预填只有 100ms 软预算。
        spent = dict_cache.warm(self._dictionary_payload)
        self.context.logger.info(
            "题库引擎 v2 就绪：%s（本次新建=%s；字典载荷预热 %.0f ms）",
            report.db_path, report.created, spent,
        )

    def stop(self) -> None:
        self.ready = False
        # 换工作区 / 停插件时把方言字典缓存一并丢掉：下一个工作区的库不是这一本。
        dict_cache.invalidate()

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

    def stats(self) -> Any:
        return compat_api.stats()

    def dictionaries(self) -> Any:
        """只读字典快照：录题端预填批次元数据时按名字换 ID。

        只做一件事：把引擎内部已有的字典 dataclass 搬成可序列化结构
        （bank_engine.service.dictionaries() 与 regions()），不新写 SQL、不碰写路径。
        引擎没起来或还没建库时回空结构——调用方（录题端预填）不许因为字典缺席
        把上传流程带崩，拿不到 ID 就留空，绝不猜。

        整份载荷走 dict_cache：命中缓存必须 <5ms；v23 起未命中也不再现算拼音，
        只花读库与拼载荷的钱（区划 3214 行 + 学校 347 行）。
        """
        return dict_cache.cached(self._dictionary_payload)

    def _dictionary_payload(self) -> dict[str, Any]:
        """真正拼载荷：三支只读查询 + 补拼音；只在缓存未命中时被调到。"""
        empty: dict[str, Any] = {
            "grades": [], "subjects": [], "exam_types": [],
            "exam_levels": [], "regions": [], "schools": [],
        }
        try:
            found = engine_service.dictionaries()
            regions = engine_service.regions()
            schools = self._school_dict()
        except Exception:  # noqa: BLE001 - 字典缺席是常态，不抛给调用方
            return empty
        return {
            "grades": [asdict(item) for item in found.grades],
            "subjects": [asdict(item) for item in found.subjects],
            # 每一行都带 initials（首字母）与 pinyin（全拼）。
            # 地区 / 学校的拼音 v23 起直接取库里的列（写入与迁移时算好），这里只搬字段；
            # 考试类型 / 层级行数太少（7 + 11），仍按老口径现算。
            "exam_types": dict_pinyin.with_pinyin(
                [asdict(item) for item in found.exam_types]),
            "exam_levels": dict_pinyin.with_pinyin(
                [asdict(item) for item in found.exam_levels]),
            "regions": dict_pinyin.with_stored_pinyin(
                [asdict(item) for item in regions], label="regions"),
            # 学校字典只出预填要的几列：认名字、落主键、顺手带出地区与全称/简称拼音。
            "schools": dict_pinyin.with_stored_school_pinyin(schools, label="schools"),
        }

    @staticmethod
    def _school_dict() -> list[dict[str, Any]]:
        """学校字典：一条单表查询取全，拼音直接取库里的四列。

        v23 起不再借分页取全（出厂 347 行、超过一页要翻页，少翻一次就少认一所学校），
        也不现算拼音：service.school_dict() 一次读完，行上带的 initials / pinyin /
        short_initials / short_pinyin 就是写库时算好的那四列。
        """
        return [
            {
                "id": int(item.id),
                "name": str(item.name),
                "short_name": str(item.short_name),
                "code": str(item.code),
                "region_id": None if item.region_id is None else int(item.region_id),
                "initials": item.initials,
                "pinyin": item.pinyin,
                "short_initials": item.short_initials,
                "short_pinyin": item.short_pinyin,
            }
            for item in engine_service.school_dict()
        ]

    def ai_meta_catalog(self) -> Any:
        """AI 识别/解析用的元数据候选目录：模块、知识点(带所属模块)、难度判定口径。

        录题后端批量识别与元数据补全任务经 bank.provider 读它；走 dict_cache 60 秒缓存，
        与面板字典共用同一把失效钩子（字典控制台改名/改分档后立即生效）。
        """
        return dict_cache.cached(self._ai_meta_payload, key="ai_meta")

    def _ai_meta_payload(self) -> dict[str, Any]:
        empty: dict[str, Any] = {
            "modules": [], "knowledge_points": [], "difficulties": [],
        }
        try:
            found = engine_service.dictionaries()
            modules = engine_service.modules()
            points: list[dict[str, Any]] = []
            offset = 0
            while True:
                items, module_map, total = engine_service.knowledge_points_with_modules(
                    subject_id=None, keyword=None, limit=200, offset=offset
                )
                for item in items:
                    mods = module_map.get(item.id, ())
                    points.append({
                        "id": item.code,
                        "code": item.code,
                        "name": item.name,
                        "module_codes": [str(m.code) for m in mods],
                    })
                offset += len(items)
                if not items or offset >= total:
                    break
        except Exception:  # noqa: BLE001 - 引擎没起来时回空目录，不拦调用方
            return empty
        return {
            "modules": [{"code": str(m.code), "name": str(m.name)} for m in modules],
            "knowledge_points": points,
            "difficulties": [
                {
                    "code": str(d.code),
                    "name": str(d.name),
                    "description": str(d.description or ""),
                    "ai_prompt": str(d.ai_prompt or ""),
                }
                for d in found.difficulties
            ],
        }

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
        try:
            return compat_api.upsert_school(school, region)
        finally:
            # 学校字典换了内容（新增 / 简称回写）：缓存立刻作废，
            # 否则老师刚录入的学校要等 60 秒才搜得到。
            dict_cache.invalidate()

    def ensure_bank(self) -> Any:
        return compat_api.ensure_bank()

    def status(self) -> Any:
        return engine_service.status()


def create(context: PluginContext) -> BankEngineService:
    return BankEngineService(context)


__all__ = ["BankEngineService", "create", "router"]
