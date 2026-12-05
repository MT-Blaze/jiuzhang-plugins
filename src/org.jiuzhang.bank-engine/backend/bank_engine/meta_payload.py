"""录题面板的整份下拉载荷：基础五表 + 类型 / 层级 / 主体 + 模块 + 区划。

从 routes.py 搬出来的同目录兄弟文件（550 行红线）：路由只管挂口子与鉴权，
「拿哪几张字典、每行带哪些拼音字段」是服务层的事，住在银行引擎包里。

2026-12-05 性能军令留下的口径：这份载荷 467KB、3214 行区划，
冷算只剩读库 + 组装（v23 起拼音已落库，不再现算），缓存由调用方
（routes.engine_meta 的 dict_cache）兜住——所以这里只管「拼一份新的」。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from . import dict_pinyin, service


def build() -> dict[str, Any]:
    """拼一份面板载荷：整份算一次，命中缓存时根本走不到这里。"""
    found = service.dictionaries()
    return {
        "subjects": [asdict(item) for item in found.subjects],
        "grades": [asdict(item) for item in found.grades],
        "question_types": [asdict(item) for item in found.question_types],
        "difficulties": [asdict(item) for item in found.difficulties],
        "qualities": [asdict(item) for item in found.qualities],
        # 每行都带 initials（首字母）与 pinyin（全拼）：录题端的选择器据此支持
        # 「xxtk / xuexiaotongkao → 学校统考」这类纯字母检索。地区 / 学校的拼音是
        # v23 落库的列（直接取），类型 / 层级行数太少，仍旧现算。
        "exam_types": dict_pinyin.with_pinyin(
            [asdict(item) for item in found.exam_types]),
        "exam_levels": dict_pinyin.with_pinyin(
            [asdict(item) for item in found.exam_levels]),
        "exam_orgs": [asdict(item) for item in found.exam_orgs],
        # v18 模块字典：录题端按 module_code 挂题干，缺了会退回本地兜底清单。
        "modules": [asdict(item) for item in service.modules()],
        "regions": dict_pinyin.with_stored_pinyin(
            [asdict(item) for item in service.regions()], label="regions"),
    }


__all__ = ["build"]
