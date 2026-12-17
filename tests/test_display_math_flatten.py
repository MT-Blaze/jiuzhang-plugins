"""双美元块公式收敛为行内公式回归（B-029 Q18）。

真实问题：MinerU 把解析里的每条推导都写成
    $$
    公式
    $$
相邻十几块各占一行，源码与渲染栏都成了「$$ 独行 / 公式独行」。
口径：禁止 ``$$...$$`` 包裹；折成行内 ``$...$``，块内换行折成空格，
相邻块之间只剩空白时用单个空格接起来，不再各自独占一行。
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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-display-math-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.intake import math_wrap  # noqa: E402


class DisplayMathFlattenTest(unittest.TestCase):
    def test_multiline_display_block_becomes_inline(self) -> None:
        self.assertEqual(
            math_wrap.flatten_display_math("$$\na \\ne 0\n$$"),
            "$a \\ne 0$")
        self.assertEqual(
            math_wrap.flatten_display_math("$$\n\\begin{aligned}a&=1\\\\b&=2\\end{aligned}\n$$"),
            "$\\begin{aligned}a&=1\\\\b&=2\\end{aligned}$")

    def test_consecutive_display_blocks_join_in_one_line(self) -> None:
        text = "$$\nx \\lt -1\n$$\n$$\na \\ne 0\n$$\n$$\na = 2\n$$"
        out = math_wrap.flatten_display_math(text)
        self.assertNotIn("$$", out)
        self.assertNotIn("\n", out)
        self.assertEqual(out, "$x \\lt -1$ $a \\ne 0$ $a = 2$")

    def test_sentence_context_kept(self) -> None:
        self.assertEqual(
            math_wrap.flatten_display_math("所以 $$x=1$$ 或 $$x=2$$，完。"),
            "所以 $x=1$ 或 $x=2$，完。")
        self.assertEqual(
            math_wrap.flatten_display_math("上一行\n$$\nx=1\n$$\n下一行"),
            "上一行\n$x=1$\n下一行")

    def test_residual_double_dollar_is_split_not_left_as_block(self) -> None:
        self.assertEqual(
            math_wrap.flatten_display_math("$a$$b$"),
            "$a$ $b$")
        self.assertEqual(
            math_wrap.flatten_display_math("$$x=1$"),
            "$x=1$")

    def test_wrap_math_text_and_document_flatten_and_idempotent(self) -> None:
        raw = "$$\nx \\lt -1\n$$\n$$\na \\ne 0\n$$"
        once = math_wrap.wrap_math_text(raw)
        self.assertNotIn("$$", once)
        self.assertEqual(once, "$x \\lt -1$ $a \\ne 0$")
        self.assertEqual(math_wrap.wrap_math_text(once), once)
        document = {
            "stem": "题干\n$$\nx=1\n$$",
            "options": [{"key": "A", "content": "$$y=2$$"}],
            "solution": raw,
            "answer": {"kind": "text", "content": "$$3$$", "final": "$$3$$"},
        }
        math_wrap.apply_document(document)
        self.assertEqual(document["stem"], "题干\n$x=1$")
        self.assertEqual(document["options"][0]["content"], "$y=2$")
        self.assertEqual(document["solution"], once)
        self.assertEqual(document["answer"]["content"], "$3$")
        self.assertEqual(document["answer"]["final"], "$3$")
        again = {key: value for key, value in document.items()}
        math_wrap.apply_document(again)
        self.assertEqual(again, document, "apply_document 必须幂等")


class SolutionEnglishLettersTest(unittest.TestCase):
    def test_bare_letters_in_solution_are_wrapped(self) -> None:
        text = "解：A. m=0时不成立. 故选ABD。"
        out = math_wrap.wrap_math_text(text)
        self.assertNotIn("$$", out)
        for token in ("$A$", "$m=0$", "$ABD$"):
            self.assertIn(token, out)
        self.assertEqual(math_wrap.wrap_math_text(out), out, "必须幂等")

    def test_existing_math_image_commands_untouched(self) -> None:
        text = "由 $f(x)=x$ 可知。\n\n![](/static/pending/pimg_abc123.jpg)"
        self.assertEqual(math_wrap.wrap_math_text(text), text)
        self.assertEqual(math_wrap.wrap_solution_letters(text), text)


class TableCellMathWrapTest(unittest.TestCase):
    """表格单元格里的裸变量也要包公式（B-030 第 3 题 x/y 对应表）。"""

    def test_bare_variables_in_tabular_cells_are_wrapped(self) -> None:
        source = (
            "\\begin{tabular}{|c|c|c|}\n\\hline\n"
            "x & 1 & f(x) \\\\ \\hline\n"
            "y & 7 & 题号 \\\\ \\hline\n"
            "\\end{tabular}")
        out = math_wrap.wrap_text(source)
        self.assertIn("$x$ & 1 & $f(x)$", out)
        self.assertIn("$y$ & 7 & 题号", out)
        self.assertNotIn("$1$", out, "纯数字单元格不包公式")
        self.assertEqual(math_wrap.wrap_text(out), out, "必须幂等")

    def test_math_inside_cell_is_not_split_by_ampersand_or_row_break(self) -> None:
        source = (
            "\\begin{tabular}{|c|c|}\n\\hline\n"
            "$a & b$ & $\\begin{cases}a & 0 \\\\ b & 1\\end{cases}$ "
            "\\\\ \\hline\n\\end{tabular}")
        out = math_wrap.wrap_text(source)
        self.assertEqual(out, source)

    def test_apply_document_wraps_table_cells(self) -> None:
        document = {
            "stem": (
                "部分 $x$ 与 $y$ 的对应关系如下表：\n\n"
                "\\begin{tabular}{|c|c|}\n\\hline\n"
                "x & 1 \\\\ \\hline\n"
                "y & 2 \\\\ \\hline\n"
                "\\end{tabular}"),
        }
        math_wrap.apply_document(document)
        self.assertIn("$x$ & 1", document["stem"])
        self.assertIn("$y$ & 2", document["stem"])
        again = dict(document)
        math_wrap.apply_document(again)
        self.assertEqual(again, document)


if __name__ == "__main__":
    unittest.main(verbosity=2)
