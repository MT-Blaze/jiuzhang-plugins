"""大模型识别：题干优先取整卷文本，缺块才拿单题截图送视觉模型。

回填的真相是云端整卷返回的题目清单，本地裁图只是往上挂对照图：

- 批次 route 上暂存着整卷原文（``whole_text.stash``）时，按题号取块、由整卷块出题干，
  一个字都不再看裁图——裁图边界把（2）问切进下一题时，题干照样完整；
- 整卷文本缺这一题号时才退回单题截图识别，并在 route 上记一条来源标记说明用了兜底；
- 题号对不上就是没有：绝不把相邻题的块硬配给这一题。

出网前必须先有「视觉识别(OCR)」任务指派，缺密钥时如实失败、不编题。
"""

from __future__ import annotations

import asyncio
from typing import Any

from ...ai.platform import center as ai_center
from ...ai.recognition import recognize as ai_recognize
from . import shared as recognize_shared
from . import whole_text

OCR_CONCURRENCY = 5
ORIGIN_WHOLE = "ingest.whole_text"
ORIGIN_CROP = "ingest.ai_fill"


def _spot_of(item: dict[str, Any], index: int) -> str:
    """这一道题在日志里的定位：「第 5 题」；题号缺失就退到本批里的次序。"""
    document = item.get("question") if isinstance(item.get("question"), dict) else {}
    number = str((document.get("source") or {}).get("question_no") or "").strip()
    return "第 %s 题" % (number or (index + 1))


def question_number(item: dict[str, Any]) -> int:
    """本地题号 → 整数；没有题号回 0（整卷块只按题号配，无号题走裁图兜底）。"""
    document = item.get("question") if isinstance(item.get("question"), dict) else {}
    return whole_text.number_of((document.get("source") or {}).get("question_no"))


def scope_indexes(items: list[dict[str, Any]], scope: str,
                  report: dict[str, Any] | None = None) -> list[int]:
    """本次要交给模型的下标：all 指整批，bad 只指本地体检出的坏题。"""
    if scope == "all":
        return list(range(len(items)))
    bad = (report or {}).get("bad_indexes") or []
    return [int(index) for index in bad if isinstance(index, int) and 0 <= index < len(items)]


def _route_of(batch_id: str, route: Any) -> dict[str, Any]:
    """本次用的 route：调用方给的优先；没给就按批次读一次（读不到当没有暂存）。"""
    if isinstance(route, dict):
        return route
    from ...pending import service

    try:
        stored = service.read_batch_route(batch_id)
    except Exception:  # noqa: BLE001 - 批次刚被删/库读不通都只当没有整卷暂存
        return {}
    return stored if isinstance(stored, dict) else {}


def _save_route(batch_id: str, route: dict[str, Any]) -> None:
    """自己读出来的 route 自己写回（失败/进度按既有 save_route 口径合并）。"""
    from ...pending import service
    from .. import route as ingest_route

    try:
        ingest_route.save_route(service, batch_id, route)
    except Exception:  # noqa: BLE001 - 来源标记写不进去不许打断回填
        pass


async def run(batch_id: str, items: list[dict[str, Any]], scope: str = "bad",
              report: dict[str, Any] | None = None,
              route: dict[str, Any] | None = None) -> dict[str, Any]:
    """并发回填指定范围；返回成功下标，供调度员决定是否继续降级。"""
    binding = ai_center.resolve_task("ocr")
    indexes = scope_indexes(items, scope, report)
    if not indexes:
        return {"ok": True, "attempted": 0, "filled": 0, "filled_indexes": [],
                "detail": "没有需要交给模型识别的题"}
    route = _route_of(batch_id, route)
    numbers = [question_number(item) for item in items]
    # 没有整卷暂存的批次一个字都不多写：既不算「缺块」，也不挂来源标记。
    has_whole = bool(whole_text.stashed(route))
    blocks, repairs = (whole_text.resolve_entries(route, batch_id, numbers)
                       if has_whole else ({}, []))
    if repairs:
        route["whole_text_repairs"] = repairs
    # 整卷块能盖住的题不必出网；只有真要退回裁图时才需要「视觉识别(OCR)」指派。
    crop_needed = any(not (numbers[index] > 0 and blocks.get(numbers[index]) is not None)
                      for index in indexes)
    crop_ready = bool(getattr(binding, "is_configured", False))
    if crop_needed and not crop_ready and not has_whole:
        return {"ok": False, "attempted": 0, "filled": 0, "filled_indexes": [],
                "detail": "「视觉识别(OCR)」还没指派可用模型"}
    used_whole: list[int] = []
    used_crop: list[int] = []
    missing: list[int] = []
    semaphore = asyncio.Semaphore(OCR_CONCURRENCY)

    async def one(index: int) -> bool:
        item = items[index]
        number = numbers[index]
        entry = blocks.get(number) if number > 0 else None
        if entry is not None:
            block, section = entry
            # 云端清单是真相：题干整块搬过来，裁图只作对照图（merge_local 保留本地图）。
            try:
                document = recognize_shared.merge_local(
                    whole_text.document(block, number, section),
                    item.get("question") or {}, question_no=number)
            except Exception:  # noqa: BLE001 - 块解析不了才退回裁图，绝不吞成空题
                document = None
            if document is not None:
                ok = recognize_shared.save_back(item, document, batch_id, ORIGIN_WHOLE)
                whole_text.mark(route, number, "whole")
                if ok:
                    used_whole.append(number)
                return ok
        elif number > 0:
            missing.append(number)
        if not crop_ready:
            return False
        uri = recognize_shared.first_image_uri(item)
        if not uri:
            return False
        async with semaphore:
            try:
                outcome = await ai_recognize.recognize(
                    [uri], context=recognize_shared.context_of(item), task="ocr",
                    spot=_spot_of(item, index))
            except Exception:  # noqa: BLE001 - 出网失败只算这一道没回来
                return False
        if not outcome.get("ok") or not outcome.get("question"):
            return False
        document = recognize_shared.document_from_ai(
            outcome["question"], item.get("question") or {}, task="ocr")
        figure_assets = outcome.get("figure_assets") or []
        # 没有配图时保持旧的四参调用，别让只认旧签名的调用方/夹具被空资产绊倒。
        if figure_assets:
            ok = recognize_shared.save_back(
                item, document, batch_id, ORIGIN_CROP, assets=figure_assets)
        else:
            ok = recognize_shared.save_back(item, document, batch_id, ORIGIN_CROP)
        if has_whole:
            whole_text.mark(route, number, "crop")
        if ok:
            used_crop.append(number)
        return ok

    results = await asyncio.gather(*(one(index) for index in indexes),
                                   return_exceptions=True)
    filled_indexes = [index for index, result in zip(indexes, results) if result is True]
    filled = len(filled_indexes)
    summary = (whole_text.summarize(route, whole=used_whole, fallback=used_crop,
                                    missing=sorted(set(missing)))
               if has_whole else {})
    if has_whole:
        # 有整卷暂存就一定有来源标记要落盘（自己读的 route 自己写回；调用方再存一次
        # 也只按 save_route 的保全口径合并，不会把标记顶掉）。
        _save_route(batch_id, route)
    detail = "" if filled == len(indexes) else (
        "只有 %d/%d 道回来了" % (filled, len(indexes)))
    if crop_needed and not crop_ready:
        detail += "；「视觉识别(OCR)」还没指派可用模型，退回裁图的题没认"
    return {
        "ok": filled > 0,
        "attempted": len(indexes),
        "filled": filled,
        "filled_indexes": filled_indexes,
        "detail": detail,
        "whole_text": summary,
    }
