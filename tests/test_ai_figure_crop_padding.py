"""AI 识题裁图外扩回归（2026-12-14）。

钉住 ``figures._crop_png`` 两条口径：
1. AI 给的千分比 bbox 不再贴着墨迹直接裁，先横向约 0.8%、纵向约 7.5%
   （最少 12/32px）外扩并 clamp 到图像边界；
2. 外扩后的边仍触墨时，沿该方向继续外扩到空白行/列为止，遇到邻图前的
   空白带立刻停住，不串进隔壁图。

只用合成 PIL 图，不读生产库、不联网。
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-crop-padding-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from PIL import Image, ImageDraw  # noqa: E402

from jzo_editor_backend.ai.recognition import figures  # noqa: E402


def _size_of_png(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as decoded:
        return decoded.size


class CropPaddingTest(unittest.TestCase):
    def test_bbox_expanded_by_ratio_padding_on_wide_page(self) -> None:
        image = Image.new("RGB", (2039, 428), (255, 255, 255))
        data, width, height = figures._crop_png(image, (400, 300, 600, 700))
        # 2039×428 上横纵留白分别约 16px / 32px：407+32 × 172+64。
        self.assertEqual((width, height), (439, 236))
        self.assertEqual(_size_of_png(data), (439, 236))

    def test_padding_is_clamped_to_image_edges(self) -> None:
        image = Image.new("RGB", (100, 100), (255, 255, 255))
        _data, width, height = figures._crop_png(image, (0, 0, 50, 100))
        self.assertEqual((width, height), (17, 42))

    def test_touching_ink_expands_until_blank_band_without_neighbor(self) -> None:
        image = Image.new("RGB", (200, 200), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((38, 35, 145, 170), fill=(0, 0, 0))
        draw.rectangle((170, 35, 190, 170), fill=(0, 0, 0))
        data, width, height = figures._crop_png(image, (300, 400, 600, 600))
        # 初始像素框 (60,80)-(120,120)，留白后 (48,48)-(132,152) 四边仍触墨；
        # 向外扩到墨迹外第一圈空白：x 37..146、y 34..171，不碰 x>=170 的邻图。
        self.assertEqual((width, height), (110, 138))
        self.assertEqual(_size_of_png(data), (110, 138))

    def test_enclosing_frame_borders_are_kept_when_model_bbox_skips_them(self) -> None:
        # 模型只框住框内图形（如韦恩图的两个椭圆），四周方框线隔着一段空白：
        # 裁片必须扩到方框四条边外，不能把黑框裁掉。
        image = Image.new("RGB", (1000, 600), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((100, 100, 660, 400), outline=(0, 0, 0), width=3)
        draw.ellipse((160, 150, 420, 350), outline=(0, 0, 0), width=3)
        draw.ellipse((330, 150, 600, 350), outline=(0, 0, 0), width=3)
        # 千分比 bbox 对应像素 (160,150)-(600,350)，只盖住两个椭圆。
        data, width, height = figures._crop_png(image, (160, 250, 600, 583))
        # 方框外沿 (100,100)-(660,400) 再留 4px 白边：(96,96)-(665,405)。
        self.assertEqual((width, height), (569, 309))
        self.assertEqual(_size_of_png(data), (569, 309))
        decoded = Image.open(io.BytesIO(data)).convert("L")
        for box in ((0, 4, width, 7), (0, height - 7, width, height - 4),
                    (4, 0, 7, height), (width - 7, 0, width - 4, height)):
            low, _high = decoded.crop(box).getextrema()
            self.assertLess(low, 128, "四周方框线必须保留在裁片里：%r" % (box,))

    def test_transparent_background_is_treated_as_white(self) -> None:
        image = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((60, 80, 120, 120), fill=(0, 0, 0, 255))
        _data, width, height = figures._crop_png(image, (300, 400, 600, 600))
        # 透明区合成白底，不算墨；初始留白 (48,48)-(132,152) 后边界无墨，不再续扩。
        self.assertEqual((width, height), (84, 104))


if __name__ == "__main__":
    unittest.main(verbosity=2)
