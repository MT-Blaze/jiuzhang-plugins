"""成品 PDF 预览存储与页面栅格化。

参考 JudgePeach/math-question-bank 的 paper_pdf_preview.py（AGPL-3.0-only，已修改）：
本机未安装 PyMuPDF 时改用 TeX Live 自带的 ``pdfinfo`` / ``pdftoppm``，
不引入联网 CDN，也不新增 Python 依赖。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import latex_compile

_MAX_DOCUMENTS = 6
_MAX_BYTES = 128 * 1024 * 1024
_MAX_PAGES = 48
_documents: OrderedDict[str, bytes] = OrderedDict()
_info_cache: OrderedDict[str, list[list[float]]] = OrderedDict()
_page_cache: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
_lock = threading.Lock()
_render_lock = threading.Lock()


def _pdf_digest(pdf: bytes) -> str:
    return hashlib.sha1(pdf).hexdigest()


def _pdfinfo() -> str | None:
    return latex_compile._tool("pdfinfo")


def _pdftoppm() -> str | None:
    return latex_compile._tool("pdftoppm")


def _page_info(pdf: bytes, target: str = "student") -> list[list[float]]:
    tool = _pdfinfo()
    fallback = [842.0, 595.0] if target == "sheet" else [595.28, 841.89]
    if not tool:
        return [fallback]
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
        handle.write(pdf)
        temp_path = handle.name
    try:
        proc = subprocess.run(
            [tool, temp_path], capture_output=True, text=True, timeout=15,
            encoding="utf-8", errors="replace",
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        pages_match = re.search(r"Pages:\s+(\d+)", output)
        count = int(pages_match.group(1)) if pages_match else 1
        size_match = re.search(r"Page size:\s+([\d.]+)\s+x\s+([\d.]+)", output)
        size = [float(size_match.group(1)), float(size_match.group(2))] if size_match else fallback
        return [size for _ in range(max(1, min(count, 500)))]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return [fallback]
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except OSError:
            pass


def publish(pdf: bytes, target: str = "student") -> dict[str, Any]:
    if len(pdf) > _MAX_BYTES:
        raise ValueError("PDF 体积过大，无法建立成品预览")
    digest = _pdf_digest(pdf)
    with _lock:
        cached = _info_cache.get(digest)
        if cached is not None:
            _info_cache.move_to_end(digest)
            pages = [list(item) for item in cached]
    if cached is None:
        pages = _page_info(pdf, target)
        with _lock:
            _info_cache[digest] = [list(item) for item in pages]
            _info_cache.move_to_end(digest)
            while len(_info_cache) > 32:
                _info_cache.popitem(last=False)
    preview_id = uuid4().hex
    with _lock:
        _documents[preview_id] = pdf
        while len(_documents) > _MAX_DOCUMENTS or sum(
                len(item) for item in _documents.values()) > _MAX_BYTES:
            _documents.popitem(last=False)
    return {"preview_id": preview_id, "pages": pages, "page_count": len(pages)}


def get_pdf(preview_id: str) -> bytes:
    with _lock:
        pdf = _documents[preview_id]
        _documents.move_to_end(preview_id)
        return pdf


def render_page(preview_id: str, number: int, dpi: int = 110) -> bytes:
    pdf = get_pdf(preview_id)
    cache_key = (_pdf_digest(pdf), int(number), int(dpi))
    with _lock:
        cached = _page_cache.get(cache_key)
        if cached is not None:
            _page_cache.move_to_end(cache_key)
            return cached
    tool = _pdftoppm()
    if not tool:
        raise RuntimeError("未检测到 pdftoppm，无法渲染预览页面；可直接导出 PDF")
    with _render_lock, tempfile.TemporaryDirectory(prefix="jzo-papergen-prev-") as temp_dir:
        root = Path(temp_dir)
        pdf_path = root / "preview.pdf"
        pdf_path.write_bytes(pdf)
        prefix = root / "page"
        proc = subprocess.run(
            [tool, "-png", "-r", str(dpi), "-f", str(number), "-l", str(number),
             "-singlefile", str(pdf_path), str(prefix)],
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        image_path = root / "page.png"
        if proc.returncode != 0 or not image_path.is_file():
            message = ((proc.stderr or "") + (proc.stdout or "")).strip()[:300]
            raise RuntimeError("预览页面渲染失败：" + (message or "pdftoppm 没有产出图片"))
        image = image_path.read_bytes()
    with _lock:
        _page_cache[cache_key] = image
        _page_cache.move_to_end(cache_key)
        while len(_page_cache) > _MAX_PAGES:
            _page_cache.popitem(last=False)
    return image


def clear() -> None:
    with _lock:
        _documents.clear()
        _info_cache.clear()
        _page_cache.clear()


__all__ = ["clear", "get_pdf", "publish", "render_page"]
