'PDF → 原卷页图、自动切图与词级文字兜底。'
from __future__ import annotations
import glob
import hashlib
import html
import logging
import threading
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any
from collections import OrderedDict
from ...pending.assets import write_generated_asset
from . import page_normalize
from .common import PDF_CROP_DPI, PDF_RENDER_DPI, _entry
from .pdf_isolation import PdfCrash, run_pdf_job
try:  # 内置渲染器缺席只该降级，不该让整个模块导入失败。
    import pypdfium2 as _pdfium
except Exception:  # noqa: BLE001 - 缺库、坏 wheel 都按「没装上」处理
    _pdfium = None
logger = logging.getLogger(__name__)
_PDF_CACHE_LOCK = threading.Lock()
_PDF_CACHE: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_PDF_CACHE_MAX_ENTRIES = 8
_PDF_CACHE_MAX_BYTES = 64 * 1024 * 1024
_PDF_CACHE_STATE = {"bytes": 0}
def _pdf_cache_key(data: bytes) -> str:
    return hashlib.sha256(bytes(data or b"")).hexdigest()
def _pdf_cache_get(key: str) -> dict[str, Any]:
    with _PDF_CACHE_LOCK:
        entry = _PDF_CACHE.get(key)
        if entry is None:
            return {}
        _PDF_CACHE.move_to_end(key)
        return dict(entry)
def _pdf_cache_put(key: str, **fields: Any) -> None:
    with _PDF_CACHE_LOCK:
        entry = _PDF_CACHE.setdefault(key, {})
        entry.update(fields)
        size = 0
        for name in ("normalized_pdf",):
            value = entry.get(name)
            if isinstance(value, (bytes, bytearray)):
                size = max(size, len(value))
        rendered = entry.get("rendered_pages")
        if isinstance(rendered, list):
            size += sum(len(item.get("png") or b"") for item in rendered
                        if isinstance(item, dict))
        entry["_bytes"] = size
        _PDF_CACHE.move_to_end(key)
        while (len(_PDF_CACHE) > _PDF_CACHE_MAX_ENTRIES
               or sum(int(item.get("_bytes") or 0) for item in _PDF_CACHE.values())
               > _PDF_CACHE_MAX_BYTES):
            if len(_PDF_CACHE) <= 1:
                break
            _old_key, _old = _PDF_CACHE.popitem(last=False)
def clear_pdf_cache() -> None:
    """测试/换库清空 PDF 结果缓存。"""
    with _PDF_CACHE_LOCK:
        _PDF_CACHE.clear()
MATH_LOSS_MIN_MISSING = 20
MATH_LOSS_MIN_LINES = 3
MATH_LOSS_MIN_RATIO = 0.05
def math_loss_of(health: dict[str, Any]) -> bool:
    '合成/实测体检 → 数学缺字闸；字段口径只在这里定义一次。'
    missing = int(health.get("missing_chars") or 0)
    text_chars = int(health.get("text_chars") or 0)
    lines = int(health.get("missing_lines") or 0)
    total = text_chars + missing
    if missing < MATH_LOSS_MIN_MISSING or lines < MATH_LOSS_MIN_LINES or total <= 0:
        return False
    return missing / total >= MATH_LOSS_MIN_RATIO
def _empty_health() -> dict[str, Any]:
    return {"pages": 0, "text_chars": 0, "missing_chars": 0,
            "missing_lines": 0, "max_line_missing": 0,
            "has_text_layer": False, "garbled": False, "math_loss": False}
def _report_crash(crash: PdfCrash, on_crash: Any) -> None:
    """崩溃账交给调用方落 route.failures；记账本身失败也不许盖过崩溃。"""
    if on_crash is None:
        return
    try:
        on_crash(crash)
    except Exception:  # noqa: BLE001 - 记账失败只影响提示，不影响主流程
        logger.exception("PDF 崩溃账没记上：%s", crash.note())
