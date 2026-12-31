"""题库引擎 v26 契约测试：42 张业务表、全量种子、自动建库与无 JSON 的 DAO。

守的底线：
1. 自动建库后计数与沙盒验收库一致，integrity / foreign_key 双绿；
2. 按知识点查题只走「单驱动表 + 分片回表」，能完整装配整题；
3. 新代码无 ``import json``，单文件 ≤550 行正常、551–1000 行只记一笔、>1000 行判红
   （2026-12-06 主公裁决，口径同根 AGENTS.md 铁律四）。

运行：``.venv/Scripts/python.exe -m unittest tests.test_bank_engine_v2``
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, compat_api, dao_base, models, runtime, service
from backend.bank_engine import paths as engine_paths
from backend.bank_engine.seeding import EXPECTED_COUNTS
from backend.bank_engine.writer import EntryRejected

from tests._bootstrap import OPERATOR_ROOT, PLUGIN_ROOT, PLUGIN_SOURCE_DIR, SCHEMA  # noqa: E402

ROOT = OPERATOR_ROOT
ENGINE_DIR = PLUGIN_ROOT / "backend" / "bank_engine"
BUILD_SCRIPT = PLUGIN_ROOT / "dev" / "scripts" / "build_bank_engine.py"
SAMPLE_QUESTION = "q_test0001"
SAMPLE_STEM = "s_test0001"
SAMPLE_POINT = 9001


def _insert_knowledge_point(conn: sqlite3.Connection) -> None:
    """v21 起知识点种子作废（空表），读路径用例自带一个知识点夹具。"""
    conn.execute(
        "INSERT OR IGNORE INTO dim_knowledge_points "
        "(id, code, name, sort_order, subject_id, parent_id) "
        "VALUES (?, 'math_function', '函数', 1, 2, NULL)",
        (SAMPLE_POINT,),
    )


def _insert_sample(conn: sqlite3.Connection) -> None:
    # v18 两层模型：题干/选项挂 stems，问法级属性挂 questions；卷关系走 stem_exams。
    conn.execute(
        "INSERT INTO stems (id, subject_id, stem, format_id) VALUES (?, 2, ?, 1)",
        (SAMPLE_STEM, "已知集合 $A=\\{1,2\\}$，判断 1 与 A 的关系。"),
    )
    conn.executemany(
        "INSERT INTO stem_options (stem_id, option_label, content, is_correct) "
        "VALUES (?, ?, ?, ?)",
        [
            (SAMPLE_STEM, "A", "$1\\in A$", 1),
            (SAMPLE_STEM, "B", "$1\\notin A$", 0),
        ],
    )
    conn.execute(
        "INSERT INTO questions (id, stem_id, ordinal, prompt, difficulty_id, quality_id) "
        "VALUES (?, ?, 1, ?, 2, 2)",
        (SAMPLE_QUESTION, SAMPLE_STEM, "（1）判断 $1$ 与 $A$ 的关系。"),
    )
    conn.execute(
        "INSERT INTO question_answers (question_id, answer_content, is_primary) VALUES (?, ?, 1)",
        (SAMPLE_QUESTION, "A"),
    )
    conn.execute(
        "INSERT INTO question_solutions (question_id, content, is_primary) VALUES (?, ?, 1)",
        (SAMPLE_QUESTION, "由集合列举法直接读出。"),
    )
    conn.execute(
        "INSERT INTO question_remarks (question_id, remark) VALUES (?, ?)",
        (SAMPLE_QUESTION, "概念辨析题"),
    )
    conn.execute(
        "INSERT INTO question_supplements (question_id, namespace, field_key, field_value) "
        "VALUES (?, '思路', '主线', '先看元素是否在列举集合中')",
        (SAMPLE_QUESTION,),
    )
    conn.execute(
        "INSERT INTO dict_exam_orgs (id, name, org_type, school_id) "
        "VALUES (9001, '沙盒联调卷', '其他', NULL)"
    )
    conn.execute(
        "INSERT INTO exams "
        "(id, name, year, region_id, exam_org_id, exam_level_id, month, exam_type_id, "
        "mock_round, grade_id, semester, subject_id) "
        "VALUES (9001, '沙盒联调卷', 2026, 1, 9001, 7, NULL, 8, NULL, 12, NULL, 2)"
    )
    conn.executemany(
        "INSERT INTO exam_school_map (exam_id, school_id) VALUES (9001, ?)",
        [(1,), (2,)],
    )
    conn.execute(
        "INSERT INTO stem_exams (stem_id, exam_id, question_no) VALUES (?, 9001, '1')",
        (SAMPLE_STEM,),
    )
    _insert_knowledge_point(conn)
    conn.execute(
        "INSERT INTO question_knowledge_map (question_id, knowledge_point_id) VALUES (?, ?)",
        (SAMPLE_QUESTION, SAMPLE_POINT),
    )
    conn.commit()


class EngineBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="engine-v2-"))
        cls.db_path = cls.tmp / "nested" / "engine.v2.db"
        cls.report = builder.build_engine(db_path=cls.db_path, schema=SCHEMA)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    def test_build_reports_all_expected_counts(self) -> None:
        self.assertTrue(self.report.created)
        self.assertEqual(self.report.counts, EXPECTED_COUNTS)
        # v21：教材抓来的知识点种子整体作废，知识点与章节映射桥表恒为 0 行。
        self.assertEqual(self.report.counts["dim_knowledge_points"], 0)
        self.assertEqual(self.report.counts["dim_textbook_chapters"], 3519)
        # v25：出厂 347 行基线 + 89 所百强中学（2026-12-07 并入建库种子）。
        self.assertEqual(self.report.counts["dim_schools"], EXPECTED_COUNTS["dim_schools"])
        # v22：370 行省 / 地 / 宏观 + 2844 行县级行政区划。
        self.assertEqual(self.report.counts["dim_regions"], 3214)
        # v26：考点/考向字典四张表已删，不再有计数项。
        self.assertNotIn("dim_exam_points", self.report.counts)
        self.assertNotIn("knowledge_exam_map", self.report.counts)
        self.assertNotIn("exam_focus_nodes", self.report.counts)
        self.assertEqual(self.report.counts["chapter_knowledge_map"], 0)
        self.assertEqual(self.report.counts["dict_exam_levels"], 7)
        self.assertEqual(self.report.counts["dict_exam_types"], 11)
        self.assertEqual(self.report.counts["dict_exam_orgs"], 1)
        self.assertEqual(self.report.counts["dim_modules"], 10)
        self.assertEqual(self.report.counts["exams"], 1)

    def test_difficulty_dictionary_is_five_levels(self) -> None:
        dictionaries = service.dictionaries(db_path=self.db_path)
        self.assertEqual(
            {item.level: item.code for item in dictionaries.difficulties},
            {1: "L1", 2: "L2", 3: "L3", 4: "L4", 5: "L5"},
        )

    def test_question_type_dictionary_is_five_in_order(self) -> None:
        dictionaries = service.dictionaries(db_path=self.db_path)
        self.assertEqual(
            [(item.code, item.name) for item in dictionaries.question_types],
            [
                ("single_choice", "单选题"),
                ("multiple_choice", "多选题"),
                ("fill_blank", "填空题"),
                ("solution", "解答题"),
                ("proof", "证明题"),
            ],
        )
        self.assertEqual(self.report.counts["exam_school_map"], 2)

    def test_region_dictionary_feeds_meta_search(self) -> None:
        regions = service.regions(db_path=self.db_path)
        self.assertEqual(len(regions), 3214)
        hits = service.regions(keyword="哈尔滨", db_path=self.db_path)
        self.assertTrue(hits, "参考地区要支持按关键字模糊查")
        self.assertTrue(all("哈尔滨" in item.name for item in hits))
        provinces = service.regions(level=1, db_path=self.db_path)
        self.assertEqual(len(provinces), 34)
        macro = service.regions(level=0, db_path=self.db_path)
        self.assertEqual({item.name for item in macro}, {"全国", "东三省"})
        # v22：县级也进字典，老师按「肇州县」能直接搜到。
        counties = service.regions(level=3, keyword="肇州", db_path=self.db_path)
        self.assertEqual([(item.code, item.name) for item in counties], [("230621", "肇州县")])

    def test_regions_are_two_levels_and_schools_are_linked(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            levels = dict(
                conn.execute(
                    "SELECT level, COUNT(*) FROM dim_regions GROUP BY level"
                ).fetchall()
            )
            self.assertEqual(levels, {0: 2, 1: 34, 2: 334, 3: 2844})
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM dim_schools WHERE region_id IS NULL"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM dim_schools s JOIN dim_regions r "
                    "ON r.id = s.region_id WHERE s.region = '黑龙江哈尔滨' "
                    "AND r.name = '哈尔滨' AND r.level = 2"
                ).fetchone()[0],
                22,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM dim_schools s JOIN dim_regions r "
                    "ON r.id = s.region_id WHERE s.name = '梅河口市第五中学' "
                    "AND r.code = '220581' AND r.name = '梅河口市'"
                ).fetchone()[0],
                1,
            )
        finally:
            conn.close()

    def test_existing_database_is_reused(self) -> None:
        again = builder.build_engine(db_path=self.db_path, schema=SCHEMA)
        self.assertFalse(again.created)
        self.assertEqual(again.counts, EXPECTED_COUNTS)

    def test_status_reports_integrity_and_foreign_keys(self) -> None:
        report = service.status(self.db_path)
        self.assertEqual(report.schema_version, engine_paths.SCHEMA_VERSION)
        self.assertEqual(report.integrity, "unchecked",
                         "首屏 status 不再同步跑 PRAGMA integrity_check")
        self.assertFalse(report.integrity_checked)
        # 42 张业务表 + stems_fts 虚表与 4 张影子表。
        self.assertEqual(report.table_count, 47)
        deep = service.check_integrity(self.db_path)
        self.assertEqual(deep["integrity"], "ok")
        self.assertEqual(deep["foreign_key_violations"], 0)
        self.assertTrue(deep["integrity_checked"])

    def test_missing_database_is_built_on_demand(self) -> None:
        fresh = self.tmp / "on-demand.v2.db"
        report = service.status(fresh)
        self.assertTrue(fresh.is_file())
        self.assertEqual(report.schema_version, engine_paths.SCHEMA_VERSION)
        self.assertEqual(report.counts["dim_knowledge_points"], 0)

    def test_concurrent_first_connect_builds_once_without_lock_error(self) -> None:
        # 空库首启并发读（看板/编辑器同开）：懒建库须串行，不得 database is locked。
        from concurrent.futures import ThreadPoolExecutor

        from backend.bank_engine import dao_base

        fresh = self.tmp / "concurrent-first.v2.db"

        def open_read() -> None:
            conn = dao_base.connect(fresh)
            try:
                conn.execute("SELECT COUNT(*) FROM dict_subjects").fetchone()
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: open_read(), range(8)))
        self.assertTrue(fresh.is_file())
        conn = dao_base.connect(fresh)
        try:
            mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
        finally:
            conn.close()
        self.assertEqual(mode.lower(), "wal")


class EngineDaoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="engine-dao-"))
        cls.db_path = cls.tmp / "engine.v2.db"
        builder.build_engine(db_path=cls.db_path, schema=SCHEMA)
        conn = sqlite3.connect(cls.db_path)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            _insert_sample(conn)
        finally:
            conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    def test_connection_keeps_temp_tables_in_memory(self) -> None:
        # 系统 TEMP 被安全软件钉住的机器上，SQLite 开临时文件会 CANTOPEN；
        # 写入带触发器的 questions 时直接 500（B-038 存入主库失败）。连接一律走内存临时库。
        conn = dao_base.connect(self.db_path)
        try:
            self.assertEqual(int(conn.execute("PRAGMA temp_store").fetchone()[0]), 2)
        finally:
            conn.close()

    def test_questions_by_knowledge_point(self) -> None:
        page = service.questions_of_point(SAMPLE_POINT, db_path=self.db_path)
        self.assertEqual(page.total, 1)
        self.assertEqual(page.items[0].id, SAMPLE_QUESTION)

    def test_question_assembly_is_complete(self) -> None:
        record = service.question(SAMPLE_QUESTION, db_path=self.db_path)
        self.assertIsNotNone(record)
        assert record is not None
        # 两层模型：问法级字段在 questions，题干/题型从 stems 继承。
        self.assertEqual(record.stem_id, SAMPLE_STEM)
        self.assertEqual(record.ordinal, 1)
        self.assertEqual(record.prompt, "（1）判断 $1$ 与 $A$ 的关系。")
        self.assertEqual(record.usage_count, 0)
        self.assertEqual(record.subject_id, 2)
        self.assertEqual(record.question_type, "single_choice")
        self.assertEqual(len(record.options), 2)
        self.assertTrue(record.options[0].is_correct)
        self.assertEqual(record.answers[0].content, "A")
        self.assertEqual(record.solutions[0].content, "由集合列举法直接读出。")
        self.assertEqual(record.remarks, ("概念辨析题",))
        self.assertEqual(record.supplements[0].namespace, "思路")
        self.assertEqual(record.exams[0].exam_org_name, "沙盒联调卷")
        self.assertEqual(record.exams[0].exam_type, "开学考")
        self.assertEqual(record.exams[0].display_name, "沙盒联调卷",
                         "卷名就是库里存的那一个，不再按元数据现拼")
        self.assertEqual(record.exams[0].school_ids, (1, 2))
        self.assertEqual(record.exams[0].school_names[0], "黑山县第二高级中学")
        self.assertEqual(record.exams[0].question_no, "1")
        self.assertNotIn("score", models.QuestionExam.__dataclass_fields__)
        self.assertEqual(record.knowledge_points[0].id, SAMPLE_POINT)

    def test_missing_question_returns_none(self) -> None:
        self.assertIsNone(service.question("q_missing", db_path=self.db_path))

    def test_pagination_bounds_are_validated(self) -> None:
        with self.assertRaises(ValueError):
            service.questions_of_point(SAMPLE_POINT, offset=-1, db_path=self.db_path)

    def test_knowledge_tree_reads_whatever_the_teacher_created(self) -> None:
        # v21 起知识点种子作废：树里只有老师自建的行（本库是夹具那一条）。
        roots = service.knowledge_tree(2, db_path=self.db_path)
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0].point.code, "math_function")
        self.assertEqual(roots[0].children, ())

    def test_textbook_scraped_knowledge_seeds_are_gone(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            names = [
                str(row[0]) for row in conn.execute(
                    "SELECT name FROM dim_knowledge_points WHERE code LIKE 'KP_MATH_H_%'"
                )
            ]
        self.assertEqual(names, [], "v21 起教材抓来的知识点种子不再入库")

    def test_textbooks_and_chapters(self) -> None:
        books = service.textbooks(subject_id=2, grade_id=10, db_path=self.db_path)
        self.assertTrue(books)
        chapters = service.chapters(books[0].id, db_path=self.db_path)
        self.assertTrue(chapters)
        self.assertTrue(all(chapter.parent_id is None for chapter in chapters))


class EngineEntryWriteTest(unittest.TestCase):
    """录题落库：表单只交名字/编码，主表与从表分步写入，绝不整包塞进 JSON 列。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="engine-entry-"))
        cls.db_path = cls.tmp / "engine.v2.db"
        builder.build_engine(db_path=cls.db_path, schema=SCHEMA)
        conn = sqlite3.connect(cls.db_path)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            _insert_knowledge_point(conn)
            conn.commit()
        finally:
            conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    def _document(self) -> dict:
        return {
            "type": "single_choice",
            "stem": "已知集合 $A=\\{1,2\\}$，判断 $1$ 与 $A$ 的关系。",
            "difficulty": "L2",
            "quality": "NORMAL",
            "subject": "数学",
            "grade": "高一",
            "options": [
                {"key": "A", "content": "$1\\in A$"},
                {"key": "B", "content": "$1\\notin A$"},
            ],
            "answer": {"kind": "choice", "choice_keys": ["A"], "final": "A"},
            "solution": "由列举法直接读出元素属于集合。",
            # 干净发版后考点种子下线：录入文档不再携带考点 id（v18 本来也停写考点）。
            "knowledge_point_ids": ["math_function"],
            "tags": ["集合"],
            "module_code": "set_logic",
            "source": {
                "paper_title": "沙盒联调卷",
                "exam_type": "开学考",
                "exam_level": "学校统考",
                "exam_org_name": "沙盒联调卷",
                "year": 2026,
                "question_no": "1",
                "school_ids": [258, 19],
            },
        }

    def test_removed_type_codes_are_rejected(self) -> None:
        for code in ("choice", "unknown"):
            with self.subTest(type=code):
                document = self._document()
                document["type"] = code
                with self.assertRaises(EntryRejected):
                    service.create_question(document, db_path=self.db_path)

    def test_create_question_splits_into_child_tables(self) -> None:
        created = service.create_question(self._document(), db_path=self.db_path)
        self.assertTrue(created.created)
        self.assertRegex(created.id, r"^q_[0-9a-f]{12}$")

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            question = conn.execute(
                "SELECT q.stem_id, q.ordinal, q.prompt, q.difficulty_id, q.quality_id, "
                "q.usage_count, s.subject_id, s.format_id, m.code AS module_code "
                "FROM questions q JOIN stems s ON s.id = q.stem_id "
                "LEFT JOIN dim_modules m ON m.id = s.module_id WHERE q.id = ?",
                (created.id,),
            ).fetchone()
            self.assertIsNotNone(question)
            self.assertEqual(question["subject_id"], 2)
            self.assertEqual(question["format_id"], 1)
            self.assertEqual(question["difficulty_id"], 2)
            self.assertEqual(question["quality_id"], 2)
            self.assertEqual(question["module_code"], "set_logic")
            self.assertEqual(question["ordinal"], 1)
            self.assertEqual(question["prompt"], "")
            self.assertEqual(question["usage_count"], 0)
            stem_id = question["stem_id"]
            self.assertRegex(stem_id, r"^s_[0-9a-f]{12}$")

            options = conn.execute(
                "SELECT option_label, is_correct FROM stem_options "
                "WHERE stem_id = ? ORDER BY option_label", (stem_id,)
            ).fetchall()
            self.assertEqual([(row["option_label"], row["is_correct"]) for row in options],
                             [("A", 1), ("B", 0)])

            answer = conn.execute(
                "SELECT answer_content FROM question_answers WHERE question_id = ?",
                (created.id,)
            ).fetchone()
            self.assertEqual(answer["answer_content"], "A")

            solution = conn.execute(
                "SELECT content FROM question_solutions WHERE question_id = ?",
                (created.id,)
            ).fetchone()
            self.assertIn("列举法", solution["content"])

            # v26 考点关系表已删：整库不再有 question_exam_map。
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' "
                    "AND name = 'question_exam_map'"
                ).fetchone()[0],
                0,
            )

            point = conn.execute(
                "SELECT k.code FROM question_knowledge_map m "
                "JOIN dim_knowledge_points k ON k.id = m.knowledge_point_id "
                "WHERE m.question_id = ?", (created.id,)
            ).fetchone()
            self.assertEqual(point["code"], "math_function")

            exam = conn.execute(
                "SELECT e.name, e.year, o.name AS exam_org_name, "
                "l.name AS exam_level, se.question_no FROM stem_exams se "
                "JOIN exams e ON e.id = se.exam_id "
                "LEFT JOIN dict_exam_orgs o ON o.id = e.exam_org_id "
                "LEFT JOIN dict_exam_levels l ON l.id = e.exam_level_id "
                "WHERE se.stem_id = ?",
                (stem_id,)
            ).fetchone()
            self.assertEqual(exam["name"], "沙盒联调卷")
            self.assertEqual(exam["exam_org_name"], "沙盒联调卷")
            self.assertEqual(exam["exam_level"], "学校统考")
            self.assertEqual(exam["year"], 2026)
            self.assertEqual(exam["question_no"], "1")
            # v18 无分值：三张表都不再有 score 列。
            for table in ("exams", "questions", "stem_exams"):
                columns = [
                    str(row[1]) for row in conn.execute("PRAGMA table_info(" + table + ")")
                ]
                self.assertNotIn("score", columns, table)

            schools = conn.execute(
                "SELECT school_id FROM exam_school_map WHERE exam_id = "
                "(SELECT exam_id FROM stem_exams WHERE stem_id = ?) "
                "ORDER BY school_id",
                (stem_id,)
            ).fetchall()
            self.assertEqual([row["school_id"] for row in schools], [19, 258])

            tag = conn.execute(
                "SELECT namespace, field_value FROM question_supplements "
                "WHERE question_id = ?", (created.id,)
            ).fetchone()
            self.assertEqual((tag["namespace"], tag["field_value"]), ("标签", "集合"))

    def test_missing_answer_and_solution_are_allowed(self) -> None:
        """2026-12-16：答案与解析为空也允许保存入库（原卷/识别结果可能没印答案）。"""
        choice = self._document()
        choice["stem"] = "已知集合 $A=\\{1,2\\}$，下列结论正确的是（　　）。"
        choice.pop("answer")
        choice.pop("solution")
        choice["source"] = {
            "paper_title": "空答案联调卷", "exam_type": "开学考",
            "exam_level": "学校统考", "exam_org_name": "空答案联调卷",
            "year": 2026, "question_no": "1",
        }
        created = service.create_question(choice, db_path=self.db_path)

        blank = self._document()
        blank["type"] = "fill_blank"
        blank["stem"] = "集合 $A=\\{1,2\\}$ 的元素个数为 ______。"
        blank["options"] = []
        blank["answer"] = {"kind": "expression", "content": "", "final": ""}
        blank["solution"] = ""
        blank["source"] = dict(choice["source"], question_no="2")
        created_blank = service.create_question(blank, db_path=self.db_path)

        with sqlite3.connect(self.db_path) as conn:
            for question_id in (created.id, created_blank.id):
                self.assertIsNone(conn.execute(
                    "SELECT 1 FROM question_answers WHERE question_id = ?", (question_id,)
                ).fetchone())
                self.assertIsNone(conn.execute(
                    "SELECT 1 FROM question_solutions WHERE question_id = ?", (question_id,)
                ).fetchone())
            options = conn.execute(
                "SELECT so.is_correct FROM stem_options so "
                "JOIN questions q ON q.stem_id = so.stem_id "
                "WHERE q.id = ? ORDER BY so.option_label", (created.id,)
            ).fetchall()
            self.assertEqual([row[0] for row in options], [0, 0])

    def test_unknown_dimension_code_is_rejected_before_any_write(self) -> None:
        document = self._document()
        document["knowledge_point_ids"] = ["math_missing"]
        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        with self.assertRaises(EntryRejected):
            service.create_question(document, db_path=self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        self.assertEqual(before, after, "解析失败必须一题不落")


class CompatEmptySolutionTest(unittest.TestCase):
    """compat 通道（入库/编辑）答案与解析为空都能落库（2026-12-16 口径）。"""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="engine-empty-"))
        runtime.configure(
            plugin_dir=PLUGIN_ROOT,
            workspace_data_dir=self.tmp,
            workspace_id="empty-answer-test",
            root_data_dir=self.tmp,
        )
        self.addCleanup(runtime.reset)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        builder.build_engine(schema=SCHEMA)
        self.db_path = runtime.workspace_data_dir() / "banks" / "org.jiuzhang.bank-engine.v2.db"

    def _doc(self, stem_key: str, qtype: str, **extra: object) -> dict:
        doc: dict = {
            "schema_version": "3.1", "type": qtype, "stem_key": stem_key,
            "prompt": "", "ordinal": 1,
            "stem": "已知集合 $A=\\{1,2\\}$，判断下列结论。",
            "difficulty": "L2",
            "meta": {"status": "published"},
        }
        doc.update(extra)
        return doc

    def test_create_and_update_without_answer_or_solution(self) -> None:
        choice = compat_api.create_question(self._doc(
            "s_emptyans0001", "single_choice",
            options=[{"key": "A", "content": "$1\\in A$"},
                     {"key": "B", "content": "$1\\notin A$"}],
        ))
        updated = compat_api.update_question(choice["id"], {"solution": ""})
        self.assertNotIn("solution", updated)
        blank = compat_api.create_question(self._doc(
            "s_emptyans0002", "fill_blank",
            answer={"kind": "expression", "content": "", "final": ""},
            solution="",
        ))
        self.assertNotIn("solution", blank)
        with sqlite3.connect(self.db_path) as conn:
            for question_id in (choice["id"], blank["id"]):
                self.assertIsNone(conn.execute(
                    "SELECT 1 FROM question_answers WHERE question_id = ?", (question_id,)
                ).fetchone())
                self.assertIsNone(conn.execute(
                    "SELECT 1 FROM question_solutions WHERE question_id = ?", (question_id,)
                ).fetchone())


