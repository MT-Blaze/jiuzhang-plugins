"""原页证据复核的裁剪图准备：从已渲染原卷页图裁疑点区域并落 pending_assets。

参考 JudgePeach/math-question-bank（AGPL-3.0-only，已修改）：
``mathbank/pdf_review_plan.py`` / ``import_formula_review.py`` 的「只裁疑点区域、
局部精读视图 + 整页上下文」及 ``pdf_import_figures.py`` 的「只对可疑框送视觉」
做法。本实现不引 PyMuPDF：直接读取批次已渲染的 ``pending_assets/`` 页图，
用现有 Pillow 裁图，经 ``pending.assets.write_pending_asset`` 按内容寻址落盘
（沿用安全校验与 8 MiB 上限）；Word 的 SVG 文本还原图不做像素裁剪，退回文字提示。
"""

from __future__ import annotations

import base64
import io
from typing import Any

from ...pending import assets
from ...pending.db import PENDING_ASSET_URI_PREFIX, MAX_ASSET_BYTES

MAX_CROPS_PER_FINDING = 2
MAX_CROP_EDGE = 1600
MAX_CROP_PIXELS = 4_000_000
MAX_IMAGE_BYTES_FOR_VLM = 6 * 1024 * 1024
_VLM_MAX_EDGE = 1400


def _load_page_image(name: str) -> tuple[bytes | None, str]:
    """读取页图字节；返回 (bytes, 原因)。SVG 文本页返回空并标明 svg。"""
    text = str(name or "").strip()
    if not text:
        return None, "page_name_missing"
    try:
        raw = assets.asset_path(text).read_bytes()
    except Exception:  # noqa: BLE001 - 页图不存在/名字非法都按缺页处理
        return None, "page_missing"
    if not raw:
        return None, "page_empty"
    if text.lower().endswith(".svg"):
        return None, "svg_page"
    head = raw[:400].lstrip().lower()
    if head.startswith(b"<svg") or b"<svg" in head:
        return None, "svg_page"
    return raw, ""


def _page_entry(page_images: Any, page_no: int, pending_id: str) -> dict[str, Any] | None:
    """优先按 pending_id 命中的区域所在页；其次按 1 基页码找整页。"""
    entries = [entry for entry in page_images if isinstance(entry, dict)]
    if pending_id:
        for entry in entries:
            for region in entry.get("regions") or []:
                if isinstance(region, dict) and str(region.get("pending_id") or "") == pending_id:
                    return entry
    try:
        wanted = int(page_no or 1)
    except (TypeError, ValueError):
        wanted = 1
    for entry in entries:
        try:
            if int(entry.get("page") or 0) == wanted:
                return entry
        except (TypeError, ValueError):
            continue
    return entries[0] if entries else None


def _region_box(entry: dict[str, Any], pending_id: str) -> tuple[float, float, float, float] | None:
    if not pending_id:
        return None
    for region in entry.get("regions") or []:
        if not isinstance(region, dict):
            continue
        if str(region.get("pending_id") or "") != pending_id:
            continue
        try:
            x = float(region.get("x") or 0)
            y = float(region.get("y") or 0)
            w = float(region.get("w") or 0)
            h = float(region.get("h") or 0)
        except (TypeError, ValueError):
            continue
        if w > 0 and h > 0:
            return x, y, x + w, y + h
    return None


def _normalized_box(bbox: Any, width: int, height: int
                    ) -> tuple[float, float, float, float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x0, y0, x1, y1 = [float(item) for item in bbox]
    except (TypeError, ValueError):
        return None
    if max(x0, y0, x1, y1) > 1.0:
        if max(x0, y0, x1, y1) <= 1000.0:
            x0, y0, x1, y1 = x0 / 1000.0, y0 / 1000.0, x1 / 1000.0, y1 / 1000.0
        else:
            return None
    if x0 < 0 or y0 < 0 or x1 > 1 or y1 > 1 or x1 <= x0 or y1 <= y0:
        return None
    return (x0 * width, y0 * height, x1 * width, y1 * height)


def _encode_png(image: Any, max_edge: int = MAX_CROP_EDGE) -> bytes:
    from PIL import Image

    target = image
    width, height = target.size
    if max(width, height) > max_edge:
        scale = max_edge / float(max(width, height))
        target = target.resize((max(1, int(width * scale)), max(1, int(height * scale))),
                               getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1))
    buffer = io.BytesIO()
    if target.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        target = target.convert("RGB")
    target.save(buffer, format="PNG", optimize=True)
    raw = buffer.getvalue()
    if len(raw) > MAX_ASSET_BYTES:
        buffer = io.BytesIO()
        target.convert("RGB").save(buffer, format="JPEG", quality=90)
        raw = buffer.getvalue()
    return raw


