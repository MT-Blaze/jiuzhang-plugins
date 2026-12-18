"""AI 题型门禁 / 难度全链路 / 思考档位 / 模块知识点归一回归（2026-12-15）。

全程只用临时数据目录、假账号与假 Provider：不联网、不读生产库、不写生产库。
"""

from __future__ import annotations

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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-ai-fields-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ai.platform import reasoning  # noqa: E402
from jzo_editor_backend.ai.platform.client import build_chat_payload  # noqa: E402
from jzo_editor_backend.ai.platform.center import TaskBinding  # noqa: E402
from jzo_editor_backend.ai.recognition import fields, recognize, type_guard  # noqa: E402
from jzo_editor_backend.ingest.intake import text as intake_text  # noqa: E402
from jzo_editor_backend.ingest.recognize import shared, vlm_local  # noqa: E402

MODULES = [
    {"code": "function_derivative", "name": "函数与导数"},
    {"code": "sequence", "name": "数列"},
]
KNOWLEDGE = [
    {"id": "kp_1", "code": "kp_1", "name": "函数单调性",
     "module_codes": ["function_derivative"]},
    {"id": "kp_2", "code": "kp_2", "name": "等比数列",
     "module_codes": ["sequence"]},
    {"id": "kp_3", "code": "kp_3", "name": "导数与不等式"},
]
CHOICE_OPTIONS = [
    {"key": "A", "content": "1"},
    {"key": "B", "content": "2"},
    {"key": "C", "content": "3"},
    {"key": "D", "content": "4"},
]
GOOD_CHECKS = [
    {"key": "A", "verdict": "false", "reason": "取 x=0 时左边为 0 不满足条件"},
    {"key": "B", "verdict": "true", "reason": "把 x=1 代入得 1>0 成立"},
    {"key": "C", "verdict": "true", "reason": "由定义化简得两边恒相等"},
    {"key": "D", "verdict": "false", "reason": "取 x=-1 时不等式反向，给反例"},
]


