"""整卷 AI 拆题公式锁容错（方案 A）回归（2026-12-30）。

钉住四层口径：
1. ``restore_visible_math`` 容忍 id 大小写/下划线后空格/省前导零；
2. id 缺失但公式原文逐字且全卷唯一 → 隐式恢复（``math_locks_implicit``），
   原文不唯一仍按 missing 抛错；重复 id 仍按 duplicated 抛错；
3. 整卷首轮缺失 id → 带缺失 id 的修正指令重试 1 次；零消费也走同一路径；
4. 两轮都失败 / 重试调用异常 → 本地原文对账兜底，保留题目并输出复核告警，
   绝不整卷返回 0 题。

只拿临时数据目录，不读不写生产库，不联网。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-whole-locks-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.reference import content_locks  # noqa: E402
from jzo_editor_backend.ingest.reference.content_locks import (  # noqa: E402
    ContentLock, ContentLockIntegrityError)
from jzo_editor_backend.ingest.recognize import whole_parse  # noqa: E402


PAPER = (
    "1. 已知函数 $f(x)=x^{2}+1$，求 $f(2)$ 的值。\n\n"
    "2. 计算 $\\frac{1}{2}+\\frac{1}{3}$ 的结果。\n"
)
_CATALOG = {"modules": [], "difficulties": []}


def _locked_paper() -> tuple[str, list[ContentLock]]:
    text = PAPER.strip()
    scope = "W" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    return content_locks.lock_visible_math(text, scope)


def _reply(questions: list[dict]) -> dict:
    return {
        "content": json.dumps({"questions": questions}, ensure_ascii=False),
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }


def _questions(ids: list[str], *, omit: int | None = None) -> list[dict]:
    """两题完整题目；omit 指定序号的 id 用「函数值」占位（不抄回公式原文）。"""
    def token(index: int) -> str:
        return "函数值" if index == omit else "[[%s]]" % ids[index]

    return [
        {"paper_question_no": "1", "question_type": "detailed_answer",
         "content": "1. 已知函数 %s，求 %s 的值。" % (token(0), token(1)),
         "answer_markdown": ""},
        {"paper_question_no": "2", "question_type": "detailed_answer",
         "content": "2. 计算 %s 的结果。" % token(2),
         "answer_markdown": ""},
    ]


def _verbatim_questions() -> list[dict]:
    """零消费：一个 [[id]] 都不写，公式原文逐字抄回且全卷唯一。"""
    return [
        {"paper_question_no": "1", "question_type": "detailed_answer",
         "content": "1. 已知函数 $f(x)=x^{2}+1$，求 $f(2)$ 的值。",
         "answer_markdown": ""},
        {"paper_question_no": "2", "question_type": "detailed_answer",
         "content": "2. 计算 $\\frac{1}{2}+\\frac{1}{3}$ 的结果。",
         "answer_markdown": ""},
    ]


async def _run_parse(fake_call, route: dict | None = None) -> dict:
    route = {} if route is None else route
    with mock.patch.object(whole_parse, "_call_model", fake_call):
        return await whole_parse.parse_paper_text(
            PAPER, binding=object(), label="formula-lock-test",
            generate_answers=True, catalog=_CATALOG, route=route)


class RestoreVisibleMathToleranceTest(unittest.TestCase):
    def test_tolerant_ids_and_shells_restore(self) -> None:
        locks = [
            ContentLock("MBM_ABC_0001", "$x+1$"),
            ContentLock("MBM_ABC_0002", "$y+2$"),
            ContentLock("MBM_ABC_0003", "$z+3$"),
        ]
        questions = [
            {"content": "甲 $[[mbm_abc_0001]]$ 乙", "answer_markdown": ""},
            {"content": "丙 [[MBM_ABC_ 2]] 丁", "answer_markdown": ""},
            {"content": '戊 <mathbank-math id="MBM_ABC_3">$z+3$</mathbank-math> 己',
             "answer_markdown": ""},
        ]
        report = content_locks.restore_visible_math(questions, locks)
        self.assertEqual(report["math_locks_restored"], 3)
        self.assertEqual(report["math_locks_missing"], 0)
        self.assertEqual(report["math_locks_duplicated"], 0)
        self.assertEqual(report["math_locks_implicit"], 0)
        self.assertEqual(questions[0]["content"], "甲 $x+1$ 乙")
        self.assertEqual(questions[1]["content"], "丙 $y+2$ 丁")
        self.assertEqual(questions[2]["content"], "戊 $z+3$ 己")

    def test_implicit_unique_verbatim_is_not_missing(self) -> None:
        locks = [
            ContentLock("MBM_IMP_0001", "$x+1$"),
            ContentLock("MBM_IMP_0002", "$y+2$"),
        ]
        questions = [
            {"content": "求 $x+1$ 的值", "answer_markdown": ""},
            {"content": "已知 [[MBM_IMP_0002]]", "answer_markdown": ""},
        ]
        report = content_locks.restore_visible_math(questions, locks)
        self.assertEqual(report["math_locks_implicit"], 1)
        self.assertEqual(report["math_locks_restored"], 1)
        self.assertEqual(report["math_locks_missing"], 0)
        self.assertEqual(questions[1]["content"], "已知 $y+2$")

    def test_repeated_verbatim_still_missing(self) -> None:
        locks = [ContentLock("MBM_REP_0001", "$x+1$")]
        questions = [
            {"content": "求 $x+1$ 的值", "answer_markdown": ""},
            {"content": "再算 $x+1$ 的结果", "answer_markdown": ""},
        ]
        with self.assertRaises(ContentLockIntegrityError) as ctx:
            content_locks.restore_visible_math(questions, locks)
        self.assertEqual(ctx.exception.missing, ["MBM_REP_0001"])
        self.assertEqual(ctx.exception.duplicated, [])

    def test_duplicated_id_raises(self) -> None:
        locks = [ContentLock("MBM_DUP_0001", "$a$")]
        questions = [
            {"content": "甲 [[MBM_DUP_0001]] 乙 [[MBM_DUP_0001]]",
             "answer_markdown": ""},
        ]
        with self.assertRaises(ContentLockIntegrityError) as ctx:
            content_locks.restore_visible_math(questions, locks)
        self.assertEqual(ctx.exception.duplicated, ["MBM_DUP_0001"])
        self.assertEqual(ctx.exception.missing, [])


class WholeParseFormulaLockFallbackTest(unittest.TestCase):
    def test_retry_with_missing_hint_recovers(self) -> None:
        locked_text, locks = _locked_paper()
        ids = [lock.lock_id for lock in locks]
        seen: list[str] = []
        replies = [_reply(_questions(ids, omit=1)), _reply(_questions(ids))]

        async def fake(binding, system, user, *args, **kwargs):
            seen.append(user)
            return replies[len(seen) - 1]

        result = asyncio.run(_run_parse(fake))
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["questions"]), 2)
        self.assertEqual(len(seen), 2)
        self.assertEqual(result["calls"], 2)
        self.assertEqual(seen[0], locked_text)
        self.assertTrue(seen[1].startswith(locked_text + "\n\n"))
        self.assertIn("【上次拆解修正指令】", seen[1])
        self.assertIn(ids[1], seen[1])
        lock_report = result["math_locks"]
        self.assertTrue(lock_report["math_lock_retried"])
        self.assertEqual(lock_report["math_lock_attempts"], 2)
        self.assertEqual(lock_report["math_locks_missing"], 0)
        self.assertFalse(lock_report.get("math_lock_reconciled"))
        self.assertNotIn("reconcile", lock_report)
        self.assertFalse(any("对账" in note for note in result["warnings"]))

    def test_two_round_failures_fall_back_to_reconcile(self) -> None:
        locked_text, locks = _locked_paper()
        ids = [lock.lock_id for lock in locks]
        first = _reply(_questions(ids, omit=1))
        seen: list[str] = []

        async def fake(binding, system, user, *args, **kwargs):
            seen.append(user)
            return first

        route: dict = {}
        result = asyncio.run(_run_parse(fake, route=route))
        self.assertEqual(len(seen), 2)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["questions"]), 2)
        lock_report = result["math_locks"]
        self.assertTrue(lock_report["math_lock_retried"])
        self.assertEqual(lock_report["math_lock_attempts"], 2)
        self.assertTrue(lock_report.get("math_lock_reconciled"))
        reconcile = lock_report.get("reconcile") or {}
        self.assertGreaterEqual(int(reconcile.get("math_locks_missing") or 0), 1)
        self.assertGreaterEqual(int(reconcile.get("source_review_count") or 0), 1)
        self.assertTrue(any(q.get("source_review") for q in result["questions"]))
        self.assertTrue(any(("对账" in note or "对照原文" in note)
                            for note in result["warnings"]))
        self.assertTrue(any("公式锁对账后仍需对照原文核对" in note
                            for note in result["warnings"]))
        self.assertIn("math_lock_reconcile", route)

    def test_zero_consumption_uses_same_retry_path(self) -> None:
        locked_text, locks = _locked_paper()
        ids = [lock.lock_id for lock in locks]
        seen: list[str] = []
        replies = [_reply(_verbatim_questions()), _reply(_questions(ids))]

        async def fake(binding, system, user, *args, **kwargs):
            seen.append(user)
            return replies[len(seen) - 1]

        result = asyncio.run(_run_parse(fake))
        self.assertEqual(len(seen), 2)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["questions"]), 2)
        self.assertEqual(result["calls"], 2)
        self.assertIn("【上次拆解修正指令】", seen[1])
        for lock_id in ids:
            self.assertIn(lock_id, seen[1])
        lock_report = result["math_locks"]
        self.assertTrue(lock_report["math_lock_retried"])
        self.assertTrue(lock_report["math_lock_zero_consumption"])
        self.assertEqual(lock_report["math_locks_restored"], 3)
        self.assertFalse(lock_report.get("math_lock_reconciled"))

    def test_retry_call_exception_still_reconciles_and_keeps_questions(self) -> None:
        locked_text, locks = _locked_paper()
        ids = [lock.lock_id for lock in locks]
        first = _reply(_questions(ids, omit=1))
        seen: list[str] = []

        async def fake(binding, system, user, *args, **kwargs):
            seen.append(user)
            if len(seen) == 2:
                raise RuntimeError("model gateway timeout")
            return first

        route: dict = {}
        result = asyncio.run(_run_parse(fake, route=route))
        self.assertEqual(len(seen), 2)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["questions"]), 2)
        lock_report = result["math_locks"]
        self.assertTrue(lock_report["math_lock_retried"])
        self.assertTrue(lock_report.get("math_lock_reconciled"))
        self.assertIn("reconcile", lock_report)
        self.assertTrue(any(q.get("source_review") for q in result["questions"]))
        self.assertTrue(any("重试调用失败" in note for note in result["warnings"]))
        self.assertTrue(any(("对账" in note or "对照原文" in note)
                            for note in result["warnings"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
