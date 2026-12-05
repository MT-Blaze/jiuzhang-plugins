"""v21 → v22 迁移契约：dim_regions 补全国县级行政区划（level=3）。

判定五件事：
1. 夹具确实是 v21 形态：user_version=21、370 行、老 CHECK 拒绝 level=3；
2. 升级后 user_version=22、3214 行、level=3 共 2844 行，foreign_key_check 与
   integrity_check 双绿，且先落了 .pre-v22.bak；
3. 抽查 10 个县：代码、名称、父级城市与父级层级逐条对上；
4. 二次升级幂等，行数不变、版本号不变；
5. 三类现场都不炸：老师占用了县级种子 id、代码已在库里、地级被改名（县级退回省级）。

运行：.venv/Scripts/python.exe -m unittest tests.test_migrate_v22 -v
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, migrate_v22, paths

from tests._bootstrap import SCHEMA  # noqa: E402

SAMPLES = (
    ("230621", "肇州县", "230600", 2),
    ("230604", "让胡路区", "230600", 2),
    ("130102", "长安区", "130100", 2),
    ("110101", "东城区", "110000", 1),
    ("310115", "浦东新区", "310000", 1),
    ("500240", "石柱土家族自治县", "500000", 1),
    ("150422", "巴林左旗", "150400", 2),
    ("440305", "南山区", "440300", 2),
    ("659001", "石河子市", "650000", 1),
    ("469021", "定安县", "460000", 1),
)


class MigrateV22Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v22-"))
        self.db_path = self.tmp / "engine.db"
        builder.build_engine(db_path=self.db_path, schema=SCHEMA)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        migrate_v22.rollback(self.conn)
        self.conn.commit()
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.conn.close()
        shutil.rmtree(self.tmp, True)

    def _rows(self) -> int:
        return int(
            self.conn.execute("SELECT COUNT(*) FROM dim_regions").fetchone()[0]
        )

    def _levels(self) -> dict[int, int]:
        return dict(
            self.conn.execute(
                "SELECT level, COUNT(*) FROM dim_regions GROUP BY level"
            ).fetchall()
        )

    def test_fixture_is_v21_shape(self) -> None:
        self.assertEqual(
            int(self.conn.execute("PRAGMA user_version").fetchone()[0]), 21
        )
        self.assertEqual(self._rows(), 370)
        self.assertEqual(self._levels(), {0: 2, 1: 34, 2: 334})
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO dim_regions (name, code, level, parent_id, sort_order) "
                "VALUES ('东城区', '110101', 3, 1, 1)"
            )
        self.conn.rollback()

    def test_upgrade_lands_2844_counties(self) -> None:
        self.assertTrue(migrate_v22.upgrade(self.conn))
        self.assertEqual(
            int(self.conn.execute("PRAGMA user_version").fetchone()[0]), 22
        )
        self.assertEqual(self._rows(), 3214)
        self.assertEqual(self._levels(), {0: 2, 1: 34, 2: 334, 3: 2844})
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(
            self.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok"
        )
        self.assertTrue(
            self.db_path.with_name(self.db_path.name + ".pre-v22.bak").is_file(),
            "迁移前必须落 .pre-v22.bak",
        )
        report = migrate_v22.last_report()
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.inserted, 2844)
        self.assertEqual(report.rows_before, 370)
        self.assertEqual(report.rows_after, 3214)
        self.assertTrue(report.rebuilt)
        self.assertEqual(report.parent_levels, {1: 117, 2: 2727})
        # 直筒子市（东莞 441900 / 中山 442000 / 儋州 460400 / 嘉峪关 620200 /
        # 梅河口 220581）在地级种子里已经是六位代码，按 code 去重跳过。
        self.assertEqual(report.skipped["代码已存在"], 5)

    def test_county_samples_hang_under_their_parent(self) -> None:
        migrate_v22.upgrade(self.conn)
        for code, name, parent_code, parent_level in SAMPLES:
            row = self.conn.execute(
                "SELECT id, name, code, level, parent_id FROM dim_regions "
                "WHERE code = ?",
                (code,),
            ).fetchone()
            self.assertIsNotNone(row, code)
            assert row is not None
            self.assertEqual(row["name"], name)
            self.assertEqual(row["level"], 3)
            parent = self.conn.execute(
                "SELECT name, code, level FROM dim_regions WHERE id = ?",
                (row["parent_id"],),
            ).fetchone()
            self.assertIsNotNone(parent)
            assert parent is not None
            self.assertEqual(parent["code"], parent_code)
            self.assertEqual(parent["level"], parent_level)

    def test_upgrade_is_idempotent(self) -> None:
        migrate_v22.upgrade(self.conn)
        first = migrate_v22.last_report()
        self.assertFalse(migrate_v22.upgrade(self.conn))
        self.assertEqual(self._rows(), 3214)
        self.assertEqual(
            int(self.conn.execute("PRAGMA user_version").fetchone()[0]), 22
        )
        self.assertIs(migrate_v22.last_report(), first, "幂等空跑不覆盖上次的账")

    def test_id_collision_renumbers_only_that_row(self) -> None:
        # 老师自建了一个区划，正好占住县级种子的第一个 id（371）。
        self.conn.execute(
            "INSERT INTO dim_regions (id, name, code, level, parent_id, sort_order) "
            "VALUES (371, '测试区', '999001', 2, 71, 99)"
        )
        self.conn.commit()
        migrate_v22.upgrade(self.conn)
        self.assertEqual(self._rows(), 3215)
        self.assertEqual(
            int(
                self.conn.execute(
                    "SELECT COUNT(DISTINCT id) FROM dim_regions"
                ).fetchone()[0]
            ),
            3215,
        )
        report = migrate_v22.last_report()
        assert report is not None
        self.assertEqual(report.renumbered, 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT name FROM dim_regions WHERE id = 371"
            ).fetchone()["name"],
            "测试区",
        )
        # 其余 2843 县仍拿自己的种子 id，东城区挪到队尾而不是把整段平移。
        self.assertEqual(
            self.conn.execute(
                "SELECT id FROM dim_regions WHERE code = '110101'"
            ).fetchone()["id"],
            3215,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT id FROM dim_regions WHERE code = '230621'"
            ).fetchone()["id"],
            1013,
        )

    def test_existing_code_is_skipped(self) -> None:
        # 老师手工把肇州县当成了地级节点：代码已在库里，迁移只跳过、不覆盖。
        self.conn.execute(
            "INSERT INTO dim_regions (name, code, level, parent_id, sort_order) "
            "VALUES ('肇州县', '230621', 2, 71, 88)"
        )
        self.conn.commit()
        migrate_v22.upgrade(self.conn)
        rows = self.conn.execute(
            "SELECT name, level FROM dim_regions WHERE code = '230621'"
        ).fetchall()
        self.assertEqual([(row["name"], row["level"]) for row in rows], [("肇州县", 2)])
        self.assertEqual(self._rows(), 3214)
        self.assertEqual(self._levels()[3], 2843)
        report = migrate_v22.last_report()
        assert report is not None
        self.assertEqual(report.skipped["代码已存在"], 6)
        self.assertEqual(report.inserted, 2843)

    def test_renamed_city_falls_back_to_province(self) -> None:
        # 老师改过大庆的区划代码：2306 前缀不再命中地级，县级退回黑龙江省下。
        self.conn.execute(
            "UPDATE dim_regions SET code = '230601' WHERE code = '230600'"
        )
        self.conn.commit()
        migrate_v22.upgrade(self.conn)
        row = self.conn.execute(
            "SELECT p.name AS parent_name, p.level AS parent_level, p.code AS parent_code "
            "FROM dim_regions c JOIN dim_regions p ON p.id = c.parent_id "
            "WHERE c.code = '230621'"
        ).fetchone()
        self.assertEqual(
            (row["parent_name"], row["parent_level"], row["parent_code"]),
            ("黑龙江", 1, "230000"),
        )
        report = migrate_v22.last_report()
        assert report is not None
        self.assertEqual(report.parent_levels[1], 126)
        self.assertEqual(report.parent_levels[2], 2718)

    def test_builder_routes_v21_database_into_current_version(self) -> None:
        self.conn.close()
        report = builder.build_engine(db_path=self.db_path, schema=SCHEMA)
        self.assertFalse(report.created, "v21 库必须就地迁移，不许重建")
        self.assertEqual(report.counts["dim_regions"], 3214)
        check = sqlite3.connect(self.db_path)
        try:
            # builder 会一路升到当前版本（v23 起是 23），不是停在 v22。
            self.assertEqual(
                int(check.execute("PRAGMA user_version").fetchone()[0]),
                paths.SCHEMA_VERSION,
            )
            self.assertEqual(check.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            check.close()
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row


if __name__ == "__main__":
    unittest.main()
