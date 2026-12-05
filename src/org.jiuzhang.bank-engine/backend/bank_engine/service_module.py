"""模块—知识点服务（v20）：模块树的两级读取与「在模块下新建知识点」。

和 service.py 分开的理由只有一条：单文件行数红线。录题端要的「知识点能否唯一
带出一个模块」也走这里（derived_module_id），别处不另写一份口径。
"""

from __future__ import annotations

from pathlib import Path

from . import dao_base, dao_dimensions, dao_module_map
from .models import LinkedKnowledgePoint, ModuleStat


def linkage_modules(
    *,
    subject_id: int | None = None,
    db_path: Path | None = None,
) -> tuple[ModuleStat, ...]:
    """模块树第一级：模块本体单表读，已挂知识点数单表分组计数后在应用层拼。"""
    with dao_base.session(db_path) as conn:
        modules = dao_dimensions.list_modules(conn, subject_id=subject_id)
        counts = dao_module_map.module_point_counts(conn, subject_id=subject_id)
        return tuple(
            ModuleStat(
                id=module.id, code=module.code, name=module.name,
                sort_order=module.sort_order, subject_id=module.subject_id,
                point_count=counts.get(module.id, 0),
            )
            for module in modules
        )


def linkage_module_points(
    module_id: int, *, db_path: Path | None = None
) -> tuple[LinkedKnowledgePoint, ...]:
    with dao_base.session(db_path) as conn:
        return dao_module_map.module_points(conn, module_id)


def linkage_add_point_to_module(
    module_id: int,
    name: str,
    code: str | None = None,
    sort_order: int | None = None,
    *,
    db_path: Path | None = None,
) -> LinkedKnowledgePoint:
    with dao_base.session(db_path) as conn:
        return dao_module_map.add_point_to_module(
            conn, module_id, name, code=code, sort_order=sort_order
        )


__all__ = [
    "linkage_add_point_to_module",
    "linkage_module_points",
    "linkage_modules",
]
