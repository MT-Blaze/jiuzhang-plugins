"""v29 → v30 迁移契约：罗马小问标号 / 选项图改判 / 题头分值。

判定：
1. 出厂库直接是 v30，schema.sql / paths.SCHEMA_VERSION 单源一致；
2. 模拟 v29 旧库后升级：题干/选项/答案/解析/备注/补充/扩展文本按同一规则收敛，
   题头分值只剥 stems.stem 最开头，正文引用不动；
3. 单选项配图 + 其余选项无图 + 题干含图指代 → 改判题干图：
   question_images 行 option→stem、option_id 清空、扩展快照 role→stem 去 option_key、
   题干末尾补独立图片块（已有引用不重复追加），选项正文 Markdown 图迁移；
4. 多选项图题、无图指代题不动；FTS 触发器同步；备份/幂等/回滚/链式升级。

运行：``../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_migrate_v30``
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.bank_engine import builder, compat_ext, migrate_v28, migrate_v29, migrate_v30, paths, runtime

from tests._bootstrap import SCHEMA  # noqa: E402


class MigrateV30Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="migrate-v30-"))
        runtime.configure(workspace_data_dir=self.tmp)
        self.db_path = paths.engine_db_path()
        self.addCleanup(self._cleanup)
        builder.build_engine(schema=SCHEMA)
        self.ids = self._dict_ids()

    def _cleanup(self) -> None:
        runtime.reset()
        shutil.rmtree(self.tmp, True)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    def _dict_ids(self) -> dict[str, int]:
        con = self._connect()
        try:
            def pick(sql: str) -> int:
                return int(con.execute(sql).fetchone()[0])
            return {
                "subject": pick("SELECT id FROM dict_subjects ORDER BY id LIMIT 1"),
                "format": pick("SELECT id FROM dict_question_types ORDER BY id LIMIT 1"),
                "difficulty": pick("SELECT id FROM dict_difficulties ORDER BY id LIMIT 1"),
                "quality": pick("SELECT id FROM dict_question_qualities ORDER BY id LIMIT 1"),
            }
        finally:
            con.close()

    def _add_stem(self, con: sqlite3.Connection, stem_id: str, stem: str,
                  options: list[tuple[str, str]],
                  images: list[tuple[str, str]] | None = None,
                  ext_images: list[dict] | None = None,
                  qid: str | None = None) -> dict[str, int]:
        ids = self.ids
        con.execute(
            "INSERT INTO stems (id, subject_id, stem, format_id) VALUES (?, ?, ?, ?)",
            (stem_id, ids["subject"], stem, ids["format"]))
        option_ids: dict[str, int] = {}
        for position, (label, content) in enumerate(options):
            cursor = con.execute(
                "INSERT INTO stem_options (stem_id, option_label, content, sort_order)"
                " VALUES (?, ?, ?, ?)", (stem_id, label, content, position))
            option_ids[label] = int(cursor.lastrowid)
        question_id = qid or ("q_" + stem_id[2:])
        con.execute(
            "INSERT INTO questions (id, stem_id, ordinal, prompt, difficulty_id,"
            " quality_id) VALUES (?, ?, 1, ?, ?, ?)",
            (question_id, stem_id, "(i) 问法", ids["difficulty"], ids["quality"]))
        image_rows: dict[str, int] = {}
        for order, (label, path) in enumerate(images or []):
            cursor = con.execute(
                "INSERT INTO question_images (stem_id, belongs_to, option_id, path,"
                " sort_order) VALUES (?, 'option', ?, ?, ?)",
                (stem_id, option_ids.get(label), path, order))
            image_rows[path] = int(cursor.lastrowid)
        if ext_images is not None:
            rows = compat_ext.flatten({"images": ext_images})
            con.executemany(
                "INSERT INTO question_extensions (question_id, namespace, ext_key,"
                " ext_type, ext_value) VALUES (?, ?, ?, ?, ?)",
                [(question_id, migrate_v30.IMAGES_NAMESPACE, key, kind, text)
                 for key, kind, text in rows])
        return {"question": question_id, **option_ids, **image_rows}

    def _make_v29_fixture(self) -> dict[str, dict[str, int]]:
        con = self._connect()
        try:
            migrate_v30.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 29)
            ids = self.ids
            info: dict[str, dict[str, int]] = {}
            info["main"] = self._add_stem(
                con, "s_v30main", "（本小题满分 12 分）\n\n(I) 已知函数 $f(x)$ 的图象如图所示；\n"
                "(ii) 求值；由（Ⅰ）可知不动。\\paren",
                [("A", "1"), ("B", "2"), ("C", "3"), ("D", r"$6$ 米")],
                images=[("D", "/static/uploads/opt.png")],
                ext_images=[{
                    "id": "img_opt_4_d_0", "role": "option", "option_key": "D",
                    "uri": "/static/uploads/opt.png",
                }])
            info["multi"] = self._add_stem(
                con, "s_v30multi", "函数 $f(x)$ 的图象大致为\\paren",
                [("A", ""), ("B", ""), ("C", ""), ("D", "")],
                images=[("A", "/static/uploads/a.png"), ("B", "/static/uploads/b.png"),
                        ("C", "/static/uploads/c.png"), ("D", "/static/uploads/d.png")],
                ext_images=[
                    {"id": "img_%s" % key.lower(), "role": "option",
                     "option_key": key, "uri": "/static/uploads/%s.png" % key.lower()}
                    for key in "ABCD"
                ])
            info["noref"] = self._add_stem(
                con, "s_v30noref", "已知集合 $A=\\{1,2\\}$，则\\paren",
                [("A", "1"), ("B", "2"), ("C", "3"), ("D", "4")],
                images=[("D", "/static/uploads/noref.png")],
                ext_images=[{"id": "img_only_d", "role": "option", "option_key": "D",
                             "uri": "/static/uploads/noref.png"}])
            info["already"] = self._add_stem(
                con, "s_v30alread", "如图，正方体 $ABCD$ 中\\paren\n\n"
                "![](/static/uploads/already.png)",
                [("A", "1"), ("B", "2"), ("C", "3"), ("D", "4")],
                images=[("D", "/static/uploads/already.png")],
                ext_images=[{"id": "img_already", "role": "option", "option_key": "D",
                             "uri": "/static/uploads/already.png"}])
            info["mdonly"] = self._add_stem(
                con, "s_v30mdonly", "如图，求值\\paren",
                [("A", "1"), ("B", "2"), ("C", "3"),
                 ("D", "![](/static/uploads/md.png)")])
            # 其它内容列带罗马题头/题头分值，扩展非字符串值保持原样
            info["main_q"] = {}
            con.execute(
                "INSERT INTO question_answers (question_id, answer_content)"
                " VALUES (?, ?)",
                (info["main"]["question"], "（Ⅰ） $a=1$\n（Ⅱ） $b=2$"))
            con.execute(
                "INSERT INTO question_solutions (question_id, content, is_primary)"
                " VALUES (?, ?, 1)",
                (info["main"]["question"], "解：（Ⅰ）先行；\n（Ⅱ）由（Ⅰ）可知"))
            con.execute(
                "INSERT INTO question_remarks (question_id, remark) VALUES (?, ?)",
                (info["main"]["question"], "(ii) 备注"))
            con.execute(
                "INSERT INTO question_supplements (question_id, namespace, field_key,"
                " field_value) VALUES (?, '思路', 'note', ?)",
                (info["main"]["question"], "(I) 补充"))
            con.execute(
                "UPDATE question_images SET tikz_code = ? WHERE path = ?",
                ("(i) 画图", "/static/uploads/opt.png"))
            con.executemany(
                "INSERT INTO question_extensions (question_id, namespace, ext_key,"
                " ext_type, ext_value) VALUES (?, 'org.test', ?, ?, ?)",
                [(info["main"]["question"], "note", "str", "(i) 扩展"),
                 (info["main"]["question"], "num", "int", "(i)")])
            con.commit()
            return info
        finally:
            con.close()

    def test_01_upgrade_rules_and_report(self) -> None:
        info = self._make_v29_fixture()
        con = self._connect()
        try:
            self.assertTrue(migrate_v30.upgrade(con))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 30)
            backup = self.db_path.with_name(self.db_path.name + ".pre-v30.bak")
            self.assertTrue(backup.is_file())

            stem = con.execute("SELECT stem FROM stems WHERE id = 's_v30main'").fetchone()[0]
            self.assertTrue(stem.startswith(r"$(\mathrm{I})$ 已知函数 $f(x)$ 的图象如图所示"), stem)
            self.assertNotIn("（本小题满分 12 分）", stem)
            self.assertIn(r"$(\mathrm{I})$ 已知函数", stem)
            self.assertIn("$(ii)$ 求值", stem)
            self.assertIn("由（Ⅰ）可知不动", stem)
            self.assertTrue(stem.endswith("\n\n![](/static/uploads/opt.png)"), stem)

            row = con.execute(
                "SELECT belongs_to, option_id FROM question_images WHERE path = ?",
                ("/static/uploads/opt.png",)).fetchone()
            self.assertEqual((row["belongs_to"], row["option_id"]), ("stem", None))
            ext = {
                str(r["ext_key"]): str(r["ext_value"])
                for r in con.execute(
                    "SELECT ext_key, ext_value FROM question_extensions"
                    " WHERE question_id = ? AND namespace = ?",
                    (info["main"]["question"], migrate_v30.IMAGES_NAMESPACE))
            }
            self.assertEqual(ext.get("images.0.role"), "stem")
            self.assertNotIn("images.0.option_key", ext)

            multi_stem = con.execute(
                "SELECT stem FROM stems WHERE id = 's_v30multi'").fetchone()[0]
            self.assertTrue(multi_stem.endswith(r"\paren"), multi_stem)
            roles = [r[0] for r in con.execute(
                "SELECT belongs_to FROM question_images WHERE stem_id = 's_v30multi'"
                " ORDER BY id")]
            self.assertEqual(roles, ["option"] * 4)
            noref_stem = con.execute(
                "SELECT stem FROM stems WHERE id = 's_v30noref'").fetchone()[0]
            self.assertNotIn("![](", noref_stem)
            self.assertEqual(con.execute(
                "SELECT belongs_to FROM question_images WHERE path = ?",
                ("/static/uploads/noref.png",)).fetchone()[0], "option")

            already = con.execute(
                "SELECT stem FROM stems WHERE id = 's_v30alread'").fetchone()[0]
            self.assertEqual(already.count("/static/uploads/already.png"), 1,
                             "题干已有引用不重复追加")
            self.assertEqual(con.execute(
                "SELECT belongs_to FROM question_images WHERE path = ?",
                ("/static/uploads/already.png",)).fetchone()[0], "stem")

            mdonly = con.execute(
                "SELECT stem FROM stems WHERE id = 's_v30mdonly'").fetchone()[0]
            self.assertTrue(mdonly.endswith("![](/static/uploads/md.png)"), mdonly)
            md_option = con.execute(
                "SELECT content FROM stem_options WHERE stem_id = 's_v30mdonly'"
                " AND option_label = 'D'").fetchone()[0]
            self.assertEqual(md_option, "")

            answer = con.execute(
                "SELECT answer_content FROM question_answers WHERE question_id = ?",
                (info["main"]["question"],)).fetchone()[0]
            self.assertEqual(answer, r"$(\mathrm{I})$ $a=1$" + "\n"
                             + r"$(\mathrm{II})$ $b=2$")
            solution = con.execute(
                "SELECT content FROM question_solutions WHERE question_id = ?",
                (info["main"]["question"],)).fetchone()[0]
            self.assertEqual(solution, r"解：$(\mathrm{I})$先行；" + "\n"
                             + r"$(\mathrm{II})$由（Ⅰ）可知")
            prompt = con.execute(
                "SELECT prompt FROM questions WHERE id = ?",
                (info["main"]["question"],)).fetchone()[0]
            self.assertEqual(prompt, "$(i)$ 问法")
            remark = con.execute(
                "SELECT remark FROM question_remarks WHERE question_id = ?",
                (info["main"]["question"],)).fetchone()[0]
            self.assertEqual(remark, "$(ii)$ 备注")
            supplement = con.execute(
                "SELECT field_value FROM question_supplements WHERE question_id = ?",
                (info["main"]["question"],)).fetchone()[0]
            self.assertEqual(supplement, r"$(\mathrm{I})$ 补充")
            tikz = con.execute(
                "SELECT tikz_code FROM question_images WHERE path = ?",
                ("/static/uploads/opt.png",)).fetchone()[0]
            self.assertEqual(tikz, "$(i)$ 画图")
            ext_vals = {
                str(r["ext_key"]): (str(r["ext_type"]), str(r["ext_value"]))
                for r in con.execute(
                    "SELECT ext_key, ext_type, ext_value FROM question_extensions"
                    " WHERE question_id = ? AND namespace = 'org.test'",
                    (info["main"]["question"],))
            }
            self.assertEqual(ext_vals["note"], ("str", "$(i)$ 扩展"))
            self.assertEqual(ext_vals["num"], ("int", "(i)"))

            report = migrate_v30.last_report()
            self.assertIsNotNone(report)
            self.assertEqual(report.version_from, 29)
            self.assertEqual(report.score_changed, 1)
            self.assertEqual(report.figures.stems_hit, 3,
                             "main/multi? 仅单选项图且有图指代：main/already/mdonly")
            self.assertEqual(report.figures.table_rows_updated, 2)
            self.assertEqual(report.figures.extension_entries_updated, 2)
            self.assertGreaterEqual(report.roman_lower_changed, 6)
            self.assertGreaterEqual(report.roman_upper_changed, 6)
            self.assertIn("选项图改判", "\n".join(report.lines()))
            self.assertIn("s_v30main", "\n".join(report.lines()))
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            con.execute("INSERT INTO stems_fts(stems_fts) VALUES('integrity-check')")
        finally:
            con.close()

    def test_02_idempotent_backup_not_stacked_and_rollback(self) -> None:
        self._make_v29_fixture()
        con = self._connect()
        try:
            self.assertTrue(migrate_v30.upgrade(con))
            first = migrate_v30.last_report()
            self.assertFalse(migrate_v30.upgrade(con))
            self.assertIs(migrate_v30.last_report(), first)
            backups = list(self.tmp.rglob("*.pre-v30.bak*"))
            self.assertEqual(len(backups), 1)
            migrate_v30.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 29)
            self.assertTrue(migrate_v30.upgrade(con))
            self.assertEqual(migrate_v30.last_report().rows_changed, 0)
            self.assertEqual(migrate_v30.last_report().figures.stems_hit, 0)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 30)
        finally:
            con.close()

    def test_03_v27_to_v30_chain(self) -> None:
        con = self._connect()
        try:
            migrate_v30.rollback(con)
            migrate_v29.rollback(con)
            migrate_v28.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 27)
            self._add_stem(
                con, "s_v30chain", "（17分）(I) 链式升级 \\fillin",
                [("A", "1"), ("B", "2")])
            con.commit()
            self.assertTrue(builder.migrate(con, 27))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 30)
            stem = con.execute(
                "SELECT stem FROM stems WHERE id = 's_v30chain'").fetchone()[0]
            self.assertEqual(stem, r"$(\mathrm{I})$ 链式升级 \fillin.")
            backup_names = {p.name for p in self.tmp.rglob("*.bak")}
            self.assertIn(self.db_path.name + ".pre-v29.bak", backup_names)
            self.assertIn(self.db_path.name + ".pre-v30.bak", backup_names)
        finally:
            con.close()


class FreshBuildV30Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="fresh-v30-"))
        runtime.configure(workspace_data_dir=cls.tmp)
        cls.report = builder.build_engine(schema=SCHEMA)
        cls.db_file = paths.engine_db_path()

    @classmethod
    def tearDownClass(cls) -> None:
        runtime.reset()
        shutil.rmtree(cls.tmp, True)

    def test_fresh_schema_is_v30(self) -> None:
        con = sqlite3.connect(self.db_file)
        try:
            self.assertEqual(
                int(con.execute("PRAGMA user_version").fetchone()[0]), 30)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            con.close()
        self.assertEqual(paths.SCHEMA_VERSION, 30)
        self.assertTrue(self.report.created)
        body = SCHEMA.read_text(encoding="utf-8")
        self.assertIn("PRAGMA user_version = 30;", body)


if __name__ == "__main__":
    unittest.main()
