'整卷 MinerU 预取：申请/上传/排队/下载提前到本地切题之前，两边并行跑。'
from __future__ import annotations
import asyncio
import concurrent.futures
import hashlib
import queue
import threading
import time
from typing import Any, Callable
from . import mineru_whole
from . import whole_text
PUMP_SECONDS = 0.1
_ACTIVE: dict[str, "WholePrefetch"] = {}
_LOCK = threading.Lock()
class WholePrefetch:
    """一次整卷云任务：决定、绑定、发送线程与阶段事件队列。"""
    def __init__(self, batch_id: str, binding: Any,
                 decision: dict[str, Any]) -> None:
        self.batch_id = str(batch_id or "")
        self.binding = binding
        self.decision = decision
        self.events: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self.sender: concurrent.futures.Future = concurrent.futures.Future()
        self.started_at = time.monotonic()
        self.upload_at: float | None = None
        self.cancelled = False
    def _stage(self, event: dict[str, Any] | None) -> None:
        """阶段回调：只进队列，不碰 route、不写库。"""
        payload = dict(event or {})
        if str(payload.get("stage") or "") == "upload" and self.upload_at is None:
            self.upload_at = time.monotonic()
        self.events.put(payload)
    def _run(self) -> None:
        """守护线程体：成败都塞进 concurrent Future，绝不把异常留在无人读的地方。"""
        try:
            self.sender.set_result(
                mineru_whole.send(self.binding, self.decision, self._stage))
        except BaseException as exc:  # noqa: BLE001 - 发送线程炸了按整卷失败结算
            self.sender.set_exception(exc)
    def drain(self) -> list[dict[str, Any]]:
        """取走已到的阶段事件（只在事件循环线程调用）。"""
        rows: list[dict[str, Any]] = []
        while True:
            try:
                rows.append(self.events.get_nowait())
            except queue.Empty:
                return rows
    async def settle(self, on_stage: Callable[[dict[str, Any]], None] | None = None
                     ) -> dict[str, Any]:
        """等云任务收口，期间把阶段事件交回事件循环；返回最终 outcome。"""
        while not self.sender.done():
            await asyncio.sleep(PUMP_SECONDS)
            self._emit(on_stage)
        self._emit(on_stage)
        try:
            return self.sender.result()
        except Exception as exc:  # noqa: BLE001 - 结果读不出按整卷失败记
            return {"ok": False, "detail": "整卷结果读取失败：%s" % exc}
    def _emit(self, on_stage: Callable[[dict[str, Any]], None] | None) -> None:
        for event in self.drain():
            if on_stage is None:
                continue
            try:
                on_stage(event)
            except Exception:  # noqa: BLE001 - 阶段写不进去不打断识别
                pass
    def cancel(self) -> None:
        """最终没走整卷：结果没人要了；发送线程收尾也不许再写任何进度。"""
        self.cancelled = True
def _in_flight(key: str) -> WholePrefetch | None:
    """（调用方须持 ``_LOCK``）同批次还在途就交回旧句柄；已收口的顺手摘掉，留给重跑。"""
    handle = _ACTIVE.get(key)
    if handle is None:
        return None
    if not handle.sender.done():
        return handle
    _ACTIVE.pop(key, None)
    return None
def start(batch_id: str, name: str, data: bytes, engine: Any) -> WholePrefetch | None:
    '按最终座位把原卷发云；座位不通或原卷不满足整卷条件就当没预取。'
    key = str(batch_id or "")
    if not key or not data:
        return None
    with _LOCK:
        live = _in_flight(key)
    if live is not None:
        return live
    try:
        from . import router as recognize_router
        binding = recognize_router.whole_binding(engine)
        if binding is None:
            return None
        decision = mineru_whole.decide_pdf(str(name or "原卷.pdf"), data)
    except Exception:  # noqa: BLE001 - 预取只是提速，出错就当没预取
        return None
    if not decision.get("ok"):
        return None
    with _LOCK:
        live = _in_flight(key)
        if live is not None:
            return live
        handle = WholePrefetch(key, binding, decision)
        _ACTIVE[key] = handle
        try:
            threading.Thread(target=handle._run, name="jzo-whole-prefetch",
                             daemon=True).start()
        except Exception:  # noqa: BLE001 - 线程起不来就当没预取，别留永不收口的句柄
            _ACTIVE.pop(key, None)
            handle.cancel()
            return None
    return handle
def take(batch_id: str) -> WholePrefetch | None:
    """取走这份批次的预取句柄：谁取到谁结算，别处再取就没了（只发一次）。"""
    with _LOCK:
        return _ACTIVE.pop(str(batch_id or ""), None)
def discard(batch_id: str) -> None:
    """最终没走整卷：把句柄作废，后台结果不再有人消费，也不留迟到写入。"""
    handle = take(batch_id)
    if handle is not None:
        handle.cancel()
def snapshot(event: dict[str, Any]) -> dict[str, Any]:
    """阶段事件 → 心跳快照：与整卷正式阶段同文案、同 phase，不另立口径。"""
    return mineru_whole.stage_snapshot(event or {})
async def settle_empty(handle: WholePrefetch, route: dict[str, Any],
                       on_stage: Callable[[dict[str, Any]], None] | None = None
                       ) -> None:
    '本地没有可回填的占位：云端结果不落池，但**原文先存下来**，绝不跟着丢。'
    outcome = await handle.settle(on_stage)
    if outcome.get("ok") and str(outcome.get("markdown") or "").strip():
        decision = getattr(handle, "decision", None)
        data = decision.get("data") if isinstance(decision, dict) else b""
        sha = hashlib.sha256(bytes(data)).hexdigest() if data else ""
        numbers = whole_text.stash(route, outcome.get("markdown"), sha=sha)
        mineru_whole._append_failure(
            route, mineru_whole.MISSING_STEP,
            "整卷已回 %d 题：本地没有可挂图的占位，题干已暂存，重切后按题号回填" % len(numbers),
            severity="warn")
    elif not outcome.get("ok"):
        reason = str(outcome.get("detail") or "").strip() or "接口没返回成功"
        mineru_whole._record_failure(route, reason, reason)
