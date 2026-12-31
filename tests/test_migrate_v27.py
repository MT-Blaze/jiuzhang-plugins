"""v26 → v27 迁移契约：question_solutions 增加解法标题列 title。

判定：
1. 出厂库直接是 v27，question_solutions 有 title 列；
2. 回滚到 v26（无 title 列）后写一条旧单解，再升级：版本回 27、旧行原样保留、
   title 为 NULL、先落 .pre-v27.bak；
3. 二次升级幂等，备份不叠加；
4. 回滚再升回同样成立。

运行：.venv/Scripts/python.exe -m unittest tests.test_migrate_v27 -v
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, compat_doc, compat_store, migrate_v27, paths, runtime

from tests._bootstrap import SCHEMA  # noqa: E402


def _doc(qid: str, solution: str) -> dict:
    return {
        "schema_version": "3.2",
        "id": qid,
        "type": "single_choice",
        "stem_key": "s_" + qid[2:],
        "prompt": "",
        "ordinal": 1,
        "stem": "迁移夹具题 " + qid,
        "options": [{"key": "A", "content": "$1$"}, {"key": "B", "content": "$2$"}],
        "answer": {"kind": "choice", "choice_keys": ["A"], "final": "A"},
        "difficulty": "L1",
        "solution": solution,
    }


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v27-"))
        runtime.configure(workspace_data_dir=self.tmp)
        self.db_path = paths.engine_db_path()
        self.addCleanup(self._cleanup)
        self.conn = None

    def _cleanup(self) -> None:
        if self.conn is not None:
            self.conn.close()
        runtime.reset()
        shutil.rmtree(self.tmp, True)

    def _connect(self) -> sqlite3.Connection:
        if self.conn is None:
            self.conn = sqlite3.connect(self.db_path)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON")
        return self.conn

    def _columns(self) -> list[str]:
        return [str(row[1]) for row in self._connect().execute(
            "PRAGMA table_info(question_solutions)")]


class MigrateV27Test(_Base):
    def setUp(self) -> None:
        super().setUp()
        builder.build_engine(schema=SCHEMA)

    def test_01_upgrade_adds_title_and_keeps_legacy_rows(self) -> None:
        created = compat_store.create_question(_doc("q_v27single0001", "旧单解正文"))
        self.assertEqual(created["solution"], "旧单解正文")
        self.assertNotIn("solutions", created)
        row = self._connect().execute(
            "SELECT content FROM question_solutions WHERE question_id = ?",
            ("q_v27single0001",)).fetchone()
        self.assertEqual(row["content"], "旧单解正文")

        # 模拟 v26 旧库：没有 title 列，但已有单解行。
        migrate_v27.rollback(self._connect())
        self.assertEqual(
            int(self._connect().execute("PRAGMA user_version").fetchone()[0]), 26)
        self.assertNotIn("title", self._columns())

        self.assertTrue(migrate_v27.upgrade(self._connect()))
        self.assertEqual(
            int(self._connect().execute("PRAGMA user_version").fetchone()[0]), 27)
        self.assertIn("title", self._columns())
        row = self._connect().execute(
            "SELECT title, content, is_primary FROM question_solutions "
            "WHERE question_id = ?", ("q_v27single0001",)).fetchone()
        self.assertIsNone(row["title"])
        self.assertEqual(row["content"], "旧单解正文")
        self.assertEqual(int(row["is_primary"]), 1)
        self.assertTrue(
            self.db_path.with_name(self.db_path.name + ".pre-v27.bak").is_file())

        loaded = compat_store.get_question("q_v27single0001")
        self.assertEqual(loaded["solution"], "旧单解正文")
        self.assertNotIn("solutions", loaded, "单解旧题输出不许多出 solutions 键")

    def test_02_upgrade_is_idempotent_and_backup_not_stacked(self) -> None:
        migrate_v27.rollback(self._connect())
        self.assertTrue(migrate_v27.upgrade(self._connect()))
        first = migrate_v27.last_report()
        self.assertFalse(migrate_v27.upgrade(self._connect()))
        self.assertIs(migrate_v27.last_report(), first)
        backups = list(self.tmp.rglob("*.pre-v27.bak*"))
        self.assertEqual(len(backups), 1)

    def test_03_rollback_and_upgrade_again(self) -> None:
        migrate_v27.rollback(self._connect())
        migrate_v27.upgrade(self._connect())
        migrate_v27.rollback(self._connect())
        self.assertEqual(
            int(self._connect().execute("PRAGMA user_version").fetchone()[0]), 26)
        self.assertNotIn("title", self._columns())
        self.assertTrue(migrate_v27.upgrade(self._connect()))
        self.assertIn("title", self._columns())


class FreshBuildV27Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="fresh-v27-"))
        runtime.configure(workspace_data_dir=cls.tmp)
        cls.report = builder.build_engine(schema=SCHEMA)
        cls.db_file = paths.engine_db_path()

    @classmethod
    def tearDownClass(cls) -> None:
        runtime.reset()
        shutil.rmtree(cls.tmp, True)

    def test_01_fresh_schema_is_v27_with_solution_title(self) -> None:
        conn = sqlite3.connect(self.db_file)
        try:
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]), paths.SCHEMA_VERSION)
            columns = {
                str(row[1]) for row in conn.execute(
                    "PRAGMA table_info(question_solutions)")
            }
            self.assertIn("title", columns)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            conn.close()
        self.assertEqual(paths.SCHEMA_VERSION, 30)
        self.assertTrue(self.report.created)


if __name__ == "__main__":
    unittest.main()
