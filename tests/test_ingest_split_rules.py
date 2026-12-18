"""切题边界回归：同 block 题号拆分、同顶薄框、无行清单续页与 cross_page 表示。

这些用例只构造行/题块，不读生产库、不联网、不调模型；真实两套卷的端到端
复验由 ``tests`` 外的本地探针完成（见任务回执）。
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

regions = importlib.import_module("jzo_editor_backend.ingest.render.regions")
cross = importlib.import_module("jzo_editor_backend.ingest.render.cross")
crosspage = importlib.import_module("jzo_editor_backend.ingest.recognize.crosspage")

PAGE_W = 595.0
PAGE_H = 842.0
PIXEL_W = 1190
PIXEL_H = 1684


def _line(text, top, bottom, segments=None, with_chars=True):
    line = {"text": text, "left": 50.0, "right": 550.0,
            "top": float(top), "bottom": float(bottom), "missing": 0}
    if with_chars and segments:
        spans = []
        for index, char in enumerate(text):
            if char.isspace():
                continue
            for start, end, seg_top, seg_bottom in segments:
                if start <= index < end:
                    left = 50.0 + 500.0 * index / max(1, len(text))
                    spans.append((index, index + 1, left, left + 6.0,
                                  float(seg_top), float(seg_bottom)))
                    break
        line["char_spans"] = spans
    return line


def _region(regions_list, number):
    return next(item for item in regions_list if int(item["no"]) == number)


class PageInternalSplitTest(unittest.TestCase):
    def test_section_title_and_embedded_head_are_separated(self):
        text = ("二、多项选择题：本大题共 4 小题，每小题 5 分，共 20 分. "
                "9. 下列命题为真命题的是（ ）")
        head = text.index("9.")
        lines = [
            _line("8. 设函数 f(x)=x+1，则 f(1)=（ ）", 830, 800),
            _line(text, 780, 730,
                  segments=[(0, head, 780, 760), (head, len(text), 750, 730)]),
            _line("10. 已知集合 A={1,2}，则 A∩B=（ ）", 650, 620),
        ]
        result = regions._question_regions(lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H)
        q9 = _region(result, 9)
        self.assertTrue(q9["label"].startswith("9."))
        self.assertNotIn("多项选择题", q9["text"])
        self.assertAlmostEqual(q9["y"], (PAGE_H - 750) * 2, delta=14)
        self.assertGreater(q9["y"], _region(result, 8)["y"] + 40)

    def test_previous_tail_stays_in_previous_question(self):
        text = "（2）若 B ⊆ A，求实数 a 的取值范围. 18. 已知函数 f(x)=x+1"
        head = text.index("18.")
        lines = [
            _line("17. 设函数 f(x) 的定义域为 A，g(x) 的定义域为 B.", 600, 570),
            _line(text, 500, 450,
                  segments=[(0, head, 500, 480), (head, len(text), 470, 450)]),
            _line("19. 已知幂函数 f(x) 为奇函数，求 k.", 400, 370),
        ]
        result = regions._question_regions(lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H)
        self.assertIn("（2）若 B", _region(result, 17)["text"])
        q18 = _region(result, 18)
        self.assertTrue(q18["label"].startswith("18."))
        self.assertNotIn("（2）若 B", q18["text"])
        self.assertAlmostEqual(q18["y"], (PAGE_H - 470) * 2, delta=14)

    def test_head_top_falls_back_without_char_boxes(self):
        text = ("三、填空题：本题共 4 小题，每小题 5 分，共 20 分. "
                "13. 已知函数 f(x)=ln(x+1)，则不等式 f(lg x)<f(2) 的解集是____.")
        head = text.index("13.")
        lines = [
            _line("12. 已知 f(x) 是定义在 R 上的函数.", 830, 800),
            _line(text, 780, 730, with_chars=False),
            _line("14. 定义：表示不超过 x 的最大整数.", 650, 620),
        ]
        result = regions._question_regions(lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H)
        q13 = _region(result, 13)
        self.assertTrue(q13["label"].startswith("13."))
        self.assertNotIn("填空题", q13["text"])
        # 没有字级纵坐标时不能退回 block 顶（block 顶在 780），要落到题号附近。
        self.assertGreater(q13["y"], (PAGE_H - 780) * 2 + 20)

    def test_split_head_number_line_joins_next_dot_line(self):
        lines = [
            _line("15. 已知集合 A={1,2}.", 800, 770),
            _line("16. 已知 a>0，b>0.", 700, 670),
            {**_line("17", 600, 580), "left": 50.0, "right": 64.0},
            _line(". 已知函数 f(x)=x+1，求 f(2).", 610, 570),
            _line("18. 某水库有 a 万条鱼.", 500, 470),
            _line("19. 如图，在等腰梯形 ABCD 中.", 400, 370),
        ]
        result = regions._question_regions(lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H)
        self.assertEqual([item["no"] for item in result], [15, 16, 17, 18, 19])
        q17 = _region(result, 17)
        self.assertTrue(q17["label"].startswith("17."))
        self.assertIn("已知函数", q17["text"])
        self.assertIn("某水库", _region(result, 18)["text"])

    def test_last_question_keeps_graphics_ink_below_text(self):
        lines = [
            _line("1. 已知集合 A={1,2}.", 800, 770),
            _line("2. 函数图象为（ ） A. B. C. D.", 600, 570),
        ]
        ink = bytearray(PIXEL_H)
        for row in range(480, 701):
            ink[row] = 1
        result = regions._question_regions(
            lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H, ink_rows=ink)
        q2 = _region(result, 2)
        # 最后一行文字底边约在 554px；图象墨迹到 700px，框底必须跟到墨迹。
        self.assertGreater(q2["y"] + q2["h"], 690)
        self.assertLess(q2["y"] + q2["h"], PIXEL_H)

    def test_watermark_does_not_extend_last_question(self):
        lines = [
            _line("1. 已知集合 A={1,2}.", 800, 770),
            _line("2. 函数图象为（ ） A. B. C. D.", 600, 570),
            _line("蜜蜂试卷", 80, 60),
        ]
        result = regions._question_regions(lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H)
        q2 = _region(result, 2)
        self.assertLess(q2["y"] + q2["h"], 700)
        self.assertNotIn("蜜蜂试卷", q2["text"])
        self.assertTrue(regions._is_furniture_line(lines[-1], PAGE_H))

    def test_truncated_midpage_watermark_does_not_extend_last_question(self):
        # OCR 常把竖排水印尾部咬掉（「黑龙江考试资讯」→「黑龙江考试资」），
        # 水印不在页边带、墨迹又很大；认不出就会把末题框拖到水印下沿（B-010 Q22）。
        lines = [
            _line("1. 已知集合 A={1,2}.", 800, 770),
            _line("2. 已知函数 f(x)=log₂(4ˣ+1)+kx 为偶函数.", 600, 570),
            _line("黑龙江考试资", 400, 350),
        ]
        ink = bytearray(PIXEL_H)
        for row in range(480, 1201):
            ink[row] = 1
        result = regions._question_regions(
            lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H, ink_rows=ink)
        q2 = _region(result, 2)
        self.assertLess(q2["y"] + q2["h"], (PAGE_H - 400) * 2)
        self.assertNotIn("黑龙江考试资", q2["text"])

    def test_watermark_above_footer_caps_last_question(self):
        # 页脚在页底、水印在正文与页脚之间：末题框底要停在水印上沿，
        # 既不能借页脚限额铺满整页，也不能被水印墨迹拖下去（B-010 Q22）。
        lines = [
            _line("21. 已知函数 f(x)=a·2ˣ−2¹⁻ˣ 是奇函数.", 800, 770),
            _line("22. 已知函数 f(x)=log₂(4ˣ+1)+kx 为偶函数.", 600, 570),
            _line("(2)解关于 m 的不等式 f(2m+1)>f(m−1).", 500, 470),
            _line("黑龙江考试资讯", 400, 350),
            _line("试卷第 4 页，共 4 页", 25, 5),
        ]
        ink = bytearray(PIXEL_H)
        for row in range(480, 1201):
            ink[row] = 1
        result = regions._question_regions(
            lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H, ink_rows=ink)
        q22 = _region(result, 22)
        self.assertGreaterEqual(q22["y"] + q22["h"], (PAGE_H - 500) * 2)
        self.assertLess(q22["y"] + q22["h"], (PAGE_H - 400) * 2)
        self.assertNotIn("黑龙江考试资讯", q22["text"])

    def test_fraction_denominator_number_is_not_a_head(self):
        lines = [
            _line("15. 已知集合 A={1,2}.", 800, 770),
            _line("16. 已知 a>0，b>0.", 700, 670),
            _line("17. 已知函数 f(x)=x+1.", 600, 570),
            _line("18. 某水库有 a 万条鱼.", 500, 470),
            {**_line("9. 已知到今年为止，水库里鱼的剩余数量为原数量的", 420, 390),
             "left": 230.0},
            _line("19. 如图，在等腰梯形 ABCD 中.", 300, 270),
        ]
        result = regions._question_regions(lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H)
        self.assertEqual([item["no"] for item in result], [15, 16, 17, 18, 19])
        self.assertIn("9. 已知", _region(result, 18)["text"])
        self.assertTrue(_region(result, 19)["label"].startswith("19."))

    def test_bottom_band_ink_does_not_extend_last_question(self):
        lines = [
            _line("1. 已知集合 A={1,2}.", 800, 770),
            _line("2. 函数图象为（ ） A. B. C. D.", 600, 570),
        ]
        ink = bytearray(PIXEL_H)
        for row in range(480, 701):
            ink[row] = 1
        for row in range(1600, PIXEL_H):
            ink[row] = 1
        result = regions._question_regions(
            lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H, ink_rows=ink)
        q2 = _region(result, 2)
        self.assertGreater(q2["y"] + q2["h"], 690)
        self.assertLess(q2["y"] + q2["h"], PIXEL_H * 0.97)

    def test_ocr_pixel_rows_with_skewed_left_margins_keep_heads(self):
        # B-038：OCR 行坐标是像素（page_width==pixel_width），页眉/倾斜让题号行
        # 比页面最左行偏 50–130px；按像素口径放大左沿容差后 1/2/3 题都要认出来。
        lines = [
            {**_line("考试说明：本试卷分选择题和非选择题两部分", 4400, 4300),
             "left": 32.0, "right": 2800.0},
            {**_line("1. 设集合 A={1,2}.", 3000, 2900),
             "left": 105.0, "right": 2700.0},
            {**_line("2. 命题的否定为（ ）", 2600, 2500),
             "left": 121.0, "right": 2700.0},
            {**_line("3. 阶梯水价如表所示.", 2200, 2100),
             "left": 155.0, "right": 2700.0},
        ]
        result = regions._question_regions(
            lines, 3000.0, 4500.0, 3000, 4500)
        self.assertEqual([item["no"] for item in result], [1, 2, 3])

    def test_same_top_thin_box_does_not_overlap_next_question(self):
        lines = [
            _line("13. 已知函数 f(x)=x+1.", 500, 450),
            _line("14. 定义：表示不超过 x 的最大整数.", 500, 450),
        ]
        result = regions._question_regions(lines, PAGE_W, PAGE_H, PIXEL_W, PIXEL_H)
        q13, q14 = _region(result, 13), _region(result, 14)
        self.assertGreaterEqual(q14["y"] + 0.5, q13["y"] + q13["h"])


def _line_y(text, top, bottom):
    return {"text": text, "left": 10.0, "right": 990.0,
            "top": float(top), "bottom": float(bottom)}


class CrossPageEvidenceTest(unittest.TestCase):
    def test_options_before_section_merge_into_previous_question(self):
        page = cross.PageView(
            document="case.pdf", page_no=1, dpi=200, width=1000, height=1000,
            lines=(_line_y("8. 题干", 950, 980),),
            regions=({"no": 8, "x": 0, "y": 900, "w": 1000, "h": 90},))
        nxt = cross.PageView(
            document="case.pdf", page_no=2, dpi=200, width=1000, height=1000,
            lines=(_line_y("A. 4√3+7 B. 2√2+3 C. 4√2 D. 6", 10, 40),
                   {**_line_y("二、多选题：本题共 3 小题", 60, 80), "section": True},
                   _line_y("9. 新题", 100, 130)),
            regions=({"no": 9, "x": 0, "y": 100, "w": 1000, "h": 100},))
        cont = cross.select_continuation(page, nxt)
        self.assertIsNotNone(cont)
        self.assertEqual(cont.question_no, 8)
        self.assertEqual(cont.stop_kind, "next_section")
        self.assertEqual([line["text"] for line in cont.lines],
                         ["A. 4√3+7 B. 2√2+3 C. 4√2 D. 6"])
        self.assertLessEqual(cont.bottom, 60)

    def test_next_page_new_head_is_not_merged(self):
        page = cross.PageView(
            document="case.pdf", page_no=1, dpi=200, width=1000, height=1000,
            lines=(_line_y("8. 题干", 950, 980),),
            regions=({"no": 8, "x": 0, "y": 900, "w": 1000, "h": 90},))
        nxt = cross.PageView(
            document="case.pdf", page_no=2, dpi=200, width=1000, height=1000,
            lines=(_line_y("9. 新题", 10, 40),),
            regions=({"no": 9, "x": 0, "y": 10, "w": 1000, "h": 100},))
        self.assertIsNone(cross.select_continuation(page, nxt))

    def test_region_only_continuation_needs_evidence(self):
        page = cross.PageView(
            document="case.pdf", page_no=1, dpi=200, width=1000, height=1000,
            regions=({"no": 1, "x": 0, "y": 900, "w": 1000, "h": 90},))
        nxt = cross.PageView(
            document="case.pdf", page_no=2, dpi=200, width=1000, height=1000,
            regions=({"no": 2, "x": 0, "y": 10, "w": 1000, "h": 30,
                      "label": "A. 4√3+7 B. 2√2+3 C. 4√2 D. 6"},
                     {"no": 3, "x": 0, "y": 100, "w": 1000, "h": 100,
                      "label": "2. 新题"}))
        cont = cross.select_continuation(page, nxt)
        self.assertIsNotNone(cont)
        self.assertEqual(cont.question_no, 1)
        self.assertEqual(cont.stop_kind, "next_head")
        self.assertLessEqual(cont.bottom, 100)

    def test_region_only_new_head_is_not_merged(self):
        page = cross.PageView(
            document="case.pdf", page_no=1, dpi=200, width=1000, height=1000,
            regions=({"no": 1, "x": 0, "y": 900, "w": 1000, "h": 90},))
        nxt = cross.PageView(
            document="case.pdf", page_no=2, dpi=200, width=1000, height=1000,
            regions=({"no": 2, "x": 0, "y": 10, "w": 1000, "h": 100,
                      "label": "2. 新题"},))
        self.assertIsNone(cross.select_continuation(page, nxt))


class CrossColumnTest(unittest.TestCase):
    """2-up/双栏页：左栏末题续在右栏顶部选项，按跨页同一套口径纵拼。"""

    def _page(self):
        left = {"no": 6, "x": 0, "y": 800, "w": 400, "h": 150,
                "label": "6. 题干", "text": "6. 题干"}
        right = {"no": 7, "x": 520, "y": 40, "w": 400, "h": 120,
                 "label": "7. 新题"}
        return left, {"page": 1, "width": 1000, "height": 1000,
                      "regions": [left, right]}

    def _crops(self, left, right):
        return {1: [{"region": left, "index": 0, "png": b"", "width": 0, "height": 0},
                    {"region": right, "index": 1, "png": b"", "width": 0, "height": 0}]}

    def _fake_crop(self, _data, jobs, on_crash=None):
        made = {}
        for job in jobs:
            items = []
            for region in job["regions"]:
                width, height = int(region["w"]), int(region["h"])
                rows = [b"\xff" * (width * 3) for _ in range(height)]
                items.append({"png": cross._encode_png(width, height, rows),
                              "width": width, "height": height})
            made[int(job["page"])] = items
        return made, []

    def test_left_column_tail_merges_right_top_options(self):
        left, page = self._page()
        lines = {1: [_line_y("6. 题干", 820, 850),
                     {**_line_y("（A） 1", 5, 20), "left": 520.0},
                     {**_line_y("（B） 2", 22, 38), "left": 520.0},
                     {**_line_y("7. 新题", 45, 60), "left": 520.0}]}
        crops = self._crops(left, page["regions"][1])
        with mock.patch.object(crosspage.page_render, "crop_pdf_regions",
                               self._fake_crop):
            extra, trace, notes = crosspage.stitch_cross_questions(
                "case.pdf", b"", [page], lines, {1: 2}, crops)
        self.assertEqual(notes, [])
        self.assertIn((1, 0), extra)
        self.assertEqual([item["id"] for item in extra[(1, 0)]],
                         ["img_auto_1_0_seg1", "img_auto_1_0_seg2"])
        self.assertEqual(trace[(1, 0)]["cross_column"]["columns"], [0, 1])
        self.assertIn("（A） 1", left["text"])
        self.assertIn("（B） 2", left["text"])
        self.assertGreater(crops[1][0]["height"], 0)

    def test_crop_width_off_by_one_still_stitches(self):
        left, page = self._page()
        lines = {1: [_line_y("6. 题干", 820, 850),
                     {**_line_y("（A） 1", 5, 20), "left": 520.0},
                     {**_line_y("7. 新题", 45, 60), "left": 520.0}]}
        crops = self._crops(left, page["regions"][1])

        def off_by_one(_data, jobs, on_crash=None):
            made = {}
            for job in jobs:
                items = []
                for position, region in enumerate(job["regions"]):
                    width = int(region["w"]) + (1 if position else 0)
                    height = int(region["h"])
                    rows = [b"\xff" * (width * 3) for _ in range(height)]
                    items.append({"png": cross._encode_png(width, height, rows),
                                  "width": width, "height": height})
                made[int(job["page"])] = items
            return made, []

        with mock.patch.object(crosspage.page_render, "crop_pdf_regions",
                               off_by_one):
            extra, trace, notes = crosspage.stitch_cross_questions(
                "case.pdf", b"", [page], lines, {1: 2}, crops)
        self.assertEqual(notes, [])
        self.assertIn((1, 0), extra)
        self.assertIn((1, 0), trace)

    def test_right_top_plain_text_is_not_merged(self):
        left, page = self._page()
        lines = {1: [_line_y("6. 题干", 820, 850),
                     _line_y("本卷共 8 页", 5, 20),
                     _line_y("7. 新题", 45, 60)]}
        crops = self._crops(left, page["regions"][1])
        with mock.patch.object(crosspage.page_render, "crop_pdf_regions",
                               self._fake_crop):
            extra, trace, notes = crosspage.stitch_cross_questions(
                "case.pdf", b"", [page], lines, {1: 2}, crops)
        self.assertEqual(extra, {})
        self.assertEqual(trace, {})
        self.assertEqual(notes, [])


class CrossPageTraceTest(unittest.TestCase):
    def test_seg_assets_and_trace_are_kept(self):
        page_images = [
            {"page": 1, "width": 100, "height": 100,
             "regions": [{"no": 1, "x": 0, "y": 80, "w": 100, "h": 15,
                          "label": "1. 题干"}]},
            {"page": 2, "width": 100, "height": 100,
             "regions": [{"no": 2, "x": 0, "y": 40, "w": 100, "h": 50,
                          "label": "2. 新题"}]},
        ]
        lines_by_page = {
            1: [_line_y("1. 题干", 90, 95)],
            2: [_line_y("A. 选项", 5, 10),
                {**_line_y("二、多选题", 20, 25), "section": True},
                _line_y("2. 新题", 40, 45)],
        }

        def fake_crop(_data, jobs, on_crash=None):
            made = {}
            for job in jobs:
                items = []
                for region in job["regions"]:
                    width = int(region["w"])
                    height = int(region["h"])
                    rows = [b"\xff" * (width * 3) for _ in range(height)]
                    items.append({"png": cross._encode_png(width, height, rows),
                                  "width": width, "height": height})
                made[int(job["page"])] = items
            return made, []

        crops = {1: [{"region": page_images[0]["regions"][0], "index": 0,
                      "png": b"", "width": 0, "height": 0}]}
        with mock.patch.object(crosspage.page_render, "crop_pdf_regions", fake_crop):
            extra, trace, notes = crosspage.stitch_cross_questions(
                "case.pdf", b"", page_images, lines_by_page, {1: 1, 2: 1}, crops)
        self.assertEqual(notes, [])
        key = (1, 0)
        self.assertIn(key, trace)
        self.assertEqual(trace[key]["cross_page"]["pages"], [1, 2])
        self.assertEqual(trace[key]["cross_page"]["stop_kind"], "next_section")
        self.assertEqual([item["id"] for item in extra[key]],
                         ["img_auto_1_0_seg1", "img_auto_1_0_seg2"])
        self.assertTrue(crops[1][0]["png"])


if __name__ == "__main__":
    unittest.main()
