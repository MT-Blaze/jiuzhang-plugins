"""v27 → v28 迁移契约：exams 增加 source_batch_id 并从 pending 批次尽力回填。

判定：
1. 出厂库直接是 v28，exams 有 source_batch_id 列与索引；
2. 模拟 v27 旧库 + 同工作区 pending.db 后升级：版本回 28，按卷名唯一匹配补
   source_batch_id / 原文件名 / SHA / 导入时间，以及 exams 上为空的公共元数据列；
   已有非空列（地区/层级/时间等）主源优先、绝不覆盖；对不上的留空；
3. 回填报告给出 exams 覆盖率与有在册题的卷覆盖率；
4. 二次升级幂等、备份不叠加；回滚再升回同样成立。

运行：`../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_migrate_v28`
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, migrate_v28, paths, runtime

from tests._bootstrap import SCHEMA  # noqa: E402


def _pending_fixture(path: Path, values: dict) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE batches (batch_id TEXT PRIMARY KEY, source_name TEXT, "
            "source_sha256 TEXT, meta_json TEXT, created_at TEXT, source_backup TEXT)"
        )
        rows = [
            ("B-901", "【数学】待回填卷", "a" * 64, json.dumps({
                "year": 2024, "region_id": values["region"],
                "exam_level_id": values["level"], "month": 3, "semester": "上学期",
                "subject_id": values["subject"], "grade_id": values["grade"],
                "exam_type_id": values["exam_type"],
                "source_name": "【数学】待回填卷.pdf",
            }, ensure_ascii=False), "2026-01-01T00:00:00+08:00", "[]"),
            ("B-902", "【数学】主源卷", "b" * 64, json.dumps({
                "year": 2020, "region_id": values["region2"],
                "exam_level_id": values["level2"], "month": 9, "semester": "下学期",
                "subject_id": values["subject"], "grade_id": values["grade"],
                "exam_type_id": values["exam_type"],
                "source_name": "【数学】主源卷.pdf",
            }, ensure_ascii=False), "2026-01-02T00:00:00+08:00", "[]"),
        ]
        con.executemany(
            "INSERT INTO batches (batch_id, source_name, source_sha256, meta_json, "
            "created_at, source_backup) VALUES (?, ?, ?, ?, ?, ?)", rows)
        con.commit()
    finally:
        con.close()


class MigrateV28Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v28-"))
        runtime.configure(workspace_data_dir=self.tmp)
        self.db_path = paths.engine_db_path()
        self.addCleanup(self._cleanup)
        builder.build_engine(schema=SCHEMA)
        self.values = self._dict_ids()
        _pending_fixture(self.tmp / "pending.db", self.values)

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
                "grade": pick("SELECT id FROM dict_grades ORDER BY id LIMIT 1"),
                "exam_type": pick("SELECT id FROM dict_exam_types ORDER BY id LIMIT 1"),
                "level": pick("SELECT id FROM dict_exam_levels ORDER BY id LIMIT 1"),
                "level2": pick("SELECT id FROM dict_exam_levels ORDER BY id LIMIT 1 OFFSET 1"),
                "region": pick("SELECT id FROM dim_regions ORDER BY id LIMIT 1"),
                "region2": pick("SELECT id FROM dim_regions ORDER BY id LIMIT 1 OFFSET 1"),
                "difficulty": pick("SELECT id FROM dict_difficulties ORDER BY id LIMIT 1"),
                "quality": pick("SELECT id FROM dict_question_qualities ORDER BY id LIMIT 1"),
            }
        finally:
            con.close()

    def _make_v27_fixture(self) -> tuple[int, int, int]:
        con = self._connect()
        try:
            migrate_v28.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 27)
            columns = {str(row[1]) for row in con.execute("PRAGMA table_info(exams)")}
            self.assertNotIn("source_batch_id", columns)
            values = self.values
            cursor = con.execute(
                "INSERT INTO exams (name, year, region_id, exam_org_id, exam_level_id, "
                "month, exam_type_id, mock_round, grade_id, semester, subject_id) "
                "VALUES (?, 2024, NULL, NULL, NULL, NULL, ?, NULL, ?, NULL, ?)",
                ("【数学】待回填卷", values["exam_type"], values["grade"], values["subject"]),
            )
            exam_a = int(cursor.lastrowid)
            cursor = con.execute(
                "INSERT INTO exams (name, year, region_id, exam_org_id, exam_level_id, "
                "month, exam_type_id, mock_round, grade_id, semester, subject_id) "
                "VALUES (?, 2024, ?, NULL, ?, 2, ?, NULL, ?, NULL, ?)",
                ("无批次卷", values["region"], values["level"], values["exam_type"],
                 values["grade"], values["subject"]),
            )
            exam_b = int(cursor.lastrowid)
            cursor = con.execute(
                "INSERT INTO exams (name, year, region_id, exam_org_id, exam_level_id, "
                "month, exam_type_id, mock_round, grade_id, semester, subject_id) "
                "VALUES (?, 2023, ?, NULL, ?, 5, ?, NULL, ?, '下学期', ?)",
                ("【数学】主源卷", values["region"], values["level"],
                 values["exam_type"], values["grade"], values["subject"]),
            )
            exam_c = int(cursor.lastrowid)
            con.execute(
                "INSERT INTO stems (id, subject_id, stem, format_id) VALUES (?, ?, ?, 1)",
                ("s_v28active01", values["subject"], "活跃题"),
            )
            con.execute(
                "INSERT INTO questions (id, stem_id, ordinal, prompt, difficulty_id, "
                "quality_id) VALUES (?, ?, 1, '', ?, ?)",
                ("q_v28active01", "s_v28active01", values["difficulty"], values["quality"]),
            )
            con.execute(
                "INSERT INTO stem_exams (stem_id, exam_id, question_no) VALUES (?, ?, '1')",
                ("s_v28active01", exam_a),
            )
            con.commit()
            return exam_a, exam_b, exam_c
        finally:
            con.close()

    def test_01_upgrade_backfills_and_primary_wins(self) -> None:
        exam_a, exam_b, exam_c = self._make_v27_fixture()
        con = self._connect()
        try:
            self.assertTrue(migrate_v28.upgrade(con))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 28)
            columns = {str(row[1]) for row in con.execute("PRAGMA table_info(exams)")}
            self.assertIn("source_batch_id", columns)
            indexes = {str(row[1]) for row in con.execute("PRAGMA index_list(exams)")}
            self.assertIn(migrate_v28.INDEX, indexes)

            a = con.execute("SELECT * FROM exams WHERE id = ?", (exam_a,)).fetchone()
            self.assertEqual(a["source_batch_id"], "B-901")
            self.assertEqual(a["file_name"], "【数学】待回填卷.pdf")
            self.assertEqual(a["file_sha256"], "a" * 64)
            self.assertTrue(a["imported_at"])
            self.assertEqual(a["region_id"], self.values["region"])
            self.assertEqual(a["exam_level_id"], self.values["level"])
            self.assertEqual(a["month"], 3)
            self.assertEqual(a["semester"], "上学期")

            b = con.execute("SELECT * FROM exams WHERE id = ?", (exam_b,)).fetchone()
            self.assertIsNone(b["source_batch_id"])
            self.assertIsNone(b["file_name"])
            self.assertIsNone(b["file_sha256"])

            c = con.execute("SELECT * FROM exams WHERE id = ?", (exam_c,)).fetchone()
            self.assertEqual(c["source_batch_id"], "B-902")
            self.assertEqual(c["file_name"], "【数学】主源卷.pdf", "空的文件列由批次补齐")
            self.assertEqual(c["region_id"], self.values["region"], "已有地区不被覆盖")
            self.assertEqual(c["exam_level_id"], self.values["level"], "已有层级不被覆盖")
            self.assertEqual(c["month"], 5, "已有月份不被覆盖")
            self.assertEqual(c["semester"], "下学期", "已有学期不被覆盖")
            self.assertEqual(c["year"], 2023, "已有年份不被覆盖")

            report = migrate_v28.last_report()
            self.assertIsNotNone(report)
            self.assertTrue(report.column_added)
            self.assertEqual((report.backfill.total_exams,
                              report.backfill.matched,
                              report.backfill.active_exams,
                              report.backfill.active_matched), (4, 2, 1, 1))
            self.assertEqual(report.backfill.filled_columns.get("source_batch_id"), 2)
            self.assertEqual(report.backfill.filled_columns.get("file_name"), 2)
            lines = "\n".join(report.lines())
            self.assertIn("2/4", lines)
            self.assertIn("1/1", lines)
            self.assertTrue(
                self.db_path.with_name(self.db_path.name + ".pre-v28.bak").is_file())
        finally:
            con.close()

    def test_02_idempotent_backup_not_stacked_and_rollback_again(self) -> None:
        self._make_v27_fixture()
        con = self._connect()
        try:
            self.assertTrue(migrate_v28.upgrade(con))
            first = migrate_v28.last_report()
            self.assertFalse(migrate_v28.upgrade(con))
            self.assertIs(migrate_v28.last_report(), first)
            backups = list(self.tmp.rglob("*.pre-v28.bak*"))
            self.assertEqual(len(backups), 1)

            migrate_v28.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 27)
            columns = {str(row[1]) for row in con.execute("PRAGMA table_info(exams)")}
            self.assertNotIn("source_batch_id", columns)
            self.assertTrue(migrate_v28.upgrade(con))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 28)
            row = con.execute(
                "SELECT COUNT(*) AS n FROM exams WHERE source_batch_id IS NOT NULL"
            ).fetchone()
            self.assertEqual(int(row["n"]), 2)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            con.close()


class FreshBuildV28Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="fresh-v28-"))
        runtime.configure(workspace_data_dir=cls.tmp)
        cls.report = builder.build_engine(schema=SCHEMA)
        cls.db_file = paths.engine_db_path()

    @classmethod
    def tearDownClass(cls) -> None:
        runtime.reset()
        shutil.rmtree(cls.tmp, True)

    def test_fresh_schema_is_v28_with_source_batch_column(self) -> None:
        con = sqlite3.connect(self.db_file)
        try:
            self.assertEqual(
                int(con.execute("PRAGMA user_version").fetchone()[0]), 30)
            columns = {str(row[1]) for row in con.execute("PRAGMA table_info(exams)")}
            self.assertIn("source_batch_id", columns)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            con.close()
        self.assertEqual(paths.SCHEMA_VERSION, 30)
        self.assertTrue(self.report.created)


if __name__ == "__main__":
    unittest.main()
