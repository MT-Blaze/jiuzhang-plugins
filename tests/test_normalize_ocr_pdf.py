"""整卷 OCR 送云前的 PDF 规范化回归（B-067 2-up 旋转扫描卷）。

整卷 MinerU 只吃 PDF 字节；2-up 拼版/躺倒扫描卷不先转正拆页，云端只认出零散几块。
钉住：
1. 旋转 2-up 拼版 PDF → 规范化为 2 页正向单页，页数/朝向正确；
2. 普通单页 PDF 原样返回（字节不变、changed=False）；
3. ``mineru_whole.decide_pdf`` 对有改动的卷送出规范化后的 PDF，同时保留原始
   ``source_sha256``（whole_text.stash 核对来源指纹要用它）。
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
EDITOR_BACKEND = REPO_ROOT / "src" / "org.jiuzhang.editor" / "backend"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"
for _path in (OPERATOR_ROOT,):
    if str(_path) not in sys.path:
        sys.path.append(str(_path))
if "jzo_editor_backend" not in sys.modules:
    _pkg = types.ModuleType("jzo_editor_backend")
    _pkg.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = _pkg

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-normalize-ocr-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.recognize import mineru_whole  # noqa: E402
from jzo_editor_backend.ingest.render import pdf as page_pdf  # noqa: E402

INK = (20, 20, 20)
RED = (200, 25, 25)
BLUE = (25, 25, 200)


def _draw_text_lines(draw: ImageDraw.ImageDraw, x0: int, y0: int,
                     count: int = 7, *, step: int = 86) -> None:
    lengths = [300, 230, 330, 260, 310, 240, 290, 270]
    y = y0
    for index in range(count):
        length = lengths[index % len(lengths)]
        draw.rectangle([x0, y, x0 + length, y + 15], fill=INK)
        draw.rectangle([x0, y + 28, x0 + 205, y + 38], fill=INK)
        y += step


def _single_page() -> Image.Image:
    image = Image.new("RGB", (800, 1130), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([70, 60, 270, 96], fill=RED)
    _draw_text_lines(draw, 70, 180, 8, step=92)
    draw.rectangle([620, 1030, 730, 1062], fill=BLUE)
    return image


def _spread(width: int = 1200, height: int = 848) -> Image.Image:
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for x0, color in ((90, RED), (690, BLUE)):
        draw.rectangle([x0 + 110, 46, x0 + 320, 78], fill=color)
        _draw_text_lines(draw, x0, 130, 7, step=84)
    return image


def _pdf_bytes(*images: Image.Image) -> bytes:
    buffer = io.BytesIO()
    first, rest = images[0], list(images[1:])
    if rest:
        first.save(buffer, "PDF", resolution=200.0, save_all=True, append_images=rest)
    else:
        first.save(buffer, "PDF", resolution=200.0)
    return buffer.getvalue()


def _render_pages(data: bytes) -> list[np.ndarray]:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(data)
    try:
        pages = []
        for index in range(len(document)):
            page = document[index]
            try:
                bitmap = page.render(scale=1.0)
                try:
                    pages.append(np.asarray(bitmap.to_pil().convert("RGB")))
                finally:
                    bitmap.close()
            finally:
                page.close()
        return pages
    finally:
        document.close()


class NormalizeOcrPdfTest(unittest.TestCase):
    def test_rotated_spread_rebuilt_as_two_upright_pages(self) -> None:
        data = _pdf_bytes(_spread().rotate(90, expand=True))
        normalized, pages, changed = page_pdf.normalize_pdf_for_ocr(data)
        self.assertTrue(changed)
        self.assertEqual(pages, 2)
        self.assertNotEqual(normalized, data)
        rendered = _render_pages(normalized)
        self.assertEqual(len(rendered), 2)
        for image in rendered:
            self.assertGreater(image.shape[0], image.shape[1], "拆出页应为竖向单页")
        # 第 1 页（左页）只有红标、第 2 页（右页）只有蓝标，顺序先左后右。
        first, second = rendered
        red = lambda img: int(((img[..., 0] > 150) & (img[..., 2] < 100)).sum())
        blue = lambda img: int(((img[..., 2] > 150) & (img[..., 0] < 100)).sum())
        self.assertGreater(red(first), 100)
        self.assertEqual(blue(first), 0)
        self.assertGreater(blue(second), 100)
        self.assertEqual(red(second), 0)

    def test_plain_single_page_is_sent_unchanged(self) -> None:
        data = _pdf_bytes(_single_page())
        normalized, pages, changed = page_pdf.normalize_pdf_for_ocr(data)
        self.assertFalse(changed)
        self.assertEqual(normalized, data)
        self.assertEqual(pages, 1)

    def test_decide_pdf_sends_normalized_pdf_and_keeps_source_sha(self) -> None:
        data = _pdf_bytes(_spread().rotate(90, expand=True))
        decision = mineru_whole.decide_pdf("样卷.pdf", data)
        self.assertTrue(decision["ok"])
        self.assertTrue(decision["normalized_ocr"])
        self.assertEqual(decision["pages"], 2)
        self.assertEqual(decision["source_sha256"], hashlib.sha256(data).hexdigest())
        self.assertNotEqual(
            hashlib.sha256(decision["data"]).hexdigest(), decision["source_sha256"])

    def test_decide_pdf_plain_pdf_keeps_original_bytes(self) -> None:
        data = _pdf_bytes(_single_page())
        decision = mineru_whole.decide_pdf("普通卷.pdf", data)
        self.assertTrue(decision["ok"])
        self.assertFalse(decision["normalized_ocr"])
        self.assertEqual(decision["pages"], 1)
        self.assertEqual(decision["data"], data)


if __name__ == "__main__":
    unittest.main()
