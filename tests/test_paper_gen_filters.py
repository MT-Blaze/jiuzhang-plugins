"""组卷筛选查询与题篮入篮测试：多词 AND / #题号 / 多条条件 / 教材-章节-知识点 / 题篮 POST。

运行（插件仓根目录，使用底座 .venv 解释器）：
    ../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_paper_gen_filters
"""

from __future__ import annotations

import importlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from tests._bootstrap_paper import BANK_ROOT, load_bank_backend, make_context

BANK = load_bank_backend()
BANK_PKG = "jzo_bankengine_test_backend"
ENGINE_DB = "org.jiuzhang.bank-engine.v2.db"


def bmod(name: str):
    return importlib.import_module(f"{BANK_PKG}.bank_engine.{name}")


runtime = bmod("runtime")
compat_query = bmod("compat_query")
compat_catalog = bmod("compat_catalog")
compat_state = bmod("compat_state")
compat_routes = importlib.import_module(f"{BANK_PKG}.compat_routes")


class FilterAndBasketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name)
        context = make_context("org.jiuzhang.bank-engine", BANK_ROOT, cls.data)
        service = BANK.create(context)
        service.start()
        cls.db_path = cls.data / "banks" / ENGINE_DB
        cls._seed()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    @classmethod
    def _seed(cls) -> None:
        con = sqlite3.connect(cls.db_path)
        try:
            subject_id = int(con.execute("SELECT id FROM dict_subjects ORDER BY id LIMIT 1").fetchone()[0])
            grade_id = int(con.execute("SELECT id FROM dict_grades WHERE name = '高一'").fetchone()[0])
            exam_type_id = int(con.execute("SELECT id FROM dict_exam_types ORDER BY id LIMIT 1").fetchone()[0])
            module_id = int(con.execute("SELECT id FROM dim_modules ORDER BY id LIMIT 1").fetchone()[0])
            con.execute(
                "INSERT INTO dim_textbook_versions (id, name, code, sort_order, publisher, subject_id) "
                "VALUES (990001, '测试版', 'test_version', 0, '测试社', ?)", (subject_id,))
            con.execute(
                "INSERT INTO dim_textbooks (id, name, code, sort_order, publisher, subject_id, grade_id, "
                "version_id, volume_name) VALUES (990001, '测试版必修一', 'test_book', 0, '测试社', ?, ?, 990001, '必修一')",
                (subject_id, grade_id))
            con.execute(
                "INSERT INTO dim_textbooks (id, name, code, sort_order, publisher, subject_id, grade_id, "
                "version_id, volume_name) VALUES (990002, '测试版必修二', 'test_book2', 1, '测试社', ?, ?, 990001, '必修二')",
                (subject_id, grade_id))
            con.executemany(
                "INSERT INTO dim_textbook_chapters (id, name, code, sort_order, textbook_id, parent_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(990001, "第一章 数列", "t_ch1", 1, 990001, None),
                 (990002, "第一节 等比数列", "t_ch1_1", 1, 990001, 990001),
                 (990003, "第二章 函数", "t_ch2", 2, 990002, None)])
            con.executemany(
                "INSERT INTO dim_knowledge_points (id, code, name, sort_order, subject_id, parent_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(990010, "kp_hier_root", "函数与运算", 0, subject_id, None),
                 (990001, "kp_seq", "等比数列", 1, subject_id, None),
                 (990002, "kp_func", "函数单调性", 2, subject_id, 990010),
                 (990003, "kp_calc", "基础运算", 3, subject_id, 990002)])
            con.executemany(
                "INSERT INTO chapter_knowledge_map (chapter_id, knowledge_point_id, sort_order) VALUES (?, ?, ?)",
                [(990002, 990001, 0), (990003, 990002, 0), (990003, 990003, 0)])
            con.executemany(
                "INSERT INTO exams (id, name, year, exam_type_id, grade_id, subject_id, file_name) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(990001, "2026 届测试联考数学", 2026, exam_type_id, grade_id, subject_id, "联考.pdf"),
                 (990002, "周测卷", 2026, exam_type_id, grade_id, subject_id, "周测.pdf")])
            fixtures = [
                ("q_f0000001", "s_f0000001", 1, 990001, 1,
                 "已知等比数列 $a_n$ 的通项公式，求首项",
                 "choice", "B", "由通项公式得首项",
                 [(990001, 0)], 990001, "12", "数列"),
                ("q_f0000002", "s_f0000002", 4, 990002, 2,
                 "求函数 $f(x)$ 的单调区间", "text", "递增", "求导判断单调性",
                 [(990002, 0)], None, None, None),
                ("q_f0000003", "s_f0000003", 3, 990003, 3,
                 "计算 $1+1$", "text", "2", "直接相加",
                 [(990003, 0)], 990002, "3", None),
                ("q_f0000004", "s_f0000004", 2, 990001, 4,
                 "等比数列的性质，下列判断正确的是", "choice", "AC", "由等比数列性质可判断",
                 [(990001, 0)], 990001, "7", "等比"),
                ("q_f0000005", "s_f0000005", 3, 990002, 5,
                 "函数 $y=x$ 的图像", "text", "x", "一次函数图像",
                 [(990002, 0)], None, None, None),
            ]
            for qid, sid, fmt, kp, diff, stem, answer_kind, answer_content, solution, _, exam_id, qno, tag in fixtures:
                con.execute(
                    "INSERT INTO stems (id, subject_id, stem, format_id, module_id) VALUES (?, ?, ?, ?, ?)",
                    (sid, subject_id, stem, fmt, module_id if qid == "q_f0000002" else None))
                con.execute(
                    "INSERT INTO questions (id, stem_id, ordinal, prompt, difficulty_id, quality_id, status) "
                    "VALUES (?, ?, 1, '', 3, 1, 'published')", (qid, sid))
                con.execute(
                    "INSERT INTO question_answers (question_id, answer_kind, answer_content, is_primary) "
                    "VALUES (?, ?, ?, 1)", (qid, answer_kind, answer_content))
                con.execute(
                    "INSERT INTO question_solutions (question_id, content, is_primary) VALUES (?, ?, 1)",
                    (qid, solution))
                con.execute(
                    "INSERT INTO question_knowledge_map (question_id, knowledge_point_id) VALUES (?, ?)",
                    (qid, kp))
                con.execute(
                    "INSERT INTO question_extensions (question_id, namespace, ext_key, ext_type, ext_value) "
                    "VALUES (?, 'org.jiuzhang.core-bank.grade', 'grade', 'str', '高一')", (qid,))
                if exam_id:
                    con.execute(
                        "INSERT INTO stem_exams (stem_id, exam_id, question_no) VALUES (?, ?, ?)",
                        (sid, exam_id, qno))
                if tag:
                    con.execute(
                        "INSERT INTO question_extensions (question_id, namespace, ext_key, ext_type, ext_value) "
                        "VALUES (?, 'org.jiuzhang.core-bank.tags', 'tags.0', 'str', ?)", (qid, tag))
                if fmt in (1, 2):
                    for idx, key in enumerate(("A", "B", "C", "D")):
                        con.execute(
                            "INSERT INTO stem_options (stem_id, option_label, content, is_correct, sort_order) "
                            "VALUES (?, ?, ?, ?, ?)",
                            (sid, key, "选项" + key,
                             1 if key in answer_content else 0, idx))
            con.commit()
        finally:
            con.close()

    def ids(self, **filters):
        items, total = compat_query.list_questions(page_size=50, **filters)
        self.assertEqual(total, len(items))
        return sorted(item["id"] for item in items)

    def test_01_keyword_and_and_number_search(self) -> None:
        self.assertEqual(self.ids(search="等比 性质"), ["q_f0000004"])
        self.assertEqual(self.ids(search="等比 不存在"), [])
        self.assertEqual(self.ids(search="#12"), ["q_f0000001"])
        self.assertEqual(self.ids(search="#3"), ["q_f0000003"])
        self.assertIn("q_f0000001", self.ids(search="q_f0000001"))
        # 多词分布在题干 + 解析 + 答案 + 来源、标签
        self.assertEqual(self.ids(search="通项 首项"), ["q_f0000001"])
        self.assertIn("q_f0000001", self.ids(search="联考"))
        self.assertIn("q_f0000004", self.ids(search="等比"))

    def test_02_textbook_chapter_topic_filters(self) -> None:
        self.assertEqual(self.ids(topic="kp_seq"), ["q_f0000001", "q_f0000004"])
        self.assertEqual(self.ids(topic="等比数列"), ["q_f0000001", "q_f0000004"])
        self.assertEqual(self.ids(topic="990001"), ["q_f0000001", "q_f0000004"])
        # 章包含子节：第一章下挂等比数列知识点
        self.assertEqual(self.ids(chapter="990001"), ["q_f0000001", "q_f0000004"])
        self.assertEqual(self.ids(chapter="第一章 数列"), ["q_f0000001", "q_f0000004"])
        self.assertEqual(self.ids(textbook="990001"), ["q_f0000001", "q_f0000004"])
        self.assertEqual(self.ids(textbook="测试版必修一"), ["q_f0000001", "q_f0000004"])
        self.assertEqual(self.ids(textbook="990002"), ["q_f0000002", "q_f0000003", "q_f0000005"])
        self.assertEqual(self.ids(chapter="990003"), ["q_f0000002", "q_f0000003", "q_f0000005"])
        # 交集：第一章 × 函数单调性 = 空
        self.assertEqual(self.ids(chapter="990001", topic="kp_func"), [])
        # 旧 tp_ 考点 id 不再命中
        self.assertEqual(self.ids(topic="tp_kx12345678"), [])

    def test_02b_topic_parent_includes_children(self) -> None:
        # 三层树：函数与运算(990010) → 函数单调性(990002) → 基础运算(990003)
        # 选任一层级均命中其下所有关联题目；父级不命中无关分支（等比数列）。
        hierarchy = ["q_f0000002", "q_f0000003", "q_f0000005"]
        self.assertEqual(self.ids(topic="kp_hier_root"), hierarchy)
        self.assertEqual(self.ids(topic="函数与运算"), hierarchy)
        self.assertEqual(self.ids(topic="990010"), hierarchy)
        self.assertEqual(self.ids(topic="kp_func"), hierarchy)
        self.assertEqual(self.ids(topic="990002"), hierarchy)
        self.assertEqual(self.ids(topic="kp_calc"), ["q_f0000003"])
        self.assertEqual(self.ids(topic="基础运算"), ["q_f0000003"])
        self.assertEqual(self.ids(topic="990003"), ["q_f0000003"])
        # 与章节取交集：章节 990003 挂 990002 / 990003，再按父级知识点筛仍命中；
        # 第一章 990001 只挂等比数列，与函数树父级无交集。
        self.assertEqual(self.ids(chapter="990003", topic="kp_hier_root"), hierarchy)
        self.assertEqual(self.ids(chapter="990001", topic="kp_hier_root"), [])

    def test_03_type_difficulty_grade_module_filters(self) -> None:
        self.assertEqual(self.ids(question_type="single_choice"), ["q_f0000001"])
        self.assertEqual(self.ids(question_type="multiple_choice"), ["q_f0000004"])
        self.assertEqual(self.ids(question_type="fill_blank"), ["q_f0000003", "q_f0000005"])
        self.assertEqual(self.ids(difficulty="L3"), ["q_f0000001", "q_f0000002", "q_f0000003", "q_f0000004", "q_f0000005"])
        self.assertEqual(self.ids(difficulty="L1"), [])
        self.assertEqual(self.ids(grade="高一"), ["q_f0000001", "q_f0000002", "q_f0000003", "q_f0000004", "q_f0000005"])
        self.assertEqual(self.ids(grade="高二"), [])
        self.assertEqual(self.ids(module="", module_id=None), ["q_f0000001", "q_f0000002", "q_f0000003", "q_f0000004", "q_f0000005"])
        self.assertEqual(len(self.ids(module_id=int(sqlite3.connect(self.db_path).execute(
            "SELECT module_id FROM stems WHERE id='s_f0000002'").fetchone()[0]))), 1)

    def test_04_multiple_keyword_rules(self) -> None:
        self.assertEqual(self.ids(rules="stem~include~等比"), ["q_f0000001", "q_f0000004"])
        self.assertEqual(self.ids(rules="stem~exclude~等比"), ["q_f0000002", "q_f0000003", "q_f0000005"])
        self.assertEqual(self.ids(rules="answer~include~AC"), ["q_f0000004"])
        self.assertEqual(self.ids(rules="solution~include~求导"), ["q_f0000002"])
        self.assertEqual(self.ids(rules="source~include~周测"), ["q_f0000003"])
        self.assertEqual(self.ids(rules="tags~include~数列"), ["q_f0000001"])
        self.assertEqual(self.ids(rules="stem~include~等比\nsolution~include~性质"), ["q_f0000004"])
        self.assertEqual(self.ids(search="等比", rules="stem~exclude~性质"), ["q_f0000001"])
        with self.assertRaises(ValueError):
            compat_query.parse_rules("\n".join(["stem~include~a"] * 9))
        with self.assertRaises(ValueError):
            compat_query.parse_rules("badfield~include~x")
        with self.assertRaises(ValueError):
            compat_query.parse_rules("stem~maybe~x")

    def test_05_catalog_tree(self) -> None:
        catalog = compat_catalog.paper_catalog()
        self.assertTrue(any(book["id"] == 990001 for book in catalog["textbooks"]))
        book = next(book for book in catalog["textbooks"] if book["id"] == 990001)
        self.assertEqual(book["grade_name"], "高一")
        self.assertEqual(book["version_name"], "测试版")
        chapters = [row for row in catalog["chapters"] if row["textbook_id"] == 990001]
        self.assertEqual({row["id"] for row in chapters}, {990001, 990002})
        link = [row for row in catalog["chapter_knowledge"] if row["chapter_id"] == 990002]
        self.assertEqual(link[0]["point_id"], 990001)
        self.assertTrue(any(row["code"] == "kp_seq" for row in catalog["knowledge"]))
        points = {row["code"]: row for row in catalog["knowledge"]}
        self.assertIsNone(points["kp_hier_root"]["parent_id"])
        self.assertEqual(points["kp_func"]["parent_id"], 990010)
        self.assertEqual(points["kp_calc"]["parent_id"], 990002)
        self.assertIn("single_choice", {row["value"] for row in catalog["types"]})
        self.assertEqual({row["value"] for row in catalog["difficulties"]}, {"L1", "L2", "L3", "L4", "L5"})
        self.assertTrue(any(row["value"] == "高一" for row in catalog["grades"]))

    def test_06_basket_add_endpoint_and_expand(self) -> None:
        result = compat_routes.add_basket_item({"question_id": "q_f0000001", "plugin_id": "org.jiuzhang.paper-gen"})
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["plugin_id"], "org.jiuzhang.paper-gen")
        # 重复入篮幂等
        again = compat_routes.add_basket_item({"question_id": "q_f0000001"})
        self.assertEqual(again["total"], 1)
        second = compat_routes.add_basket_item({"question_id": "q_f0000002"})
        self.assertEqual(second["total"], 2)
        listed = compat_routes.read_basket(expand=True)
        self.assertEqual(listed["total"], 2)
        self.assertEqual(listed["items"][0]["question"]["id"], "q_f0000001")
        self.assertEqual(listed["items"][1]["question"]["id"], "q_f0000002")
        self.assertEqual(listed["items"][0]["question"]["stem"], "已知等比数列 $a_n$ 的通项公式，求首项")
        self.assertEqual(compat_routes.delete_basket_item("q_f0000001")["total"], 1)
        self.assertEqual(compat_routes.clear_basket()["total"], 0)
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as caught:
            compat_routes.add_basket_item({"question_id": "bad id"})
        self.assertEqual(caught.exception.status_code, 400)
        with self.assertRaises(HTTPException) as caught:
            compat_routes.add_basket_item({"question_id": "q_missing_0001"})
        self.assertEqual(caught.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
