"""云端版面兜底：把页图交给视觉模型，只换回题块坐标。

它是瀑布流的最后一级，只在本地文本层与 YOLO 都探不出题块时才该被调用。
模型只许回答「框在哪」，不许替代识别引擎写题干；没有可用账号时直接失败，
绝不空跑一次出网。
"""

from __future__ import annotations

import asyncio
import base64
import re
from typing import Any

from jzo_plugin_sdk import wire
from ...pending import assets
from ...ai.platform import center as ai_center
from ...ai.platform.client import OpenAICompatibleProvider

MAX_PAGES = 20
MAX_IMAGE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 120

SYSTEM_PROMPT = r"""你是试卷版面分析器。看一张试卷页图，只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
格式：{"regions":[{"no":1,"x":0,"y":0,"w":100,"h":80}]}
- 每道题一个框，按卷面阅读顺序编号（先左栏后右栏，栏内从上到下）。
- 坐标是相对整页图左上角的千分比（0-1000 的整数）；x/y 是左上角，w/h 是宽高。
- 框要覆盖题干、选项、答案与解析，但不许把相邻两题框进同一个框。
- 看不清是否是一道题时就不要框；宁缺毋滥，绝不编造题块。
"""

_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_MIME = {".png": "image/png", ".jpg": "image/jpeg",
         ".jpeg": "image/jpeg", ".webp": "image/webp"}


async def _local_line_layout(request: dict[str, Any]) -> dict[str, Any] | None:
    """先走本地 OCR 行链定位题块（PDF）：坐标准、有题号与行文，门禁/跨页/答案页都靠它。

    云端视觉模型对整页千分比坐标很不准，还只能给每页 1..N 的局部序号；把
    本地行链排前面，云端模型只在这条路探不出时兜底（如非 PDF 或 OCR 失败）。
    """
    data = request.get("data")
    if not isinstance(data, (bytes, bytearray)) or not bytes(data).startswith(b"%PDF"):
        return None
    try:
        from ..recognize import ocr as recognize_ocr
    except Exception:  # noqa: BLE001 - 本地 OCR 缺装就走云端原路
        return None
    try:
        local = await asyncio.to_thread(
            recognize_ocr.detect, str(request.get("name") or "原卷.pdf"),
            bytes(data), request.get("pages") or [], "auto", request.get("on_crash"))
    except Exception:  # noqa: BLE001 - 本地 OCR 失败不拦云端兜底
        return None
    if not isinstance(local, dict) or not local.get("ok") or not local.get("pages"):
        return None
    return {
        "ok": True,
        "engine": "cloud",
        "pages": local.get("pages") or {},
        "columns": local.get("columns") or {},
        "lines_by_page": local.get("lines_by_page") or {},
        "status": local.get("status") or [],
        "detail": "云端 AI OCR 版面：本地 OCR 行链已定位题块（%s）" % str(local.get("detail") or ""),
    }


async def detect(request: dict[str, Any]) -> dict[str, Any]:
    """整卷 PDF 先用本地 OCR 行链定位；非 PDF/本地探不出再逐页问云端。"""
    local = await _local_line_layout(request)
    if local is not None:
        return local
    binding = ai_center.resolve_task("ocr")
    if not binding.is_configured:
        return _fail("「视觉识别(OCR)」还没指派可用模型，云端版面用不了")
    client = OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=REQUEST_TIMEOUT, label=binding.name)
    pages: dict[int, list[dict[str, Any]]] = {}
    notes: list[str] = []
    for entry in (request.get("pages") or [])[:MAX_PAGES]:
        try:
            page_no = int(entry.get("page") or 0)
            width = float(entry.get("width") or 0)
            height = float(entry.get("height") or 0)
        except (TypeError, ValueError):
            continue
        image = _image_data_url(entry)
        if page_no <= 0 or width <= 0 or height <= 0 or not image:
            continue
        try:
            result = await client.chat_completion(
                system_prompt=SYSTEM_PROMPT,
                user_message="请只输出这一页的题块 JSON。",
                temperature=0.0, max_tokens=2000, images=[image],
                # 三种解析调用各用各的 task 与定位：版面探块带页号，日志里一眼认得出。
                task="layout", spot="第 %d 页" % page_no,
                reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""))
            content = _unwrap(str(result.get("content") or ""))
            document = wire.loads(content)
        except Exception as exc:  # noqa: BLE001 - 单页失败只影响这一页
            notes.append(f"第 {page_no} 页云端版面失败：{exc}")
            continue
        regions = _regions_of(document, width, height)
        if regions:
            pages[page_no] = regions
    ok = bool(pages)
    return {
        "ok": ok,
        "engine": "cloud",
        "pages": pages,
        "columns": {page: 1 for page in pages},
        "detail": (f"云端探出 {len(pages)} 页题块" if ok
                   else "云端没探出题块" + (("：" + "；".join(notes[:2])) if notes else "")),
    }


def _unwrap(content: str) -> str:
    text = content.strip()
    fence = _FENCE.search(text)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start >= 0 and end > start else text


def _image_data_url(entry: dict[str, Any]) -> str:
    name = str(entry.get("name") or "").strip()
    if not name:
        return ""
    try:
        raw = assets.asset_path(name).read_bytes()
    except Exception:  # noqa: BLE001 - 页图不在就不出网
        return ""
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        return ""
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    mime = _MIME.get(suffix, "image/png")
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _regions_of(document: Any, width: float, height: float) -> list[dict[str, Any]]:
    raw = document.get("regions") if isinstance(document, dict) else None
    boxes: list[tuple[float, float, float, float]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            x = float(item.get("x") or 0)
            y = float(item.get("y") or 0)
            w = float(item.get("w") or 0)
            h = float(item.get("h") or 0)
        except (TypeError, ValueError):
            continue
        boxes.append((x, y, w, h))
    if not boxes:
        return []
    # 千分比与像素两种口径都认：最大值不超过 1000 且存在小数/边界外的才按千分比换算。
    scaled = max(max(box[0] + box[2], box[1] + box[3]) for box in boxes) <= 1000.0
    regions: list[dict[str, Any]] = []
    for order, (x, y, w, h) in enumerate(boxes, start=1):
        if scaled:
            x, w = x * width / 1000.0, w * width / 1000.0
            y, h = y * height / 1000.0, h * height / 1000.0
        if w < 8 or h < 8 or x < 0 or y < 0:
            continue
        w = min(w, max(1.0, width - x))
        h = min(h, max(1.0, height - y))
        regions.append({
            "no": order,
            "x": round(x, 1), "y": round(y, 1),
            "w": round(w, 1), "h": round(h, 1),
            "label": "", "text": "",
        })
    regions.sort(key=lambda region: (region["y"], region["x"]))
    for order, region in enumerate(regions, start=1):
        region["no"] = order
    return regions


def _fail(detail: str) -> dict[str, Any]:
    return {"ok": False, "engine": "cloud", "pages": {}, "columns": {},
            "detail": detail}
