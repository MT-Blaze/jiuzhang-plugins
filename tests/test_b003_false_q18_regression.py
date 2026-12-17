"""B-003 第 18 题假题号与占位题保护回归（2026-12-14）。

真实数据：东北师大附中 2024-2025 学年高一上学期阶段性考试 15 页原卷。
测试夹具 ``tests/fixtures/b003_pdf_lines.json`` 与 ``b003_whole_markdown.txt``
为生产库/原卷 PDF 文本层只读抽取的冻结副本，本用例只读夹具与临时数据目录，
不联网、不写生产库。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EDITOR_BACKEND = REPO_ROOT / "src" / "org.jiuzhang.editor" / "backend"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
for _path in (OPERATOR_ROOT,):
    if str(_path) not in sys.path:
        sys.path.append(str(_path))
if "jzo_editor_backend" not in sys.modules:
    _pkg = types.ModuleType("jzo_editor_backend")
    _pkg.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = _pkg

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-b003-q18-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest import answer_join  # noqa: E402
from jzo_editor_backend.ingest import quality  # noqa: E402
from jzo_editor_backend.ingest.intake import ownership  # noqa: E402
from jzo_editor_backend.ingest.intake import solutions  # noqa: E402
from jzo_editor_backend.ingest.recognize import guards  # noqa: E402
from jzo_editor_backend.ingest.recognize import local  # noqa: E402
from jzo_editor_backend.ingest.recognize import mineru_whole  # noqa: E402
from jzo_editor_backend.ingest.recognize.whole_anchor import (  # noqa: E402
    document_of_with_images,
)
from jzo_editor_backend.ingest.render import furniture  # noqa: E402
from jzo_editor_backend.ingest.render import regions  # noqa: E402


def _fixture_pages() -> list[dict]:
    data = json.loads((FIXTURES / "b003_pdf_lines.json").read_text(
        encoding="utf-8"))
    return data["pages"]


def _whole_markdown() -> str:
    return (FIXTURES / "b003_whole_markdown.txt").read_text(encoding="utf-8")


def _page_regions(pages: list[dict]) -> tuple[list[dict], dict[int, list[dict]]]:
    """按 pdf_jobs 同一顺序：先整卷剔页眉页脚，再逐页切题块。"""
    kept = furniture.filter_pages(pages)
    entries: list[dict] = []
    for index, info in enumerate(pages):
        width, height = float(info["width"]), float(info["height"])
        pixel_width = max(1, int(round(width * 200 / 72.0)))
        pixel_height = max(1, int(round(height * 200 / 72.0)))
        found = regions._question_regions(
            kept[index], width, height, pixel_width, pixel_height,
            first_page=index == 0)
        entries.append({"page": int(info["page"]), "width": pixel_width,
                        "height": pixel_height, "regions": found})
    lines_by_page = {int(info["page"]): kept[index]
                     for index, info in enumerate(pages)}
    return entries, lines_by_page


class RealPageElevenTest(unittest.TestCase):
    def test_real_page_eleven_line_has_no_question_18(self) -> None:
        pages = _fixture_pages()
        page11 = next(info for info in pages if int(info["page"]) == 11)
        kept = furniture.filter_pages(pages)
        lines = kept[10]
        joined = next(line["text"] for line in lines
                      if "故答案为" in line["text"]
                      and "14. 若不等式" in line["text"])
        self.assertIn("故答案为：18.", joined)
        spans = regions._head_spans(joined)
        self.assertEqual([span[4] for span in spans], [14])
        self.assertNotIn(18, [span[4] for span in spans])
        found = regions._question_regions(
            lines, float(page11["width"]), float(page11["height"]),
            int(round(float(page11["width"]) * 200 / 72.0)),
            int(round(float(page11["height"]) * 200 / 72.0)))
        numbers = [int(region["no"]) for region in found]
        self.assertNotIn(18, numbers)
        self.assertEqual(numbers, [14, 15])

    def test_chain_guards_reject_fake_region_18_on_page_eleven(self) -> None:
        pages = _fixture_pages()
        kept = furniture.filter_pages(pages)
        entries = [{"page": 11, "width": 1000, "height": 1400,
                    "regions": [{"no": 18, "label": "18.",
                                 "text": "18. 故答案为：18."}]}]
        notes = guards.apply_chain_guards(
            entries, {11: kept[10]}, stats={})
        self.assertEqual(entries[0]["regions"], [])
        self.assertTrue(notes == [] or isinstance(notes, list))


class FullPaperSplitTest(unittest.TestCase):
    def test_fifteen_page_paper_splits_to_17_questions_without_18(self) -> None:
        pages = _fixture_pages()
        self.assertEqual(len(pages), 15)
        entries, lines_by_page = _page_regions(pages)
        self.assertNotIn(
            18, [int(r["no"]) for e in entries for r in e["regions"]])
        stats: dict = {}
        guards.apply_chain_guards(entries, lines_by_page, stats=stats)
        alive = [region for entry in entries for region in entry["regions"]]
        numbers = sorted(int(region["no"]) for region in alive)
        self.assertEqual(numbers, list(range(1, 18)))
        self.assertEqual(stats.get("blocks"), 17)
        self.assertNotIn(18, numbers)
        # 17 块经整卷 Markdown 回填后全是真题干，没有残留占位壳。
        parsed, _tail = mineru_whole.split_with_tail_kinds(_whole_markdown())
        self.assertEqual([number for number, _text, _kind in parsed],
                         list(range(1, 18)))
        for number, block, kind in parsed:
            document, _option_refs, _stem_refs = document_of_with_images(
                block, number, kind, include_stem=True)
            self.assertFalse(quality.is_placeholder(document),
                             "第 %d 题不应是占位题" % number)
        self.assertTrue(quality.is_placeholder(
            local.build_document(11, "18", "a18", "卷")))


class WholeMarkdownTest(unittest.TestCase):
    def test_whole_markdown_17_blocks_and_q17_has_no_cover_header(self) -> None:
        parsed, _tail = mineru_whole.split_with_tail_kinds(_whole_markdown())
        numbers = [number for number, _text, _kind in parsed]
        self.assertEqual(numbers, list(range(1, 18)))
        self.assertNotIn(18, numbers)
        q17 = next(text for number, text, _kind in parsed if number == 17)
        self.assertIn("最小值", q17)
        for marker in ("2024-2025", "东北师大附中", "上学期阶段性考试",
                       "考试时长", "试卷总分"):
            self.assertNotIn(marker, q17)
        q16 = next(text for number, text, _kind in parsed if number == 16)
        self.assertIn("求", q16)
        self.assertNotIn("2024-2025", q16)


class PlaceholderProtectionTest(unittest.TestCase):
    def test_placeholder_q18_answer_record_is_dropped_with_warning(self) -> None:
        placeholder = local.build_document(11, "18", "asset-q18", "东北师大附中")
        item = {"id": "p18", "page_no": 11, "origin": "test", "assets": [],
                "question": placeholder}
        record = {"no": 18, "answer": "14",
                  "solution": "14. 若不等式 $x^2+x-a>ax+2$ 恒成立。"}
        warnings: list[str] = []
        plan = answer_join.plan([item], [record], warnings)
        self.assertEqual(plan["writes"], [])
        self.assertEqual([entry["no"] for entry in plan["dropped"]], [18])
        self.assertTrue(any("占位题" in note and "未自动硬匹配" in note
                            for note in warnings), warnings)
        answer_join.apply([item], plan, warnings)
        self.assertNotIn("answer", placeholder)
        self.assertNotIn("solution", placeholder)
        # 直接把写计划塞给占位题号也不落：占位题不硬匹配。
        direct: list[str] = []
        answer_join.apply(
            [item], {"writes": [{"no": 18, "kind": "text", "answer": "14"}]},
            direct)
        self.assertNotIn("answer", placeholder)
        self.assertTrue(any("占位题" in note for note in direct), direct)

    def test_meta_placeholder_target_is_not_filled(self) -> None:
        document = {"type": "fill_blank", "stem": "占位壳",
                    "source": {"question_no": "18"},
                    "meta": {"placeholder": True}}
        item = {"id": "p18", "question": document}
        warnings: list[str] = []
        plan = answer_join.plan([item], [{"no": 18, "answer": "14"}], warnings)
        self.assertEqual(plan["writes"], [])
        self.assertEqual([entry["no"] for entry in plan["dropped"]], [18])
        self.assertTrue(any("占位题" in note for note in warnings), warnings)
        self.assertNotIn("answer", document)


class OwnershipTighteningTest(unittest.TestCase):
    def test_line_leading_other_question_head_is_merged_block(self) -> None:
        problem = ownership.merged_problem(
            "14. 若不等式 $x^2+x-a>ax+2$ 对任意 a 恒成立。", 18)
        self.assertIn("第 14 题题头", problem)
        self.assertIn("合并块", problem)

    def test_display_math_line_starting_with_number_is_not_question_head(self) -> None:
        r"""B-009 Q22：$$ 块里换行后的 `3 \left(...` 是公式续行，不是第 3 题题头。"""
        solution = (
            "这样的配对共有 $2^{n - 1} - 1$ 组，因此总和为\n$$\n"
            "3 \\left(2 ^ {n - 1} - 1\\right) + 3 = 3 \\times 2 ^ {n - 1}, n \\in \\mathrm{N} ^ {*}\n$$")
        self.assertEqual(ownership.merged_problem(solution, 22, strict=True), "")
        self.assertEqual(ownership.merged_problem(solution, 22), "")
        # $$ 块外的真别题题头仍然拒收。
        merged = solution + "\n3 已知函数 $f(x)$。"
        self.assertIn("第 3 题题头", ownership.merged_problem(merged, 22, strict=True))

    def test_legitimate_solution_steps_still_allowed(self) -> None:
        steps = ("1. 当 $x>0$ 时，原式成立。\n"
                 "2. 当 $x<0$ 时，同理可证。\n")
        self.assertEqual(ownership.merged_problem(steps, 19), "")
        self.assertIn("第 1 题题头",
                      ownership.merged_problem(steps, 19, strict=True))

    def test_answer_join_rejects_merged_foreign_head_on_q18(self) -> None:
        document = {"type": "fill_blank", "stem": "题干",
                    "source": {"question_no": "18"}}
        item = {"id": "p18", "question": document}
        record = {"no": 18, "answer": "",
                  "solution": "14. 若不等式 $x^2+x-a>ax+2$ 恒成立。"}
        warnings: list[str] = []
        plan = answer_join.plan([item], [record], warnings)
        self.assertEqual(plan["writes"], [])
        self.assertTrue(any("第 14 题题头" in str(entry.get("reason"))
                            for entry in plan["rejected"]), plan["rejected"])
        self.assertTrue(any("合并块" in note for note in warnings), warnings)

    def test_solution_block_number_beyond_paper_max_is_not_started(self) -> None:
        entries = solutions.parse("17．【答案】A\n19．【答案】B\n",
                                  detailed=True, max_no=17)
        self.assertIn(17, entries)
        self.assertEqual(entries[17].answer, "A")
        self.assertNotIn(19, entries)


if __name__ == "__main__":
    unittest.main(verbosity=2)
