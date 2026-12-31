"""v24 → v25 迁移契约：百强中学并入现成库（升级后自动出现）。

判定七件事：
1. 夹具确实是 v24 老库形态：user_version=24、dim_schools 只有 347 行基线；
2. 升级后 user_version=25、补进 89 所、跳过 11 所（重名 / 同校异写），
   人大附中 / 衡水中学 / 成都七中的拼音四列与 region_id 全部正确，
   先落 .pre-v25.bak，integrity / foreign_key 双绿；
3. 二次升级幂等：版本不动、0 新增、备份不叠加；
4. 老师删掉的百强校不会被复活（(id, code) 指纹还在，就一个都不补）；
5. 升级中途抛错整段回滚：版本仍是 24、一行没多；
6. builder 打开 v24 老库会自动补到 v25（不用手跑 CLI）；
7. 老师手建的同名学校（随机 sch_ 号）不算这批的指纹：其余学校照补，老师那行不动。

运行：.venv/Scripts/python.exe -m unittest tests.test_migrate_v25 -v
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.bank_engine import (builder, migrate_v25, paths, pinyin_store,
                                 regions, runtime, seeding)

from tests._bootstrap import SCHEMA  # noqa: E402

# 出厂基线（不含百强批）与抽查样本。
BASELINE = seeding.EXPECTED_COUNTS["dim_schools"] - len(seeding.TOP100_BATCH)
BATCH = len(seeding.TOP100_BATCH)
SAMPLES = (
    ("中国人民大学附属中学", "人大附中", "北京"),
    ("河北衡水中学", "衡水中学", "河北衡水"),
    ("成都市第七中学", "成都七中", "四川成都"),
)


def _version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _count(conn: sqlite3.Connection, table: str = "dim_schools") -> int:
    return int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])


class MigrateV25Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v25-"))
        runtime.configure(workspace_data_dir=self.tmp)
        self.db_path = paths.engine_db_path()
        builder.build_engine(schema=SCHEMA)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        # 打开 FK 后多行 DELETE 会去开临时库文件，本机沙箱下会报
        # unable to open database file（同 migrate_v24.rollback 的坑）：临时库放内存。
        self.conn.execute("PRAGMA temp_store = MEMORY")
        self.conn.execute("PRAGMA foreign_keys = ON")
        # 撤成 v24 老库：删掉建库时带进来的百强批，版本号退回 24。
        self.conn.execute("DELETE FROM dim_schools WHERE id > ?", (BASELINE,))
        self.conn.execute("PRAGMA user_version = 24")
        self.conn.commit()
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.conn.close()
        runtime.reset()
        shutil.rmtree(self.tmp, True)

    def _row(self, name: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT name, short_name, code, region, region_id, initials, pinyin, "
            "short_initials, short_pinyin FROM dim_schools WHERE name = ?", (name,)
        ).fetchone()

    # ---- 1. 夹具 ----
    def test_01_fixture_is_v24_without_the_batch(self) -> None:
        self.assertEqual(_version(self.conn), 24)
        self.assertEqual(_count(self.conn), BASELINE)
        self.assertIsNone(self._row("中国人民大学附属中学"))
        self.assertEqual(BATCH, 89, "百强批实收 89 所（100 条里 11 条与基线重名）")

    # ---- 2. 升级 ----
    def test_02_upgrade_imports_the_batch_with_pinyin_and_region(self) -> None:
        self.assertTrue(migrate_v25.upgrade(self.conn))
        self.assertEqual(_version(self.conn), 25)
        self.assertEqual(_count(self.conn), BASELINE + BATCH)

        report = migrate_v25.last_report()
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.version_from, 24)
        self.assertEqual(report.total_before, BASELINE)
        self.assertEqual(report.total_after, BASELINE + BATCH)
        self.assertEqual(report.imported.inserted_count, BATCH)
        self.assertEqual(report.imported.skipped_count, 11)
        self.assertEqual(report.reason_counts(), {"同校异写": 3, "重名": 8})
        self.assertGreater(report.elapsed_ms, 0)

        for name, short_name, region_text in SAMPLES:
            row = self._row(name)
            self.assertIsNotNone(row, name + " 该补进来")
            assert row is not None
            self.assertEqual(row["short_name"], short_name)
            self.assertEqual(row["region"], region_text)
            self.assertEqual(int(row["region_id"]), regions.match_region_id(region_text))
            spellings = pinyin_store.school_values(name, short_name)
            self.assertEqual(
                (row["initials"], row["pinyin"], row["short_initials"],
                 row["short_pinyin"]),
                spellings,
                name + " 的拼音四列要走 pinyin_store 的同一套口径",
            )

        self.assertTrue(
            self.db_path.with_name(self.db_path.name + ".pre-v25.bak").is_file(),
            "迁移前必须落 .pre-v25.bak",
        )
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(
            self.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertTrue(any("user_version = 25" in line for line in report.lines()))

    # ---- 3. 幂等 ----
    def test_03_second_upgrade_is_a_no_op(self) -> None:
        migrate_v25.upgrade(self.conn)
        first = migrate_v25.last_report()
        self.assertFalse(migrate_v25.upgrade(self.conn), "二次升级必须是空操作")
        self.assertIs(migrate_v25.last_report(), first, "空跑不覆盖上次的账")
        self.assertEqual(_version(self.conn), 25)
        self.assertEqual(_count(self.conn), BASELINE + BATCH)
        backups = list(self.tmp.rglob("*.pre-v25.bak*"))
        self.assertEqual(len(backups), 1, "备份不叠加")

    # ---- 4. 不复活 ----
    def test_04_deleted_school_is_not_resurrected(self) -> None:
        name = "中国人民大学附属中学"
        migrate_v25.upgrade(self.conn)
        self.conn.execute("DELETE FROM dim_schools WHERE name = ?", (name,))
        self.conn.execute("PRAGMA user_version = 24")
        self.conn.commit()
        self.assertEqual(_count(self.conn), BASELINE + BATCH - 1)

        self.assertTrue(migrate_v25.upgrade(self.conn))
        report = migrate_v25.last_report()
        assert report is not None
        self.assertEqual(_version(self.conn), 25)
        self.assertEqual(_count(self.conn), BASELINE + BATCH - 1, "删了就是删了")
        self.assertIsNone(self._row(name), "被老师删掉的百强校不许复活")
        self.assertEqual(report.imported.inserted_count, 0)
        self.assertIn(
            (name, "历史批次已入库、后被删除：不复活"),
            [(row.name, row.reason) for row in report.imported.skipped],
        )

    # ---- 5. 失败回滚 ----
    def test_05_failure_rolls_the_whole_migration_back(self) -> None:
        with mock.patch.object(
            migrate_v25.school_top100, "import_schools",
            side_effect=RuntimeError("boom"),
        ):
            with self.assertRaises(RuntimeError):
                migrate_v25.upgrade(self.conn)
        self.assertEqual(_version(self.conn), 24, "失败不许把版本号写上去")
        self.assertEqual(_count(self.conn), BASELINE)
        self.assertEqual(
            _count(self.conn, "dim_schools") - BASELINE, 0, "失败不许留下半行")

    # ---- 6. builder 自动补 ----
    def test_06_builder_migrates_an_existing_v24_database(self) -> None:
        report = builder.build_engine(schema=SCHEMA)
        self.assertFalse(report.created, "老库原地升级，不许重建")
        self.assertEqual(_version(self.conn), paths.SCHEMA_VERSION)
        self.assertEqual(_count(self.conn), BASELINE + BATCH)

    # ---- 7. 老师手建的同名学校不挡整批 ----
    def test_07_teacher_created_namesake_does_not_block_the_batch(self) -> None:
        name, short_name = "河北衡水中学", "衡水中学"
        spellings = pinyin_store.school_values(name, short_name)
        self.conn.execute(
            "INSERT INTO dim_schools "
            "(id, name, short_name, code, region, region_id, "
            "initials, pinyin, short_initials, short_pinyin) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (BASELINE + 1, name, short_name, "sch_00112233445566778899",
             "河北衡水", regions.match_region_id("河北衡水"), *spellings),
        )
        self.conn.commit()

        self.assertTrue(migrate_v25.upgrade(self.conn))
        report = migrate_v25.last_report()
        assert report is not None
        self.assertEqual(report.imported.inserted_count, BATCH - 1)
        self.assertEqual(report.imported.skipped_count, 12)
        row = self._row(name)
        assert row is not None
        self.assertEqual(
            row["code"], "sch_00112233445566778899",
            "老师建的那行一个字都不许动",
        )
        self.assertEqual(_count(self.conn), BASELINE + BATCH)


class FreshBuildV25Test(unittest.TestCase):
    """出厂库直接就是 v25：建库种子已带百强批，升级后不会重复补。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="fresh-v25-"))
        runtime.configure(workspace_data_dir=cls.tmp)
        cls.report = builder.build_engine(schema=SCHEMA)
        cls.db_file = paths.engine_db_path()

    @classmethod
    def tearDownClass(cls) -> None:
        runtime.reset()
        shutil.rmtree(cls.tmp, True)

    def test_01_fresh_schema_is_v25_with_the_batch(self) -> None:
        conn = sqlite3.connect(self.db_file)
        try:
            self.assertEqual(_version(conn), paths.SCHEMA_VERSION)
            self.assertEqual(_count(conn), BASELINE + BATCH)
            for name, _, _ in SAMPLES:
                row = conn.execute(
                    "SELECT COUNT(*) FROM dim_schools WHERE name = ?", (name,)
                ).fetchone()
                self.assertEqual(int(row[0]), 1, name)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            conn.close()

    def test_02_build_report_matches_paths_version(self) -> None:
        self.assertTrue(self.report.created)
        self.assertEqual(Path(self.report.db_path), self.db_file)
        self.assertEqual(paths.SCHEMA_VERSION, 30)


if __name__ == "__main__":
    unittest.main()
