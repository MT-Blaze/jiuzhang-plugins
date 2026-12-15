"""考点树 v26 下线契约：表已删、空壳代码已清、旧资产与路由不再存在。

考点/考向字典在 v26 整体下线（``exam_focus_nodes`` 已删除），2026-12-15 清理时
把残留的 dao_focus / focus_xlsx / focus_routes 兼容壳与前端死资产一并删除。

运行：``python -m unittest tests.test_dict_console_focus``
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests._bootstrap import PLUGIN_ROOT, SCHEMA  # noqa: E402
from backend.bank_engine import builder, console_catalog, paths  # noqa: E402

CONSOLE_DIR = PLUGIN_ROOT / "dist" / "dict"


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
        """三棵考点树整层下架：前端资产与后端兼容壳均已删除，页面与面板不再引用。"""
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

    def test_focus_backend_shells_are_deleted(self) -> None:
        backend = PLUGIN_ROOT / "backend"
        for rel in ("focus_routes.py",
                    "bank_engine/dao_focus.py",
                    "bank_engine/focus_xlsx.py"):
            self.assertFalse((backend / rel).exists(), rel)


if __name__ == "__main__":
    unittest.main()
