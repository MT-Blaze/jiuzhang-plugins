"""OpenAI 兼容的大模型客户端（Provider 实现）。

配置一律来自 ``app.core.ai.providers`` 的注册表（密钥只走环境变量 / 仓库根 .env）；
配置档缺席密钥时自动降级为 Mock 实现，保证前端不挂。
遵循 STACK §1.4 缓存友好原则：系统提示词固定前置，可变内容仅追加尾部。

使用标准库 urllib 实现 HTTP 请求，不引入额外依赖。
"""

from __future__ import annotations

import asyncio
import os
import re
import time
import urllib.request
import urllib.error
from typing import Any
from urllib.parse import urlparse

from jzo_plugin_sdk import wire
from .. import providers
from . import reasoning
from . import usage as ai_usage
from .provider import AIProvider

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_TIMEOUT_SECONDS = 30


def _timeout_from_env() -> int:
    """``JZO_AI_TIMEOUT_SECONDS`` 是用户自己写进 .env 的，写坏了不能让应用在导入期就起不来。"""
    raw = str(os.environ.get("JZO_AI_TIMEOUT_SECONDS") or "").strip()
    seconds = int(raw) if raw.isdigit() else 0
    return seconds if 0 < seconds <= 600 else DEFAULT_TIMEOUT_SECONDS


AI_TIMEOUT = _timeout_from_env()


def build_chat_payload(
    target_model: str,
    system_prompt: str,
    user_part: dict[str, Any],
    temperature: float,
    max_tokens: int | None = None,
    stream: bool = False,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    *,
    base_url: str = "",
    reasoning_difficulty: str = "",
    reasoning_effort: str = "",
) -> dict[str, Any]:
    """纯函数拼 chat/completions 请求体；显式思考档位优先，否则按供应商阶梯。"""
    payload: dict[str, Any] = {
        "model": target_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            user_part,
        ],
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if stream:
        payload["stream"] = True
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"
    payload.update(reasoning.payload_fields(
        base_url, target_model, reasoning_difficulty, reasoning_effort))
    return payload


def _log_usage(task: str, model: str, usage: Any, started: float,
               max_tokens: int | None, finish_reason: str, *,
               error: str = "", mock: bool = False, note: str = "",
               spot: str = "") -> None:
    """一次真实调用的收尾记账：时长从这里量的才是这次请求的真实耗时。

    「note」落在一行末尾（如「DeepSeek @ api.deepseek.com」）：三个座位可能同名，
    只靠模型名分不清是谁掏的钱，账号与端点必须跟着每一行走。
    """
    ai_usage.record(
        task, model or "", usage,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        max_tokens=max_tokens, finish_reason=finish_reason,
        error=error, mock=mock, note=note, spot=spot,
    )