def pdf_text_health(data: bytes, on_crash: Any = None) -> dict[str, Any]:
    'PDF 文本层体检：有没有字、读不读得出、数学字形丢没丢。'
    empty = _empty_health()
    if _pdfium is None:
        return empty
    key = _pdf_cache_key(data)
    cached = _pdf_cache_get(key).get("health")
    if isinstance(cached, dict):
        return dict(cached)
    try:
        job = run_pdf_job("text_health", data)
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return empty
    try:
        health = dict(job.payload.get("health") or empty)
        _pdf_cache_put(key, health=health)
        return health
    finally:
        job.close()
def pdf_page_lines(data: bytes, on_crash: Any = None) -> list[dict[str, Any]]:
    'PDF 文本层 → 每页行清单（页面点数尺寸 + 行坐标），版面探路专用。'
    if _pdfium is None:
        return []
    try:
        job = run_pdf_job("page_lines", data)
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return []
    try:
        return list(job.payload.get("pages") or [])
    finally:
        job.close()
def _pdf_pages_builtin(data: bytes, on_crash: Any = None,
                       include_regions: bool = True
                       ) -> tuple[list[dict[str, Any]], list[str]]:
    'pypdfium2（PDFium）逐页渲染；重活在子进程里，主进程只写资产。'
    if _pdfium is None:
        return [], ["内置 PDF 渲染器（pypdfium2）没有装上，原卷页图渲染不出来"]
    key = _pdf_cache_key(data)
    cache_key = key + (":r" if include_regions else ":n")
    cached = _pdf_cache_get(cache_key)
    rendered = cached.get("rendered_pages")
    if isinstance(rendered, list):
        entries: list[dict[str, Any]] = []
        for item in rendered:
            try:
                entries.append(_entry(
                    write_generated_asset(bytes(item.get("png") or b""), "image/png"),
                    int(item.get("page") or 0), width=item.get("width"),
                    height=item.get("height"), regions=item.get("regions")))
            except Exception:  # noqa: BLE001 - 单页写不进去不拖垮整份卷子
                continue
        return entries, [str(text) for text in (cached.get("rendered_warnings") or [])]
    extra = None if include_regions else {"include_regions": False}
    try:
        job = run_pdf_job("pages", data, extra=extra)
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return [], [crash.note()]
    entries: list[dict[str, Any]] = []
    try:
        payload = job.payload
        health = payload.get("health")
        page_count = int(payload.get("page_count") or 0)
        normalized = payload.get("normalized") if isinstance(
            payload.get("normalized"), dict) else {}
        updates: dict[str, Any] = {}
        if isinstance(health, dict):
            updates["health"] = dict(health)
        if page_count > 0:
            updates["page_count"] = page_count
        if normalized.get("ok"):
            pages = int(normalized.get("pages") or 0)
            if normalized.get("changed"):
                try:
                    blob = job.blob(normalized, "pdf")
                    updates.update(normalized_pdf=blob, normalized_pages=pages,
                                   normalized_changed=True)
                except Exception:  # noqa: BLE001 - 读不到规范化 PDF 就留给独立任务重算
                    pass
            else:
                updates.update(normalized_pdf=None, normalized_pages=pages,
                               normalized_changed=False)
        if updates:
            _pdf_cache_put(key, **updates)
        raw_pages: list[dict[str, Any]] = []
        raw_bytes = 0
        for item in payload.get("entries") or []:
            try:
                png = job.blob(item)
                raw_bytes += len(png)
                raw_pages.append({
                    "png": png, "page": int(item.get("page") or 0),
                    "width": item.get("width"), "height": item.get("height"),
                    "regions": item.get("regions") or [],
                })
                entries.append(_entry(
                    write_generated_asset(png, "image/png"), int(item.get("page") or 0),
                    width=item.get("width"), height=item.get("height"),
                    regions=item.get("regions")))
            except Exception:  # noqa: BLE001 - 单页资产写不进去不拖垮整份卷子
                continue
        warnings = [str(text) for text in (payload.get("warnings") or [])]
        if raw_pages and raw_bytes <= 32 * 1024 * 1024:
            _pdf_cache_put(cache_key, rendered_pages=raw_pages,
                           rendered_warnings=warnings)
        return entries, warnings
    finally:
        job.close()
