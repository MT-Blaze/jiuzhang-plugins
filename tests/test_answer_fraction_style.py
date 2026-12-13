"""答案区独立分数统一写大分式（\\dfrac）的回归。

背景（2026-12-13 用户截图）：答案气泡里 ``(2) $\\frac{3}{4}$`` 渲染成小分数。
根因不是把 ``\\dfrac`` 降级，而是答案写入链路（答案页回填 / 整卷回填的
``apply_entry`` 与 ``answer_join.apply``）只做了题面清洗，没有把答案区数学段里的
``\\frac`` / ``\\tfrac`` 收敛到当前默认的大分式。本用例钉住：

- ``notation.promote_fractions`` 只动数学段内的分数命令，正文、裸命令、其它等价
  写法一个字不碰，且幂等；
- 答案页回填（``answer_apply.apply_entry``）与答案 join（``answer_join.apply``）
  写回的文本答案是 ``\\dfrac``；
- 题干 / 解析的清洗口径不受影响。

只读临时数据目录：不读、不写生产库，不联网。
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

# 记号字典走临时目录：空库回落到静态表（\\frac → \\dfrac），绝不碰生产 data/。
_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-answer-frac-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

notation = importlib.import_module("jzo_editor_backend.ingest.intake.notation")
answer_apply = importlib.import_module("jzo_editor_backend.ingest.intake.answer_apply")
solutions = importlib.import_module("jzo_editor_backend.ingest.intake.solutions")
answer_join = importlib.import_module("jzo_editor_backend.ingest.answer_join")

FRAC = "$\\frac{3}{4}$"
DFRAC = "$\\dfrac{3}{4}$"
MULTI = "(1) $\\sqrt{2} + 1$\n\n(2) $\\frac{3}{4}$"
MULTI_DFRAC = "(1) $\\sqrt{2} + 1$\n\n(2) $\\dfrac{3}{4}$"


class PromoteFractionsTest(unittest.TestCase):
    def test_promotes_only_fraction_commands_in_math(self):
        self.assertEqual(notation.promote_fractions(FRAC), DFRAC)
        self.assertEqual(notation.promote_fractions("$\\tfrac{1}{2}$"), "$\\dfrac{1}{2}$")
        self.assertEqual(notation.promote_fractions(MULTI), MULTI_DFRAC)

    def test_leaves_legal_and_out_of_math_text_alone(self):
        self.assertEqual(notation.promote_fractions(DFRAC), DFRAC)
        # 段外的裸命令不是数学段，按数学段规则原样保留。
        self.assertEqual(notation.promote_fractions("\\frac{3}{4}"), "\\frac{3}{4}")
        # 本函数只收敛分数写法，别的等价写法不越权。
        self.assertEqual(notation.promote_fractions("$x \\le 1$"), "$x \\le 1$")
        # \\text{} 里的字不动。
        self.assertEqual(notation.promote_fractions("$\\text{\\frac{3}{4}}$"),
                         "$\\text{\\frac{3}{4}}$")

    def test_idempotent(self):
        once = notation.promote_fractions(MULTI)
        self.assertEqual(notation.promote_fractions(once), once)


class AnswerWritePathTest(unittest.TestCase):
    def test_answer_page_backfill_promotes_fractions(self):
        document = {"type": "fill_blank", "stem": "已知 $x>0$，求最小值\\fillin"}
        entry = solutions.AnswerEntry(no=1, answer=MULTI, kind="fill")
        warnings: list[str] = []
        answer_apply.apply_entry(document, entry, warnings)
        self.assertEqual(document["answer"]["content"], MULTI_DFRAC,
                         "答案页回填必须把 \\frac 收敛成 \\dfrac")
        self.assertEqual(document["answer"]["final"], MULTI_DFRAC)

    def test_join_apply_promotes_text_answer(self):
        document = {
            "type": "solution",
            "stem": "求值。",
            "source": {"question_no": "1"},
        }
        item = {"question": document}
        plan = {"writes": [{"no": 1, "kind": "text", "answer": MULTI}]}
        answer_join.apply([item], plan)
        self.assertEqual(document["answer"]["content"], MULTI_DFRAC,
                         "答案 join 写回的 text 答案必须是 \\dfrac")

    def test_stem_and_solution_keep_their_own_rule(self):
        # 题干/解析仍走各自的清洗链（解析本来就会 normalize_latex），
        # 本改动只补答案区，不替它们另立口径。
        document = {"type": "fill_blank", "stem": "已知 $x>0$，求最小值\\fillin"}
        entry = solutions.AnswerEntry(no=1, answer=FRAC, kind="fill",
                                      solution="解析里 $\\frac{1}{2}$ 照旧")
        warnings: list[str] = []
        answer_apply.apply_entry(document, entry, warnings)
        self.assertEqual(document["answer"]["content"], DFRAC)
        self.assertIn("\\dfrac{1}{2}", document.get("solution", ""),
                      "解析仍按原有 normalize_latex 口径收敛")


if __name__ == "__main__":
    unittest.main(verbosity=2)
