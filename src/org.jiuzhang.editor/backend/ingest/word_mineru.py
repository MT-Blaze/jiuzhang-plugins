"""Word 原文件直送 MinerU：显式选中 MinerU 时，整份 ``.docx`` 上云一次解析。

只服务「识别引擎显式选中 MinerU 的 ``.docx``」这一条窄路：原文件整卷送（按页
计额度），回来用 ``build_documents`` 劈题并回填附录答案；成功才逐题落池并删占位，
失败或零题一律保留占位并显性记账，绝不静默改回直取。``auto`` 与其他档不走这里。
"""

from __future__ import annotations

from typing import Any, Callable

from ..ai.platform import center as ai_center
from ..pending.assets import drop_assets
from .intake.media import _page_of
from .intake.text import build_documents
from .recognize import mineru_whole
from .recognize import router as recognize_router
from .render import service as page_render
from .route import finish_route, ledger_failure, route_payload, start_route

WORD_STEP = "识别·Word整卷"
# 与 recognize/router.py 的通道名 steps == ("mineru",) 同源；只在 plan 上比对。
MINERU_PLAN = ("mineru",)


def is_picked(engine: Any) -> bool:
    """识别引擎是否显式选中 MinerU：以目录 plan 判定，不在别处复制引擎 id。"""
    try:
        return recognize_router.plan(engine) == MINERU_PLAN
    except Exception:  # noqa: BLE001 - 读不到目录就当没选，绝不乱送云端
        return False


async def run_job(*, name: str, data: bytes, batch_id: str, pending_id: str,
                  route: dict[str, Any], ledger: dict[str, Any],
                  progress: Callable[[str, str], None],
                  on_snapshot: Callable[[dict[str, Any]], None] | None = None) -> int:
    """整份 Word 走 MinerU 整卷；返回落池题数（0＝保留占位且已显性记账）。"""
    from ..pending import service as pending_service

    route.update(route_payload("text", {"has_text_layer": True}, True))
    start_route(route)
    binding = ai_center.find_mineru()
    if binding is None:
        return _fail(name, ledger, route,
                     "MinerU 没有可用的账号：先在【API 配置】里指派云端解析")
    outcome = await mineru_whole.run_word_document(
        name, data, binding, route,
        on_progress=lambda snapshot: progress(str(snapshot.get("note") or ""), "info"),
        on_snapshot=on_snapshot)
    if not outcome.get("ok"):
        return _fail(name, ledger, route, str(outcome.get("detail") or "接口没返回成功"))
    markdown = str(outcome.get("markdown") or "")
    documents, notes = build_documents(markdown)
    if not documents:
        return _fail(name, ledger, route, "MinerU 回来的 Markdown 里没拆出题目")
    def report_pdf_crash(crash: Any) -> None:
        ledger_failure(ledger, file=name, page_no=crash.page_no, step="pdf_crash",
                       reason=crash.note(), detail=crash.detail(),
                       severity="warn", code="pdf_crash")

    try:
        page_images, doc_pages, page_notes = page_render.build_pages(
            name, "docx", data, markdown, documents, on_crash=report_pdf_crash)
    except Exception as error:  # noqa: BLE001 - 页图失败只影响左栏，不耽误落题
        page_images, doc_pages, page_notes = [], [], []
        ledger_failure(ledger, file=name, page_no=1, step="渲染页图",
                       reason="原卷页图没渲染出来，左栏暂时看不到原卷",
                       detail=str(error)[:4000], severity="warn")
    saved = _land(name, documents, doc_pages, page_images, batch_id, ledger, progress)
    if not saved:
        for entry in page_images:
            drop_assets([entry])
        return _fail(name, ledger, route, "MinerU 回来的题一道都没写进待审池")
    # 占位最后删：池里已有新题时删除不会连带清掉原卷副本（打回原卷还要用它）。
    if pending_id:
        try:
            pending_service.delete_pending(pending_id)
        except pending_service.PendingError:
            pass
    route["note"] = "Word 直送 MinerU 整卷成功 %d 题；公式按 MinerU 返回" % saved
    extra = [str(item) for item in [*notes, *page_notes] if str(item).strip()]
    if extra:
        route["note"] += "；" + "；".join(extra[:4])
    finish_route(route)
    progress(route["note"], "ok")
    return saved


def _land(name: str, documents: list[dict[str, Any]], doc_pages: list[int],
          page_images: list[dict[str, Any]], batch_id: str,
          ledger: dict[str, Any], progress: Callable[[str, str], None]) -> int:
    """逐题落池；单题写不进只记这一道，不拖垮整份。"""
    from ..pending import service as pending_service

    total = len(documents)
    saved = 0
    last_result: dict[str, Any] | None = None
    for index, document in enumerate(documents):
        page_no = _page_of(doc_pages, index)
        try:
            result = pending_service.save_draft(
                [{"question": document, "page_no": page_no}],
                batch_id=batch_id, origin="ingest.word_mineru",
                page_images=page_images, queue_dedupe=False)
        except Exception as error:  # noqa: BLE001 - 单条写不进不拖垮整份
            ledger_failure(ledger, file=name, page_no=page_no, step="落池",
                           reason="第 %d 题写不进待审池" % (index + 1),
                           detail=str(error)[:4000])
            continue
        saved += 1
        last_result = result if isinstance(result, dict) else None
        progress("Word 直送 MinerU 落池 %d/%d" % (index + 1, total), "info")
    if saved:
        # 整份落完后统一入队一次查重（循环内已关闭逐题入队）。
        card = (last_result or {}).get("batch")
        auto_evict = not bool(card.get("scan_batch")) if isinstance(card, dict) else True
        pending_service.queue_dedupe_scan(batch_id, admit=auto_evict)
    return saved


def _fail(name: str, ledger: dict[str, Any], route: dict[str, Any], reason: str) -> int:
    """显性失败：占位留着，原因进失败账，绝不改回直取。"""
    reason = str(reason or "MinerU 没回结果")[:400]
    ledger_failure(ledger, file=name, page_no=1, step=WORD_STEP,
                   reason=reason, detail="")
    route["note"] = "Word 直送 MinerU 失败：%s（保留占位，未改回直取）" % reason[:200]
    finish_route(route)
    return 0