def crop_pdf_regions(data: bytes, page_images: list[dict[str, Any]],
                     dpi: int = PDF_CROP_DPI, on_crash: Any = None
                     ) -> tuple[dict[int, list[dict[str, Any]]], list[str]]:
    '页图上的自动题块 → 从原 PDF 直接裁下来的 PNG（默认 300 dpi）。'
    if _pdfium is None:
        return {}, ["内置 PDF 渲染器（pypdfium2）没有装上，自动切图未执行"]
    try:
        job = run_pdf_job("crop", data, page_images=page_images, dpi=int(dpi))
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return {}, [crash.note()]
    crops: dict[int, list[dict[str, Any]]] = {}
    try:
        raw_crops = job.payload.get("crops") or {}
        for key, items in raw_crops.items():
            try:
                page_no = int(key)
            except (TypeError, ValueError):
                continue
            made: list[dict[str, Any]] = []
            for item in items or []:
                try:
                    png = job.blob(item)
                except Exception:  # noqa: BLE001 - 单块读不出来只跳过这一块
                    continue
                made.append({
                    "index": int(item.get("index") or 0),
                    "no": item.get("no") or int(item.get("index") or 0) + 1,
                    "region": item.get("region") or {},
                    "png": png,
                    "width": int(item.get("width") or 0),
                    "height": int(item.get("height") or 0),
                })
            if made:
                crops[page_no] = made
        return crops, [str(text) for text in (job.payload.get("warnings") or [])]
    finally:
        job.close()
def crop_pdf_boxes(data: bytes, boxes: list[dict[str, Any]], *,
                   dpi: int = 150, on_crash: Any = None
                   ) -> tuple[dict[str, bytes], list[str]]:
    '按归一化版面 bbox 从原 PDF 页面裁图；返回 ``{key: PNG 字节}`` 与警告。'
    if _pdfium is None:
        return {}, ["内置 PDF 渲染器（pypdfium2）没有装上，配图裁剪未执行"]
    clean = [dict(item) for item in boxes if isinstance(item, dict)]
    if not clean:
        return {}, []
    try:
        job = run_pdf_job("crop_boxes", data, extra={"boxes": clean, "dpi": int(dpi)})
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return {}, [crash.note()]
    out: dict[str, bytes] = {}
    try:
        for item in job.payload.get("crops") or []:
            try:
                key = str(item.get("key") or "")
                if key:
                    out[key] = job.blob(item)
            except Exception:  # noqa: BLE001 - 单块读不回来只跳过这一块
                continue
        return out, [str(text) for text in (job.payload.get("warnings") or [])]
    finally:
        job.close()
def pdf_page_fingerprints(data: bytes, page_numbers: list[Any] | None = None, *,
                          max_pages: int = 80, on_crash: Any = None
                          ) -> tuple[dict[str, Any], list[str]]:
    '原 PDF → 逐页 72dpi 灰度网格指纹；供原件绑定比对。'
    if _pdfium is None:
        return {"pages": [], "total_pages": 0}, [
            "内置 PDF 渲染器（pypdfium2）没有装上，原件绑定比对未执行"]
    extra: dict[str, Any] = {"max_pages": int(max_pages)}
    if page_numbers:
        extra["pages"] = [int(value) for value in page_numbers
                          if isinstance(value, (int, float)) and int(value) > 0]
    try:
        job = run_pdf_job("page_fingerprints", data, extra=extra)
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return {"pages": [], "total_pages": 0}, [crash.note()]
    try:
        rows: list[dict[str, Any]] = []
        for item in job.payload.get("pages") or []:
            try:
                values = bytes.fromhex(str(item.get("values") or ""))
                rows.append({
                    "page": int(item.get("page") or 0),
                    "width": int(item.get("width") or 0),
                    "height": int(item.get("height") or 0),
                    "grid_w": int(item.get("grid_w") or 0),
                    "grid_h": int(item.get("grid_h") or 0),
                    "values": values,
                })
            except (TypeError, ValueError):
                continue
        return ({"pages": rows, "total_pages": int(job.payload.get("total_pages") or 0)},
                [str(text) for text in (job.payload.get("warnings") or [])])
    finally:
        job.close()
