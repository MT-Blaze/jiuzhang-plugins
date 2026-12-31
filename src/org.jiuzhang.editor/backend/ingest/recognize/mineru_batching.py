'MinerU 云识别超量分批调度：按批顺序发送，前一批回来才发下一批。'
from __future__ import annotations
import time
from typing import Any, Callable
from . import mineru_extract
ProgressFn = Callable[[int, int], None]
BatchFn = Callable[[int, int, int, int], None]
def batch_count(total: int) -> int:
    size = mineru_extract.BATCH_MAX_FILES
    return 0 if total <= 0 else (total + size - 1) // size
def extract_in_batches(
        files: list[tuple[str, bytes]], base_url: str, token: str, *,
        model: str = "", wait: float = mineru_extract.MAX_WAIT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        on_progress: ProgressFn | None = None,
        on_batch: BatchFn | None = None) -> list[dict[str, Any]]:
    '返回与 files 同序的 outcome 列表；页数不超上限时与直接提交完全一致。'
    size = mineru_extract.BATCH_MAX_FILES
    total = len(files)
    if total <= 0:
        return []
    if total <= size:
        return mineru_extract.extract_batch(
            files, base_url, token, model=model, wait=wait, sleep=sleep,
            clock=clock, on_progress=on_progress)
    rounds = batch_count(total)
    merged: list[dict[str, Any]] = []
    for number, start in enumerate(range(0, total, size), start=1):
        chunk = files[start:start + size]
        if on_batch is not None:
            on_batch(number, rounds, start + 1, start + len(chunk))
        def relay(settled: int, _count: int, offset: int = start) -> None:
            if on_progress is not None:
                on_progress(offset + settled, total)
        chunk_outcomes = mineru_extract.extract_batch(
            chunk, base_url, token, model=model, wait=wait, sleep=sleep,
            clock=clock, on_progress=relay)
        merged.extend(chunk_outcomes)
        if not any(outcome.get("ok") for outcome in chunk_outcomes):
            merged[start:start + len(chunk_outcomes)] = [
                dict(outcome, detail="第 %d/%d 批失败：%s" % (
                    number, rounds, outcome.get("detail") or ""))
                for outcome in chunk_outcomes
            ]
            for later in range(number + 1, rounds + 1):
                later_start = (later - 1) * size
                later_end = min(later * size, total)
                merged.extend(
                    {"ok": False, "detail": "第 %d/%d 批未发送（第 %d/%d 批识别失败，已停止发送）"
                     % (later, rounds, number, rounds)}
                    for _ in range(later_end - later_start))
            break
    return merged
