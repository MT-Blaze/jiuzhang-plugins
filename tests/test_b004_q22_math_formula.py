"""B-004 第 22 题（哈尔滨德强高中高一上 9 月月考）：解析/答案里裸露数学内容的公式化回归。

真实数据（只读查询生产库冻结的样本）：整卷 MinerU 的题干与解析本来带 ``$...$``，
但答案页 AI 转录回填的解析（``answer_pages`` → ``answer_join.apply``）是一段
逐字纯文本：集合 ``{1,2,3}`` / ``{1}``、带下标的 ``M_n``、``n∈N*``、Unicode 上标
``2⁵`` / ``2ⁿ``、纯数字等式 ``2-1=1`` / ``1+2+3+1+2+1+2=12`` 都没有定界符；
已有公式段里的裸集合 ``$T={1,2,3,4,5,6}$`` 也没转义成 ``\\{...\\}``。

这里钉住：

- 纯函数层（``math_terms``）的 Unicode 上标折叠、裸集合识别与公式内花括号转义，
  保护 ``\\frac{1}{2}`` / ``x^{2}`` / ``\\text{...}`` 等既有 LaTeX 结构；
- 插件包裹层（``math_wrap``）对真实 Q22 解析/答案与 Q4 解析的公式化结果：
  数学内容全部成对 ``$...$``，不再有裸集合/上下标/等式；普通中文、年份日期、
  题号、普通整数、已有 ``$...$`` 与 ``\\text{}`` 不误伤；幂等；
- 写入与展示挂载路径：``math_wrap.apply_document`` / ``apply_math_fields``、
  整卷构造 ``text._document``、答案页回填 ``answer_apply.apply_entry``、
  答案 join ``answer_join.apply``、中转站读库兜底 ``batches.row_to_item``。

只读临时数据目录：不读、不写生产库，不联网。
"""

from __future__ import annotations

import importlib
import json
import os
import re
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
_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-b004-q22-math-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

math_terms = importlib.import_module("jzo_plugin_sdk.content.math_terms")
math_wrap = importlib.import_module("jzo_editor_backend.ingest.intake.math_wrap")
notation = importlib.import_module("jzo_editor_backend.ingest.intake.notation")
text = importlib.import_module("jzo_editor_backend.ingest.intake.text")
answer_apply = importlib.import_module(
    "jzo_editor_backend.ingest.intake.answer_apply")
solutions = importlib.import_module("jzo_editor_backend.ingest.intake.solutions")
answer_join = importlib.import_module("jzo_editor_backend.ingest.answer_join")
batches = importlib.import_module("jzo_editor_backend.pending.batch.batches")

# 真实 B-004 Q22 解析原文（只读抽取的未清洗裸文本，保留行结构与标点）。
Q22_SOLUTION = """【分析】(1) 先求出集合{1,2,3}的所有非空子集，根据“交替和”的定义分别求和后可得所有的“交替和”的和；
(2) 根据题意计算每个元素出现的次数求所有非空子集的元素和的总和；
(3) 将集合$M_n$的所有非空子集分类，并将含有3的多元素子集与不含有3的非空子集配对求出每对集合的“交替和”的和，再加上单元素集{3}的“交替和”即可.
【小问1详解】
集合{1,2,3}的非空子集有{1},{2},{3},{1,2},{1,3},{2,3},{1,2,3}，
根据题意，集合{1},{2},{3}的交替和分别为1,2,3，
集合{1,2}的交替和为2-1=1，
集合{1,3}的交替和为3-1=2，
集合{2,3}的交替和为3-2=1，
集合{1,2,3}的交替和为3-2+1=2，
所以，集合{1,2,3}的所有非空子集的交替和的总和为1+2+3+1+2+1+2=12。
【小问2详解】
集合$T={1,2,3,4,5,6}$的所有非空子集中，考虑数字1在子集中出现的情况，
相当于从剩下的5个元素中选取若干个元素与1组成子集，那么1出现的次数为2⁵=32次.
同理，每个元素出现的次数为2⁵=32次，
所以，集合$T$所有非空子集的元素和的总和为32×(1+2+3+4+5+6)=672。
【小问3详解】
集合$M_n={a_k|a_k=5-2k,k=1,2,…,n}={3,1,-1,-3,…,5-2n}$，其非空子集有2ⁿ-1个，
将这些非空子集分为3类：第一类，含元素3的单元素集{3}，有1个，其“交替和”为3；
第二类，含元素3的多元素集合（至少两个元素），有$2^{n-1}-1$个；
第三类，不含元素3的非空集合，有$2^{n-1}-1$个，
将第二类中的集合$A$与第三类中的集合$A'($集合$A$中的元素去掉元素3构成的新集合）配对，
则集合$A$与集合$A'$的“交替和”的和始终为3，
如取$A={3,1,-5}$，则$A'={1,-5}$，集合$A$与集合$A'$的“交替和”的和为[3-1+(-5)]+[1-(-5)]=3，
这样的配对共有$2^{n-1}-1$组，因此集合$M_n$的所有非空子集的“交替和”的总和为
$3(2^{n-1}-1)+3=3×2^{n-1},n∈N*。$"""

