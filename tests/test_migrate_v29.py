"""v28 → v29 迁移契约：存量题目内容列里的 ``\\fillin`` 统一补半角句点。

判定：
1. 出厂库直接是当前版本（v30），schema.sql / paths.SCHEMA_VERSION 单源一致；
2. 模拟 v28 旧库后升级：题干/选项/答案/解析/备注/补充/扩展文本按同一规则收敛，
   分号/逗号/汉字/公式边界/代码围栏不动，非内容列与扩展非字符串类型不动；
3. 报告给出扫描行数、命中与改动行/处数；备份落盘且不叠加；
4. 二次升级幂等；v27 → 当前版本链式升级也能跑通。

运行：``../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_migrate_v29``
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, migrate_v28, migrate_v29, paths, runtime

from tests._bootstrap import SCHEMA  # noqa: E402


class MigrateV29Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v29-"))
        runtime.configure(workspace_data_dir=self.tmp)
        self.db_path = paths.engine_db_path()
        self.addCleanup(self._cleanup)
        builder.build_engine(schema=SCHEMA)
        self.ids = self._dict_ids()

    def _cleanup(self) -> None:
        runtime.reset()
        shutil.rmtree(self.tmp, True)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    def _dict_ids(self) -> dict[str, int]:
        con = self._connect()
        try:
            def pick(sql: str) -> int:
                return int(con.execute(sql).fetchone()[0])

            return {
                "subject": pick("SELECT id FROM dict_subjects ORDER BY id LIMIT 1"),
                "format": pick("SELECT id FROM dict_question_types ORDER BY id LIMIT 1"),
                "difficulty": pick("SELECT id FROM dict_difficulties ORDER BY id LIMIT 1"),
                "quality": pick("SELECT id FROM dict_question_qualities ORDER BY id LIMIT 1"),
            }
        finally:
            con.close()

    def _make_v28_fixture(self) -> None:
        con = self._connect()
        try:
            migrate_v29.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 28)
            ids = self.ids
            stems = [
                ("s_v29a", r"已知 $x=1$，则 $y=$ \fillin"),
                ("s_v29b", r"求值 \fillin。"),
                ("s_v29c", r"\fillin，后续 \fillin；不动"),
                ("s_v29d", r"\fillinform 与 `\fillin` 示例"),
                ("s_v29e", "第一行 \\fillin  \n第二行 \\fillin．"),
            ]
            for stem_id, stem in stems:
                con.execute(
                    "INSERT INTO stems (id, subject_id, stem, format_id) VALUES (?, ?, ?, ?)",
                    (stem_id, ids["subject"], stem, ids["format"]))
            con.execute(
                "INSERT INTO stem_options (stem_id, option_label, content)"
                " VALUES ('s_v29a', 'A', ?)", (r"选项 \fillin   ",))
            con.execute(
                "INSERT INTO questions (id, stem_id, ordinal, prompt, difficulty_id,"
                " quality_id) VALUES ('q_v29a', 's_v29a', 1, ?, ?, ?)",
                (r"问法 \fillin", ids["difficulty"], ids["quality"]))
            con.execute(
                "INSERT INTO question_answers (question_id, answer_content)"
                " VALUES ('q_v29a', ?)", (r"答案 \fillin。",))
            con.execute(
                "INSERT INTO question_solutions (question_id, content) VALUES ('q_v29a', ?)",
                (r"解析 \fillin",))
            con.execute(
                "INSERT INTO question_solutions (question_id, content) VALUES ('q_v29a', ?)",
                (r"恒成立，$\fillin(11$分)",))
            con.execute(
                "INSERT INTO question_remarks (question_id, remark) VALUES ('q_v29a', ?)",
                (r"备注 \fillin 的值",))
            con.execute(
                "INSERT INTO question_supplements (question_id, namespace, field_key,"
                " field_value) VALUES ('q_v29a', '思路', 'analysis', ?)",
                (r"补充 \fillin．",))
            con.execute(
                "INSERT INTO question_images (stem_id, belongs_to, path, tikz_code)"
                " VALUES ('s_v29a', 'stem', 'img.png', ?)", (r"画图 \fillin",))
            con.execute(
                "INSERT INTO question_extensions (question_id, namespace, ext_key,"
                " ext_type, ext_value) VALUES ('q_v29a', 'org.test', 'note', 'str', ?)",
                (r"扩展 \fillin",))
            con.execute(
                "INSERT INTO question_extensions (question_id, namespace, ext_key,"
                " ext_type, ext_value) VALUES ('q_v29a', 'org.test', 'num', 'int', ?)",
                (r"\fillin",))
            con.commit()
        finally:
            con.close()

    def test_01_upgrade_normalizes_content_and_reports(self) -> None:
        self._make_v28_fixture()
        con = self._connect()
        try:
            self.assertTrue(migrate_v29.upgrade(con))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 29)
            backup = self.db_path.with_name(self.db_path.name + ".pre-v29.bak")
            self.assertTrue(backup.is_file())

            stems = {
                str(row["id"]): str(row["stem"])
                for row in con.execute("SELECT id, stem FROM stems")
            }
            self.assertEqual(stems["s_v29a"], r"已知 $x=1$，则 $y=$ \fillin.")
            self.assertEqual(stems["s_v29b"], r"求值 \fillin.")
            self.assertEqual(stems["s_v29c"], r"\fillin，后续 \fillin；不动")
            self.assertEqual(stems["s_v29d"], r"\fillinform 与 `\fillin` 示例")
            self.assertEqual(stems["s_v29e"], "第一行 \\fillin.\n第二行 \\fillin.")

            option = con.execute(
                "SELECT content FROM stem_options WHERE stem_id = 's_v29a'").fetchone()[0]
            self.assertEqual(option, r"选项 \fillin.")
            prompt = con.execute(
                "SELECT prompt FROM questions WHERE id = 'q_v29a'").fetchone()[0]
            self.assertEqual(prompt, r"问法 \fillin.")
            answers = [str(row[0]) for row in con.execute(
                "SELECT answer_content FROM question_answers WHERE question_id = 'q_v29a'")]
            self.assertEqual(answers, [r"答案 \fillin."])
            solutions = [str(row[0]) for row in con.execute(
                "SELECT content FROM question_solutions WHERE question_id = 'q_v29a'"
                " ORDER BY id")]
            self.assertEqual(solutions[0], r"解析 \fillin.")
            self.assertEqual(solutions[1], r"恒成立，$\fillin(11$分)")
            remark = con.execute(
                "SELECT remark FROM question_remarks WHERE question_id = 'q_v29a'").fetchone()[0]
            self.assertEqual(remark, r"备注 \fillin 的值")
            supplement = con.execute(
                "SELECT field_value FROM question_supplements"
                " WHERE question_id = 'q_v29a'").fetchone()[0]
            self.assertEqual(supplement, r"补充 \fillin.")
            tikz = con.execute(
                "SELECT tikz_code FROM question_images WHERE stem_id = 's_v29a'").fetchone()[0]
            self.assertEqual(tikz, r"画图 \fillin.")
            ext = {
                str(row[0]): (str(row[1]), str(row[2]))
                for row in con.execute(
                    "SELECT ext_key, ext_type, ext_value FROM question_extensions"
                    " WHERE question_id = 'q_v29a'")
            }
            self.assertEqual(ext["note"], ("str", r"扩展 \fillin."))
            self.assertEqual(ext["num"], ("int", r"\fillin"),
                             "非字符串扩展值原样保留")

            report = migrate_v29.last_report()
            self.assertIsNotNone(report)
            self.assertEqual(report.version_from, 28)
            self.assertEqual(report.rows_changed, 10)
            self.assertEqual(report.edits, 11)
            by_label = {item.label(): item for item in report.tables}
            self.assertEqual(by_label["stems.stem"].rows_scanned, 5)
            self.assertEqual(by_label["stems.stem"].rows_hit, 5)
            self.assertEqual(by_label["stems.stem"].hits_found, 7)
            self.assertEqual(by_label["stems.stem"].rows_changed, 3)
            self.assertEqual(by_label["stems.stem"].edits, 4)
            self.assertEqual(by_label["question_extensions.ext_value"].rows_changed, 1)
            self.assertIn("stems.stem", "\n".join(report.lines()))
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            con.execute("INSERT INTO stems_fts(stems_fts) VALUES('integrity-check')")
        finally:
            con.close()

    def test_02_idempotent_backup_not_stacked_and_rollback(self) -> None:
        self._make_v28_fixture()
        con = self._connect()
        try:
            self.assertTrue(migrate_v29.upgrade(con))
            first = migrate_v29.last_report()
            self.assertFalse(migrate_v29.upgrade(con))
            self.assertIs(migrate_v29.last_report(), first)
            backups = list(self.tmp.rglob("*.pre-v29.bak*"))
            self.assertEqual(len(backups), 1)

            migrate_v29.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 29 - 1)
            self.assertTrue(migrate_v29.upgrade(con))
            self.assertEqual(migrate_v29.last_report().rows_changed, 0)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 29)
        finally:
            con.close()

    def test_03_v27_to_v29_chain(self) -> None:
        con = self._connect()
        try:
            migrate_v29.rollback(con)
            migrate_v28.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 27)
            columns = {str(row[1]) for row in con.execute("PRAGMA table_info(exams)")}
            self.assertNotIn("source_batch_id", columns)
            ids = self.ids
            con.execute(
                "INSERT INTO stems (id, subject_id, stem, format_id) VALUES (?, ?, ?, ?)",
                ("s_chain", ids["subject"], r"链式升级 \fillin", ids["format"]))
            con.commit()
            self.assertTrue(builder.migrate(con, 27))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 30)
            stem = con.execute(
                "SELECT stem FROM stems WHERE id = 's_chain'").fetchone()[0]
            self.assertEqual(stem, r"链式升级 \fillin.")
            backup_names = {p.name for p in self.tmp.rglob("*.bak")}
            self.assertIn(self.db_path.name + ".pre-v29.bak", backup_names)
            self.assertIn(self.db_path.name + ".pre-v30.bak", backup_names)
        finally:
            con.close()


class FreshBuildV29Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="fresh-v29-"))
        runtime.configure(workspace_data_dir=cls.tmp)
        cls.report = builder.build_engine(schema=SCHEMA)
        cls.db_file = paths.engine_db_path()

    @classmethod
    def tearDownClass(cls) -> None:
        runtime.reset()
        shutil.rmtree(cls.tmp, True)

    def test_fresh_schema_is_v29(self) -> None:
        con = sqlite3.connect(self.db_file)
        try:
            self.assertEqual(
                int(con.execute("PRAGMA user_version").fetchone()[0]), 30)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            con.close()
        self.assertEqual(paths.SCHEMA_VERSION, 30)
        self.assertTrue(self.report.created)
        body = SCHEMA.read_text(encoding="utf-8")
        self.assertIn("PRAGMA user_version = 30;", body)


if __name__ == "__main__":
    unittest.main()
