"""v7 → v8 图片 TikZ 字段迁移：只加 ``question_images.tikz_code``，原图地址不动。

运行：``.venv/Scripts/python.exe -m unittest tests.test_migrate_v8``
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, migrate_v8, service
from tests._bootstrap import SCHEMA  # noqa: E402


class MigrateV8Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "engine.v2.db"
        builder.build_engine(db_path=self.db_path, schema=SCHEMA)
        with service.session(self.db_path) as conn:
            migrate_v8.rollback(conn)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _columns(self) -> set[str]:
        with service.session(self.db_path) as conn:
            return {str(row[1]) for row in conn.execute(
                "PRAGMA table_info(question_images)")}

    def _seed_image(self) -> None:
        with service.session(self.db_path) as conn:
            # v18 两层模型：题干/题型挂 stems，问法属性挂 questions；图片按归属挂 question_id。
            conn.execute(
                "INSERT INTO stems (id, subject_id, stem, format_id) "
                "VALUES ('s_tikz001', 2, '题', 1)"
            )
            conn.execute(
                "INSERT INTO questions (id, stem_id, ordinal, prompt, "
                "difficulty_id, quality_id) VALUES ('q_tikz001', 's_tikz001', 1, '', 2, 2)"
            )
            conn.execute(
                "INSERT INTO question_images (question_id, belongs_to, path)"
                " VALUES ('q_tikz001', 'answer', '/static/uploads/original.png')"
            )
            conn.commit()

    def test_upgrade_adds_column_and_keeps_original_path(self) -> None:
        self._seed_image()
        self.assertNotIn("tikz_code", self._columns())
        with service.session(self.db_path) as conn:
            migrate_v8.upgrade(conn)
        self.assertIn("tikz_code", self._columns())
        with service.session(self.db_path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            row = conn.execute(
                "SELECT path, tikz_code FROM question_images WHERE question_id='q_tikz001'"
            ).fetchone()
        self.assertEqual(row[0], "/static/uploads/original.png")
        self.assertIsNone(row[1])
        self.assertTrue(self.db_path.with_name(
            self.db_path.name + ".pre-v8.bak").is_file())

    def test_upgrade_is_idempotent(self) -> None:
        with service.session(self.db_path) as conn:
            migrate_v8.upgrade(conn)
            migrate_v8.upgrade(conn)
            names = [str(row[1]) for row in conn.execute(
                "PRAGMA table_info(question_images)")]
        self.assertEqual(names.count("tikz_code"), 1)

    def test_rollback_drops_only_code_column(self) -> None:
        self._seed_image()
        with service.session(self.db_path) as conn:
            migrate_v8.upgrade(conn)
        self.assertIn("tikz_code", self._columns())
        with service.session(self.db_path) as conn:
            conn.execute(
                "UPDATE question_images SET tikz_code='\\draw (0,0)--(1,1);'"
                " WHERE question_id='q_tikz001'"
            )
            conn.commit()
            migrate_v8.rollback(conn)
        self.assertNotIn("tikz_code", self._columns())
        with service.session(self.db_path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 7)
            path = conn.execute(
                "SELECT path FROM question_images WHERE question_id='q_tikz001'"
            ).fetchone()[0]
        self.assertEqual(path, "/static/uploads/original.png")


if __name__ == "__main__":
    unittest.main()
