"""AI 整卷回填公共件：环境开关、提示词装载、模型调用、用量汇总。

提示词分块文件在 ``backend/ingest/prompts/``；JSON 只作模型调用中间格式，绝不
落成题库 JSON 文件。本模块只做纯配置/调用/记账，不碰批库与文件系统数据目录。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from ...ai.platform import center as ai_center
from ...ai.platform.client import OpenAICompatibleProvider
from ...ai.recognition import catalog as meta_catalog

logger = logging.getLogger(__name__)

STEP = "整卷回填·AI"
MODE_ENV = "JZO_WHOLE_BACKFILL_MODE"
CHUNK_SIZE_ENV = "JZO_WHOLE_AI_CHUNK_SIZE"
MAX_CHUNK_CHARS_ENV = "JZO_WHOLE_AI_CHUNK_CHARS"
CONCURRENCY_ENV = "JZO_WHOLE_AI_CONCURRENCY"
MAX_TOKENS_ENV = "JZO_WHOLE_AI_MAX_TOKENS"
KNOWLEDGE_LIMIT_ENV = "JZO_WHOLE_AI_KNOWLEDGE_LIMIT"
KNOWLEDGE_CHUNK_ENV = "JZO_WHOLE_AI_KNOWLEDGE_CHUNK"
DEFAULT_CHUNK_SIZE = 8
DEFAULT_MAX_CHUNK_CHARS = 26000
DEFAULT_CONCURRENCY = 3
DEFAULT_MAX_TOKENS = 32768
DEFAULT_KNOWLEDGE_LIMIT = 12
DEFAULT_KNOWLEDGE_CHUNK = 8
KNOWLEDGE_MAX_SELECT = 3
ATTEMPTS = 2
TYPES = ("single_choice", "multiple_choice", "fill_blank", "solution", "proof")
CHOICE_TYPES = ("single_choice", "multiple_choice")
TRUNCATED = frozenset({"length", "max_tokens", "truncated"})
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
# 题库引擎目录不可用时仍给一个固定模块短清单（与字典当前 10 个模块一致），
# 绝不把全量知识点塞进提取提示词；知识点始终由独立步骤从裁剪候选里选。
FALLBACK_MODULES = [
    {"code": "set_logic", "name": "集合与常用逻辑用语"},
    {"code": "function_derivative", "name": "函数与导数"},
    {"code": "trigonometry", "name": "三角函数与解三角形"},
    {"code": "plane_vector", "name": "平面向量"},
    {"code": "sequence", "name": "数列"},
    {"code": "inequality", "name": "等式与不等式"},
    {"code": "solid_geometry", "name": "立体几何"},
    {"code": "analytic_geometry", "name": "解析几何"},
    {"code": "probability_stats", "name": "计数原理与概率统计"},
    {"code": "complex_number", "name": "复数"},
]

def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return min(max(value, low), high)


def mode(explicit: str | None = None) -> str:
    """回填模式：ai（默认，AI 主回填）/ rule（旧本地规则）/ shadow（只观察）。"""
    raw = str(explicit if explicit is not None
              else os.environ.get(MODE_ENV) or "ai").strip().lower()
    if raw in ("rule", "local", "off", "0", "false"):
        return "rule"
    if raw in ("shadow", "dry", "observe"):
        return "shadow"
    return "ai"


def load_prompt(name: str) -> str:
    filename = name if name.endswith(".md") else name + ".md"
    return (PROMPTS_DIR / filename).read_text(encoding="utf-8")


def catalog_data(explicit: dict[str, Any] | None = None) -> dict[str, Any]:
    """读模块/难度/知识点候选目录；缺模块时退回固定短清单，知识点可为空。"""
    if isinstance(explicit, dict) and explicit:
        data = dict(explicit)
    else:
        try:
            data = meta_catalog.catalog(force=True)
        except Exception:  # noqa: BLE001 - 引擎未装/未启动时识别不能倒
            data = {}
        data = dict(data) if isinstance(data, dict) else {}
    modules = [row for row in (data.get("modules") or [])
               if isinstance(row, dict) and row.get("code")]
    if not modules:
        modules = [dict(row) for row in FALLBACK_MODULES]
    data["modules"] = modules
    return data


def _module_block(data: dict[str, Any]) -> str:
    rounds = [row for row in (data.get("modules") or []) if isinstance(row, dict)]
    lines = ["模块候选（module_code 只能从下列 code 中选；都不贴切就留空字符串）："]
    lines.extend("- %s：%s" % (row.get("code"), row.get("name") or "")
                 for row in rounds)
    return "\n".join(lines)


def system_prompt(*, include_meta: bool = False,
                  catalog: dict[str, Any] | None = None) -> str:
    """主提示词固定前置（缓存友好）；模块短清单与难度口径同一次装配后各块复用。"""
    data = catalog_data(catalog)
    text = load_prompt("whole_extract")
    text = text.replace("__DIFFICULTY_BLOCK__",
                        meta_catalog.difficulty_block(data) or "")
    text = text.replace("__MODULE_BLOCK__", _module_block(data))
    if include_meta:
        text += "\n\n" + load_prompt("whole_extract_meta")
    return text


def knowledge_system_prompt() -> str:
    """独立知识点步骤的固定系统提示词（缓存前缀友好，候选放在用户消息）。"""
    return load_prompt("whole_knowledge")


def user_message(snippet: str, numbers: list[int] | None = None,
                 label: str = "") -> str:
    header = "请处理下面这份试卷 Markdown 片段。答案与解析必须来自原文，不要自行解题。\n"
    if numbers:
        header += ("本次只输出以下题号（其余题号不要输出，也不要重新编号）："
                   + "、".join(str(n) for n in numbers) + "。\n")
    if label:
        header += "（来源批次：%s）\n" % label
    return (header + "\n<<<MARKDOWN_BEGIN>>>\n" + snippet
            + "\n<<<MARKDOWN_END>>>")


def _resolve_binding() -> Any | None:
    """整卷提取优先「解题」座位；没指派再借已配置的元数据 / OCR 座位。"""
    for task in ("solve", "meta", "ocr"):
        try:
            binding = ai_center.resolve_task(task)
        except Exception:  # noqa: BLE001 - 未配置/配置损坏都不能打断识别
            continue
        if getattr(binding, "is_configured", False):
            return binding
    return None


async def _call_model(binding: Any, system: str, user: str, spot: str,
                      semaphore: asyncio.Semaphore) -> dict[str, Any]:
    """单次模型调用；task=backfill 让运行日志能标成「整卷回填」。"""
    client = OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=600, label=binding.name)
    max_tokens = _env_int(MAX_TOKENS_ENV, DEFAULT_MAX_TOKENS, 1024, 32768)
    async with semaphore:
        return await client.chat_completion(
            system_prompt=system,
            user_message=user,
            temperature=0.1,
            max_tokens=max_tokens,
            task="backfill",
            spot=spot,
            reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""),
        )


def parse_questions(content: Any) -> tuple[list[dict[str, Any]], str]:
    """模型输出 → questions 列表；容忍代码块围栏与首尾说明，只认合法 JSON。"""
    text = str(content or "").strip()
    if text.startswith("```"):
        fenced = re.search(r"^```(?:json)?\s*([\s\S]*?)```\s*$", text, re.I)
        if fenced:
            text = fenced.group(1).strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    start, end = text.find("["), text.rfind("]")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except Exception:  # noqa: BLE001 - 继续试下一个候选
            continue
        if isinstance(data, dict) and isinstance(data.get("questions"), list):
            rows = [row for row in data["questions"] if isinstance(row, dict)]
            return rows, ""
        if isinstance(data, list):
            rows = [row for row in data if isinstance(row, dict)]
            return rows, ""
    return [], "JSON 解析失败"


def _usage_of(result: dict[str, Any]) -> dict[str, Any]:
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    cache = result.get("cache") if isinstance(result.get("cache"), dict) else {}

    def int_or_none(value: Any) -> int | None:
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    return {
        "prompt_tokens": int_or_none(usage.get("prompt_tokens")),
        "completion_tokens": int_or_none(usage.get("completion_tokens")),
        "cache_hit_tokens": int_or_none(cache.get("hit_tokens")),
        "cache_miss_tokens": int_or_none(cache.get("miss_tokens")),
    }


def summarize_usage(results: list[dict[str, Any]]) -> dict[str, Any]:
    """把每块回包 usage 汇总成 ``usage.tally_snapshot`` 同形结构。"""
    prompt = completion = hit = miss = 0
    prompt_known = completion_known = hit_known = miss_known = True
    unknown = cache_unknown = 0
    for result in results:
        one = _usage_of(result)
        if one["prompt_tokens"] is None and one["completion_tokens"] is None:
            unknown += 1
        if one["prompt_tokens"] is None:
            prompt_known = False
        else:
            prompt += one["prompt_tokens"]
        if one["completion_tokens"] is None:
            completion_known = False
        else:
            completion += one["completion_tokens"]
        if one["cache_hit_tokens"] is None and one["cache_miss_tokens"] is None:
            cache_unknown += 1
        if one["cache_hit_tokens"] is None:
            hit_known = False
        else:
            hit += one["cache_hit_tokens"]
        if one["cache_miss_tokens"] is None:
            miss_known = False
        else:
            miss += one["cache_miss_tokens"]
    calls = len(results)
    prompt_value = prompt if calls and prompt_known else (0 if calls == 0 else None)
    completion_value = completion if calls and completion_known else (
        0 if calls == 0 else None)
    total = (prompt_value + completion_value
             if prompt_value is not None and completion_value is not None else None)
    return {
        "calls": calls,
        "prompt_tokens": prompt_value,
        "completion_tokens": completion_value,
        "total_tokens": total,
        "cache_hit_tokens": hit if calls and hit_known else None,
        "cache_miss_tokens": miss if calls and miss_known else None,
        "usage_unknown_calls": unknown,
        "cache_unknown_calls": cache_unknown,
    }


def record_usage(route: dict[str, Any] | None, summary: dict[str, Any],
                 extra: dict[str, Any] | None = None) -> None:
    """写入 route.stats.ai_usage（与 `usage.tally_snapshot` 同形）和回填摘要。"""
    if not isinstance(route, dict):
        return
    stats = route.setdefault("stats", {})
    if not isinstance(stats, dict):
        route["stats"] = stats = {}
    stats["ai_usage"] = dict(summary)
    if extra:
        stats["ai_backfill"] = dict(extra)


