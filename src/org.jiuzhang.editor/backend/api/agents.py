'Agent 接口：确定性 LaTeX 规则清洗（不调模型）。'
from __future__ import annotations
from typing import Any
from fastapi import APIRouter, Body
from pydantic import BaseModel, Field
from jzo_plugin_sdk.content import question_parser
router = APIRouter(prefix="/api/agent", tags=["agents"])
class CleanLatexRequest(BaseModel):
    text: str = Field(..., max_length=20000, description="待清洗的脏文本（题干/解析/选项任一）")
    task_id: str = Field("", description="任务唯一标识")
    mode: str = Field(
        "contract",
        max_length=20,
        description="清洗口径：contract=契约正文（默认，与 #21 逐字一致）；"
                    "exam_source=录题画布的 exam-zh 源码（只归一写法，不碰环境骨架）",
    )
@router.post("/clean_latex", summary="脏 LaTeX 规则清洗（不调模型）")
async def agent_clean_latex(body: CleanLatexRequest = Body(...)) -> dict[str, Any]:
    '把老师粘来的脏文本收敛成契约口径，供录题端一键回填。'
    data = (question_parser.clean_exam_source(body.text)
            if body.mode == "exam_source"
            else question_parser.clean_dirty_latex(body.text))
    return {
        "type": "complete",
        "data": data,
        "task_id": body.task_id or "unknown",
        "mock": False,
    }