Q22_ANSWER = "(1) 12； (2) 672； (3) $3×2^{n-1},n∈N*。$"

# 真实 B-004 Q4 解析节选（同批答案页回填的另一个裸集样本）。
Q4_SOLUTION = (
    "【分析】根据集合与元素的关系及集合的表示一一判断即可得结论.\n"
    "【详解】对于$A$，0是元素不是集合，{0}表示以0为元素的一个集合，所以$A$错误；\n"
    "对于$B$，集合{1,2,3}与{3,2,1}的元素完全相同，所以$B$正确；"
)

Q22_STEM = (
    "已知集合 $A=\\{2,3,5\\}$，$B=\\{1,2,3\\}$，"
    "$T = \\{1, 2, 3, 4, 5, 6\\}$，"
    "$M_{n}=\\left\\{a_{k}\\mid a_{k}=5-2k,k=1,2,\\cdots,n\\right\\}$。"
)


def _strip_math(text: str) -> str:
    return re.sub(r"\$\$[\s\S]*?\$\$|\$[^$]*\$", "", text)


class Q22RealSampleWrapTest(unittest.TestCase):
    def test_real_q22_solution_all_math_is_wrapped(self) -> None:
        out = math_wrap.wrap_math_text(Q22_SOLUTION)
        expected_fragments = (
            r"集合$\{1,2,3\}$的所有非空子集",
            r"$\{1\},\{2\},\{3\},\{1,2\},\{1,3\},\{2,3\},\{1,2,3\}$",
            r"集合$\{1\},\{2\},\{3\}$的交替和分别为1,2,3",
            r"集合$\{1,2\}$的交替和为$2-1=1$",
            r"集合$\{1,3\}$的交替和为$3-1=2$",
            r"集合$\{2,3\}$的交替和为$3-2=1$",
            r"集合$\{1,2,3\}$的交替和为$3-2+1=2$",
            r"的总和为$1+2+3+1+2+1+2=12$。",
            r"集合$T=\{1,2,3,4,5,6\}$的所有非空子集",
            r"那么1出现的次数为$2^{5}=32$次",
            r"每个元素出现的次数为$2^{5}=32$次",
            r"的总和为$32×(1+2+3+4+5+6)=672$。",
            r"集合$M_n=\{a_k|a_k=5-2k,k=1,2,…,n\}=\{3,1,-1,-3,…,5-2n\}$",
            r"其非空子集有$2^{n}-1$个",
            r"单元素集$\{3\}$",
            r"有$2^{n-1}-1$个",
            r"如取$A=\{3,1,-5\}$，则$A'=\{1,-5\}$",
            r"的和为$[3-1+(-5)]+[1-(-5)]=3$",
            r"$3(2^{n-1}-1)+3=3×2^{n-1},n∈N*。$",
        )
        for fragment in expected_fragments:
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, out)
        self.assertEqual(out.count("$") % 2, 0)
        bare = _strip_math(out)
        for token in ("{1,2,3}", "{1}", "{2}", "{3}", "{1,2}", "M_n",
                      "n∈N*", "2^{n-1}", "2ⁿ", "2⁵", "∈"):
            with self.subTest(token=token):
                self.assertNotIn(token, bare)
        self.assertNotIn("2⁵", out)
        self.assertNotIn("2ⁿ", out)

    def test_real_q4_solution_sets_and_powers(self) -> None:
        out = math_wrap.wrap_math_text(Q4_SOLUTION)
        self.assertIn(r"，$\{0\}$表示以0为元素的一个集合", out)
        self.assertIn(r"集合$\{1,2,3\}$与$\{3,2,1\}$的元素完全相同", out)
        self.assertNotIn("{0}", _strip_math(out))
        self.assertNotIn("{1,2,3}", _strip_math(out))

    def test_solution_wrap_is_idempotent(self) -> None:
        once = math_wrap.wrap_math_text(Q22_SOLUTION)
        self.assertEqual(math_wrap.wrap_math_text(once), once)
        document = {"solution": Q22_SOLUTION}
        math_wrap.apply_math_fields(document)
        first = document["solution"]
        math_wrap.apply_math_fields(document)
        self.assertEqual(document["solution"], first)


