"""考点树 v26 下线契约：表已删、DAO 只留空壳、旧路径不 404。

考点/考向字典在 v26 整体下线（``exam_focus_nodes`` 已删除），本文件钉住：
1. 新建库不再有考点树表与索引，``BASE_TABLES`` 也不再声明；
2. ``dao_focus`` 只保留常量与异常，读恒为空、写抛 RuntimeError；
3. xlsx 解析逻辑保留，离线核对仍可用；
4. 前端入口与资产早已下架，路由旧路径保留但写接口 410。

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
    builder, console_catalog, dao_focus, focus_xlsx, paths,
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

    def test_fresh_build_has_no_focus_table(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            # 结构版本单源在 paths.SCHEMA_VERSION，不在测试里写死
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]),
                paths.SCHEMA_VERSION)
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertNotIn("exam_focus_nodes", names)
            indexes = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'")}
            self.assertNotIn("ix_exam_focus_nodes_tree_parent", indexes)
            self.assertNotIn("ux_exam_focus_nodes_tree_sibling_name", indexes)
            self.assertNotIn("exam_focus_nodes", builder.BASE_TABLES)
        finally:
            conn.close()


class FocusDaoShellTest(unittest.TestCase):
    def test_reads_are_empty_and_writes_are_gone(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            self.assertEqual(dao_focus.list_tree(conn, "sync"), [])
            self.assertEqual(dao_focus.ensure_tree("round1"), "round1")
            with self.assertRaises(ValueError):
                dao_focus.ensure_tree("ghost")
            for call in (
                lambda: dao_focus.get_node(conn, "sync", 1),
                lambda: dao_focus.create_node(conn, "sync", "根节点"),
                lambda: dao_focus.rename_node(conn, "sync", 1, "改名"),
                lambda: dao_focus.move_node(conn, "sync", 1, 0),
                lambda: dao_focus.delete_node(conn, "sync", 1),
                lambda: dao_focus.import_tree(conn, "sync", []),
            ):
                with self.assertRaises(RuntimeError):
                    call()
        finally:
            conn.close()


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

    def test_read_routes_are_empty_and_writes_are_410(self) -> None:
        from fastapi import HTTPException

        from backend import focus_routes

        for tree in focus_routes.TREES:
            body = focus_routes.focus_tree_list(tree)
            self.assertEqual(body["tree"], tree)
            self.assertEqual(body["nodes"], [])
        with self.assertRaises(HTTPException) as ctx:
            focus_routes.focus_tree_list("ghost")
        self.assertEqual(ctx.exception.status_code, 400)
        for call in (
            lambda: focus_routes.focus_node_create("sync", {"name": "x"}),
            lambda: focus_routes.focus_node_rename("sync", 1, {"name": "x"}),
            lambda: focus_routes.focus_node_order("sync", 1, {"sort_order": 0}),
            lambda: focus_routes.focus_node_delete("sync", 1),
        ):
            with self.assertRaises(HTTPException) as ctx2:
                call()
            self.assertEqual(ctx2.exception.status_code, 410)

    def test_routes_guard_writes_with_token(self) -> None:
        text = (PLUGIN_ROOT / "backend" / "focus_routes.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("Depends(require_write_token)"), 4)
        self.assertEqual(len(re.findall(r"@router\.(?:get|post|put|delete)", text)), 5)


if __name__ == "__main__":
    unittest.main()