def _save_crop(raw: bytes, page_no: int, box: tuple[float, float, float, float],
               size: tuple[int, int]) -> dict[str, Any] | None:
    try:
        name = assets.write_pending_asset(raw, "image/png")
    except Exception:  # noqa: BLE001 - 单张写盘失败只影响这张裁剪
        return None
    return {
        "name": name,
        "uri": PENDING_ASSET_URI_PREFIX + name,
        "page": int(page_no or 1),
        "bbox": [round(float(value), 4) for value in box],
        "width": int(size[0]),
        "height": int(size[1]),
    }


def prepare_crops(page_images: Any, finding: dict[str, Any], *,
                  pending_id: str = "") -> dict[str, Any]:
    """疑点 → 原页裁剪图（可能 1–2 张）；返回 ``{ok, crops, reason, mode}``。"""
    entries = page_images if isinstance(page_images, list) else []
    page_no = int(finding.get("page_no") or 1)
    entry = _page_entry(entries, page_no, pending_id)
    if entry is None:
        return {"ok": False, "crops": [], "reason": "no_page_image", "mode": "none"}
    raw, why = _load_page_image(str(entry.get("name") or ""))
    if raw is None:
        return {"ok": False, "crops": [],
                "reason": "svg_page" if why == "svg_page" else "no_bitmap_page",
                "mode": "svg" if why == "svg_page" else "none"}
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(raw))
        image.load()
    except Exception:  # noqa: BLE001
        return {"ok": False, "crops": [], "reason": "page_decode_failed", "mode": "none"}
    width, height = image.size
    if width <= 0 or height <= 0 or width * height > MAX_CROP_PIXELS * 4:
        return {"ok": False, "crops": [], "reason": "page_too_large", "mode": "none"}
    try:
        page_no = int(entry.get("page") or page_no or 1)
    except (TypeError, ValueError):
        page_no = 1
    focus = _normalized_box(finding.get("bbox"), width, height)
    if focus is None:
        focus = _region_box(entry, pending_id)
    focus = _clean_box(focus, width, height)
    crops: list[dict[str, Any]] = []
    if focus is not None:
        x0, y0, x1, y1 = focus
        pad_x = max(6.0, (x1 - x0) * 0.04)
        pad_y = max(6.0, (y1 - y0) * 0.05)
        box = _clean_box((x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y), width, height)
        if box is not None:
            left, top, right, bottom = (int(round(value)) for value in box)
            crop = image.crop((left, top, right, bottom))
            try:
                saved = _save_crop(_encode_png(crop), page_no,
                                   (left / width, top / height, right / width, bottom / height),
                                   crop.size)
            except Exception:  # noqa: BLE001
                saved = None
            if saved is not None:
                crops.append(saved)
    # 整页上下文（已有局部图时也带一张缩小的整页，帮助核对题号与归属）。
    if len(crops) < MAX_CROPS_PER_FINDING:
        full_box = (0.0, 0.0, 1.0, 1.0)
        try:
            saved = _save_crop(_encode_png(image, 1200), page_no, full_box, image.size)
        except Exception:  # noqa: BLE001
            saved = None
        if saved is not None:
            crops.append(saved)
    if not crops:
        return {"ok": False, "crops": [], "reason": "crop_write_failed", "mode": "image"}
    return {"ok": True, "crops": crops, "reason": "", "mode": "image"}


def _clean_box(box: Any, width: int, height: int
               ) -> tuple[float, float, float, float] | None:
    if not isinstance(box, (tuple, list)) or len(box) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(value) for value in box)
    except (TypeError, ValueError):
        return None
    x0, y0 = max(0.0, min(float(width), x0)), max(0.0, min(float(height), y0))
    x1, y1 = max(0.0, min(float(width), x1)), max(0.0, min(float(height), y1))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1, y1


def data_urls(crops: Any, *, max_images: int = 3) -> list[str]:
    """裁剪图资产 → 视觉请求 data URL（超长边缩到 1400，控制请求体）。"""
    urls: list[str] = []
    for crop in crops if isinstance(crops, list) else []:
        if not isinstance(crop, dict) or len(urls) >= max_images:
            continue
        name = str(crop.get("name") or "")
        if not name:
            continue
        try:
            raw = assets.asset_path(name).read_bytes()
        except Exception:  # noqa: BLE001
            continue
        if not raw or len(raw) > MAX_IMAGE_BYTES_FOR_VLM:
            continue
        try:
            from PIL import Image

            with Image.open(io.BytesIO(raw)) as image:
                if max(image.size) > _VLM_MAX_EDGE:
                    image = image.convert("RGB")
                    image.thumbnail((_VLM_MAX_EDGE, _VLM_MAX_EDGE))
                    buffer = io.BytesIO()
                    image.save(buffer, format="JPEG", quality=88)
                    raw = buffer.getvalue()
                    mime = "image/jpeg"
                else:
                    mime = "image/png"
        except Exception:  # noqa: BLE001 - 缩图失败发原 PNG
            mime = "image/png"
        urls.append("data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii")))
    return urls
