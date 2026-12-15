"""落池批量化与同批查重 single-flight 回归（任务 4）。

钉住四件事：
- 多题逐题落池保持单题坏数据隔离与进度播报，但整批只在落完后入队查重一次；
- ``pending.service.save_draft(queue_dedupe=False)`` 不逐条起后台线程；
- ``word_mineru._land`` 多题落池同样只入队一次，坏题只记这一道；
- ``dedupe.warm_dedupe_scan`` 同批并发只跑一个扫描，期间请求合并为「结束后再扫一次」。

只读写临时数据目录，不联网、不读生产库、不写生产库。
"""

from __future__ import annotations

import base64
import importlib
import sys
import tempfile
import threading
import types
import unittest
import uuid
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

from jzo_plugin_sdk.config import settings  # noqa: E402

ingest_service = importlib.import_module("jzo_editor_backend.ingest.service")
ingest_route = importlib.import_module("jzo_editor_backend.ingest.route")
pending_service = importlib.import_module("jzo_editor_backend.pending.service")
dedupe_engine = importlib.import_module("jzo_editor_backend.pending.dedupe.engine")
word_mineru = importlib.import_module("jzo_editor_backend.ingest.word_mineru")


def _doc(stem: str) -> dict:
    """一道合契约的选择题；只换题干就能造出可落池 / 可判重的料。"""
    return {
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


def _bad_doc() -> dict:
    """缺题干：契约校验会拒收，用来验证单题坏数据不拖垮整批。"""
    return {"type": "solution", "stem": ""}


def _data_url(data: bytes) -> str:
    return "data:application/octet-stream;base64," + base64.b64encode(data).decode("ascii")


class _TempCase(unittest.TestCase):
    """每个用例一份临时 data/：settings 绑定可复原，不碰生产库。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzo-landing-")
        self._prev_workspace = settings._workspace
        self._prev_root = settings._root
        settings.bind(Path(self._tmp.name), None)
        with dedupe_engine._warm_lock:
            dedupe_engine._warm_active.clear()
            dedupe_engine._warm_pending.clear()
        dedupe_engine._scan_cache.clear()

    def tearDown(self) -> None:
        with dedupe_engine._warm_lock:
            dedupe_engine._warm_active.clear()
            dedupe_engine._warm_pending.clear()
        dedupe_engine._scan_cache.clear()
        settings._workspace = self._prev_workspace
        settings._root = self._prev_root
        self._tmp.cleanup()

    def _placeholder_batch(self, name: str = "样卷.docx") -> tuple[str, str]:
        saved = pending_service.save_draft(
            [{"question": _doc("（正在解析：%s）" % name)}],
            source_name=name, origin="ingest")
        self.assertFalse(saved["dedupe_queued"])
        return saved["batch_id"], saved["saved_ids"][0]


class IngestBatchLandingTest(_TempCase):
    """ingest 文本/Word 落池：逐题隔离 + 整批一次查重入队。"""

    def _run_landing(self, documents: list[dict]) -> tuple[dict, int]:
        batch_id, pending_id = self._placeholder_batch()
        job = {
            "pending_id": pending_id,
            "name": "样卷.docx",
            "data": b"PK\x03\x04fake-docx",
        }
        with mock.patch.object(
                ingest_service, "_items_from_file",
                new=mock.AsyncMock(return_value=(documents, [], "docx", "源文本", False))), \
                mock.patch.object(ingest_service.page_render, "build_pages",
                                  return_value=([], [1, 1, 1], [])), \
                mock.patch.object(pending_service, "queue_dedupe_scan",
                                  return_value=True) as queue:
            import asyncio
            asyncio.run(ingest_service.run_ingest_jobs(batch_id, [job]))
        return {"batch_id": batch_id, "queue": queue}, len(documents)

    def test_multi_items_land_and_queue_dedupe_once(self) -> None:
        documents = [_doc("第一题"), _doc("第二题"), _doc("第三题")]
        outcome, _ = self._run_landing(documents)
        queue = outcome["queue"]
        self.assertEqual(queue.call_count, 1, "整批三题只准入队一次查重")
        self.assertEqual(queue.call_args.args[0], outcome["batch_id"])
        self.assertTrue(queue.call_args.kwargs.get("admit"))
        rows = pending_service.list_batch_questions(outcome["batch_id"])["items"]
        self.assertEqual([item["question"]["stem"] for item in rows],
                         ["第一题", "第二题", "第三题"])
        texts = [entry.get("text") or ""
                 for entry in pending_service.read_batch_route(outcome["batch_id"])
                 .get("progress") or []]
        self.assertTrue(any("落池 3/3" in text for text in texts), texts)
        self.assertTrue(any("3 题落池" in text and "失败 0" in text for text in texts),
                        texts)

    def test_bad_item_is_isolated_and_batch_still_queues_once(self) -> None:
        documents = [_doc("好题一"), _bad_doc(), _doc("好题三")]
        outcome, _ = self._run_landing(documents)
        queue = outcome["queue"]
        self.assertEqual(queue.call_count, 1, "有一道坏题也只在整批落完后入队一次")
        rows = pending_service.list_batch_questions(outcome["batch_id"])["items"]
        self.assertEqual([item["question"]["stem"] for item in rows],
                         ["好题一", "好题三"], "坏题只丢它自己，不能拖垮整批")
        route = pending_service.read_batch_route(outcome["batch_id"])
        failures = [entry for entry in route.get("failures") or []
                    if entry.get("step") == "落池"]
        self.assertEqual(len(failures), 1)
        self.assertTrue(any("2 题落池" in str(entry.get("text") or "")
                            and "失败 1" in str(entry.get("text") or "")
                            for entry in route.get("progress") or []))


class WordMineruLandingTest(_TempCase):
    """Word 直送 MinerU 的逐题落池同样整批只入队一次。"""

    def test_land_isolates_bad_item_and_queues_once(self) -> None:
        batch_id, _ = self._placeholder_batch("小卷.docx")
        documents = [_doc("Word 题一"), _bad_doc(), _doc("Word 题三")]
        ledger = ingest_route.new_ledger()
        progress: list[tuple[str, str]] = []
        with mock.patch.object(pending_service, "queue_dedupe_scan",
                               return_value=True) as queue:
            saved = word_mineru._land(
                "小卷.docx", documents, [1, 2, 3], [], batch_id, ledger,
                lambda text, level="info": progress.append((text, level)))
        self.assertEqual(saved, 2, "坏题只丢自己，另外两题照常落池")
        self.assertEqual(queue.call_count, 1, "Word 整卷只入队一次查重")
        self.assertEqual(queue.call_args.args[0], batch_id)
        self.assertTrue(queue.call_args.kwargs.get("admit"))
        self.assertEqual(progress, [
            ("Word 直送 MinerU 落池 1/3", "info"),
            ("Word 直送 MinerU 落池 3/3", "info"),
        ])
        failures = ledger.get("failures") or []
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].get("reason"), "第 2 题写不进待审池")
        rows = pending_service.list_batch_questions(batch_id)["items"]
        self.assertEqual([item["question"]["stem"] for item in rows],
                         ["（正在解析：小卷.docx）", "Word 题一", "Word 题三"])


class SaveDraftQueueFlagTest(_TempCase):
    """queue_dedupe=False 只写池不入队；默认 True 保持单题/整批原语义。"""

    def test_queue_dedupe_false_defers_enqueue(self) -> None:
        with mock.patch.object(pending_service, "queue_dedupe_scan",
                               return_value=True) as queue:
            saved = pending_service.save_draft(
                [{"question": _doc("延后入队题")}], source_name="a.docx",
                queue_dedupe=False)
        self.assertFalse(saved["dedupe_queued"])
        queue.assert_not_called()

    def test_default_still_queues_once(self) -> None:
        with mock.patch.object(pending_service, "queue_dedupe_scan",
                               return_value=True) as queue:
            saved = pending_service.save_draft(
                [{"question": _doc("默认入队题")}], source_name="b.docx")
        self.assertTrue(saved["dedupe_queued"])
        queue.assert_called_once_with(saved["batch_id"], admit=True)


class WarmScanSingleFlightTest(unittest.TestCase):
    """warm_dedupe_scan 同批合并：并发只跑一个扫描，结束后补扫一次。"""

    def setUp(self) -> None:
        with dedupe_engine._warm_lock:
            dedupe_engine._warm_active.clear()
            dedupe_engine._warm_pending.clear()

    def tearDown(self) -> None:
        with dedupe_engine._warm_lock:
            dedupe_engine._warm_active.clear()
            dedupe_engine._warm_pending.clear()

    def test_concurrent_requests_merge_into_one_followup_scan(self) -> None:
        calls: list[tuple[str, str, bool]] = []
        started = threading.Event()
        release = threading.Event()
        guard = threading.Lock()
        active = {"now": 0, "max": 0}

        def fake_scan(batch_id, provider_id, *, admit=False):
            with guard:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
                calls.append((batch_id, provider_id, bool(admit)))
                first = len(calls) == 1
            try:
                if first:
                    started.set()
                    if not release.wait(5.0):
                        raise RuntimeError("测试闸门未被放行")
            finally:
                with guard:
                    active["now"] -= 1

        with mock.patch.object(dedupe_engine.services, "active",
                               return_value="bank_test"), \
                mock.patch.object(dedupe_engine, "warm_batch_scan",
                                  side_effect=fake_scan):
            first = threading.Thread(
                target=dedupe_engine.warm_dedupe_scan,
                args=("B-777",), kwargs={"admit": True}, daemon=True)
            first.start()
            self.assertTrue(started.wait(5.0))
            waiters = []
            for admit in (True, False, False, True, False):
                thread = threading.Thread(
                    target=dedupe_engine.warm_dedupe_scan,
                    args=("B-777",), kwargs={"admit": admit}, daemon=True)
                thread.start()
                waiters.append(thread)
            for thread in waiters:
                thread.join(5.0)
                self.assertFalse(thread.is_alive())
            self.assertEqual(len(calls), 1, "扫描进行中其余请求只登记，不并行开扫")
            self.assertEqual(active["now"], 1)
            release.set()
            first.join(5.0)
            self.assertFalse(first.is_alive())
            self.assertEqual(len(calls), 2, "结束后只合并补扫一次")
            self.assertEqual(calls[0], ("B-777", "bank_test", True))
            self.assertEqual(calls[1], ("B-777", "bank_test", True))
            self.assertEqual(active["max"], 1, "任何时刻同批只有一个扫描在跑")
            # 结束后新请求立刻开新一轮，不再被旧标记卡住。
            dedupe_engine.warm_dedupe_scan("B-777", admit=False)
            self.assertEqual(calls[2], ("B-777", "bank_test", False))

    def test_followup_admit_is_or_of_queued_requests(self) -> None:
        calls: list[bool] = []
        started = threading.Event()
        release = threading.Event()

        def fake_scan(batch_id, provider_id, *, admit=False):
            calls.append(bool(admit))
            if len(calls) == 1:
                started.set()
                if not release.wait(5.0):
                    raise RuntimeError("测试闸门未被放行")

        with mock.patch.object(dedupe_engine.services, "active",
                               return_value="bank_test"), \
                mock.patch.object(dedupe_engine, "warm_batch_scan",
                                  side_effect=fake_scan):
            first = threading.Thread(
                target=dedupe_engine.warm_dedupe_scan,
                args=("B-778",), kwargs={"admit": False}, daemon=True)
            first.start()
            self.assertTrue(started.wait(5.0))
            dedupe_engine.warm_dedupe_scan("B-778", admit=True)
            dedupe_engine.warm_dedupe_scan("B-778", admit=False)
            release.set()
            first.join(5.0)
            self.assertFalse(first.is_alive())
        self.assertEqual(calls, [False, True],
                         "补扫的 admit 在多次登记间取或，避免漏抽")


if __name__ == "__main__":
    unittest.main()
