"""按内容魔数认文件类型：文件名丢了后缀时，用字节把后缀补回来。

只认录题链路真正支持的格式：PDF、Word（.docx）与图片（PNG / JPEG / WebP）。
ZIP 容器必须再确认里面有 ``word/`` 正文才算 Word——普通压缩包不能冒充 .docx。
认不出时返回空后缀和一句人话原因，由调用方拒绝建批，绝不静默落占位题。
"""

from __future__ import annotations

import io
import zipfile

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

UNSUPPORTED_HINT = ("请把文件改名为带正确后缀（.pdf / .docx / .png / .jpg / .webp）"
                    "后重新导入。")


def _is_docx(data: bytes) -> bool:
    """ZIP 里有没有 Word 正文；普通压缩包（没有 word/*.xml）不算。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return any(name.startswith("word/") and name.endswith(".xml")
                       for name in archive.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return False


def sniff(data: bytes) -> tuple[str, str]:
    """``(后缀, 说明)``：认出就带点后缀，认不出后缀为空串、说明写人话。"""
    if not data:
        return "", "文件是空的"
    if data.startswith(PDF_MAGIC):
        return ".pdf", "PDF 文档"
    if data.startswith(PNG_MAGIC):
        return ".png", "PNG 图片"
    if data.startswith(JPEG_MAGIC):
        return ".jpg", "JPEG 图片"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp", "WebP 图片"
    if data.startswith(b"PK\x03\x04"):
        if _is_docx(data):
            return ".docx", "Word 文档"
        return "", "压缩包，但不是 Word(.docx)"
    if data.startswith(OLE_MAGIC):
        return "", "老式 Office 文档（.doc/.xls），请另存为 .docx 再导入"
    return "", "内容不是 PDF / Word(.docx) / 图片"


def unsupported_message(name: str, reason: str = "") -> str:
    """认不出类型时的统一人话：文件名＋原因＋怎么做。"""
    return "%s：认不出文件类型——%s。%s" % (name, reason or "未知格式", UNSUPPORTED_HINT)
