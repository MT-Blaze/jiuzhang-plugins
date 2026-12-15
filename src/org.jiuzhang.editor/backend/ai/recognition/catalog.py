"""AI 元数据候选目录：模块 / 知识点（带所属模块）/ 难度判定口径。

真源是题库引擎 ``bank.provider.ai_meta_catalog``（字典控制台改名或改分档后，
引擎侧 60 秒缓存失效）；引擎暂不可用时退回内置的难度五档口径，模块与知识点
候选为空——识别照常进行，不会因为字典缺席把录题链路带崩。
"""

from __future__ import annotations

import re
import time
from typing import Any

from jzo_plugin_sdk import backends as backend_client

KNOWLEDGE_SEND_LIMIT = 12
_CACHE_TTL_SECONDS = 30.0
_CACHE: dict[str, Any] = {"at": 0.0, "data": None}

# 与 bank_engine/seeds/dictionaries.py 一致；只在引擎目录读不到时兜底。
FALLBACK_DIFFICULTIES: list[dict[str, str]] = [
    {
        "code": "L1", "name": "概念理解",
        "description": "考查定义、定理、符号含义的辨析与判断；只需回忆或一步代入，不涉及运算推理。",
        "ai_prompt": "判定标准：只要求辨析、判断或直接回忆概念（定义、定理、符号含义），无需多步计算。正例：判断函数奇偶性、判断命题真假。反例：求单调区间应判 L3。property_count=0。",
    },
    {
        "code": "L2", "name": "规范熟练",
        "description": "套用基本公式或法则做标准计算、化简、求解；步骤固定可复现，失分点在运算准确与书写规范。",
        "ai_prompt": "判定标准：有明确公式、法则、定理可直接套用，解法标准、步骤固定，不需要在多个性质间选择或转化。正例：余弦定理求第三边、解一元二次方程。反例：需讨论参数范围应判 L4。property_count≤1 且 cross_section=false。",
    },
    {
        "code": "L3", "name": "性质应用",
        "description": "在同一节内调用性质、定理解决常规问题（≤2 个性质，不跨节）；关键是选出该用哪条性质。",
        "ai_prompt": "判定标准：同一节内调用 1–2 个性质/定理解决常规问题，需要判断该用哪条性质，但不跨节。正例：用导数符号判单调区间、用正弦定理求边。反例：三角函数性质与不等式结合求范围应判 L4。property_count=1–2 且 cross_section=false。",
    },
    {
        "code": "L4", "name": "综合迁移",
        "description": "跨节或跨知识点，需串联 ≥2 个模型并多次转化；换个包装仍要认出本质模型。",
        "ai_prompt": "判定标准：跨节或跨知识点，或同一节内需串联 ≥3 个性质，需要转化、构造辅助量或多次推理。正例：三角恒等变换+解三角形+求范围；数列+不等式放缩。反例：单点直接套公式应判 L2/L3。cross_section=true 或 property_count≥3。",
    },
    {
        "code": "L5", "name": "融合创新",
        "description": "新定义、新结构或强构造性问题；无现成公式可套，需现场建立概念或自行构造推理路径。",
        "ai_prompt": "判定标准：出现题目自定义的新定义、新运算、新结构，且不是换个字母套旧公式；需现场建立判定或自行构造证明。正例：定义新运算、新数列并求性质。反例：符号包装型新定义应判 L2/L3 并记 new_definition=symbolic。new_definition=structural。",
    },
]


def catalog(*, force: bool = False) -> dict[str, Any]:
    """读 AI 元数据目录；30 秒进程内缓存，引擎不可用时回空目录（不抛异常）。"""
    now = time.monotonic()
    cached = _CACHE.get("data")
    if not force and isinstance(cached, dict) and now - float(_CACHE.get("at") or 0) < _CACHE_TTL_SECONDS:
        return cached
    try:
        data = backend_client.call("bank.provider", "ai_meta_catalog")
    except Exception:  # noqa: BLE001 - 引擎未装/未启动时识别不能倒
        data = {}
    result = data if isinstance(data, dict) else {}
    if result:
        _CACHE["data"] = result
        _CACHE["at"] = now
    return result


