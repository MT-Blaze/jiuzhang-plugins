"""补集被 OCR 写成 ``\\tilde`` / ``\\widetilde`` 变体的回归（B-004 第 19、17 题）。

真实数据（只读查询生产库冻结的样本）：整卷 MinerU 把 ∁ 识别成
``\\tilde{\\mathfrak{Q}}_{U}B``（第 19 题题干/解析）、
``\\tilde{\\mathfrak{O}}_{\\mathrm{A}}B``（第 17 题答案），
同题解析里的标准写法是 ``\\complement_{U}B`` / ``\\complement_{\\mathrm{A}}B``。
这里钉住：

- 所有实际 ``\\tilde`` / ``\\widetilde`` 补集变体经插件清洗入口归一为标准
  ``\\complement``，下标原样保留；
- 普通 ``\\tilde{x}``、``\\widetilde{AB}`` 等非补集语义不受影响；
- 幂等；
- 挂载路径：整卷题目构造（``text._document``，题干/答案/解析同入口）、
  答案页回填（``answer_apply.apply_entry``）、答案 join（``answer_join.apply``）。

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

# 记号字典走临时目录：空库回落到静态表，绝不碰生产 data/。
_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-complement-tilde-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

notation = importlib.import_module("jzo_editor_backend.ingest.intake.notation")
text = importlib.import_module("jzo_editor_backend.ingest.intake.text")
answer_apply = importlib.import_module("jzo_editor_backend.ingest.intake.answer_apply")
solutions = importlib.import_module("jzo_editor_backend.ingest.intake.solutions")
answer_join = importlib.import_module("jzo_editor_backend.ingest.answer_join")

# 真实库冻结样本（只读抽取，未改动）。
Q19_STEM = (
    "已知 $A = \\{x \\mid -2 \\leqslant x \\leqslant 3\\}$ , "
    "$B = \\{x \\mid a - 2 \\lt x \\lt 3a\\}$ , 全集 $U = R$\n\n"
    "(1) 若 $a = 2$ ，求 $A \\cap (\\tilde{\\mathfrak{Q}}_{U} B)$ ;\n\n"
    "(2) 若 $A \\cup B = A$ ，求实数 a 的取值范围."
)
Q19_SOLUTION = (
    "(1) 先求出当 $a=2$ 时 $\\complement_{U}B$ ，"
    "再根据交集的定义求出 $A\\cap(\\complement_{U}B)$ 即可；\n\n"
    "【小问 1 详解】\n\n"
    "所以 $\\tilde{\\mathfrak{Q}}_{U}B=\\left\\{x\\mid x\\leqslant0\\text{ 或 }"
    "x\\geqslant6\\right\\}$ ,\n\n"
    "所以 $A \\cap (\\tilde{\\mathfrak{Q}}_U B) = "
    "\\{x | -2 \\leqslant x \\leqslant 0\\}$ ."
)
Q17_ANSWER = (
    "(1) $A \\cup B = \\{x \\mid x \\geq 2\\}$\n\n"
    "(2) $\\tilde{\\mathfrak{O}}_{\\mathrm{A}}B = "
    "\\left\\{x\\mid 2\\leq x\\leq 3\\text{或} x\\geq 5\\right\\}$"
)


class ComplementTildeVariantTest(unittest.TestCase):
    def test_actual_q19_stem_and_solution_fragments(self):
        stem = notation.clean(Q19_STEM)
        self.assertIn("$A \\cap (\\complement_{U} B)$", stem)
        self.assertNotIn("\\tilde", stem)
        solution = notation.clean(Q19_SOLUTION)
        self.assertIn("$\\complement_{U}B=\\left\\{", solution)
        self.assertIn("$A \\cap (\\complement_{U} B)", solution)
        self.assertNotIn("\\tilde", solution)

    def test_actual_q17_answer_fragment(self):
        answer = notation.clean(Q17_ANSWER)
        self.assertIn("$\\complement_{\\mathrm{A}}B = \\left\\{", answer)
        self.assertNotIn("\\tilde", answer)

    def test_all_actual_and_related_tilde_variants(self):
        cases = [
            ("$A \\cap (\\tilde{\\mathfrak{Q}}_{U} B)$",
             "$A \\cap (\\complement_{U} B)$"),
            ("$\\tilde{\\mathfrak{Q}}_{U}B$", "$\\complement_{U}B$"),
            ("$\\tilde{\\mathfrak{Q}}_U B$", "$\\complement_{U} B$"),
            ("$\\widetilde{\\mathfrak{Q}}_{U}B$", "$\\complement_{U}B$"),
            ("$\\check{\\mathfrak{Q}}_{U}B$", "$\\complement_{U}B$"),
            ("$\\tilde{\\mathfrak{O}}_{\\mathrm{A}}B$",
             "$\\complement_{\\mathrm{A}}B$"),
            ("$\\breve{\\mathfrak{O}}_{\\mathrm{A}}B$",
             "$\\complement_{\\mathrm{A}}B$"),
            ("$\\tilde{\\partial}_{U}B$", "$\\complement_{U}B$"),
            ("$\\tilde{\\partial}_{\\mathrm{A}}B$",
             "$\\complement_{\\mathrm{A}}B$"),
            ("$\\tilde{\\complement}_{U}B$", "$\\complement_{U}B$"),
            ("$\\widetilde{\\complement}_{U}B$", "$\\complement_{U}B$"),
            ("$\\tilde\\complement_U B$", "$\\complement_{U} B$"),
            ("$\\tilde C_{U}B$", "$\\complement_{U}B$"),
            ("$\\widetilde{C}_{U}B$", "$\\complement_{U}B$"),
            ("$A \\cap (\\tilde{\\alpha}_U B)$",
             "$A \\cap (\\complement_{U} B)$"),
            ("$\\check{\\alpha}_{U}A=\\{0,5,6,7,\\cdots\\}$",
             "$\\complement_{U}A=\\{0,5,6,7,\\cdots\\}$"),
            ("$\\tilde{\\alpha}_U B$", "$\\complement_{U} B$"),
            ("$\\check{\\alpha}_{U}B$", "$\\complement_{U}B$"),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(notation.clean(source), expected)

    def test_ocr_cjk_and_missing_base_complement_variants(self):
        """B-011 第 9 题选项 D：∁ 被 OCR 成疒部汉字 / 只丢下 `(_U B)` 残渣。"""
        cases = [
            ("$(\\text{痌} A)\\cap (_U B)$",
             "$(\\complement_{U} A)\\cap (\\complement_{U} B)$"),
            ("$(\\text{痠} N) \\cup (U M)$",
             "$(\\complement_{U} N) \\cup (\\complement_{U} M)$"),
            ("$\\left(\\text{痧}N\\right)\\cup\\left(_{U}M\\right)=_{U}M$",
             "$\\left(\\complement_{U}N\\right)\\cup\\left(\\complement_{U}M\\right)=\\complement_{U}M$"),
            ("$(\\text{癥} B)\\cap (_U C)$",
             "$(\\complement_{U} B)\\cap (\\complement_{U} C)$"),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(notation.clean(source), expected)
        # 正常的 \text{或} / \text{且} 绝不误伤。
        for normal in ("$x \\leqslant 0 \\text{ 或 } x \\geqslant 6$",
                       "$A \\cap B = \\{x \\mid x \\geqslant 1 \\text{ 或 } x \\leqslant 5\\}$"):
            with self.subTest(normal=normal):
                self.assertEqual(notation.clean(normal), normal)

    def test_non_complement_tilde_untouched(self):
        untouched = [
            "$\\tilde{x}$",
            "$\\widetilde{AB}$",
            "$\\tilde{\\mathrm{v}}$",
            "$\\tilde{\\mathrm{o}}x$",
            "$\\tilde{C}x$",
            "$\\tilde{\\alpha}$",
            "$\\check{\\alpha}$",
            "$\\tilde{\\alpha}x$",
            "$\\text{\\tilde{\\mathfrak{Q}}_{U}B}$",
            "题干里的 \\tilde{\\mathfrak{Q}} 只是记号说明",
        ]
        for source in untouched:
            with self.subTest(source=source):
                self.assertEqual(notation.clean(source), source)

    def test_idempotent(self):
        samples = [
            Q19_STEM,
            Q19_SOLUTION,
            Q17_ANSWER,
            "$\\widetilde{\\mathfrak{Q}}_{U}B$",
            "$\\tilde{\\complement}_{U}B$",
        ]
        for sample in samples:
            once = notation.promote_fractions(notation.clean(sample))
            with self.subTest(sample=sample):
                self.assertEqual(notation.clean(once), once)
                self.assertEqual(
                    notation.promote_fractions(notation.clean(once)), once)


class ComplementTildeMountPathTest(unittest.TestCase):
    def test_whole_paper_document_cleans_stem_answer_solution(self):
        warnings: list[str] = []
        document = text._document(
            Q19_STEM, [], Q17_ANSWER, 0, solution=Q19_SOLUTION,
            question_no="19", warnings=warnings)
        self.assertIn("(\\complement_{U} B)", document["stem"])
        self.assertNotIn("\\tilde", document["stem"])
        self.assertIn("\\complement_{U}B", document["solution"])
        self.assertNotIn("\\tilde", document["solution"])
        self.assertIn("\\complement_{\\mathrm{A}}B", document["answer"]["content"])
        self.assertNotIn("\\tilde", document["answer"]["final"])

    def test_answer_page_backfill_cleans_answer_and_solution(self):
        document = {
            "type": "solution",
            "stem": "已知全集 $U=R$，$A=\\{x\\mid -2\\leqslant x\\leqslant3\\}$。",
            "source": {"question_no": "17"},
        }
        entry = solutions.AnswerEntry(
            no=17, kind="solution", answer=Q17_ANSWER, solution=Q19_SOLUTION)
        warnings: list[str] = []
        answer_apply.apply_entry(document, entry, warnings)
        self.assertIn("\\complement_{\\mathrm{A}}B",
                      document["answer"]["content"])
        self.assertNotIn("\\tilde", document["answer"]["content"])
        self.assertNotIn("\\tilde", document["solution"])
        self.assertIn("\\complement_{U}B", document["solution"])

    def test_answer_join_cleans_text_answer_and_solution(self):
        document = {
            "type": "solution",
            "stem": "已知全集 $U=R$。",
            "source": {"question_no": "17"},
        }
        item = {"question": document}
        plan = {"writes": [{
            "no": 17, "kind": "text", "answer": Q17_ANSWER,
            "solution": Q19_SOLUTION,
        }]}
        answer_join.apply([item], plan)
        self.assertIn("\\complement_{\\mathrm{A}}B",
                      document["answer"]["content"])
        self.assertNotIn("\\tilde", document["answer"]["final"])
        self.assertIn("\\complement_{U}B", document["solution"])
        self.assertNotIn("\\tilde", document["solution"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
