"""v23 → v24 迁移契约：知识点拼音落库（运行时不再现算）。

判定六件事：
1. 夹具确实是 v23 形态：user_version=23、dim_knowledge_points 还没有拼音列；
2. 升级后 user_version=24、两列齐全、存量 3 条知识点逐条回填（hs / hanshu…）、
   integrity_check / foreign_key_check 双绿、两个普通索引到位、先落 .pre-v24.bak；
3. 二次升级幂等：版本不动、不再回填、备份不叠加；
4. 回滚能退回 v23（两列与两个索引一起消失），再升回来仍是 24；
5. 写入维护：add_point 建点、控制台改名都立刻重算拼音列；
6. 检索档位：q=hs / q=hanshu / q=函数 都回这 3 条，精确命中在前、子串命中在后。

运行：.venv/Scripts/python.exe -m unittest tests.test_migrate_v24 -v
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend import routes as engine_routes
from backend.bank_engine import (builder, dao_console, dao_linkage, migrate_v24,
                                 paths, pinyin_store, runtime)

from tests._bootstrap import SCHEMA  # noqa: E402

# 抽查样本：（知识点名, 首字母, 全拼）。验收要求的三条正是这三行。
POINTS = (
    ("函数", "hs", "hanshu"),
    ("函数奇偶性", "hsjox", "hanshujiouxing"),
    ("函数单调性与最值", "hsddxyzz", "hanshudandiaoxingyuzuizhi"),
)


def _seed_v23_points(conn: sqlite3.Connection) -> None:
    """按 v23 的形状（没有拼音列）种三条存量知识点，模拟老师的真实库。"""
    for index, (name, _, _) in enumerate(POINTS):
        conn.execute(
            "INSERT INTO dim_knowledge_points "
            "(id, name, code, sort_order, subject_id, parent_id) "
            "VALUES (?, ?, ?, ?, 2, NULL)",
            (9100001 + index, name, "KP_T24_%d" % index, index),
        )
    conn.commit()


class MigrateV24Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v24-"))
        # 引擎默认库路径落在 runtime 的工作区数据目录：接口用例直接走路由也不必换路径。
        runtime.configure(workspace_data_dir=self.tmp)
        self.db_path = paths.engine_db_path()
        builder.build_engine(schema=SCHEMA)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        migrate_v24.rollback(self.conn)
        _seed_v23_points(self.conn)
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.conn.close()
        runtime.reset()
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
    def test_01_fixture_is_v23_shape(self) -> None:
        self.assertEqual(self._version(), 23)
        columns = self._columns("dim_knowledge_points")
        self.assertNotIn("initials", columns)
        self.assertNotIn("pinyin", columns)
        self.assertNotIn("ix_dim_knowledge_points_pinyin", self._index_names())
        self.assertEqual(self._count("dim_knowledge_points"), 3)

    # ---- 2. 升级 + 回填 ----
    def test_02_upgrade_backfills_existing_points(self) -> None:
        self.assertTrue(migrate_v24.upgrade(self.conn))
        self.assertEqual(self._version(), 24)
        self.assertEqual(
            self._columns("dim_knowledge_points")[-2:], ["initials", "pinyin"]
        )
        for name, initials, full in POINTS:
            row = self.conn.execute(
                "SELECT initials, pinyin FROM dim_knowledge_points WHERE name = ?",
                (name,),
            ).fetchone()
            self.assertIsNotNone(row, name + " 该还在库里")
            assert row is not None
            self.assertEqual((row["initials"], row["pinyin"]), (initials, full), name)
        self.assertEqual(
            self._count("dim_knowledge_points", pinyin_store.KNOWLEDGE_MISSING), 0
        )
        report = migrate_v24.last_report()
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.version_from, 23)
        self.assertEqual(report.fill.knowledge_filled, 3)
        self.assertEqual(report.fill.knowledge_total, 3)
        self.assertIn("dim_knowledge_points.initials", report.columns_added)
        self.assertIn("dim_knowledge_points.pinyin", report.columns_added)
        self.assertIn("ix_dim_knowledge_points_initials", self._index_names())
        self.assertIn("ix_dim_knowledge_points_pinyin", self._index_names())
        indexes = {
            str(row[1]): int(row[2])
            for row in self.conn.execute("PRAGMA index_list(dim_knowledge_points)")
        }
        self.assertEqual(indexes.get("ix_dim_knowledge_points_pinyin"), 0, "只建普通索引")
        self.assertEqual(indexes.get("ix_dim_knowledge_points_initials"), 0)
        self.assertTrue(
            self.db_path.with_name(self.db_path.name + ".pre-v24.bak").is_file(),
            "迁移前必须落 .pre-v24.bak",
        )
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(
            self.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    # ---- 3. 幂等 ----
    def test_03_second_upgrade_is_a_no_op(self) -> None:
        migrate_v24.upgrade(self.conn)
        first = migrate_v24.last_report()
        before = self._count("dim_knowledge_points", "initials IS NULL")
        self.assertFalse(migrate_v24.upgrade(self.conn), "二次升级必须是空操作")
        self.assertIs(migrate_v24.last_report(), first, "空跑不覆盖上次的账")
        self.assertEqual(before, self._count("dim_knowledge_points", "initials IS NULL"))
        backups = list(self.tmp.rglob("*.pre-v24.bak*"))
        self.assertEqual(len(backups), 1, "备份不叠加")

    # ---- 4. 回滚 ----
    def test_04_rollback_returns_to_v23_and_back(self) -> None:
        migrate_v24.upgrade(self.conn)
        migrate_v24.rollback(self.conn)
        self.assertEqual(self._version(), 23)
        self.assertNotIn("pinyin", self._columns("dim_knowledge_points"))
        self.assertNotIn("ix_dim_knowledge_points_pinyin", self._index_names())
        self.assertTrue(migrate_v24.upgrade(self.conn))
        self.assertEqual(self._version(), 24)
        self.assertEqual(
            self._count("dim_knowledge_points", pinyin_store.KNOWLEDGE_MISSING), 0
        )

    # ---- 5. 写入维护 ----
    def test_05_writes_keep_spellings_current(self) -> None:
        migrate_v24.upgrade(self.conn)
        created = dao_linkage.add_point(self.conn, None, "反函数", subject_id=2)
        point_id = int(created.id)
        row = self.conn.execute(
            "SELECT initials, pinyin FROM dim_knowledge_points WHERE id = ?",
            (point_id,),
        ).fetchone()
        self.assertEqual((row["initials"], row["pinyin"]), ("fhs", "fanhanshu"))

        dao_console.update_row(
            self.conn, "dim_knowledge_points", point_id, {"name": "函数周期性"}
        )
        row = self.conn.execute(
            "SELECT initials, pinyin FROM dim_knowledge_points WHERE id = ?",
            (point_id,),
        ).fetchone()
        self.assertEqual(
            (row["initials"], row["pinyin"]), ("hszqx", "hanshuzhouqixing"),
            "改名后拼音必须跟着换，不许留在旧值上",
        )

    # ---- 6. 接口检索 ----
    def test_06_search_by_initials_full_pinyin_and_chinese(self) -> None:
        migrate_v24.upgrade(self.conn)
        for keyword in ("hs", "HS", "hanshu", "函数"):
            payload = engine_routes.engine_knowledge_points(
                q=keyword, subject_id=None, limit=20, offset=0
            )
            names = [item["name"] for item in payload["items"]]
            self.assertEqual(
                names, [name for name, _, _ in POINTS], keyword + " 该回这三条"
            )
            self.assertEqual(payload["total"], 3, keyword)
            first = payload["items"][0]
            self.assertEqual((first["initials"], first["pinyin"]), ("hs", "hanshu"))

    def test_07_exact_and_prefix_hits_rank_before_substrings(self) -> None:
        migrate_v24.upgrade(self.conn)
        dao_linkage.add_point(self.conn, None, "反函数", subject_id=2)
        payload = engine_routes.engine_knowledge_points(
            q="hs", subject_id=None, limit=20, offset=0)
        names = [item["name"] for item in payload["items"]]
        self.assertEqual(names[-1], "反函数", "子串命中只能排在精确 / 前缀命中之后")
        self.assertEqual(names[0], "函数", "首字母完全相等的排最前")
        payload = engine_routes.engine_knowledge_points(
            q="hanshu", subject_id=None, limit=20, offset=0
        )
        names = [item["name"] for item in payload["items"]]
        self.assertEqual(names[-1], "反函数")
        self.assertEqual(names[0], "函数")


class FreshBuildV24Test(unittest.TestCase):
    """出厂库直接就是 v24：建库收尾不留下待回填的 NULL。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="fresh-v24-"))
        runtime.configure(workspace_data_dir=cls.tmp)
        cls.report = builder.build_engine(schema=SCHEMA)
        cls.db_file = paths.engine_db_path()

    @classmethod
    def tearDownClass(cls) -> None:
        runtime.reset()
        shutil.rmtree(cls.tmp, True)

    def test_01_fresh_schema_is_v24_with_knowledge_columns(self) -> None:
        conn = sqlite3.connect(self.db_file)
        try:
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]),
                paths.SCHEMA_VERSION)
            columns = {
                str(row[1]) for row in conn.execute(
                    "PRAGMA table_info(dim_knowledge_points)")
            }
            self.assertIn("initials", columns)
            self.assertIn("pinyin", columns)
            self.assertEqual(
                int(conn.execute(
                    "SELECT COUNT(*) FROM dim_knowledge_points "
                    "WHERE initials IS NULL OR pinyin IS NULL"
                ).fetchone()[0]),
                0,
            )
            self.assertEqual(
                conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            conn.close()

    def test_02_build_report_matches_paths_version(self) -> None:
        self.assertTrue(self.report.created)
        self.assertEqual(Path(self.report.db_path), self.db_file)
        self.assertEqual(paths.SCHEMA_VERSION, 25)


if __name__ == "__main__":
    unittest.main()