def pdf_page_pngs(data: bytes, page_numbers: list[Any], *,
                  dpi: int = PDF_RENDER_DPI, on_crash: Any = None
                  ) -> tuple[int, dict[int, dict[str, Any]], list[str]]:
    '指定页码 → 逐页 PNG 字节（OCR 切题自己重渲染用），在子进程里跑。'
    if _pdfium is None:
        return 0, {}, ["内置 PDF 渲染器（pypdfium2）没有装上，OCR 切题未执行"]
    try:
        job = run_pdf_job("page_pngs", data, dpi=int(dpi),
                          extra={"pages": [int(value) for value in page_numbers or []]})
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return 0, {}, [crash.note()]
    rendered: dict[int, dict[str, Any]] = {}
    try:
        for item in job.payload.get("entries") or []:
            try:
                page_no = int(item.get("page") or 0)
                if page_no < 1:
                    continue
                rendered[page_no] = {
                    "png": job.blob(item),
                    "width": int(item.get("width") or 0),
                    "height": int(item.get("height") or 0),
                }
            except Exception:  # noqa: BLE001 - 单页读不回来只跳过这一页
                continue
        return (int(job.payload.get("total_pages") or 0), rendered,
                [str(text) for text in (job.payload.get("warnings") or [])])
    finally:
        job.close()
def normalize_pdf_for_ocr(data: bytes, *, dpi: int = PDF_RENDER_DPI,
                          on_crash: Any = None
                          ) -> tuple[bytes, int, bool]:
    '整卷 OCR 送云的 PDF：2-up/躺倒扫描页先规范化（转正、拆页、裁边）再拼回。'
    if _pdfium is None:
        return data, 0, False
    key = _pdf_cache_key(data)
    cached = _pdf_cache_get(key)
    if (int(dpi) == int(PDF_RENDER_DPI)
            and "normalized_pages" in cached and "normalized_changed" in cached):
        pdf = cached.get("normalized_pdf")
        if cached.get("normalized_changed") and isinstance(pdf, (bytes, bytearray)):
            return bytes(pdf), int(cached.get("normalized_pages") or 0), True
        if not cached.get("normalized_changed"):
            return data, int(cached.get("normalized_pages") or 0), False
    try:
        job = run_pdf_job("normalize_ocr", data, dpi=int(dpi))
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return data, 0, False
    try:
        payload = job.payload
        pages = int(payload.get("pages") or 0)
        if not payload.get("changed"):
            if int(dpi) == int(PDF_RENDER_DPI):
                _pdf_cache_put(key, normalized_pdf=None,
                               normalized_pages=pages, normalized_changed=False)
            return data, pages, False
        blob = job.blob(payload, "pdf")
        if int(dpi) == int(PDF_RENDER_DPI):
            _pdf_cache_put(key, normalized_pdf=blob,
                           normalized_pages=pages, normalized_changed=True)
        return blob, pages, True
    except Exception:  # noqa: BLE001 - 结果读不出按未改动处理，送原始 PDF
        return data, 0, False
    finally:
        job.close()
