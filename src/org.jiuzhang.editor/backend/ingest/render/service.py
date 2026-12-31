'原卷页面图：把拖进来的每一份卷子变成审核台左栏能看的页面。'
from __future__ import annotations
from typing import Any
from ...pending.assets import write_generated_asset
from .common import (  # noqa: F401 - 常量沿用旧路径对外
    FONT_SIZE,
    FOOTER_Y,
    LINE_HEIGHT,
    MARGIN_TOP,
    MARGIN_X,
    MAX_LINES,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    PDF_CROP_DPI,
    PDF_RENDER_DPI,
    TEXT_WIDTH,
    _FONT_FAMILY,
    _entry,
    _spread_pages,
)
from .pdf import (  # noqa: F401 - 测试按旧路径打桩
    _pdf_pages_builtin,
    _pdf_pages_pdftoppm,
    _pdfium,
    _parse_pdftotext,
    _pdftotext_words,
    _png_from_bitmap,
    crop_pdf_regions,
    pdf_page_lines,
    pdf_text_health,
)
from .furniture import (  # noqa: F401 - 测试按旧路径取用
    _bare_page_footer_lines,
)
from .regions import (  # noqa: F401 - 测试按旧路径取用
    _ink_rows,
    _line_words_text,
    _longest_number_run,
    _pdf_page_regions,
    _pdf_text_lines,
    _question_regions,
    _trim_to_ink,
    _words_region_text,
)
from .text import (  # noqa: F401 - 测试按旧路径取用
    _anchors,
    _char_width,
    _facsimile,
    _paginate,
    _svg_page,
    _wrap_line,
)
def build_pages(name: str, kind: str, data: bytes, text: str,
                documents: list[dict[str, Any]], on_crash: Any = None
                ) -> tuple[list[dict[str, Any]], list[int], list[str]]:
    '一个文件 → (页面图清单, 每道题来自第几页, 警告)。'
    warnings: list[str] = []
    count = max(0, len(documents))
    if kind == "image":
        mime = _image_mime(data)
        if not mime:
            return [], [], [f"{name}：图片格式认不出来，没生成原卷页"]
        name_on_disk = write_generated_asset(data, mime)
        return [_entry(name_on_disk, 1)], [1] * count, warnings
    if kind == "pdf":
        entries, pdf_warnings = _pdf_pages(data, on_crash=on_crash,
                                           include_regions=False)
        warnings.extend(pdf_warnings)
        return entries, _spread_pages(len(entries), count), warnings
    if not text.strip():
        return [], [], warnings
    facsimile, doc_pages = _facsimile(name, text, documents)
    return facsimile, doc_pages, warnings
def _image_mime(raw: bytes) -> str:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 12 and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    return ""
def _pdf_pages(data: bytes, on_crash: Any = None, *,
               include_regions: bool = True
               ) -> tuple[list[dict[str, Any]], list[str]]:
    'PDF 逐页出 PNG：先走随包分发的 pypdfium2，出不了图再找本机 ``pdftoppm``。'
    if include_regions:
        entries, warnings = _pdf_pages_builtin(data, on_crash=on_crash)
    else:
        entries, warnings = _pdf_pages_builtin(
            data, on_crash=on_crash, include_regions=False)
    if entries:
        return entries, warnings
    fallback, fallback_warnings = _pdf_pages_pdftoppm(data)
    warnings.extend(fallback_warnings)
    if fallback:
        return fallback, warnings
    return [], warnings
