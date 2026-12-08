"""AI 调用用量：把 provider 回包里的真实 token 拼成一行【运行日志】。

取数口径（2026-12-04 定）：

- DeepSeek 系：``usage.prompt_cache_hit_tokens`` / ``usage.prompt_cache_miss_tokens``；
- OpenAI 兼容：``usage.prompt_tokens_details.cached_tokens``（命中），
  未命中按 ``prompt_tokens - 命中`` 算；
- 其它同义字段（``cache_read_input_tokens`` / ``cache_creation_input_tokens``）按名认；
- **该 provider 不返回缓存统计时，日志写「缓存 —」，绝不拿 0 冒充命中**。

落账只走两条既有通道，绝不 print、绝不只写文件：

1. 前台单题调用（识别 / 解题 / 元数据 / 改写）——``collect()`` 收走本次请求内的行，
   接口把行放进响应的 ``ai_log``；宿主 relay 收到后经 region.dock 落【运行日志】。
2. 批量识别（整卷 OCR / MinerU）——``bind_sink()`` 在 ingest 作业里把行接进批次
   progress 流水，插件既有的 5 秒轮询会把它播到底栏，不新增任何定时器。

``record()`` 同时用 ``logger.info`` 留一份文件痕迹（uvicorn 的 data/uvicorn-*.log，
排障要看时间线），但文件不是交付通道：真正的面板那一行由上面两条通道送达。
"""

from __future__ import annotations

import contextlib
import contextvars
import logging
from typing import Any, Callable, Iterator

# 走 uvicorn.error 这条已配好的 logger：底座把它的输出重定向进 data/uvicorn-*.log，
# 排障才有一条带时间戳的文件线索（面板那一行仍是主通道，见模块头）。
logger = logging.getLogger("uvicorn.error")

# 任务位 → 面板上的中文标签；ocr/solve/meta/mineru 与 ai_center.TASKS 同名。
# refine 是 AI 副驾改写（不属于任务位），同表给一个标签，免得日志里冒出英文键。
# tikz 座位已于 2026-12-06 下线（无调用点），标签留着只为历史日志文本仍能读懂。
#
# 解析链路上有三种 AI 调用，过去都打成「OCR 识别」，日志里分不清是哪一种
# （2026-12-08 拍板）：版面探块 layout、逐题识别 ocr、答案页整页识别 answer_page。
# 三个键**必须**各给一个标签，别再拿同一个值糊过去——前端按 task 过滤日志就靠它。
TASK_LABELS: dict[str, str] = {
    "ocr": "单题识别",
    "layout": "版面探块",
    "answer_page": "答案页",
    "solve": "解题",
    "meta": "元数据",
    "tikz": "TikZ",
    "mineru": "MinerU",
    "refine": "改写",
}

# 服务端各家写法不一，能表示「撞上限被截断」的都归一成 truncated。
_TRUNCATED = frozenset({"length", "max_tokens", "truncated"})

_SINK = contextvars.ContextVar("jzo_ai_log_sink", default=None)
_BOX = contextvars.ContextVar("jzo_ai_log_box", default=None)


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
    """拼一行运行日志（面板与文件同一份文本）：

    ``[AI] 解题 · DeepSeek-V4.1-Flash · 输入 1240（缓存命中 1024 / 未命中 216）· 输出 386 · 3.9s · 8000/stop``
    ``[AI] 版面探块 · 第 3 页 · DeepSeek-V4.1-Flash · 输入 …``

    末段是 ``max_tokens/finish_reason``：撞上限时 finish_reason 显式写成 truncated。
    失败追加「失败：原因」，Mock 追加「Mock 未真实调用」——两者都不许吞掉数字。
    """
    label = TASK_LABELS.get(str(task or ""), str(task or "AI"))
    # 定位（「第 3 页」/「第 5 题」）紧跟标签：同一批解析打几十行，没定位就是一堵墙。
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
    """记一次 AI 调用；返回那一行，并立刻送进面板通道（collect 或 batch sink）。

    ``spot`` 原样落进那一行（「第 3 页」/「第 5 题」），三种解析调用据此分得清。
    """
    line = format_line(task, model, usage, elapsed_ms=elapsed_ms, max_tokens=max_tokens,
                       finish_reason=finish_reason, error=error, mock=mock, note=note,
                       spot=spot)
    # 文件留痕只给排障用；面板送达在下面两条通道里各走各的。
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
