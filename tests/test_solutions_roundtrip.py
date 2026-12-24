"""一题多解端到端：契约文档 → 引擎库多行 → 兼容面读回 → 旧客户端补丁 → 查重合并。

覆盖：
1. 单解题输出与旧版逐字一致（无 solutions 键，question_solutions 一行主解）；
2. 多解题全部落库（title / is_primary / sort_order 保序），读回带全部解析；
3. 旧客户端只传 solution 更新多解题：只改主解正文，其余解法不丢；
4. 显式传 solutions 更新：可换标题、换主解、清空；
5. 查重合并：保留项多解时，副本解析按新解法条目并入，不压成单个字符串；
6. 引擎直写（entry.prepare_question）也能把 solutions 落成多行。

运行：.venv/Scripts/python.exe -m unittest tests.test_solutions_roundtrip -v
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, compat_dedupe, compat_doc, compat_store, dao_base, entry, paths, runtime, writer

from tests._bootstrap import SCHEMA  # noqa: E402


def _base(qid: str, **overrides) -> dict:
    doc = {
        "schema_version": "3.2",
        "id": qid,
        "type": "solution",
        "stem_key": "s_" + qid[2:],
        "prompt": "",
        "ordinal": 1,
        "stem": "已知 $x^2-3x+2=0$，求 $x$ 的所有解。",
        "difficulty": "L1",
    }
    doc.update(overrides)
    return doc


class _EngineCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="solutions-"))
        runtime.configure(workspace_data_dir=self.tmp)
        builder.build_engine(schema=SCHEMA)
        self.db_path = paths.engine_db_path()
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        runtime.reset()
        shutil.rmtree(self.tmp, True)

    def _rows(self, qid: str) -> list[sqlite3.Row]:
        conn = dao_base.connect()
        try:
            return list(conn.execute(
                "SELECT title, content, is_primary, sort_order FROM question_solutions "
                "WHERE question_id = ? ORDER BY sort_order, id", (qid,)))
        finally:
            conn.close()


class SolutionsRoundTripTest(_EngineCase):
    def test_01_single_solution_keeps_legacy_shape(self) -> None:
        doc = _base("q_sol_single0001", solution="移项得 $(x-1)(x-2)=0$，故 $x=1$ 或 $2$。")
        created = compat_store.create_question(doc)
        self.assertTrue(created["solution"])
        self.assertNotIn("solutions", created, "单解输出不得多出 solutions 键")
        rows = self._rows("q_sol_single0001")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content"], created["solution"])
        self.assertIsNone(rows[0]["title"])
        self.assertEqual(int(rows[0]["is_primary"]), 1)
        self.assertEqual(int(rows[0]["sort_order"]), 0)
        loaded = compat_store.get_question("q_sol_single0001")
        self.assertEqual(loaded["solution"], created["solution"])
        self.assertNotIn("solutions", loaded)

    def test_02_multi_solutions_roundtrip_order_title_primary(self) -> None:
        doc = _base("q_sol_multi00001", solutions=[
            {"title": "解法二", "content": "因式分解：$(x-1)(x-2)=0$。", "is_primary": False},
            {"title": "解法一", "content": "求根公式：$x=1$ 或 $x=2$。", "is_primary": True},
            {"title": "解法三", "content": "配方法：$(x-\\frac{3}{2})^2=\\frac{1}{4}$。",
             "is_primary": False},
        ])
        created = compat_store.create_question(doc)
        self.assertEqual(created["solution"], "求根公式：$x=1$ 或 $x=2$。")
        self.assertEqual([item["title"] for item in created["solutions"]],
                         ["解法二", "解法一", "解法三"],
                         "数组顺序即 sort_order，不因主解位置重排")
        self.assertEqual([item["is_primary"] for item in created["solutions"]],
                         [False, True, False])
        rows = self._rows("q_sol_multi00001")
        self.assertEqual([row["title"] for row in rows],
                         ["解法二", "解法一", "解法三"])
        self.assertEqual([int(row["is_primary"]) for row in rows], [0, 1, 0])
        self.assertEqual([int(row["sort_order"]) for row in rows], [0, 1, 2])

        loaded = compat_store.get_question("q_sol_multi00001")
        self.assertEqual(loaded["solution"], "求根公式：$x=1$ 或 $x=2$。")
        self.assertEqual(len(loaded["solutions"]), 3)
        self.assertEqual([item["is_primary"] for item in loaded["solutions"]],
                         [False, True, False])
        # 读回的文档仍能过契约校验（solution 与主解一致）。
        from jzo_plugin_sdk import questions as sdk_questions
        sdk_questions.validate_question(loaded)

    def test_03_legacy_client_updating_solution_keeps_other_solutions(self) -> None:
        compat_store.create_question(_base("q_sol_legacy0001", solutions=[
            {"title": "解法一", "content": "原主解。", "is_primary": True},
            {"title": "解法二", "content": "第二解。", "is_primary": False},
        ]))
        updated = compat_store.update_question(
            "q_sol_legacy0001", {"solution": "旧客户端改的主解。"})
        self.assertEqual(updated["solution"], "旧客户端改的主解。")
        self.assertEqual([item["title"] for item in updated["solutions"]],
                         ["解法一", "解法二"])
        self.assertEqual(updated["solutions"][0]["content"], "旧客户端改的主解。")
        self.assertEqual(updated["solutions"][1]["content"], "第二解。")

    def test_04_explicit_solutions_patch_can_reorder_and_clear(self) -> None:
        compat_store.create_question(_base("q_sol_patch00001", solutions=[
            {"title": "甲", "content": "第一解", "is_primary": True},
            {"title": "乙", "content": "第二解", "is_primary": False},
        ]))
        updated = compat_store.update_question("q_sol_patch00001", {
            "solutions": [
                {"title": "乙改", "content": "第二解", "is_primary": True},
                {"content": "第一解", "is_primary": False},
            ]
        })
        self.assertEqual(updated["solution"], "第二解")
        self.assertEqual([item.get("title") for item in updated["solutions"]], ["乙改", None])
        self.assertEqual([item["is_primary"] for item in updated["solutions"]], [True, False])

        cleared = compat_store.update_question("q_sol_patch00001", {"solutions": []})
        self.assertNotIn("solutions", cleared)
        self.assertNotIn("solution", cleared)
        self.assertEqual(self._rows("q_sol_patch00001"), [])

    def test_05_dedupe_merge_appends_structured_solution(self) -> None:
        compat_store.create_question(_base("q_sol_dedupe001", solutions=[
            {"title": "解法一", "content": "主解 A。", "is_primary": True},
            {"title": "解法二", "content": "次解 B。", "is_primary": False},
        ]))
        compat_store.create_question(_base("q_sol_dedupe002", solution="副本新解 C。"))
        report = compat_dedupe.merge_questions(
            "q_sol_dedupe001", ["q_sol_dedupe002"])
        self.assertEqual(report["solution_appended_from"], ["q_sol_dedupe002"])
        kept = compat_store.get_question("q_sol_dedupe001")
        self.assertEqual(kept["solution"], "主解 A。")
        self.assertEqual([item["content"] for item in kept["solutions"]],
                         ["主解 A。", "次解 B。", "副本新解 C。"])
        self.assertEqual(kept["solutions"][2]["title"], "解法三")
        self.assertEqual(kept["solutions"][2]["is_primary"], False)

    def test_06_engine_direct_write_accepts_solutions(self) -> None:
        doc = _base("q_sol_engine0001", solutions=[
            {"title": "解法一", "content": "直接引擎主解。", "is_primary": True},
            {"title": "解法二", "content": "直接引擎次解。", "is_primary": False},
        ])
        conn = dao_base.connect()
        try:
            prepared = entry.prepare_question(conn, doc)
            self.assertEqual(len(prepared.solutions), 2)
            self.assertEqual(prepared.solution, "直接引擎主解。")
            writer.create_question(conn, prepared, question_id=doc["id"])
        finally:
            conn.close()
        rows = self._rows("q_sol_engine0001")
        self.assertEqual([(row["title"], row["content"], int(row["is_primary"]))
                          for row in rows], [
            ("解法一", "直接引擎主解。", 1),
            ("解法二", "直接引擎次解。", 0),
        ])


if __name__ == "__main__":
    unittest.main()
