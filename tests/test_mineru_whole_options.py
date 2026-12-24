"""MinerU 整卷选项解析兼容回归（2026-12-14）。

钉住四类版式与题号口径：
1. Q3「整行图片在前、A/B/C/D 裸标签单独成行在后」→ 规范成 A–D 四个选项，
   图片路径按标签挂到 ``images_by_key``；
2. Q8「选项与题干同行」+ 小写 ``c.``、Q1/Q12 标签包在数学段开头 ``$A.``/``$B.``
   → 拆成独立选项行，公式配对不坏；
3. ``# 10 月份阶段性质量检测`` 这类页首 Markdown 标题不算题号，真第 10 题
   不再并进第 9 题；
4. ``section=single_choice`` 且解析出选项时契约题型落 single_choice。

只拿临时数据目录，不读不写生产库，不联网。
"""

from __future__ import annotations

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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-whole-options-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.intake import question_head  # noqa: E402
from jzo_editor_backend.ingest.recognize import mineru_whole  # noqa: E402
from jzo_editor_backend.ingest.recognize import whole_anchor  # noqa: E402


class WholePageRecropTest(unittest.TestCase):
    """整卷 MinerU 裁图切掉外框线时，用版面 bbox 回原卷页图外扩重裁。"""

    def test_frame_border_is_kept_when_recropping_from_page(self) -> None:
        import io
        from PIL import Image, ImageDraw

        page = Image.new("RGB", (1000, 600), (255, 255, 255))
        draw = ImageDraw.Draw(page)
        draw.rectangle((100, 100, 660, 400), outline=(0, 0, 0), width=3)
        draw.ellipse((160, 150, 420, 350), outline=(0, 0, 0), width=3)
        draw.ellipse((330, 150, 600, 350), outline=(0, 0, 0), width=3)
        raw_buffer = io.BytesIO()
        page.crop((160, 150, 600, 350)).save(raw_buffer, format="JPEG", quality=95)
        page_buffer = io.BytesIO()
        page.save(page_buffer, format="PNG")
        record = {"page_idx": 0, "bbox": [0.16, 0.25, 0.60, 0.5833]}
        out = whole_anchor._recrop_from_page(
            raw_buffer.getvalue(), "image/jpeg", record, [page_buffer.getvalue()])
        decoded = Image.open(io.BytesIO(out)).convert("L")
        width, height = decoded.size
        self.assertGreaterEqual(width, 589)
        self.assertGreaterEqual(height, 329)
        for box in ((0, 14, width, 17), (0, height - 17, width, height - 14),
                    (14, 0, 17, height), (width - 17, 0, width - 14, height)):
            low, _high = decoded.crop(box).getextrema()
            self.assertLess(low, 128, "四周方框线必须保留在裁片里：%r" % (box,))
        self.assertGreater(decoded.crop((0, height - 13, width, height)).getextrema()[0], 200,
                           "方框下沿/下边多裁出白边，下边缘不被吃掉")

    def test_bad_record_keeps_original_bytes(self) -> None:
        raw = b"not-an-image"
        self.assertEqual(whole_anchor._recrop_from_page(raw, "image/jpeg", None, []), raw)
        self.assertEqual(
            whole_anchor._recrop_from_page(raw, "image/jpeg",
                                           {"page_idx": 9, "bbox": [0, 0, 1, 1]}, [b""]),
            raw)


