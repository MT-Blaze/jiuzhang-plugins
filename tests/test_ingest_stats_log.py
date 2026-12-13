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


class CompletionTimingTest(unittest.TestCase):
    """收尾行补总耗时与整卷 AI token：结构化字段与一行文案同源。"""

    def _tokens(self, **overrides):
        values = {
            "calls": 2, "prompt_tokens": 22340, "completion_tokens": 7904,
            "total_tokens": 30244, "cache_hit_tokens": 20000,
            "cache_miss_tokens": 2340, "usage_unknown_calls": 0,
            "cache_unknown_calls": 0,
        }
        values.update(overrides)
        return values

    def test_elapsed_and_tokens_are_appended_after_bad_reasons(self):
        items = [_item("1")]
        ledger = route_mod.new_ledger()
        route = _route(items, [0], total=1, reasons={0: ["掉变量句式"]})
        route_mod.ledger_stats(
            ledger, NAME, route, elapsed_seconds=100,
            ai_usage=self._tokens())
        entry = _last(ledger)
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 1 题，坏题 1 道（第 1 题：掉变量句式）"
            "；总耗时 1 分 40 秒；AI token 30244（入 22340 / 出 7904）" % NAME)
        stats = route["stats"]
        self.assertEqual(stats["elapsed_seconds"], 100)
        self.assertEqual(stats["elapsed_text"], "1 分 40 秒")
        self.assertEqual(stats["ai_usage"]["total_tokens"], 30244)
        self.assertEqual(stats["ai_usage"]["prompt_tokens"], 22340)
        self.assertEqual(stats["ai_usage"]["completion_tokens"], 7904)
        # 输入总数包含缓存命中；缓存口径单独留在结构化字段里。
        self.assertEqual(stats["ai_usage"]["cache_hit_tokens"], 20000)
        self.assertEqual(stats["ai_usage"]["cache_miss_tokens"], 2340)

    def test_no_ai_calls_omits_token_segment_but_keeps_elapsed(self):
        items = [_item("1"), _item("4")]
        ledger = route_mod.new_ledger()
        route = _route(items, [0], total=2)
        route_mod.ledger_stats(
            ledger, NAME, route, elapsed_seconds=33,
            ai_usage=self._tokens(calls=0, prompt_tokens=0, completion_tokens=0,
                                  total_tokens=0, cache_hit_tokens=None,
                                  cache_miss_tokens=None))
        entry = _last(ledger)
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 2 题，坏题 1 道（第 1 题）；总耗时 33 秒" % NAME)
        self.assertEqual(route["stats"]["ai_usage"]["calls"], 0)
        self.assertEqual(route["stats"]["ai_usage"]["total_tokens"], 0)

    def test_usage_unknown_is_dashed_not_zero(self):
        items = [_item("1")]
        ledger = route_mod.new_ledger()
        route = _route(items, [0], total=1)
        route_mod.ledger_stats(
            ledger, NAME, route, elapsed_seconds=0,
            ai_usage=self._tokens(calls=2, prompt_tokens=None,
                                  completion_tokens=None, total_tokens=None,
                                  usage_unknown_calls=2,
                                  cache_hit_tokens=None,
                                  cache_miss_tokens=None,
                                  cache_unknown_calls=2))
        entry = _last(ledger)
        self.assertEqual(
            entry["text"],
            "%s 识别完成：共 1 题，坏题 1 道（第 1 题）"
            "；总耗时 0 秒；AI token —（入 — / 出 —；另有 2 次未返回用量）" % NAME)
        self.assertIsNone(route["stats"]["ai_usage"]["total_tokens"])

    def test_known_tokens_still_flag_unknown_calls(self):
        items = [_item("1")]
        ledger = route_mod.new_ledger()
        route = _route(items, [0], total=1)
        route_mod.ledger_stats(
            ledger, NAME, route, elapsed_seconds=60,
            ai_usage=self._tokens(usage_unknown_calls=1))
        entry = _last(ledger)
        self.assertIn("总耗时 1 分 0 秒", entry["text"])
        self.assertIn("AI token 30244（入 22340 / 出 7904；另有 1 次未返回用量）",
                      entry["text"])

    def test_legacy_call_without_timing_keeps_old_text(self):
        items = [_item("1")]
        ledger = route_mod.new_ledger()
        route = _route(items, [0], total=1, reasons={0: ["空题干"]})
        route_mod.ledger_stats(ledger, NAME, route)
        self.assertEqual(
            _last(ledger)["text"],
            "%s 识别完成：共 1 题，坏题 1 道（第 1 题：空题干）" % NAME)
        self.assertNotIn("elapsed_seconds", route["stats"])
        self.assertNotIn("ai_usage", route["stats"])

    def test_elapsed_seconds_uses_job_start_and_rounds(self):
        self.assertEqual(route_mod.elapsed_seconds(100.0, clock=lambda: 133.4), 33)
        self.assertEqual(route_mod.elapsed_seconds(100.0, clock=lambda: 200.0), 100)
        # 时钟回拨等异常不报负耗时。
        self.assertEqual(route_mod.elapsed_seconds(100.0, clock=lambda: 99.0), 0)
        self.assertEqual(route_mod._elapsed_text(100), "1 分 40 秒")


if __name__ == "__main__":
    unittest.main()
