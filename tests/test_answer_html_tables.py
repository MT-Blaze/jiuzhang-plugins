"""答案区 HTML 速查表回归（B-014 第 1～11 题答案没回填）。

MinerU 整卷 Markdown 会把答案速查表输出成 ``<table><tr><td>1</td>…``；
``solutions.parse`` 原来的纯文本速查表解析遇长行直接 break，AI 归属又跳过
``<table`` 段落，导致 1～11 题答案整段丢失。这里钉住 HTML 表格能按同一套
口径还原成题号→答案。

不读生产库、不联网；只构造与 MinerU 同形的文本。
"""

from __future__ import annotations

import importlib
import sys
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

solutions = importlib.import_module("jzo_editor_backend.ingest.intake.solutions")

B014_TAIL = """一、选择题：本题共8小题，每小题5分，共40分．在每小题给出的四个选项中，只有一项是符合题目要求的.

<table><tr><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td><td>6</td><td>7</td><td>8</td></tr><tr><td>B</td><td>D</td><td>D</td><td>C</td><td>A</td><td>B</td><td>A</td><td>C</td></tr></table>

二、选择题：本题共3小题，每小题6分，共18分．在每小题给出的选项中，有多项符合题目要求．全部选对的得6分，部分选对的得部分分，有选错的得0分.

<table><tr><td>9</td><td>10</td><td>11</td></tr><tr><td>AD</td><td>BD</td><td>ABD</td></tr></table>

四、解答题：本题共5小题，共77分。解答应写出文字说明、证明过程或演算步骤.

15. (13 分)</p>
"""


class HtmlAnswerTableTest(unittest.TestCase):
    def test_b014_choice_tables_restore_all_eleven_answers(self):
        entries = solutions.parse(B014_TAIL, detailed=True, conflicts=[], max_no=19)
        got = {no: entries[no].answer for no in range(1, 12)}
        self.assertEqual(got, {
            1: "B", 2: "D", 3: "D", 4: "C", 5: "A", 6: "B", 7: "A", 8: "C",
            9: "AD", 10: "BD", 11: "ABD",
        })
        for no in range(1, 12):
            self.assertEqual(entries[no].kind, "choice", no)

    def test_transposed_table_and_fill_values(self):
        text = (
            "三、填空题：本题共3小题，每小题5分，共15分\n\n"
            "<table><tr><td>题号</td><td>答案</td></tr>"
            "<tr><td>12</td><td>$-1$</td></tr>"
            "<tr><td>13</td><td>$\\dfrac{1}{2}$</td></tr>"
            "<tr><td>14</td><td>3</td></tr></table>\n\n"
            "四、解答题：本题共1小题\n\n15. 解：略\n"
        )
        entries = solutions.parse(text, detailed=True, conflicts=[], max_no=15)
        self.assertEqual(entries[12].answer, "$-1$")
        self.assertEqual(entries[12].kind, "fill")
        self.assertEqual(entries[13].answer, "$\\dfrac{1}{2}$")
        self.assertEqual(entries[14].answer, "3")

    def test_multiline_html_table_also_parsed(self):
        text = (
            "一、选择题\n\n"
            "<table>\n<tr><td>1</td><td>2</td></tr>\n"
            "<tr><td>A</td><td>BC</td></tr>\n</table>\n\n"
            "四、解答题\n\n15. 解：略\n"
        )
        entries = solutions.parse(text, detailed=True, conflicts=[], max_no=15)
        self.assertEqual(entries[1].answer, "A")
        self.assertEqual(entries[2].answer, "BC")

    def test_option_header_row_is_skipped(self):
        text = (
            "一、选择题\n\n"
            "<table><tr><td>题号</td><td>1</td><td>2</td><td>3</td></tr>"
            "<tr><td>选项</td><td>C</td><td>B</td><td>D</td></tr></table>\n\n"
            "二、填空题\n\n13. 【答案】3\n"
        )
        entries = solutions.parse(text, detailed=True, conflicts=[], max_no=13)
        self.assertEqual(entries[1].answer, "C")
        self.assertEqual(entries[2].answer, "B")
        self.assertEqual(entries[3].answer, "D")
        self.assertEqual(entries[13].answer, "3")

    def test_inline_multiple_fill_answers_are_split(self):
        text = (
            "二、填空题\n\n"
            "13. 【答案】3 14. 【答案】$(1,+\\infty)$ "
            "15. 【答案】$\\frac{1}{4}$ 16. 【答案】12\n\n"
            "三、解答题\n\n17. 【答案】略\n"
        )
        entries = solutions.parse(text, detailed=True, conflicts=[], max_no=17)
        self.assertEqual(entries[13].answer, "3")
        self.assertEqual(entries[14].answer, "$(1,+\\infty)$")
        self.assertEqual(entries[15].answer, "$\\frac{1}{4}$")
        self.assertEqual(entries[16].answer, "12")
        self.assertEqual(entries[13].kind, "fill")
        self.assertEqual(entries[14].kind, "fill")


if __name__ == "__main__":
    unittest.main()
