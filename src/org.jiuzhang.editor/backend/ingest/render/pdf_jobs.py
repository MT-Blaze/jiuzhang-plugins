"""PDFium 侧的重活：在子进程里跑，只产出坐标、文字与临时 PNG。

本模块由 `pdf_worker` 在独立进程里调用，也被单测直接调用。它**不写资产目录**：
PNG 只落到调用方给的临时目录，主进程确认子进程正常退出后，才把字节写进
`pending_assets`——原生崩溃带不走主进程，也不会留下半张图。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from . import furniture as page_furniture
from . import page_normalize
from .common import (FINGERPRINT_DPI, FINGERPRINT_MAX_HEIGHT,
                     FINGERPRINT_WIDTH, PDF_CROP_DPI, PDF_RENDER_DPI)
from .pdf import _pdfium, _pdftotext_words, _png_from_bitmap
from .regions import _ink_rows, _pdf_text_lines, _question_regions

# 子进程每翻到一页就回写一次进度文件；崩了以后主进程据此报页码。
Progress = Callable[[int, str], None] | None

_MISSING_RENDER = "内置 PDF 渲染器（pypdfium2）没有装上，原卷页图渲染不出来"
_MISSING_CROP = "内置 PDF 渲染器（pypdfium2）没有装上，自动切图未执行"
# PDFium 的页面对象类型编号（FPDF_PAGEOBJ_IMAGE）：枚举行内位图公式用。
_PAGEOBJ_IMAGE = 3
# 扫描卷/组卷站常见的隐藏文字层不是题面：整页只压着二维码占位串 `{#QQAB...=}#`
# （B-033 实测 7 页 × 58 字）。它不承载任何题目文字，体检时先剥掉；剥完若整页
# 无字，has_text_layer 必须为假，否则扫描卷会被误判成「有文本层」跳过 OCR 主路。
_TEXT_LAYER_NOISE = re.compile(r"\{#[\s\S]*?#\}|\ufeff|\u200b")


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
    output_page = 0
    try:
        total_pages = len(document)
        words_by_page: dict[int, list[dict[str, Any]]] | None = None

        def page_words(page_no: int) -> list[dict[str, Any]]:
            # 只在这一页真有读不出的字形时才动外部工具：多数 PDF 用不上。
            nonlocal words_by_page
            if words_by_page is None:
                words_by_page = _pdftotext_words(data, total_pages)
            return words_by_page.get(page_no) or []

        # 先扫全卷的行：跨页页眉页脚只能在全卷视角下判定（原件多少页就扫多少页）。
        scanned: list[dict[str, Any]] = []
        for index in range(total_pages):
            _mark(progress, index + 1, "text")
            page = document[index]
            try:
                try:
                    page_width, page_height = (float(value)
                                               for value in page.get_size())
                    lines = _pdf_text_lines(page, want_boxes=True)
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
                try:
                    normalized = page_normalize.normalize_png(png)
                except Exception:  # noqa: BLE001 - 规范化失败保留原页图
                    normalized = None
                pieces = normalized or [{"png": png, "width": width, "height": height,
                                         "changed": False}]
                for piece in pieces:
                    output_page += 1
                    piece_png = piece.get("png") or png
                    piece_width = int(piece.get("width") or width)
                    piece_height = int(piece.get("height") or height)
                    # 旋转/拆页/裁边后旧题块坐标不再对应；一旦拆出多页，后续页号
                    # 也与原 PDF 页码错位（自动裁图按 page 回查 PDF），一并丢掉。
                    aligned = output_page == index + 1 and len(pieces) == 1
                    piece_regions = regions if (not piece.get("changed") and aligned) else []
                    name = _save_png(out_dir, "page_%04d.png" % output_page, piece_png)
                    entries.append({"page": output_page, "width": piece_width,
                                    "height": piece_height, "png": name,
                                    "regions": piece_regions})
            except Exception:  # noqa: BLE001 - 单页失败事小，不拖垮整份卷子
                warnings.append(f"第 {index + 1} 页渲染失败，已跳过")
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
        for index in range(total):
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
                line_text = _TEXT_LAYER_NOISE.sub(
                    "", str(line.get("text") or "")).strip()
                if not line_text:
                    continue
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
        for index in range(total):
            try:
                page = document[index]
                try:
                    width, height = (float(value) for value in page.get_size())
                    lines = _pdf_text_lines(page, want_boxes=True)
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


# ---------------------------------------------------------------- 页图 / 页快照
#
# 下面三件活原先散在 recognize/ 里直接在 uvicorn 进程里碰 PDFium（OCR 切题
# 逐页重渲染、公式坐标读文字层/图片对象、整卷判定数页数）。全部搬进子进程：
# 主进程只收 PNG 字节与纯数据快照，原生崩溃最多死这一格。

_MISSING_OCR_RENDER = "内置 PDF 渲染器（pypdfium2）没有装上，OCR 页图渲染不出来"


def _image_boxes(page: Any) -> list[list[float]]:
    """页面所有 image object 的 PDF 点 bbox（left, bottom, right, top）。

    先走高层 get_objects（带 max_depth 递归 Form XObject）；本机
    pypdfium2 5.9.0 的 raw 枚举只到顶层、且 bounds 签名特殊，仅作兜底。
    任一途失败交空清单，绝不编坐标。
    """
    try:
        boxes = []
        for obj in page.get_objects(filter=[_PAGEOBJ_IMAGE], max_depth=8):
            left, bottom, right, top = (float(value) for value in obj.get_bounds())
            boxes.append([left, bottom, right, top])
        return boxes
    except Exception:  # noqa: BLE001 - 走 raw 兜底
        pass
    try:
        import ctypes

        import pypdfium2.raw as raw

        handle = page.raw
        boxes = []
        for index in range(int(raw.FPDFPage_CountObjects(handle))):
            obj = raw.FPDFPage_GetObject(handle, index)
            if raw.FPDFPageObj_GetType(obj) != raw.FPDF_PAGEOBJ_IMAGE:
                continue
            left, bottom, right, top = (ctypes.c_float() for _ in range(4))
            raw.FPDFPageObj_GetBounds(obj, ctypes.byref(left), ctypes.byref(bottom),
                                      ctypes.byref(right), ctypes.byref(top))
            boxes.append([left.value, bottom.value, right.value, top.value])
        return boxes
    except Exception:  # noqa: BLE001 - 枚举不到只说明这页没有可用的图坐标
        return []


def _text_context(page: Any) -> tuple[bool, list[list[float]]]:
    """（本页是否真有文字层, 非空白字符框清单）。

    无文字层页面（纯图卷、文字转曲）在组合路里本来就整页走图像识别，
    这里直接空手而归，绝不越过刀 B 的边界。
    """
    textpage = page.get_textpage()
    try:
        boxes: list[list[float]] = []
        has_text = False
        for index in range(int(textpage.count_chars())):
            char = textpage.get_text_range(index, 1)
            if char in ("\r", "\n"):
                continue
            if char and not char.strip():
                continue
            if char:
                has_text = True
            try:
                box = [float(value) for value in textpage.get_charbox(index)]
            except Exception:  # noqa: BLE001 - 单个坏字形跳过，不拖垮整页
                continue
            boxes.append(box)
        return has_text, boxes
    finally:
        textpage.close()


def _raw_chars(page: Any) -> list[list[Any]]:
    """逐字（原文, 页面点 bbox）：文字层公式坐标要逐字符框，一个都不能丢。

    这里刻意不做私有区映射与箭头绑定——调用方要的是 PDFium 交出的原串，
    与旧实现逐个 get_text_range(index, 1) 读的口径完全一致。换行符也照样
    带框：文字层公式坐标把 \r\n 当普通字符参与 run，少给一个框就会多切一刀。
    """
    textpage = page.get_textpage()
    try:
        items: list[list[Any]] = []
        for index in range(int(textpage.count_chars())):
            char = textpage.get_text_range(index, 1)
            box: list[float] | None = None
            try:
                box = [float(value) for value in textpage.get_charbox(index)]
            except Exception:  # noqa: BLE001 - 坏字形只丢它自己的框
                box = None
            items.append([char, box])
        return items
    finally:
        textpage.close()


def page_snapshot(page: Any) -> dict[str, Any]:
    """一页 PDFium 页面 → 纯数据快照；PDFium 对象一个都不外传。"""
    width, height = (float(value) for value in page.get_size())
    has_text, char_boxes = _text_context(page)
    return {"width": width, "height": height,
            "lines": _pdf_text_lines(page, want_boxes=True),
            "chars": _raw_chars(page),
            "char_boxes": char_boxes, "has_text": has_text,
            "objects": _image_boxes(page)}


def page_pngs_raw(data: bytes, page_numbers: list[Any], out_dir: Path,
                  dpi: int = PDF_RENDER_DPI,
                  progress: Progress = None) -> dict[str, Any]:
    """指定页码 → 逐页 PNG 文件（OCR 切题自己重渲染用），绝不编图。"""
    if _pdfium is None:
        return {"total_pages": 0, "entries": [], "warnings": [_MISSING_OCR_RENDER]}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001 - 打不开就交白卷
        return {"total_pages": 0, "entries": [],
                "warnings": [f"内置 PDF 渲染器打不开这份文件（{error}）"]}
    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        total = len(document)
        wanted: list[int] = []
        for value in page_numbers or []:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= total and number not in wanted:
                wanted.append(number)
        for page_no in wanted:
            _mark(progress, page_no, "render")
            try:
                page = document[page_no - 1]
                try:
                    bitmap = page.render(scale=dpi / 72.0)
                    try:
                        png = _png_from_bitmap(bitmap)
                        width = int(bitmap.width)
                        height = int(bitmap.height)
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            except Exception as error:  # noqa: BLE001 - 单页失败只跳过这一页
                warnings.append(f"第 {page_no} 页渲染失败，已跳过（{error}）")
                continue
            entries.append({"page": page_no, "width": width, "height": height,
                            "png": _save_png(out_dir, "page_%04d.png" % page_no, png)})
    finally:
        document.close()
    return {"total_pages": total, "entries": entries, "warnings": warnings}


def normalize_for_ocr_raw(data: bytes, out_dir: Path, dpi: int = PDF_RENDER_DPI,
                          progress: Progress = None) -> dict[str, Any]:
    """原卷 PDF → 整卷 OCR 用 PDF：2-up/躺倒扫描页先转正拆页再拼回 PDF。

    第 8 条铁律的口径：整卷 MinerU 只吃 PDF 字节，本地页图规范化管不到它。
    这里按与页图相同的 ``page_normalize.normalize_png`` 规则处理每一页，只要
    有任何一页被旋转/拆页/裁边，就用规范化后的页面重建一份 PDF 送回云端；
    普通单页（全部 ``changed=False``）原样不动，交 ``changed=False``。
    任一步失败也交 ``changed=False``，调用方继续送原始 PDF，绝不丢页。
    """
    if _pdfium is None:
        return {"changed": False, "pages": 0, "pdf": "", "warnings": [_MISSING_RENDER]}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001 - 打不开按未改动处理
        return {"changed": False, "pages": 0, "pdf": "",
                "warnings": [f"内置 PDF 渲染器打不开这份文件（{error}）"]}
    pieces: list[bytes] = []
    changed = False
    try:
        total = len(document)
        if total <= 0:
            return {"changed": False, "pages": 0, "pdf": "", "warnings": ["原卷没有可用页面"]}
        for index in range(total):
            _mark(progress, index + 1, "render")
            page = document[index]
            try:
                bitmap = page.render(scale=dpi / 72.0)
                try:
                    png = _png_from_bitmap(bitmap)
                finally:
                    bitmap.close()
            finally:
                page.close()
            try:
                normalized = page_normalize.normalize_png(png)
            except Exception:  # noqa: BLE001 - 规范化失败退回原页
                normalized = None
            page_pieces = normalized or [{"png": png, "changed": False}]
            if len(page_pieces) != 1 or page_pieces[0].get("changed"):
                changed = True
            pieces.extend(bytes(piece.get("png") or png) for piece in page_pieces)
    except Exception as error:  # noqa: BLE001 - 单页渲染失败整份退回原始 PDF
        return {"changed": False, "pages": 0, "pdf": "",
                "warnings": [f"渲染用于规范化的页面失败（{error}）"]}
    finally:
        document.close()
    if not changed:
        return {"changed": False, "pages": len(pieces), "pdf": "", "warnings": []}
    try:
        from PIL import Image
        import io

        rebuilt = _pdfium.PdfDocument.new()
        try:
            for png in pieces:
                image = Image.open(io.BytesIO(png))
                image.load()
                image = image.convert("RGB")
                width, height = image.size
                page_w = width * 72.0 / float(dpi)
                page_h = height * 72.0 / float(dpi)
                page = rebuilt.new_page(page_w, page_h)
                bitmap = _pdfium.PdfBitmap.from_pil(image)
                try:
                    obj = _pdfium.PdfImage.new(rebuilt)
                    obj.set_bitmap(bitmap)
                    obj.set_matrix(_pdfium.PdfMatrix().scale(page_w, page_h))
                    page.insert_obj(obj)
                    page.gen_content()
                finally:
                    bitmap.close()
                    page.close()
            target = out_dir / "normalized_ocr.pdf"
            rebuilt.save(str(target))
        finally:
            rebuilt.close()
    except Exception as error:  # noqa: BLE001 - 重建失败按未改动处理
        return {"changed": False, "pages": 0, "pdf": "",
                "warnings": [f"规范化页面重建 PDF 失败（{error}）"]}
    return {"changed": True, "pages": len(pieces), "pdf": target.name,
            "warnings": []}


def page_count_raw(data: bytes) -> dict[str, Any]:
    """整份 PDF 的页数；打不开交 0 与原文原因，不冒充崩溃。"""
    if _pdfium is None:
        return {"pages": 0, "open_error": _MISSING_OCR_RENDER}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001 - 坏文件按「读不出」回退单题
        return {"pages": 0, "open_error": str(error)}
    try:
        return {"pages": len(document), "open_error": ""}
    finally:
        document.close()


def page_digest_raw(data: bytes, page_no: int,
                    progress: Progress = None) -> dict[str, Any]:
    """一页 PDF → 纯数据快照（页面尺寸/文字行/字符/图片框），只读不落盘。"""
    empty: dict[str, Any] = {"page": 0, "width": 0.0, "height": 0.0, "lines": [],
                             "chars": [], "char_boxes": [], "has_text": False,
                             "objects": []}
    if _pdfium is None:
        return empty
    try:
        document = _pdfium.PdfDocument(data)
    except Exception:  # noqa: BLE001 - 打不开就当没有这一页
        return empty
    try:
        total = len(document)
        if int(page_no) < 1 or int(page_no) > total:
            return empty
        _mark(progress, int(page_no), "text")
        page = document[int(page_no) - 1]
        try:
            snapshot = page_snapshot(page)
        except Exception:  # noqa: BLE001 - 这一页读不出就交空快照
            return empty
        finally:
            page.close()
    finally:
        document.close()
    return {"page": int(page_no), **snapshot}


_MISSING_SPLIT = "内置 PDF 渲染器（pypdfium2）没有装上，原卷拆分不了"


def split_pdf_raw(data: bytes, out_dir: Path, max_pages: int = 200,
                  max_bytes: int = 200 * 1024 * 1024) -> dict[str, Any]:
    """超限原卷拆成多个子 PDF：每块同时满足 ≤max_pages 页且 ≤max_bytes 字节。

    页数上限先定初值，块字节超限就在当前区间内折半页数重拆（单页仍超限才
    显性失败）。任何一块拆不出来整份交空 chunks，绝不偷偷漏页。
    """
    if _pdfium is None:
        return {"chunks": [], "warnings": [_MISSING_SPLIT]}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001 - 打不开照旧交白卷与原因
        return {"chunks": [], "warnings": [f"内置 PDF 渲染器打不开这份文件（{error}）"]}
    chunks: list[dict[str, Any]] = []
    try:
        total = len(document)
        if total <= 0:
            return {"chunks": [], "warnings": ["原卷没有可用页面"]}
        page_cap = max(1, int(max_pages or 1))
        byte_cap = max(1, int(max_bytes or 1))

        def build(start: int, end: int) -> bytes:
            part = _pdfium.PdfDocument.new()
            try:
                part.import_pages(document, pages=list(range(start, end)))
                tmp = out_dir / ("split_%d_%d.tmp.pdf" % (start, end))
                try:
                    part.save(str(tmp))
                    return tmp.read_bytes()
                finally:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
            finally:
                part.close()

        start = 0
        while start < total:
            end = min(start + page_cap, total)
            while True:
                try:
                    blob = build(start, end)
                except Exception as error:  # noqa: BLE001 - 拆坏不拖垮主进程
                    return {"chunks": [],
                            "warnings": [f"拆分第 {start + 1}–{end} 页失败（{error}）"]}
                if len(blob) <= byte_cap:
                    break
                if end - start <= 1:
                    return {"chunks": [], "warnings": [
                        "第 %d 页单页超过单文件 %.0f MB 上限，拆不开"
                        % (start + 1, byte_cap / (1024.0 * 1024.0))]}
                end = start + max(1, (end - start) // 2)
            name = "chunk_%04d.pdf" % (len(chunks) + 1)
            (out_dir / name).write_bytes(blob)
            chunks.append({"name": name, "page_start": start + 1,
                           "page_end": end, "pages": end - start,
                           "bytes": len(blob)})
            start = end
        return {"chunks": chunks, "warnings": []}
    finally:
        document.close()


def _normalized_box(value: Any) -> list[float] | None:
    """版面 bbox → 归一坐标；接受 0–1 或 0–1000 两种写法，越界一律 None。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    import math

    if any(not math.isfinite(item) for item in numbers):
        return None
    if max(numbers) > 1.0:
        if max(numbers) > 1000.0:
            return None
        numbers = [item / 1000.0 for item in numbers]
    x0, y0, x1, y1 = numbers
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if x0 < 0 or y0 < 0 or x1 > 1 or y1 > 1 or x1 <= x0 or y1 <= y0:
        return None
    if (x1 - x0) * (y1 - y0) > 0.92:
        return None
    return [x0, y0, x1, y1]


