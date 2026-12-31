'中转站（待审核池）Host API：给沙箱插件提供受控的批次暂存通道。'
from __future__ import annotations
from typing import Any
from fastapi import APIRouter, Body, Depends, HTTPException
from ..pending import service
from ..pending.dedupe import engine as dedupe
from ..pending.pool import service as pool
from ..ingest import adaptive as ingest_adaptive
from jzo_plugin_sdk import capabilities as services
from ..questions import store as questions
from ..pending.db import BATCH_ID_RE
from jzo_plugin_sdk.security import require_write_token
from jzo_plugin_sdk import BackendUnavailable, EntryRejected
from jzo_plugin_sdk.errors import BankError, BankNotFound
from .pending_approve_errors import approve_error
router = APIRouter(tags=["pending"])
@router.get("/api/pending/batches", summary="拉取所有批次（卡片视图）")
def pending_batches(light: int = 0, batch_id: str = "",
                    summary: int = 0) -> dict[str, Any]:
    '批次卡片：时间、编号、未审数 / 总题数；light=1 只回列表摘要，summary=1 只回批号与未审数，batch_id 只取单批完整卡片。'
    ids: list[str] | None = None
    target = str(batch_id or "").strip()
    if target:
        if not BATCH_ID_RE.match(target):
            raise HTTPException(status_code=400, detail="批次编号不合法")
        ids = [target]
    try:
        result = service.batch_list(light=bool(light), ids=ids,
                                    summary=bool(summary))
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(result, dict):
        result["light"] = bool(light)
        result["parse_workers"] = ingest_adaptive.WORKERS.status()
    return result
@router.get("/api/pending/progress", summary="批次解析进度（轻量卡片：轮询专用）")
def pending_progress(ids: str = "") -> dict[str, Any]:
    '只回进度轮询需要的字段；不带 ids 时只回活动批次 + 已完成批号清单。'
    wanted = [item.strip() for item in str(ids or "").split(",") if item.strip()]
    wanted = [item for item in wanted if BATCH_ID_RE.match(item)][:40]
    try:
        result = service.batch_progress(wanted)
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(result, dict):
        result["parse_workers"] = ingest_adaptive.WORKERS.status()
    return result
@router.post("/api/pending/workspace-globals", summary="记录工作区全局设置镜像（学科统一继承）",
             dependencies=[Depends(require_write_token)])