class MathTermsHelpersTest(unittest.TestCase):
    def test_superscripts_and_sets_single_source(self) -> None:
        self.assertEqual(math_terms.normalize_superscripts("2⁵=32"),
                         "2^{5}=32")
        self.assertEqual(math_terms.normalize_math_content("T={1,2ⁿ}"),
                         r"T=\{1,2^{n}\}")
        self.assertEqual(
            math_terms.normalize_math_content(
                r"\frac{1}{2}+x^{2}+\text{集合{1,2}}"),
            r"\frac{1}{2}+x^{2}+\text{集合{1,2}}")


class OrdinaryTextAndStructureTest(unittest.TestCase):
    def test_ordinary_chinese_numbers_dates_are_untouched(self) -> None:
        samples = (
            "第12题有3类，分别为1,2,3，共12个，日期2025-09-01。",
            "详见附录(第3页)，答案见说明。",
            "(1) 12； (2) 672；",
        )
        for source in samples:
            with self.subTest(source=source):
                self.assertEqual(math_wrap.wrap_math_text(source), source)
                self.assertEqual(math_wrap.wrap_text(source), source)
        # 中文叙述里的英文单词在题面口径（wrap_text）保持原样；解析/答案字段
        # 本来就把西文块当公式清单，沿用既有口径，不在本用例扩大范围。
        self.assertEqual(math_wrap.wrap_text("这个单词是apple，不是fruit."),
                         "这个单词是apple，不是fruit.")

    def test_existing_math_spans_not_double_wrapped(self) -> None:
        for source in (r"$f(x) = x - [x]$", r"$x∈[-2,-1)$",
                       r"$a^{2}=4$", r"$\frac{1}{2}$",
                       r"$\{1,2,3\}$", r"$T=\{1,2,3\}$",
                       r"$\text{集合{1,2}}$", r"$x_{n}$"):
            with self.subTest(source=source):
                out = math_wrap.wrap_text(source)
                self.assertEqual(out, source)
                self.assertEqual(out.count("$"), source.count("$"))
                self.assertEqual(math_wrap.wrap_text(out), out)
        # 已有公式段里的裸集合只转义花括号，不拆成双层 $。
        self.assertEqual(math_wrap.wrap_math_text(r"$T={1,2,3}$"),
                         r"$T=\{1,2,3\}$")
        self.assertEqual(math_wrap.wrap_math_text(r"$A'={1,-5}$"),
                         r"$A'=\{1,-5\}$")
        self.assertEqual(math_wrap.wrap_math_text(r"$x^{2}=4$"), r"$x^{2}=4$")

    def test_cjk_gap_set_relation_script_and_equation_wrap(self) -> None:
        self.assertEqual(math_wrap.wrap_text("已知集合{1,2,3}的非空子集"),
                         r"已知集合$\{1,2,3\}$的非空子集")
        self.assertEqual(math_wrap.wrap_text("由n∈N*可知"),
                         r"由$n∈N*$可知")
        self.assertEqual(math_wrap.wrap_text("非空子集有2^{n-1}个"),
                         r"非空子集有$2^{n-1}$个")
        self.assertEqual(math_wrap.wrap_text("非空子集有2ⁿ-1个"),
                         r"非空子集有$2^{n}-1$个")
        self.assertEqual(math_wrap.wrap_text("其值为2-1=1，故成立"),
                         r"其值为$2-1=1$，故成立")
        self.assertEqual(math_wrap.wrap_text("集合A∩B中"),
                         r"集合$A∩B$中")

    def test_bare_mixed_math_fragments_wrap(self) -> None:
        source = ("集合{1,2}的交替和为2-1=1，元素和"
                  "32×(1+2+3+4+5+6)=672，共有2ⁿ-1个，"
                  "原式$T={1,2,3}$。")
        out = math_wrap.wrap_math_text(source)
        for fragment in (r"集合$\{1,2\}$", r"$2-1=1$",
                         r"$32×(1+2+3+4+5+6)=672$",
                         r"共有$2^{n}-1$个",
                         r"$T=\{1,2,3\}$"):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, out)
        self.assertEqual(math_wrap.wrap_math_text(out), out)
        # 答案栏同样入口。
        self.assertEqual(
            math_wrap.wrap_math_text("3×2^{n-1},n∈N*"),
            "$3×2^{n-1},n∈N*$")
        self.assertEqual(math_wrap.wrap_math_text("(1) 12； (2) 2ⁿ-1"),
                         "(1) 12； (2) $2^{n}-1$")