class OpenAICompatibleProvider(AIProvider):
    """OpenAI 兼容格式的 Provider 实现。"""

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "",
        default_model: str = "",
        timeout: int | None = None,
        label: str = "openai-compatible",
    ):
        self._api_key = (api_key or "").strip()
        self._base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self._default_model = default_model
        self._label = label
        self._timeout = timeout or AI_TIMEOUT
        self._mock_mode = not bool(self._api_key)

    @property
    def provider_name(self) -> str:
        return self._label if not self._mock_mode else "mock"

    @property
    def is_mock(self) -> bool:
        return self._mock_mode

    async def chat_completion(
        self,
        system_prompt: str,
        user_message: str,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stream: bool = False,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        images: list[str] | None = None,
        task: str = "",
        note: str = "",
        spot: str = "",
        reasoning_difficulty: str = "",
        reasoning_effort: str = "",
    ) -> dict[str, Any]:
        """调用大模型完成对话。

        Args:
            system_prompt: 固定系统提示词（缓存友好前缀）。
            user_message: 用户输入或上下文变量部分。
            model: 可选覆盖模型名，默认取配置值。
            temperature: 采样温度，0-2。
            max_tokens: 最大输出 token 数。
            stream: 是否流式响应（当前版本不支持，保留接口）。
            tools: OpenAI Function Calling 工具定义数组。
            tool_choice: ``"auto"`` / ``"none"`` 或指定函数。
            images: 可选图片（data URL 或 http(s) URL）；给了就按视觉请求发。
            task: 任务位（ocr / layout / answer_page / solve / meta / mineru / refine），
                只用于运行日志标签——三种解析调用靠它区分。
            note: 追加进日志尾部的说明（如「旧注册表回退」）；「账号 @ 端点」总在它前面。
            spot: 这次调用的定位（「第 3 页」/「第 5 题」），紧跟标签打在日志里。
            reasoning_difficulty: 题目难度 L1–L5；按供应商实际思考档位阶梯映射后
                写入请求体（不认识的供应商不发专属参数）。
            reasoning_effort: 人工指定的思考档位；非空且非 auto/off 时覆盖自动映射。

        Returns:
            {
                "content": "<模型输出文本>",
                "tool_calls": [{"id", "type", "function": {"name", "arguments"}}],
                "usage": {"prompt_tokens": N, "completion_tokens": M},
                "finish_reason": "stop" | "length" | ...,
                "model": "<实际使用模型>",
                "mock": true|false
            }

        finish_reason 原样透传服务端字段：length 表示输出撞到 max_tokens 被截断，
        调用方据此重试或报错，绝不把半截内容当成完整答案。

        Raises:
            urllib.error.HTTPError: 当非 Mock 模式且请求失败时。
        """
        # 三个座位可能都叫 deepseek-flash：日志必须带「账号 @ 端点」才分得清是谁。
        log_note = "%s @ %s" % (self._label, urlparse(self._base_url).netloc)
        if note:
            log_note += " · " + note

        if self._mock_mode:
            started = time.monotonic()
            mock_result = _mock_chat(system_prompt, user_message)
            # Mock 不是真实调用：token 一律不编（日志写 —），但「这次没出网」必须留痕。
            _log_usage(task, mock_result.get("model") or "mock", None, started,
                       max_tokens, "", mock=True, note=log_note, spot=spot)
            return mock_result

        target_model = model or self._default_model
        if not target_model:
            raise ValueError(f"Provider「{self._label}」未配置模型名（检查对应 *_MODEL 环境变量）。")
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        if images:
            # 视觉请求：用户消息改成「文字 + 图片」的内容数组。
            # 不给图片的老调用方不受影响——这条分支只在显式传了图时才走。
            content: Any = [{"type": "text", "text": user_message}]
            for image in images:
                content.append({"type": "image_url", "image_url": {"url": str(image)}})
            user_part: Any = {"role": "user", "content": content}
        else:
            user_part = {"role": "user", "content": user_message}
        payload = build_chat_payload(
            target_model, system_prompt, user_part, temperature,
            max_tokens=max_tokens, stream=stream, tools=tools,
            tool_choice=tool_choice, base_url=self._base_url,
            reasoning_difficulty=reasoning_difficulty,
            reasoning_effort=reasoning_effort)

        data = wire.dumps(payload).encode("utf-8")

        def _post() -> Any:
            request = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return wire.loads(response.read().decode("utf-8"))

        started = time.monotonic()
        try:
            # urllib 是阻塞 IO：模型响应动辄十几秒，直接调用会把事件循环按住，
            # 底座其他页面（含正在录题的插件）一起卡死。PLUGIN_SPEC §下载约束同口径。
            result = await asyncio.to_thread(_post)
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            exc.close()
            # 非 2xx 也记一条：失败原因进面板，已消耗的 token 拿不到就写 —。
            _log_usage(task, target_model, None, started, max_tokens, "",
                       error=f"AI API error {exc.code}: {error_body}", note=log_note,
                       spot=spot)
            raise RuntimeError(f"AI API error {exc.code}: {error_body}") from exc
        except Exception as exc:  # noqa: BLE001 - 超时/断网同样要留一条失败账
            _log_usage(task, target_model, None, started, max_tokens, "",
                       error=f"模型调用失败：{exc}", note=log_note, spot=spot)
            raise

        choices = result.get("choices")
        # 内容被服务端拦下时 OpenAI 兼容口会回 "choices": []，裸下标是 IndexError。
        choice = choices[0] if isinstance(choices, list) and choices else {}
        message = choice.get("message", {})
        usage = result.get("usage", {})
        # 截断只能靠 finish_reason 认：content 永远是非空字符串，光看它分不出「写完了」与「被砍断」。
        finish_reason = str(choice.get("finish_reason") or "").strip().lower()

        tool_calls: list[dict[str, Any]] = []
        for call in message.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            function = call.get("function") or {}
            if not isinstance(function, dict) or not function.get("name"):
                continue
            tool_calls.append(
                {
                    "id": str(call.get("id") or ""),
                    "type": "function",
                    "function": {
                        "name": str(function.get("name")),
                        "arguments": function.get("arguments") or "{}",
                    },
                }
            )

        if not isinstance(usage, dict):
            usage = {}
        hit, miss = ai_usage.cache_tokens(usage)
        _log_usage(task, result.get("model", target_model), usage, started,
                   max_tokens, finish_reason,
                   # 空 choices 说明内容被服务端拦下：这次调用成功计费但没产出，要写明。
                   error="" if choices else "服务端没有返回任何 choice（内容可能被拦下）",
                   note=log_note, spot=spot)
        return {
            "content": message.get("content") or "",
            "tool_calls": tool_calls,
            "usage": {
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
            },
            # 缓存统计单独一格：DeepSeek 回 hit/miss，其它家不回就是 None（日志写「缓存 —」）。
            "cache": {"hit_tokens": hit, "miss_tokens": miss},
            "finish_reason": finish_reason,
            "model": result.get("model", target_model),
            "mock": False,
        }


