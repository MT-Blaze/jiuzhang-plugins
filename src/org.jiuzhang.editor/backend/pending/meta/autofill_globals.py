'全局设置：只把学科/学段/教材版本记到工作区镜像，学科不再进批次公共元数据。'
from __future__ import annotations
from typing import Any
from . import workspace_globals


def apply_global_defaults(batch_id: Any, globals_hint: Any) -> dict[str, Any]:
    '记录全局设置镜像（批次/题目/试卷的学科统一从这里继承）；不写 batches.meta_json。'
    ident = str(batch_id or "").strip()
    if not ident:
        return {"applied": False, "reason": "no_batch"}
    report = workspace_globals.remember(globals_hint)
    return {
        "applied": bool(report.get("applied")),
        "reason": str(report.get("reason") or ""),
        "subject_id": report.get("subject_id"),
        "scope": "workspace",
    }


__all__ = ["apply_global_defaults"]
