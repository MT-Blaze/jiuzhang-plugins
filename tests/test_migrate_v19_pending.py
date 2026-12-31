"""中转站 v18 → v19 迁移契约：罗马小问标号 / 选项图改判 / 题头分值。

判定：
1. 老库（user_version=18）连上即自动升级到 19：备份 ``.pre-v19.bak`` 落盘、单事务；
2. 题头罗马小问统一成 ``$(i)$`` / ``$(\\mathrm{I})$``，正文引用不动；题头分值只剥最开头；
3. 单选项配图 + 其余选项无图 + 题干含配图指代 → 改判题干图，题干末尾补独立图片块，
   选项 ``image_ids`` 移除；多选项图题与无图指代题不动；
4. 带 source_evidence 的题指纹同步重算不误判 stale；二次升级幂等 0 改动；
5. v17 → v19 链式升级（v18 补句点 + v19 三类规范化）与坏 JSON 跳过计数。

运行：``../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_migrate_v19_pending``
"""

from __future__ import annotations

import importlib
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EDITOR_BACKEND = REPO_ROOT / "src" / "org.jiuzhang.editor" / "backend"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"
if str(OPERATOR_ROOT) not in sys.path:
    sys.path.append(str(OPERATOR_ROOT))
if "jzo_editor_backend" not in sys.modules:
    _pkg = types.ModuleType("jzo_editor_backend")
    _pkg.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = _pkg

from jzo_plugin_sdk.config import settings  # noqa: E402

pending_db = importlib.import_module("jzo_editor_backend.pending.db")
migrate_v19 = importlib.import_module("jzo_editor_backend.pending.migrate_v19")
source_evidence = importlib.import_module(
    "jzo_editor_backend.ingest.intake.source_evidence")


def _with_evidence(document: dict) -> dict:
    parts = source_evidence.fingerprint_parts(document)
    digest = source_evidence.content_fingerprint(document)
    editor = document.setdefault("extensions", {}).setdefault(
        "org.jiuzhang.editor", {})
    editor["source_evidence"] = {
        "content_sha256": digest,
        "field_sha256": parts,
        "stale": False,
        "verified_by": "vision",
        "verified_output_sha256": digest,
        "verified_at": "2026-12-29T00:00:00Z",
    }
    return document


def _main_document() -> dict:
    document = {
        "id": "p_v1900000000000001",
        "type": "single_choice",
        "difficulty": "L2",
        "stem": (
            "（本小题满分 12 分）\n\n已知函数 $f(x)$ 的图象如图所示。\n"
            "(I) 求 $a$；\n\n(ii) 求 $b$。\n由（Ⅰ）可知保留不动。\\paren"),
        "options": [
            {"key": "A", "content": "1"},
            {"key": "B", "content": "$(ii)$ 选项里的题头"},
            {"key": "C", "content": "3"},
            {"key": "D", "content": "$6\\sqrt{3}$ 米", "image_ids": ["img_opt_4_d_0"]},
        ],
        "answer": {"kind": "choice", "choice_keys": ["D"], "final": "D",
                   "content": "（Ⅰ） $a=1$；（Ⅱ） $b=2$"},
        "solution": "解：（Ⅰ）先求 $a$；\n（Ⅱ）由（Ⅰ）可知 $b=2$。",
        "source": {"question_no": "4"},
        "images": [{
            "id": "img_opt_4_d_0", "role": "option", "option_key": "D",
            "uri": "/static/pending/pimg_abc.png",
        }],
        "extensions": {"org.jiuzhang.editor": {
            "exam_source": "\\begin{question}\n（本题满分17分）(i) 已知 $x=1$\\end{question}",
        }},
        "meta": {"created_at": "2026-12-29T00:00:00+08:00",
                 "updated_at": "2026-12-29T00:00:00+08:00",
                 "revision": 1, "status": "draft"},
    }
    return _with_evidence(document)


