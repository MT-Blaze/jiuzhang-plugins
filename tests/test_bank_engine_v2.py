"""题库引擎 v18 契约测试：45 张业务表、全量种子、自动建库与无 JSON 的 DAO。

守的底线：
1. 自动建库后计数与沙盒验收库一致，integrity / foreign_key 双绿；
2. 按考点、按知识点查题只走「单驱动表 + 分片回表」，能完整装配整题；
3. 新代码无 ``import json``，单文件不超过 500 行。

运行：``.venv/Scripts/python.exe -m unittest tests.test_bank_engine_v2``
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, models, service
from backend.bank_engine import paths as engine_paths
from backend.bank_engine.seeding import EXPECTED_COUNTS
from backend.bank_engine.writer import EntryRejected

from tests._bootstrap import OPERATOR_ROOT, PLUGIN_ROOT, PLUGIN_SOURCE_DIR, SCHEMA  # noqa: E402

ROOT = OPERATOR_ROOT
ENGINE_DIR = PLUGIN_ROOT / "backend" / "bank_engine"
BUILD_SCRIPT = PLUGIN_ROOT / "dev" / "scripts" / "build_bank_engine.py"
SAMPLE_QUESTION = "q_test0001"
SAMPLE_STEM = "s_test0001"
SAMPLE_EXAM_POINT = 1
SAMPLE_POINT = 9001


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
    conn.execute(
        "INSERT INTO question_exam_map (question_id, exam_point_id) VALUES (?, ?)",
        (SAMPLE_QUESTION, SAMPLE_EXAM_POINT),
    )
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
        self.assertEqual(self.report.counts["dim_knowledge_points"], 11577)
        self.assertEqual(self.report.counts["dim_textbook_chapters"], 3519)
        self.assertEqual(self.report.counts["dim_schools"], 347)
        self.assertEqual(self.report.counts["dim_regions"], 370)
        self.assertEqual(self.report.counts["dim_exam_points"], 1569)
        self.assertEqual(self.report.counts["knowledge_exam_map"], 1202)
        self.assertEqual(self.report.counts["chapter_knowledge_map"], 607)
        self.assertEqual(self.report.counts["dict_exam_levels"], 7)
        self.assertEqual(self.report.counts["dict_exam_types"], 11)
        self.assertEqual(self.report.counts["dict_exam_orgs"], 1)
        self.assertEqual(self.report.counts["dim_modules"], 18)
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
        self.assertEqual(len(regions), 370)
        hits = service.regions(keyword="哈尔滨", db_path=self.db_path)
        self.assertTrue(hits, "参考地区要支持按关键字模糊查")
        self.assertTrue(all("哈尔滨" in item.name for item in hits))
        provinces = service.regions(level=1, db_path=self.db_path)
        self.assertEqual(len(provinces), 34)
        macro = service.regions(level=0, db_path=self.db_path)
        self.assertEqual({item.name for item in macro}, {"全国", "东三省"})

    def test_regions_are_two_levels_and_schools_are_linked(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            levels = dict(
                conn.execute(
                    "SELECT level, COUNT(*) FROM dim_regions GROUP BY level"
                ).fetchall()
            )
            self.assertEqual(levels, {0: 2, 1: 34, 2: 334})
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
        self.assertEqual(report.integrity, "ok")
        self.assertEqual(report.foreign_key_violations, 0)
        # 45 张业务表 + stems_fts 虚表与 4 张影子表。
        self.assertEqual(report.table_count, 50)

    def test_missing_database_is_built_on_demand(self) -> None:
        fresh = self.tmp / "on-demand.v2.db"
        report = service.status(fresh)
        self.assertTrue(fresh.is_file())
        self.assertEqual(report.schema_version, engine_paths.SCHEMA_VERSION)
        self.assertEqual(report.counts["dim_knowledge_points"], 11577)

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

    def test_exam_points_list_and_count(self) -> None:
        items, total = service.exam_points(subject_id=2, limit=5, db_path=self.db_path)
        self.assertEqual(total, 1052)
        self.assertEqual(len(items), 5)
        self.assertTrue(all(item.subject_id == 2 for item in items))

    def test_questions_by_exam_point(self) -> None:
        page = service.questions_of_exam_point(
            SAMPLE_EXAM_POINT, limit=10, db_path=self.db_path
        )
        self.assertEqual(page.total, 1)
        summary = page.items[0]
        self.assertEqual(summary.id, SAMPLE_QUESTION)
        self.assertEqual(summary.question_type, "single_choice")
        self.assertEqual(summary.difficulty, "L2")
        self.assertEqual(summary.quality, "NORMAL")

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
        self.assertIn("2026年沙盒联调卷", record.exams[0].display_name)
        self.assertEqual(record.exams[0].school_ids, (1, 2))
        self.assertEqual(record.exams[0].school_names[0], "黑山县第二高级中学")
        self.assertEqual(record.exams[0].question_no, "1")
        self.assertNotIn("score", models.QuestionExam.__dataclass_fields__)
        self.assertEqual(record.exam_points[0].id, SAMPLE_EXAM_POINT)
        self.assertEqual(record.knowledge_points[0].id, SAMPLE_POINT)

    def test_missing_question_returns_none(self) -> None:
        self.assertIsNone(service.question("q_missing", db_path=self.db_path))

    def test_pagination_bounds_are_validated(self) -> None:
        with self.assertRaises(ValueError):
            service.questions_of_exam_point(SAMPLE_EXAM_POINT, limit=0, db_path=self.db_path)
        with self.assertRaises(ValueError):
            service.questions_of_point(SAMPLE_POINT, offset=-1, db_path=self.db_path)

    def test_knowledge_tree_keeps_hierarchy(self) -> None:
        roots = service.knowledge_tree(2, db_path=self.db_path)
        self.assertEqual(len(roots), 268)
        self.assertEqual(roots[0].point.name, "函数")
        self.assertGreater(len(roots[0].children), 0)

    def test_required1_bridge_walks_exam_point_to_chapter(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            exam_point = conn.execute(
                "SELECT id, name FROM dim_exam_points WHERE code = 'ED_MATH_H_001'"
            ).fetchone()
            self.assertIsNotNone(exam_point)
            point_ids = tuple(
                int(row[0]) for row in conn.execute(
                    "SELECT knowledge_point_id FROM knowledge_exam_map "
                    "WHERE exam_point_id = ?", (exam_point["id"],)
                )
            )
            self.assertEqual(len(point_ids), 1)
            point = conn.execute(
                "SELECT id, name, code FROM dim_knowledge_points WHERE id = ?",
                (point_ids[0],),
            ).fetchone()
            self.assertEqual((point["name"], point["code"]), ("集合的含义", "KP_MATH_H_001"))
            chapter_ids = tuple(
                int(row[0]) for row in conn.execute(
                    "SELECT chapter_id FROM chapter_knowledge_map "
                    "WHERE knowledge_point_id = ?", (point["id"],)
                )
            )
            self.assertEqual(len(chapter_ids), 1)
            chapter = conn.execute(
                "SELECT name, textbook_id FROM dim_textbook_chapters WHERE id = ?",
                (chapter_ids[0],),
            ).fetchone()
            self.assertEqual(chapter["textbook_id"], 9101)
            self.assertIn("集合的概念", chapter["name"])

    def test_required1_knowledge_names_carry_no_chapter_titles(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            names = [
                str(row[0]) for row in conn.execute(
                    "SELECT name FROM dim_knowledge_points WHERE code LIKE 'KP_MATH_H_%'"
                )
            ]
        self.assertEqual(len(names), 70)
        self.assertEqual(
            [name for name in names if re.match(r"^(第[一二三四五六七八九十]+[章节]|\d)", name)],
            [],
        )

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
            "exam_point_ids": ["tp_kx9b03d9eb"],
            "knowledge_point_ids": ["math_function"],
            "tags": ["集合"],
            "module_code": "set_logic",
            "volume_code": "必修一",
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

            # v18 停写考点关系（考点台账降级只读）：录入只落知识点。
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM question_exam_map WHERE question_id = ?",
                    (created.id,),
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
                "SELECT e.name, e.volume_code, e.year, o.name AS exam_org_name, "
                "l.name AS exam_level, se.question_no FROM stem_exams se "
                "JOIN exams e ON e.id = se.exam_id "
                "LEFT JOIN dict_exam_orgs o ON o.id = e.exam_org_id "
                "LEFT JOIN dict_exam_levels l ON l.id = e.exam_level_id "
                "WHERE se.stem_id = ?",
                (stem_id,)
            ).fetchone()
            self.assertEqual(exam["name"], "沙盒联调卷")
            self.assertEqual(exam["volume_code"], "必修一")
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

    def test_unknown_dimension_code_is_rejected_before_any_write(self) -> None:
        document = self._document()
        document["exam_point_ids"] = ["tp_kxffffffff"]
        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        with self.assertRaises(EntryRejected):
            service.create_question(document, db_path=self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        self.assertEqual(before, after, "解析失败必须一题不落")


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

    def test_engine_files_stay_under_550_lines(self) -> None:
        # 硬上限 550 行（451–550 只记录行数，不强制拆）。
        oversized = {
            path.relative_to(PLUGIN_ROOT).as_posix(): len(path.read_text(encoding="utf-8").splitlines())
            for path in [*ENGINE_DIR.rglob("*.py"), BUILD_SCRIPT]
            if len(path.read_text(encoding="utf-8").splitlines()) > 550
        }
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

        # CREATE VIRTUAL TABLE stems_fts 不在 45 张业务表里。
        self.assertEqual(len(re.findall(r"CREATE TABLE", body)), 45)
        self.assertEqual(len(builder.BASE_TABLES), 45)
        self.assertEqual(engine_paths.SCHEMA_VERSION, 18)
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
        ):
            self.assertNotIn(table, body)
            self.assertNotIn(table, builder.BASE_TABLES)
        self.assertIn("CREATE VIRTUAL TABLE stems_fts", body)
        self.assertIn("question_extensions", body)
        self.assertIn("legacy_textbook_map", body)
        self.assertIn("bank_meta", body)
        self.assertIn("exam_focus_nodes", body)
        self.assertIn("dim_textbook_versions", body)
        self.assertIn("tikz_code", body)
        self.assertIn("exam_school_map", builder.BASE_TABLES)
        self.assertIn("dict_exam_levels", builder.BASE_TABLES)
        self.assertIn("dict_exam_orgs", builder.BASE_TABLES)

        exams = ddl("exams")
        for column in ("name", "region_id", "volume_code", "file_sha256"):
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
            "dim_exam_points",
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
