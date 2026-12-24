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
tables = importlib.import_module("jzo_editor_backend.ingest.intake.tables")
math_wrap = importlib.import_module("jzo_editor_backend.ingest.intake.math_wrap")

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


B096_Q19_TABLE = (
    '<table><tr><td>行政区</td><td>门类</td><td>个数</td></tr>'
    '<tr><td rowspan="2">东城区</td><td>A: 革命遗址及革命纪念建筑物</td><td>3</td></tr>'
    '<tr><td>C: 古建筑及历史纪念建筑物</td><td>5</td></tr>'
    '<tr><td>西城区</td><td>C: 古建筑及历史纪念建筑物</td><td>2</td></tr>'
    '<tr><td>丰台区</td><td>A: 革命遗址及革命纪念建筑物</td><td>1</td></tr>'
    '<tr><td>海淀区</td><td>C: 古建筑及历史纪念建筑物</td><td>2</td></tr>'
    '<tr><td rowspan="2">房山区</td><td>C: 古建筑及历史纪念建筑物</td><td>1</td></tr>'
    '<tr><td>E: 古遗址</td><td>1</td></tr>'
    '<tr><td rowspan="2">昌平区</td><td>C: 古建筑及历史纪念建筑物</td><td>1</td></tr>'
    '<tr><td>F: 古墓葬</td><td>1</td></tr></table>'
)


def _table_rows(latex: str) -> list[list[str]]:
    """取出 tabular 里的数据行并按 & 拆格（不含 \\hline 与表头前后壳）。"""
    rows: list[list[str]] = []
    for line in latex.splitlines():
        if "&" not in line:
            continue
        body = line.replace(r"\\ \hline", "").strip()
        rows.append([cell.strip() for cell in body.split("&")])
    return rows


