"""旧 ``/api/bank/*`` 与 ``/api/basket`` 的兼容路由：路径、形状与鉴权保持原样。

这些路径过去住在底座 ``app/api/bank.py``；现在整块搬到引擎插件，宿主只负责
装载路由与写令牌。题目读写仍走插件自己的 v2 库；provider 选择落到宿主的
通用能力偏好（``bank.provider``），题篮与教材偏好落在工作区 TOML。
"""

from __future__ import annotations

import base64
import binascii
import re
import sqlite3
from typing import Any, Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response

from jzo_plugin_sdk import capabilities, require_write_token
from jzo_plugin_sdk import transfer
from jzo_plugin_sdk.errors import (
    BankConflict,
    BankError,
    BankImportError,
    BankNotFound,
)
from jzo_plugin_sdk.questions import QuestionValidationError

from .bank_engine import compat_api, compat_catalog, compat_query, compat_state

router = APIRouter(tags=["bank"])

PROVIDER_CAPABILITY = "bank.provider"
PLUGIN_ID = "org.jiuzhang.bank-engine"
_QUESTION_ID_RE = re.compile(r"^q_[A-Za-z0-9_-]{1,78}$")
MAX_PAGE_SIZE = compat_query.MAX_PAGE_SIZE
SHARED_METHODS = ("bank.get", "bank.update")
PER_TAB_METHODS = ("bank.list", "bank.stats")


def _provider_id() -> str:
    return capabilities.active(PROVIDER_CAPABILITY) or PLUGIN_ID


def _provider_info() -> dict[str, Any]:
    info = capabilities.resolve(PROVIDER_CAPABILITY)
    info.setdefault("plugin_id", PLUGIN_ID)
    info.update({
        "shared_methods": list(SHARED_METHODS),
        "per_tab_methods": list(PER_TAB_METHODS),
        "migrated_from": "",
    })
    return info


def _require_active(plugin_id: str) -> str:
    active = _provider_id()
    if plugin_id != active:
        raise BankNotFound(f"题库 {plugin_id} 不是当前活跃题库")
    return active


def _guard(call: Callable[[], Any], *, invalid: str = "题目不符合 Schema",
           conflict: int = 409) -> Any:
    """领域异常 → HTTP：503 不可用、422 契约、409 冲突、404 找不到、400 其它。"""
    try:
        return call()
    except QuestionValidationError as exc:
        raise HTTPException(
            status_code=422, detail={"message": invalid, "errors": exc.errors}
        ) from exc
    except BankImportError as exc:
        summary = "；".join(
            f"第 {item['index']} 题" + (f"（{item['id']}）" if item.get("id") else "")
            + "：" + "；".join(item["errors"][:2])
            for item in exc.errors[:4]
        )
        raise HTTPException(
            status_code=422,
            detail={
                "message": f"{len(exc.errors)} 道题不符合 Schema，导入已整体回滚：{summary}",
                "errors": exc.errors,
            },
        ) from exc
    except BankConflict as exc:
        raise HTTPException(status_code=conflict, detail=str(exc)) from exc
    except BankNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BankError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.Error as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "backend_unavailable", "message": f"题库引擎不可用：{exc}"},
        ) from exc


@router.get("/api/bank/textbooks", summary="当前题库的教材版本清单（多版本大纲地基）")
def bank_textbooks() -> dict[str, Any]:
    plugin_id = _provider_id()
    items = _guard(lambda: compat_api.textbooks())
    return {
        "plugin_id": plugin_id,
        "items": items,
        "active_textbook_id": compat_state.active_textbook_id(items),
    }


@router.get("/api/bank/paper/catalog", summary="组卷筛选级联目录：教材册次/章节/知识点/题型/难度/年级/模块")
def bank_paper_catalog() -> dict[str, Any]:
    return compat_catalog.paper_catalog()


@router.get("/api/bank/provider", summary="当前活跃的题库 provider（宿主与控制台都读它）")
def bank_provider_current() -> dict[str, Any]:
    return _provider_info()


@router.get("/api/bank/dashboard/stats", summary="数据看板：四个数与最近录入（活跃题库，只读）")
def bank_dashboard_stats() -> dict[str, Any]:
    return {"plugin_id": _provider_id(), **_guard(lambda: compat_api.dashboard_stats())}


@router.get(
    "/api/bank/dashboard/heatmap",
    summary="数据看板：过去 365 天按日入库热力图（活跃题库，只读）",
)
def bank_dashboard_heatmap(days: int = Query(365, ge=1, le=3650)) -> list[dict[str, Any]]:
    return _guard(lambda: compat_api.daily_counts(days))


@router.get("/api/bank/dedupe/groups", summary="全库查重合并：按四要素指纹分组的重复题（只读）")
def bank_dedupe_groups() -> dict[str, Any]:
    return _guard(lambda: compat_api.duplicate_groups())


