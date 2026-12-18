"""按难度选择思考档位：供应商档位阶梯是数据，难度映射是纯函数。

口径（2026-12-15 用户拍板）：
- L1、L2 用供应商的最低思考档位；
- 从 L3 起每升一档加一个思考档位，但永远不开最高档（L5 也只到次高档）；
- 供应商没登记阶梯（或没配档位）就不发厂商专属参数，绝不猜一个字段名。

当前题库账号的 DeepSeek-V4.1-Flash 走 ``reasoning_effort``，档位为
``low / high / max``；因此 L1、L2 → low，L3–L5 → high，永不发 max。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

DIFFICULTIES = ("L1", "L2", "L3", "L4", "L5")
# 供应商档位从低到高；最高档是保留档，不参与按难度映射。
PROVIDER_LADDERS: dict[str, tuple[str, ...]] = {
    "ygxnhzy": ("low", "high", "max"),
    "deepseek-v4": ("low", "high", "max"),
}
# 人工可选的思考档位能力表（与自动阶梯分开：官方 DeepSeek 只给选项，不自动开启）。
# 以后加 GPT / Claude 只需在表里追加一条规则。
OPTION_RULES: tuple[dict[str, Any], ...] = (
    {"hosts": ("ygxnhzy",), "models": ("deepseek-v4",),
     "options": ("low", "high", "max")},
    {"hosts": ("deepseek.com",), "models": ("deepseek-", "deepseek_"),
     "options": ("low", "high", "max")},
    {"hosts": (), "models": ("gpt-5", "gpt5", "o1", "o3", "o4"),
     "options": ("minimal", "low", "medium", "high")},
)


def ladder_for(base_url: str = "", model: str = "") -> tuple[str, ...]:
    """按当前账号端点/模型名查它实际提供的思考档位阶梯；不认识返回空元组。"""
    host = (urlparse(str(base_url or "")).hostname or "").lower()
    model_key = str(model or "").strip().lower()
    for marker, ladder in PROVIDER_LADDERS.items():
        if marker in host or marker in model_key:
            return ladder
    return ()


def _model_matches(marker: str, model_key: str) -> bool:
    if marker in ("o1", "o3", "o4"):
        return re.search(r"(?:^|[-_/])" + marker + r"(?:$|[-_/])", model_key) is not None
    return marker in model_key


def options_for(base_url: str = "", model: str = "") -> list[str]:
    """已知厂商/模型的人工档位选项；未知返回空列表（不猜字段也不猜档位）。"""
    host = (urlparse(str(base_url or "")).hostname or "").lower()
    model_key = str(model or "").strip().lower()
    # 模型族比端点更具体：同一代理换模型时，GPT 仍拿到 GPT 档位。
    for rule in OPTION_RULES:
        models = rule.get("models") or ()
        if any(_model_matches(str(marker).lower(), model_key) for marker in models):
            return list(rule.get("options") or ())
    for rule in OPTION_RULES:
        hosts = rule.get("hosts") or ()
        if any(str(marker).lower() in host for marker in hosts):
            return list(rule.get("options") or ())
    return []


def merge_options(base_url: str = "", model: str = "",
                  extra: Any = ()) -> list[str]:
    """内置能力表 ∪ 厂商 /models 附带档位；远端字段只做补充，不覆盖内置顺序。"""
    merged = options_for(base_url, model)
    for item in extra if isinstance(extra, (list, tuple)) else ():
        text = normalize_effort(item)
        if text and text not in merged:
            merged.append(text)
    return merged


def normalize_effort(value: Any) -> str:
    """显式档位：空串 / auto / off 都视为自动（返回空串），其余原样返回。"""
    text = str(value or "").strip()
    if not text or text.casefold() in ("auto", "off"):
        return ""
    return text


def difficulty_index(value: Any) -> int | None:
    """L1–L5 → 1–5；认不出返回 None。"""
    text = str(value or "").strip().upper()
    if text in DIFFICULTIES:
        return DIFFICULTIES.index(text) + 1
    return None


def effort_for_difficulty(difficulty: Any, ladder: tuple[str, ...]) -> str:
    """难度 → 思考档位。

    L1、L2 都是 0 步（最低档）；L3 加 1 步，L4 再加 1 步，L5 也最多走到
    次高档（``len(ladder) - 2``）。未知难度按 L1 处理，不因兜底多烧思考 token。
    """
    if not ladder:
        return ""
    index = difficulty_index(difficulty) or 1
    step = max(0, index - 2)
    ceiling = max(0, len(ladder) - 2)
    return ladder[min(step, ceiling, len(ladder) - 1)]


def payload_fields(base_url: str = "", model: str = "",
                   difficulty: Any = "", effort: Any = "") -> dict[str, str]:
    """真正塞进 chat/completions 请求体的思考参数。

    显式档位（非空且非 auto/off）优先；否则按难度走原有供应商阶梯。
    既没有显式档位也没有难度时不发参数（兼容旧调用）。
    """
    explicit = normalize_effort(effort)
    if explicit:
        return {"reasoning_effort": explicit}
    if not str(difficulty or "").strip():
        return {}
    ladder = ladder_for(base_url, model)
    mapped = effort_for_difficulty(difficulty, ladder)
    if not mapped:
        return {}
    return {"reasoning_effort": mapped}


__all__ = [
    "DIFFICULTIES",
    "OPTION_RULES",
    "PROVIDER_LADDERS",
    "difficulty_index",
    "effort_for_difficulty",
    "ladder_for",
    "merge_options",
    "normalize_effort",
    "options_for",
    "payload_fields",
]
