"""解析路由标记：解析体检 → 批次上的可见旗标与提示。

从 ``ingest.route`` 拆出，``route.py`` 只保留编排；本模块不依赖路由层，
避免环导入。缺字闸的提示文案与判定同源（``render.pdf.math_loss_of``）。
"""

from __future__ import annotations

from typing import Any


def route_payload(kind: str, health: dict[str, Any],
                  text_layer: bool | None = None) -> dict[str, Any]:
    """解析体检 → 批次上的路由标记（版面/识别引擎由 ``scan_route`` 补）。"""
    garbled = bool(health.get("garbled"))
    math_loss = bool(health.get("math_loss"))
    has_layer = bool(health.get("has_text_layer")) if text_layer is None else bool(text_layer)
    note = ""
    if kind == "scan_image":
        if has_layer:
            if math_loss:
                note = ("文本层缺数学字形 %d 个（%d 行）：正文先直取，缺字按坐标补公式；"
                        "补不动的题整题识别，不拿残缺题干当成品。" % (
                            int(health.get("missing_chars") or 0),
                            int(health.get("missing_lines") or 0)))
            else:
                note = "文本卷：正文原文直取，题块内位图公式裁图补回原位。"
        elif math_loss:
            note = ("文本层缺数学字形 %d 个（%d 行）：原文直取已停用，改走切图识别；"
                    "不会拿残缺题干当成品。" % (
                        int(health.get("missing_chars") or 0),
                        int(health.get("missing_lines") or 0)))
        else:
            note = "纯扫描件：文本层读不出字，已退回切图模式，可逐框确认或点【AI识题】。"
    elif garbled:
        note = ("文本层有 %d 个字形读不出（疑似乱码/公式字体缺映射）："
                "不会自动调用 AI，需要时点【AI识题】。" % int(health.get("missing_chars") or 0))
    return {
        "channel": kind,
        "text_layer": has_layer,
        "garbled": garbled,
        "math_loss": math_loss,
        "text_chars": int(health.get("text_chars") or 0),
        "missing_chars": int(health.get("missing_chars") or 0),
        "missing_lines": int(health.get("missing_lines") or 0),
        "note": note,
    }
