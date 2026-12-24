"""原页证据复核 API：按批次/按题读取、重跑、取消、清除、建议处置位。

读接口开放（与批次/题目读同口径）；写接口一律带一次性写令牌。
证据只存在于中转站自己的 ``evidence_reviews`` 表，不写回题目正文，也不改
Question 契约；本批只提供后端读/重跑能力，前端展示与「采用建议」下一批接。
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ..ingest.evidence import runner, store
from ..pending import service
from ..pending.db import BATCH_ID_RE, PENDING_ID_RE, PendingNotFound
from jzo_plugin_sdk.security import require_write_token

router = APIRouter(tags=["evidence"])


def _pending_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PendingNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, service.PendingError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc) or "原页证据复核失败")


@router.get(
    "/api/pending/batches/{batch_id}/evidence",
    summary="按批次读取原页证据复核结果与摘要",
)
def evidence_batch(batch_id: str) -> dict[str, Any]:
    try:
        return runner.batch_payload(batch_id)
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc


@router.get(
    "/api/pending/items/{pending_id}/evidence",
    summary="按待审题读取原页证据复核结果",
)
def evidence_item(pending_id: str) -> dict[str, Any]:
    try:
        return runner.item_payload(pending_id)
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc


@router.post(
    "/api/pending/batches/{batch_id}/evidence/rerun",
    summary="手动重跑整批原页证据复核（重新生成证据）",
    dependencies=[Depends(require_write_token)],
)
async def evidence_batch_rerun(batch_id: str) -> dict[str, Any]:
    if not BATCH_ID_RE.match(str(batch_id or "")):
        raise HTTPException(status_code=404, detail="批次编号不合法")
    try:
        return await asyncio.to_thread(runner.review_batch, batch_id)
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc


@router.post(
    "/api/pending/items/{pending_id}/evidence/rerun",
    summary="手工修改后重核单题原页证据",
    dependencies=[Depends(require_write_token)],
)
async def evidence_item_rerun(pending_id: str) -> dict[str, Any]:
    if not PENDING_ID_RE.match(str(pending_id or "")):
        raise HTTPException(status_code=404, detail="中转站编号不合法")
    try:
        return await asyncio.to_thread(runner.review_item, pending_id)
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc


@router.post(
    "/api/pending/batches/{batch_id}/evidence/cancel",
    summary="取消批次在途的原页证据复核任务",
    dependencies=[Depends(require_write_token)],
)
def evidence_batch_cancel(batch_id: str) -> dict[str, Any]:
    if not BATCH_ID_RE.match(str(batch_id or "")):
        raise HTTPException(status_code=404, detail="批次编号不合法")
    try:
        return runner.cancel_batch(batch_id)
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc


@router.delete(
    "/api/pending/batches/{batch_id}/evidence",
    summary="清除整批原页证据复核结果",
    dependencies=[Depends(require_write_token)],
)
def evidence_batch_clear(batch_id: str) -> dict[str, Any]:
    if not BATCH_ID_RE.match(str(batch_id or "")):
        raise HTTPException(status_code=404, detail="批次编号不合法")
    try:
        return {"batch_id": batch_id, **store.clear_batch(batch_id)}
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc


@router.delete(
    "/api/pending/items/{pending_id}/evidence",
    summary="清除单题原页证据复核结果",
    dependencies=[Depends(require_write_token)],
)
def evidence_item_clear(pending_id: str) -> dict[str, Any]:
    if not PENDING_ID_RE.match(str(pending_id or "")):
        raise HTTPException(status_code=404, detail="中转站编号不合法")
    try:
        return {"pending_id": pending_id, **store.clear_item(pending_id)}
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc


@router.post(
    "/api/pending/evidence/{review_id}/decision",
    summary="记录老师对复核建议的处置（采用/忽略/复位；本批不写回题目）",
    dependencies=[Depends(require_write_token)],
)
def evidence_decision(review_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    body = payload if isinstance(payload, dict) else {}
    try:
        return {"review": store.set_decision(review_id, body.get("decision"))}
    except Exception as exc:  # noqa: BLE001
        raise _pending_error(exc) from exc