def crop_boxes_raw(data: bytes, boxes: list[dict[str, Any]], out_dir: Path,
                   dpi: int = 150, progress: Progress = None) -> dict[str, Any]:
    """按归一化 bbox 从原 PDF 页面裁图（最多 32 块、单块像素封顶）。"""
    if _pdfium is None:
        return {"crops": [], "warnings": [_MISSING_CROP]}
    if not isinstance(boxes, list) or not boxes:
        return {"crops": [], "warnings": ["没有可裁剪的版面框"]}
    dpi = max(72, min(200, int(dpi or 150)))
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001
        return {"crops": [], "warnings": [f"原 PDF 打不开，无法裁图（{error}）"]}
    made: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        total = len(document)
        for index, item in enumerate(boxes[:32]):
            if not isinstance(item, dict):
                warnings.append(f"第 {index + 1} 块版面框格式不对，已跳过")
                continue
            key = str(item.get("key") or f"box_{index}")
            try:
                page_no = int(item.get("page") or 0)
            except (TypeError, ValueError):
                page_no = 0
            bbox = _normalized_box(item.get("bbox"))
            if page_no < 1 or page_no > total or not bbox:
                warnings.append(f"{key} 页码或版面框无效，已跳过裁剪")
                continue
            _mark(progress, page_no, "crop")
            try:
                page = document[page_no - 1]
                try:
                    page_width, page_height = (float(v) for v in page.get_size())
                    x0, y0, x1, y1 = bbox
                    left = x0 * page_width
                    right = (1.0 - x1) * page_width
                    top = y0 * page_height
                    bottom = (1.0 - y1) * page_height
                    if page_width <= 0 or page_height <= 0:
                        raise ValueError("页面尺寸无效")
                    bitmap = page.render(scale=dpi / 72.0,
                                         crop=(left, bottom, right, top))
                    try:
                        width = int(bitmap.width)
                        height = int(bitmap.height)
                        if width <= 0 or height <= 0 or width * height > 4_000_000:
                            raise ValueError("裁块过大")
                        png = _png_from_bitmap(bitmap)
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            except Exception as error:  # noqa: BLE001
                warnings.append(f"{key} 裁剪失败（{error}）")
                continue
            name = _save_png(out_dir, "box_%03d.png" % index, png)
            made.append({"key": key, "page": page_no, "bbox": bbox,
                         "png": name, "width": width, "height": height})
        return {"crops": made, "warnings": warnings}
    finally:
        document.close()


