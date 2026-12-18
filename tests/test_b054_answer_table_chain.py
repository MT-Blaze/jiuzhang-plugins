# -*- coding: utf-8 -*-
"""B-054 解析版试卷两处缺陷回归：跨页题号链压顶、无标题 HTML 答案速查表。

1. 本地自动切题：P3 实切 q10–q14，但文本层行首题头只认到 11。旧 ``guards``
   只用行首 ``starts`` 推进 previous_max，P4 的 q15 因超出续页上限被跳过，
   P5/P6 跟着被跳过，P7 答案页（最小题号 16）反而被放行切成 q16–q19。
2. 整卷 Markdown：答案区没有「参考答案」标题，直接以 HTML 答案速查表开头；
   旧拆题不认这种起点，答案表与解析段全并进第 19 题题干，tail 为空、答案
   0/19 未回填。题干里的数据表（Q15）不能被误当答案区起点。

只读内存文本，不读不写生产库，不联网。
"""

from __future__ import annotations

import importlib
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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-b054-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

mineru_whole = importlib.import_module(
    "jzo_editor_backend.ingest.recognize.mineru_whole")
solutions = importlib.import_module(
    "jzo_editor_backend.ingest.intake.solutions")
guards = importlib.import_module(
    "jzo_editor_backend.ingest.recognize.guards")


def _regions(numbers: list[int]) -> list[dict]:
    return [{"no": number, "label": "%d." % number,
             "text": "%d. 第 %d 题题干。" % (number, number)}
            for number in numbers]


def _lines(numbers: list[int]) -> list[dict]:
    return [{"text": "%d. 第 %d 题题干。" % (number, number)}
            for number in numbers]


class B054ChainGuardTest(unittest.TestCase):
    """P3 行首证据只到 11，实切 10–14：链顶必须推到 14，答案页 16–19 被拦。"""

    def _pages_and_lines(self) -> tuple[list[dict], dict[int, list[dict]]]:
        pages = [
            {"page": 1, "width": 1000, "height": 1400,
             "regions": _regions(list(range(1, 7)))},
            {"page": 2, "width": 1000, "height": 1400,
             "regions": _regions(list(range(7, 10)))},
            {"page": 3, "width": 1000, "height": 1400,
             "regions": _regions(list(range(10, 15)))},
            {"page": 4, "width": 1000, "height": 1400,
             "regions": _regions([15, 16])},
            {"page": 5, "width": 1000, "height": 1400,
             "regions": _regions([17, 18])},
            {"page": 6, "width": 1000, "height": 1400,
             "regions": _regions([19])},
            # 答案页：4 块最小题号 16；旧口径 previous_max=11 时
            # 16 <= 11 + 4 + 1，会被放行切成 q16–q19。
            {"page": 7, "width": 1000, "height": 1400,
             "regions": _regions([16, 17, 18, 19])},
        ]
        lines_by_page = {
            1: _lines(list(range(1, 7))),
            2: _lines(list(range(7, 10))),
            3: [
                {"text": "10. 已知函数 $f(x)$."},
                {"text": "11. 下列说法正确的是."},
                # 12–14 的行首题头被文本层并进上一句/拆碎：只进 heads，不进 starts。
                {"text": "由题意得。12. 已知集合 $A=\\{1,2\\}$."},
                {"text": "同理可得。13. 设函数 $g(x)=x^2$."},
                {"text": "综上所述。14. 求数列 $\\{a_n\\}$ 的通项公式."},
            ],
            4: _lines([15, 16]),
            5: _lines([17, 18]),
            6: _lines([19]),
            7: _lines([16, 17, 18, 19]),
        }
        return pages, lines_by_page

    def test_p3_previous_max_advances_to_14_and_answer_page_is_dropped(self):
        pages, lines_by_page = self._pages_and_lines()
        starts, heads, _bad = guards._line_evidence(lines_by_page, 3)
        self.assertEqual(starts, [10, 11])
        self.assertEqual(heads, [10, 11, 12, 13, 14])

        ledger = {"failures": [], "progress": []}
        stats: dict = {}
        notes = guards.apply_chain_guards(
            pages, lines_by_page, ledger=ledger, file="B-054.pdf", stats=stats)
        self.assertEqual(notes, [])
        self.assertEqual([r["no"] for r in pages[2]["regions"]],
                         [10, 11, 12, 13, 14])
        self.assertEqual([r["no"] for r in pages[3]["regions"]], [15, 16])
        self.assertEqual([r["no"] for r in pages[4]["regions"]], [17, 18])
        self.assertEqual([r["no"] for r in pages[5]["regions"]], [19])
        self.assertEqual(pages[6]["regions"], [],
                         "答案页 16–19 不得被切成题目")
        self.assertIn(7, stats.get("excluded_pages", []))
        alive = [r["no"] for entry in pages for r in entry["regions"]]
        self.assertEqual(alive, list(range(1, 20)))


