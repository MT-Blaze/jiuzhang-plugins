"""按难度选择思考档位：供应商档位阶梯是数据，难度映射是纯函数。

口径（2026-12-15 用户拍板）：
- L1、L2 用供应商的最低思考档位；
- 从 L3 起每升一档加一个思考档位，但永远不开最高档（L5 也只到次高档）；
- 供应商没登记阶梯（或没配档位）就不发厂商专属参数，绝不猜一个字段名。

当前题库账号的 DeepSeek-V4.1-Flash 走 ``reasoning_effort``，档位为
``low / high / max``；因此 L1、L2 → low，L3–L5 → high，永不发 max。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

DIFFICULTIES = ("L1", "L2", "L3", "L4", "L5")
# 供应商档位从低到高；最高档是保留档，不参与按难度映射。
PROVIDER_LADDERS: dict[str, tuple[str, ...]] = {
    "ygxnhzy": ("low", "high", "max"),
    "deepseek-v4": ("low", "high", "max"),
}


def ladder_for(base_url: str = "", model: str = "") -> tuple[str, ...]:
    """按当前账号端点/模型名查它实际提供的思考档位阶梯；不认识返回空元组。"""
    host = (urlparse(str(base_url or "")).hostname or "").lower()
    model_key = str(model or "").strip().lower()
    for marker, ladder in PROVIDER_LADDERS.items():
        if marker in host or marker in model_key:
            return ladder
    return ()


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
                   difficulty: Any = "") -> dict[str, str]:
    """真正塞进 chat/completions 请求体的思考参数；不认识账号返回空对象。"""
    ladder = ladder_for(base_url, model)
    effort = effort_for_difficulty(difficulty, ladder)
    if not effort:
        return {}
    return {"reasoning_effort": effort}


__all__ = [
    "DIFFICULTIES",
    "PROVIDER_LADDERS",
    "difficulty_index",
    "effort_for_difficulty",
    "ladder_for",
    "payload_fields",
]
