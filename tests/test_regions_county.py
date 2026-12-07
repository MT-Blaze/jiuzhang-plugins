"""县级行政区划种子契约：2844 行 level=3 的口径、来源与挂接规则。

判定六件事：
1. 快照来源可追溯：URL / 仓库 / MIT 许可 / 获取时间 / 原始行数都写在 [meta] 里；
2. 派生行数落在 2800~2900，且既有 370 行的 id 一个没动（371 起连续编号）；
3. 名称是原行政区划名，不裁剪后缀、不改写民族名；
4. 父级挂载：先按代码前四位找地级，直辖市下辖区 / 省直管县 / 兵团市退回省级；
5. 台湾 / 香港 / 澳门不进 level=3（国标只有省级占位码）；
6. 落库后 dim_regions 的层级分布与 foreign_key_check 都对得上。

运行：.venv/Scripts/python.exe -m unittest tests.test_regions_county -v
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
import shutil
from pathlib import Path

from backend.bank_engine import builder, paths
from backend.bank_engine.seeds import region_county_seed as county_seed
from backend.bank_engine.seeds.region_seed import (
    BASE_REGION_ROWS,
    COUNTY_ROWS,
    REGION_ROWS,
)
from backend.bank_engine.seeds.school_seed import SCHOOL_ROWS

from tests._bootstrap import SCHEMA  # noqa: E402

# (县级代码, 原行政区划名, 期望父级代码, 期望父级层级)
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


class CountySeedContractTest(unittest.TestCase):
    def test_snapshot_keeps_its_provenance(self) -> None:
        meta = county_seed.RAW_META
        self.assertEqual(meta["license"], "MIT")
        self.assertIn("xiangyuecn/AreaCity-JsSpider-StatsGov", str(meta["source_repo"]))
        self.assertTrue(str(meta["source_url"]).startswith("https://"))
        self.assertRegex(str(meta["fetched_at"]), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
        self.assertEqual(int(meta["raw_rows"]), len(county_seed.RAW_ROWS))
        self.assertEqual(
            int(meta["depth2_rows"]),
            sum(1 for row in county_seed.RAW_ROWS if row[2] == 2),
        )

    def test_row_counts_and_levels(self) -> None:
        self.assertEqual(len(BASE_REGION_ROWS), 370)
        self.assertEqual(len(REGION_ROWS), 3214)
        self.assertEqual(len(COUNTY_ROWS), 2844)
        self.assertGreaterEqual(len(COUNTY_ROWS), county_seed.MIN_COUNTY_ROWS)
        self.assertLessEqual(len(COUNTY_ROWS), county_seed.MAX_COUNTY_ROWS)
        self.assertEqual(
            {row[3] for row in COUNTY_ROWS}, {county_seed.COUNTY_LEVEL}
        )

    def test_existing_370_ids_are_untouched(self) -> None:
        # 省 / 市 / 宏观节点三段的历史 id 是契约，绝不重排。
        self.assertEqual([row[0] for row in BASE_REGION_ROWS[:34]], list(range(1, 35)))
        self.assertEqual(
            {row[3] for row in BASE_REGION_ROWS}, {0, 1, 2}
        )
        anchors = {row[0]: (row[1], row[2]) for row in BASE_REGION_ROWS}
        self.assertEqual(anchors[1], ("北京", "110000"))
        self.assertEqual(anchors[4], ("石家庄", "130100"))
        self.assertEqual(anchors[35], ("巴彦淖尔", "150800"))
        self.assertEqual(anchors[368], ("梅河口市", "220581"))
        self.assertEqual(anchors[369], ("全国", "000000"))
        self.assertEqual(anchors[370], ("东三省", "000001"))
        self.assertEqual([row[0] for row in COUNTY_ROWS], list(range(371, 3215)))

    def test_codes_are_unique_and_well_formed(self) -> None:
        codes = [row[2] for row in REGION_ROWS]
        self.assertEqual(len(codes), len(set(codes)))
        for code in (row[2] for row in COUNTY_ROWS):
            self.assertEqual(len(code), 6)
            self.assertTrue(code.isdigit())

    def test_names_keep_the_administrative_form(self) -> None:
        by_code = {row[2]: row[1] for row in COUNTY_ROWS}
        self.assertEqual(by_code["230621"], "肇州县")
        self.assertEqual(by_code["230604"], "让胡路区")
        self.assertEqual(by_code["500240"], "石柱土家族自治县")
        self.assertEqual(by_code["150423"], "巴林右旗")
        self.assertEqual(by_code["120116"], "滨海新区")
        # 名称带行政区划后缀，不做「去掉市/县/区」这种裁剪。
        # 唯一例外是青海「大柴旦行政委员会」（632825，县级），原名本就没有区/县/市/旗。
        odd = [
            name for name in by_code.values()
            if not name.endswith(("区", "县", "市", "旗"))
        ]
        self.assertEqual(odd, ["大柴旦行政委员会"])

    def test_parent_resolution_prefers_city_then_province(self) -> None:
        by_id = {row[0]: row for row in REGION_ROWS}
        by_code = {row[2]: row for row in REGION_ROWS}
        for code, name, parent_code, parent_level in SAMPLES:
            row = by_code[code]
            parent = by_id[row[4]]
            self.assertEqual(row[1], name)
            self.assertEqual(parent[2], parent_code)
            self.assertEqual(parent[3], parent_level)
        under_province = [
            row for row in COUNTY_ROWS if by_id[row[4]][3] == 1
        ]
        self.assertEqual(len(under_province), 117)
        self.assertEqual(
            {row[2][:2] for row in under_province},
            # 直辖市（11/12/31/50）、湖北 42、河南 41、海南 46、新疆 65
            {"11", "12", "31", "50", "42", "41", "46", "65"},
        )

    def test_taiwan_hongkong_macau_are_not_counties(self) -> None:
        prefixes = {row[2][:2] for row in COUNTY_ROWS}
        for excluded in county_seed.EXCLUDED_PREFIXES:
            self.assertNotIn(excluded, prefixes)

    def test_sort_order_is_dense_per_parent(self) -> None:
        grouped: dict[int, list[int]] = {}
        for row in COUNTY_ROWS:
            grouped.setdefault(row[4], []).append(row[5])
        for orders in grouped.values():
            self.assertEqual(sorted(orders), list(range(1, len(orders) + 1)))


class CountySeedInDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="county-seed-"))
        cls.db_path = cls.tmp / "engine.db"
        cls.report = builder.build_engine(db_path=cls.db_path, schema=SCHEMA)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    def test_built_database_has_three_levels(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            levels = dict(
                conn.execute(
                    "SELECT level, COUNT(*) FROM dim_regions GROUP BY level"
                ).fetchall()
            )
        finally:
            conn.close()
        self.assertEqual(levels, {0: 2, 1: 34, 2: 334, 3: 2844})
        self.assertEqual(self.report.counts["dim_regions"], 3214)

    def test_database_checks_are_clean(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]),
                paths.SCHEMA_VERSION,
            )
            orphans = conn.execute(
                "SELECT COUNT(*) FROM dim_regions c WHERE c.level = 3 "
                "AND NOT EXISTS (SELECT 1 FROM dim_regions p "
                "WHERE p.id = c.parent_id AND p.level IN (1, 2))"
            ).fetchone()[0]
            self.assertEqual(orphans, 0)
        finally:
            conn.close()

    def test_school_region_ids_still_point_at_city_rows(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM dim_schools WHERE region_id IS NULL"
                ).fetchone()[0],
                0,
            )
            # v22 的底线是「别把老学校吸进县区」。2026-12-07 百强批并入后，新学校
            # 若只有县级市可挂（海南琼海没有地级行），按现有 match_region_id 口径
            # 就该落县级；这条底线只管基线 347 行。
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM dim_schools WHERE region_id >= 371 "
                    "AND id <= ?",
                    (len(SCHOOL_ROWS),),
                ).fetchone()[0],
                0,
                "基线学校只挂省 / 地，不该被县级行吸走",
            )
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
