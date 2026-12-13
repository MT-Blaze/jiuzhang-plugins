"""图片黑名单：按 sha256 精确 + pHash 相似记账、消费时摘引用。

只读临时目录，绝不碰工作区生产黑名单/配图库。
"""

from __future__ import annotations

import hashlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EDITOR_BACKEND = REPO_ROOT / "src" / "org.jiuzhang.editor" / "backend"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"
if str(OPERATOR_ROOT) not in sys.path:
    sys.path.append(str(OPERATOR_ROOT))
if "jzo_editor_backend" not in sys.modules:
    package = types.ModuleType("jzo_editor_backend")
    package.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = package

from jzo_editor_backend.pending import image_blacklist  # noqa: E402

try:  # 宿主 venv 带 Pillow；纯 stdlib 环境里 pHash 用例跳过，不拖垮别的用例。
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - 只在没装 Pillow 的环境命中
    Image = None
    ImageDraw = None

NEEDS_PIL = unittest.skipIf(Image is None, "需要 Pillow 生成测试图")


def _png_bytes(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _jpeg_bytes(image, quality: int = 40) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def _structured_image(size: int = 256):
    """带明显低频块 + 粗条纹的确定性图案（模拟带机构水印的配图）。"""
    image = Image.new("RGB", (size, size), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, size // 2, size // 3], fill=(18, 18, 18))
    draw.rectangle([size // 2, size // 3, size, 2 * size // 3], fill=(120, 120, 120))
    draw.rectangle([0, 2 * size // 3, size // 4, size], fill=(40, 40, 40))
    draw.rectangle([size // 4, 2 * size // 3, size, size], fill=(200, 200, 200))
    for index in range(6):
        top = 10 + index * 38
        draw.line([(size // 6, top), (size * 5 // 6, top + 8)],
                  fill=(255, 255, 255), width=5)
    return image


def _unrelated_image(size: int = 256):
    """结构与上面的图完全不同的图案：横条纹 + 大圆。"""
    image = Image.new("RGB", (size, size), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for index in range(8):
        top = index * size // 8
        draw.rectangle([0, top, size, top + size // 16],
                       fill=(0, 0, 0) if index % 2 else (230, 230, 230))
    draw.ellipse([size // 4, size // 4, 3 * size // 4, 3 * size // 4],
                 fill=(90, 90, 90))
    return image


def _tinted_variant(image):
    """只把右下角一块调亮：实测与原图汉明距离 2（>0 且远小于阈值 8）。"""
    clone = image.copy()
    width, height = clone.size
    ImageDraw.Draw(clone).rectangle(
        [width // 2, 2 * height // 3, width, height], fill=(175, 175, 175))
    return clone


class ImageBlacklistTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.pending = self.root / "pending_assets"
        self.uploads = self.root / "uploads"
        self.pool = self.root / "pool_assets"
        for folder in (self.pending, self.uploads, self.pool):
            folder.mkdir(parents=True)
        self.roots = {
            "pending": self.pending,
            "uploads": self.uploads,
            "pool": self.pool,
        }
        self.raw = b"\x89PNG\r\n\x1a\nwatermark-bytes"
        self.digest = hashlib.sha256(self.raw).hexdigest()
        (self.pending / "pimg_wm.png").write_bytes(self.raw)
        self.uri = "/static/pending/pimg_wm.png"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---------------------------------------------------------------- 原有行为

    def test_add_by_uri_writes_toml_and_is_idempotent(self) -> None:
        entry = image_blacklist.add(uri=self.uri, note="二维码水印",
                                    root=self.root, roots=self.roots)
        self.assertEqual(entry.sha256, self.digest)
        # 假 PNG 字节解不出图：sha256 照常记账，phash 留空，绝不因为坏图报错。
        self.assertEqual(entry.phash, "")
        self.assertTrue(image_blacklist.is_blocked(self.digest, self.root))
        self.assertTrue(image_blacklist.uri_is_blocked(
            self.uri, self.root, self.roots))
        path = image_blacklist.blacklist_path(self.root)
        text = path.read_text(encoding="utf-8")
        self.assertIn("[images.", text)
        self.assertIn(self.digest, text)
        self.assertIn("二维码水印", text)
        self.assertIn("phash_threshold = 8", text)
        self.assertEqual(image_blacklist.load_threshold(self.root), 8)

        # 同一张图再拉一次：只更新备注，不新增条目。
        image_blacklist.add(uri=self.uri, note="同一张", root=self.root, roots=self.roots)
        entries = image_blacklist.load_entries(self.root)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[self.digest].note, "同一张")

    def test_bad_uri_or_missing_file_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            image_blacklist.add(uri="/static/pending/missing.png",
                                root=self.root, roots=self.roots)
        with self.assertRaises(ValueError):
            image_blacklist.add(uri="/static/icons/icon.png",
                                root=self.root, roots=self.roots)
        with self.assertRaises(ValueError):
            image_blacklist.add(uri="/static/pending/../../etc/passwd",
                                root=self.root, roots=self.roots)
        self.assertEqual(image_blacklist.load_entries(self.root), {})

    def test_corrupt_toml_degrades_to_empty(self) -> None:
        image_blacklist.blacklist_path(self.root).write_text("[[[not toml", encoding="utf-8")
        self.assertEqual(image_blacklist.load_entries(self.root), {})
        self.assertFalse(image_blacklist.is_blocked(self.digest, self.root))
        self.assertEqual(image_blacklist.load_threshold(self.root), 8)
        self.assertFalse(image_blacklist.match_bytes(self.raw, self.root).hit)

    def test_drop_blocked_cleans_images_options_and_text(self) -> None:
        document = {
            "stem": "看图 ![](%s) 继续" % self.uri,
            "solution": "解析 ![](asset://img_sol) 结论",
            "options": [
                {"key": "A", "content": "选项 ![](%s)" % self.uri,
                 "image_ids": ["img_opt", "img_keep"]},
                {"key": "B", "content": "B", "image_ids": ["img_keep"]},
            ],
            "images": [
                {"id": "img_opt", "role": "option", "uri": self.uri},
                {"id": "img_keep", "role": "stem", "uri": "/static/pending/keep.png"},
                {"id": "img_sol", "role": "solution", "uri": "/static/pending/sol.png"},
            ],
        }
        image_blacklist.drop_blocked(
            document,
            blocked_ids={"img_opt", "img_sol"},
            blocked_uris={self.uri},
        )
        self.assertNotIn(self.uri, document["stem"])
        self.assertNotIn("asset://img_sol", document["solution"])
        self.assertEqual([image["id"] for image in document["images"]], ["img_keep"])
        self.assertEqual(document["options"][0]["image_ids"], ["img_keep"])
        self.assertNotIn(self.uri, document["options"][0]["content"])
        self.assertEqual(document["options"][1]["image_ids"], ["img_keep"])

    def test_strip_refs_removes_markdown_and_tex_only(self) -> None:
        text = ("前 ![](/static/pending/a.png) 中 "
                "\\includegraphics[width=3cm]{/static/pending/a.png} "
                "后 asset://img_1 字")
        cleaned = image_blacklist.strip_refs(
            text, ["/static/pending/a.png", "asset://img_1"])
        self.assertNotIn("/static/pending/a.png", cleaned)
        self.assertNotIn("asset://img_1", cleaned)
        self.assertIn("前", cleaned)
        self.assertIn("中", cleaned)
        self.assertIn("后", cleaned)
        self.assertIn("字", cleaned)

    # ---------------------------------------------------------------- pHash 兜底

    @NEEDS_PIL
    def test_phash_matches_rescaled_and_recompressed_variants(self) -> None:
        base = _structured_image()
        base_raw = _png_bytes(base)
        (self.pending / "pimg_base.png").write_bytes(base_raw)
        entry = image_blacklist.add(uri="/static/pending/pimg_base.png",
                                    note="水印原图", root=self.root, roots=self.roots)
        self.assertRegex(entry.phash, r"^[0-9a-f]{16}$")
        self.assertEqual(entry.phash, image_blacklist.phash_of_bytes(base_raw))

        variants = {
            "0.5x": _png_bytes(base.resize((128, 128), Image.LANCZOS)),
            "2x": _png_bytes(base.resize((512, 512), Image.LANCZOS)),
            "jpeg-q40": _jpeg_bytes(base, 40),
        }
        for label, raw in variants.items():
            with self.subTest(label=label):
                self.assertNotEqual(hashlib.sha256(raw).hexdigest(), entry.sha256)
                matched = image_blacklist.match_bytes(raw, self.root)
                self.assertTrue(matched.hit)
                self.assertEqual(matched.reason, "phash")
                self.assertEqual(matched.entry.sha256, entry.sha256)
                self.assertLessEqual(matched.distance, 8)
                self.assertGreaterEqual(matched.distance, 0)

        # 旧 uri 入口也要跟着兜底：把缩放图写进 pending 再按 uri 核。
        (self.pending / "pimg_half.png").write_bytes(variants["0.5x"])
        self.assertTrue(image_blacklist.match_uri(
            "/static/pending/pimg_half.png", self.root, self.roots).hit)

    @NEEDS_PIL
    def test_unrelated_image_is_not_blocked_by_phash(self) -> None:
        base = _structured_image()
        (self.pending / "pimg_base.png").write_bytes(_png_bytes(base))
        entry = image_blacklist.add(uri="/static/pending/pimg_base.png",
                                    root=self.root, roots=self.roots)
        unrelated_raw = _png_bytes(_unrelated_image())
        distance = image_blacklist.hamming_hex(
            entry.phash, image_blacklist.phash_of_bytes(unrelated_raw))
        self.assertGreater(distance, 8)
        matched = image_blacklist.match_bytes(unrelated_raw, self.root)
        self.assertFalse(matched.hit)
        self.assertEqual(matched.reason, "")
        self.assertIsNone(matched.entry)
        self.assertEqual(matched.distance, -1)

    @NEEDS_PIL
    def test_near_solid_image_has_no_phash_but_sha256_still_blocks(self) -> None:
        solid = Image.new("RGB", (256, 256), (250, 250, 250))
        solid_raw = _png_bytes(solid)
        self.assertEqual(image_blacklist.phash_of_bytes(solid_raw), "")

        (self.pending / "pimg_solid.png").write_bytes(solid_raw)
        entry = image_blacklist.add(uri="/static/pending/pimg_solid.png",
                                    root=self.root, roots=self.roots)
        self.assertEqual(entry.phash, "")
        # 另一张几乎纯色但字节不同的图不该被 phash 误杀。
        other_solid = _png_bytes(Image.new("RGB", (256, 256), (248, 248, 248)))
        self.assertFalse(image_blacklist.match_bytes(other_solid, self.root).hit)
        # 字节完全一样仍然精确拦住。
        exact = image_blacklist.match_bytes(solid_raw, self.root)
        self.assertTrue(exact.hit)
        self.assertEqual(exact.reason, "sha256")
        self.assertEqual(exact.entry.sha256, entry.sha256)

    @NEEDS_PIL
    def test_phash_threshold_boundary_is_inclusive(self) -> None:
        base = _structured_image()
        base_raw = _png_bytes(base)
        (self.pending / "pimg_base.png").write_bytes(base_raw)
        entry = image_blacklist.add(uri="/static/pending/pimg_base.png",
                                    root=self.root, roots=self.roots)
        variant_raw = _png_bytes(_tinted_variant(base))
        distance = image_blacklist.hamming_hex(
            entry.phash, image_blacklist.phash_of_bytes(variant_raw))
        self.assertGreater(distance, 0)
        self.assertLess(distance, 8)

        entries = image_blacklist.load_entries(self.root)
        image_blacklist.save_entries(entries, self.root, threshold=distance - 1)
        self.assertEqual(image_blacklist.load_threshold(self.root), distance - 1)
        self.assertFalse(image_blacklist.match_bytes(variant_raw, self.root).hit)

        image_blacklist.save_entries(entries, self.root, threshold=distance)
        matched = image_blacklist.match_bytes(variant_raw, self.root)
        self.assertTrue(matched.hit, "距离等于阈值必须命中（<=）")
        self.assertEqual(matched.reason, "phash")
        self.assertEqual(matched.distance, distance)
        # 显式传阈值时以参数为准，不回读盘上值。
        self.assertFalse(image_blacklist.match_phash(
            entry.phash, self.root, threshold=-1).hit)

        # 手改过的阈值不能被后续 add 重置。
        (self.pending / "pimg_other.png").write_bytes(_png_bytes(_unrelated_image()))
        image_blacklist.add(uri="/static/pending/pimg_other.png",
                            root=self.root, roots=self.roots)
        self.assertEqual(image_blacklist.load_threshold(self.root), distance)

    def test_legacy_toml_without_phash_or_threshold_still_reads(self) -> None:
        # 旧版生产文件形态：只有 [images."<sha>"]，既无 phash 也无顶层阈值。
        legacy = (
            "# 图片黑名单（旧版）\n"
            "[images]\n"
            "\n"
            '[images."%s"]\n'
            'added_at = "2026-12-01T10:00:00+08:00"\n'
            'uri = "/static/pending/pimg_legacy.png"\n'
            'note = "旧水印"\n' % self.digest
        )
        image_blacklist.blacklist_path(self.root).write_text(legacy, encoding="utf-8")
        entries = image_blacklist.load_entries(self.root)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[self.digest].phash, "")
        self.assertEqual(entries[self.digest].note, "旧水印")
        self.assertEqual(image_blacklist.load_threshold(self.root), 8)
        self.assertTrue(image_blacklist.match_bytes(self.raw, self.root).hit)

        # 再补一条新条目：旧条目原样留着，旧 sha256 继续有效。
        (self.pending / "pimg_new.png").write_bytes(b"\x89PNG\r\n\x1a\nanother-bytes")
        added = image_blacklist.add(uri="/static/pending/pimg_new.png", note="补充",
                                    root=self.root, roots=self.roots)
        self.assertNotEqual(added.sha256, self.digest)
        entries = image_blacklist.load_entries(self.root)
        self.assertEqual(len(entries), 2)
        self.assertIn(self.digest, entries)
        self.assertEqual(entries[self.digest].note, "旧水印")
        self.assertEqual(image_blacklist.load_threshold(self.root), 8)
        text = image_blacklist.blacklist_path(self.root).read_text(encoding="utf-8")
        self.assertIn("phash_threshold = 8", text)
        self.assertIn(self.digest, text)

    @NEEDS_PIL
    def test_add_is_idempotent_per_sha_and_accumulates_variants(self) -> None:
        base = _structured_image()
        (self.pending / "pimg_base.png").write_bytes(_png_bytes(base))
        (self.pending / "pimg_2x.png").write_bytes(
            _png_bytes(base.resize((512, 512), Image.LANCZOS)))
        first = image_blacklist.add(uri="/static/pending/pimg_base.png",
                                    root=self.root, roots=self.roots)
        second = image_blacklist.add(uri="/static/pending/pimg_2x.png",
                                     root=self.root, roots=self.roots)
        self.assertNotEqual(first.sha256, second.sha256)
        self.assertEqual(len(image_blacklist.load_entries(self.root)), 2)

        # 同 sha 再来一次：不新增，备注更新。
        again = image_blacklist.add(uri="/static/pending/pimg_base.png",
                                    note="重复加入", root=self.root, roots=self.roots)
        entries = image_blacklist.load_entries(self.root)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[first.sha256].note, "重复加入")
        self.assertEqual(again.phash, first.phash)

        # 第三张变体：匹配取最小距离，entry 落在两条已有变体之一。
        third_raw = _jpeg_bytes(base, 40)
        matched = image_blacklist.match_bytes(third_raw, self.root)
        self.assertTrue(matched.hit)
        self.assertEqual(matched.reason, "phash")
        distances = [
            image_blacklist.hamming_hex(image_blacklist.phash_of_bytes(third_raw),
                                        row.phash)
            for row in entries.values() if row.phash
        ]
        self.assertEqual(matched.distance, min(distances))
        self.assertIn(matched.entry.sha256, {first.sha256, second.sha256})

    @NEEDS_PIL
    def test_match_logs_reason_for_sha256_and_phash(self) -> None:
        base = _structured_image()
        (self.pending / "pimg_base.png").write_bytes(_png_bytes(base))
        image_blacklist.add(uri="/static/pending/pimg_base.png",
                            note="水印", root=self.root, roots=self.roots)

        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            self.assertTrue(image_blacklist.match_bytes(
                _png_bytes(base), self.root).hit)
        self.assertTrue(any("图片黑名单命中：sha256=" in line
                            for line in captured.output), captured.output)

        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            self.assertTrue(image_blacklist.match_bytes(
                _png_bytes(base.resize((128, 128), Image.LANCZOS)), self.root).hit)
        messages = "\n".join(captured.output)
        self.assertIn("图片黑名单命中：phash=", messages)
        self.assertIn("距离=", messages)
        self.assertIn("阈值=", messages)

    def test_phash_helpers_handle_bad_input(self) -> None:
        self.assertEqual(image_blacklist.phash_of_bytes(b""), "")
        self.assertEqual(image_blacklist.phash_of_bytes(b"not an image at all"), "")
        self.assertEqual(image_blacklist.phash_of_uri(
            "/static/pending/missing.png", self.roots), "")
        self.assertEqual(image_blacklist.hamming_hex("zz", "00"), 64)
        self.assertEqual(image_blacklist.hamming_hex("", ""), 64)
        self.assertEqual(image_blacklist.hamming_hex("0000000000000000",
                                                     "000000000000000f"), 4)
        self.assertFalse(image_blacklist.match_phash("", self.root).hit)
        self.assertFalse(image_blacklist.match_phash("not-hex", self.root).hit)
        self.assertFalse(image_blacklist.match_sha256("deadbeef", self.root).hit)
        self.assertFalse(image_blacklist.match_uri(
            "/static/pending/missing.png", self.root, self.roots).hit)
        self.assertFalse(image_blacklist.match_bytes(b"", self.root).hit)
        # 位置参数兼容：旧的四参构造不受新字段影响。
        legacy = image_blacklist.BlacklistEntry("a" * 64, "/static/pending/x.png", "n", "t")
        self.assertEqual(legacy.phash, "")


if __name__ == "__main__":
    unittest.main()
