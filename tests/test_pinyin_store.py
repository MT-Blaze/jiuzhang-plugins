"""拼音落库的写入侧契约：新增 / 改名之后，行上的拼音必须是新的。

判定五件事：
1. 新建学校：dim_schools 四列（initials / pinyin / short_initials / short_pinyin）一次写全；
2. 改简称：short_initials / short_pinyin 跟着改，全称两列一个字不动；
3. 改全称：initials / pinyin 跟着改；
4. 区划新增 / 改名同样落两列（静态种子，但规则一致）；
5. upsert_school（建校走的那条路）也把四列写上；读侧遇到 NULL 行回退现算并记 warning。

运行：.venv/Scripts/python.exe -m unittest tests.test_pinyin_store -v
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from backend.bank_engine import (
    builder,
    compat_api,
    dao_console,
    dao_dimensions,
    dict_pinyin,
    pinyin_store,
    runtime,
)

from tests._bootstrap import SCHEMA  # noqa: E402


def _row(conn: sqlite3.Connection, table: str, **where: object) -> sqlite3.Row | None:
    clause = " AND ".join(key + " = ?" for key in where)
    return conn.execute(
        "SELECT * FROM " + table + " WHERE " + clause, list(where.values())
    ).fetchone()


class SchoolWriteTest(unittest.TestCase):
    """字典控制台的新增 / 改名：一套通用 CRUD，落拼音挂在写入之后。"""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pinyin-store-"))
        self.db_path = self.tmp / "engine.db"
        builder.build_engine(db_path=self.db_path, schema=SCHEMA)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.conn.close()
        shutil.rmtree(self.tmp, True)

    def test_01_new_school_lands_four_spelling_columns(self) -> None:
        school = dao_console.insert_row(self.conn, "dim_schools", {
            "name": "拼音探针中学",
            "short_name": "拼中",
            "code": "sch_pinyin0001",
            "region": "哈尔滨",
        })
        row = _row(self.conn, "dim_schools", id=school.id)
        assert row is not None
        self.assertEqual(
            (row["initials"], row["pinyin"], row["short_initials"], row["short_pinyin"]),
            ("pytzzx", "pinyintanzhenzhongxue", "pz", "pinzhong"),
            "新建学校必须一次写全四列",
        )

    def test_02_renaming_the_short_name_updates_only_the_short_spellings(self) -> None:
        school = dao_console.insert_row(self.conn, "dim_schools", {
            "name": "拼音探针中学",
            "short_name": "拼中",
            "code": "sch_pinyin0002",
            "region": "哈尔滨",
        })
        before = _row(self.conn, "dim_schools", id=school.id)
        assert before is not None
        dao_console.update_row(self.conn, "dim_schools", int(school.id),
                               {"short_name": "拼音一中"})
        after = _row(self.conn, "dim_schools", id=school.id)
        assert after is not None
        self.assertEqual((after["short_initials"], after["short_pinyin"]),
                         ("pyyz", "pinyinyizhong"))
        self.assertEqual(after["initials"], before["initials"], "全称没改，首字母不该动")
        self.assertEqual(after["pinyin"], before["pinyin"], "全称没改，全拼不该动")

    def test_03_renaming_the_full_name_updates_the_full_spellings(self) -> None:
        school = dao_console.insert_row(self.conn, "dim_schools", {
            "name": "拼音探针中学",
            "short_name": "拼中",
            "code": "sch_pinyin0003",
            "region": "哈尔滨",
        })
        dao_console.update_row(self.conn, "dim_schools", int(school.id),
                               {"name": "拼音改名中学"})
        after = _row(self.conn, "dim_schools", id=school.id)
        assert after is not None
        self.assertEqual((after["initials"], after["pinyin"]),
                         ("pygmzx", "pinyingaimingzhongxue"))
        self.assertEqual((after["short_initials"], after["short_pinyin"]),
                         ("pz", "pinzhong"), "简称没改，简称拼音不该动")

    def test_04_new_and_renamed_region_lands_two_spelling_columns(self) -> None:
        region = dao_console.insert_row(self.conn, "dim_regions", {
            "name": "拼音探针区",
            "code": "999998",
            "level": 1,
            "sort_order": 999,
        })
        row = _row(self.conn, "dim_regions", id=region.id)
        assert row is not None
        self.assertEqual((row["initials"], row["pinyin"]),
                         ("pytzq", "pinyintanzhenqu"))
        dao_console.update_row(self.conn, "dim_regions", int(region.id),
                               {"name": "肇州县"})
        renamed = _row(self.conn, "dim_regions", id=region.id)
        assert renamed is not None
        self.assertEqual((renamed["initials"], renamed["pinyin"]),
                         ("zzx", "zhaozhouxian"))

    def test_05_null_row_falls_back_to_a_fresh_calculation_with_a_warning(self) -> None:
        self.conn.execute(
            "UPDATE dim_regions SET initials = NULL, pinyin = NULL WHERE name = ?",
            ("肇州县",),
        )
        self.conn.commit()
        regions = [asdict(item) for item in dao_dimensions.list_regions(self.conn)]
        with self.assertLogs("jzo.plugin.org.jiuzhang.bank-engine", level="WARNING") as logs:
            out = dict_pinyin.with_stored_pinyin(regions, label="regions")
        self.assertTrue(any("拼音列为空" in line for line in logs.output), logs.output)
        hit = [row for row in out if row["name"] == "肇州县"]
        self.assertEqual(len(hit), 1)
        self.assertEqual((hit[0]["initials"], hit[0]["pinyin"]),
                         ("zzx", "zhaozhouxian"), "NULL 行回退现算，不能让老师搜不到")


class UpsertSchoolTest(unittest.TestCase):
    """建校走 bank.provider.upsert_school：同一份口径，四列一次写全。"""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pinyin-upsert-"))
        runtime.configure(
            plugin_dir=Path(__file__).resolve().parents[1] / "src" / "org.jiuzhang.bank-engine",
            workspace_data_dir=self.tmp,
            workspace_id="pinyin-test",
            root_data_dir=self.tmp,
        )
        self.addCleanup(runtime.reset)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        builder.build_engine(schema=SCHEMA)
        self.path = runtime.workspace_data_dir() / "banks" / "org.jiuzhang.bank-engine.v2.db"

    def test_01_upsert_writes_four_columns_and_rename_keeps_them_in_sync(self) -> None:
        compat_api.upsert_school(
            {"id": "sch_pinyin0009", "full_name": "拼音探针中学", "short_name": "拼中"},
            "哈尔滨",
        )
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            row = _row(conn, "dim_schools", code="sch_pinyin0009")
            assert row is not None
            self.assertEqual(
                (row["initials"], row["pinyin"], row["short_initials"], row["short_pinyin"]),
                ("pytzzx", "pinyintanzhenzhongxue", "pz", "pinzhong"),
            )
            # 同一个 code 再报一次、简称换了：四列都要跟着新的名字重算。
            compat_api.upsert_school(
                {"id": "sch_pinyin0009", "full_name": "拼音探针二中", "short_name": "拼音二中"},
                "哈尔滨",
            )
            renamed = _row(conn, "dim_schools", code="sch_pinyin0009")
            assert renamed is not None
            self.assertEqual(
                (renamed["initials"], renamed["pinyin"],
                 renamed["short_initials"], renamed["short_pinyin"]),
                ("pytzez", "pinyintanzhenerzhong", "pyez", "pinyinerzhong"),
            )
        finally:
            conn.close()


class SpellingsTest(unittest.TestCase):
    """算法口径：落库的就是 pinyin_pair 的结果，一个词一个串。"""

    def test_01_school_values_pair_the_full_and_short_names(self) -> None:
        self.assertEqual(
            pinyin_store.school_values("哈尔滨市第三中学校", "哈三中"),
            ("hebsdszxx", "haerbinshidisanzhongxuexiao", "hsz", "hasanzhong"),
        )
        self.assertEqual(pinyin_store.region_values("肇州县"), ("zzx", "zhaozhouxian"))
        self.assertEqual(pinyin_store.region_values(""), ("", ""))


if __name__ == "__main__":
    unittest.main()
