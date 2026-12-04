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

    def test_fresh_build_is_v18_with_focus_table(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                int(conn.execute("PRAGMA user_version").fetchone()[0]), 18)
            self.assertEqual(paths.SCHEMA_VERSION, 18)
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
                int(conn.execute("PRAGMA user_version").fetchone()[0]), 18)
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
    def test_catalog_appends_three_focus_tabs(self) -> None:
        teaching = next(
            category for category in console_catalog.CATEGORIES
            if category["key"] == "teaching"
        )
        self.assertEqual(
            [(sub["key"], sub["label"], sub["tree"]) for sub in teaching["subs"][-3:]],
            [
                ("focus-sync", "同步考点", "sync"),
                ("focus-round1", "一轮考点", "round1"),
                ("focus-round2", "二轮考点", "round2"),
            ],
        )
        self.assertTrue(all(
            sub["mode"] == "focus-tree" for sub in teaching["subs"][-3:]
        ))

    def test_assets_under_550_lines_and_no_innerhtml(self) -> None:
        js = (CONSOLE_DIR / "focus_tree.js").read_text(encoding="utf-8")
        draft_js = (CONSOLE_DIR / "focus_draft.js").read_text(encoding="utf-8")
        fold_js = (CONSOLE_DIR / "focus_fold.js").read_text(encoding="utf-8")
        columns_js = (CONSOLE_DIR / "focus_columns.js").read_text(encoding="utf-8")
        order_js = (CONSOLE_DIR / "focus_order.js").read_text(encoding="utf-8")
        menu_js = (CONSOLE_DIR / "focus_menu.js").read_text(encoding="utf-8")
        css = (CONSOLE_DIR / "dict_console_focus.css").read_text(encoding="utf-8")
        for text in (js, draft_js, fold_js, columns_js, order_js, menu_js):
            self.assertLessEqual(len(text.splitlines()), 550)
            self.assertNotRegex(text, r"\.innerHTML\s*=")
            self.assertNotRegex(text, r"\beval\s*\(")
            self.assertNotIn("localStorage", text)
        self.assertLessEqual(len(css.splitlines()), 550)
        # 顶部整行已删除：无页内标题 / 计数 / 顶部新增按钮
        self.assertNotIn("dc-focus-head", js)
        self.assertNotIn("dc-focus-add-root", js)
        self.assertNotIn("dc-focus-count", js)
        self.assertNotIn("dc-focus-head", css)
        self.assertNotIn("dc-focus-add-root", css)
        # 六列树表：章号 / 章名 / 讲序号 / 讲 / 考点N / 考点，章格 rowspan，双击行内改名，折叠按会话记忆
        self.assertIn('"dc-focus-table"', js)
        self.assertIn("rowSpan", js)
        self.assertIn("dc-focus-chapter-cell", js)
        self.assertIn("dc-focus-talk-cell", js)
        self.assertIn("dc-focus-point-cell", js)
        self.assertIn("dc-col-chapter-order", js)
        self.assertIn("dc-col-chapter", js)
        self.assertIn("dc-col-talk-order", js)
        self.assertIn("dc-col-talk", js)
        self.assertIn("dc-col-label", js)
        self.assertIn("dc-col-point", js)
        # 末尾独立排序列已删除，排序并入考点N 标签格
        self.assertNotIn("dc-col-order", js)
        self.assertNotIn("dc-focus-order-cell", js)
        self.assertIn("DcFocusOrder.cell", js)
        self.assertIn("dc-focus-chapter-order-cell", order_js)
        self.assertIn("dc-focus-label-cell", order_js)
        self.assertIn("labelCell", js)
        # 章号列：本章第一列，显示「第一章」，双击就地改章序
        self.assertIn("chapterOrderCell", js)
        self.assertIn("章序号", order_js)
        # 章名展示剥掉「第1章 」编号前缀，库中名称不改
        self.assertIn("CHAP_PREFIX", js)
        self.assertIn("chapterLabel", js)
        # 讲序号列：按章内顺序显示「第一讲」，复用同一个单框排序入口
        self.assertIn("talkOrderCell", js)
        self.assertIn("讲序号", js)
        # 讲名展示剥掉「1.1 」编号前缀，库中名称不改
        self.assertIn("TALK_PREFIX", js)
        self.assertIn("talkLabel", js)
        # 折叠章 / 无讲章 colspan 5，折叠讲 colspan 3
        self.assertIn('cell("dc-focus-chapter-cell", 5)', js)
        self.assertIn("colSpan = 3", js)
        # 整行折叠 + 展开记忆 + 列宽拖动 + 序号排序，各模块各守一段
        self.assertIn("data-chapter-id", js)
        self.assertIn("data-talk-id", js)
        self.assertIn("DcFocusFold", js)
        self.assertIn("DcFocusColumns", js)
        self.assertIn("DcFocusOrder", js)
        self.assertIn("DcFocusMenu", js)
        self.assertIn("/order", js)
        self.assertIn("DcFocusFold", fold_js)
        self.assertIn("dict.focus.fold", fold_js)
        self.assertIn("JzoLocalPrefs", fold_js)
        self.assertIn("DcFocusColumns", columns_js)
        self.assertIn("JzoLocalPrefs", columns_js)
        self.assertIn("dc-focus-col-resizer", columns_js)
        self.assertIn("TALK_ORDER_PX", columns_js)
        self.assertIn("dc-focus-order-input", order_js)
        self.assertIn("DIGITS", order_js)
        self.assertIn("zh: zh", order_js)
        self.assertIn("cell: cell", order_js)
        self.assertIn("dc-focus-chapter-order-cell", order_js)
        self.assertIn("dc-focus-talk-order-cell", order_js)
        # 三种序号统一格式：第一章 / 第一讲 / 考点一
        self.assertIn('"第" + zh(n) + "章"', order_js)
        self.assertIn('"第" + zh(n) + "讲"', order_js)
        self.assertIn('"考点" + zh(n)', order_js)
        self.assertIn("dc-focus-label-editable", order_js)
        self.assertIn("整行折叠", js)
        self.assertIn("dc-focus-caret", js)
        self.assertIn("dc-focus-add", js)
        self.assertIn("dc-focus-del", js)
        self.assertIn("dc-focus-actions", js)
        # 点＋不再弹命名框：草稿行就地编辑，Enter / 失焦提交，Esc 撤掉不写库
        self.assertIn("DcFocusDraft.create", js)
        self.assertIn("draftCtl.begin", js)
        self.assertIn("draftCtl.current", js)
        self.assertIn("draftCtl.pointRow", js)
        self.assertNotIn("createSibling", js)
        self.assertIn("begin: begin", draft_js)
        self.assertIn("position: current.index + 2", draft_js)
        self.assertIn("opts.afterWrite(created, current.kind)", draft_js)
        self.assertIn("expandTalk", js)
        self.assertIn("expandTalk: expandTalk", fold_js)
        self.assertIn("dc-focus-draft-input", draft_js)
        self.assertIn("chapterRow", draft_js)
        self.assertIn("talkRow", draft_js)
        self.assertIn("pointRow", draft_js)
        self.assertIn("event.isComposing", draft_js)
        self.assertIn('"dblclick"', js)
        self.assertIn("dc-focus-inline-input", js)
        self.assertIn("inlineRename", js)
        self.assertIn("descendants", js)
        self.assertNotIn("dc-focus-more", js)
        self.assertNotIn("重命名节点", js)
        self.assertIn(".dc-focus-table", css)
        self.assertIn(".dc-focus-actions", css)
        self.assertIn(".dc-focus-add", css)
        self.assertIn(".dc-focus-del", css)
        self.assertIn(".dc-focus-draft-row", css)
        self.assertIn(".dc-focus-draft-input", css)
        self.assertNotIn(".dc-focus-more", css)
        self.assertIn(".dc-focus-inline-input", css)
        self.assertIn(".dc-focus-order-input", css)
        self.assertIn(".dc-focus-label-cell", css)
        self.assertIn(".dc-focus-label-editable", css)
        self.assertIn(".dc-focus-chapter-order-cell", css)
        # 序号列与右侧名称同基线：三种序号格统一补 12px 上内边距
        self.assertIn("padding-top: 12px", css)
        self.assertIn(".dc-col-chapter-order", css)
        self.assertIn(".dc-col-label", css)
        self.assertIn(".dc-col-talk-order", css)
        self.assertNotIn(".dc-col-order", css)
        self.assertIn(".dc-focus-col-resizer", css)
        self.assertIn("white-space: normal", css)
        # 根章入口改为树空白处右键；节点名称 / 操作按钮右键不被拦截
        self.assertIn('"contextmenu"', js)
        self.assertIn("dc-focus-menu-item", menu_js)
        self.assertIn(".dc-focus-name", js)
        self.assertIn(".dc-focus-menu", css)
        self.assertIn("在空白处右键可新增根章", js)
        self.assertIn("新增根章", js)
        # 旧版纵排列表样式与结构不再出现
        self.assertNotIn("dc-focus-group", js)
        self.assertNotIn("dc-focus-row", js)
        panels = (CONSOLE_DIR / "panels.js").read_text(encoding="utf-8")
        self.assertIn("DcFocusTree.mount", panels)
        html = (PLUGIN_ROOT / "dist" / "dict.html").read_text(encoding="utf-8")
        self.assertIn("/bank-console/assets/focus_tree.js", html)
        self.assertIn("/bank-console/assets/focus_fold.js", html)
        self.assertIn("/bank-console/assets/focus_columns.js", html)
        self.assertIn("/bank-console/assets/focus_order.js", html)
        self.assertIn("/bank-console/assets/focus_menu.js", html)
        self.assertIn("/bank-console/assets/focus_draft.js", html)
        self.assertIn("dict_console_focus.css", html)
        catalog_text = (PLUGIN_ROOT / "backend" / "bank_engine"
                        / "console_catalog.py").read_text(encoding="utf-8")
        self.assertEqual(catalog_text.count('"mode": "focus-tree"'), 3)

    def test_routes_guard_writes_with_token(self) -> None:
        text = (PLUGIN_ROOT / "backend" / "focus_routes.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("Depends(require_write_token)"), 4)
        self.assertEqual(len(re.findall(r"@router\.(?:get|post|put|delete)", text)), 5)


if __name__ == "__main__":
    unittest.main()