def split_pdf(data: bytes, *, max_pages: int = 200,
              max_bytes: int = 200 * 1024 * 1024,
              on_crash: Any = None) -> tuple[list[dict[str, Any]], list[str]]:
    '超限原卷拆成多个子 PDF（每块同时不超过页数/字节上限），在子进程里跑。'
    if _pdfium is None:
        return [], ["内置 PDF 渲染器（pypdfium2）没有装上，原卷拆分不了"]
    try:
        job = run_pdf_job("split", data, extra={
            "max_pages": int(max_pages), "max_bytes": int(max_bytes)})
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return [], [crash.note()]
    try:
        chunks: list[dict[str, Any]] = []
        for item in job.payload.get("chunks") or []:
            try:
                blob = job.blob(item, "name")
                chunks.append({
                    "name": str(item.get("name") or "chunk.pdf"),
                    "data": blob,
                    "page_start": int(item.get("page_start") or 0),
                    "page_end": int(item.get("page_end") or 0),
                    "pages": int(item.get("pages") or 0),
                })
            except Exception:  # noqa: BLE001 - 子文件读不出来整份不送，免得漏页
                return [], ["拆分后的子文件读不出来"]
        return chunks, [str(text) for text in (job.payload.get("warnings") or [])]
    finally:
        job.close()
def pdf_page_count(data: bytes, on_crash: Any = None) -> tuple[int, str]:
    '整份 PDF 的页数（整卷判定用），在子进程里数。'
    if _pdfium is None:
        return 0, "内置 PDF 渲染器（pypdfium2）没有装上"
    key = _pdf_cache_key(data)
    cached = _pdf_cache_get(key).get("page_count")
    if isinstance(cached, int) and cached > 0:
        return cached, ""
    try:
        job = run_pdf_job("page_count", data)
    except PdfCrash as crash:
        _report_crash(crash, on_crash)
        return 0, crash.note()
    try:
        pages = int(job.payload.get("pages") or 0)
        open_error = str(job.payload.get("open_error") or "")
        if pages > 0:
            _pdf_cache_put(key, page_count=pages)
        return pages, open_error
    finally:
        job.close()
def _png_from_bitmap(bitmap: Any, raw: bytes | None = None) -> bytes:
    'PDFium 位图 → 纯标准库 PNG 字节（RGB，无依赖 Pillow）。'
    width = int(bitmap.width)
    height = int(bitmap.height)
    stride = int(bitmap.stride)
    channels = int(bitmap.n_channels)
    if channels not in (3, 4):
        raise ValueError("不认识的 PDF 位图通道数：" + str(channels))
    if raw is None:
        raw = bytes(bitmap.buffer)
    pixel_bytes = channels
    rows: list[bytes] = []
    for y in range(height):
        start = y * stride
        line = raw[start:start + width * pixel_bytes]
        rgb = bytearray(width * 3)
        if bitmap.rev_byteorder:
            rgb[0::3] = line[0::3]
            rgb[1::3] = line[1::3]
            rgb[2::3] = line[2::3]
        else:
            rgb[0::3] = line[2::3]
            rgb[1::3] = line[1::3]
            rgb[2::3] = line[0::3]
        rows.append(b"\x00" + bytes(rgb))
    return (_PNG_SIGNATURE
            + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + _png_chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
            + _png_chunk(b"IEND", b""))
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", checksum)
_PDFTOTEXT_PAGE = re.compile(r"<page\b[^>]*>(.*?)</page>", re.S)
_PDFTOTEXT_WORD = re.compile(r"<word\b([^>]*)>(.*?)</word>", re.S)
_PDFTOTEXT_BOX = re.compile(r'(xMin|yMin|xMax|yMax)="([-0-9.]+)"')
_pdftotext_paths: list[str] | None = None
def _pdftotext_candidates() -> list[str]:
    '本机上所有 ``pdftotext``：PATH 优先，再补 TeX Live / MiKTeX / Poppler 的常见位置。'
    found: list[str] = []
    def add(path: Any) -> None:
        text = str(path or "")
        if text and os.path.isfile(text) and text not in found:
            found.append(text)
    add(shutil.which("pdftotext"))
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if folder:
            add(Path(folder) / ("pdftotext.exe" if os.name == "nt" else "pdftotext"))
    patterns = (
        "C:/texlive/*/bin/windows/pdftotext.exe",
        "C:/texlive/*/bin/win32/pdftotext.exe",
        "C:/Program Files/MiKTeX/miktex/bin/x64/pdftotext.exe",
        "C:/Program Files/poppler*/bin/pdftotext.exe",
        "C:/Program Files (x86)/poppler*/bin/pdftotext.exe",
        "/usr/bin/pdftotext",
        "/usr/local/bin/pdftotext",
        "/opt/homebrew/bin/pdftotext",
    )
    for pattern in patterns:
        for path in sorted(glob.glob(pattern)):
            add(path)
    return found
