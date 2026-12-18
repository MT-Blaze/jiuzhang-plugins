"""批次待审题排序回归：按原卷题号排序，而不是按本地切题/落池的 seq 排序。

钉住 2026-12-18 用户问题：B-045 自动切题先落 Q2..Q20（seq 1..19），缺的 Q1
由整卷填充后补落（seq 20），界面按 seq 排出来就是 Q20 后面跟着 Q1。现在
``list_batch_questions`` 以 ``source.question_no`` 的数字升序为准；没有数字
题号的题保持录入次序稳排在后面。

只读写临时数据目录，不碰生产库。
"""

from __future__ import annotations

import importlib
import sys
import tempfile
import types
import unittest
import uuid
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

from jzo_plugin_sdk.config import settings  # noqa: E402

pending_service = importlib.import_module("jzo_editor_backend.pending.service")
batches = importlib.import_module("jzo_editor_backend.pending.batch.batches")


def _doc(stem: str, question_no: str | None = None) -> dict:
    """一道合契约的选择题；question_no 为 None 时不写 source（模拟无题号）。"""
    document = {
        "type": "single_choice",
        "stem_key": "s_" + uuid.uuid4().hex,
        "prompt": "",
        "stem": stem,
        "difficulty": "L3",
        "options": [
            {"key": "A", "content": "$1$"},
            {"key": "B", "content": "$2$"},
            {"key": "C", "content": "$3$"},
            {"key": "D", "content": "$4$"},
        ],
        "answer": {"kind": "choice", "choice_keys": ["A"], "final": "A"},
        "solution": "由 $x^2-5x+6=0$ 得 $x=2$ 或 $x=3$，共两个零点。",
    }
    if question_no is not None:
        document["source"] = {"question_no": question_no}
    return document


class BatchQuestionOrderTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzo-batch-order-")
        self._prev_workspace = settings._workspace
        self._prev_root = settings._root
        settings.bind(Path(self._tmp.name), None)

    def tearDown(self) -> None:
        settings._workspace = self._prev_workspace
        settings._root = self._prev_root
        self._tmp.cleanup()

    def _stems(self, batch_id: str) -> list[str]:
        rows = batches.list_batch_questions(batch_id)["items"]
        return [str((row.get("question") or {}).get("stem") or "") for row in rows]

    def test_sorts_by_question_no_number_not_local_seq(self) -> None:
        # 落池顺序 = 本地切题 seq：Q2..Q20 之后才补落 Q1；另有 10 与 2 验数字序。
        documents = [
            _doc("Q2", "2"),
            _doc("Q10", "10"),
            _doc("Q3", "3"),
            _doc("Q1", "1"),
            _doc("Q20", "20"),
        ]
        saved = pending_service.save_draft(documents, source_name="样卷.pdf")
        self.assertEqual(
            self._stems(saved["batch_id"]),
            ["$Q1$", "$Q2$", "$Q3$", "$Q10$", "$Q20$"],
            "按原卷题号数字升序排，补落的 Q1 必须回到最前",
        )

    def test_number_with_prefix_and_duplicates_keep_seq_tiebreak(self) -> None:
        documents = [
            _doc("第2题-甲", "2"),
            _doc("第2题-乙", "2-2"),
            _doc("第1题", "第1题"),
        ]
        saved = pending_service.save_draft(documents, source_name="样卷.pdf")
        self.assertEqual(
            self._stems(saved["batch_id"]),
            ["第1题", "第2题-甲", "第2题-乙"],
            "带前缀的题号也取第一段数字；同号保留录入先后",
        )

    def test_unnumbered_items_stay_after_numbered_in_seq_order(self) -> None:
        documents = [
            _doc("无号甲", None),
            _doc("Q2", "2"),
            _doc("无号乙", ""),
            _doc("Q1", "1"),
        ]
        saved = pending_service.save_draft(documents, source_name="样卷.pdf")
        self.assertEqual(
            self._stems(saved["batch_id"]),
            ["$Q1$", "$Q2$", "无号甲", "无号乙"],
            "没有数字题号的题排在有题号的题之后，彼此按录入次序稳排",
        )


if __name__ == "__main__":
    unittest.main()