def _multi_option_document() -> dict:
    return {
        "id": "p_v1900000000000002",
        "type": "single_choice",
        "stem": "函数 $f(x)$ 的图象大致为\\paren",
        "options": [
            {"key": "A", "content": "", "image_ids": ["img_a"]},
            {"key": "B", "content": "", "image_ids": ["img_b"]},
            {"key": "C", "content": "", "image_ids": ["img_c"]},
            {"key": "D", "content": "", "image_ids": ["img_d"]},
        ],
        "images": [
            {"id": name, "role": "option", "option_key": key,
             "uri": "/static/pending/%s.png" % name}
            for name, key in (("img_a", "A"), ("img_b", "B"),
                              ("img_c", "C"), ("img_d", "D"))
        ],
    }


def _no_reference_document() -> dict:
    return {
        "id": "p_v1900000000000003",
        "type": "single_choice",
        "stem": "已知集合 $A=\\{1,2\\}$，则\\paren",
        "options": [
            {"key": "A", "content": "1"},
            {"key": "B", "content": "2"},
            {"key": "C", "content": "3"},
            {"key": "D", "content": "4", "image_ids": ["img_only_d"]},
        ],
        "images": [{"id": "img_only_d", "role": "option", "option_key": "D",
                    "uri": "/static/pending/only_d.png"}],
    }


