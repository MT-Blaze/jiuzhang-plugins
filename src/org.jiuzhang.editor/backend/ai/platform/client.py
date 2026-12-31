'OpenAI 兼容的大模型客户端（Provider 实现）。'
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
def _apply_disable_thinking(payload: dict[str, Any], base_url: str,
                            target_model: str) -> dict[str, Any]:
    """按厂商/模型约定关闭思考（结构化整卷解析用）；未知端点不猜字段。"""
    model_key = str(target_model or "").strip().lower()
    host = (urlparse(str(base_url or "")).hostname or "").lower()
    mentions_deepseek = "deepseek" in model_key or "deepseek" in host
    legacy_deepseek = model_key in ("deepseek-chat", "deepseek-reasoner")
    if any(marker in host for marker in ("aliyuncs", "dashscope", "bailian",
                                        "siliconflow")):
        payload["enable_thinking"] = False
    elif mentions_deepseek and not legacy_deepseek:
        payload["thinking"] = {"type": "disabled"}
    elif "qwen" in model_key:
        payload["enable_thinking"] = False
    payload.pop("reasoning_effort", None)
    return payload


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
    response_format: dict[str, Any] | None = None,
    disable_thinking: bool = False,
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
    if response_format:
        payload["response_format"] = dict(response_format)
    payload.update(reasoning.payload_fields(
        base_url, target_model, reasoning_difficulty, reasoning_effort))
    if disable_thinking:
        payload = _apply_disable_thinking(payload, base_url, target_model)
    return payload
def _log_usage(task: str, model: str, usage: Any, started: float,
               max_tokens: int | None, finish_reason: str, *,
               error: str = "", mock: bool = False, note: str = "",
               spot: str = "") -> None:
    '一次真实调用的收尾记账：时长从这里量的才是这次请求的真实耗时。'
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
        response_format: dict[str, Any] | None = None,
        disable_thinking: bool = False,
    ) -> dict[str, Any]:
        '调用大模型完成对话。'
        log_note = "%s @ %s" % (self._label, urlparse(self._base_url).netloc)
        if note:
            log_note += " · " + note
        if self._mock_mode:
            started = time.monotonic()
            mock_result = _mock_chat(system_prompt, user_message)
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
            reasoning_effort=reasoning_effort,
            response_format=response_format, disable_thinking=disable_thinking)
        data = wire.dumps(payload).encode("utf-8")
        def _post() -> Any:
            request = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return wire.loads(response.read().decode("utf-8"))
        started = time.monotonic()
        try:
            result = await asyncio.to_thread(_post)
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            exc.close()
            _log_usage(task, target_model, None, started, max_tokens, "",
                       error=f"AI API error {exc.code}: {error_body}", note=log_note,
                       spot=spot)
            raise RuntimeError(f"AI API error {exc.code}: {error_body}") from exc
        except Exception as exc:  # noqa: BLE001 - 超时/断网同样要留一条失败账
            _log_usage(task, target_model, None, started, max_tokens, "",
                       error=f"模型调用失败：{exc}", note=log_note, spot=spot)
            raise
        choices = result.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else {}
        message = choice.get("message", {})
        usage = result.get("usage", {})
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
                   error="" if choices else "服务端没有返回任何 choice（内容可能被拦下）",
                   note=log_note, spot=spot)
        return {
            "content": message.get("content") or "",
            "tool_calls": tool_calls,
            "usage": {
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
            },
            "cache": {"hit_tokens": hit, "miss_tokens": miss},
            "finish_reason": finish_reason,
            "model": result.get("model", target_model),
            "mock": False,
        }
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
    response_format: dict[str, Any] | None = None,
    disable_thinking: bool = False,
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
        response_format=response_format,
        disable_thinking=disable_thinking,
    )
_PANEL_ROW_RE = re.compile(
    r"^- ([a-z][a-z0-9_]{0,15})（([^）]{1,24})）：可选 ([^；]+)；", re.M
)
_PANEL_CHANGE_RE = re.compile(r"(改成|改为|调成|换成|切到|换到|调整为)")
_PANEL_GRADE_RE = re.compile(r"(高一|高二|高三)")
def _mock_panel_params(system_prompt: str, user_message: str) -> dict[str, Any] | None:
    'Mock 也认右侧面板：用户点名面板里的可选值时，返回 update_params。'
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