def _gray_grid(png: bytes, width: int, height: int) -> tuple[int, int, bytes] | None:
    """72dpi 页图 → 固定列数灰度网格（0–255），用于低分辨率像素比对。"""
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(png)) as image:
            gray = image.convert("L")
            grid_h = max(1, min(FINGERPRINT_MAX_HEIGHT,
                                int(round(FINGERPRINT_WIDTH * height / float(width)))))
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1)
            small = gray.resize((FINGERPRINT_WIDTH, grid_h), resample)
            return FINGERPRINT_WIDTH, grid_h, bytes(small.tobytes())
    except Exception:  # noqa: BLE001
        return None


def page_fingerprints_raw(data: bytes, pages: list[int] | None = None,
                          max_pages: int = 80,
                          progress: Progress = None) -> dict[str, Any]:
    """原 PDF 逐页出 72dpi 灰度网格指纹；页数封顶，坏页跳过并记警告。"""
    if _pdfium is None:
        return {"pages": [], "total_pages": 0, "warnings": [_MISSING_OCR_RENDER]}
    try:
        document = _pdfium.PdfDocument(data)
    except Exception as error:  # noqa: BLE001
        return {"pages": [], "total_pages": 0,
                "warnings": [f"内置 PDF 渲染器打不开这份文件（{error}）"]}
    out: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        total = len(document)
        cap = max(1, int(max_pages or 80))
        if pages:
            wanted = sorted({int(value) for value in pages
                             if isinstance(value, (int, float)) and int(value) > 0})[:cap]
        else:
            wanted = list(range(1, min(total, cap) + 1))
        for page_no in wanted:
            if page_no > total:
                continue
            _mark(progress, page_no, "fingerprint")
            try:
                page = document[page_no - 1]
                try:
                    bitmap = page.render(scale=FINGERPRINT_DPI / 72.0)
                    try:
                        width = int(bitmap.width)
                        height = int(bitmap.height)
                        png = _png_from_bitmap(bitmap)
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            except Exception as error:  # noqa: BLE001
                warnings.append(f"第 {page_no} 页指纹渲染失败（{error}）")
                continue
            grid = _gray_grid(png, width, height)
            if grid is None:
                warnings.append(f"第 {page_no} 页指纹缩放失败")
                continue
            grid_w, grid_h, values = grid
            out.append({"page": page_no, "width": width, "height": height,
                        "grid_w": grid_w, "grid_h": grid_h,
                        "values": values.hex()})
        return {"pages": out, "total_pages": total, "warnings": warnings}
    finally:
        document.close()


__all__ = ["crop_boxes_raw", "crop_regions_raw", "normalize_for_ocr_raw",
           "page_count_raw", "page_digest_raw", "page_fingerprints_raw",
           "page_lines_raw", "page_pngs_raw", "page_snapshot",
           "render_pages_raw", "split_pdf_raw", "text_health_raw"]
