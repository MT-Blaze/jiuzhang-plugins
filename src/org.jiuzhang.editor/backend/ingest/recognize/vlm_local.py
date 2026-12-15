"""本地 VLM 逐题识别（T6 §3）：整题图 → OpenAI 兼容 chat completions → 契约题目。

请求走本机隔离服务（vlm_service 懒起 llama-server），image base64 内联、
试卷不出本机。提示词钉题目契约：行内公式 $...$、独立公式 $$...$$，只转录
看得见的内容、绝不编造。单题等待 900s（CPU 首题慢）；逐题进度 note；
失败 ok=False 显性化，不级联、不偷换。``recognize_image`` 也供公式裁图
通道（formula.py）复用同一张单图能力。服务器级失败（mtmd-500／连接被拒）
走 ``recognize_image_recovering``：停旧起新后同题只重试一次，批内预算封顶。
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from jzo_plugin_sdk import wire
from jzo_plugin_sdk.content import vlm_notation
from ...ai.recognition import fields as ai_fields
from ...ai.recognition import type_guard
from ..intake import tables
from . import shared as recognize_shared
from .. import local_guard

logger = logging.getLogger(__name__)

VLM_LOCAL_WAIT_SECONDS = 900.0
MAX_TOKENS = 4096
ERROR_BODY_LIMIT = 2048
RESTART_BUDGET_PER_RUN = 3
RESTARTABLE_KINDS = frozenset({"mtmd", "conn"})

QUESTION_PROMPT = (
    r"""你是数学试卷录题助手。看题图，只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
字段：
- "type": "single_choice" | "multiple_choice" | "fill_blank" | "solution" | "proof"
- "stem": 题干正文（含公式，行内公式用 $...$，独立公式用 $$...$$，不要带题号，不要带选项）
- "options": [{"key":"A","content":"..."}]，非选择题给空数组
- "answer": 原图里印出的答案（选择题照抄字母如 "A"/"AB"；填空/解答照抄最终结果）；图里没有答案就留空串
- "solution": 原图里印出的解析正文（不含「答案：」三个字）；图里没有解析就留空串
- "question_no": 原卷题号（图上看不清就留空串）
- "difficulty": "L1" | "L2" | "L3" | "L4" | "L5"（按题目真实难度客观判定：L1 基础识记、L2 常规应用、L3 中等综合、L4 较难综合、L5 压轴/新定义；拿不准给空串）
表格写法（必须严格照做）：
- 题干、选项、解析里出现表格时，一律输出 HTML 表格：<table><tr><td>…</td><td>…</td></tr>…</table>；
- 不要用 Markdown 竖线表（| a | b |），也不要写 \begin{tabular} 等环境；
- 单元格里的公式仍用 $...$；
- 每行单元格个数保持一致；原图是合并单元格时，内容写在那一行最左的格里，其余格留空。
"""
    + type_guard.PROMPT_RULES
    + r"""