class ReasoningLadderTest(unittest.TestCase):
    def test_provider_ladder_and_never_top(self) -> None:
        self.assertEqual(reasoning.ladder_for("https://ygxnhzy.cn/v1", "x"),
                         ("low", "high", "max"))
        mapping = {code: reasoning.effort_for_difficulty(
            code, ("low", "high", "max")) for code in ("L1", "L2", "L3", "L4", "L5")}
        self.assertEqual(mapping, {
            "L1": "low", "L2": "low", "L3": "high", "L4": "high", "L5": "high",
        })
        self.assertNotIn("max", mapping.values())

    def test_unknown_provider_sends_no_vendor_param(self) -> None:
        self.assertEqual(reasoning.ladder_for("https://example.com/v1", "other-model"), ())
        payload = build_chat_payload(
            "other-model", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://example.com/v1", reasoning_difficulty="L5")
        self.assertNotIn("reasoning_effort", payload)
        known = build_chat_payload(
            "DeepSeek-V4.1-Flash", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://ygxnhzy.cn/v1", reasoning_difficulty="L1")
        self.assertEqual(known["reasoning_effort"], "low")
        top = build_chat_payload(
            "DeepSeek-V4.1-Flash", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://ygxnhzy.cn/v1", reasoning_difficulty="L5")
        self.assertEqual(top["reasoning_effort"], "high")
        self.assertNotIn("reasoning_effort", build_chat_payload(
            "DeepSeek-V4.1-Flash", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://ygxnhzy.cn/v1"))

    def test_option_table_and_explicit_effort_override(self) -> None:
        self.assertEqual(
            reasoning.options_for("https://ygxnhzy.cn/v1", "DeepSeek-V4.1-Flash"),
            ["low", "high", "max"])
        self.assertEqual(
            reasoning.options_for("https://api.deepseek.com/v1", "deepseek-flash"),
            ["low", "high", "max"])
        self.assertEqual(
            reasoning.options_for("https://api.deepseek.com/v1", "deepseek-reasoner"),
            ["low", "high", "max"])
        for model in ("gpt-5", "o3", "o4-mini"):
            self.assertEqual(reasoning.options_for("https://api.openai.com/v1", model),
                             ["minimal", "low", "medium", "high"])
        self.assertEqual(reasoning.options_for("https://example.com/v1", "other-model"), [])
        # 官方 deepseek 只给人工选项，不自动开启按难度映射。
        self.assertEqual(
            reasoning.ladder_for("https://api.deepseek.com/v1", "deepseek-flash"), ())
        self.assertNotIn("reasoning_effort", build_chat_payload(
            "deepseek-flash", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://api.deepseek.com/v1", reasoning_difficulty="L5"))
        explicit = build_chat_payload(
            "DeepSeek-V4.1-Flash", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://ygxnhzy.cn/v1", reasoning_difficulty="L1",
            reasoning_effort="max")
        self.assertEqual(explicit["reasoning_effort"], "max")
        auto = build_chat_payload(
            "DeepSeek-V4.1-Flash", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://ygxnhzy.cn/v1", reasoning_difficulty="L1",
            reasoning_effort="auto")
        self.assertEqual(auto["reasoning_effort"], "low")
        custom = build_chat_payload(
            "other-model", "sys", {"role": "user", "content": "u"}, 0.1,
            base_url="https://example.com/v1", reasoning_effort="high")
        self.assertEqual(custom["reasoning_effort"], "high")
        self.assertEqual(reasoning.merge_options(
            "https://gateway.test/v1", "gpt-5", ["high", "xhigh"]),
            ["minimal", "low", "medium", "high", "xhigh"])


class FieldsNormalizeTest(unittest.TestCase):
    def test_difficulty_levels_and_neutral_fallback(self) -> None:
        self.assertEqual(fields.normalize_difficulty("L5"), "L5")
        self.assertEqual(fields.normalize_difficulty("基础"), "L1")
        warnings: list[str] = []
        self.assertEqual(fields.normalize_difficulty("很难", warnings=warnings), "L3")
        self.assertTrue(any("中性 L3" in item for item in warnings))
        context_warn: list[str] = []
        self.assertEqual(fields.normalize_difficulty(
            "", {"difficulty": "L4"}, context_warn), "L4")
        self.assertTrue(any("沿用上下文难度 L4" in item for item in context_warn))

    def test_module_and_knowledge_only_from_candidates(self) -> None:
        warnings: list[str] = []
        normalized = fields.normalize_ai_fields({
            "difficulty": "L4",
            "module_code": "函数与导数",
            "knowledge_points": ["kp_1", "函数单调性"],
        }, {"modules": MODULES, "knowledge_points": KNOWLEDGE}, warnings)
        self.assertEqual(normalized["difficulty"], "L4")
        self.assertEqual(normalized["module_code"], "function_derivative")
        self.assertEqual(normalized["knowledge_point_ids"], ["kp_1"])
        self.assertEqual(normalized["knowledge_names"], {"kp_1": "函数单调性"})

        derived = fields.normalize_ai_fields({
            "difficulty": "L2", "knowledge_points": ["等比数列"],
        }, {"modules": MODULES, "knowledge_points": KNOWLEDGE})
        self.assertEqual(derived["module_code"], "sequence")

        warned: list[str] = []
        dropped = fields.normalize_ai_fields({
            "difficulty": "L2", "module_code": "fake_module",
            "knowledge_points": ["kp_not_exist"],
        }, {"modules": MODULES, "knowledge_points": KNOWLEDGE}, warned)
        self.assertEqual(dropped["module_code"], "")
        self.assertEqual(dropped["knowledge_point_ids"], [])
        self.assertTrue(any("不在候选模块" in item for item in warned))
        self.assertTrue(any("不在候选字典" in item for item in warned))

        no_ctx_warn: list[str] = []
        empty = fields.normalize_ai_fields({
            "difficulty": "L3",
            "module_code": "function_derivative", "knowledge_points": ["kp_1"],
        }, {}, no_ctx_warn)
        self.assertEqual(empty["module_code"], "")
        self.assertEqual(empty["knowledge_point_ids"], [])
        self.assertEqual(len(no_ctx_warn), 2)


class TypeGuardTest(unittest.TestCase):
    def test_resolve_type_no_guessing(self) -> None:
        self.assertEqual(type_guard.resolve_type(
            "single_choice", options=CHOICE_OPTIONS, answer="A"), ("single_choice", ""))
        self.assertIsNone(type_guard.resolve_type(
            "选择题", options=CHOICE_OPTIONS, answer="A")[0])
        self.assertIsNone(type_guard.resolve_type(
            "single_choice", options=CHOICE_OPTIONS, answer="AB")[0])
        self.assertIsNone(type_guard.resolve_type(
            "solution", options=CHOICE_OPTIONS, answer="")[0])
        self.assertEqual(type_guard.resolve_type("proof", options=(), answer="证毕"),
                         ("proof", ""))

    def test_verify_choice_answer_gate(self) -> None:
        ok, code, _detail, selected = type_guard.verify_choice_answer(
            "multiple_choice", "多选题：下列成立的是", CHOICE_OPTIONS, "CB", GOOD_CHECKS)
        self.assertTrue(ok)
        self.assertEqual(code, "")
        self.assertEqual(selected, ["B", "C"])

        bad_reason = [dict(item) for item in GOOD_CHECKS]
        bad_reason[1]["reason"] = "故选 B"
        ok, code, detail, _ = type_guard.verify_choice_answer(
            "multiple_choice", "多选题：下列成立的是", CHOICE_OPTIONS, "BC", bad_reason)
        self.assertFalse(ok)
        self.assertEqual(code, "ANSWER_NEEDS_REVIEW")
        self.assertIn("循环论证", detail)

        missing = GOOD_CHECKS[:3]
        ok, code, _detail, _ = type_guard.verify_choice_answer(
            "multiple_choice", "多选题：下列成立的是", CHOICE_OPTIONS, "BC", missing)
        self.assertFalse(ok)
        self.assertEqual(code, "ANSWER_NEEDS_REVIEW")

        # 单选答案与逐项复核不一致 / 多选只剩 1 个成立项。
        ok, code, _detail, _ = type_guard.verify_choice_answer(
            "single_choice",
            "下列结论正确的是",
            CHOICE_OPTIONS,
            "A",
            [dict(item, verdict=("true" if item["key"] == "B" else "false"))
             for item in GOOD_CHECKS],
        )
        self.assertFalse(ok)
        self.assertEqual(code, "ANSWER_NEEDS_REVIEW")
        ok, code, _detail, _ = type_guard.verify_choice_answer(
            "multiple_choice",
            "多选题：下列成立的是",
            CHOICE_OPTIONS,
            "B",
            [dict(item, verdict=("true" if item["key"] == "B" else "false"))
             for item in GOOD_CHECKS],
        )
        self.assertFalse(ok)
        self.assertEqual(code, "ANSWER_NEEDS_REVIEW")

        # 题面明写多选却判单选 / 明写单选却判多选 → 题型人工确认。
        ok, code, _detail, _ = type_guard.verify_choice_answer(
            "single_choice", "（多选）下列成立的是", CHOICE_OPTIONS, "B",
            [dict(item, verdict=("true" if item["key"] == "B" else "false"))
             for item in GOOD_CHECKS])
        self.assertFalse(ok)
        self.assertEqual(code, "TYPE_NEEDS_REVIEW")
        ok, code, _detail, _ = type_guard.verify_choice_answer(
            "multiple_choice", "（单选）下列成立的是", CHOICE_OPTIONS, "BC",
            GOOD_CHECKS)
        self.assertFalse(ok)
        self.assertEqual(code, "TYPE_NEEDS_REVIEW")

        ok, code, _detail, _ = type_guard.verify_choice_answer(
            "solution", "解答题", (), "1", None)
        self.assertTrue(ok)
        self.assertEqual(code, "")


class FakeProvider:
    """只回预设响应、记录调用参数；绝不真正出网。"""

    calls: list[dict] = []
    responses: list[dict] = []

    def __init__(self, **kwargs) -> None:
        self.init_kwargs = kwargs

    async def chat_completion(self, **kwargs) -> dict:
        FakeProvider.calls.append(kwargs)
        index = min(len(FakeProvider.calls) - 1, len(FakeProvider.responses) - 1)
        return FakeProvider.responses[index]


def _binding() -> TaskBinding:
    return TaskBinding("solve", "acc_test", "fake", "https://ygxnhzy.cn/v1",
                       "sk-fake", "DeepSeek-V4.1-Flash")


def _json_response(payload: dict, finish_reason: str = "stop") -> dict:
    return {
        "content": json.dumps(payload, ensure_ascii=False),
        "finish_reason": finish_reason,
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        "model": "DeepSeek-V4.1-Flash",
        "mock": False,
    }


class SolveAndRecognizeFlowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        FakeProvider.calls = []
        FakeProvider.responses = []

    async def _run_solve(self, context: dict, responses: list[dict]) -> dict:
        FakeProvider.responses = responses
        with mock.patch.object(recognize.ai_center, "resolve_task",
                               return_value=_binding()), \
             mock.patch.object(recognize, "OpenAICompatibleProvider", FakeProvider):
            return await recognize.solve(context)

    def _solve_context(self) -> dict:
        return {
            "type": "single_choice",
            "stem": "下列结论正确的是",
            "options": CHOICE_OPTIONS,
            "answer": "OLD_ANSWER_XYZ",
            "solution": "OLD_SOLUTION_XYZ",
            "difficulty": "L1",
            "question_no": "8",
            "modules": MODULES,
            "knowledge_points": KNOWLEDGE,
        }

    def test_solve_type_first_metadata_and_payload_clean(self) -> None:
        response = _json_response({
            "type": "multiple_choice",
            "difficulty": "L4",
            "module_code": "function_derivative",
            "knowledge_points": ["kp_1"],
            "option_checks": GOOD_CHECKS,
            "answer": "BC",
            "solution": "先判题型：题干要求选出所有正确项，为多选题。\n逐项验证后得 B、C。\n答案：BC",
            "figures": [],
            "note": "",
        })
        result = asyncio_run(self._run_solve(self._solve_context(), [response]))
        self.assertTrue(result.get("ok"), result)
        question = result["question"]
        self.assertEqual(question["type"], "multiple_choice")
        self.assertEqual(question["answer"], "BC")
        self.assertNotIn("先判题型", question["solution"],
                         "题型判断只是模型内部判定，不回填进解析正文")
        self.assertTrue(question["solution"].startswith("逐项验证后得"), question["solution"])
        self.assertEqual(question["difficulty"], "L4")
        self.assertEqual(question["module_code"], "function_derivative")
        self.assertEqual(question["knowledge_point_ids"], ["kp_1"])
        self.assertEqual(question["knowledge_names"], {"kp_1": "函数单调性"})
        self.assertTrue(result["type_conflict"])
        first = FakeProvider.calls[0]
        self.assertNotIn("max_tokens", first, "单题解析不再硬编码 max_tokens")
        self.assertEqual(first["reasoning_difficulty"], "L1")
        user_message = first["user_message"]
        self.assertNotIn("OLD_ANSWER_XYZ", user_message)
        self.assertNotIn("OLD_SOLUTION_XYZ", user_message)
        self.assertIn("module_candidates", user_message)
        self.assertIn("knowledge_candidates", user_message)
        self.assertNotIn('"type": "single_choice"', user_message)
        self.assertNotIn('"difficulty"', user_message)

    def test_solve_gate_retries_once_then_needs_review(self) -> None:
        bad = _json_response({
            "type": "single_choice",
            "difficulty": "L2",
            "option_checks": [
                dict(item, reason="故选 A") if item["key"] == "A" else item
                for item in GOOD_CHECKS
            ],
            "answer": "A",
            "solution": "解析正文。\n答案：A",
            "figures": [],
        })
        result = asyncio_run(self._run_solve(self._solve_context(), [bad, bad]))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "ANSWER_NEEDS_REVIEW")
        self.assertTrue(result["needs_review"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(len(FakeProvider.calls), 2)
        self.assertIn("上一轮未通过答案复核", FakeProvider.calls[1]["user_message"])
        self.assertEqual(FakeProvider.calls[0]["reasoning_difficulty"], "L1")

    def test_solve_type_unresolved_twice_reports_type_review(self) -> None:
        bad = _json_response({
            "type": "选择题",
            "difficulty": "L3",
            "option_checks": [],
            "answer": "A",
            "solution": "解析正文。\n答案：A",
            "figures": [],
        })
        result = asyncio_run(self._run_solve(self._solve_context(), [bad, bad]))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "TYPE_NEEDS_REVIEW")
        self.assertTrue(result["needs_review"])
        self.assertIn("上一轮未通过题型判定", FakeProvider.calls[1]["user_message"])

    def test_solve_missing_context_difficulty_uses_low_effort_and_neutral_output(self) -> None:
        context = self._solve_context()
        context.pop("difficulty")
        good = _json_response({
            "type": "single_choice",
            "difficulty": "",
            "option_checks": [
                dict(item, verdict=("true" if item["key"] == "A" else "false"))
                for item in GOOD_CHECKS
            ],
            "answer": "A",
            "solution": "解析正文。\n答案：A",
            "figures": [],
        })
        result = asyncio_run(self._run_solve(context, [good]))
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result["question"]["difficulty"], "L3")
        self.assertEqual(FakeProvider.calls[0]["reasoning_difficulty"], "L1")

    async def test_explicit_reasoning_effort_and_no_max_tokens_for_solve_and_ocr(self) -> None:
        binding = TaskBinding("solve", "acc_test", "fake", "https://ygxnhzy.cn/v1",
                              "sk-fake", "DeepSeek-V4.1-Flash", "max")
        good = _json_response({
            "type": "multiple_choice", "difficulty": "L1", "option_checks": GOOD_CHECKS,
            "answer": "BC", "solution": "逐项验证后得 B、C。\n答案：BC", "figures": [],
        })
        FakeProvider.responses = [good]
        with mock.patch.object(recognize.ai_center, "resolve_task", return_value=binding), \
             mock.patch.object(recognize, "OpenAICompatibleProvider", FakeProvider):
            result = await recognize.solve(self._solve_context())
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(FakeProvider.calls[0]["reasoning_effort"], "max")
        self.assertNotIn("max_tokens", FakeProvider.calls[0])

        FakeProvider.calls = []
        FakeProvider.responses = [_json_response({
            "type": "single_choice", "stem": "下列结论正确的是", "options": CHOICE_OPTIONS,
            "answer": "A", "solution": "解析。", "difficulty": "L1",
            "module_code": "function_derivative", "knowledge_points": ["kp_1"],
            "figures": [],
        })]
        ocr_binding = TaskBinding("ocr", "acc_test", "fake", "https://ygxnhzy.cn/v1",
                                  "sk-fake", "DeepSeek-V4.1-Flash", "high")
        with mock.patch.object(recognize.ai_center, "resolve_task", return_value=ocr_binding), \
             mock.patch.object(recognize, "OpenAICompatibleProvider", FakeProvider):
            result = await recognize.recognize(
                ["data:image/png;base64,AAAA"], context={"stem": "题"}, task="ocr")
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(FakeProvider.calls[0]["reasoning_effort"], "high")
        self.assertNotIn("max_tokens", FakeProvider.calls[0])

    async def test_ocr_recognize_payload_and_metadata(self) -> None:
        FakeProvider.responses = [_json_response({
            "type": "single_choice",
            "stem": "下列结论正确的是",
            "options": CHOICE_OPTIONS,
            "answer": "A",
            "solution": "解析。",
            "question_no": "2",
            "difficulty": "L5",
            "module_code": "sequence",
            "knowledge_points": ["等比数列"],
            "figures": [],
        })]
        context = {
            "type": "solution",
            "stem": "下列结论正确的是",
            "options": CHOICE_OPTIONS,
            "answer": "OLD_ANSWER_OCR",
            "solution": "OLD_SOLUTION_OCR",
            "difficulty": "L2",
            "question_no": "2",
            "modules": MODULES,
            "knowledge_points": KNOWLEDGE,
        }
        with mock.patch.object(recognize.ai_center, "resolve_task",
                               return_value=_binding()), \
             mock.patch.object(recognize, "OpenAICompatibleProvider", FakeProvider):
            result = await recognize.recognize(
                ["data:image/png;base64,AAAA"], context=context, task="ocr")
        self.assertTrue(result.get("ok"), result)
        question = result["question"]
        self.assertEqual(question["difficulty"], "L5")
        self.assertEqual(question["module_code"], "sequence")
        self.assertEqual(question["knowledge_point_ids"], ["kp_2"])
        self.assertEqual(question["knowledge_names"], {"kp_2": "等比数列"})
        call = FakeProvider.calls[0]
        self.assertEqual(call["reasoning_difficulty"], "L2")
        self.assertNotIn("OLD_ANSWER_OCR", call["user_message"])
        self.assertNotIn("OLD_SOLUTION_OCR", call["user_message"])
        self.assertNotIn('"type": "solution"', call["user_message"])
        self.assertNotIn('"difficulty"', call["user_message"])
        self.assertIn("module_candidates", call["user_message"])
        self.assertIn("knowledge_candidates", call["user_message"])

    async def test_ocr_missing_difficulty_neutral_and_no_candidates_dropped(self) -> None:
        FakeProvider.responses = [_json_response({
            "type": "fill_blank",
            "stem": "计算 $1+1=$______",
            "options": [],
            "answer": "2",
            "solution": "相加得 2。",
            "difficulty": "",
            "module_code": "function_derivative",
            "knowledge_points": ["kp_1"],
            "figures": [],
        })]
        with mock.patch.object(recognize.ai_center, "resolve_task",
                               return_value=_binding()), \
             mock.patch.object(recognize, "OpenAICompatibleProvider", FakeProvider):
            result = await recognize.recognize(
                ["data:image/png;base64,AAAA"], context={"stem": "计算"}, task="ocr")
        self.assertTrue(result.get("ok"), result)
        question = result["question"]
        self.assertEqual(question["difficulty"], "L3")
        self.assertNotIn("module_code", question)
        self.assertNotIn("knowledge_point_ids", question)


class IngestNeutralDefaultsTest(unittest.TestCase):
    def test_ingest_default_difficulty_is_neutral_l3(self) -> None:
        self.assertEqual(intake_text.DEFAULT_DIFFICULTY, "L3")
        document = intake_text._document("题干", [], "", 0)
        self.assertEqual(document["difficulty"], "L3")
        document_passed = intake_text._document("题干", [], "", 0, difficulty="l4")
        self.assertEqual(document_passed["difficulty"], "L4")
        bad = intake_text._document("题干", [], "", 0, difficulty="很难")
        self.assertEqual(bad["difficulty"], "L3")
        self.assertNotIn("拿不准就 L2", vlm_local.QUESTION_PROMPT)
        typed, reason = vlm_local._typed_question({
            "type": "fill_blank", "options": [], "answer": "2",
            "difficulty": "hard",
        })
        self.assertEqual(reason, "")
        self.assertEqual(typed["difficulty"], "L3")

    def test_document_from_ai_carries_metadata(self) -> None:
        document = shared.document_from_ai({
            "type": "single_choice",
            "stem": "题干",
            "options": [{"key": "A", "content": "1"}, {"key": "B", "content": "2"}],
            "answer": "A",
            "difficulty": "L4",
            "module_code": "function_derivative",
            "knowledge_point_ids": ["kp_1"],
            "knowledge_names": {"kp_1": "函数单调性"},
        }, {})
        self.assertEqual(document["difficulty"], "L4")
        self.assertEqual(
            document["extensions"]["org.jiuzhang.editor"]["module_code"],
            "function_derivative")
        self.assertEqual(document["taxonomy"]["knowledge_point_ids"], ["kp_1"])
        self.assertEqual(document["taxonomy"]["knowledge_names"],
                         {"kp_1": "函数单调性"})
        fallback = shared.document_from_ai({
            "type": "fill_blank", "stem": "题干", "options": [], "answer": "2",
        }, {})
        self.assertEqual(fallback["difficulty"], "L3")


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)


if __name__ == "__main__":
    unittest.main(verbosity=2)