# --- Provider resolution (active profile wins at call time) ---
def get_client(name: str | None = None) -> OpenAICompatibleProvider:
    """按注册表配置档构造客户端；``name`` 为 None 时取当前活跃档。"""
    if name is None:
        profile = providers.active_profile()
    else:
        profile = providers.registry()[name]
    configured = profile.is_configured
    return OpenAICompatibleProvider(
        api_key=profile.api_key if configured else "",
        base_url=profile.base_url or DEFAULT_BASE_URL,
        default_model=profile.model,
        label=profile.name,
    )


async def chat_completion(
    system_prompt: str,
    user_message: str,
    model: str | None = None,
    temperature: float = 0.7,
    max_tokens: int | None = None,
    stream: bool = False,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    images: list[str] | None = None,
    task: str = "",
    note: str = "",
    spot: str = "",
    reasoning_difficulty: str = "",
    reasoning_effort: str = "",
) -> dict[str, Any]:
    """向后兼容的模块级函数，委托给当前活跃 Provider。"""
    return await get_client().chat_completion(
        system_prompt,
        user_message,
        model,
        temperature,
        max_tokens,
        stream,
        tools=tools,
        tool_choice=tool_choice,
        images=images,
        task=task,
        note=note,
        spot=spot,
        reasoning_difficulty=reasoning_difficulty,
        reasoning_effort=reasoning_effort,
    )


_PANEL_ROW_RE = re.compile(
    r"^- ([a-z][a-z0-9_]{0,15})（([^）]{1,24})）：可选 ([^；]+)；", re.M
)
_PANEL_CHANGE_RE = re.compile(r"(改成|改为|调成|换成|切到|换到|调整为)")
_PANEL_GRADE_RE = re.compile(r"(高一|高二|高三)")


def _mock_panel_params(system_prompt: str, user_message: str) -> dict[str, Any] | None:
    """Mock 也认右侧面板：用户点名面板里的可选值时，返回 update_params。

    双向操控不能只在真实模型下可验——缺密钥降级时链路必须照样走得通。
    """
    if "## 右侧插件面板" not in system_prompt:
        return None
    if not _PANEL_CHANGE_RE.search(user_message):
        return None
    if not _PANEL_GRADE_RE.search(user_message) and not re.search(
        r"(基础|中档|压轴|新定义|全部)", user_message
    ):
        return None
    labels: dict[str, str] = {}
    params: dict[str, str] = {}
    for row in _PANEL_ROW_RE.finditer(system_prompt):
        key, label, options_text = row.group(1), row.group(2), row.group(3)
        labels[key] = label
        for option in [item.strip() for item in options_text.split("/") if item.strip()]:
            if option != "全部" and option in user_message:
                params[key] = option
    if not params:
        return None
    described = "、".join(
        "%s「%s」" % (labels.get(key, key), value) for key, value in sorted(params.items())
    )
    return {
        "action": "update_params",
        "params": params,
        "message": "[Mock] 好，右侧面板已切到：" + described + "。",
    }


