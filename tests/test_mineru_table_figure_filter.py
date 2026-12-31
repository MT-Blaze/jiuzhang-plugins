"""MinerU 版面块类型保留：表格块不得进题图池（2026-12-30）。

背景：MinerU 的 content_list / middle.json 把「参考答案」表格块也裁成
``images/xxx.jpg`` 并带 ``img_path``；旧 ``_collect_layout`` 只留 path/page/bbox，
丢掉了块类型 ``type=table``，下游 ``is_figure_block`` 的表格过滤形同虚设，
整卷后处理的 failsafe 把参考答案表图挂到了同页的无图题（如 B-434 第 3 题）。

钉住四件事：
1. ``_collect_layout`` 保留块类型（content_list 与 middle.json 两种形状）；
2. ``mineru_figures.sorted_records`` / ``figure_slots`` / ``substitute_placeholders``
   不把表格块编号成「图N」；
3. ``_assign_images`` 的 failsafe 不给同页题目挂表格图；
4. 真正的图片块（type=image）的 failsafe 行为保持不变。

只拿临时数据目录，不读不写生产库，不联网。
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
if str(OPERATOR_ROOT) not in sys.path:
    sys.path.append(str(OPERATOR_ROOT))
if "jzo_editor_backend" not in sys.modules:
    _pkg = types.ModuleType("jzo_editor_backend")
    _pkg.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = _pkg

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-table-filter-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.recognize import (  # noqa: E402
    mineru_download, mineru_figures)
from jzo_editor_backend.ingest.reference import parsing_pipeline  # noqa: E402

TABLE_PATH = "images/8c0d-table.jpg"
FIGURE_PATH = "images/9e1f-figure.jpg"


def _content_list() -> list[dict]:
    return [
        {"type": "text", "text": "3．函数的定义域为（ ）", "page_idx": 0,
         "bbox": [0.1, 0.1, 0.9, 0.2]},
        {"type": "image", "img_path": FIGURE_PATH, "page_idx": 0,
         "bbox": [0.1, 0.3, 0.4, 0.5]},
        {"type": "table", "img_path": TABLE_PATH, "page_idx": 4,
         "table_body": "<table><tr><td>题号</td><td>1</td></tr></table>",
         "bbox": [0.084, 0.073, 0.914, 0.152]},
    ]


def _middle_json() -> dict:
    return {"pdf_info": [
        {"page_idx": 0, "para_blocks": [
            {"type": "image", "bbox": [100, 300, 400, 500], "blocks": [
                {"type": "image_body", "lines": [
                    {"spans": [{"type": "image", "image_path": FIGURE_PATH}]}
                ]}
            ]},
            {"type": "table", "bbox": [84, 73, 914, 152], "blocks": [
                {"type": "table_body", "lines": [
                    {"spans": [{"type": "table", "image_path": TABLE_PATH}]}
                ]}
            ]},
        ]},
    ]}


class CollectLayoutTypeTest(unittest.TestCase):
    def test_content_list_keeps_block_type(self) -> None:
        records = mineru_download._collect_layout(_content_list())
        by_path = {row["path"]: row for row in records}
        self.assertEqual(by_path[TABLE_PATH]["type"], "table")
        self.assertEqual(by_path[FIGURE_PATH]["type"], "image")

    def test_middle_json_child_nodes_inherit_block_type(self) -> None:
        records = mineru_download._collect_layout(_middle_json())
        by_path = {row["path"]: row for row in records}
        self.assertEqual(by_path[TABLE_PATH]["type"], "table")
        self.assertEqual(by_path[FIGURE_PATH]["type"], "image")

    def test_untyped_legacy_record_still_counts_as_figure(self) -> None:
        records = [{"path": FIGURE_PATH, "page_idx": 0,
                    "bbox": [0.1, 0.2, 0.3, 0.4]}]
        self.assertEqual(
            [row["path"] for row in mineru_figures.sorted_records(records)],
            [FIGURE_PATH])


class FigureSlotsTest(unittest.TestCase):
    def test_table_block_is_not_numbered_as_figure_slot(self) -> None:
        layout = mineru_download._collect_layout(_content_list())
        slots = mineru_figures.figure_slots(layout)
        self.assertEqual([slot["path"] for slot in slots], [FIGURE_PATH])
        self.assertEqual(slots[0]["slot"], "图1")

    def test_placeholder_never_resolves_to_table_image(self) -> None:
        layout = mineru_download._collect_layout(_content_list())
        stats: dict = {}
        out = mineru_figures.substitute_placeholders(
            "见 [插图待补: 图1] 与 [插图待补: 图2]", layout, stats)
        self.assertIn("![](%s)" % FIGURE_PATH, out)
        self.assertIn("[插图待补: 图2]", out)
        self.assertEqual(stats.get("placeholders_resolved"), 1)
        self.assertEqual(stats.get("placeholders_unmatched"), 1)


class AssignImagesFailsafeTest(unittest.TestCase):
    def _assign(self, layout: list[dict]) -> dict:
        question = {
            "paper_question_no": "3",
            "question_type": "single_choice",
            "content": "函数 $f(x)$ 的定义域为（ ）\nA．甲\nB．乙\nC．丙\nD．丁",
            "answer_markdown": "【详解】解不等式得定义域，所以函数的定义域为区间",
            "referenced_images": [],
        }
        page_texts = [""] * 5
        page_texts[4] = "【详解】解不等式得定义域，所以函数的定义域为区间"
        parsing_pipeline._assign_images(
            [question], known_paths=[TABLE_PATH, FIGURE_PATH],
            layout_paths=[], layout=layout, page_texts=page_texts)
        return question

    def test_table_block_is_not_assigned_to_question_on_same_page(self) -> None:
        layout = mineru_download._collect_layout(_content_list())
        question = self._assign(layout)
        self.assertEqual(question.get("image_paths"), [])
        self.assertNotIn(TABLE_PATH, question.get("content") or "")
        self.assertNotIn("failsafe", question.get("_image_review") or [])

    def test_real_image_block_on_same_page_still_failsafe_assigned(self) -> None:
        layout = [{"path": FIGURE_PATH, "page_idx": 4,
                   "bbox": [0.1, 0.3, 0.4, 0.5], "type": "image"}]
        question = self._assign(layout)
        self.assertEqual(question.get("image_paths"), [FIGURE_PATH])
        self.assertIn(FIGURE_PATH, question.get("content") or "")
        self.assertIn("failsafe", question.get("_image_review") or [])


if __name__ == "__main__":
    unittest.main()