class PendingMigrateV19Test(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzo-pending-v19-")
        self.tmp = Path(self._tmp.name)
        self._prev_workspace = settings._workspace
        self._prev_root = settings._root
        settings.bind(self.tmp, None)
        self.db_path = self.tmp / "pending.db"
        self._seed(version=18)

    def tearDown(self) -> None:
        settings._workspace = self._prev_workspace
        settings._root = self._prev_root
        self._tmp.cleanup()

    def _seed(self, *, version: int) -> None:
        con = sqlite3.connect(self.db_path)
        try:
            for statement in pending_db._SCHEMA.strip().split(";"):
                text = statement.strip()
                if text:
                    con.execute(text)
            con.execute(f"PRAGMA user_version = {version}")
            now = "2026-12-29T00:00:00+08:00"
            con.execute(
                "INSERT INTO batches (batch_id, label, created_at, updated_at)"
                " VALUES ('B-394', '迁移批次', ?, ?)", (now, now))
            rows = [
                ("p_v1900000000000001", _main_document()),
                ("p_v1900000000000002", _multi_option_document()),
                ("p_v1900000000000003", _no_reference_document()),
            ]
            for seq, (qid, document) in enumerate(rows, start=1):
                con.execute(
                    "INSERT INTO pending_questions"
                    " (id, batch_id, doc_json, assets_json, origin, page_no,"
                    "  created_at, updated_at, seq)"
                    " VALUES (?, 'B-394', ?, '[]', 'ingest.test', 1, ?, ?, ?)",
                    (qid, json.dumps(document, ensure_ascii=False,
                                     separators=(",", ":")), now, now, seq))
            con.execute(
                "INSERT INTO pending_questions"
                " (id, batch_id, doc_json, assets_json, origin, page_no,"
                "  created_at, updated_at, seq)"
                " VALUES ('p_badjson00000001', 'B-394', ?, '[]', 'ingest.test',"
                " 1, ?, ?, 4)", ("{not json", now, now))
            pool_doc = {
                "id": "p_dup000000000001", "type": "solution",
                "stem": "（17分）(i) 求值；（ii）证明",
                "solution": "（Ⅰ）略",
            }
            con.execute(
                "INSERT INTO duplicate_pool (pool_id, item_id, doc_json, assets_json,"
                " created_at, updated_at) VALUES ('pool_0000000000000001',"
                " 'p_dup000000000001', ?, '[]', ?, ?)",
                (json.dumps(pool_doc, ensure_ascii=False,
                            separators=(",", ":")), now, now))
            con.commit()
        finally:
            con.close()

    def test_01_upgrade_rules_and_evidence(self) -> None:
        con = pending_db.connect()
        try:
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 19)
            backup = self.db_path.with_name(self.db_path.name + ".pre-v19.bak")
            self.assertTrue(backup.is_file())
            old = sqlite3.connect(backup)
            try:
                self.assertEqual(int(old.execute("PRAGMA user_version").fetchone()[0]), 18)
                old_doc = json.loads(old.execute(
                    "SELECT doc_json FROM pending_questions WHERE id = ?",
                    ("p_v1900000000000001",)).fetchone()[0])
                self.assertTrue(old_doc["stem"].startswith("（本小题满分 12 分）"))
                self.assertEqual(old_doc["images"][0]["role"], "option")
            finally:
                old.close()

            raw = con.execute(
                "SELECT doc_json FROM pending_questions WHERE id = ?",
                ("p_v1900000000000001",)).fetchone()[0]
            document = json.loads(raw)
            stem = document["stem"]
            self.assertTrue(stem.startswith("已知函数 $f(x)$ 的图象如图所示"), stem)
            self.assertNotIn("（本小题满分 12 分）", stem)
            self.assertIn(r"$(\mathrm{I})$ 求 $a$", stem)
            self.assertIn("$(ii)$ 求 $b$", stem)
            self.assertIn("由（Ⅰ）可知保留不动", stem)
            self.assertTrue(stem.endswith("\n\n![](/static/pending/pimg_abc.png)"), stem)
            self.assertEqual(document["options"][0]["content"], "1")
            self.assertEqual(document["options"][1]["content"], "$(ii)$ 选项里的题头")
            self.assertEqual(document["options"][3]["content"], r"$6\sqrt{3}$ 米")
            self.assertNotIn("image_ids", document["options"][3])
            self.assertEqual(document["images"][0]["role"], "stem")
            self.assertNotIn("option_key", document["images"][0])
            self.assertEqual(document["images"][0]["id"], "img_opt_4_d_0")
            self.assertEqual(document["answer"]["content"],
                             r"$(\mathrm{I})$ $a=1$；$(\mathrm{II})$ $b=2$")
            self.assertEqual(document["solution"],
                             r"解：$(\mathrm{I})$先求 $a$；" + "\n"
                             + r"$(\mathrm{II})$由（Ⅰ）可知 $b=2$。")
            exam_source = document["extensions"]["org.jiuzhang.editor"]["exam_source"]
            self.assertNotIn("（本题满分17分）", exam_source)
            self.assertIn("$(i)$", exam_source)

            evidence = document["extensions"]["org.jiuzhang.editor"]["source_evidence"]
            self.assertFalse(evidence["stale"])
            self.assertEqual(evidence["field_sha256"]["stem"],
                             source_evidence.fingerprint_parts(document)["stem"])
            self.assertEqual(evidence["field_sha256"]["options"],
                             source_evidence.fingerprint_parts(document)["options"])
            source_evidence.inspect_document(document)
            self.assertFalse(evidence["stale"])

            multi = json.loads(con.execute(
                "SELECT doc_json FROM pending_questions WHERE id = ?",
                ("p_v1900000000000002",)).fetchone()[0])
            self.assertEqual([item["role"] for item in multi["images"]],
                             ["option", "option", "option", "option"])
            self.assertEqual(multi["options"][3]["image_ids"], ["img_d"])

            no_ref = json.loads(con.execute(
                "SELECT doc_json FROM pending_questions WHERE id = ?",
                ("p_v1900000000000003",)).fetchone()[0])
            self.assertEqual(no_ref["images"][0]["role"], "option")
            self.assertEqual(no_ref["options"][3]["image_ids"], ["img_only_d"])

            dup = json.loads(con.execute(
                "SELECT doc_json FROM duplicate_pool WHERE pool_id = ?",
                ("pool_0000000000000001",)).fetchone()[0])
            self.assertEqual(dup["stem"], r"$(i)$ 求值；$(ii)$证明")
            self.assertEqual(dup["solution"], r"$(\mathrm{I})$略")

            report = migrate_v19.last_report()
            self.assertIsNotNone(report)
            self.assertEqual(report.version_from, 18)
            self.assertEqual(report.scanned_docs, 5)
            self.assertEqual(report.changed_docs, 2)
            self.assertEqual(report.skipped_docs, 1)
            self.assertEqual(report.score_changed, 2)
            self.assertGreaterEqual(report.source_score_changed, 1)
            self.assertEqual(report.figure_docs, 1)
            self.assertEqual(report.figure_images, 1)
            self.assertEqual(report.roman_lower_hits, 5)
            self.assertEqual(report.roman_lower_changed, 4)
            self.assertEqual(report.roman_upper_hits, 6)
            self.assertEqual(report.roman_upper_changed, 6)
            self.assertIn("p_v1900000000000001", report.changed_ids)
            self.assertNotIn("p_badjson00000001", report.changed_ids)
            text_lines = "\n".join(report.lines())
            self.assertIn("[v19]", text_lines)
            self.assertIn("选项图改判", text_lines)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            con.close()

    def test_02_idempotent_backup_not_stacked_and_rollback(self) -> None:
        first = pending_db.connect()
        first.close()
        report = migrate_v19.last_report()
        self.assertIsNotNone(report)
        second = pending_db.connect()
        try:
            self.assertEqual(int(second.execute("PRAGMA user_version").fetchone()[0]), 19)
            self.assertIs(migrate_v19.last_report(), report)
            backups = list(self.tmp.glob("pending.db.pre-v19.bak*"))
            self.assertEqual(len(backups), 1)
        finally:
            second.close()
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        con.isolation_level = ""
        try:
            self.assertFalse(migrate_v19.upgrade(con))
            migrate_v19.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 18)
            self.assertTrue(migrate_v19.upgrade(con))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 19)
            again = migrate_v19.last_report()
            self.assertEqual(again.changed_docs, 0,
                             "正文已规范过，再次升级不该重复改")
            self.assertEqual(
                list(self.tmp.glob("pending.db.pre-v19.bak*")).__len__(), 1)
        finally:
            con.close()

    def test_03_v17_to_v19_chain(self) -> None:
        # 重造一份 v17 老库（带 \fillin + 新规则样本），连上应 v17→v18→v19 链式升级。
        self._tmp.cleanup()
        self._tmp = tempfile.TemporaryDirectory(prefix="jzo-pending-v19-chain-")
        self.tmp = Path(self._tmp.name)
        settings.bind(self.tmp, None)
        self.db_path = self.tmp / "pending.db"
        con = sqlite3.connect(self.db_path)
        try:
            for statement in pending_db._SCHEMA.strip().split(";"):
                text = statement.strip()
                if text:
                    con.execute(text)
            con.execute("PRAGMA user_version = 17")
            document = {
                "id": "p_chain000000000001", "type": "solution",
                "stem": "（17分）(I) 求 $y=$ \\fillin",
                "solution": "（Ⅰ）解 \\fillin。",
            }
            con.execute(
                "INSERT INTO batches (batch_id, label, created_at, updated_at)"
                " VALUES ('B-001', '老批次', '2026-12-29T00:00:00+08:00',"
                " '2026-12-29T00:00:00+08:00')")
            con.execute(
                "INSERT INTO pending_questions (id, batch_id, doc_json, assets_json,"
                " origin, page_no, created_at, updated_at, seq)"
                " VALUES (?, 'B-001', ?, '[]', 'ingest.test', 1,"
                " '2026-12-29T00:00:00+08:00', '2026-12-29T00:00:00+08:00', 1)",
                (document["id"], json.dumps(document, ensure_ascii=False,
                                            separators=(",", ":"))))
            con.commit()
        finally:
            con.close()
        upgraded = pending_db.connect()
        try:
            self.assertEqual(int(upgraded.execute("PRAGMA user_version").fetchone()[0]), 19)
            doc = json.loads(upgraded.execute(
                "SELECT doc_json FROM pending_questions WHERE id = ?",
                ("p_chain000000000001",)).fetchone()[0])
            self.assertEqual(doc["stem"], r"$(\mathrm{I})$ 求 $y=$ \fillin.")
            self.assertEqual(doc["solution"], r"$(\mathrm{I})$解 \fillin.")
            self.assertTrue((self.tmp / "pending.db.pre-v18.bak").is_file())
            self.assertTrue((self.tmp / "pending.db.pre-v19.bak").is_file())
        finally:
            upgraded.close()


if __name__ == "__main__":
    unittest.main()
