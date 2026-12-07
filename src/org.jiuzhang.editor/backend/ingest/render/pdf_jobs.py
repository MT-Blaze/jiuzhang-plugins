"""PDFium 侧的重活：在子进程里跑，只产出坐标、文字与临时 PNG。

本模块由 `pdf_worker` 在独立进程里调用，也被单测直接调用。它**不写资产目录**：
PNG 只落到调用方给的临时目录，主进程确认子进程正常退出后，才把字节写进
`pending_assets`——原生崩溃带不走主进程，也不会留下半张图。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from . import furniture as page_furniture
from .common import MAX_PAGES, PDF_CROP_DPI, PDF_RENDER_DPI
from .pdf import _pdfium, _pdftotext_words, _png_from_bitmap
from .regions import _ink_rows, _pdf_text_lines, _question_regions

# 子进程每翻到一页就回写一次进度文件；崩了以后主进程据此报页码。
Progress = Callable[[int, str], None] | None

_MISSING_RENDER = "内置 PDF 渲染器（pypdfium2）没有装上，原卷页图渲染不出来"
_MISSING_CROP = "内置 PDF 渲染器（pypdfium2）没有装上，自动切图未执行"


def _mark(progress: Progress, page: int, phase: str) -> None:
    if progress is None:
        return
    try:
        progress(int(page), str(phase))
    except Exception:  # noqa: BLE001 - 进度回写失败不许耽误出图
        pass


def _save_png(out_dir: Path, name: str, payload: bytes) -> str:
    (out_dir / name).write_bytes(payload)
    return name


def render_pages_raw(data: bytes, out_dir: Path,
                     progress: Progress = None) -> dict[str, Any]:
    """整份 PDF → 逐页 PNG 文件 + 题块坐标；与旧实现同一套切题口径。"""
    if _pdfium is None:
        return {"entries": [], "warnings": [_MISSING_RENDER]}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001 - 坏文件、加密、异种格式都交兜底
        return {"entries": [], "warnings": [f"内置 PDF 渲染器打不开这份文件（{error}）"]}
    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        total_pages = len(document)
        words_by_page: dict[int, list[dict[str, Any]]] | None = None

        def page_words(page_no: int) -> list[dict[str, Any]]:
            # 只在这一页真有读不出的字形时才动外部工具：多数 PDF 用不上。
            nonlocal words_by_page
            if words_by_page is None:
                words_by_page = _pdftotext_words(data, min(total_pages, MAX_PAGES))
            return words_by_page.get(page_no) or []

        # 先扫全卷的行：跨页页眉页脚只能在全卷视角下判定。
        scanned: list[dict[str, Any]] = []
        for index in range(min(total_pages, MAX_PAGES)):
            _mark(progress, index + 1, "text")
            page = document[index]
            try:
                try:
                    page_width, page_height = (float(value)
                                               for value in page.get_size())
                    lines = _pdf_text_lines(page)
                finally:
                    page.close()
            except Exception:  # noqa: BLE001 - 单页文本层坏了照样出页图
                page_width, page_height, lines = 0.0, 0.0, []
            scanned.append({"width": page_width, "height": page_height,
                            "lines": lines})
        kept_lines = page_furniture.filter_pages(scanned)
        skip_reasons = {entry["page"]: entry["reason"]
                        for entry in page_furniture.skipped_pages(scanned)}

        for index, info in enumerate(scanned):
            _mark(progress, index + 1, "render")
            try:
                page = document[index]
                try:
                    bitmap = page.render(scale=PDF_RENDER_DPI / 72.0)
                    try:
                        raw = bytes(bitmap.buffer)
                        width = int(bitmap.width)
                        height = int(bitmap.height)
                        png = _png_from_bitmap(bitmap, raw)
                        ink = _ink_rows(raw, width, height, int(bitmap.stride),
                                        int(bitmap.n_channels))
                    finally:
                        bitmap.close()
                    reason = skip_reasons.get(index + 1)
                    if reason:
                        # 整页跳过只在流水里点名，页图照样保留给老师框选补录。
                        warnings.append(
                            f"第 {index + 1} 页按{reason}跳过自动切题（页图保留）")
                        regions = []
                    else:
                        # 页脚剥离不分页数，同一套规则（2026-11-20 主公裁决）。
                        regions = _question_regions(
                            kept_lines[index], info["width"], info["height"], width, height,
                            ink_rows=ink, first_page=index == 0,
                            words=lambda page_no=index + 1: page_words(page_no))
                finally:
                    page.close()
                name = _save_png(out_dir, "page_%04d.png" % (index + 1), png)
                entries.append({"page": index + 1, "width": width, "height": height,
                                "png": name, "regions": regions})
            except Exception:  # noqa: BLE001 - 单页失败事小，不拖垮整份卷子
                warnings.append(f"第 {index + 1} 页渲染失败，已跳过")
        if total_pages > MAX_PAGES:
            warnings.append(f"只渲染前 {MAX_PAGES} 页（原件共 {total_pages} 页）")
    finally:
        document.close()
    return {"entries": entries, "warnings": warnings}


def text_health_raw(data: bytes) -> dict[str, Any]:
    """PDF 文本层体检：有没有字、读不读得出、数学字形丢没丢。"""
    empty = {"pages": 0, "text_chars": 0, "missing_chars": 0,
             "missing_lines": 0, "max_line_missing": 0,
             "has_text_layer": False, "garbled": False, "math_loss": False}
    if _pdfium is None:
        return {"health": empty}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception:  # noqa: BLE001 - 打不开就当没有文本层
        return {"health": empty}
    pages = 0
    text_chars = 0
    missing = 0
    missing_lines = 0
    max_line_missing = 0
    try:
        total = len(document)
        for index in range(min(total, MAX_PAGES)):
            try:
                page = document[index]
                try:
                    lines = _pdf_text_lines(page)
                finally:
                    page.close()
            except Exception:  # noqa: BLE001 - 单页坏字不影响整份体检
                continue
            pages += 1
            for line in lines:
                line_text = str(line.get("text") or "")
                line_missing = int(line.get("missing") or 0)
                text_chars += len(line_text)
                missing += line_missing
                max_line_missing = max(max_line_missing, line_missing)
                if line_missing:
                    missing_lines += 1
    finally:
        document.close()
    ratio = missing / (missing + text_chars) if (missing + text_chars) else 0.0
    health = {
        "pages": pages,
        "text_chars": text_chars,
        "missing_chars": missing,
        "missing_lines": missing_lines,
        "max_line_missing": max_line_missing,
        "has_text_layer": text_chars >= 20,
        "garbled": missing >= 5 and ratio >= 0.2,
    }
    # 数学缺字闸的口径只在 pdf.math_loss_of 定义一次，这里直接复用。
    from .pdf import math_loss_of

    health["math_loss"] = math_loss_of(health)
    return {"health": health}


def page_lines_raw(data: bytes) -> dict[str, Any]:
    """PDF 文本层 → 每页行清单（页面点数尺寸 + 行坐标），版面探路专用。"""
    if _pdfium is None:
        return {"pages": []}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception:  # noqa: BLE001 - 打不开就当没有文本层
        return {"pages": []}
    pages: list[dict[str, Any]] = []
    try:
        total = len(document)
        for index in range(min(total, MAX_PAGES)):
            try:
                page = document[index]
                try:
                    width, height = (float(value) for value in page.get_size())
                    lines = _pdf_text_lines(page)
                finally:
                    page.close()
            except Exception:  # noqa: BLE001 - 单页读不出不影响别的页
                continue
            if lines:
                pages.append({"page": index + 1, "width_pt": width,
                              "height_pt": height, "lines": lines})
    finally:
        document.close()
    return {"pages": pages}


def crop_regions_raw(data: bytes, page_images: list[dict[str, Any]],
                     out_dir: Path, dpi: int = PDF_CROP_DPI,
                     progress: Progress = None) -> dict[str, Any]:
    """页图上的自动题块 → 从原 PDF 直接裁下来的 PNG 文件（默认 300 dpi）。"""
    if _pdfium is None:
        return {"crops": {}, "warnings": [_MISSING_CROP]}
    crops: dict[int, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001 - 打不开就交白卷，页图还在
        return {"crops": {}, "warnings": [f"自动切图打不开原 PDF（{error}）"]}
    try:
        total = len(document)
        for entry in page_images or []:
            regions = entry.get("regions") if isinstance(entry, dict) else None
            if not isinstance(regions, list) or not regions:
                continue
            try:
                page_no = int(entry.get("page") or 0)
            except (TypeError, ValueError):
                continue
            if page_no < 1 or page_no > total:
                continue
            _mark(progress, page_no, "crop")
            try:
                page = document[page_no - 1]
                page_width, page_height = (float(value) for value in page.get_size())
                pixel_width = float(entry.get("width") or 0) or page_width * PDF_RENDER_DPI / 72.0
                pixel_height = float(entry.get("height") or 0) or page_height * PDF_RENDER_DPI / 72.0
            except Exception:  # noqa: BLE001 - 单页尺寸读不出来只影响这一页
                warnings.append(f"第 {page_no} 页读不出尺寸，自动切图跳过")
                continue
            if page_width <= 0 or page_height <= 0 or pixel_width <= 0 or pixel_height <= 0:
                continue
            scale_x = page_width / pixel_width
            scale_y = page_height / pixel_height
            made: list[dict[str, Any]] = []
            for index, region in enumerate(regions):
                try:
                    x = float(region.get("x") or 0)
                    y = float(region.get("y") or 0)
                    w = float(region.get("w") or 0)
                    h = float(region.get("h") or 0)
                except (TypeError, ValueError):
                    continue
                left = max(0.0, x * scale_x)
                right = max(0.0, (pixel_width - x - w) * scale_x)
                top = max(0.0, y * scale_y)
                bottom = max(0.0, (pixel_height - y - h) * scale_y)
                if left + right >= page_width - 1 or top + bottom >= page_height - 1:
                    continue
                try:
                    bitmap = page.render(scale=dpi / 72.0,
                                         crop=(left, bottom, right, top))
                    try:
                        png = _png_from_bitmap(bitmap)
                        width = int(bitmap.width)
                        height = int(bitmap.height)
                    finally:
                        bitmap.close()
                except Exception as error:  # noqa: BLE001 - 单块失败不拖垮整页
                    warnings.append(
                        f"第 {page_no} 页第 {region.get('no') or index + 1} 块裁图失败（{error}）")
                    continue
                name = _save_png(out_dir, "crop_%04d_%03d.png" % (page_no, index), png)
                made.append({
                    "index": index,
                    "no": region.get("no") or index + 1,
                    "region": region,
                    "png": name,
                    "width": width,
                    "height": height,
                })
            if made:
                crops[page_no] = made
    except Exception as error:  # noqa: BLE001 - 整份裁图失败仍保留页图与手动框选
        warnings.append(f"自动切图中途失败（{error}）")
    finally:
        document.close()
    return {"crops": crops, "warnings": warnings}


__all__ = ["crop_regions_raw", "page_lines_raw", "render_pages_raw", "text_health_raw"]