def _mock_chat(system_prompt: str, user_message: str) -> dict[str, Any]:
    """Mock 实现：返回预设假数据，保持接口签名一致。"""
    lower_msg = user_message.lower()

    # 学校字典补全（军令 #28）：缺密钥时也要能走通「建议 → 老师确认 → 建档」。
    if "名称补全助手" in system_prompt:
        matched = re.search(r"简称：(.+)", user_message)
        short = matched.group(1).strip() if matched else ""
        known = {
            "师大附中": "哈尔滨师范大学附属中学",
            "哈三中": "哈尔滨市第三中学校",
            "哈师大附中": "哈尔滨师范大学附属中学",
        }
        full = known.get(short, f"{short}（Mock 补全，请老师确认）" if short else "")
        content = wire.dumps(
            {"full_name": full, "confidence": 0.42 if short else 0.0},
            ensure_ascii=False,
        )
        return {
            "content": content,
            "tool_calls": [],
            "usage": {"prompt_tokens": len(system_prompt) // 4,
                      "completion_tokens": len(content) // 4},
            "model": "mock-agent-v1",
            "mock": True,
        }

    # Split agent: return question list directly。
    # 只认拆题 Agent 的专属前缀：对话提示词里含 "split_paper" 动作名，
    # 用 "split" 子串判断会把普通对话误当成拆题。
    if "拆题专家" in system_prompt:
        content = wire.dumps(
            [
                {
                    "id": "q1",
                    "type": "single_choice",
                    "stem": "已知集合 $A=\\{x \\mid x^2 - 3x + 2 = 0\\}$，则 $A$ 的元素个数为（  ）",
                    "options": {"A": "$0$", "B": "$1$", "C": "$2$", "D": "$3$"},
                    "answer": "C",
                    "difficulty": "L1",
                },
                {
                    "id": "q2",
                    "type": "fill_blank",
                    "stem": "若函数 $f(x) = \\ln(x+1)$，则 $f'(0) = $ ______。",
                    "answer": "$1$",
                    "difficulty": "L2",
                },
            ],
            ensure_ascii=False,
        )
    # Review agent: return quality checks
    elif "审题质检" in system_prompt or "review" in system_prompt.lower():
        content = wire.dumps(
            {
                "checks": [
                    {"field": "answer", "status": "pass"},
                    {"field": "solution", "status": "warning", "detail": "解析略简"},
                ],
                "overall_score": 4,
                "note": "[Mock] 模拟审题质检",
            },
            ensure_ascii=False,
        )
    # Chat agent: return action based on keywords
    elif (panel_params := _mock_panel_params(system_prompt, user_message)) is not None:
        content = wire.dumps(panel_params, ensure_ascii=False)
    elif "拆分" in user_message or "split" in lower_msg:
        content = wire.dumps(
            {
                "action": "split_paper",
                "page_range": [3, 5],
                "note": "[Mock] 模拟拆题指令解析",
            },
            ensure_ascii=False,
        )
    elif "审题" in user_message or "review" in lower_msg:
        content = wire.dumps(
            {
                "checks": [
                    {"field": "answer", "status": "pass"},
                    {"field": "solution", "status": "warning", "detail": "解析略简"},
                ],
                "overall_score": 4,
                "note": "[Mock] 模拟审题质检",
            },
            ensure_ascii=False,
        )
    else:
        content = wire.dumps(
            {
                "action": "clarify",
                "question": "请明确您的具体需求？",
                "note": "[Mock] 未识别到明确指令",
            },
            ensure_ascii=False,
        )

    return {
        "content": content,
        "tool_calls": [],
        "usage": {"prompt_tokens": len(system_prompt) // 4, "completion_tokens": len(content) // 4},
        "model": "mock-agent-v1",
        "mock": True,
    }
