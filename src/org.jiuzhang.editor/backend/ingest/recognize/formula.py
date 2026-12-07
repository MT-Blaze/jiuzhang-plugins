"""审核重认的公式块定位：坐标 → 同张题图裁块 → 送选中整题座。

坐标两条来源：MinerU 本地结果包 middle_json.json 的公式块归一化 bbox
（存题身 extensions org.jiuzhang.editor 前缀）；文字卷文字层 charbox
（pypdfium2）按题块区域换算到同张题图像素（D12：不撞老师框的图）。
PDF 自动解析不再走公式裁图组合路，本模块只服务审核台的「公式重认」。
通道按 catalog plan_recognize 步骤名分派：ai＝云 VLM 单图、vlm_local＝本地
视觉座、mineru/mineru_local＝MinerU；其余座 blocked 显性。失败 ok=False。
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
from typing import Any

from ...ai.platform import center as ai_center
from ...ai.recognition import recognize as ai_recognize
from jzo_plugin_sdk.content import scan_text
from ..render import pdf as pdf_render
from . import (
    inline_formula_images, mineru_extract, mineru_local, mineru_service,
    missing_math_images, shared as recognize_shared, vlm_local, vlm_service,
)

logger = logging.getLogger(__name__)

EDITOR_NS = "org.jiuzhang.editor"
CROP_DPI = 300
MAX_SPANS = 32
MIN_SPAN_PX = 8.0


def batch_context(batch_id: str) -> tuple[list[dict[str, Any]], bytes]:
    """批次的页图题块清单＋原卷 PDF 字节（文字层坐标用）；读不到就当没有。"""
    from ...pending import assets, service
    from ...pending.batch import batches
    from ...pending.db import connect

    try:
        page_images = service.list_batch_questions(batch_id).get("page_images") or []
    except Exception:  # noqa: BLE001 - 批次不在/库读不通只影响坐标来源
        page_images = []
    con = connect()
    try:
        row = batches.batch_row(con, batch_id)
        backup = str(row["source_backup"] or "") if row is not None else ""
    finally:
        con.close()
    for path in assets.backup_paths(backup):
        if path.suffix.lower() == ".pdf":
            try:
                return page_images, path.read_bytes()
            except OSError:
                break
    return page_images, b""


def _editor_ext(item: dict[str, Any]) -> dict[str, Any]:
    document = item.get("question") if isinstance(item.get("question"), dict) else {}
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        return {}
    editor = extensions.get(EDITOR_NS)
    return editor if isinstance(editor, dict) else {}


def crop_png(png: bytes, bbox: list[float]) -> bytes:
    """按像素 bbox 从同张题图裁公式块；裁不出交空字节，绝不编图。"""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(png)) as image:
            width, height = image.size
            x, y, w, h = (float(v) for v in bbox)
            x = max(0.0, min(x, width - 1))
            y = max(0.0, min(y, height - 1))
            right = min(float(width), x + max(w, 1.0))
            bottom = min(float(height), y + max(h, 1.0))
            if right - x < MIN_SPAN_PX or bottom - y < MIN_SPAN_PX:
                return b""
            out = io.BytesIO()
            image.crop((int(x), int(y), int(right), int(bottom))).save(out, "PNG")
            return out.getvalue()
    except Exception:  # noqa: BLE001 - 单块裁不出只影响这一块
        return b""


UPSCALE_FACTOR = 2
RETRY_UPSCALE_FACTOR = 4


def upscale_png(png: bytes, factor: int = UPSCALE_FACTOR) -> bytes:
    """缺字块放大：约 2mm 的小字在 300dpi 只有二三十像素，空回时逐级放大再送。

    只放大不编图；读不出来交空字节，由调用方按空回兜底。
    """
    if not png:
        return b""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(png)) as image:
            image = image.convert("RGB")
            width, height = image.size
            out = io.BytesIO()
            image.resize((max(1, width * factor), max(1, height * factor)),
                         Image.LANCZOS).save(out, "PNG")
            return out.getvalue()
    except Exception:  # noqa: BLE001 - 放大失败按没有处理，交空回兜底
        return b""


def _mineru_spans(item: dict[str, Any], png: bytes) -> list[dict[str, Any]]:
    """MinerU 公式块：归一化 0–1 bbox → 同张题图像素。"""
    from PIL import Image

    boxes = _editor_ext(item).get("formula_boxes")
    if not isinstance(boxes, list) or not boxes:
        return []
    try:
        with Image.open(io.BytesIO(png)) as image:
            width, height = image.size
    except Exception:  # noqa: BLE001
        return []
    spans = []
    for box in boxes[:MAX_SPANS]:
        if not isinstance(box, dict):
            continue
        bbox = box.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            continue
        x0, y0, x1, y1 = (float(v) for v in bbox)
        spans.append({"bbox": [x0 * width, y0 * height,
                               (x1 - x0) * width, (y1 - y0) * height],
                      "text": "", "latex": str(box.get("latex") or ""),
                      "origin": "mineru"})
    return spans


def _page_context(item: dict[str, Any], page_images: list[dict[str, Any]],
                  pdf_bytes: bytes, on_crash: Any = None) -> dict[str, Any] | None:
    """按题定位页与题块 → 一页 PDF 快照（子进程取）；定位不到/崩了交 None。

    PDFium 只在子进程里开文档：主进程拿到的只有尺寸、文字行、逐字框与
    图片框，原生崩溃最多带走那一次取数，服务与别的题照跑。
    """
    pending_id = str(item.get("id") or "")
    region = entry = None
    for page in page_images or []:
        for candidate in page.get("regions") or []:
            if (isinstance(candidate, dict)
                    and str(candidate.get("pending_id") or "") == pending_id):
                region, entry = candidate, page
                break
        if region is not None:
            break
    if region is None or not pdf_bytes:
        return None
    try:
        page_no = int(entry.get("page") or 0)
        pixel_width = float(entry.get("width") or 0)
        pixel_height = float(entry.get("height") or 0)
    except (TypeError, ValueError):
        return None
    if page_no < 1:
        return None
    snapshot = pdf_render.pdf_page_digest(pdf_bytes, page_no, on_crash=on_crash)
    if not snapshot:
        return None
    return {"page_no": page_no, "region": region,
            "pixel_width": pixel_width, "pixel_height": pixel_height,
            "snapshot": snapshot}


def _textlayer_spans(item: dict[str, Any], page_images: list[dict[str, Any]],
                     pdf_bytes: bytes, context: dict[str, Any] | None = None,
                     on_crash: Any = None) -> list[dict[str, Any]]:
    """文字层强数学串 → 题块区域内的公式 span（PDF 点 → 题图像素 @300dpi）。

    逐字原文与字符框由子进程取；调用方已取过同一页快照就传 context 复用，
    一份 PDF 只起一次子进程。崩了退空坐标，由 on_crash 记 pdf_crash。
    """
    context = context or _page_context(item, page_images, pdf_bytes, on_crash)
    if context is None:
        return []
    snapshot = context["snapshot"]
    return _spans_from_chars(snapshot.get("chars") or [],
                             float(snapshot.get("width") or 0),
                             float(snapshot.get("height") or 0),
                             context["region"], context["pixel_width"],
                             context["pixel_height"])


def _spans_from_chars(chars: list[Any], page_width: float, page_height: float,
                      region: dict[str, Any], pixel_width: float,
                      pixel_height: float) -> list[dict[str, Any]]:
    """逐字（原文, 字符框）→ 强数学 run 的公式 span；坐标坏掉只影响这一题。"""
    if pixel_width <= 0 or pixel_height <= 0 or page_width <= 0 or page_height <= 0:
        return []
    spans: list[dict[str, Any]] = []
    try:
        scale_x = page_width / pixel_width
        scale_y = page_height / pixel_height
        origin_x = float(region.get("x") or 0) * scale_x
        origin_y = float(region.get("y") or 0) * scale_y
        factor = CROP_DPI / 72.0
        run_chars: list[str] = []
        run_box: list[float] = []

        def flush() -> None:
            if not run_chars or not scan_text._is_strong_math(run_chars):
                run_chars.clear()
                run_box.clear()
                return
            left, bottom, right, top = run_box
            x = (left - origin_x) * factor
            y = ((page_height - top) - origin_y) * factor
            w = (right - left) * factor
            h = (top - bottom) * factor
            if w >= MIN_SPAN_PX and h >= MIN_SPAN_PX and x >= -2 and y >= -2:
                spans.append({"bbox": [max(0.0, x), max(0.0, y), w, h],
                              "text": "".join(run_chars), "latex": "",
                              "origin": "textlayer"})
            run_chars.clear()
            run_box.clear()

        for pair in chars:
            char = str(pair[0] or "") if isinstance(pair, (list, tuple)) else ""
            box = pair[1] if isinstance(pair, (list, tuple)) and len(pair) > 1 else None
            if (char and scan_text._is_math_char(char)
                    and not scan_text._is_cjk(char)):
                if not isinstance(box, (list, tuple)) or len(box) != 4:
                    flush()
                    continue
                left, bottom, right, top = (float(value) for value in box)
                run_chars.append(char)
                if not run_box:
                    run_box = [left, bottom, right, top]
                else:
                    run_box[0] = min(run_box[0], left)
                    run_box[1] = min(run_box[1], bottom)
                    run_box[2] = max(run_box[2], right)
                    run_box[3] = max(run_box[3], top)
            else:
                flush()
        flush()
    except Exception:  # noqa: BLE001 - 坐标探不到只影响这一题
        return []
    return spans[:MAX_SPANS]


def discover_spans(item: dict[str, Any], page_images: list[dict[str, Any]] | None = None,
                   pdf_bytes: bytes = b"", on_crash: Any = None
                   ) -> list[dict[str, Any]]:
    """一道题的公式坐标：MinerU extensions 优先，其次文字层；都没有＝空。

    文字层/行内位图/缺字三路共用一次子进程取回的同一页快照；崩了统一交
    on_crash 记 pdf_crash，这一题退空坐标，别的题照跑。
    """
    png = recognize_shared.item_image_bytes(item)
    if not png:
        return []
    spans = _mineru_spans(item, png)
    if spans:
        return spans
    if page_images and pdf_bytes:
        context = _page_context(item, page_images, pdf_bytes, on_crash)
        snapshot = context["snapshot"] if context else {}
        spans = _textlayer_spans(item, page_images, pdf_bytes, context)
        inline = inline_formula_images.discover(
            item, page_images, pdf_bytes, spans,
            snapshot=snapshot, on_crash=on_crash)
        spans = inline_formula_images.merge_spans(spans, inline)
        missing = missing_math_images.discover(
            item, page_images, pdf_bytes, spans,
            snapshot=snapshot, on_crash=on_crash)
        return inline_formula_images.merge_spans(spans, missing)
    return []


def discover_missing_spans(item: dict[str, Any],
                           page_images: list[dict[str, Any]],
                           pdf_bytes: bytes, on_crash: Any = None
                           ) -> list[dict[str, Any]]:
    """组合路只补文本层缺字与行内位图；读得出来的公式不再送模型重认。"""
    if not page_images or not pdf_bytes:
        return []
    context = _page_context(item, page_images, pdf_bytes, on_crash)
    snapshot = context["snapshot"] if context else {}
    inline = inline_formula_images.discover(
        item, page_images, pdf_bytes, [], snapshot=snapshot, on_crash=on_crash)
    spans = inline_formula_images.merge_spans([], inline)
    missing = missing_math_images.discover(
        item, page_images, pdf_bytes, spans, snapshot=snapshot, on_crash=on_crash)
    return inline_formula_images.merge_spans(spans, missing)


def _strip_math(text: str) -> str:
    return str(text or "").strip().strip("$").strip()


async def dispatch(entry: dict[str, Any], png: bytes,
                   item: dict[str, Any]) -> dict[str, Any]:
    """把一块公式图送选中席；按 catalog 步骤名分派，失败 ok=False 显性。"""
    if not png:
        return {"ok": False, "detail": "公式块裁不出来（坐标落在题图外或太小）"}
    steps = [str(step) for step in entry.get("plan_recognize") or []]
    step = steps[0] if steps else ""
    if step == "ai":
        binding = ai_center.resolve_task("ocr")
        if not binding.is_configured:
            return {"ok": False, "detail": "「视觉识别(OCR)」还没指派可用模型"}
        url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        try:
            outcome = await ai_recognize.recognize(
                [url], context={"type": "formula", "stem": "", "question_no": ""},
                task="ocr")
        except Exception as exc:  # noqa: BLE001 - 出网失败显性
            return {"ok": False, "detail": "云端 AI OCR 公式识别失败：%s" % str(exc)[:200]}
        if not outcome.get("ok") or not outcome.get("question"):
            return {"ok": False, "detail": str(outcome.get("detail") or "云端 AI OCR 没认出公式")}
        latex = _strip_math(str(outcome["question"].get("stem") or ""))
        return {"ok": bool(latex), "latex": latex,
                "detail": "" if latex else "云端 AI OCR 返回的公式正文为空"}
    if step == "vlm_local":
        ready = await asyncio.to_thread(
            vlm_service.ensure_ready, str(entry.get("id") or "").removeprefix("vlm_"))
        if not ready.get("ok"):
            return {"ok": False, "detail": str(ready.get("detail") or "本地 VLM 不可用")}
        outcome = await asyncio.to_thread(
            vlm_local.recognize_image_recovering, png, ready, kind="formula")
        if not outcome.get("ok"):
            return {"ok": False, "detail": str(outcome.get("detail") or "本地 VLM 没认出公式")}
        return {"ok": True, "latex": str(outcome.get("latex") or ""),
                "detail": "本地 VLM 公式已转写"}
    if step in ("mineru", "mineru_local"):
        if step == "mineru_local":
            ready = await asyncio.to_thread(mineru_service.ensure_ready)
            if not ready.get("ok"):
                return {"ok": False, "detail": str(ready.get("detail") or "本地 MinerU 不可用")}
            outcome = await asyncio.to_thread(
                mineru_local.parse_image, "公式块.png", png, ready)
        else:
            binding = ai_center.find_mineru()
            if binding is None:
                return {"ok": False, "detail": "MinerU 没有可用的账号"}
            outcome = await asyncio.to_thread(
                mineru_extract.extract, "公式块.png", png,
                binding.base_url, binding.api_key,
                model=binding.model or "mineru")
        if not outcome.get("ok"):
            return {"ok": False, "detail": str(outcome.get("detail") or "MinerU 没认出公式")}
        latex = _strip_math(str(outcome.get("markdown") or ""))
        return {"ok": bool(latex), "latex": latex,
                "detail": "" if latex else "MinerU 返回的公式正文为空"}
    return {"ok": False,
            "detail": str(entry.get("detail") or "")
            or "选中席位没有可用的公式重认通道，请改选整题座（MinerU/云端 AI OCR/本地VLM）。"}


async def dispatch_piece(entry: dict[str, Any], crop: bytes, origin: str,
                         item: dict[str, Any]) -> dict[str, Any]:
    """组合路单块转写：缺字块空回按 2× → 4× 分级放大重试，最多 3 次调用；位图块只试一次。

    只有空回才多花调用：首发命中 1 次，2× 命中 2 次，2× 仍空才走 4× 的第 3 次。
    combo 与验收探针共用此函数，保证「产品怎么补」与「怎么验」是同一段代码。
    """
    outcome = await dispatch(entry, crop, item)
    latex = str(outcome.get("latex") or "").strip() if outcome.get("ok") else ""
    if latex or origin != "missing_math" or not crop:
        return outcome
    for factor in (UPSCALE_FACTOR, RETRY_UPSCALE_FACTOR):
        outcome = await dispatch(entry, upscale_png(crop, factor), item)
        if outcome.get("ok") and str(outcome.get("latex") or "").strip():
            return outcome
    return outcome


def replace_fragment(stem: str, span: dict[str, Any], new_latex: str) -> str | None:
    """原位替换（D12）：文字层按原串替换，原串已被归一包 $ 时按同规则推已知片段；
    MinerU 按已有 LaTeX 片段匹配。"""
    text = str(stem or "")
    original = str(span.get("text") or "")
    if original and original in text:
        return text.replace(original, "$%s$" % new_latex, 1)
    known = _strip_math(str(span.get("latex") or ""))
    if not known and str(span.get("origin") or "") == "textlayer" and original.strip(" \t"):
        # 题面已经 scan_text 归一包成 $...$，原串不复存在：按同一归一规则推已知片段。
        known = scan_text._run_to_latex(list(original.strip(" \t")))
    if known:
        for match in re.finditer(r"\$\$?([^$]+)\$\$?", text):
            if _strip_math(match.group(1)).replace(" ", "") == known.replace(" ", ""):
                return text[:match.start()] + "$%s$" % new_latex + text[match.end():]
    return None


def mark_pending(item: dict[str, Any], batch_id: str,
                 origin: str = "review.reidentify") -> bool:
    """公式待核标记：只挂 extensions 待核旗，不改正文。"""
    document = dict(item.get("question") or {})
    extensions = dict(document.get("extensions") or {})
    editor = dict(extensions.get(EDITOR_NS) or {})
    editor["formula_pending"] = True
    extensions[EDITOR_NS] = editor
    document["extensions"] = extensions
    return recognize_shared.save_back(item, document, batch_id, origin)