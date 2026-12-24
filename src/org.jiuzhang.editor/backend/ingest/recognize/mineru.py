"""MinerU 云端识别：扫描卷整卷送，其余单题截图整批发送、逐题回填。

2026-12-01 起纯图 PDF 原卷优先整卷上传（条件与回退在 ``mineru_whole``）：
一个文件、一次申请、一个结果包，回整卷 Markdown 按题号回填。整卷条件不满足
才退回单题批送：一批 N 份单题截图一次申请上传地址，轮询按 data_id 认行，
题↔结果一一对应。整批等待上限沿用 15 分钟口径；到点已回的行照回填，未回的
行逐题显性失败账本，不整批作废。超过单批上限时由 ``mineru_batching`` 拆批
顺序发送，前一批回来才发下一批；进度逐题写回批次路由。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from . import mineru_batching
from ...ai.platform import center as ai_center
from ...ai.platform import usage as ai_usage
from . import mineru_badpages
from . import shared as recognize_shared

logger = logging.getLogger(__name__)

MINERU_WAIT_SECONDS = 900.0


async def run(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
              binding: ai_center.TaskBinding | None,
              route: dict[str, Any],
              on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """原卷 PDF 满足整卷条件就整卷送，否则整批发送单题截图；返回成功下标。

    切题前已发云的整卷（``whole_prefetch``）在这里取走并交给整卷结算复用：
    只发一次，取到了就不再重发；最终不走整卷的由调用方 ``discard`` 作废。
    """
    from . import mineru_whole, whole_prefetch

    prefetched = whole_prefetch.take(batch_id)
    if not indexes:
        if prefetched is not None:
            # 切题前已发云、本地却没落下可回填的占位：不落假题，如实记一条。
            def stage(event: dict[str, Any]) -> None:
                patch = mineru_whole.stage_snapshot(event or {})
                route["recognize_progress"] = patch["recognize_progress"]
                route["note"] = patch["note"]
                _progress(on_progress, route)

            await whole_prefetch.settle_empty(prefetched, route, stage)
        return {"ok": True, "attempted": 0, "filled": 0, "filled_indexes": [],
                "detail": "没有需要交给 MinerU 的题"}
    if binding is None:
        if prefetched is not None:
            prefetched.cancel()
        return {"ok": False, "attempted": 0, "filled": 0, "filled_indexes": [],
                "detail": "没有可用的 MinerU 账号"}

    handled = await mineru_whole.try_whole(batch_id, items, indexes, binding, route,
                                           on_progress, prefetched=prefetched)
    if handled is not None:
        return handled
    from ..service import build_documents

    fallback = str(route.pop("whole_fallback", "") or "")

    total = len(indexes)
    prepared: list[tuple[int, int, bytes]] = []
    for position, index in enumerate(indexes, start=1):
        data = recognize_shared.item_image_bytes(items[index])
        if not data:
            continue
        prepared.append((position, index, data))
    filled_indexes: list[int] = []
    failed_api = failed_parse = failed_backfill = skipped = 0
    problems: list[str] = []
    if prepared:
        rounds = mineru_batching.batch_count(len(prepared))
        note = ("已将 %d 题单题截图分 %d 批发送至 MinerU 云端解析..." % (len(prepared), rounds)
                if rounds > 1
                else "已将 %d 题单题截图整批发送至 MinerU 云端解析..." % len(prepared))
        logger.info(note)
        route["note"] = note
        route["recognize_progress"] = {"phase": "mineru", "done": 0,
                                       "total": len(prepared),
                                       "pipeline": "MinerU 逐题批送"}
        _progress(on_progress, route)

        def poll_progress(settled: int, count: int) -> None:
            route["note"] = "MinerU 云端整批解析中：已回 %d/%d 题" % (settled, count)
            route["recognize_progress"] = {"phase": "mineru", "done": settled,
                                           "total": count,
                                           "pipeline": "MinerU 逐题批送"}
            _progress(on_progress, route)

        def poll_batch(number: int, total_batches: int, _first: int, _last: int) -> None:
            route["note"] = "分批识别中（第 %d/%d 批）" % (number, total_batches)
            route["recognize_progress"] = {"phase": "mineru_batch", "done": number,
                                           "total": total_batches,
                                           "pipeline": "MinerU 逐题批送"}
            _progress(on_progress, route)

        mineru_started = time.monotonic()
        outcomes = await asyncio.to_thread(
            mineru_batching.extract_in_batches,
            [("第%d题.png" % position, data) for position, _index, data in prepared],
            binding.base_url,
            binding.api_key,
            model=binding.model or "mineru",
            wait=MINERU_WAIT_SECONDS,
            on_progress=poll_progress,
            on_batch=poll_batch,
        )
        done_count = sum(1 for outcome in outcomes if outcome and outcome.get("ok"))
        # MinerU 按页计额度，v4 接口不返回 token、更没有缓存统计：token 段如实写 —，
        # 不拿「估算值」冒充真实用量；耗时才是一次云端解析真正值钱的数字。
        ai_usage.record(
            "mineru", binding.model or "mineru", None,
            elapsed_ms=int((time.monotonic() - mineru_started) * 1000),
            max_tokens=None, finish_reason="",
            error="" if done_count else "整批没有一份解析成功",
            note="%d/%d 份回填成功" % (done_count, len(outcomes)),
        )
        outcome_by_index = {index: outcome
                            for (_position, index, _data), outcome in zip(prepared, outcomes)}
        for position, index in enumerate(indexes, start=1):
            item = items[index]
            base = item.get("question") if isinstance(item.get("question"), dict) else {}
            source = base.get("source") if isinstance(base.get("source"), dict) else {}
            question_no = str(source.get("question_no") or "?")
            try:
                page_no = int(item.get("page_no") or 0)
            except (TypeError, ValueError):
                page_no = 0
            head = "第%d题（P%d第%s题）" % (index + 1, page_no, question_no)
            outcome = outcome_by_index.get(index)
            if outcome is None:
                skipped += 1
                reason = "单题截图没取到，没发云端"
            elif not outcome.get("ok"):
                failed_api += 1
                reason = (str(outcome.get("detail") or "").strip()
                          or "接口没返回成功")
            elif mineru_badpages.bad_page_numbers(outcome.get("page_checks")):
                failed_parse += 1
                rejected = [row for row in ((outcome.get("page_checks") or {}).get("rejected") or [])
                            if isinstance(row, dict)]
                route.setdefault("mineru_pages_rejected", []).extend(rejected)
                pages = "、".join(str(row.get("page")) for row in rejected if isinstance(row, dict))
                reason = "MinerU 结果包第 %s 页版面校验未过，不采信" % (pages or "?")
            else:
                documents, _notes = build_documents(str(outcome.get("markdown") or ""))
                if not documents:
                    failed_parse += 1
                    reason = "返回内容解析不出题目"
                else:
                    document = recognize_shared.merge_local(documents[0], base)
                    if recognize_shared.save_back(item, document, batch_id,
                                                  "ingest.mineru"):
                        filled_indexes.append(index)
                        continue
                    failed_backfill += 1
                    reason = "回填失败"
            problems.append(head + "：" + reason)
            route["note"] = "第 %d/%d 题 MinerU 没回填（%s），继续下一题。" % (
                position, total, reason[:120])
            route["recognize_progress"] = {"phase": "mineru", "done": position,
                                           "total": total,
                                           "pipeline": "MinerU 逐题批送"}
            _progress(on_progress, route)
    filled = len(filled_indexes)
    if fallback:
        route["note"] = "%s（整卷一次送未走：%s）" % (route.get("note") or "", fallback)
    failed_total = failed_api + failed_parse + failed_backfill + skipped
    if failed_total:
        extra = ("、截图缺失 %d" % skipped) if skipped else ""
        reason = ("MinerU %d/%d 题没回填（接口失败 %d、返回无题 %d、回填失败 %d%s）"
                  % (failed_total, total, failed_api, failed_parse,
                     failed_backfill, extra))
        detail = "\n".join(problems)
        if len(detail) > 4000:
            detail = detail[:3998] + "\n等"
        _record_aggregate(route, reason, detail)
    return {
        "ok": filled > 0,
        "attempted": total,
        "filled": filled,
        "filled_indexes": filled_indexes,
        "detail": "" if filled == total else ("只有 %d/%d 道回来了" % (filled, total)),
    }


def _record_aggregate(route: dict[str, Any], reason: str, detail: str) -> None:
    """逐题失败聚合成一条批次级账：同 step 已存在则就地更新，不重复追加。"""
    failures = route.setdefault("failures", [])
    entry = {"file": "", "page_no": 0, "step": "识别·MinerU",
             "reason": reason[:400], "detail": detail[:4000],
             "retryable": True, "severity": "error"}
    for existing in failures:
        if existing.get("step") == "识别·MinerU":
            existing.update(entry)
            return
    failures.append(entry)


def _progress(callback: Callable[[dict[str, Any]], None] | None,
              route: dict[str, Any]) -> None:
    if callback is None:
        return
    try:
        callback(route)
    except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
        pass