def pending_workspace_globals(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    from ..pending.meta import workspace_globals
    return workspace_globals.remember(payload)
@router.get(
    "/api/pending/batches/{batch_id}/questions",
    summary="按批次拉取待审题目",
)
def pending_batch_questions(batch_id: str) -> dict[str, Any]:
    """返回的每一条都带完整题目文档，审核界面拿到就能直接渲染。"""
    try:
        return service.list_batch_questions(batch_id)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.delete(
    "/api/pending/batches/{batch_id}",
    summary="彻底删除整批（待审题与原卷资产一并清理）",
    dependencies=[Depends(require_write_token)],
)
def pending_delete_batch(batch_id: str) -> dict[str, Any]:
    """只删中转站里这一批，主库一个字节都不碰。"""
    try:
        return service.delete_batch(batch_id)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.post(
    "/api/pending/batches/{batch_id}/pages",
    summary="保存原卷页图与题块坐标（老师拖框微调后回写）",
    dependencies=[Depends(require_write_token)],
)
def pending_set_pages(batch_id: str,
                      payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """只换这一批的页图清单（题块坐标随页图一起存），题目本身一个字节不动。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    pages = payload.get("page_images")
    if not isinstance(pages, list) or not pages:
        raise HTTPException(status_code=400, detail="缺少 page_images 数组")
    try:
        return service.set_batch_pages(batch_id, pages)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.get(
    "/api/pending/meta/history",
    summary="公共元数据的历史值",
)
def pending_meta_history() -> dict[str, Any]:
    """最近用过的地区 / 主体 / 考试类型 / 学科 / 明细学校，开新批次时自动带出。"""
    try:
        return service.meta_history()
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.patch(
    "/api/pending/batches/{batch_id}/meta",
    summary="改批次公共元数据，并立刻同步这一批所有题",
    dependencies=[Depends(require_write_token)],
)
def pending_set_meta(batch_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    '请求体形如 ``{"year": 2024, "region": "黑吉辽", "body": "三省六校",'
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        return service.set_batch_meta(batch_id, payload)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.post(
    "/api/pending/batches",
    status_code=201,
    summary="存为待审：单题或批量题进中转站",
    dependencies=[Depends(require_write_token)],
)
def pending_save_draft(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    '请求体形如 ``{"questions": [{"question": {...}, "assets": [...]}], "source_backup": "..."}``。'
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    items = payload.get("questions")
    if items is None and isinstance(payload.get("question"), dict):
        items = [{
            "question": payload.get("question"),
            "assets": payload.get("assets"),
        }]
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=400, detail="缺少 questions 数组")
    try:
        return service.save_draft(
            items,
            batch_id=payload.get("batch_id"),
            source_backup=payload.get("source_backup"),
            source_name=payload.get("source_name"),
            origin=str(payload.get("origin") or ""),
            position=payload.get("position"),
        )
    except questions.QuestionValidationError as exc:
        raise HTTPException(
            status_code=422, detail={"message": "题目不符合 Schema", "errors": exc.errors}
        ) from exc
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.get(
    "/api/pending/items/{pending_id}/duplicate",
    summary="入库前的后台查重：主库里的同题 / 高度相似题",
)
def pending_duplicate(pending_id: str) -> dict[str, Any]:
    '回一张可供老师裁决的报告，附带**两侧完整题目文档**（``incoming`` / ``existing``）。'
    try:
        plugin_id = services.active("bank.provider") or ""
        report = service.duplicate_report(pending_id, plugin_id)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    report["blocked"] = bool(report.get("hit")) and report["answer"]["same"] is False
    return report
@router.post(
    "/api/pending/items/{pending_id}/approve",
    summary="存入主库：中转站的题转成正式题入库",
    dependencies=[Depends(require_write_token)],
)
def pending_approve(pending_id: str, payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    '``p_`` 号段换成底座新签发的 ``q_``，配图搬进 ``uploads/``，池子里删干净。'
    body = payload if isinstance(payload, dict) else {}
    force = body.get("force") is True
    action = body.get("action")
    engine = body.get("engine") is True
    document = body.get("question") if isinstance(body.get("question"), dict) else None
    try:
        plugin_id = services.active("bank.provider") or ""
        return service.approve(pending_id, plugin_id, force=force,
                                    action=str(action or ""), engine=engine,
                                    document=document)
    except (EntryRejected, BackendUnavailable, service.PendingError, BankError,
            questions.QuestionValidationError) as exc:
        raise approve_error(exc) from exc
@router.post(
    "/api/pending/items/{pending_id}/delete",
    summary="彻底删除：从中转站删掉这一条",
    dependencies=[Depends(require_write_token)],
)
def pending_delete(pending_id: str) -> dict[str, Any]:
    """连同它在 ``pending_assets/`` 里的配图一起删；主库一个字节都不碰。"""
    try:
        return service.delete_pending(pending_id)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.get(
    "/api/pending/batches/{batch_id}/duplicates",
    summary="一键剔除前的清单：批内重复 + 与主库重复",
)
def pending_batch_duplicates(batch_id: str) -> dict[str, Any]:
    '只读清单（dry-run）：``groups`` 里每组带 ``reason``（``batch`` / ``bank``）。'
    text_batch = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text_batch):
        raise HTTPException(
            status_code=404,
            detail={"code": "batch_purge_batch_not_found", "message": "批次编号不合法",
                    "retryable": False},
        )
    try:
        plugin_id = services.active("bank.provider") or ""
        return dedupe.batch_duplicate_groups(text_batch, plugin_id)
    except service.PendingNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "batch_purge_batch_not_found", "message": str(exc),
                    "retryable": False},
        ) from exc
    except BankNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "batch_purge_bank_not_found", "message": str(exc),
                    "retryable": False},
        ) from exc
    except BankError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "batch_purge_bank_unavailable", "message": str(exc),
                    "retryable": True},
        ) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.post(
    "/api/pending/batches/{batch_id}/purge-duplicates",
    summary="一键剔除本批次重复题（按勾选集逐条判重）",
    dependencies=[Depends(require_write_token)],
)
def pending_purge_duplicates(batch_id: str,
                             payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    '请求体 ``{"drop_ids": ["p_..."], "expected_drop_ids": ["p_..."], "allow_empty": false}``。'
    body = payload if isinstance(payload, dict) else {}
    try:
        plugin_id = services.active("bank.provider") or ""
        return service.purge_batch_duplicates(
            batch_id, plugin_id,
            body.get("drop_ids"), body.get("expected_drop_ids"),
            allow_empty=body.get("allow_empty") is True,
        )
    except service.BatchPurgeError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"code": exc.code, "message": str(exc), "retryable": exc.retryable},
        ) from exc
    except BankNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BankError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.get(
    "/api/pending/pool",
    summary="重题池列表：一条一题，按像的程度降序",
)
def pending_pool_list(tier: str = "", limit: int = 0, offset: int = 0) -> dict[str, Any]:
    '只装「与主库有原题」的那一类候选。'
    if limit < 0 or offset < 0:
        raise HTTPException(
            status_code=400,
            detail={"code": "pool_page_invalid", "message": "limit/offset 不能为负",
                    "retryable": False},
        )
    try:
        return pool.list_pool(tier=tier or None, limit=limit, offset=offset)
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.get(
    "/api/pending/pool/{pool_id}",
    summary="重题池单条：左右两侧完整文档＋置信度明细＋被锁动作",
)
def pending_pool_item(pool_id: str, tier: str = "") -> dict[str, Any]:
    '``incoming`` / ``existing`` 两份都是标准题目文档，供画布做**纯渲染**对比。'
    try:
        return pool.get_entry(pool_id, tier=tier or None)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BankNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BankError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.post(
    "/api/pending/pool/{pool_id}/doc",
    summary="源码回写：把新题源码区的编辑静默存回池内文档",
    dependencies=[Depends(require_write_token)],
)
def pending_pool_update_doc(
    pool_id: str, payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    '请求体 ``{"patch": {"type"?: ..., "stem"?: ..., "options"?: ..., ...}}``。'
    body = payload if isinstance(payload, dict) else {}
    try:
        return pool.update_document(pool_id, body.get("patch"))
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.post(
    "/api/pending/pool/{pool_id}/act",
    summary="重题池四个动作：合并元数据 / 新增解析 / 不重复 / 删除",
    dependencies=[Depends(require_write_token)],
)
def pending_pool_act(pool_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    '请求体 ``{"action": "merge_metadata" | "add_solution" | "keep_separate" | "delete"}``。'
    body = payload if isinstance(payload, dict) else {}
    try:
        return pool.act(pool_id, body.get("action"),
                                resolutions=body.get("resolutions"))
    except pool.PoolActionRefused as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": str(exc), "action": exc.action, **exc.detail},
        ) from exc
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except questions.QuestionValidationError as exc:
        raise HTTPException(
            status_code=422, detail={"message": "题目不符合 Schema", "errors": exc.errors}
        ) from exc
    except BankNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BankError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.post(
    "/api/pending/batches/{batch_id}/approve-all",
    summary="整批存入主库：后台线程逐题入库，立刻返回进度快照",
    dependencies=[Depends(require_write_token)],
)
def pending_approve_all(batch_id: str, payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    '一次调用把整批待审题交给后端后台线程顺序存入主库。'
    try:
        provider_id = services.active("bank.provider") or ""
        if not BATCH_ID_RE.match(str(batch_id or "")):
            raise service.PendingError("批次编号不合法")
        return service.start_approve_all(batch_id, provider_id)
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
@router.get(
    "/api/pending/batches/{batch_id}/approve-all/status",
    summary="查询整批后台存入主库的进度与结果",
)
def pending_approve_all_status(batch_id: str) -> dict[str, Any]:
    try:
        return service.approve_job_status(batch_id)
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