@router.post(
    "/api/bank/dedupe/merge",
    summary="合并重复题：保留主项，副本的解析/来源/分类/扩展并入后删除副本",
    dependencies=[Depends(require_write_token)],
)
def bank_dedupe_merge(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    primary_id = payload.get("primary_id")
    copy_ids = payload.get("copy_ids")
    return _guard(lambda: compat_api.merge_questions(primary_id, copy_ids))


@router.get("/api/bank/plugins/{plugin_id}/stats", summary="题库统计（年级/难度/题型/章节）")
def bank_stats(plugin_id: str) -> dict[str, Any]:
    def load() -> dict[str, Any]:
        data = compat_api.stats()
        data["meta"] = compat_api.metadata()
        return data

    _require_active(plugin_id)
    return _guard(load)


@router.get(
    "/api/bank/plugins/{plugin_id}/questions",
    summary="按年级/难度/题型/模块/考点/关键词分页取题",
)
def bank_questions(
    plugin_id: str,
    grade: str = Query("", max_length=32),
    difficulty: str = Query("", max_length=32),
    type: str = Query("", max_length=32),
    # 模块（id 或 name/code）筛选在 compat_query 单表/EXISTS 里做。
    module: str = Query("", max_length=64),
    module_id: int | None = Query(default=None, ge=1),
    chapter: str = Query("", max_length=64),
    textbook: str = Query("", max_length=64),
    topic: str = Query("", max_length=64),
    rules: str = Query("", max_length=4000),
    q: str = Query("", max_length=100),
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
) -> dict[str, Any]:
    _require_active(plugin_id)
    try:
        compat_query.parse_rules(rules)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    items, total = _guard(lambda: compat_api.list_questions(
        grade=grade,
        difficulty=difficulty,
        question_type=type,
        module=module,
        module_id=module_id,
        chapter=chapter,
        textbook=textbook,
        topic=topic,
        search=q,
        rules=rules,
        page=page,
        page_size=page_size,
    ))
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }


@router.patch(
    "/api/bank/plugins/{plugin_id}/questions/{question_id}",
    summary="按题回写可审字段并清除审核标记（人工审核页专用）",
    dependencies=[Depends(require_write_token)],
)
def bank_update_question(
    plugin_id: str, question_id: str, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    _require_active(plugin_id)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    patch = payload.get("question")
    if not isinstance(patch, dict):
        raise HTTPException(status_code=400, detail="缺少 question 对象")
    return _guard(
        lambda: compat_api.update_question(
            question_id, patch, sources=payload.get("sources")
        ),
        invalid="修改后的题目不符合 Schema",
    )


@router.get("/api/bank/plugins/{plugin_id}/questions/{question_id}", summary="单题详情")
def bank_question(plugin_id: str, question_id: str) -> dict[str, Any]:
    _require_active(plugin_id)
    return _guard(lambda: compat_api.get_question(question_id))


@router.get("/api/bank/export", summary="导出当前工作区题库为标准 .json（可再导入回来）")
def bank_export() -> Response:
    plugin_id = _provider_id()
    documents = _guard(lambda: compat_api.export_documents())
    stamp = compat_state.now_iso()
    bundle = transfer.build_bundle(plugin_id, documents, stamp)
    filename = f"jiuzhang-bank-{plugin_id}-{stamp[:10].replace('-', '')}.json"
    return JSONResponse(
        content=bundle,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/api/bank/import",
    summary="批量导入 .json / .zip 题目包（宿主校验后批量写入）",
    dependencies=[Depends(require_write_token)],
)
def bank_import(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    filename = str(payload.get("filename") or "").strip()[:160]
    content = payload.get("content_base64")
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(status_code=400, detail="缺少 content_base64")
    mode = str(payload.get("mode") or "upsert")
    if mode not in ("upsert", "skip"):
        raise HTTPException(status_code=400, detail="mode 只能是 upsert 或 skip")
    try:
        raw = base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="题目包不是合法的 base64") from exc
    try:
        documents = transfer.parse_bundle(raw, filename)
    except transfer.TransferError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    plugin_id = _provider_id()
    report = _guard(lambda: compat_api.import_questions(documents, mode=mode))
    return {"plugin_id": plugin_id, **report}


# ---- 题篮：宿主托管的跨插件选题集合 ----

@router.get("/api/basket", summary="读题篮；expand=true 时附带题目全文")
def read_basket(expand: bool = Query(False)) -> dict[str, Any]:
    items = compat_state.list_items()
    if not expand:
        return {"items": items, "total": len(items)}
    grouped: dict[str, list[str]] = {}
    for item in items:
        grouped.setdefault(item["plugin_id"], []).append(item["question_id"])
    documents: dict[str, dict[str, Any]] = {}
    for plugin_id, ids in grouped.items():
        try:
            for document in compat_api.get_many(ids):
                documents[document["id"]] = document
        except BankError:
            continue
    enriched = [
        {**item, "question": documents[item["question_id"]]}
        for item in items if item["question_id"] in documents
    ]
    return {
        "items": enriched,
        "total": len(enriched),
        "missing": len(items) - len(enriched),
    }


@router.post(
    "/api/basket",
    summary="加入题篮（重复加入幂等）；题目必须真实存在于当前活跃题库",
    dependencies=[Depends(require_write_token)],
)
def add_basket_item(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    question_id = str(payload.get("question_id") or "").strip()
    if not _QUESTION_ID_RE.fullmatch(question_id):
        raise HTTPException(status_code=400, detail="题目 id 不合法")
    plugin_id = str(payload.get("plugin_id") or "unknown").strip()[:80] or "unknown"
    try:
        _guard(lambda: compat_api.get_question(question_id))
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="题目不存在，不能加入题篮") from exc
        raise
    try:
        items = compat_state.add(question_id, plugin_id)
    except compat_state.BasketError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"items": items, "total": len(items)}


@router.delete(
    "/api/basket/{question_id}",
    summary="从题篮移除一题",
    dependencies=[Depends(require_write_token)],
)
def delete_basket_item(question_id: str) -> dict[str, Any]:
    try:
        items = compat_state.remove(question_id)
    except compat_state.BasketError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"items": items, "total": len(items)}


@router.delete(
    "/api/basket",
    summary="清空题篮",
    dependencies=[Depends(require_write_token)],
)
def clear_basket() -> dict[str, Any]:
    return {"items": compat_state.clear(), "total": 0}