def difficulty_rows(catalog_data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    data = catalog_data if isinstance(catalog_data, dict) else {}
    rows = [row for row in (data.get("difficulties") or []) if isinstance(row, dict) and row.get("code")]
    return rows or FALLBACK_DIFFICULTIES


def difficulty_block(catalog_data: dict[str, Any] | None = None) -> str:
    """难度判定口径（字典 description + ai_prompt），注入识别/解题提示词。"""
    lines = ["难度分档标准（字典口径，必须严格执行）："]
    for row in difficulty_rows(catalog_data):
        code = str(row.get("code") or "").strip()
        name = str(row.get("name") or "").strip()
        desc = str(row.get("description") or "").strip()
        detail = str(row.get("ai_prompt") or "").strip()
        line = f"- {code} {name}：{desc}".rstrip()
        if detail:
            line += " 判定细则：" + detail
        lines.append(line)
    lines.append(
        "判定要求：先想清楚这道题真正考什么、需要串联几个性质/知识点、是否跨节、"
        "是否需要参数讨论或构造转化，再落一档；不要因为题目出现在前面就判低档，"
        "也不要因为计算长就判高档。必须同时输出 difficulty_reason 说明依据。"
    )
    return "\n".join(lines)


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _bigrams(value: str) -> list[str]:
    clean = re.sub(r"\s+", "", value.lower())
    return [clean[index:index + 2] for index in range(max(0, len(clean) - 1))]


def _normalized_points(rows: Any) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        point_id = str(row.get("id") or row.get("point_id") or row.get("code") or "").strip()[:64]
        code = str(row.get("code") or row.get("id") or "").strip()[:64]
        name = str(row.get("name") or "").strip()[:80]
        if not point_id or not (code or name) or point_id.lower() in seen:
            continue
        seen.add(point_id.lower())
        modules = row.get("module_codes") if isinstance(row.get("module_codes"), list) else []
        out.append({
            "id": point_id,
            "code": code,
            "name": name or code or point_id,
            "module_codes": [str(each).strip()[:64] for each in modules if str(each or "").strip()],
        })
    return out


def select_knowledge(stem: Any, rows: Any, limit: int = KNOWLEDGE_SEND_LIMIT) -> list[dict[str, Any]]:
    """按题干与知识点名称的二元组重合挑最多 limit 个候选（与前端同口径）。"""
    pool = _normalized_points(rows)
    if not pool:
        return []
    haystack = re.sub(r"\s+", "", _text(stem).lower())
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for order, row in enumerate(pool):
        name = re.sub(r"\s+", "", str(row.get("name") or "").lower())
        score = 100 if len(name) >= 2 and name in haystack else 0
        for gram in _bigrams(name):
            if gram in haystack:
                score += 1
        scored.append((-score, order, row))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored[:max(1, int(limit))]]


def enrich_context(context: Any, catalog_data: dict[str, Any] | None = None,
                   limit: int = KNOWLEDGE_SEND_LIMIT) -> dict[str, Any]:
    """补齐识别上下文里的模块与知识点候选（已有候选不覆盖）。"""
    data = catalog_data if isinstance(catalog_data, dict) else catalog()
    ctx = dict(context) if isinstance(context, dict) else {}
    modules = [row for row in (data.get("modules") or []) if isinstance(row, dict) and row.get("code")]
    if modules and not ctx.get("modules"):
        ctx["modules"] = [{"code": str(row["code"]), "name": str(row.get("name") or row["code"])}
                          for row in modules]
    points = data.get("knowledge_points") or []
    if points and not ctx.get("knowledge_points"):
        ctx["knowledge_points"] = select_knowledge(ctx.get("stem") or "", points, limit)
    elif points and isinstance(ctx.get("knowledge_points"), list):
        # 前端发来的候选只带 id/code/name；词典在引擎侧，补回 module_codes 供归一与
        # 「由知识点自动带出模块」使用（发给模型的 payload 会再剥掉）。
        by_key: dict[str, list[str]] = {}
        for row in _normalized_points(points):
            codes = list(row.get("module_codes") or [])
            for key in (row["id"], row["code"], row["name"]):
                if key:
                    by_key.setdefault(str(key).lower(), codes)
        patched = []
        for row in ctx["knowledge_points"]:
            if not isinstance(row, dict):
                continue
            copy = dict(row)
            if not copy.get("module_codes"):
                for key in (copy.get("id"), copy.get("code"), copy.get("name")):
                    codes = by_key.get(str(key or "").lower())
                    if codes:
                        copy["module_codes"] = list(codes)
                        break
            patched.append(copy)
        ctx["knowledge_points"] = patched
    return ctx


__all__ = [
    "FALLBACK_DIFFICULTIES",
    "KNOWLEDGE_SEND_LIMIT",
    "catalog",
    "difficulty_block",
    "difficulty_rows",
    "enrich_context",
    "select_knowledge",
]
