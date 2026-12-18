# -*- coding: utf-8 -*-
"""MinerU 整卷答案/题干拆分的两处实测回归（B-036 / B-037）。

- 速查表被压成一行（``1. A2. A3. D4. C…`` / ``13. $…$ 14. 必要不充分 15. …``）
  时仍要按题号拆回每题；
- 答案区没有「参考答案」标题、直接以 ``1.B 【解析】`` 从 1 重排时，要截成
  答案区，不能并进最后一题题干；
- 题干末尾紧贴选项 A（``正确的是A.b<c B.a<b C.c<a D.c<b``）仍要认出 A–D 选项。

只读内存文本，不读不写生产库。
"""

from __future__ import annotations

import os
import sys
import tempfile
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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-ansflat-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.recognize import mineru_whole  # noqa: E402
from jzo_editor_backend.ingest.recognize import shared as recognize_shared  # noqa: E402
from jzo_editor_backend.ingest.recognize import whole_anchor  # noqa: E402
from jzo_editor_backend.ingest.intake import solutions  # noqa: E402


class FlattenedQuickTableTest(unittest.TestCase):
    def test_01_glued_choices_and_long_fill_line_are_split(self) -> None:
        tail = (
            "参考答案\n\n"
            "1. A2. A3. D4. C5. B 6. D 7. B 8. B 9. BC 10. BCD 11. BC 12. AB\n"
            "13. $\\left[\\frac{1}{2},+\\infty\\right)$ 14. 必要不充分 "
            "15. $\\left(-1,\\frac{1}{2}\\right)$ 16. $\\left(-\\infty,\\frac{3}{2}\\right]$ "
            "17. (1) $f(x)=2x+1$ ; (2) $\\left[-\\frac{9}{8},5\\right]$\n"
            "\n解：设一次函数 $f(x)=kx+b$，所以 $f(x)=2x+1$。\n"
        )
        entries = solutions.parse(tail, detailed=True, conflicts=[], max_no=22)
        self.assertEqual([entries[no].answer for no in range(1, 13)],
                         ["A", "A", "D", "C", "B", "D", "B", "B", "BC", "BCD", "BC", "AB"])
        for no in range(1, 13):
            self.assertEqual(entries[no].kind, "choice", no)
        self.assertEqual(entries[13].answer, "$\\left[\\frac{1}{2},+\\infty\\right)$")
        self.assertEqual(entries[14].answer, "必要不充分")
        self.assertEqual(entries[15].answer, "$\\left(-1,\\frac{1}{2}\\right)$")
        self.assertEqual(entries[16].answer, "$\\left(-\\infty,\\frac{3}{2}\\right]$")

    def test_03_glued_solution_block_and_leading_answer_before_marker(self) -> None:
        text = (
            "21. 已知函数，求最值。所以该公司需要考虑转型。"
            "22.（1） $t_{\\min}=2$ ；（2） $\\left[\\frac{1}{2},2\\right]$ .\n\n"
            "【详解】(1) 由题意得 $t > 2$，所以 $t_{\\min}=2$.\n"
        )
        entries = solutions.parse(text, detailed=True, conflicts=[], max_no=22)
        self.assertIn("t_{\\min}=2", entries[22].answer)
        self.assertIn("t > 2", entries[22].solution)
        lead = solutions.parse("1.B 【解析】已知集合 $A$，所以选 B.\n",
                               detailed=True, conflicts=[], max_no=22)
        self.assertEqual(lead[1].answer, "B")
        self.assertIn("所以选 B", lead[1].solution)

    def test_04_multi_choice_section_description_overrides_generic_title(self) -> None:
        heading = (
            "## 二、选择题:本题共3小题,每小题6分,共18分。"
            "在每小题给出的选项中,有多项符合题目要求。"
        )
        self.assertEqual(mineru_whole._section_of(heading)[0], "multiple_choice")

    def test_05_parenthesized_section_headings_are_recognized_and_distinct(self) -> None:
        generic = mineru_whole._section_of("## 一、选择题（共60分）")
        paren = mineru_whole._section_of(
            "## (一)单项选择题（共8小题，每小题5分.）")
        multi = mineru_whole._section_of(
            "## (二)多项选择题（共4小题，每小题5分.在每小题给出的选项中，"
            "有多项符合题目要求）")
        self.assertEqual(paren[0], "single_choice")
        self.assertEqual(multi[0], "multiple_choice")
        self.assertNotEqual(generic[1], paren[1],
                            "「一、选择题」与「(一)单项选择题」不是同一小节，"
                            "不能把后者当成答案区重启截断")

    def test_02_solution_steps_are_not_split_into_questions(self) -> None:
        text = (
            "1. A\n\n"
            "17. 解：设 $x > 0$，由题意得 $x = 1$，所以 $x = 1$。 \n"
        )
        entries = solutions.parse(text, detailed=True, conflicts=[], max_no=22)
        self.assertEqual(entries[1].answer, "A")
        self.assertNotIn(2, entries)
        self.assertNotIn(3, entries)


