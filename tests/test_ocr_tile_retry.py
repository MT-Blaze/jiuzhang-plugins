"""RapidOCR 整页漏行时的分块复检（B-033 扫描卷第 2 页实测）。

只验证纯函数：分块坐标回填、跨条重叠去重、缺号改善判定、与整页行清单并集。
不加载 OCR 模型、不读生产数据。
"""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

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

ocr = importlib.import_module("jzo_editor_backend.ingest.recognize.ocr")


def _row(text: str, y: float, score: float = 0.99) -> dict:
    return {"text": text, "score": score, "x0": 10.0, "x1": 500.0,
            "y0": y, "y1": y + 30.0}


class _Tile:
    def __init__(self, offset: int):
        self.offset = offset


class _FakePage:
    """只够 ``_rows_tiled`` 切片取偏移用：1800 高的页图按 800/120 切三段。"""

    shape = (1800, 1000, 3)

    def __getitem__(self, key):
        return _Tile(int(key.start))


class TileRetryTest(unittest.TestCase):
    def test_01_rows_tiled_shifts_to_page_coordinates_and_dedupes(self) -> None:
        # 第 1 条完整落在第 1 段；第 2 条被第 1、2 段同时看到（重叠区）；
        # 第 3 条只在第 3 段。期望并回整页坐标后正好 3 条，不重不漏。
        def fake_rows(engine, tile):
            top = tile.offset
            out = []
            if top == 0:
                out = [_row("7. 甲", 100.0), _row("8. 乙", 760.0)]
            elif top == 680:
                out = [_row("8. 乙", 80.0), _row("9. 丙", 720.0)]
            elif top == 1360:
                out = [_row("9. 丙", 40.0)]
            return out

        with mock.patch.object(ocr, "_rows", side_effect=fake_rows):
            rows = ocr._rows_tiled(object(), _FakePage())
        self.assertEqual([r["text"] for r in rows], ["7. 甲", "8. 乙", "9. 丙"])
        self.assertEqual([r["y0"] for r in rows], [100.0, 760.0, 1400.0])

    def test_02_heads_improved_only_when_gaps_shrink_or_heads_grow(self) -> None:
        base = [7, 8, 9, 11, 12, 14]
        filled = [7, 8, 9, 10, 11, 12, 13, 14]
        self.assertTrue(ocr._heads_improved(filled, base))
        self.assertFalse(ocr._heads_improved(base, filled))
        self.assertFalse(ocr._heads_improved([], base))
        self.assertTrue(ocr._heads_improved([7, 8, 9, 11, 12, 14, 15], base))
        self.assertFalse(ocr._heads_improved([7, 8, 9], base))

    def test_03_tiled_merge_unions_page_rows_with_recovered_lines(self) -> None:
        base_rows = [_row("7. 甲", 100.0, 0.99), _row("9. 丙", 700.0, 0.99)]

        def fake_rows(engine, tile):
            top = tile.offset
            if top == 0:
                # 整页同一条低分重复 + 分块认出的第 8 题
                return [_row("7. 甲", 100.0, 0.95), _row("8. 乙", 400.0)]
            if top == 680:
                return [_row("9. 丙", 20.0)]
            return []

        captured = {}

        def fake_analyze(rows, arr, first_page):
            captured["rows"] = rows
            captured["first_page"] = first_page
            return {"rows": rows, "regions": [], "columns": 1, "score": 0,
                    "median": 1.0, "rot": 0}

        with mock.patch.object(ocr, "_rows", side_effect=fake_rows), \
                mock.patch.object(ocr, "_analyze_rows", side_effect=fake_analyze):
            result = ocr._tiled_merge(object(), _FakePage(), base_rows, False)
        self.assertIsNotNone(result)
        texts = [r["text"] for r in captured["rows"]]
        self.assertEqual(texts, ["7. 甲", "8. 乙", "9. 丙"])
        self.assertFalse(captured["first_page"])


if __name__ == "__main__":
    unittest.main()