class EngineSourceHygieneTest(unittest.TestCase):
    def test_no_json_import_in_new_engine_code(self) -> None:
        pattern = re.compile(r"^\s*(?:import\s+json|from\s+json\s+import)", re.MULTILINE)
        offenders = [
            path.name
            for path in ENGINE_DIR.rglob("*.py")
            if pattern.search(path.read_text(encoding="utf-8"))
        ]
        if pattern.search(BUILD_SCRIPT.read_text(encoding="utf-8")):
            offenders.append(BUILD_SCRIPT.name)
        self.assertEqual(offenders, [])

    def test_no_json_files_in_engine_tree(self) -> None:
        self.assertEqual(list(ENGINE_DIR.rglob("*.json")), [])
        self.assertEqual(list((PLUGIN_SOURCE_DIR / "org.jiuzhang.bank-engine").rglob("*.json")), [])

    def test_engine_files_stay_under_1000_lines(self) -> None:
        """硬线 1000 行（2026-12-06 主公裁决）：551–1000 只记一笔（打印 [WARN]），>1000 判红。"""
        oversized = {}
        for path in [*ENGINE_DIR.rglob("*.py"), BUILD_SCRIPT]:
            lines = len(path.read_text(encoding="utf-8").splitlines())
            if 550 < lines <= 1000:
                print(f"[WARN] {path.name} {lines} 行：551–1000 区间，记一笔，不强制拆")
            if lines > 1000:
                oversized[path.relative_to(PLUGIN_ROOT).as_posix()] = lines
        self.assertEqual(oversized, {})

    def test_schema_is_the_45_table_contract(self) -> None:
        body = SCHEMA.read_text(encoding="utf-8")

        def ddl(table: str) -> str:
            block = re.search(
                r"CREATE TABLE " + table + r" \((.*?)\n\)(?: WITHOUT ROWID)?;",
                body,
                re.DOTALL,
            )
            self.assertIsNotNone(block, table)
            assert block is not None
            return block.group(1)

        # CREATE VIRTUAL TABLE stems_fts 不在业务表里（v26：42 张）。
        self.assertEqual(len(re.findall(r"CREATE TABLE", body)), 42)
        self.assertEqual(len(builder.BASE_TABLES), 42)
        self.assertEqual(engine_paths.SCHEMA_VERSION, 30)
        for table in (
            "stems",
            "stem_options",
            "stem_exams",
            "dim_modules",
            "question_usage",
            "question_tag_states",
        ):
            self.assertIn(table, builder.BASE_TABLES)
        for table in (
            "question_options",
            "question_exams",
            "question_statistics",
            "exam_region_map",
            "dim_sources",
            "question_source_map",
            "dim_exam_points",
            "exam_focus_nodes",
            "knowledge_exam_map",
            "question_exam_map",
        ):
            self.assertNotRegex(body, r"CREATE TABLE\s+" + table + r"\b")
            self.assertNotIn(table, builder.BASE_TABLES)
        self.assertIn("CREATE VIRTUAL TABLE stems_fts", body)
        self.assertIn("question_extensions", body)
        self.assertIn("legacy_textbook_map", body)
        self.assertIn("bank_meta", body)
        self.assertIn("dim_textbook_versions", body)
        self.assertIn("tikz_code", body)
        self.assertIn("exam_school_map", builder.BASE_TABLES)
        self.assertIn("dict_exam_levels", builder.BASE_TABLES)
        self.assertIn("dict_exam_orgs", builder.BASE_TABLES)

        exams = ddl("exams")
        for column in ("name", "region_id", "file_sha256"):
            self.assertIn(column, exams, column)
        self.assertNotIn("score", exams)
        self.assertNotIn("score", ddl("questions"))
        self.assertNotIn("score", ddl("stem_exams"))
        self.assertIn("stem_id", ddl("questions"))
        self.assertIn("ordinal", ddl("questions"))
        self.assertIn("usage_count", ddl("questions"))

    def test_dictionaries_carry_stage_instead_of_grade(self) -> None:
        body = SCHEMA.read_text(encoding="utf-8")

        def ddl(table: str) -> str:
            block = re.search(
                r"CREATE TABLE " + table + r" \((.*?)\n\)(?: WITHOUT ROWID)?;",
                body,
                re.DOTALL,
            )
            self.assertIsNotNone(block, table)
            assert block is not None
            return block.group(1)

        for table in (
            "dim_knowledge_points",
            "dict_subject_thoughts",
            "dict_solution_methods",
            "dict_core_competencies",
        ):
            self.assertNotIn("grade_id", ddl(table), table)
        for table in ("dict_subject_thoughts", "dict_solution_methods", "dict_core_competencies"):
            block = ddl(table)
            self.assertIn("stage      TEXT NOT NULL", block, table)
            self.assertIn("CHECK (stage IN ('小学', '初中', '高中', '全学段'))", block, table)
            self.assertIn("UNIQUE (subject_id, name, stage)", block, table)
            self.assertIn(f"ix_{table}_stage", body)


if __name__ == "__main__":
    unittest.main()