class AnswerTailWithoutTitleTest(unittest.TestCase):
    def test_01_restart_numbering_cuts_answer_tail_from_last_stem(self) -> None:
        markdown = (
            "19.(17分)已知 $n$ 元有限集 $A$，求 $m$ 的值；\n\n"
            "(1) 若 $m > 0$，求 $m$；\n\n"
            "(3) 是否存在的集合？请说明理由.\n\n"
            "1.B 【解析】已知集合 $A$，所以选 B.\n\n"
            "2.D 【解析】由全集运算得 D.\n"
        )
        parsed, tail = mineru_whole.split_with_tail_kinds(markdown)
        self.assertEqual([number for number, _text, _kind in parsed], [19])
        self.assertIn("(3) 是否存在的集合", parsed[0][1])
        self.assertNotIn("1.B 【解析】", parsed[0][1],
                         "答案区不得并进第 19 题题干")
        self.assertTrue(tail.startswith("1.B 【解析】"))


class GluedOptionAfterChineseTest(unittest.TestCase):
    def test_01_option_a_directly_after_stem_chinese_is_parsed(self) -> None:
        block = (
            "11.若 $a = \\frac{\\sqrt{2}}{4} +\\frac{\\pi}{16},"
            "b = \\frac{1}{4} +\\frac{\\pi}{9},c = \\frac{\\sqrt{3}}{4} +\\frac{\\pi}{36}$ "
            "，则下列结论正确的是A.b<c B.a<b C.c<a D.c<b"
        )
        document, _refs = whole_anchor.document_of_with_images(
            block, 11, "single_choice")
        self.assertEqual(document.get("type"), "single_choice")
        options = document.get("options") or []
        self.assertEqual([item.get("key") for item in options], ["A", "B", "C", "D"])
        self.assertIn("b<c", options[0].get("content", ""))
        self.assertIn("c<b", options[3].get("content", ""))

    def test_02_anchor_options_fallback_trims_trailing_fraction_noise(self) -> None:
        anchor = ("下列“若p，则q”形式的命题中，p是q的必要条件的个数为\n"
                  "A. 0\nB. 1\nC. 2\nD. 3\n2\n1")
        options = mineru_whole._options_from_anchor(anchor, 7, "single_choice")
        self.assertEqual([item["key"] for item in options], ["A", "B", "C", "D"])
        self.assertEqual([item["content"] for item in options], ["0", "1", "2", "3"])


class WholeReferenceMergeTest(unittest.TestCase):
    def test_01_whole_text_and_number_stay_authoritative(self) -> None:
        incoming = {
            "stem": "整卷题干",
            "source": {"question_no": "1"},
            "images": [],
        }
        local = {
            "stem": "（自动切题：占位）",
            "source": {"question_no": "9", "paper_title": "哈三中"},
            "images": [{"id": "img_auto_1_0", "role": "stem",
                        "uri": "/static/pending/local.png"}],
        }
        merged = recognize_shared.merge_local(incoming, local, question_no=7)
        self.assertEqual(merged["stem"], "整卷题干")
        self.assertEqual(merged["source"]["question_no"], "7")
        self.assertEqual(merged["source"]["paper_title"], "哈三中")
        self.assertEqual([image["id"] for image in merged["images"]],
                         ["img_auto_1_0"])

    def test_02_inline_images_reused_when_result_package_missing(self) -> None:
        base = {
            "images": [
                {"id": "img_auto_4_4", "role": "stem",
                 "uri": "/static/pending/local.png"},
                {"id": "img_fig_stem_17_0", "role": "stem",
                 "uri": "/static/pending/inline.jpg"},
            ]
        }

        def fake_bytes(uri: str) -> bytes:
            return b"JPG" if uri.endswith("inline.jpg") else b"PNG"

        with mock.patch.object(mineru_whole, "_asset_bytes",
                               side_effect=fake_bytes):
            package = mineru_whole._augment_package_images(
                base, {}, {"0": "images/inline.jpg"}, {})
        self.assertEqual(package.get("images/inline.jpg"), b"JPG")
        self.assertNotIn("images/local.png", package)


if __name__ == "__main__":
    unittest.main()
