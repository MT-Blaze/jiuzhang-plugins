"""原页证据复核的单次视觉调用封装（可注入客户端，便于单测）。

绑定仍走现有 AI 配置中心 ``resolve_task("ocr")`` 的「视觉识别(OCR)」座位，
调用走 ``OpenAICompatibleProvider.chat_completion``，用量由 provider 自动记账
（task=evidence_review，标签「原页复核」）。本模块只返回解析后的结论，
不写库、不改题目；失败由调用方优雅降级为 skipped。
"""

from __future__ import annotations

from typing import Any

from ...ai.platform.client import OpenAICompatibleProvider
from . import prompt as evidence_prompt

DEFAULT_TIMEOUT = 90
MAX_TOKENS = 1200


def build_client(binding: Any, *, timeout: int = DEFAULT_TIMEOUT) -> Any:
    return OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=timeout, label=binding.name)


async def review_finding(finding: dict[str, Any], images: list[str], *,
                         client: Any = None, binding: Any = None,
                         timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """视觉模型复核一条疑点；返回 ``{ok, parsed, raw, finish_reason, error}``。"""
    if client is None:
        if binding is None or not getattr(binding, "is_configured", False):
            return {"ok": False, "parsed": None, "raw": "", "finish_reason": "",
                    "error": "视觉模型未配置"}
        client = build_client(binding, timeout=timeout)
    if not images:
        return {"ok": False, "parsed": None, "raw": "", "finish_reason": "",
                "error": "没有可送审的原页裁剪图"}
    user_message = evidence_prompt.build_user_message(finding, len(images))
    spot = "第%s题" % (str(finding.get("question_no") or "?"))
    try:
        result = await client.chat_completion(
            system_prompt=evidence_prompt.SYSTEM_PROMPT,
            user_message=user_message,
            temperature=0.0, max_tokens=MAX_TOKENS, images=images,
            task="evidence_review", spot=spot)
    except Exception as exc:  # noqa: BLE001 - 单次失败由调用方降级，不炸整批
        return {"ok": False, "parsed": None, "raw": "", "finish_reason": "",
                "error": str(exc)[:300] or type(exc).__name__}
    content = str((result or {}).get("content") or "")
    finish = str((result or {}).get("finish_reason") or "").strip().lower()
    parsed = evidence_prompt.parse_response(content)
    if parsed is None:
        return {"ok": False, "parsed": None, "raw": content, "finish_reason": finish,
                "error": "模型返回不是合法复核 JSON" + ("（输出被截断）"
                                                      if finish in ("length", "max_tokens") else "")}
    return {"ok": True, "parsed": parsed, "raw": content,
            "finish_reason": finish, "error": ""}