class WholeOptionLayoutTest(unittest.TestCase):
    def test_q3_image_then_bare_label_lines(self) -> None:
        block = (
            "3. 设 $abc>0$，二次函数 $f(x)=ax^{2}+bx+c$ 的图象可能是（）\n\n"
            "![](images/opt_a.png)\n\nA\n\n"
            "![](images/opt_b.png)\n\nB\n\n"
            "![](images/opt_c.png)\n\nC\n\n"
            "![](images/opt_d.png)  \n\nD\n"
        )
        document, images = whole_anchor.document_of_with_images(
            block, 3, section="single_choice")
        self.assertEqual([option["key"] for option in document["options"]],
                         ["A", "B", "C", "D"])
        self.assertEqual(images, {
            "A": ["images/opt_a.png"],
            "B": ["images/opt_b.png"],
            "C": ["images/opt_c.png"],
            "D": ["images/opt_d.png"],
        })
        self.assertEqual(document["type"], "single_choice")
        self.assertNotIn("![](images/", document["stem"])
        self.assertIn("图象可能是", document["stem"])

    def test_q8_inline_options_with_lowercase_c(self) -> None:
        block = (
            "8. 设函数 $f(x)=2^{x}-\\frac{1}{2^{x}}$，则 "
            "$f\\left(\\frac{9}{2}\\right)=()$ A. $-\\frac{9}{4}$ "
            "B. $-\\frac{3}{2}$ c. $\\frac{7}{4}$ D. $\\frac{5}{2}$"
        )
        document, images = whole_anchor.document_of_with_images(
            block, 8, section="single_choice")
        self.assertEqual([option["key"] for option in document["options"]],
                         ["A", "B", "C", "D"])
        by_key = {option["key"]: option["content"] for option in document["options"]}
        self.assertIn(r"-\dfrac{9}{4}", by_key["A"])
        self.assertIn(r"-\dfrac{3}{2}", by_key["B"])
        self.assertIn(r"\dfrac{7}{4}", by_key["C"])
        self.assertIn(r"\dfrac{5}{2}", by_key["D"])
        self.assertNotIn("A.", document["stem"])
        self.assertEqual(images, {})
        self.assertEqual(document["type"], "single_choice")

    def test_q1_math_wrapped_labels(self) -> None:
        block = (
            "1. 已知集合 $A=\\{-1, \\frac{1}{2}, 2\\}$，则下列结论正确的是（） "
            "$A. \\left\\{1, \\frac{1}{2}\\right\\}$ "
            "$B. \\{-1, 2\\}$ "
            "$C. \\left\\{-1, \\frac{1}{2}\\right\\}$ "
            "$D. \\{-1, 0, \\frac{1}{2}\\right\\}$"
        )
        document, images = whole_anchor.document_of_with_images(
            block, 1, section="single_choice")
        self.assertEqual([option["key"] for option in document["options"]],
                         ["A", "B", "C", "D"])
        by_key = {option["key"]: option["content"] for option in document["options"]}
        for key in ("A", "B", "C", "D"):
            self.assertTrue(by_key[key].startswith("$"), by_key[key])
            self.assertTrue(by_key[key].endswith("$"), by_key[key])
        self.assertIn(r"\dfrac{1}{2}", by_key["A"])
        self.assertIn("-1, 2", by_key["B"])
        self.assertNotIn("$A.", document["stem"])
        self.assertEqual(images, {})

    def test_q12_math_wrapped_b_label(self) -> None:
        block = (
            "12. 已知 $ax^{2}+bx+c>0$ 的解集是 (-2,3) ，则下列说法正确的是()\n"
            "A. 不等式 $a+b>0$ $B.\\frac{12}{3b+4}+b$ 的最小值是 "
            "$\\frac{8}{3}$ C. 若 $x>0$ 有解，则 $m\\in(-∞,-1)\\cup(2,+∞)$ "
            "D. 当 $c=2$ 时，$a+b+c=0$"
        )
        document, images = whole_anchor.document_of_with_images(
            block, 12, section="single_choice")
        self.assertEqual([option["key"] for option in document["options"]],
                         ["A", "B", "C", "D"])
        by_key = {option["key"]: option["content"] for option in document["options"]}
        self.assertIn(r"\dfrac{12}{3b+4}+b", by_key["B"])
        self.assertIn("的最小值", by_key["B"])
        self.assertIn(r"\dfrac{8}{3}", by_key["B"])
        self.assertEqual(by_key["B"].count("$") % 2, 0, by_key["B"])
        self.assertIn("$m\\in", by_key["C"])
        self.assertIn("c=2", by_key["D"])
        self.assertEqual(images, {})

    def test_q11_lowercase_variable_list_is_not_options(self) -> None:
        block = (
            "11. 可用公式 $S=\\sqrt{\\frac{1}{4}\\left[c^{2}a^{2}-\\left(\\frac{c^{2}+a^{2}-b^{2}}{2}\\right)^{2}\\right]}$"
            "（其中 a、b、c、S 为三角形的三边和面积）表示．在 $\\triangle ABC$ 中，"
            "a、b、c 分别为角 A、B、C 所对的边，则下列命题正确的是（）\n"
            "A. $\\triangle ABC$ 面积的最大值是 $\\frac{9}{4}\\sqrt{3}$ "
            "B. $c = \\sqrt{3}a$ C. $b = \\sqrt{3}c$ "
            "D. $\\triangle ABC$ 面积的最大值是 $\\sqrt{3}$\n"
        )
        document, refs = whole_anchor.document_of_with_images(
            block, 11, "multiple_choice")
        self.assertIn("为三角形的三边和面积", document["stem"])
        self.assertIn("分别为角", document["stem"])
        self.assertIn("所对的边", document["stem"])
        self.assertNotIn("$A$.$B$", document["stem"])
        self.assertEqual([option["key"] for option in document["options"]],
                         ["A", "B", "C", "D"])
        self.assertEqual(refs, {})

    def test_q8_pure_image_options_keep_written_order(self) -> None:
        block = (
            "8. 题干文字（ ）\n\n"
            "![](images/stem.png)\n\n"
            "A.\n\n![](images/a.png)\n\n"
            "B.\n\n![](images/b.png)\n\n"
            "![](images/c.png)\n\n"
            "C.\n\nD.\n\n![](images/d.png)\n"
        )
        document, images = whole_anchor.document_of_with_images(
            block, 8, section="single_choice")
        self.assertEqual([option["key"] for option in document["options"]],
                         ["A", "B", "C", "D"])
        self.assertEqual(images, {
            "A": ["images/a.png"],
            "B": ["images/b.png"],
            "C": ["images/c.png"],
            "D": ["images/d.png"],
        })
        self.assertNotIn("![](images/", document["stem"])


class PageHeadingNotQuestionTest(unittest.TestCase):
    def test_markdown_month_heading_is_not_question_number(self) -> None:
        self.assertIsNone(question_head.match("# 10 月份阶段性质量检测"))
        self.assertIsNone(question_head.match("## 10 月份阶段性质量检测"))
        found = question_head.match("# 10. 设集合 $A$")
        self.assertIsNotNone(found)
        self.assertEqual(question_head.number_of(found), 10)
        found = question_head.match("# 第10题 设集合")
        self.assertIsNotNone(found)
        self.assertEqual(question_head.number_of(found), 10)

    def test_real_q10_stays_separate_from_q9(self) -> None:
        markdown = (
            "9. 已知集合 $A$。\n"
            "求 $A$。\n\n"
            "# 10 月份阶段性质量检测\n\n"
            "# 数学学科试题\n\n"
            "10. 设集合 $B$。\n"
            "求 $B$。\n"
        )
        parsed, _tail = mineru_whole.split_with_tail_kinds(markdown)
        numbers = [number for number, _text, _kind in parsed]
        self.assertEqual(numbers, [9, 10])
        q9 = next(text for number, text, _kind in parsed if number == 9)
        q10 = next(text for number, text, _kind in parsed if number == 10)
        self.assertNotIn("设集合 $B$", q9)
        self.assertIn("设集合 $B$", q10)
        self.assertNotIn("10 月份阶段性质量检测", q10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
