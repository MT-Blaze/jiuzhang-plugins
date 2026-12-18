"""全域数据字典 Host API：学校与参考地区频次。

插件跑在沙箱里，摸不到 ``pending.db``（AGENTS §2）；字典表的读写全部收在
底座：读开放、写带一次性令牌。学校简称冲突按主公裁定的原话回 409，
AI 补全只给建议，老师确认后才建档。地区频次只影响候选排序，不认识就静默忽略。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response

from ..pending.meta import dictionary, region_stats
from ..pending import service
from ..ai.platform import usage as ai_usage
from jzo_plugin_sdk.security import require_write_token

router = APIRouter(tags=["meta"])


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, dictionary.SchoolShortNameConflict):
        return HTTPException(
            status_code=409,
            detail={
                "code": "short_name_conflict",
                "message": str(exc),
                "short_name": exc.short_name,
                "existing_full_name": exc.existing_full_name,
            },
        )
    if isinstance(exc, service.PendingError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/api/meta/schools", summary="查学校字典（全称/简称模糊匹配）")
def meta_schools(q: str = "", limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    try:
        return dictionary.list_schools(q, limit)
    except (dictionary.MetaDictError, service.PendingError) as exc:
        raise _error(exc) from exc


@router.post(
    "/api/meta/schools",
    summary="新建学校（简称唯一；冲突时按裁定原话拦截）",
    dependencies=[Depends(require_write_token)],
)
def meta_schools_create(
    response: Response,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        result = dictionary.create_school(
            payload.get("full_name"), payload.get("short_name"), payload.get("region"))
    except dictionary.SchoolShortNameConflict as exc:
        raise _error(exc) from exc
    except (dictionary.MetaDictError, service.PendingError) as exc:
        raise _error(exc) from exc
    response.status_code = 201 if result.get("created") else 200
    # 字典写入的审计行随响应回传：宿主 replyHost 收到 ai_log 就落【运行日志】，
    # 老师与排障的人都能看到「谁改了什么」——这是本插件唯一能写运行日志的回执口。
    audit = [str(line) for line in (result.pop("audit", None) or []) if str(line)]
    if audit:
        result["ai_log"] = audit
    return result


@router.post(
    "/api/meta/schools/update",
    summary="修改学校（按学校编号改全称/简称/地区；ID 不变）",
    dependencies=[Depends(require_write_token)],
)
def meta_schools_update(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        result = dictionary.update_school(
            payload.get("id") or payload.get("school_id"),
            payload.get("full_name"), payload.get("short_name"), payload.get("region"))
    except dictionary.SchoolShortNameConflict as exc:
        raise _error(exc) from exc
    except (dictionary.MetaDictError, service.PendingError) as exc:
        raise _error(exc) from exc
    audit = [str(line) for line in (result.pop("audit", None) or []) if str(line)]
    if audit:
        result["ai_log"] = audit
    return result


@router.post(
    "/api/meta/schools/pick",
    summary="记一次学校使用频次（只影响候选排序，不建档、不改学校行）",
    dependencies=[Depends(require_write_token)],
)
def meta_school_pick(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """老师选中一所学校时记一笔：pick_count + 1、last_used_at 更新。

    编号不合法 / 字典里没有这所学校 / 频次表暂时写不进去，一律回 200 +
    recorded=false，由后端记日志——频次失败绝不能变成老师选不中学校的理由。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    return dictionary.record_pick(payload.get("code"))


@router.get(
    "/api/meta/regions/picks",
    summary="参考地区使用频次（稀疏表，只影响候选排序）",
)
def meta_region_picks() -> dict[str, Any]:
    """一次回全部记录过的地区频次：只读、不做命中过滤。

    区划有 3214 条，但老师真正选过的只会是几十个，回稀疏表就够；
    键一律是字符串，前端按 item.id 直接取。
    """
    picks = region_stats.pick_counts()
    return {"picks": {str(ident): int(count) for ident, count in picks.items()}}


@router.post(
    "/api/meta/regions/pick",
    summary="记一次参考地区使用频次（只影响候选排序，不改区划字典）",
    dependencies=[Depends(require_write_token)],
)
def meta_region_pick(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """老师选中一个地区时记一笔：pick_count + 1、last_used_at 更新。

    编号不合法 / 字典里没有这个区划 / 频次表暂时写不进去，一律回 200 +
    recorded=false，由后端记日志——频次失败绝不能变成老师选不中地区的理由。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    return region_stats.record_pick(payload.get("region_id"))


@router.post(
    "/api/meta/schools/suggest",
    summary="AI 补全学校全称（只给建议，不落库）",
    dependencies=[Depends(require_write_token)],
)
async def meta_schools_suggest(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    if not str(payload.get("short_name") or "").strip():
        raise HTTPException(status_code=400, detail="先填一个简称或别名，才能让 AI 补全")
    # AI 用量随响应/报错一并交回宿主：成功走 ai_log，失败挂在 detail 里，都不吞。
    with ai_usage.collect() as ai_log:
        try:
            result = await dictionary.suggest_school_full_name(
                payload.get("short_name"), payload.get("region")
            )
        except dictionary.MetaDictError as exc:
            raise HTTPException(
                status_code=502,
                detail={"code": "ai_call_failed", "message": str(exc),
                        "ai_log": list(ai_log)},
            ) from exc
        except service.PendingError as exc:
            raise _error(exc) from exc
    return {**result, "ai_log": list(ai_log)} if ai_log else result