class MountPathTest(unittest.TestCase):
    def test_apply_document_wraps_stem_options_solution_answer(self) -> None:
        document = {
            "stem": "已知集合{1,2,3}，其非空子集有2ⁿ-1个。",
            "options": [
                {"key": "A", "content": "{1,2}"},
                {"key": "B", "content": "{3}"},
            ],
            "answer": {"kind": "text", "content": "(3) 3×2^{n-1},n∈N*",
                       "final": "(3) 3×2^{n-1},n∈N*"},
            "solution": Q22_SOLUTION,
        }
        math_wrap.apply_document(document)
        self.assertEqual(document["stem"],
                         r"已知集合$\{1,2,3\}$，其非空子集有$2^{n}-1$个。")
        self.assertEqual(document["options"][0]["content"], r"$\{1,2\}$")
        self.assertEqual(document["options"][1]["content"], r"$\{3\}$")
        self.assertIn(r"$T=\{1,2,3,4,5,6\}$", document["solution"])
        self.assertIn(r"$M_n=\{a_k|a_k=5-2k,k=1,2,…,n\}=",
                      document["solution"])
        self.assertIn(r"$2^{5}=32$", document["solution"])
        self.assertIn(r"$\{1\},\{2\},\{3\},\{1,2\}", document["solution"])
        self.assertEqual(document["answer"]["content"],
                         "(3) $3×2^{n-1},n∈N*$")
        self.assertEqual(document["answer"]["final"],
                         "(3) $3×2^{n-1},n∈N*$")
        once = json.loads(json.dumps(document, ensure_ascii=False))
        math_wrap.apply_document(document)
        self.assertEqual(document, once)

    def test_apply_math_fields_shared_read_and_write_path(self) -> None:
        document = {
            "stem": "题干{1,2,3}保持原样（由 apply_document 处理）",
            "solution": Q22_SOLUTION,
            "answer": {"kind": "text", "content": "(3) 3×2^{n-1},n∈N*",
                       "final": "(3) 3×2^{n-1},n∈N*"},
        }
        math_wrap.apply_math_fields(document)
        self.assertEqual(document["stem"], "题干{1,2,3}保持原样（由 apply_document 处理）")
        self.assertEqual(document["solution"],
                         math_wrap.wrap_math_text(Q22_SOLUTION))
        self.assertEqual(document["answer"]["content"],
                         "(3) $3×2^{n-1},n∈N*$")
        self.assertNotIn("{1,2,3}", _strip_math(document["solution"]))

    def test_whole_paper_document_wraps_solution(self) -> None:
        warnings: list[str] = []
        document = text._document(
            Q22_STEM, [], Q22_ANSWER, 0, solution=Q22_SOLUTION,
            question_no="22", warnings=warnings)
        solution = document["solution"]
        self.assertIn(r"集合$\{1,2,3\}$", solution)
        self.assertIn(r"$T=\{1,2,3,4,5,6\}$", solution)
        self.assertIn(r"$2^{n}-1$", solution)
        self.assertIn(r"$A=\{3,1,-5\}$", solution)
        self.assertNotIn("{1,2,3}", _strip_math(solution))
        self.assertIn(r"$3×2^{n-1},n∈N*。$", document["answer"]["content"])

    def test_answer_page_backfill_entry_wraps_solution(self) -> None:
        document = {
            "type": "solution",
            "stem": Q22_STEM,
            "source": {"question_no": "22"},
        }
        entry = solutions.AnswerEntry(
            no=22, kind="solution", answer=Q22_ANSWER,
            solution=Q22_SOLUTION)
        warnings: list[str] = []
        answer_apply.apply_entry(document, entry, warnings)
        solution = document["solution"]
        self.assertIn(r"集合$\{1,2,3\}$", solution)
        self.assertIn(r"$M_n=\{a_k|a_k=5-2k,k=1,2,…,n\}=", solution)
        self.assertIn(r"$2^{5}=32$", solution)
        self.assertNotIn("{1,2,3}", _strip_math(solution))
        self.assertNotIn("2ⁿ", solution)
        self.assertIn(r"$3×2^{n-1},n∈N*。$", document["answer"]["content"])

    def test_answer_join_wraps_text_answer_and_solution(self) -> None:
        document = {
            "type": "solution",
            "stem": Q22_STEM,
            "source": {"question_no": "22"},
        }
        item = {"question": document}
        plan = {"writes": [{
            "no": 22, "kind": "text", "answer": Q22_ANSWER,
            "solution": Q22_SOLUTION,
        }]}
        answer_join.apply([item], plan)
        solution = document["solution"]
        self.assertIn(r"集合$\{1,2,3\}$", solution)
        self.assertIn(r"$T=\{1,2,3,4,5,6\}$", solution)
        self.assertIn(r"$2^{n}-1$", solution)
        self.assertNotIn("{1,2,3}", _strip_math(solution))
        self.assertEqual(document["answer"]["content"], Q22_ANSWER)
        self.assertEqual(document["answer"]["final"], Q22_ANSWER)
        self.assertEqual(math_wrap.wrap_math_text(solution), solution)

    def test_pending_row_to_item_read_path_wraps_solution(self) -> None:
        raw_document = {
            "type": "solution",
            "stem": Q22_STEM,
            "answer": {"kind": "text", "content": Q22_ANSWER,
                       "final": Q22_ANSWER},
            "solution": Q22_SOLUTION,
        }
        row = {
            "id": "p_b004q22",
            "batch_id": "b004",
            "created_at": "2026-12-14T00:00:00",
            "updated_at": "2026-12-14T00:00:00",
            "origin": "recognize",
            "page_no": 1,
            "doc_json": json.dumps(raw_document, ensure_ascii=False),
            "assets_json": "",
        }
        item = batches.row_to_item(row)
        solution = item["question"]["solution"]
        self.assertIn(r"集合$\{1,2,3\}$", solution)
        self.assertIn(r"$T=\{1,2,3,4,5,6\}$", solution)
        self.assertNotIn("{1,2,3}", _strip_math(solution))
        self.assertNotIn("2ⁿ", solution)


if __name__ == "__main__":
    unittest.main(verbosity=2)
