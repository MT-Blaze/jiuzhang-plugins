"""整卷识别完成日志：坏题必须点名到题号，没题号退回切块序号。

只测记账与文案，不读生产库、不联网、不调模型。
"""

from __future__ import annotations

import importlib
import sys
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

route_mod = importlib.import_module("jzo_editor_backend.ingest.route")

NAME = "【数学】大庆实验中学2024-2025学年高一上学期期中考试试卷（含答案解析）.pdf"


def _item(question_no="", stem="题干"):
    question = {"stem": stem, "source": {"question_no": question_no}}
    return {"question": question}


def _route(items, bad_indexes, total=22, reasons=None):
    report = {
        "total": total,
        "bad": len(bad_indexes),
        "rate": (len(bad_indexes) / total) if total else 0.0,
        "bad_indexes": bad_indexes,
        "reasons": reasons or {},
    }
    return {"stats": route_mod._stats_payload(report, items)}


def _last(ledger):
    return ledger["progress"][-1]


class BadQuestionLabelTest(unittest.TestCase):
    def test_numbers_are_sorted_ascending_and_listed(self):
        items = [_item(str(number)) for number in range(1, 23)]
        ledger = route_mod.new_ledger()
        route_mod.ledger_stats(ledger, NAME, _route(items, [3, 0]))
        entry = _last(ledger)
        self.assertEqual(entry["level"], "warn")
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 22 题，坏题 2 道（第 1、4 题）" % NAME)

    def test_missing_question_no_falls_back_to_block(self):
        items = [_item("1"), _item("2"), _item("")]
        ledger = route_mod.new_ledger()
        route_mod.ledger_stats(ledger, NAME, _route(items, [2], total=3))
        entry = _last(ledger)
        self.assertEqual(entry["level"], "warn")
        self.assertEqual(
            entry["text"], "%s 识别完成：共 3 题，坏题 1 道（第 3 块）" % NAME)

    def test_mixed_numbers_and_blocks_put_numbers_first(self):
        items = [_item("4"), _item(""), _item("17")]
        ledger = route_mod.new_ledger()
        route_mod.ledger_stats(ledger, NAME, _route(items, [2, 1, 0], total=3))
        entry = _last(ledger)
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 3 题，坏题 3 道（第 4、17 题，第 2 块）" % NAME)

    def test_reasons_are_attached_per_question(self):
        items = [_item(str(number)) for number in range(1, 23)]
        ledger = route_mod.new_ledger()
        route_mod.ledger_stats(
            ledger, NAME,
            _route(items, [3, 0], reasons={0: ["空题干"],
                                           3: ["连续空选项"]}))
        entry = _last(ledger)
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 22 题，坏题 2 道"
            "（第 1 题：空题干；第 4 题：连续空选项）" % NAME)

    def test_multiple_reasons_join_and_missing_reason_stays_plain(self):
        items = [_item("1"), _item("4")]
        ledger = route_mod.new_ledger()
        route_mod.ledger_stats(
            ledger, NAME,
            _route(items, [1, 0], total=2,
                   reasons={0: ["空题干", "公式图未补"]}))
        entry = _last(ledger)
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 2 题，坏题 2 道"
            "（第 1 题：空题干、公式图未补；第 4 题）" % NAME)

    def test_block_reason_uses_block_label(self):
        items = [_item("1"), _item("2"), _item("")]
        ledger = route_mod.new_ledger()
        route_mod.ledger_stats(
            ledger, NAME,
            _route(items, [2], total=3, reasons={2: ["长文无符号"]}))
        entry = _last(ledger)
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 3 题，坏题 1 道（第 3 块：长文无符号）" % NAME)

    def test_stats_payload_carries_structured_reasons(self):
        items = [_item("1"), _item("4")]
        stats = _route(items, [0, 1], total=2,
                       reasons={0: ["空题干"], 1: ["连续空选项"]})["stats"]
        self.assertEqual(stats["bad_refs"], [
            {"question_no": "1", "block": 1, "reasons": ["空题干"]},
            {"question_no": "4", "block": 2, "reasons": ["连续空选项"]},
        ])

    def test_no_bad_question_has_no_parentheses(self):
        items = [_item("1"), _item("2")]
        ledger = route_mod.new_ledger()
        route_mod.ledger_stats(ledger, NAME, _route(items, [], total=2))
        entry = _last(ledger)
        self.assertEqual(entry["level"], "ok")
        self.assertEqual(
            entry["text"], "%s 识别完成：共 2 题，坏题 0 道" % NAME)

    def test_old_stats_without_refs_still_logs_plain_line(self):
        ledger = route_mod.new_ledger()
        route = {"stats": {"total": 22, "bad": 2, "rate": 9.1}}
        route_mod.ledger_stats(ledger, NAME, route)
        entry = _last(ledger)
        self.assertEqual(entry["level"], "warn")
        self.assertEqual(
            entry["text"], "%s 识别完成：共 22 题，坏题 2 道" % NAME)


if __name__ == "__main__":
    unittest.main()
