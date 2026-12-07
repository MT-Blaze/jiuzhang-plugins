"""v22 → v23 迁移契约：区划与学校的拼音落库（运行时不再现算）。

判定五件事：
1. 夹具确实是 v22 形态：user_version=22，两张表都还没有拼音列；
2. 升级后 user_version=23、六列齐全、3214 行区划 + 全部学校行回填，
   foreign_key_check / integrity_check 双绿，且先落了 .pre-v23.bak；
3. 二次升级幂等：版本不动、不再回填、备份不叠加；
4. 抽查 10 条区划拼音（黑龙江→hlj、大庆→dq、肇州县→zzx……）逐条对上；
5. 回滚能退回 v22（六列与两个索引一起消失），再升回来仍是 23。

运行：.venv/Scripts/python.exe -m unittest tests.test_migrate_v23 -v
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, migrate_v23, migrate_v24, paths, seeding

from tests._bootstrap import SCHEMA  # noqa: E402

# 抽查样本：（区划名, 首字母, 全拼）。覆盖省 / 地 / 县三级与几个多音字地名。
SAMPLES = (
    ("黑龙江", "hlj", "heilongjiang"),
    ("大庆", "dq", "daqing"),
    ("肇州县", "zzx", "zhaozhouxian"),
    ("重庆", "cq", "chongqing"),
    ("哈尔滨", "heb", "haerbin"),
    ("北京", "bj", "beijing"),
    ("内蒙古", "nmg", "neimenggu"),
    ("让胡路区", "rhlq", "ranghuluqu"),
    ("浦东新区", "pdxq", "pudongxinqu"),
    ("东莞", "dg", "dongguan"),
)


class MigrateV23Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v23-"))
        self.db_path = self.tmp / "engine.db"
        builder.build_engine(db_path=self.db_path, schema=SCHEMA)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # 当前建库是 v25：先退掉知识点拼音（v24），再退 v23，夹具才是真正的 v22 形态。
        migrate_v24.rollback(self.conn)
        migrate_v23.rollback(self.conn)
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.conn.close()
        shutil.rmtree(self.tmp, True)

    def _version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def _columns(self, table: str) -> list[str]:
        return [str(row[1]) for row in self.conn.execute("PRAGMA table_info(" + table + ")")]

    def _count(self, table: str, where: str = "") -> int:
        sql = "SELECT COUNT(*) FROM " + table + (" WHERE " + where if where else "")
        return int(self.conn.execute(sql).fetchone()[0])

    def _index_names(self) -> set[str]:
        return {
            str(row[0])
            for row in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }

    # ---- 1. 夹具 ----
    def test_01_fixture_is_v22_shape(self) -> None:
        self.assertEqual(self._version(), 22)
        for table in ("dim_regions", "dim_schools"):
            columns = self._columns(table)
            for column in ("initials", "pinyin"):
                self.assertNotIn(column, columns, table + " 在 v22 不该有 " + column)
        self.assertNotIn("short_initials", self._columns("dim_schools"))
        self.assertNotIn("ix_dim_regions_pinyin", self._index_names())
        self.assertNotIn("ix_dim_schools_pinyin", self._index_names())

    # ---- 2. 升级 ----
    def test_02_upgrade_adds_columns_and_backfills_every_row(self) -> None:
        self.assertTrue(migrate_v23.upgrade(self.conn))
        self.assertEqual(self._version(), 23)
        self.assertEqual(
            self._columns("dim_regions")[-2:],
            ["initials", "pinyin"],
            "dim_regions 末尾多了两列",
        )
        self.assertEqual(
            self._columns("dim_schools")[-4:],
            ["initials", "pinyin", "short_initials", "short_pinyin"],
        )
        self.assertEqual(self._count("dim_regions"), 3214)
        self.assertEqual(
            self._count("dim_schools"), seeding.EXPECTED_COUNTS["dim_schools"])
        self.assertEqual(
            self._count("dim_regions", "initials IS NULL OR pinyin IS NULL"), 0)
        self.assertEqual(
            self._count(
                "dim_schools",
                "initials IS NULL OR pinyin IS NULL "
                "OR short_initials IS NULL OR short_pinyin IS NULL",
            ),
            0,
        )
        report = migrate_v23.last_report()
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.version_from, 22)
        self.assertEqual(report.fill.regions_filled, 3214)
        self.assertEqual(
            report.fill.schools_filled, seeding.EXPECTED_COUNTS["dim_schools"])
        self.assertIn("dim_regions.initials", report.columns_added)
        self.assertIn("dim_schools.short_pinyin", report.columns_added)
        self.assertGreater(report.fill.elapsed_ms, 0.0)
        self.assertIn("ix_dim_regions_pinyin", self._index_names())
        self.assertIn("ix_dim_schools_pinyin", self._index_names())
        indexes = {
            str(row[1]): int(row[2])
            for row in self.conn.execute("PRAGMA index_list(dim_regions)")
        }
        self.assertEqual(indexes.get("ix_dim_regions_pinyin"), 0, "只建普通索引")
        self.assertTrue(
            self.db_path.with_name(self.db_path.name + ".pre-v23.bak").is_file(),
            "迁移前必须落 .pre-v23.bak",
        )
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(
            self.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    # ---- 3. 幂等 ----
    def test_03_second_upgrade_is_a_no_op(self) -> None:
        migrate_v23.upgrade(self.conn)
        first = migrate_v23.last_report()
        before = (
            self._count("dim_regions"),
            self._count("dim_schools"),
            self._count("dim_regions", "pinyin IS NULL"),
        )
        self.assertFalse(migrate_v23.upgrade(self.conn), "二次升级必须是空操作")
        self.assertIs(migrate_v23.last_report(), first, "空跑不覆盖上次的账")
        self.assertEqual(
            before,
            (
                self._count("dim_regions"),
                self._count("dim_schools"),
                self._count("dim_regions", "pinyin IS NULL"),
            ),
        )
        backups = list(self.tmp.glob("engine.db.pre-v23.bak*"))
        self.assertEqual(len(backups), 1, "备份不叠加")

    # ---- 4. 抽查 ----
    def test_04_ten_region_samples_are_spelled_correctly(self) -> None:
        migrate_v23.upgrade(self.conn)
        for name, initials, full in SAMPLES:
            rows = self.conn.execute(
                "SELECT initials, pinyin FROM dim_regions WHERE name = ?", (name,)
            ).fetchall()
            self.assertEqual(len(rows), 1, name + " 在区划种子里该有且只有一行")
            self.assertEqual((rows[0][0], rows[0][1]), (initials, full), name)

    # ---- 5. 回滚 ----
    def test_05_rollback_returns_to_v22_and_back(self) -> None:
        migrate_v23.upgrade(self.conn)
        migrate_v23.rollback(self.conn)
        self.assertEqual(self._version(), 22)
        self.assertNotIn("pinyin", self._columns("dim_regions"))
        self.assertNotIn("short_pinyin", self._columns("dim_schools"))
        self.assertNotIn("ix_dim_regions_pinyin", self._index_names())
        self.assertTrue(migrate_v23.upgrade(self.conn))
        self.assertEqual(self._version(), 23)
        self.assertEqual(
            self._count("dim_regions", "pinyin IS NULL"), 0)


class FreshBuildPinyinTest(unittest.TestCase):
    """建库即落拼音：出厂库 / 重建库都不该留 NULL 等读侧回退。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="fresh-v23-"))
        cls.db_path = cls.tmp / "engine.db"
        cls.report = builder.build_engine(db_path=cls.db_path, schema=SCHEMA)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    def test_01_every_seeded_row_has_spellings(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]),
                paths.SCHEMA_VERSION)
            self.assertEqual(
                int(conn.execute(
                    "SELECT COUNT(*) FROM dim_regions WHERE pinyin IS NULL"
                ).fetchone()[0]),
                0,
            )
            self.assertEqual(
                int(conn.execute(
                    "SELECT COUNT(*) FROM dim_schools "
                    "WHERE pinyin IS NULL OR short_pinyin IS NULL"
                ).fetchone()[0]),
                0,
            )
            row = conn.execute(
                "SELECT initials, pinyin, short_initials, short_pinyin "
                "FROM dim_schools WHERE id = 258"
            ).fetchone()
            self.assertEqual(
                tuple(row),
                ("hebsdszxx", "haerbinshidisanzhongxuexiao", "hsz", "hasanzhong"),
                "哈三中：258 号，全称与简称各一份拼音",
            )
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
