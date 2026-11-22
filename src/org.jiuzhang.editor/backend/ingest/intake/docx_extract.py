"""Word 完整解析结果：正文、警告、整页扫描信号、图形清单与按序取出的图字节。

A/B 类正文里保留 ``$...$`` 与 ``[公式图:N]`` 占位；C 类只交整页图信号；
D 类本阶段退回纯文本并给出排版警告。只读 ``word/media/`` 下的图片；OLE 的
``word/embeddings/`` 不是图片预览，留在 graphics 里由上层告警。
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field

from . import docx_classify

__all__ = ["DocxExtract", "extract_docx_document_full"]


@dataclass
class DocxExtract:
    text: str
    warnings: list[str] = field(default_factory=list)
    page_only: bool = False
    graphics: list[docx_classify.GraphicObject] = field(default_factory=list)
    media_by_index: dict[int, bytes] = field(default_factory=dict)


def extract_docx_document_full(data: bytes) -> DocxExtract:
    """``.docx`` → 正文＋图形清单＋按图形序号取出的 word/media 字节。"""
    from .text import IngestError, extract_docx_text

    try:
        result = docx_classify.classify_docx(data)
    except zipfile.BadZipFile as exc:
        raise IngestError("这个 .docx 文件损坏，解不开") from exc
    except docx_classify.DocxProbeError as exc:
        raise IngestError(str(exc)) from exc
    if result.page_only:
        return DocxExtract("", list(result.warnings), True, result.graphics, {})
    if result.kind == "D":
        return DocxExtract(extract_docx_text(data), list(result.warnings),
                           False, result.graphics, {})
    media_by_index: dict[int, bytes] = {}
    if result.graphics:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            for graphic in result.graphics:
                media = str(graphic.media or "")
                if not graphic.has_image or ".." in media:
                    continue
                if not media.startswith(docx_classify.MEDIA_PREFIX) \
                        or media not in names:
                    continue
                try:
                    media_by_index[graphic.index] = archive.read(media)
                except (KeyError, OSError, RuntimeError):
                    continue
    return DocxExtract(result.text, list(result.warnings), False,
                       result.graphics, media_by_index)
