# -*- coding: utf-8 -*-
"""B-013 第 12 题选项并项回归（2026-12-14）。

背景：整卷 MinerU 块里 A/B/C 挤在同一行、D 另起一段；``_split_inline_options``
先把 A/B/C 拆成独立行，``shapes._rejoin_terminal_options`` 再用空格把「D. …」
拼回 C 的末行，行式拆分每行只认行首标签，D 被整段吞进 C——审核页只剩 3 个选项，
答案「ABD」也因「D 不在选项里」被拒收。

本用例钉住：

- 真实 Q12 块经 ``shapes.normalize`` + ``split_options`` 得 A–D 四项，D 内容完整；
- 空行分隔、单行两种原有形态仍拆出四项；
- ``split_options`` 对「C 行尾夹 D」形状回落行内拆分，不再吞项；
- 选项齐全时答案 ABD 写入 choice_keys；缺 D 时拒收理由点明「选项疑似缺 D」。

只读：不读不写生产库，不联网。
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

# 同其它 ingest 用例：临时数据目录，绝不碰生产 data/。
_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-q12-options-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.intake import shapes  # noqa: E402
from jzo_editor_backend.ingest import answer_join  # noqa: E402
from jzo_plugin_sdk.content import question_parser  # noqa: E402

# 真实块：与 split_with_tail_kinds 交给 document_of_with_images 的文本一致
# （大题标题行会在切块时剥掉，所以块尾就是 D）。
Q12_BLOCK = (
    r"12. 设函数 $f(x)=\left\{\begin{aligned}&|2^{x}-1|,x\leq2\\&|-x+5,x>2\end{aligned}\right.$"
    r" ，集合 $M=\left\{x\mid f^{2}(x)+2f(x)+k=0,k\in R\right\}$ ，则下列命题正确的是（）"
    "\n\n"
    r"A. 当 k=0 时， $M=\{0,5,7\}$ B. 当 k>1 时， $M=\varnothing$"
    r" C. 若 $M=\{a,b,c\}$ ，则 k 的取值范围为 $(-15,-3)$"
    "\n\n"
    r"D. 若 $M=\{a,b,c,d\}$ （其中 a<b<c<d），则 $2^{a}+2^{b}+c+d=14$"
)


def _split(text: str) -> dict:
    normalized, _warnings = shapes.normalize(text)
    return question_parser.split_options(normalized)


def _item(number: int, letters: str, kind: str = "multiple_choice") -> dict:
    document = {
        "stem": "题干 %d" % number,
        "type": kind,
        "source": {"question_no": str(number)},
        "options": [{"key": letter, "content": letter} for letter in letters],
    }
    return {"id": "p%d" % number, "page_no": 1, "origin": "test",
            "assets": [], "question": document}


class Q12OptionSwallowTest(unittest.TestCase):
    def test_real_block_keeps_four_options(self) -> None:
        result = _split(Q12_BLOCK)
        self.assertTrue(result["split"])
        self.assertEqual([item["label"] for item in result["options"]],
                         ["A", "B", "C", "D"])
        by_label = {item["label"]: item["text"] for item in result["options"]}
        self.assertIn(r"(-15,-3)", by_label["C"])
        self.assertNotIn("D.", by_label["C"], "C 里不许再夹 D 的标签")
        self.assertNotIn("2^{a}", by_label["C"], "C 里不许再夹 D 的内容")
        self.assertIn(r"2^{a}+2^{b}+c+d=14", by_label["D"])
        self.assertIn("a<b<c<d", by_label["D"])

    def test_blank_line_separated_options_still_split(self) -> None:
        result = _split("题干\n\nA. 甲\n\nB. 乙\n\nC. 丙\n\nD. 丁")
        self.assertTrue(result["split"])
        self.assertEqual([item["text"] for item in result["options"]],
                         ["甲", "乙", "丙", "丁"])

    def test_single_line_options_still_split(self) -> None:
        result = _split("题干 A. 甲 B. 乙 C. 丙 D. 丁")
        self.assertTrue(result["split"])
        self.assertEqual([item["text"] for item in result["options"]],
                         ["甲", "乙", "丙", "丁"])

    def test_swallowed_next_label_falls_back_to_inline(self) -> None:
        # 行式拆分遇到「C. 丙 D. 丁」不再整段吞进 C，回落行内按标签重切。
        result = _split("题干\nA. 甲\nB. 乙\nC. 丙 D. 丁")
        self.assertTrue(result["split"])
        self.assertEqual([item["label"] for item in result["options"]],
                         ["A", "B", "C", "D"])
        self.assertEqual([item["text"] for item in result["options"]],
                         ["甲", "乙", "丙", "丁"])


class Q12AnswerBackfillTest(unittest.TestCase):
    def test_abd_written_when_four_options_exist(self) -> None:
        items = [_item(12, "ABCD")]
        warnings: list[str] = []
        plan = answer_join.plan(items, [{"no": 12, "answer": "ABD"}], warnings)
        answer_join.apply(items, plan, warnings)
        self.assertEqual(plan["rejected"], [])
        self.assertEqual(items[0]["question"]["answer"]["choice_keys"],
                         ["A", "B", "D"])
        self.assertEqual(items[0]["question"]["answer"]["final"], "ABD")

    def test_missing_d_rejection_points_at_option(self) -> None:
        items = [_item(12, "ABC")]
        warnings: list[str] = []
        plan = answer_join.plan(items, [{"no": 12, "answer": "ABD"}], warnings)
        self.assertEqual(plan["writes"], [])
        self.assertIn("选项疑似缺 D", plan["rejected"][0]["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