铁律：只转录看得见的内容，看不清就留空串；答案与解析只能照抄原图，绝不自己解题、推导或补写；绝不编造答案、选项或题号。
公式：行内公式只用 $...$，独立公式只用 $$...$$，不要写 \( \) 或 \[ \]。
标点：照抄原卷标点，不要自行添加并列标点。"""
)

FORMULA_PROMPT = r"""你是公式转写助手。看图中的数学公式，只输出 LaTeX 正文：
行内形式直接给表达式，不要包 $ 或 $$，不要代码块，不要解释。
看不清的符号用 \square 占位，绝不编造。"""


def _data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def is_mtmd_failure(status: int, body: str) -> bool:
    """服务器级死实例判据：500 且响应体点名 mtmd 或图像/mmproj 相关。
    真机非图片 data URL 实测是 400「Failed to load image or audio file」（见
    .system_generated/vlm-sticky-fix/），故 400 一律不算；500 带 image 文案才算
    mtmd-500，普通 500 仍不重起。"""
    if status != 500:
        return False
    low = str(body or "").lower()
    return any(marker in low for marker in ("mtmd", "image", "mmproj", "vision"))


def _error_body(exc: urllib.error.HTTPError) -> str:
    """HTTPError 响应体限长读取；读不到就当空串，绝不再抛。"""
    try:
        raw = exc.read() or b""
    except Exception:  # noqa: BLE001 - 错误体读不出来不影响如实报状态码
        return ""
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)[:ERROR_BODY_LIMIT].decode("utf-8", errors="replace").strip()
    return str(raw)[:ERROR_BODY_LIMIT].strip()


def _url_error_kind(exc: urllib.error.URLError) -> str:
    """连接类错误分类：被拒/重置＝可重起；超时＝可能只是慢，不重起。"""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, TimeoutError):
        return "timeout"
    if isinstance(reason, (ConnectionRefusedError, ConnectionResetError,
                           ConnectionAbortedError)):
        return "conn"
    return "network"


def is_restartable(outcome: dict[str, Any]) -> bool:
    """只有 mtmd-500 与连接被拒算服务器级失败；普通 4xx/超时/坏 JSON 不重起。"""
    return str(outcome.get("fail_kind") or "") in RESTARTABLE_KINDS


def _restart_endpoint(seat: str) -> dict[str, Any]:
    """停旧实例（点杀进程树＋端口复验）→ 同座懒起新实例（新端口＋新令牌）。"""
    from . import vlm_service  # noqa: PLC0415 - 防循环依赖

    stopped = vlm_service.invalidate(seat)
    if not stopped.get("ok"):
        return {"ok": False, "detail": "旧实例停不掉：%s" % (stopped.get("detail") or "")}
    ready = vlm_service.ensure_ready(seat)
    if not ready.get("ok"):
        return {"ok": False, "detail": "重起失败：%s" % (ready.get("detail") or "")}
    return ready


def _touch() -> None:
    """闲停计时划线；延迟 import 防循环依赖，失败不许影响识别。"""
    try:
        from . import vlm_service  # noqa: PLC0415
        vlm_service.touch()
    except Exception:  # noqa: BLE001 - 计时写不进去不该打断识别
        pass


def _chat(png: bytes, prompt: str, endpoint: dict[str, str], *,
          wait: float = VLM_LOCAL_WAIT_SECONDS) -> dict[str, Any]:
    """一次 chat completions（单图＋提示词）；失败如实回报，不抛。"""
    base = str(endpoint.get("base_url") or "").rstrip("/")
    token = str(endpoint.get("token") or "")
    if not base.startswith("http://"):
        return {"ok": False, "detail": "本地 VLM 服务地址缺失"}
    payload = {
        "model": "local-vlm",
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": _data_url(png)}},
            {"type": "text", "text": prompt},
        ]}],
        "temperature": 0.1,
        "max_tokens": MAX_TOKENS,
    }
    request = urllib.request.Request(
        base + "/v1/chat/completions",
        data=wire.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + token},
        method="POST")
    _touch()
    try:
        with urllib.request.urlopen(request, timeout=max(1.0, wait)) as response:
            body = wire.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = _error_body(exc)
        detail = "本地 VLM 推理失败：HTTP %d" % exc.code
        if body:
            detail += "：" + body[:400]
        return {"ok": False, "detail": detail,
                "fail_kind": "mtmd" if is_mtmd_failure(exc.code, body) else "http"}
    except urllib.error.URLError as exc:
        return {"ok": False,
                "detail": "本地 VLM 推理失败：%s" % str(exc.reason or exc)[:200],
                "fail_kind": _url_error_kind(exc)}
    except TimeoutError as exc:
        return {"ok": False, "detail": "本地 VLM 推理失败：%s" % str(exc)[:200],
                "fail_kind": "timeout"}
    except (OSError, ValueError) as exc:
        return {"ok": False, "detail": "本地 VLM 推理失败：%s" % str(exc)[:200],
                "fail_kind": "network"}
    finally:
        _touch()
    choices = body.get("choices") if isinstance(body, dict) else None
    message = (choices[0] or {}).get("message") if isinstance(choices, list) and choices else None
    text = str((message or {}).get("content") or "").strip()
    if not text:
        return {"ok": False, "detail": "本地 VLM 没有返回正文"}
    return {"ok": True, "text": text, "detail": "本地 VLM 已识别"}


def _question_json(text: str) -> dict[str, Any] | None:
    """模型偶尔包代码块或前后缀：取第一个 { 到最后一个 } 的 JSON，解不出当失败。"""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = wire.loads(text[start:end + 1])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _typed_question(question: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    kind, reason = type_guard.resolve_type(
        question.get("type"), options=question.get("options"),
        answer=question.get("answer"))
    if kind is None:
        return None, reason
    typed = dict(question)
    typed["type"] = kind
    typed["difficulty"] = ai_fields.normalize_difficulty(question.get("difficulty"))
    return typed, ""


def _protect_tables(question: dict[str, Any]) -> tuple[dict[str, Any], dict[Any, list[str]]]:
    """题干/选项/解析里的表格先换成占位符，避开 ``vlm_notation`` 的 ``$…$`` 包裹。

    ``vlm_notation.normalize_question`` 会把 HTML 表格整段包成 ``$<table>…$``，
    把 tabular 的 ``\\begin`` / ``\\end`` 各包一层——包裹前先换成占位符，
    归一完再换回来。返回 ``(题目, {字段键: 表格块})``，无表时题目零改动。
    """
    saved: dict[Any, list[str]] = {}
    result = dict(question)
    for key in ("stem", "solution"):
        value = result.get(key)
        if isinstance(value, str):
            text, blocks = tables.stash_tables(value)
            if blocks:
                result[key] = text
                saved[(key, 0)] = blocks
    options = result.get("options")
    if isinstance(options, list):
        replaced: list[Any] = []
        for index, option in enumerate(options):
            if isinstance(option, dict) and isinstance(option.get("content"), str):
                text, blocks = tables.stash_tables(option["content"])
                if blocks:
                    option = dict(option)
                    option["content"] = text
                    saved[("options", index)] = blocks
            replaced.append(option)
        result["options"] = replaced
    return result, saved


def _restore_tables(question: dict[str, Any], saved: dict[Any, list[str]]) -> dict[str, Any]:
    """把 :func:`_protect_tables` 的占位符换回 tabular；没表时原样返回。"""
    if not saved or not isinstance(question, dict):
        return question
    result = dict(question)
    for key in ("stem", "solution"):
        blocks = saved.get((key, 0))
        value = result.get(key)
        if blocks and isinstance(value, str):
            result[key] = tables.restore_tables(value, blocks)
    options = result.get("options")
    if isinstance(options, list):
        rebuilt: list[Any] = []
        for index, option in enumerate(options):
            blocks = saved.get(("options", index))
            if blocks and isinstance(option, dict) and isinstance(option.get("content"), str):
                option = dict(option)
                option["content"] = tables.restore_tables(option["content"], blocks)
            rebuilt.append(option)
        result["options"] = rebuilt
    return result


def recognize_image(png: bytes, endpoint: dict[str, str], *,
                    kind: str = "question",
                    wait: float = VLM_LOCAL_WAIT_SECONDS) -> dict[str, Any]:
    """单图能力：question＝整题契约 JSON；formula＝公式 LaTeX 正文。

    本地 llama-server 默认单槽，整题图推理可长达 15 分钟；同一时刻只放一个
    请求（含题型重试）进去，其余槽在客户端排队，避免把服务队列挤到超时。
    """
    with local_guard.serialized("vlm_local"):
        return _recognize_image(png, endpoint, kind=kind, wait=wait)


def _recognize_image(png: bytes, endpoint: dict[str, str], *,
                     kind: str = "question",
                     wait: float = VLM_LOCAL_WAIT_SECONDS) -> dict[str, Any]:
    """单图能力实现（调用方负责持有 ``vlm_local`` 锁）。"""
    if not png:
        return {"ok": False, "detail": "题图为空，没法交本地 VLM"}
    prompt = FORMULA_PROMPT if kind == "formula" else QUESTION_PROMPT
    outcome = _chat(png, prompt, endpoint, wait=wait)
    if not outcome.get("ok"):
        return outcome
    text = str(outcome["text"])
    if kind == "formula":
        return {"ok": True, "latex": vlm_notation.normalize_formula(text),
                "detail": "本地 VLM 公式已转写"}
    question = _question_json(text)
    if question is None or not str(question.get("stem") or "").strip():
        return {"ok": False, "detail": "本地 VLM 返回的不是可解析的题目 JSON"}
    typed, reason = _typed_question(question)
    if typed is None:
        retry = _chat(png, prompt + "\n" + type_guard.TYPE_RETRY_PROMPT,
                      endpoint, wait=wait)
        if not retry.get("ok"):
            return retry
        question = _question_json(str(retry.get("text") or ""))
        if question is None or not str(question.get("stem") or "").strip():
            return {"ok": False, "detail": "本地 VLM 返回的不是可解析的题目 JSON"}
        typed, reason = _typed_question(question)
        if typed is None:
            return {
                "ok": False,
                "code": "TYPE_NEEDS_REVIEW",
                "needs_review": True,
                "detail": "连续两次没把题型定到五种合法类型（%s）。本题保留在待审，请手动选择题型后再存。" % reason,
            }
    protected, saved_tables = _protect_tables(typed)
    question = _restore_tables(vlm_notation.normalize_question(protected), saved_tables)
    # 兜底：归一之后仍带 HTML/Markdown 表格的字段，一并换成 tabular（幂等）。
    tables.convert_fields(question)
    return {"ok": True, "question": question,
            "detail": "本地 VLM 已识别"}


def recognize_image_recovering(png: bytes, endpoint: dict[str, str], *,
                               kind: str = "question",
                               budget: dict[str, int] | None = None,
                               wait: float = VLM_LOCAL_WAIT_SECONDS) -> dict[str, Any]:
    """单图识别＋服务器级失败恢复：mtmd-500/连接被拒 → 停旧起新 → 同题恰好重试一次。
    budget=None（单块公式路径）只许一次；批内传 {"left": n} 共享预算，耗尽即显性失败。
    超时、普通 HTTP 错、坏 JSON 一律不重起（宁可不重起也不风暴）。

    「推理→重起→重试」整段持 ``vlm_local`` 锁：重起会换端口/杀进程，两个线程
    同时进来会把新实例互相踩掉。``recognize_image`` 用的是同一把 ``RLock``，
    嵌套调用不会自锁。
    """
    with local_guard.serialized("vlm_local"):
        return _recognize_image_recovering(
            png, endpoint, kind=kind, budget=budget, wait=wait)


def _recognize_image_recovering(png: bytes, endpoint: dict[str, str], *,
                                kind: str = "question",
                                budget: dict[str, int] | None = None,
                                wait: float = VLM_LOCAL_WAIT_SECONDS) -> dict[str, Any]:
    """恢复流程实现（调用方负责持有 ``vlm_local`` 锁）。"""
    outcome = recognize_image(png, endpoint, kind=kind, wait=wait)
    if outcome.get("ok") or not is_restartable(outcome):
        return outcome
    seat = str(endpoint.get("seat") or "")
    if not seat:
        return {**outcome, "detail": "%s（座位未知，不自动重起）"
                % str(outcome.get("detail") or "")}
    if budget is None:
        allowed = 1
    else:
        allowed = int(budget.get("left") or 0)
        budget["left"] = max(0, allowed - 1)
    if allowed <= 0:
        return {**outcome, "budget_exhausted": True,
                "detail": "%s（本批自动重起预算已用完）" % str(outcome.get("detail") or "")}
    logger.warning("[WARN] 本地 VLM 命中服务器级失败（%s），停旧实例重起后重试一次",
                   outcome.get("fail_kind"))
    ready = _restart_endpoint(seat)
    if not ready.get("ok"):
        return {"ok": False, "fail_kind": "restart_failed",
                "detail": "%s；自动重起失败：%s"
                          % (outcome.get("detail") or "", ready.get("detail") or "")}
    retry = recognize_image(png, ready, kind=kind, wait=wait)
    retry["endpoint"] = ready
    retry["restarted"] = True
    if not retry.get("ok"):
        retry["detail"] = "已重起新实例仍失败（只重试一次）：%s" % str(
            retry.get("detail") or "")
    return retry


async def run(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
              endpoint: dict[str, str],
              route: dict[str, Any],
              on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """逐题交本地 VLM；返回成功下标，失败显性不级联（router 口径）。"""
    if not indexes:
        return {"ok": True, "attempted": 0, "filled": 0, "filled_indexes": [],
                "detail": "没有需要交给本地 VLM 的题"}
    filled_indexes: list[int] = []
    total = len(indexes)
    seat_label = str(endpoint.get("seat_label") or "本地 VLM")
    budget = {"left": RESTART_BUDGET_PER_RUN}
    exhausted = False
    for position, index in enumerate(indexes, start=1):
        item = items[index]
        if exhausted:
            route["note"] = ("第 %d/%d 题未送%s：本批自动重起预算已用完，显性失败。"
                             % (position, total, seat_label))
            logger.warning(route["note"])
            route["recognize_progress"] = {"phase": "vlm_local", "done": position,
                                           "total": total}
            _progress(on_progress, route)
            continue
        note = "正在将第 %d/%d 题交%s推理（首载 GGUF 较慢，单题最长等 15 分钟）..." % (
            position, total, seat_label)
        logger.info(note)
        route["note"] = note
        route["recognize_progress"] = {"phase": "vlm_local", "done": position,
                                       "total": total}
        _progress(on_progress, route)
        data = recognize_shared.item_image_bytes(item)
        if not data:
            continue
        outcome = await asyncio.to_thread(
            recognize_image_recovering, data, endpoint, kind="question",
            budget=budget, wait=VLM_LOCAL_WAIT_SECONDS)
        if isinstance(outcome.get("endpoint"), dict):
            endpoint = outcome["endpoint"]
        if (outcome.get("budget_exhausted")
                or outcome.get("fail_kind") == "restart_failed"
                or (is_restartable(outcome) and budget["left"] <= 0)):
            exhausted = True
        if not outcome.get("ok"):
            route["note"] = "第 %d/%d 题本地 VLM 没成功（%s），继续下一题。" % (
                position, total, str(outcome.get("detail") or "")[:120])
            route["recognize_progress"] = {"phase": "vlm_local", "done": position,
                                           "total": total}
            _progress(on_progress, route)
            continue
        # 本地 VLM 也是转写：答案来自图上印的，不是它自己算的。
        document = recognize_shared.document_from_ai(
            outcome["question"], item.get("question") or {}, task="ocr")
        document = recognize_shared.merge_local(document, item.get("question") or {})
        if recognize_shared.save_back(item, document, batch_id, "ingest.vlm_local"):
            filled_indexes.append(index)
    filled = len(filled_indexes)
    return {
        "ok": filled > 0,
        "attempted": total,
        "filled": filled,
        "filled_indexes": filled_indexes,
        "detail": "" if filled == total else ("只有 %d/%d 道回来了" % (filled, total)),
    }


def _progress(callback: Callable[[dict[str, Any]], None] | None,
              route: dict[str, Any]) -> None:
    if callback is None:
        return
    try:
        callback(route)
    except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
        pass