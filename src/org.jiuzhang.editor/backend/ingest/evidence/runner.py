"""原页证据复核编排：本地发现疑点 → 准备原页裁剪 → 独立 VLM 复核 → 落库回填。

原则（参考 mathbank/import_review.py）：证据是**诊断，不是入库门禁**。
- 题目先照常进池可审；后台线程复核完毕只回填 ``evidence_reviews`` 与 route 诊断；
- 无视觉模型/未配置账号/页图缺失/超时/超预算/取消一律优雅跳过并记 warning，不阻断批次；
- 上限：单题最多 ``MAX_PER_ITEM`` 项、单批 ``MAX_PER_BATCH`` 项、单批最多
  ``MAX_CALLS`` 次模型调用与 ``MAX_IMAGES`` 张图、总墙钟 ``BUDGET_SECONDS`` 秒；
- 模型只给证据与建议，**绝不自动覆盖题目正文**；老师采用/忽略走独立 decision 字段。
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import Any

from ...ai.platform import center as ai_center
from ...pending import service as pending_service
from ...pending.db import PendingNotFound, BATCH_ID_RE, PENDING_ID_RE
from . import crops as evidence_crops
from . import findings as evidence_findings
from . import reviewer as evidence_reviewer
from . import store as evidence_store

logger = logging.getLogger(__name__)

ENABLED_ENV = "JZO_EVIDENCE_REVIEW"
MAX_PER_ITEM = 5
MAX_PER_BATCH = 20
MAX_CALLS = 8
MAX_IMAGES = 16
BUDGET_SECONDS = 120.0
CALL_TIMEOUT = 90.0
MAX_OUTPUT_EXCERPT = 4000

_TOKENS: dict[str, "CancelToken"] = {}
_TOKENS_LOCK = threading.Lock()


class CancelToken:
    def __init__(self) -> None:
        self.cancelled = False
        self.reason = ""

    def cancel(self, reason: str = "cancelled") -> None:
        self.cancelled = True
        self.reason = reason or "cancelled"


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(str(os.environ.get(name) or "").strip())
    except (TypeError, ValueError):
        return default
    return min(max(value, low), high)


def _env_float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(str(os.environ.get(name) or "").strip())
    except (TypeError, ValueError):
        return default
    return min(max(value, low), high)


def enabled() -> bool:
    raw = str(os.environ.get(ENABLED_ENV, "1") or "1").strip().lower()
    return raw not in ("0", "false", "off", "no")


def _resolve_binding() -> Any | None:
    try:
        binding = ai_center.resolve_task("ocr")
    except Exception:  # noqa: BLE001 - 配置损坏按未配置处理
        return None
    return binding if getattr(binding, "is_configured", False) else None


def _token_for(batch_id: str) -> CancelToken:
    with _TOKENS_LOCK:
        token = _TOKENS.get(batch_id)
        if token is None:
            token = CancelToken()
            _TOKENS[batch_id] = token
        return token


def _release_token(batch_id: str, token: CancelToken) -> None:
    with _TOKENS_LOCK:
        if _TOKENS.get(batch_id) is token:
            _TOKENS.pop(batch_id, None)


def cancel_batch(batch_id: str) -> dict[str, Any]:
    """取消该批次在途复核；还未被消费的 pending 行一并标成 cancelled。"""
    target = str(batch_id or "").strip()
    active = False
    with _TOKENS_LOCK:
        token = _TOKENS.get(target)
        if token is not None:
            token.cancel("cancelled")
            active = True
    marked = 0
    try:
        rows = evidence_store.list_batch(target)
        for row in rows:
            if row.get("status") == "pending":
                evidence_store.update_finding(row["id"], status="cancelled",
                                              reason="任务已取消")
                marked += 1
    except Exception:  # noqa: BLE001
        logger.exception("取消原页复核时标记 pending 行失败：%s", target)
    return {"batch_id": target, "cancelled": bool(active or marked), "marked": marked}


def _write_route(batch_id: str, summary: dict[str, Any]) -> None:
    try:
        route = pending_service.read_batch_route(batch_id)
        route["evidence_review"] = summary
        pending_service.set_batch_route(batch_id, route)
    except Exception:  # noqa: BLE001 - 诊断写不进去只记日志，不拦复核
        logger.warning("原页复核诊断写进批次 route 失败：%s", batch_id, exc_info=True)


def _empty_summary(run_id: str = "", reason: str = "", status: str = "done") -> dict[str, Any]:
    return evidence_store.summarize_rows([], run_id=run_id, reason=reason, status=status)


def _skip_summary_without_model(batch_id: str, reason: str) -> dict[str, Any]:
    """未配置视觉模型：本地规则仍发现疑点，但只留跳过诊断，不写模型调用。"""
    data = pending_service.list_batch_questions(batch_id)
    items = data.get("items") or []
    route = pending_service.read_batch_route(batch_id)
    found = evidence_findings.detect_batch(items, route)
    if not found:
        return _empty_summary(reason="")
    picked = evidence_findings.select_findings(
        found, per_item=_env_int("JZO_EVIDENCE_MAX_PER_ITEM", MAX_PER_ITEM, 1, 20),
        total=_env_int("JZO_EVIDENCE_MAX_PER_BATCH", MAX_PER_BATCH, 1, 50))
    summary = evidence_store.summarize_rows(
        [{"status": "skipped"} for _ in picked], reason=reason, status="skipped")
    _write_route(batch_id, summary)
    logger.warning("原页证据复核跳过：%s（批次 %s，疑点 %d）", reason, batch_id, len(picked))
    return summary


def _crop_page_images(batch_id: str, items: list[dict[str, Any]],
                      page_images: list[dict[str, Any]], finding: dict[str, Any],
                      *, require_pending: bool) -> dict[str, Any]:
    pending_id = str(finding.get("pending_id") or "")
    if require_pending and not pending_id:
        return {"ok": False, "crops": [], "reason": "no_item_for_crop", "mode": "none"}
    page_no = int(finding.get("page_no") or 1)
    if pending_id:
        item = next((row for row in items if str(row.get("id") or "") == pending_id), None)
        if item is not None:
            try:
                page_no = int(item.get("page_no") or page_no)
            except (TypeError, ValueError):
                pass
    prepared = evidence_crops.prepare_crops(page_images, finding, pending_id=pending_id)
    if not prepared.get("ok") and page_no != int(finding.get("page_no") or 1):
        prepared = evidence_crops.prepare_crops(
            page_images, dict(finding, page_no=page_no), pending_id=pending_id)
    return prepared


def _route_page_images(data: dict[str, Any]) -> list[dict[str, Any]]:
    pages = data.get("page_images")
    return pages if isinstance(pages, list) else []


def _summary_reason(results: list[dict[str, Any]], *, binding_ok: bool,
                    cancelled: bool) -> tuple[str, str]:
    statuses = [row.get("status") for row in results]
    if cancelled or "cancelled" in statuses:
        return "cancelled", "原页证据复核已取消"
    if not binding_ok:
        return "skipped", "未配置视觉识别(OCR)模型，原页证据复核已跳过"
    if results and all(status in ("text_only", "skipped") for status in statuses):
        reasons: list[str] = []
        for row in results:
            text = str(row.get("reason") or "")
            if text and text not in reasons:
                reasons.append(text)
        if reasons and all("图像" in reason or "页图" in reason or "svg" in reason.lower()
                           for reason in reasons):
            return "skipped", "原页为文本/SVG 还原图或无可用页图，未做图像复核（仅留文字提示）"
        if any("预算" in reason or "上限" in reason for reason in reasons):
            return "skipped", "超过复核调用/预算上限，部分疑点已跳过"
        if reasons:
            return "skipped", reasons[0]
    return "done", ""


def _apply_result(row_id: str, finding: dict[str, Any], result: dict[str, Any],
                  crops: list[dict[str, Any]], model: str) -> dict[str, Any]:
    parsed = result.get("parsed") if isinstance(result, dict) else None
    if not result.get("ok") or not isinstance(parsed, dict):
        reason = str((result or {}).get("error") or "复核调用失败")
        return evidence_store.update_finding(
            row_id, status="skipped", reason=reason, crops=crops, model=model,
            meta={"raw": str((result or {}).get("raw") or "")[:1000]}) or {}
    verdict = str(parsed.get("verdict") or "uncertain")
    status = verdict if verdict in ("match", "mismatch", "uncertain") else "uncertain"
    return evidence_store.update_finding(
        row_id, status=status,
        suggestion=str(parsed.get("suggestion") or ""),
        evidence=str(parsed.get("evidence") or ""),
        reason=str(parsed.get("reason") or ""),
        crops=crops, model=model,
        meta={"observed": str(parsed.get("observed") or "")[:4000]}) or {}


def _row(finding: dict[str, Any], review_id: str, status: str, *,
         reason: str = "", crops: list[dict[str, Any]] | None = None,
         suggestion: str = "", evidence: str = "", model: str = "") -> dict[str, Any]:
    return {
        "id": review_id, "status": status, "reason": reason,
        "crops": list(crops or []), "suggestion": suggestion, "evidence": evidence,
        "model": model, "pending_id": str(finding.get("pending_id") or ""),
        "kind": str(finding.get("kind") or ""),
    }


async def _review_loop(selected: list[dict[str, Any]], ids: list[str], *,
                       items: list[dict[str, Any]], page_images: list[dict[str, Any]],
                       binding: Any, client: Any, token: CancelToken,
                       max_calls: int, max_images: int, budget: float,
                       call_timeout: float, require_pending: bool) -> list[dict[str, Any]]:
    started = time.monotonic()
    results: list[dict[str, Any]] = []
    calls = 0
    images_used = 0
    model_name = str(getattr(binding, "model", "") or "") if binding is not None else ""
    for finding, review_id in zip(selected, ids):
        if token.cancelled:
            results.append(evidence_store.update_finding(
                review_id, status="cancelled", reason="任务已取消") or
                _row(finding, review_id, "cancelled", reason="任务已取消"))
            continue
        elapsed = time.monotonic() - started
        if elapsed >= budget:
            results.append(evidence_store.update_finding(
                review_id, status="skipped", reason="超过复核总预算，已跳过") or
                _row(finding, review_id, "skipped", reason="超过复核总预算，已跳过"))
            continue
        if binding is None and client is None:
            why = "未配置视觉识别(OCR)模型，原页证据复核已跳过"
            results.append(evidence_store.update_finding(
                review_id, status="skipped", reason=why) or
                _row(finding, review_id, "skipped", reason=why))
            continue
        prepared = _crop_page_images("", items, page_images, finding,
                                     require_pending=require_pending)
        crops = list(prepared.get("crops") or []) if prepared.get("ok") else []
        if not prepared.get("ok"):
            status = "text_only" if prepared.get("mode") in ("svg", "none") and str(
                prepared.get("reason") or "") in ("svg_page", "no_bitmap_page", "no_page_image") else "skipped"
            why = ("原页为文本/SVG 还原图，不做图像复核，仅留文字/结构提示"
                   if status == "text_only" else
                   "没有可用的原页图像（%s），已跳过图像复核"
                   % (prepared.get("reason") or "未知原因"))
            results.append(evidence_store.update_finding(
                review_id, status=status, reason=why, crops=crops, model=model_name) or
                _row(finding, review_id, status, reason=why, crops=crops, model=model_name))
            continue
        image_urls = evidence_crops.data_urls(crops)
        if not image_urls:
            results.append(evidence_store.update_finding(
                review_id, status="skipped", reason="原页裁剪图读取失败，已跳过",
                crops=crops, model=model_name) or
                _row(finding, review_id, "skipped", reason="原页裁剪图读取失败，已跳过",
                     crops=crops, model=model_name))
            continue
        if binding is None and client is None:
            why = "未配置视觉识别(OCR)模型，原页证据复核已跳过"
            results.append(evidence_store.update_finding(
                review_id, status="skipped", reason=why, crops=crops) or
                _row(finding, review_id, "skipped", reason=why, crops=crops))
            continue
        if calls >= max_calls or images_used + len(image_urls) > max_images:
            why = "超过复核调用/图片上限，已跳过"
            results.append(evidence_store.update_finding(
                review_id, status="skipped", reason=why, crops=crops, model=model_name) or
                _row(finding, review_id, "skipped", reason=why, crops=crops, model=model_name))
            continue
        calls += 1
        images_used += len(image_urls)
        remaining = max(1.0, min(call_timeout, budget - elapsed))
        try:
            result = await asyncio.wait_for(
                evidence_reviewer.review_finding(
                    finding, image_urls, client=client, binding=binding,
                    timeout=max(1, int(call_timeout))),
                timeout=remaining)
        except asyncio.TimeoutError:
            result = {"ok": False, "parsed": None, "raw": "",
                      "error": "原页复核超时（%.0f 秒）" % remaining}
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "parsed": None, "raw": "",
                      "error": str(exc)[:200] or type(exc).__name__}
        updated = _apply_result(review_id, finding, result, crops, model_name)
        results.append(updated or _row(finding, review_id, "skipped",
                                       reason=str(result.get("error") or "复核失败"),
                                       crops=crops, model=model_name))
    return results


def _run_review(batch_id: str, items: list[dict[str, Any]], page_images: list[dict[str, Any]],
                route: dict[str, Any], selected: list[dict[str, Any]], *,
                binding: Any, client: Any, token: CancelToken, run_id: str,
                require_pending: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ids = evidence_store.insert_findings(batch_id, run_id, selected)
    try:
        results = asyncio.run(_review_loop(
            selected, ids, items=items, page_images=page_images, binding=binding,
            client=client, token=token,
            max_calls=_env_int("JZO_EVIDENCE_MAX_CALLS", MAX_CALLS, 0, 50),
            max_images=_env_int("JZO_EVIDENCE_MAX_IMAGES", MAX_IMAGES, 1, 100),
            budget=_env_float("JZO_EVIDENCE_BUDGET", BUDGET_SECONDS, 1.0, 600.0),
            call_timeout=_env_float("JZO_EVIDENCE_CALL_TIMEOUT", CALL_TIMEOUT, 1.0, 300.0),
            require_pending=require_pending))
    except Exception as exc:  # noqa: BLE001 - 复核内部失败按诊断处理，不炸后台
        logger.exception("原页证据复核循环异常：批次 %s", batch_id)
        for review_id in ids:
            evidence_store.update_finding(review_id, status="skipped",
                                          reason="复核内部异常：%s" % str(exc)[:160])
        results = evidence_store.list_batch(batch_id, run_id=run_id)
    status, reason = _summary_reason(results, binding_ok=(binding is not None or client is not None),
                                     cancelled=token.cancelled)
    summary = evidence_store.summary(batch_id, run_id=run_id, reason=reason)
    summary["status"] = status
    if status in ("skipped", "cancelled"):
        logger.warning("原页证据复核未全部完成（%s）：批次 %s，%s", status, batch_id, reason)
    return summary, results


def review_batch(batch_id: str, *, binding: Any = None, client: Any = None,
                 run_id: str = "", token: CancelToken | None = None,
                 reason: str = "") -> dict[str, Any]:
    """同步复核整批（API 后台线程/手动重跑/测试直调）；返回摘要与记录。"""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    data = pending_service.list_batch_questions(text)
    items = data.get("items") or []
    page_images = _route_page_images(data)
    route = pending_service.read_batch_route(text)
    found = evidence_findings.detect_batch(items, route)
    selected = evidence_findings.select_findings(
        found, per_item=_env_int("JZO_EVIDENCE_MAX_PER_ITEM", MAX_PER_ITEM, 1, 20),
        total=_env_int("JZO_EVIDENCE_MAX_PER_BATCH", MAX_PER_BATCH, 1, 50))
    evidence_store.clear_batch(text)
    run_id = run_id or evidence_store.new_run_id()
    token = token or _token_for(text)
    try:
        if not selected:
            summary = evidence_store.summarize_rows([], run_id=run_id, reason="未发现需复核疑点")
            summary["status"] = "done"
            _write_route(text, summary)
            return {"batch_id": text, "summary": summary, "items": []}
        if binding is None and client is None:
            binding = _resolve_binding()
        summary, rows = _run_review(
            text, items, page_images, route, selected, binding=binding, client=client,
            token=token, run_id=run_id, require_pending=False)
        if reason and not summary.get("reason"):
            summary["reason"] = reason
        _write_route(text, summary)
        return {"batch_id": text, "summary": summary, "items": rows}
    finally:
        if token is _TOKENS.get(text):
            _release_token(text, token)
            # 未在注册表里的 token 由调用方持有，不在此摘除


def review_item(pending_id: str, *, binding: Any = None, client: Any = None) -> dict[str, Any]:
    """手工改后重核：只重跑一道题的证据复核（不动其它题记录）。"""
    text = str(pending_id or "").strip()
    if not PENDING_ID_RE.match(text):
        raise PendingNotFound("中转站编号不合法")
    item = pending_service.get_pending(text)
    batch_id = str(item.get("batch_id") or "")
    data = pending_service.list_batch_questions(batch_id)
    items = data.get("items") or []
    page_images = _route_page_images(data)
    route = pending_service.read_batch_route(batch_id)
    document = item.get("question")
    found = evidence_findings.detect_document(
        document, pending_id=text, route=route,
        page_no=int(item.get("page_no") or 1))
    selected = evidence_findings.select_findings(
        found, per_item=_env_int("JZO_EVIDENCE_MAX_PER_ITEM", MAX_PER_ITEM, 1, 20),
        total=_env_int("JZO_EVIDENCE_MAX_PER_BATCH", MAX_PER_BATCH, 1, 50))
    evidence_store.clear_item(text)
    run_id = evidence_store.new_run_id()
    token = _token_for("item:" + text)
    try:
        if not selected:
            summary = evidence_store.summarize_rows([], run_id=run_id, reason="未发现需复核疑点")
            summary["status"] = "done"
            return {"pending_id": text, "batch_id": batch_id,
                    "summary": summary, "items": []}
        if binding is None and client is None:
            binding = _resolve_binding()
        summary, rows = _run_review(
            batch_id, items, page_images, route, selected, binding=binding,
            client=client, token=token, run_id=run_id, require_pending=True)
        all_rows = evidence_store.list_batch(batch_id)
        batch_summary = evidence_store.summarize_rows(
            all_rows, run_id="", reason=summary.get("reason") or "",
            status="done" if all(row.get("status") != "pending" for row in all_rows) else "running")
        _write_route(batch_id, batch_summary)
        return {"pending_id": text, "batch_id": batch_id,
                "summary": summary, "batch_summary": batch_summary, "items": rows}
    finally:
        _release_token("item:" + text, token)


def queue_batch(batch_id: str) -> bool:
    """录题主流程收口后的异步挂接：不阻塞、不抛异常、失败只记日志。

    只在配置了视觉模型时起后台线程；未配置时同步记一条 skipped 诊断（有疑点才写），
    让老师能在批次卡片 route 里看到「有 N 项疑点因未配视觉模型已跳过」。
    """
    if not enabled():
        return False
    target = str(batch_id or "").strip()
    if not target or not BATCH_ID_RE.match(target):
        return False
    binding = _resolve_binding()
    if binding is None:
        try:
            _skip_summary_without_model(
                target, "未配置视觉识别(OCR)模型，原页证据复核已跳过")
        except Exception:  # noqa: BLE001 - 排诊断失败不许影响录题
            logger.debug("原页复核自动跳过诊断未写入：%s", target, exc_info=True)
        return False

    def _thread_main() -> None:
        try:
            review_batch(target, binding=binding)
        except Exception:  # noqa: BLE001 - 后台复核失败只记日志，不拦录题
            logger.exception("原页证据复核后台线程失败：批次 %s", target)

    try:
        threading.Thread(target=_thread_main, name="jzo-evidence-review",
                         daemon=True).start()
        return True
    except Exception:  # noqa: BLE001
        logger.exception("原页证据复核线程起不来：批次 %s", target)
        return False


def batch_payload(batch_id: str) -> dict[str, Any]:
    """读接口：批次全部复核记录 + 摘要（不抛 HTTP 异常，由 API 层转）。"""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    pending_service.read_batch_route(text)
    data = pending_service.list_batch_questions(text)
    rows = evidence_store.list_batch(text)
    latest = max((row.get("run_id") or "" for row in rows), default="")
    current = [row for row in rows if not latest or (row.get("run_id") or "") == latest] or rows
    route = pending_service.read_batch_route(text)
    route_summary = route.get("evidence_review") if isinstance(
        route.get("evidence_review"), dict) else {}
    summary = evidence_store.summarize_rows(
        current, run_id=latest, reason=str(route_summary.get("reason") or ""),
        status=str(route_summary.get("status") or ""))
    return {"batch_id": text, "summary": summary, "items": rows,
            "route_summary": route_summary,
            "total_items": len(data.get("items") or [])}


def item_payload(pending_id: str) -> dict[str, Any]:
    text = str(pending_id or "").strip()
    if not PENDING_ID_RE.match(text):
        raise PendingNotFound("中转站编号不合法")
    item = pending_service.get_pending(text)
    rows = evidence_store.list_item(text)
    summary = evidence_store.summarize_rows(rows)
    return {"pending_id": text, "batch_id": str(item.get("batch_id") or ""),
            "summary": summary, "items": rows}