B054_MARKDOWN = r"""## 一、单项选择题（本题共8小题）

1. 已知集合 $A=\{1,2\}$，则 $A\cap B=(\quad)$
A. $\{1\}$ B. $\{2\}$ C. $\{3\}$ D. $\{4\}$

2. 已知命题 $p$，则 $\neg p$ 为（）
A. 甲 B. 乙 C. 丙 D. 丁

3. 对于函数 $y=f(x)$，则 $f(f(1))$ 值为（）
A. 1 B. 2 C. 3 D. 4

4. 下列不等式恒成立的是（）
A. 甲 B. 乙 C. 丙 D. 丁

5. 下列函数表示同一函数的是（）
A. 甲 B. 乙 C. 丙 D. 丁

6. 已知 $x\in\mathbf{R}$，则（）
A. 甲 B. 乙 C. 丙 D. 丁

7. 已知向量 $\vec a=(1,2)$，则 $|\vec a|=$（）
A. 1 B. $\sqrt{3}$ C. 2 D. $\sqrt{5}$

8. 已知 $\sin\alpha=\frac{1}{2}$，则 $\cos 2\alpha=$（）
A. $\frac{1}{2}$ B. $-\frac{1}{2}$ C. $\frac{\sqrt{3}}{2}$ D. $-\frac{\sqrt{3}}{2}$

## 二、多项选择题（本题共3小题）

9. 下列选项中正确的是（）
A. 甲 B. 乙 C. 丙 D. 丁

10. 下列说法正确的是（）
A. 甲 B. 乙 C. 丙 D. 丁

11. 已知函数 $f(x)$，则下列结论正确的是（）
A. 甲 B. 乙 C. 丙 D. 丁

## 三、填空题（本题共3小题）

12. 已知集合 $A=\{1,2\}$，则 $A$ 的子集个数为______.

13. 函数 $f(x)=\frac{1}{x-1}$ 的定义域为______.

14. 若 $a+b=2$，则 $ab$ 的最大值为______.

## 四、解答题（本题共5小题）

15. 已知函数 $f(x)=2\sin 2x$，完成下表：
<table><tr><td>$2x-\frac{\pi}{6}$</td><td>$2x+\frac{\pi}{3}$</td></tr><tr><td>$-\frac{\pi}{3}$</td><td>$0$</td></tr></table>
(1) 求 $f(x)$ 的单调区间；
(2) 若 $f(x)=1$，求 $x$ 的取值集合.

16. 已知数列 $\{a_n\}$ 满足 $a_1=1$，$a_{n+1}=2a_n+1$.
(1) 求 $a_n$；
(2) 求前 $n$ 项和 $S_n$.

17. 已知函数 $f(x)=x^3-3x$.
(1) 求 $f(x)$ 的极值；
(2) 若 $f(x)=a$ 有三个实根，求 $a$ 的范围.

18. 已知椭圆 $C:\frac{x^2}{4}+y^2=1$.
(1) 求离心率；
(2) 求面积最大值.

19. 已知 $n$ 元有限集 $A$，求 $m$ 的值.
(1) 若 $m>0$，求 $m$；
(2) 是否存在满足条件的集合？请说明理由.

<table><tr><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td><td>6</td><td>7</td><td>8</td><td>9</td><td>10</td><td>11</td></tr><tr><td>B</td><td>D</td><td>D</td><td>C</td><td>A</td><td>B</td><td>A</td><td>C</td><td>AD</td><td>BD</td><td>ABD</td></tr></table>

12. $-1$ 13. $\dfrac{1}{2}$ 14. $3$

15. (1) 略；(2) 略。
16. (1) 略；(2) 略。
17. (1) 略；(2) 略。
18. (1) 略；(2) 略。
19. (1) 略；(2) 略。
"""


class B054WholeMarkdownTest(unittest.TestCase):
    def test_answer_table_without_title_cuts_tail_and_backfills_1_to_19(self):
        parsed, tail = mineru_whole.split_with_tail_kinds(B054_MARKDOWN)
        numbers = [number for number, _text, _kind in parsed]
        self.assertEqual(numbers, list(range(1, 20)))
        self.assertTrue(tail.startswith("<table>"),
                        "tail 应从无标题答案速查表开始")
        self.assertNotIn("<table><tr><td>1</td><td>2</td>",
                         "\n".join(text for _n, text, _k in parsed))
        q15 = next(text for number, text, _kind in parsed if number == 15)
        self.assertIn("2x-\\frac{\\pi}{6}", q15,
                      "题干数据表不能被当答案区截断")
        self.assertIn("(1) 求", q15)
        for number, text, _kind in parsed:
            self.assertNotIn("12. $-1$ 13.", text, number)

        kinds = {
            number: ("solution" if section in ("solution", "proof")
                     else "choice" if section in ("single_choice", "multiple_choice")
                     else "fill" if section == "fill_blank" else "")
            for number, _text, section in parsed}
        entries = solutions.parse(tail, detailed=True, conflicts=[],
                                  max_no=19, kinds=kinds)
        self.assertEqual(
            {no: entries[no].answer for no in range(1, 12)},
            {1: "B", 2: "D", 3: "D", 4: "C", 5: "A", 6: "B", 7: "A",
             8: "C", 9: "AD", 10: "BD", 11: "ABD"})
        self.assertEqual(entries[12].answer, "$-1$")
        self.assertEqual(entries[13].answer, "$\\dfrac{1}{2}$")
        self.assertEqual(entries[14].answer, "$3$")
        for no in range(12, 15):
            self.assertEqual(entries[no].kind, "fill", no)
        for no in range(15, 20):
            self.assertIn("略", entries[no].solution, no)

    def test_multiline_headerless_answer_table_without_title_is_cut(self):
        markdown = (
            "19. 已知集合 $A$，求 $m$ 的值.\n\n"
            "<table>\n"
            "<tr><td>1</td><td>2</td></tr>\n"
            "<tr><td>A</td><td>BC</td></tr>\n"
            "</table>\n\n"
            "3. 【答案】$3$\n"
        )
        parsed, tail = mineru_whole.split_with_tail_kinds(markdown)
        self.assertEqual([number for number, _text, _kind in parsed], [19])
        self.assertTrue(tail.startswith("<table>"))
        self.assertNotIn("BC", parsed[0][1])
        entries = solutions.parse(tail, detailed=True, conflicts=[], max_no=19)
        self.assertEqual(entries[1].answer, "A")
        self.assertEqual(entries[2].answer, "BC")


if __name__ == "__main__":
    unittest.main(verbosity=2)