def _parse_pdftotext(raw: bytes) -> dict[int, list[dict[str, Any]]]:
    '``-bbox-layout`` 的 XHTML → ``{页码: [词]}``；词坐标是左上原点的点。'
    text = raw.decode("utf-8", "replace")
    pages: dict[int, list[dict[str, Any]]] = {}
    for page_no, block in enumerate(_PDFTOTEXT_PAGE.findall(text), start=1):
        words: list[dict[str, Any]] = []
        for attrs, content in _PDFTOTEXT_WORD.findall(block):
            box = dict(_PDFTOTEXT_BOX.findall(attrs))
            try:
                word = {
                    "text": html.unescape(content).strip(),
                    "left": float(box["xMin"]),
                    "top": float(box["yMin"]),
                    "right": float(box["xMax"]),
                    "bottom": float(box["yMax"]),
                }
            except (KeyError, ValueError):
                continue
            if word["text"]:
                words.append(word)
        if words:
            pages[page_no] = words
    return pages
def _pdftotext_words(data: bytes, max_pages: int) -> dict[int, list[dict[str, Any]]]:
    """PDF → 按页的词清单；没有能用的 Poppler 就交空表（不报警、不阻挡流程）。"""
    global _pdftotext_paths
    if max_pages <= 0:
        return {}
    if _pdftotext_paths is None:
        _pdftotext_paths = _pdftotext_candidates()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for index, exe in enumerate(list(_pdftotext_paths)):
        command = [exe, "-bbox-layout", "-enc", "UTF-8", "-f", "1",
                   "-l", str(max_pages), "-", "-"]
        try:
            result = subprocess.run(command, input=data, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, check=False,
                                    timeout=90, creationflags=flags)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode != 0 or b"<word" not in result.stdout:
            continue
        pages = _parse_pdftotext(result.stdout)
        if not pages:
            continue
        if index:
            _pdftotext_paths.insert(0, _pdftotext_paths.pop(index))
        return pages
    return {}
def _pdf_pages_pdftoppm(data: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    """开发机兜底：本机有 ``pdftoppm`` 就逐页出 PNG，没有就交白卷说明。"""
    exe = shutil.which("pdftoppm")
    if not exe:
        return [], ["本机也没有 pdftoppm 兜底，原卷页图渲染不出来"]
    entries: list[dict[str, Any]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="jz-pdf-") as folder:
            source = Path(folder) / "source.pdf"
            source.write_bytes(data)
            prefix = Path(folder) / "page"
            command = [exe, "-png", "-r", str(PDF_RENDER_DPI), "-f", "1",
                       str(source), str(prefix)]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(command, check=False, timeout=600, creationflags=flags,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            rendered = sorted(
                Path(folder).glob("page-*.png"),
                key=lambda path: int(re.sub(r"\D", "", path.stem) or 0),
            )
            page_no = 0
            for path in rendered:
                raw = path.read_bytes()
                if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                    continue
                try:
                    try:
                        pieces = page_normalize.normalize_png(raw)
                    except Exception:  # noqa: BLE001 - 规范化失败保留原页图
                        pieces = None
                    for piece in pieces or [{"png": raw, "changed": False}]:
                        page_no += 1
                        extra = {}
                        if piece.get("changed"):
                            extra = {"width": piece.get("width"),
                                     "height": piece.get("height")}
                        entries.append(_entry(
                            write_generated_asset(piece.get("png") or raw, "image/png"),
                            page_no, **extra))
                except Exception:  # noqa: BLE001 - 单页太大事小，不拖垮整份卷子
                    continue
    except (OSError, subprocess.SubprocessError):
        return [], []
    return entries, []
