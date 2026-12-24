"""一题多解 ingest 层：保守拆分、源码多解析往返、待审合并文档补丁。

运行：.venv/Scripts/python.exe -m unittest tests.test_solution_ingest -v
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
EDITOR_BACKEND = REPO_ROOT / "src" / "org.jiuzhang.editor" / "backend"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"
for _path in (OPERATOR_ROOT,):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
if "jzo_editor_backend" not in sys.modules:
    _pkg = types.ModuleType("jzo_editor_backend")
    _pkg.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = _pkg

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-solution-ingest-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ai.recognition import exam_source, recognize as ai_recognize  # noqa: E402
from jzo_editor_backend.ingest.intake import (  # noqa: E402
    exam_zh,
    math_wrap,
    solution_fields,
    solution_split,
    text as intake_text,
)
from jzo_plugin_sdk import questions as sdk_questions  # noqa: E402
from app.core import question_contract  # noqa: E402


class SolutionSplitTest(unittest.TestCase):
    def test_01_clear_headings_split_into_multiple(self) -> None:
        text = (
            "解法一：配方法\n"
            "由 $x^2-2x+1=0$ 得 $(x-1)^2=0$。\n\n"
            "解法二：因式分解\n"
            "原式即 $(x-1)^2=0$，故 $x=1$。"
        )
        entries = solution_split.split_solution_text(text)
        self.assertEqual([item["title"] for item in entries], ["解法一", "解法二"])
        self.assertEqual([item["is_primary"] for item in entries], [True, False])
        self.assertTrue(entries[0]["content"].startswith("配方法"))
        self.assertTrue(entries[1]["content"].startswith("因式分解"))

    def test_02_bold_and_numbered_method_headings(self) -> None:
        text = "**方法1**\n甲法\n\n**方法2**\n乙法"
        entries = solution_split.split_solution_text(text)
        self.assertEqual([item["title"] for item in entries], ["方法1", "方法2"])

    def test_03_conservative_no_split_cases(self) -> None:
        cases = [
            "前言\n解法一：甲\n正文\n解法二：乙\n正文",  # 标题前有游离正文
            "解法一：甲\n正文",  # 只有一段
            "解法一\n\n解法二\n正文",  # 第一段空
            "解法二：乙\n正文\n解法一：甲\n正文",  # 顺序不对
            "解法一 看起来像标题但没有分隔也没有换行"
            "解法二：乙\n正文",
        ]
        for text in cases:
            with self.subTest(text=text[:20]):
                self.assertEqual(solution_split.split_solution_text(text), [])

    def test_04_apply_split_only_when_clear(self) -> None:
        single = {"solution": "由题意直接得 $x=1$。"}
        self.assertFalse(solution_split.apply_split(single))
        self.assertNotIn("solutions", single)
        document = {"solution": "解法一：直接法\n$x=1$\n\n解法二：验证法\n代回成立"}
        self.assertTrue(solution_split.apply_split(document))
        self.assertEqual(len(document["solutions"]), 2)
        self.assertEqual(document["solution"], document["solutions"][0]["content"])


class SolutionSourceRoundTripTest(unittest.TestCase):
    def test_01_backend_source_emits_multiple_analysis_envs(self) -> None:
        question = {
            "type": "solution",
            "stem": "已知 $x^2-2x+1=0$，求 $x$。",
            "answer": {"kind": "text", "content": "$x=1$", "final": "$x=1$"},
            "solution": "配方法：$(x-1)^2=0$。",
            "solutions": [
                {"title": "解法一", "content": "配方法：$(x-1)^2=0$。", "is_primary": True},
                {"title": "解法二", "content": "因式分解：$x=1$。", "is_primary": False},
            ],
        }
        source = exam_source.build_exam_source(question)
        self.assertEqual(source.count("\\begin{analysis}"), 2)
        self.assertIn("% jzo-solution-title: 解法一", source)
        self.assertIn("% jzo-solution-title: 解法二", source)
        blocks = exam_zh.split_exam_zh(source)
        self.assertEqual([item["title"] for item in blocks[0]["solutions"]],
                         ["解法一", "解法二"])
        documents, _warnings = intake_text.build_documents(source)
        document = documents[0]
        self.assertEqual([item["title"] for item in document["solutions"]],
                         ["解法一", "解法二"])
        self.assertEqual(document["solution"], document["solutions"][0]["content"])
        probe = dict(document)
        probe.update({
            "schema_version": "3.2", "id": "q_sol_ingest_0002",
            "stem_key": "s_sol_ingest_0002", "prompt": "", "ordinal": 1,
            "meta": {"created_at": "2026-01-01T00:00:00+08:00",
                     "updated_at": "2026-01-01T00:00:00+08:00",
                     "revision": 1, "status": "draft"},
        })
        sdk_questions.validate_question(probe)

    def test_02_math_wrap_and_contract_keep_primary_in_sync(self) -> None:
        document = {
            "solution": "解法一：配方得 $(x-1)^2=0$。\n\n解法二：求导 $f'(x)=2x-2$。",
        }
        solution_split.apply_split(document)
        math_wrap.apply_document(document)
        self.assertEqual(document["solution"], document["solutions"][0]["content"])
        stub = {
            "schema_version": "3.2",
            "id": "q_sol_ingest_0001",
            "type": "solution",
            "stem_key": "s_sol_ingest_0001",
            "prompt": "",
            "stem": "题干",
            "difficulty": "L1",
            "solution": document["solution"],
            "solutions": document["solutions"],
            "meta": {"created_at": "2026-01-01T00:00:00+08:00",
                     "updated_at": "2026-01-01T00:00:00+08:00",
                     "revision": 1, "status": "draft"},
        }
        question_contract.validate(stub)

    def test_01b_solution_ocr_returns_split_solutions_when_clear(self) -> None:
        binding = SimpleNamespace(
            is_configured=True, account_id="acc_0000000000", name="阿里",
            base_url="https://gateway.test/v1", api_key="fixture-key",
            model="qwen-vl-max", reasoning_effort="high", task="ocr")
        payload = json.dumps({
            "answer": "",
            "solution": "解法一：配方法\n$(x-1)^2=0$\n\n解法二：因式分解\n$x=1$。",
        }, ensure_ascii=False)

        class FakeProvider:
            def __init__(self, **_kwargs):
                pass

            async def chat_completion(self, **_kwargs):
                return {"content": payload, "mock": False, "model": "qwen-vl-max",
                        "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                        "finish_reason": "stop"}

        with mock.patch.object(ai_recognize.ai_center, "resolve_task", return_value=binding), \
                mock.patch.object(ai_recognize, "OpenAICompatibleProvider", FakeProvider), \
                mock.patch.object(ai_recognize, "_resolve_image",
                                  return_value=("data:image/png;base64,AAAA", "")):
            result = asyncio.run(ai_recognize.solution_ocr(
                context={"stem": "题干"}, images=["/static/pending/a.png"]))
        self.assertTrue(result["ok"], result)
        self.assertEqual([item["title"] for item in result["solutions"]],
                         ["解法一", "解法二"])
        self.assertEqual(result["solutions"][0]["is_primary"], True)

    def test_03_structured_add_solutions_keeps_legacy_path_for_singles(self) -> None:
        main_multi = {
            "solution": "主解",
            "solutions": [
                {"title": "解法一", "content": "主解", "is_primary": True},
                {"title": "解法二", "content": "次解", "is_primary": False},
            ],
        }
        incoming = {"solution": "新解"}
        patch, ordinal = solution_fields.add_solutions(main_multi, incoming)
        self.assertEqual(ordinal, 2)
        self.assertEqual([item["title"] for item in patch["solutions"]],
                         ["解法一", "解法二", "解法三"])
        self.assertEqual(patch["solution"], "主解")
        self.assertEqual(patch["solutions"][2]["content"], "新解")
        self.assertIsNone(solution_fields.add_solutions(
            {"solution": "旧主"}, {"solution": "旧副"}), "单解旧路径必须保持字符串追加")

        rewritten = {"solution": "甲", "solutions": [
            {"content": "甲", "is_primary": True}, {"content": "乙", "is_primary": False}]}
        solution_fields.map_texts(rewritten, lambda value: "[" + value + "]")
        self.assertEqual(rewritten["solution"], "[甲]")
        self.assertEqual([item["content"] for item in rewritten["solutions"]], ["[甲]", "[乙]"])


if __name__ == "__main__":
    unittest.main()
