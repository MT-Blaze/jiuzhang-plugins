"""中转站 v17 → v18 迁移契约：doc_json 内 ``\\fillin`` 统一补半角句点。

判定：
1. 老库（user_version=17）连上即链式升级到 19（v18 补句点、v19 三类规范化）、各自备份落盘；
2. 题干/选项/答案/解析/source/扩展文本都按统一规则收敛，分号/逗号/汉字后不动；
3. 带 source_evidence 的题目正文被规范化后指纹同步重算，不会被误判 stale；
4. 二次连接幂等 0 改动、备份不叠加；坏 JSON 行跳过并计数。

运行：``../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_migrate_v18_pending``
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
migrate_v18 = importlib.import_module("jzo_editor_backend.pending.migrate_v18")
migrate_v19 = importlib.import_module("jzo_editor_backend.pending.migrate_v19")
source_evidence = importlib.import_module(
    "jzo_editor_backend.ingest.intake.source_evidence")


def _document() -> dict:
    return {
        "id": "p_fillin00000001",
        "type": "fill_blank",
        "stem": r"已知 $x=1$，则 $y=$ \fillin",
        "prompt": r"问 \fillin 的值",
        "options": [{"key": "A", "content": "\\fillin。\n"}],
        "answer": {"kind": "text", "content": r"\fillin，保持", "final": r"\fillin"},
        "solution": r"解 \fillin．",
        "source": {"question_no": "1", "body": r"原题 \fillin   "},
        "extensions": {"org.jiuzhang.editor": {
            "answer_from": "original",
            "nested": [1, None, True, {"note": r"\fillin"}],
        }},
        "ordinal": 3,
        "score": 5.0,
    }


def _with_evidence(document: dict) -> dict:
    parts = source_evidence.fingerprint_parts(document)
    digest = source_evidence.content_fingerprint(document)
    editor = document["extensions"]["org.jiuzhang.editor"]
    editor["source_evidence"] = {
        "content_sha256": digest,
        "field_sha256": parts,
        "stale": False,
        "verified_by": "vision",
        "verified_output_sha256": digest,
        "verified_at": "2026-12-29T00:00:00Z",
    }
    return document


class PendingMigrateV18Test(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzo-pending-v18-")
        self.tmp = Path(self._tmp.name)
        self._prev_workspace = settings._workspace
        self._prev_root = settings._root
        settings.bind(self.tmp, None)
        self.db_path = self.tmp / "pending.db"
        self._seed_v17()

    def tearDown(self) -> None:
        settings._workspace = self._prev_workspace
        settings._root = self._prev_root
        self._tmp.cleanup()

    def _seed_v17(self) -> None:
        con = sqlite3.connect(self.db_path)
        try:
            for statement in pending_db._SCHEMA.strip().split(";"):
                text = statement.strip()
                if text:
                    con.execute(text)
            con.execute("PRAGMA user_version = 17")
            document = _with_evidence(_document())
            now = "2026-12-29T00:00:00+08:00"
            con.execute(
                "INSERT INTO batches (batch_id, label, created_at, updated_at)"
                " VALUES ('B-001', '老批次', ?, ?)", (now, now))
            con.execute(
                "INSERT INTO pending_questions"
                " (id, batch_id, doc_json, assets_json, origin, page_no,"
                "  created_at, updated_at, seq) VALUES (?, 'B-001', ?, '[]',"
                "  'ingest.test', 1, ?, ?, 1)",
                (document["id"],
                 json.dumps(document, ensure_ascii=False, separators=(",", ":")),
                 now, now))
            con.execute(
                "INSERT INTO pending_questions"
                " (id, batch_id, doc_json, assets_json, origin, page_no,"
                "  created_at, updated_at, seq) VALUES ('p_badjson00000001',"
                "  'B-001', ?, '[]', 'ingest.test', 1, ?, ?, 2)",
                ("{not json \\fillin", now, now))
            con.execute(
                "INSERT INTO duplicate_pool (pool_id, item_id, doc_json, assets_json,"
                " created_at, updated_at) VALUES ('pool_0000000000000001',"
                " 'p_dup000000000001', ?, '[]', ?, ?)",
                (json.dumps({"stem": r"重复 \fillin"}, ensure_ascii=False,
                            separators=(",", ":")), now, now))
            con.commit()
        finally:
            con.close()

    def test_01_upgrade_normalizes_and_backfills_evidence(self) -> None:
        con = pending_db.connect()
        try:
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 19)
            backup = self.db_path.with_name(self.db_path.name + ".pre-v18.bak")
            self.assertTrue(backup.is_file())
            old = sqlite3.connect(backup)
            try:
                self.assertEqual(int(old.execute("PRAGMA user_version").fetchone()[0]), 17)
                old_doc = json.loads(old.execute(
                    "SELECT doc_json FROM pending_questions WHERE id = ?",
                    ("p_fillin00000001",)).fetchone()[0])
                self.assertEqual(old_doc["stem"], r"已知 $x=1$，则 $y=$ \fillin")
            finally:
                old.close()

            raw = con.execute(
                "SELECT doc_json FROM pending_questions WHERE id = ?",
                ("p_fillin00000001",)).fetchone()[0]
            document = json.loads(raw)
            self.assertEqual(document["stem"], r"已知 $x=1$，则 $y=$ \fillin.")
            self.assertEqual(document["prompt"], r"问 \fillin 的值")
            self.assertEqual(document["options"][0]["content"], "\\fillin.\n")
            self.assertEqual(document["answer"]["content"], r"\fillin，保持")
            self.assertEqual(document["answer"]["final"], r"\fillin.")
            self.assertEqual(document["solution"], r"解 \fillin.")
            self.assertEqual(document["source"]["body"], r"原题 \fillin.")
            nested = document["extensions"]["org.jiuzhang.editor"]["nested"]
            self.assertEqual(nested, [1, None, True, {"note": r"\fillin."}])
            self.assertEqual(document["ordinal"], 3)
            self.assertEqual(document["score"], 5.0)

            evidence = document["extensions"]["org.jiuzhang.editor"]["source_evidence"]
            self.assertEqual(evidence["stale"], False)
            self.assertEqual(evidence["verified_by"], "vision")
            self.assertEqual(evidence["field_sha256"]["stem"],
                             source_evidence.fingerprint_parts(document)["stem"])
            before = evidence["stale"]
            source_evidence.inspect_document(document)
            self.assertEqual(evidence["stale"], before)
            self.assertNotIn("stale_fields", evidence)

            dup = json.loads(con.execute(
                "SELECT doc_json FROM duplicate_pool WHERE pool_id = ?",
                ("pool_0000000000000001",)).fetchone()[0])
            self.assertEqual(dup["stem"], r"重复 \fillin.")

            report = migrate_v18.last_report()
            self.assertIsNotNone(report)
            self.assertEqual(report.version_from, 17)
            self.assertEqual(report.scanned_docs, 3)
            self.assertEqual(report.changed_docs, 2)
            self.assertEqual(report.skipped_docs, 1)
            self.assertEqual(report.changed_ids,
                             ("p_fillin00000001", "pool_0000000000000001"))
            self.assertEqual(report.changed_fields.get("stem"), 2)
            self.assertEqual(report.changed_fields.get("options"), 1)
            self.assertEqual(report.changed_fields.get("answer"), 1)
            self.assertEqual(report.changed_fields.get("solution"), 1)
            self.assertEqual(report.changed_fields.get("source"), 1)
            self.assertEqual(report.changed_fields.get("extensions"), 1)
            self.assertEqual(report.edits, 7)
            self.assertIn("p_fillin00000001", "\n".join(report.lines()))
        finally:
            con.close()

    def test_02_second_connect_is_idempotent(self) -> None:
        first = pending_db.connect()
        first.close()
        report = migrate_v18.last_report()
        second = pending_db.connect()
        try:
            self.assertEqual(int(second.execute("PRAGMA user_version").fetchone()[0]), 19)
            self.assertIs(migrate_v18.last_report(), report)
            backups = list(self.tmp.glob("pending.db.pre-v18.bak*"))
            self.assertEqual(len(backups), 1)
        finally:
            second.close()
        # 连上已升到 v19；直接重复升级 v19 也是空操作
        con = sqlite3.connect(self.db_path)
        try:
            self.assertFalse(migrate_v19.upgrade(con))
        finally:
            con.close()

    def test_03_rollback_and_reupgrade(self) -> None:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        con.isolation_level = ""
        try:
            self.assertTrue(migrate_v18.upgrade(con))
            migrate_v18.rollback(con)
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 17)
            self.assertTrue(migrate_v18.upgrade(con))
            self.assertEqual(int(con.execute("PRAGMA user_version").fetchone()[0]), 18)
            report = migrate_v18.last_report()
            self.assertEqual(report.changed_docs, 0,
                             "正文已规范过，再次升级不该重复改")
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
