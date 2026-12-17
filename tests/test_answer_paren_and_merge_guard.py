"""答案/解析括号归一与题号/串题防护回归（2026-12-14）。

钉住三组口径：
1. ``notation.normalize_parens``：小问标记按位置转半角、数学段/纯数学语境
   转半角、中文语境保留全角、「（1）式」引用不动，纯函数且幂等；
2. 题号行识别放宽到空格分隔（「20 已知函数…」），带上下文守卫；
3. 答案区切块遇到更大未见题号起新块；合并块（别题题头/多组标记）拒收
   并记录，绝不硬拼。

只读临时数据目录：不读、不写生产库，不联网。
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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-paren-merge-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest import answer_join  # noqa: E402
from jzo_editor_backend.ingest.intake import answer_apply  # noqa: E402
from jzo_editor_backend.ingest.intake import notation  # noqa: E402
from jzo_editor_backend.ingest.intake import question_head  # noqa: E402
from jzo_editor_backend.ingest.intake import solutions  # noqa: E402
from jzo_editor_backend.ingest.recognize import mineru_whole  # noqa: E402


class ParenNormalizeTest(unittest.TestCase):
    def test_subitem_markers_convert_by_position(self) -> None:
        self.assertEqual(notation.normalize_parens("（1）求值"), "(1)求值")
        self.assertEqual(notation.normalize_parens("首行\n（2）第二行"),
                         "首行\n(2)第二行")
        self.assertEqual(notation.normalize_parens("  （2）缩进"), "  (2)缩进")
        self.assertEqual(notation.normalize_parens("由条件得。（3）继续"),
                         "由条件得。(3)继续")
        self.assertEqual(notation.normalize_parens("得；\n（四）继续"),
                         "得；\n(四)继续")
        self.assertEqual(notation.normalize_parens("答案：（一）略"),
                         "答案：(一)略")
        self.assertEqual(notation.normalize_parens("答案为：（2）略"),
                         "答案为：(2)略")
        self.assertEqual(notation.normalize_parens("答案:（3）略"),
                         "答案:(3)略")

    def test_math_spans_convert_all_fullwidth_parens(self) -> None:
        self.assertEqual(notation.normalize_parens("$f（x）$"), "$f(x)$")
        self.assertEqual(notation.normalize_parens("$$（a，b）$$"), "$$(a，b)$$")
        self.assertEqual(notation.normalize_parens(r"\(（1）\)"), r"\((1)\)")
        self.assertEqual(notation.normalize_parens(r"\[（2）\]"), r"\[(2)\]")
        self.assertEqual(notation.normalize_parens(r"$\left（x\right）$"),
                         r"$\left(x\right)$")
        self.assertEqual(notation.normalize_parens(r"\text{（答）}"),
                         r"\text{(答)}")

    def test_pure_math_and_latin_context_convert(self) -> None:
        self.assertEqual(notation.normalize_parens("f（x）"), "f(x)")
        self.assertEqual(notation.normalize_parens("sin（x+1）"), "sin(x+1)")
        self.assertEqual(notation.normalize_parens("（a,b）"), "(a,b)")
        self.assertEqual(notation.normalize_parens("（−∞,2]"), "(−∞,2]")
        self.assertEqual(notation.normalize_parens("区间（-∞，2]∪[1，+∞）"),
                         "区间(-∞，2]∪[1，+∞)")

    def test_chinese_context_and_reference_stay_fullwidth(self) -> None:
        self.assertEqual(notation.normalize_parens("（其中 a<b）"),
                         "（其中 a<b）")
        self.assertEqual(notation.normalize_parens("（答）"), "（答）")
        self.assertEqual(notation.normalize_parens("如（1）式所示"),
                         "如（1）式所示")
        self.assertEqual(notation.normalize_parens("见（2）式与（3）式"),
                         "见（2）式与（3）式")

    def test_idempotent(self) -> None:
        samples = [
            "（1）第一问\n（2）第二问",
            "$f（x）$ 与 f（x）",
            "（其中 a<b）与（a,b）",
            r"\text{（答）}（答）",
            "如（1）式所示",
        ]
        for sample in samples:
            once = notation.normalize_parens(sample)
            self.assertEqual(notation.normalize_parens(once), once, sample)

    def test_document_fields_normalize_stem_and_options_too(self) -> None:
        document = {
            "stem": "（1）题干（其中 a<b）\n\n（2）第二问\n\n（3）第三问",
            "options": [
                {"key": "A", "content": "（1）$f（x）$"},
                {"key": "B", "content": "（-∞，2]"},
            ],
            "answer": {"kind": "text", "content": "（1）$f（x）$",
                       "final": "（1）$f（x）$"},
            "solution": "（1）由（a,b）得\n（2）答",
        }
        notation.normalize_document_parens(document)
        self.assertEqual(document["stem"],
                         "(1)题干（其中 a<b）\n\n(2)第二问\n\n(3)第三问")
        self.assertEqual(document["options"][0]["content"], "(1)$f(x)$")
        self.assertEqual(document["options"][1]["content"], "(-∞，2]")
        self.assertEqual(document["answer"]["content"], "(1)$f(x)$")
        self.assertEqual(document["answer"]["final"], "(1)$f(x)$")
        self.assertEqual(document["solution"], "(1)由(a,b)得\n(2)答")


class QuestionHeadSplitTest(unittest.TestCase):
    def test_space_separated_heading_recognized_with_guard(self) -> None:
        found = question_head.match("20 已知函数 $f(x)=$")
        self.assertIsNotNone(found)
        self.assertEqual(question_head.number_of(found), 20)
        self.assertIsNone(question_head.match("12 分）"))
        self.assertIsNone(question_head.match("12 答案：B"))
        self.assertIsNone(question_head.match("20 解析"))
        self.assertIsNone(question_head.match("1.25×10"))
        found = question_head.match("21。设函数")
        self.assertIsNotNone(found)
        self.assertEqual(question_head.number_of(found), 21)

    def test_split_with_space_heading_keeps_q19_q20_separate(self) -> None:
        markdown = (
            "19．已知函数 $f(x)$。\n"
            "（1）求值；\n\n"
            "20 已知函数 $f(x)=x^{2}-(m+2)x+6(m\\in\\mathbf{R})$ .\n"
            "（1）求 $m$ 的范围。\n\n"
            "21．设集合 $A$。\n"
            "求 $A$。\n"
        )
        parsed, _tail = mineru_whole.split_with_tail_kinds(markdown)
        numbers = [number for number, _text, _kind in parsed]
        self.assertEqual(numbers, [19, 20, 21])
        q19 = next(text for number, text, _kind in parsed if number == 19)
        q20 = next(text for number, text, _kind in parsed if number == 20)
        self.assertNotIn("20 已知函数", q19)
        self.assertIn("已知函数", q20)


class AnswerMergeGuardTest(unittest.TestCase):
    def test_answer_tail_splits_on_space_heading(self) -> None:
        tail = (
            "19．【答案】（1）$(-∞,-2]∪[1,+∞)$【解析】（1）集合化简。\n"
            "20 已知函数 $f(x)=x^{2}-(m+2)x+6$ .\n"
            "【答案】（1）答案见解析【解析】（1）当 $a=0$ 时。\n"
            "21．【答案】（1）偶函数【解析】（1）定义域。\n"
            "22．【答案】（1）见解析【解析】（1）证明。\n"
        )
        notes: list[str] = []
        entries = solutions.parse(tail, detailed=True, conflicts=notes)
        self.assertEqual(sorted(entries), [19, 20, 21, 22])
        self.assertNotIn("20 已知函数", entries[19].solution)
        self.assertNotIn("当 $a=0$ 时", entries[19].solution)
        self.assertIn("答案见解析", entries[20].answer)
        self.assertIn("偶函数", entries[21].answer)
        self.assertIn("证明", entries[22].solution)

    def test_multiple_marker_groups_rejected_with_note(self) -> None:
        tail = (
            "19．【答案】（1）2\n"
            "【分析】第一段分析\n【解析】第一段解析\n"
            "【分析】第二段分析\n"
        )
        notes: list[str] = []
        entries = solutions.parse(tail, detailed=True, conflicts=notes)
        self.assertNotIn(19, entries)
        self.assertTrue(any("第 19 题" in note and "合并块" in note
                            for note in notes), notes)

    def test_numbered_solution_steps_are_not_merged_blocks(self) -> None:
        tail = (
            "19．【答案】2【解析】\n"
            "1. 当 $x>0$ 时，原式成立。\n"
            "2. 当 $x<0$ 时，同理可证。\n"
        )
        notes: list[str] = []
        entries = solutions.parse(tail, detailed=True, conflicts=notes)
        self.assertIn(19, entries)
        self.assertIn("当 $x>0$ 时", entries[19].solution)
        self.assertEqual(notes, [])

    def test_answer_join_plan_rejects_foreign_question_head(self) -> None:
        document = {
            "type": "solution",
            "stem": "已知函数。",
            "source": {"question_no": "19"},
        }
        item = {"id": "p19", "page_no": 1, "origin": "test", "assets": [],
                "question": document}
        record = {
            "no": 19,
            "answer": "",
            "solution": "（1）集合化简。\n20 已知函数 $f(x)=x^{2}$ \n（1）求值。\n",
        }
        warnings: list[str] = []
        plan_data = answer_join.plan([item], [record], warnings)
        self.assertEqual(plan_data["writes"], [])
        self.assertTrue(any(entry.get("part") == "solution"
                            and "第 20 题题头" in str(entry.get("reason"))
                            for entry in plan_data["rejected"]),
                        plan_data["rejected"])
        self.assertTrue(any("合并块" in message for message in warnings),
                        warnings)
        answer_join.apply([item], plan_data, warnings)
        self.assertFalse(str(document.get("solution") or "").strip())

    def test_answer_join_apply_direct_rejects_merged_writes(self) -> None:
        document = {
            "type": "solution",
            "stem": "已知函数。",
            "source": {"question_no": "19"},
        }
        item = {"question": document}
        merged = "19．【答案】A\n【解析】A\n20 已知函数 $f(x)$ \n【答案】B\n【解析】B\n"
        plan_data = {"writes": [{"no": 19, "kind": "solution",
                                 "answer": merged, "solution": merged}]}
        warnings: list[str] = []
        answer_join.apply([item], plan_data, warnings)
        self.assertFalse(str(document.get("solution") or "").strip())
        self.assertNotIn("answer", document)
        self.assertTrue(any("合并块" in message for message in warnings),
                        warnings)

    def test_answer_apply_rejects_merged_entry(self) -> None:
        document = {"type": "solution", "stem": "求值。",
                    "source": {"question_no": "19"}}
        entry = solutions.AnswerEntry(
            no=19, kind="solution",
            solution="（1）化简。\n20 已知函数 $f(x)$ \n（1）求值。\n")
        warnings: list[str] = []
        answer_apply.apply_entry(document, entry, warnings)
        self.assertFalse(str(document.get("solution") or "").strip())
        self.assertTrue(any("第 20 题题头" in message
                            and "已拒收" in message for message in warnings),
                        warnings)

    def test_answer_apply_normalizes_parens_in_answer_and_solution(self) -> None:
        document = {"type": "solution", "stem": "求值。",
                    "source": {"question_no": "1"}}
        entry = solutions.AnswerEntry(
            no=1, kind="solution", answer="（1）2",
            solution="（1）由（a,b）得。\n（2）答")
        warnings: list[str] = []
        answer_apply.apply_entry(document, entry, warnings)
        self.assertEqual(document["answer"]["content"], "(1)2")
        self.assertIn("(1)由$(a,b)$得。", document["solution"])
        self.assertIn("(2)答", document["solution"])

    def test_answer_join_apply_normalizes_parens(self) -> None:
        document = {"type": "solution", "stem": "求值。",
                    "source": {"question_no": "1"}}
        item = {"question": document}
        plan_data = {"writes": [{"no": 1, "kind": "text",
                                 "answer": "（1）$f（x）$"}]}
        answer_join.apply([item], plan_data)
        self.assertEqual(document["answer"]["content"], "(1)$f(x)$")

    def test_repair_misplaced_solutions_rejects_merged_text(self) -> None:
        document = {
            "type": "solution",
            "stem": "求值。",
            "source": {"question_no": "19"},
            "answer": {"kind": "text", "content": "（1）化简。\n20 已知函数 $f(x)$ \n" * 8},
        }
        item = {"question": document}
        warnings: list[str] = []
        answer_join.repair_misplaced_solutions([item], warnings)
        self.assertIn("answer", document)
        self.assertFalse(str(document.get("solution") or "").strip())
        self.assertTrue(any("未移入解析" in message for message in warnings),
                        warnings)


if __name__ == "__main__":
    unittest.main(verbosity=2)
