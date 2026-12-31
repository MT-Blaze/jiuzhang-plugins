'AI 调用用量：把 provider 回包里的真实 token 拼成一行【运行日志】。'
from __future__ import annotations
import contextlib
import contextvars
import logging
from typing import Any, Callable, Iterator
logger = logging.getLogger("uvicorn.error")
TASK_LABELS: dict[str, str] = {
    "ocr": "单题识别",
    "layout": "版面探块",
    "answer_page": "答案页",
    "solve": "解题",
    "meta": "元数据",
    "tikz": "TikZ",
    "mineru": "MinerU",
    "backfill": "整卷回填",
    "refine": "改写",
    "evidence_review": "原页复核",
}
_TRUNCATED = frozenset({"length", "max_tokens", "truncated"})
_SINK = contextvars.ContextVar("jzo_ai_log_sink", default=None)
_BOX = contextvars.ContextVar("jzo_ai_log_box", default=None)
_TALLY = contextvars.ContextVar("jzo_ai_usage_tally", default=None)
def _int(value: Any) -> int | None:
    """认得出整数就回整数；None / 空串 / 乱码一律「不知道」，不拿 0 冒充。"""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
def cache_tokens(usage: Any) -> tuple[int | None, int | None]:
    """usage → (缓存命中, 未命中)；任何一边不知道就回 None（日志写 —）。"""
    if not isinstance(usage, dict):
        return None, None
    hit = _int(usage.get("prompt_cache_hit_tokens"))
    miss = _int(usage.get("prompt_cache_miss_tokens"))
    details = usage.get("prompt_tokens_details")
    if hit is None and isinstance(details, dict):
        hit = _int(details.get("cached_tokens"))
    if hit is None and usage.get("cache_read_input_tokens") is not None:
        hit = _int(usage.get("cache_read_input_tokens"))
        if miss is None:
            miss = _int(usage.get("cache_creation_input_tokens"))
    prompt = _int(usage.get("prompt_tokens"))
    if prompt is None:
        prompt = _int(usage.get("input_tokens"))
    if hit is not None and miss is None and prompt is not None:
        miss = max(prompt - hit, 0)
    return hit, miss
def _prompt_tokens(usage: Any) -> int | None:
    if not isinstance(usage, dict):
        return None
    return _int(usage.get("prompt_tokens")) if usage.get("prompt_tokens") is not None \
        else _int(usage.get("input_tokens"))
def _completion_tokens(usage: Any) -> int | None:
    if not isinstance(usage, dict):
        return None
    return _int(usage.get("completion_tokens")) \
        if usage.get("completion_tokens") is not None else _int(usage.get("output_tokens"))
def begin_tally() -> dict[str, Any]:
    '开一份本卷 token 累计器，返回引用；同一份卷里的所有 AI 调用都记进来。'
    tally: dict[str, Any] = {
        "calls": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
        "cache_hit_tokens": None,
        "cache_miss_tokens": None,
        "usage_unknown_calls": 0,
        "cache_unknown_calls": 0,
    }
    _TALLY.set(tally)
    return tally
def clear_tally() -> None:
    """收掉本卷累计器；之后的调用（如收尾日志）不再记账。"""
    _TALLY.set(None)
def _add_total(total: int | None, value: int | None) -> int | None:
    """只有真拿到数才累加；任何一次拿不到就保持 None，不拿 0 冒充。"""
    if value is None:
        return total
    return value if total is None else total + value
def _tally_usage(task: str, usage: Any, *, mock: bool) -> None:
    """把一次调用的真实 usage 累加进本卷账；Mock / MinerU 不属于 token 消耗。"""
    tally = _TALLY.get()
    if tally is None or mock or str(task or "") == "mineru":
        return
    tally["calls"] += 1
    prompt = _prompt_tokens(usage)
    completion = _completion_tokens(usage)
    if prompt is None and completion is None:
        tally["usage_unknown_calls"] += 1
    tally["prompt_tokens"] = _add_total(tally["prompt_tokens"], prompt)
    tally["completion_tokens"] = _add_total(tally["completion_tokens"], completion)
    hit, miss = cache_tokens(usage)
    if hit is None and miss is None:
        tally["cache_unknown_calls"] += 1
    tally["cache_hit_tokens"] = _add_total(tally["cache_hit_tokens"], hit)
    tally["cache_miss_tokens"] = _add_total(tally["cache_miss_tokens"], miss)