class HtmlTableRowspanColspanTest(unittest.TestCase):
    """B-096 Q19：rowspan/colspan 用 \\multirow/\\multicolumn 保留，不展开成重复行。"""

    def test_b096_q19_rowspan_is_preserved_not_expanded(self):
        latex = tables.convert_html_tables(B096_Q19_TABLE)
        rows = _table_rows(latex)
        self.assertEqual(len(rows), 10, "表头 + 9 个数据行")
        self.assertEqual(rows[0], ["行政区", "门类", "个数"])
        self.assertEqual(rows[1], [
            r"\multirow{2}{*}{东城区}", "A: 革命遗址及革命纪念建筑物", "3"])
        self.assertEqual(rows[2], ["C: 古建筑及历史纪念建筑物", "5"])
        self.assertEqual(rows[3], ["西城区", "C: 古建筑及历史纪念建筑物", "2"])
        self.assertEqual(rows[4], ["丰台区", "A: 革命遗址及革命纪念建筑物", "1"])
        self.assertEqual(rows[5], ["海淀区", "C: 古建筑及历史纪念建筑物", "2"])
        self.assertEqual(rows[6], [
            r"\multirow{2}{*}{房山区}", "C: 古建筑及历史纪念建筑物", "1"])
        self.assertEqual(rows[7], ["E: 古遗址", "1"])
        self.assertEqual(rows[8], [
            r"\multirow{2}{*}{昌平区}", "C: 古建筑及历史纪念建筑物", "1"])
        self.assertEqual(rows[9], ["F: 古墓葬", "1"])
        for name in ("东城区", "房山区", "昌平区"):
            self.assertEqual(latex.count(name), 1, "合并单元格不许展开成重复行")
        self.assertIn(r"\begin{tabular}{|c|c|c|}", latex)
        self.assertEqual(latex, tables.convert_html_tables(latex),
                         "转换必须幂等")
        self.assertNotIn("<table", latex)

    def test_colspan_emits_multicolumn(self):
        html = ('<table><tr><th colspan="2">合计</th><th>个</th></tr>'
                '<tr><td>a</td><td>b</td><td>1</td></tr></table>')
        latex = tables.convert_html_tables(html)
        rows = _table_rows(latex)
        self.assertEqual(rows, [
            [r"\multicolumn{2}{c}{合计}", "个"], ["a", "b", "1"],
        ])
        self.assertIn(r"\begin{tabular}{|c|c|c|}", latex)

    def test_rowspan_multiple_rows_and_clamped_at_table_end(self):
        html = ('<table><tr><td rowspan="3">甲</td><td>1</td><td>x</td></tr>'
                '<tr><td>2</td><td>y</td></tr>'
                '<tr><td rowspan="99">乙</td><td>z</td></tr>'
                '<tr><td>3</td><td>w</td></tr></table>')
        rows = _table_rows(tables.convert_html_tables(html))
        self.assertEqual(rows, [
            [r"\multirow{3}{*}{甲}", "1", "x"],
            ["2", "y"],
            [r"\multirow{2}{*}{乙}", "z"],
            ["3", "w"],
        ])

    def test_attributeless_table_keeps_old_output_and_short_rows_are_padded(self):
        # 完整矩形表（无 rowspan/colspan）输出与旧口径一致。
        full = ('<table><tr><td>h1</td><td>h2</td></tr>'
                '<tr><td>a</td><td>b</td></tr></table>')
        self.assertEqual(
            tables.convert_html_tables(full),
            "\\begin{tabular}{|c|c|}\n\\hline\n"
            "h1 & h2 \\\\ \\hline\n"
            "a & b \\\\ \\hline\n"
            "\\end{tabular}")
        # 混合短行统一补空串到最宽列，tabular 每行都是满列。
        html = ('<table><tr><td>h1</td><td>h2</td><td>h3</td></tr>'
                '<tr><td>a</td></tr>'
                '<tr><td>b</td><td>c</td></tr></table>')
        rows = _table_rows(tables.convert_html_tables(html))
        self.assertEqual(rows, [
            ["h1", "h2", "h3"], ["a", "", ""], ["b", "c", ""],
        ])
        latex = tables.convert_html_tables(html)
        self.assertEqual(latex, tables.convert_html_tables(latex))

    def test_span_attr_variants_and_invalid_values_are_safe(self):
        html = ('<table><tr><td ROWSPAN = \'2\'>A</td>'
                '<td colspan =2>B</td></tr>'
                '<tr><td rowspan="0">C</td><td colspan="-1">D</td></tr>'
                '<tr><td rowspan="bad">E</td><td colspan="bad">F</td></tr>'
                '</table>')
        latex = tables.convert_html_tables(html)
        rows = _table_rows(latex)
        self.assertEqual(rows[0], [
            r"\multirow{2}{*}{A}", r"\multicolumn{2}{c}{B}"])
        self.assertEqual(rows[1], ["C", "D"])
        # 非法/0/负值按 1，后续行补齐到最宽列。
        self.assertEqual(rows[2], ["E", "F", ""])
        self.assertIn(r"\begin{tabular}{|c|c|c|}", latex)

    def test_huge_span_is_clamped_without_exploding(self):
        html = ('<table><tr><td rowspan="999999">A</td>'
                '<td colspan="999999">B</td></tr>'
                '<tr><td>C</td></tr></table>')
        latex = tables.convert_html_tables(html)
        rows = _table_rows(latex)
        self.assertEqual(len(rows), 2)
        self.assertIn(r"\multirow{2}{*}{A}", rows[0][0])
        self.assertIn(r"\multicolumn{1000}{c}{B}", rows[0][1])
        self.assertLessEqual(max(len(row) for row in rows), 1001)
        self.assertIn("C", rows[1])

    def test_no_rows_or_bad_table_is_left_untouched(self):
        for bad in ("<table></table>", "<table><tr></tr></table>",
                    "<table><td>x</td></table>"):
            self.assertEqual(tables.convert_html_tables(bad), bad)

    def test_markdown_table_conversion_has_no_spans(self):
        md = "| a | b |\n| --- | --- |\n| 1 | 2 |"
        self.assertEqual(tables.convert_markdown_tables(md),
                         tables.convert_tables(md))
        self.assertIn(r"\begin{tabular}{|c|c|}", tables.convert_markdown_tables(md))

    def test_math_wrap_keeps_merged_rowspan_table_intact(self):
        once = math_wrap.wrap_text(tables.convert_html_tables(B096_Q19_TABLE))
        wrapped = math_wrap.wrap_text(once)
        rows = _table_rows(wrapped)
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[1][0], r"\multirow{2}{*}{东城区}")
        self.assertNotIn("东城区", rows[2][0])
        self.assertIn("$A$", rows[1][1])
        self.assertEqual(wrapped, math_wrap.wrap_text(wrapped),
                         "稳定后在库口径下包裹幂等")


if __name__ == "__main__":
    unittest.main()
