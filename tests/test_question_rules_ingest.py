"""新解析/保存入口自动应用三类规则的回归（只写临时数据目录）。

覆盖：
- ``pending.service.save_draft`` 统一入口：题头分值、罗马小问、单选项图改判在落池时生效；
- ``ingest.intake.text._document`` 文本切题入口：题干分值/罗马题头同步规范化；
- ``ingest.recognize.shared.document_from_ai`` AI 输出收口：选项图改判成题干图。

运行：``../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_question_rules_ingest``
"""

from __future__ import annotations

import importlib
import json
import sqlite3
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

from jzo_plugin_sdk.config import settings  # noqa: E402

pending_service = importlib.import_module("jzo_editor_backend.pending.service")
intake_text = importlib.import_module("jzo_editor_backend.ingest.intake.text")
recognize_shared = importlib.import_module(
    "jzo_editor_backend.ingest.recognize.shared")


class RulesIngestEntryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzo-rules-ingest-")
        self.tmp = Path(self._tmp.name)
        self._prev_workspace = settings._workspace
        self._prev_root = settings._root
        settings.bind(self.tmp, None)

    def tearDown(self) -> None:
        settings._workspace = self._prev_workspace
        settings._root = self._prev_root
        self._tmp.cleanup()

    def test_01_save_draft_applies_three_rules(self) -> None:
        document = {
            "type": "single_choice",
            "stem_key": "s_rules00000000001",
            "prompt": "",
            "stem": "（本小题满分 12 分）(I) 如图求值\\paren",
            "difficulty": "L3",
            "options": [
                {"key": "A", "content": "1"},
                {"key": "B", "content": "2"},
                {"key": "C", "content": "3"},
                {"key": "D", "content": "4", "image_ids": ["img_opt_4_d_0"]},
            ],
            "answer": {"kind": "choice", "choice_keys": ["A"], "final": "A"},
            "solution": "（Ⅰ）由（Ⅰ）可知",
            "images": [{
                "id": "img_opt_4_d_0", "role": "option", "option_key": "D",
                "uri": "asset://img_opt_4_d_0",
            }],
        }
        saved = pending_service.save_draft(
            [document], source_name="规则入口样卷.pdf")
        con = sqlite3.connect(str(self.tmp / "pending.db"))
        try:
            row = con.execute(
                "SELECT doc_json FROM pending_questions WHERE batch_id = ?",
                (saved["batch_id"],)).fetchone()
        finally:
            con.close()
        stored = json.loads(row[0])
        self.assertEqual(
            stored["stem"],
            "$(\\mathrm{I})$ 如图求值\\paren\n\n![](asset://img_opt_4_d_0)")
        self.assertEqual(stored["solution"], "$(\\mathrm{I})$由（Ⅰ）可知")
        self.assertEqual(stored["images"][0]["role"], "stem")
        self.assertNotIn("option_key", stored["images"][0])
        self.assertNotIn("image_ids", stored["options"][3])

    def test_02_intake_document_entry_normalizes(self) -> None:
        document = intake_text._document(
            "（17分）(i) 求 $x$ 的值", [], "", 0, section="solution")
        self.assertEqual(document["stem"], "$(i)$ 求 $x$ 的值")

    def test_03_document_from_ai_reclassifies_option_figure(self) -> None:
        base = {
            "source": {"question_no": "4"},
            "images": [{
                "id": "img_opt_4_d_0", "role": "option", "option_key": "D",
                "uri": "/static/uploads/img_opt.png",
            }],
        }
        question = {
            "type": "single_choice",
            "stem": "如图，求纪念碑高度",
            "options": [
                {"key": "A", "content": "1"}, {"key": "B", "content": "2"},
                {"key": "C", "content": "3"},
                {"key": "D", "content": "4", "image_ids": ["img_opt_4_d_0"]},
            ],
            "answer": "A",
        }
        document = recognize_shared.document_from_ai(question, base)
        self.assertEqual(document["images"][0]["role"], "stem")
        self.assertNotIn("option_key", document["images"][0])
        self.assertNotIn("image_ids", document["options"][3])
        self.assertTrue(document["stem"].endswith(
            "![](/static/uploads/img_opt.png)"))


if __name__ == "__main__":
    unittest.main()
