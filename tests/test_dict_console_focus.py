"""考点树（同步 / 一轮 / 二轮）：结构、DAO、xlsx 解析与前端接线。

运行：``python -m unittest tests.test_dict_console_focus``
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests._bootstrap import PLUGIN_ROOT, SCHEMA  # noqa: E402
from backend.bank_engine import (  # noqa: E402
    builder, console_catalog, dao_base, dao_focus, focus_xlsx, migrate_v17, paths,
)

CONSOLE_DIR = PLUGIN_ROOT / "dist" / "dict"
SHEET_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    "<sheetData>"
    '<row r="1"><c r="B1" t="inlineStr"><is><t>章</t></is></c>'
    '<c r="C1" t="inlineStr"><is><t>讲</t></is></c>'
    '<c r="D1" t="inlineStr"><is><t>建议考点</t></is></c></row>'
    '<row r="2"><c r="A2" t="inlineStr"><is><t>1</t></is></c>'
    '<c r="B2" t="inlineStr"><is><t>第1章</t></is></c>'
    '<c r="C2" t="inlineStr"><is><t>讲1</t></is></c>'
    '<c r="D2" t="inlineStr"><is><t>考点1</t></is></c>'
    '<c r="E2" t="inlineStr"><is><t>2021</t></is></c></row>'
    '<row r="3"><c r="A3" t="inlineStr"><is><t>注：年份列不导入</t></is></c></row>'
    '<row r="4"><c r="B4" t="inlineStr"><is><t>第2章</t></is></c>'
    '<c r="C4" t="inlineStr"><is><t>讲2</t></is></c></row>'
    '<row r="5"><c r="B5" t="inlineStr"><is><t>第2章</t></is></c>'
    '<c r="C5" t="inlineStr"><is><t>讲2</t></is></c>'
    '<c r="D5" t="inlineStr"><is><t>考点2</t></is></c></row>'
    "</sheetData></worksheet>"
)


class FocusSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="focus-tree-"))
        cls.db_path = cls.tmp / "engine.v2.db"
        builder.build_engine(db_path=cls.db_path, schema=SCHEMA)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    def test_fresh_build_carries_focus_table(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            # 结构版单单源在 paths.SCHEMA_VERSION，不在测试里写死
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]),
                paths.SCHEMA_VERSION)
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertIn("exam_focus_nodes", names)
            indexes = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'")}
            self.assertIn("ix_exam_focus_nodes_tree_parent", indexes)
            self.assertIn("ux_exam_focus_nodes_tree_sibling_name", indexes)
            self.assertIn("exam_focus_nodes", builder.BASE_TABLES)
        finally:
            conn.close()

    def test_migrate_v17_is_idempotent(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertFalse(migrate_v17.upgrade(conn))
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]),
                paths.SCHEMA_VERSION)
        finally:
            conn.close()


class FocusDaoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="focus-dao-"))
        cls.conn = dao_base.connect(cls.tmp / "engine.v2.db")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        shutil.rmtree(cls.tmp, True)

    def test_trees_are_isolated_and_crud_round_trips(self) -> None:
        root = dao_focus.create_node(self.conn, "sync", "  根节点 ")
        child = dao_focus.create_node(self.conn, "sync", "子节点", root.id)
        self.assertEqual(root.name, "根节点")
        self.assertEqual(child.parent_id, root.id)
        default = [node for node in dao_focus.list_tree(self.conn, "sync")
                   if node.parent_id == child.id]
        self.assertEqual([node.name for node in default], ["考点一"])
        self.assertEqual(dao_focus.list_tree(self.conn, "round1"), [])
        renamed = dao_focus.rename_node(self.conn, "sync", child.id, "子节点改名")
        self.assertEqual(renamed.name, "子节点改名")
        with self.assertRaises(dao_focus.FocusConflictError):
            dao_focus.create_node(self.conn, "sync", "子节点改名", root.id)
        removed = dao_focus.delete_node(self.conn, "sync", root.id)
        self.assertEqual(removed, 3)
        self.assertEqual(dao_focus.list_tree(self.conn, "sync"), [])

    def test_unknown_tree_and_cross_tree_parent_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            dao_focus.list_tree(self.conn, "ghost")
        root = dao_focus.create_node(self.conn, "round2", "二轮根")
        with self.assertRaises(ValueError):
            dao_focus.create_node(self.conn, "round1", "越树子节点", root.id)
        dao_focus.delete_node(self.conn, "round2", root.id)

    def test_move_node_reorders_only_siblings_and_clamps_position(self) -> None:
        chapter = dao_focus.create_node(self.conn, "sync", "排序章")
        talk = dao_focus.create_node(self.conn, "sync", "排序讲", chapter.id)
        default = [node for node in dao_focus.list_tree(self.conn, "sync")
                   if node.parent_id == talk.id]
        self.assertEqual([node.name for node in default], ["考点一"])
        dao_focus.delete_node(self.conn, "sync", default[0].id)
        first = dao_focus.create_node(self.conn, "sync", "考点A", talk.id)
        second = dao_focus.create_node(self.conn, "sync", "考点B", talk.id)
        third = dao_focus.create_node(self.conn, "sync", "考点C", talk.id)

        def siblings() -> list[str]:
            nodes = dao_focus.list_tree(self.conn, "sync")
            return [node.name for node in nodes
                    if node.parent_id == talk.id and node.tree == "sync"]

        dao_focus.move_node(self.conn, "sync", third.id, 1)
        self.assertEqual(siblings(), ["考点C", "考点A", "考点B"])
        dao_focus.move_node(self.conn, "sync", third.id, 99)
        self.assertEqual(siblings(), ["考点A", "考点B", "考点C"])
        dao_focus.move_node(self.conn, "sync", first.id, -5)
        self.assertEqual(siblings(), ["考点A", "考点B", "考点C"])
        orders = [node.sort_order for node in dao_focus.list_tree(self.conn, "sync")
                  if node.parent_id == talk.id]
        self.assertEqual(orders, [0, 1, 2])
        with self.assertRaises(ValueError):
            dao_focus.move_node(self.conn, "sync", second.id, "二号")
        dao_focus.delete_node(self.conn, "sync", chapter.id)

    def test_create_node_inserts_at_position_and_clamps(self) -> None:
        root = dao_focus.create_node(self.conn, "sync", "插入章")
        dao_focus.create_node(self.conn, "sync", "讲A", root.id)
        dao_focus.create_node(self.conn, "sync", "讲C", root.id)
        dao_focus.create_node(self.conn, "sync", "讲B", root.id, 2)
        dao_focus.create_node(self.conn, "sync", "讲D", root.id, 99)
        dao_focus.create_node(self.conn, "sync", "讲0", root.id, -3)

        def siblings() -> list:
            return [node for node in dao_focus.list_tree(self.conn, "sync")
                    if node.parent_id == root.id]

        self.assertEqual([node.name for node in siblings()],
                         ["讲0", "讲A", "讲B", "讲C", "讲D"])
        self.assertEqual([node.sort_order for node in siblings()], [0, 1, 2, 3, 4])
        with self.assertRaises(ValueError):
            dao_focus.create_node(self.conn, "sync", "讲X", root.id, "二号")
        dao_focus.delete_node(self.conn, "sync", root.id)

    def test_root_chapter_insert_keeps_requested_middle_position(self) -> None:
        roots = [dao_focus.create_node(self.conn, "round2", "根章" + str(i))
                 for i in range(1, 11)]
        inserted = dao_focus.create_node(self.conn, "round2", "插队章", None, 6)
        nodes = [node for node in dao_focus.list_tree(self.conn, "round2")
                 if node.parent_id is None]
        self.assertEqual([node.name for node in nodes][:7],
                         ["根章1", "根章2", "根章3", "根章4", "根章5", "插队章", "根章6"])
        self.assertEqual([node.sort_order for node in nodes], list(range(11)))
        self.assertEqual(nodes[5].id, inserted.id)
        for node in roots + [inserted]:
            dao_focus.delete_node(self.conn, "round2", node.id)

    def test_new_talk_gets_default_point_but_chapter_and_point_do_not(self) -> None:
        chapter = dao_focus.create_node(self.conn, "round2", "默认考点章")
        talk = dao_focus.create_node(self.conn, "round2", "默认考点讲", chapter.id)
        talk_kids = [node for node in dao_focus.list_tree(self.conn, "round2")
                     if node.parent_id == talk.id]
        self.assertEqual([node.name for node in talk_kids],
                         [dao_focus.DEFAULT_POINT_NAME])
        self.assertEqual(talk_kids[0].sort_order, 0)
        point = dao_focus.create_node(self.conn, "round2", "自有考点", talk.id)
        point_kids = [node for node in dao_focus.list_tree(self.conn, "round2")
                      if node.parent_id == point.id]
        self.assertEqual(point_kids, [])
        chapter_kids = [node.name for node in dao_focus.list_tree(self.conn, "round2")
                        if node.parent_id == chapter.id]
        self.assertEqual(chapter_kids, ["默认考点讲"])
        dao_focus.delete_node(self.conn, "round2", chapter.id)

    def test_import_is_idempotent_and_counts_three_levels(self) -> None:
        triples = [
            ("第1章", "第1讲", "考点A"),
            ("第1章", "第1讲", "考点B"),
            ("第1章", "第2讲", "考点A"),
            ("第2章", "第1讲", "考点A"),
        ]
        first = dao_focus.import_tree(self.conn, "round1", triples)
        second = dao_focus.import_tree(self.conn, "round1", triples)
        self.assertEqual((first.chapters, first.talks, first.points), (2, 3, 4))
        self.assertEqual(first.created, 9)
        self.assertEqual(first.existing, 0)
        self.assertEqual(second.created, 0)
        self.assertEqual(second.existing, 9)
        self.assertEqual(len(dao_focus.list_tree(self.conn, "round1")), 9)
        for node in dao_focus.list_tree(self.conn, "round1"):
            if node.parent_id is None:
                dao_focus.delete_node(self.conn, "round1", node.id)


class FocusXlsxTest(unittest.TestCase):
    def test_reads_only_chapter_talk_point_and_skips_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.xlsx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("xl/worksheets/sheet1.xml", SHEET_XML)
            triples = focus_xlsx.read_triples(path)
        self.assertEqual(triples, [
            ("第1章", "讲1", "考点1"),
            ("第2章", "讲2", "考点2"),
        ])


class FocusConsoleWiringTest(unittest.TestCase):
    def test_catalog_has_no_focus_tabs(self) -> None:
        """教研属性字典的二级标签只剩五个：三棵考点树已整层下架。"""
        teaching = next(
            category for category in console_catalog.CATEGORIES
            if category["key"] == "teaching"
        )
        self.assertEqual(
            [sub["label"] for sub in teaching["subs"]],
            ["知识点", "教材对照", "学科思想", "解题方法", "核心素养"],
        )
        keys = [sub["key"] for sub in teaching["subs"]]
        for key in ("focus-sync", "focus-round1", "focus-round2"):
            self.assertNotIn(key, keys)
        self.assertFalse(any(
            sub.get("mode") == "focus-tree" for sub in teaching["subs"]
        ))

    def test_focus_assets_are_gone(self) -> None:
        """三棵考点树整层下架：七个前端资产已从磁盘删除，页面与面板不再引用。"""
        assets = ("focus_tree.js", "focus_fold.js", "focus_columns.js",
                  "focus_order.js", "focus_menu.js", "focus_draft.js",
                  "dict_console_focus.css")
        for name in assets:
            self.assertFalse((CONSOLE_DIR / name).exists(), name)
        panels = (CONSOLE_DIR / "panels.js").read_text(encoding="utf-8")
        self.assertNotIn("DcFocusTree", panels)
        self.assertNotIn("focus-tree", panels)
        html = (PLUGIN_ROOT / "dist" / "dict.html").read_text(encoding="utf-8")
        for name in assets:
            self.assertNotIn(name, html)
        catalog_text = (PLUGIN_ROOT / "backend" / "bank_engine"
                        / "console_catalog.py").read_text(encoding="utf-8")
        self.assertEqual(catalog_text.count('"mode": "focus-tree"'), 0)

    def test_routes_guard_writes_with_token(self) -> None:
        text = (PLUGIN_ROOT / "backend" / "focus_routes.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("Depends(require_write_token)"), 4)
        self.assertEqual(len(re.findall(r"@router\.(?:get|post|put|delete)", text)), 5)


if __name__ == "__main__":
    unittest.main()
