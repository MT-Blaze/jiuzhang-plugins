"""AI 元数据候选目录与难度口径注入回归（2026-12-15）。

- 上下文缺模块/知识点时由 catalog.enrich_context 补齐，且只挑相关 top-N；
- 前端剥掉 module_codes 的候选，后端补回后能按知识点→模块桥表带出模块；
- 难度提示词注入字典的 description + ai_prompt，不再只有四字粗标签。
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
for _path in (OPERATOR_ROOT,):
    if str(_path) not in sys.path:
        sys.path.append(str(_path))
if "jzo_editor_backend" not in sys.modules:
    _pkg = types.ModuleType("jzo_editor_backend")
    _pkg.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = _pkg

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-ai-catalog-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ai.recognition import catalog, fields, recognize  # noqa: E402
from jzo_editor_backend.pending.meta import ai_classify  # noqa: E402

FAKE_CATALOG = {
    "modules": [
        {"code": "function_derivative", "name": "函数与导数"},
        {"code": "set_logic", "name": "集合与常用逻辑用语"},
    ],
    "knowledge_points": [
        {"id": "kp_1", "code": "kp_1", "name": "函数单调性",
         "module_codes": ["function_derivative"]},
        {"id": "kp_2", "code": "kp_2", "name": "集合的含义与表示",
         "module_codes": ["set_logic"]},
    ],
    "difficulties": [
        {"code": "L4", "name": "综合迁移", "description": "跨节或跨知识点",
         "ai_prompt": "判定标准：需串联两个模型。"},
    ],
}


class MetaCatalogTest(unittest.TestCase):
    def test_enrich_fills_missing_candidates(self) -> None:
        ctx = catalog.enrich_context({"stem": "求函数的单调性"}, FAKE_CATALOG)
        self.assertEqual([row["code"] for row in ctx["modules"]],
                         ["function_derivative", "set_logic"])
        self.assertTrue(ctx["knowledge_points"])
        self.assertIn("kp_1", [row["id"] for row in ctx["knowledge_points"]])

    def test_reattaches_module_codes_and_derives_module(self) -> None:
        ctx = catalog.enrich_context({
            "stem": "求函数的单调性",
            "modules": FAKE_CATALOG["modules"],
            "knowledge_points": [{"id": "kp_1", "code": "kp_1", "name": "函数单调性"}],
        }, FAKE_CATALOG)
        self.assertEqual(ctx["knowledge_points"][0]["module_codes"], ["function_derivative"])
        normalized = fields.normalize_ai_fields(
            {"difficulty": "L4", "knowledge_points": ["函数单调性"]},
            {"modules": FAKE_CATALOG["modules"], "knowledge_points": ctx["knowledge_points"]})
        self.assertEqual(normalized["module_code"], "function_derivative")
        self.assertEqual(normalized["knowledge_point_ids"], ["kp_1"])

    def test_difficulty_rubric_is_injected_into_prompts(self) -> None:
        prompt = recognize._solve_system_prompt(FAKE_CATALOG)
        self.assertIn("判定标准：需串联两个模型。", prompt)
        self.assertIn("difficulty_reason", prompt)
        fallback = recognize._system_prompt({})
        self.assertIn("L4 综合迁移", fallback)
        self.assertIn("cross_section=true", fallback)

    def test_difficulty_block_calibrates_against_l4_inflation(self) -> None:
        block = catalog.difficulty_block({})
        self.assertIn("定档校准", block)
        self.assertIn("多数题目应在 L2–L3", block)
        self.assertIn("前置知识不算跨节", block)
        prompt = ai_classify._system_prompt(FAKE_CATALOG)
        for field in ("property_count", "cross_section", "new_definition"):
            self.assertIn(field, prompt)

    def test_chapter_fallback_only_when_no_secondary_candidate(self) -> None:
        rows = [
            {"id": "math.M01", "code": "math.M01", "name": "集合与常用逻辑用语"},
            {"id": "math.M01.S01", "code": "math.M01.S01", "name": "集合"},
        ]
        self.assertEqual([row["code"] for row in catalog.prefer_secondary(rows)],
                         ["math.M01.S01"])
        self.assertEqual([row["code"] for row in catalog.select_knowledge("集合", rows, 10)],
                         ["math.M01.S01"], "有二级标签时不选一级")
        only_chapter = [rows[0]]
        self.assertEqual([row["code"] for row in catalog.select_knowledge("集合", only_chapter, 10)],
                         ["math.M01"], "只有一级标签时才回退一级")
        normalized = fields.normalize_ai_fields(
            {"knowledge_points": ["math.M01"]},
            {"knowledge_points": only_chapter}, [])
        self.assertEqual(normalized["knowledge_point_ids"], ["math.M01"])

    def test_select_knowledge_uses_solution_text(self) -> None:
        rows = [
            {"id": "math.M01", "code": "math.M01", "name": "集合与常用逻辑用语"},
            {"id": "kp_ineq", "code": "kp_ineq", "name": "利用基本不等式求最值"},
            {"id": "kp_trig", "code": "kp_trig", "name": "三角函数的最值与值域"},
            {"id": "kp_asymptote", "code": "kp_asymptote", "name": "函数 y=Asin(ωx+φ)"},
        ]
        picked = catalog.select_knowledge("集合与常用逻辑用语", rows, 10)
        self.assertNotIn("math.M01", [row["id"] for row in picked])
        stem_only = catalog.select_knowledge("求三角函数的最值", rows, 1)
        self.assertEqual(stem_only[0]["id"], "kp_trig")
        with_solution = catalog.select_knowledge(
            "求最小值\n根据基本不等式乘以1法可求解", rows, 1)
        self.assertEqual(with_solution[0]["id"], "kp_ineq")

    def test_leaf_knowledge_points_are_preferred_and_sections_rejected(self) -> None:
        rows = [
            {"id": "math.M01", "code": "math.M01", "name": "集合与常用逻辑用语"},
            {"id": "math.M01.S01", "code": "math.M01.S01", "name": "集合"},
            {"id": "math.M01.S01.K02", "code": "math.M01.S01.K02",
             "name": "集合间的基本关系"},
            {"id": "math.M01.S01.K03", "code": "math.M01.S01.K03",
             "name": "集合的基本运算"},
        ]
        self.assertEqual([row["code"] for row in catalog.prefer_leaf(rows)],
                         ["math.M01.S01.K02", "math.M01.S01.K03"])
        picked = catalog.select_knowledge("集合间的基本关系与运算", rows, 10)
        self.assertEqual([row["code"] for row in picked],
                         ["math.M01.S01.K02", "math.M01.S01.K03"])
        warnings: list[str] = []
        dropped = fields.normalize_ai_fields(
            {"knowledge_points": ["math.M01.S01"]},
            {"knowledge_points": rows}, warnings)
        self.assertEqual(dropped["knowledge_point_ids"], [],
                         "有末级候选时二级标签不再算知识点")
        self.assertTrue(any("不在候选字典" in item for item in warnings))

    def test_missing_knowledge_retries_with_module_leaf_candidates(self) -> None:
        import asyncio
        import json
        from types import SimpleNamespace

        leaves = [
            {"id": "math.M01.S01.K02", "code": "math.M01.S01.K02",
             "name": "集合间的基本关系", "module_codes": ["set_logic"]},
            {"id": "math.M01.S01.K03", "code": "math.M01.S01.K03",
             "name": "集合的基本运算", "module_codes": ["set_logic"]},
            {"id": "math.M01.S02.K01", "code": "math.M01.S02.K01",
             "name": "充分条件与必要条件", "module_codes": ["set_logic"]},
            {"id": "math.M02.S01.K01", "code": "math.M02.S01.K01",
             "name": "不等式的基本性质", "module_codes": ["inequality"]},
        ]
        catalog_data = {
            "modules": [{"code": "set_logic", "name": "集合与常用逻辑用语"}],
            "knowledge_points": leaves,
        }
        captured: list[dict] = []

        class FakeClient:
            async def chat_completion(self, **kwargs):
                captured.append(kwargs)
                return {"content": json.dumps(
                    {"knowledge_points": ["math.M01.S01.K02", "math.M01.S01.K03"]},
                    ensure_ascii=False)}

        ids, names, _tokens = asyncio.run(recognize._fill_missing_knowledge(
            client=FakeClient(), binding=SimpleNamespace(task="solve"),
            catalog_data=catalog_data,
            context={"knowledge_points": [leaves[3]]},
            question={"stem": "设 A⊆B，A∪B={1,2,3}，求参数", "type": "solution"},
            solution="", module_code="set_logic", reasoning_difficulty="L1"))
        self.assertEqual(ids, ["math.M01.S01.K02", "math.M01.S01.K03"])
        self.assertEqual(names["math.M01.S01.K02"], "集合间的基本关系")
        self.assertEqual(len(captured), 1)
        self.assertNotIn("max_tokens", captured[0])
        user_message = captured[0]["user_message"]
        self.assertIn("math.M01.S01.K02", user_message)
        self.assertNotIn("math.M02.S01.K01", user_message,
                         "补问只发已选模块下的末级知识点")

    def test_needs_fill_respects_force(self) -> None:
        doc = {
            "stem": "已知集合 A 与集合 B，求 A∩B",
            "extensions": {"org.jiuzhang.editor": {"module_code": "set_logic"}},
            "taxonomy": {"knowledge_point_ids": ["math.M01.S01.K03"]},
        }
        self.assertFalse(ai_classify._needs_fill(doc))
        self.assertTrue(ai_classify._needs_fill(doc, force=True))

    def test_classify_apply_fields_keeps_unknown_and_fills(self) -> None:
        doc = {"stem": "求函数的单调性", "difficulty": "L3",
               "type": "single_choice", "options": []}
        warnings: list[str] = []
        changed = ai_classify._apply_fields(
            doc, {"difficulty": "L4", "knowledge_points": ["kp_1"]},
            {"modules": FAKE_CATALOG["modules"],
             "knowledge_points": FAKE_CATALOG["knowledge_points"]}, warnings)
        self.assertTrue(changed)
        self.assertEqual(doc["difficulty"], "L4")
        self.assertEqual(doc["extensions"]["org.jiuzhang.editor"]["module_code"],
                         "function_derivative")
        self.assertEqual(doc["taxonomy"]["knowledge_point_ids"], ["kp_1"])
        self.assertEqual(doc["taxonomy"]["knowledge_names"], {"kp_1": "函数单调性"})

    def test_solution_answer_is_extracted_in_same_metadata_call(self) -> None:
        doc = {
            "stem": "已知函数 f(x)=x^2，求 f(1) 的值。",
            "type": "solution", "difficulty": "L1",
            "solution": "由题意得 f(1)=1^2=1，所以答案为 1。",
            "answer": {"kind": "text", "content": "", "final": ""},
            "extensions": {"org.jiuzhang.editor": {"module_code": "function_derivative"}},
            "taxonomy": {"knowledge_point_ids": ["math.M03.S01"]},
        }
        self.assertTrue(ai_classify._needs_fill(doc), "解答题答案空白也要进补全队列")
        prompt = ai_classify._system_prompt(FAKE_CATALOG)
        self.assertIn('"answer"', prompt)
        changed = ai_classify._apply_fields(
            doc, {"answer": "答案：$1$"},
            {"modules": FAKE_CATALOG["modules"],
             "knowledge_points": FAKE_CATALOG["knowledge_points"]}, [])
        self.assertTrue(changed)
        self.assertEqual(doc["answer"]["content"], "$1$")
        self.assertEqual(doc["answer"]["final"], "$1$")
        self.assertEqual(
            doc["extensions"]["org.jiuzhang.editor"]["answer_from"], "ai_solved")
        self.assertFalse(ai_classify._needs_fill(doc), "答案补上后不再重复触发")

    def test_empty_knowledge_points_retries_with_module_scoped_candidates(self) -> None:
        """短题干 top30 候选全落空时，按已选模块下的知识点再问一次补上知识点。"""
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        points = [
            {"id": "kp_fn_%d" % i, "code": "kp_fn_%d" % i,
             "name": "函数单调性应用%d" % i, "module_codes": ["function_derivative"]}
            for i in range(40)
        ]
        points.append({"id": "kp_set", "code": "kp_set", "name": "集合的含义与表示",
                       "module_codes": ["set_logic"]})
        catalog_data = {
            "modules": FAKE_CATALOG["modules"],
            "knowledge_points": points,
            "difficulties": FAKE_CATALOG["difficulties"],
        }
        calls: list[dict] = []

        class FakeClient:
            async def chat_completion(self, **kwargs):
                calls.append(kwargs)
                if len(calls) == 1:
                    return {"content": '{"difficulty":"L3","module_code":"set_logic","knowledge_points":[]}'}
                return {"content": '{"difficulty":"L3","module_code":"set_logic","knowledge_points":["集合的含义与表示"]}'}

        doc = {"stem": "已知集合 A 与集合 B，求 A∩B", "type": "single_choice",
               "difficulty": "L3", "options": []}
        saved: list[dict] = []
        with mock.patch.object(ai_classify, "_save_doc", lambda pid, d: saved.append(d)):
            ok = asyncio.run(ai_classify._classify_one(
                asyncio.Semaphore(1), FakeClient(), SimpleNamespace(task="meta"),
                "sys", catalog_data, "p_test", doc))
        self.assertTrue(ok)
        self.assertEqual(len(calls), 2, "第一轮知识点为空时应按模块范围补问一次")
        self.assertIn("kp_set", calls[1]["user_message"])
        for call in calls:
            self.assertNotIn("max_tokens", call)
        self.assertEqual(doc["taxonomy"]["knowledge_point_ids"], ["kp_set"])
        self.assertEqual(doc["extensions"]["org.jiuzhang.editor"]["module_code"], "set_logic")

    def test_truncated_metadata_output_retries_without_max_tokens(self) -> None:
        """B-069 回归：元数据调用不再硬编码 max_tokens；撞截断时带精简提示重试。"""
        import asyncio
        import json
        from types import SimpleNamespace
        from unittest import mock

        points = [
            {"id": "math.M01.S01.K02", "code": "math.M01.S01.K02",
             "name": "集合间的基本关系", "module_codes": ["set_logic"]},
            {"id": "math.M01.S01.K03", "code": "math.M01.S01.K03",
             "name": "集合的基本运算", "module_codes": ["set_logic"]},
        ]
        catalog_data = {
            "modules": [{"code": "set_logic", "name": "集合与常用逻辑用语"}],
            "knowledge_points": points,
            "difficulties": FAKE_CATALOG["difficulties"],
        }
        calls: list[dict] = []

        class FakeClient:
            async def chat_completion(self, **kwargs):
                calls.append(kwargs)
                if len(calls) == 1:
                    return {"content": '{"difficulty":"L3","module_code":"set_logic",',
                            "finish_reason": "length",
                            "usage": {"prompt_tokens": 10, "completion_tokens": 20}}
                return {"content": json.dumps({
                    "difficulty": "L3",
                    "module_code": "set_logic",
                    "knowledge_points": ["math.M01.S01.K02"],
                }, ensure_ascii=False), "finish_reason": "stop",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 20}}

        doc = {"stem": "已知集合 A 与集合 B，求 A∩B", "type": "single_choice",
               "difficulty": "L3", "options": []}
        with mock.patch.object(ai_classify, "_save_doc", lambda pid, d: None):
            ok = asyncio.run(ai_classify._classify_one(
                asyncio.Semaphore(1), FakeClient(), SimpleNamespace(task="meta"),
                "sys", catalog_data, "p_b069_q2", doc))
        self.assertTrue(ok)
        self.assertEqual(len(calls), 2, "首次被截断必须重试一次")
        for call in calls:
            self.assertNotIn("max_tokens", call)
        self.assertIn("上一轮输出被截断", calls[1]["user_message"])
        self.assertEqual(doc["taxonomy"]["knowledge_point_ids"], ["math.M01.S01.K02"])
        self.assertEqual(doc["taxonomy"]["knowledge_names"],
                         {"math.M01.S01.K02": "集合间的基本关系"})


if __name__ == "__main__":
    unittest.main()
