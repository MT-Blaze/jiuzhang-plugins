"""Agent 接口：确定性 LaTeX 规则清洗（不调模型）。

常驻对话/拆题/审题智能体已于 2026-11-05 下架；AI 副驾改写 ``/refine``
已随 2026-12-15 代码精简退役，AI 副驾现走 ``ai.recognize``。
``/clean_latex`` 不经过模型，是底座与录题端共用的同一份清洗规则。
"""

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
    """把老师粘来的脏文本收敛成契约口径，供录题端一键回填。

    这里不碰模型也不碰题库：同一段输入永远得到同一段输出，
    清洗规则只有 ``app/core/content/question_parser`` 一处实现。

    ``mode`` 选口径（军令 #32 · 1.6）：``contract`` 是默认、与 #21 逐字一致；
    ``exam_source`` 给录题画布的 exam-zh 源码用——同一个写法字典，但不拆环境骨架。
    插件侧由此不必再自带第二份规则表。
    """
    data = (question_parser.clean_exam_source(body.text)
            if body.mode == "exam_source"
            else question_parser.clean_dirty_latex(body.text))
    return {
        "type": "complete",
        "data": data,
        "task_id": body.task_id or "unknown",
        "mock": False,
    }