def tally_snapshot(tally: Any) -> dict[str, Any] | None:
    '把累计器变成可落 route 的普通字典；没调用时输入/输出都如实为 0。'
    if not isinstance(tally, dict):
        return None
    calls = int(tally.get("calls") or 0)
    prompt = tally.get("prompt_tokens")
    completion = tally.get("completion_tokens")
    if calls == 0:
        prompt = completion = 0
    total = None
    if prompt is not None and completion is not None:
        total = int(prompt) + int(completion)
    return {
        "calls": calls,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cache_hit_tokens": tally.get("cache_hit_tokens"),
        "cache_miss_tokens": tally.get("cache_miss_tokens"),
        "usage_unknown_calls": int(tally.get("usage_unknown_calls") or 0),
        "cache_unknown_calls": int(tally.get("cache_unknown_calls") or 0),
    }
def _count_text(value: int | None) -> str:
    return "—" if value is None else str(value)
def _cache_text(hit: int | None, miss: int | None) -> str:
    """缓存段：一项都不知道写「缓存 —」（provider 不返回缓存统计，不编数）。"""
    if hit is None and miss is None:
        return "缓存 —"
    return "缓存命中 %s / 未命中 %s" % (_count_text(hit), _count_text(miss))
def _finish_text(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text:
        return "—"
    return "truncated" if text in _TRUNCATED else text
def _one_line(text: Any, limit: int = 160) -> str:
    value = " ".join(str(text or "").split())
    return value[:limit]
def format_line(task: str, model: str, usage: Any = None, *, elapsed_ms: int = 0,
                max_tokens: int | None = None, finish_reason: str = "",
                error: str = "", mock: bool = False, note: str = "",
                spot: str = "") -> str:
    '拼一行运行日志（面板与文件同一份文本）：'
    label = TASK_LABELS.get(str(task or ""), str(task or "AI"))
    where = " ".join(str(spot or "").split())[:40]
    prompt = _prompt_tokens(usage)
    completion = _completion_tokens(usage)
    hit, miss = cache_tokens(usage)
    parts = [
        "[AI]",
        label,
    ]
    if where:
        parts.extend(["·", where])
    parts.extend([
        "·",
        str(model or "—"),
        "·",
        "输入 %s（%s）" % (_count_text(prompt), _cache_text(hit, miss)),
        "·",
        "输出 %s" % _count_text(completion),
        "·",
        "%.1fs" % (max(0, int(elapsed_ms)) / 1000.0),
        "·",
        "%s/%s" % (_count_text(_int(max_tokens)), _finish_text(finish_reason)),
    ])
    if mock:
        parts.extend(["·", "Mock 未真实调用"])
    elif error:
        parts.extend(["·", "失败：" + _one_line(error)])
    if note:
        parts.extend(["·", _one_line(note, 120)])
    return " ".join(parts)
def record(task: str, model: str, usage: Any = None, *, elapsed_ms: int = 0,
           max_tokens: int | None = None, finish_reason: str = "",
           error: str = "", mock: bool = False, note: str = "",
           spot: str = "") -> str:
    '记一次 AI 调用；返回那一行，并立刻送进面板通道（collect 或 batch sink）。'
    line = format_line(task, model, usage, elapsed_ms=elapsed_ms, max_tokens=max_tokens,
                       finish_reason=finish_reason, error=error, mock=mock, note=note,
                       spot=spot)
    _tally_usage(task, usage, mock=mock)
    logger.info("%s", line)
    sink = _SINK.get()
    if sink is not None:
        try:
            sink(line)
        except Exception:  # noqa: BLE001 - 日志写不进批次流水不能反过来打断识别
            logger.warning("AI 用量写不进批次流水：%s", line, exc_info=True)
    else:
        box = _BOX.get()
        if box is not None:
            box.append(line)
    return line
@contextlib.contextmanager
def collect() -> Iterator[list[str]]:
    """收本次请求内的所有 AI 用量行，交给接口放进响应 ai_log。"""
    box: list[str] = []
    token = _BOX.set(box)
    try:
        yield box
    finally:
        _BOX.reset(token)
def bind_sink(write: Callable[[str], None]) -> None:
    """批量作业：把用量行接进批次 progress（既有的 5 秒轮询会把它播到底栏）。"""
    _SINK.set(write)
def clear_sink() -> None:
    _SINK.set(None)
