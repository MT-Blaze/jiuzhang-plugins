"""中转站 v17 → v18：待审题目 doc_json 内所有 ``\\fillin`` 统补半角句点。

口径与入库规范化链共用 ``jzo_plugin_sdk.content.math_markdown.ensure_fillin_period``：
- ``\\fillin`` 后跟 ``.``/``。``/``．``（允许隔半/全角空白）统一成 ``\\fillin.``；
- 后跟分号/逗号/汉字/其它字符不动；句末/行尾/只剩空白补 ``.``；
- 只改 JSON 里的字符串值，结构与键名不动；非字符串原样保留。

批量迁移同样遵守四律：
1. 备份优先：动数据前先落 ``pending.db.pre-v18.bak``（内存库与全新空库跳过，已有不覆盖）；
2. 整段单事务：BEGIN → 逐条改写 → integrity/foreign_key 校验 → user_version=18 → COMMIT；
3. 幂等：版本已是 18 直接空操作；重复跑第二遍 0 改动；
4. 失败回滚：异常整段 ROLLBACK，不留下半迁移的半批文档。

``doc_json`` 若带 ``extensions['org.jiuzhang.editor']['source_evidence']``（题干/选项/答案/解析
指纹），内容字段被规范化后同步重算 ``field_sha256`` / ``content_sha256``，避免把纯标点规范化
误判成人工改动而清掉视觉复核回执；已标 ``stale`` 的旧证据不篡改。
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jzo_plugin_sdk.content import math_markdown

VERSION = 18
BACKUP_SUFFIX = ".pre-v18.bak"
# (表名, 主键列, JSON 列)；duplicate_pool 当前可能为空，一并覆盖保持口径一致。
DOC_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("pending_questions", "id", "doc_json"),
    ("duplicate_pool", "pool_id", "doc_json"),
)
EDITOR_NS = "org.jiuzhang.editor"
EVIDENCE_KEY = "source_evidence"


@dataclass(frozen=True)
class MigrationReport:
    version_from: int
    scanned_docs: int
    changed_docs: int
    edits: int
    changed_fields: dict[str, int] = field(default_factory=dict)
    changed_ids: tuple[str, ...] = ()
    skipped_docs: int = 0
    elapsed_ms: float = 0.0
    backup: str = ""

    def lines(self) -> list[str]:
        fields = "、".join(
            f"{key}={value}" for key, value in sorted(self.changed_fields.items())
            if value
        ) or "无"
        ids = self.changed_ids
        listed = "、".join(ids[:20])
        if len(ids) > 20:
            listed += f" 等共 {len(ids)} 条"
        lines = [
            f"[v18] 待审 doc_json：{self.version_from} → {VERSION}；"
            f"扫描 {self.scanned_docs} 条，改动 {self.changed_docs} 条 / {self.edits} 处"
            f"（字段：{fields}；跳过坏 JSON {self.skipped_docs} 条）",
            f"[v18] 改动题号：{listed or '无'}",
            f"[v18] 备份：{self.backup or '新库/内存库跳过'}",
            f"[v18] 耗时 {self.elapsed_ms:.0f} ms；user_version = {VERSION}",
        ]
        return lines


_last_report: MigrationReport | None = None


def last_report() -> MigrationReport | None:
    """最近一次真正执行过的迁移账目；幂等空跑不覆盖。"""
    return _last_report


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _backup(conn: sqlite3.Connection, path_key: str = "") -> Path | None:
    path = _database_file(conn)
    if path is None and path_key:
        candidate = Path(path_key)
        path = candidate if candidate.is_file() else None
    if path is None or not path.is_file():
        return None
    target = path.with_name(path.name + BACKUP_SUFFIX)
    if target.exists():
        return target
    try:
        destination = sqlite3.connect(target)
        try:
            conn.backup(destination)
        finally:
            destination.close()
    except (sqlite3.Error, OSError):
        try:
            shutil.copy2(path, target)
        except OSError:
            return None
    return target


def _top_field(path: str) -> str:
    if not path:
        return "root"
    head = path.split(".", 1)[0]
    return head.split("[", 1)[0]


def _sync_evidence(before: dict[str, Any], after: dict[str, Any]) -> None:
    """内容字段被规范化后，同步未失效的来源证据指纹（只认 stale != True）。"""
    extensions = after.get("extensions")
    if not isinstance(extensions, dict):
        return
    editor = extensions.get(EDITOR_NS)
    if not isinstance(editor, dict):
        return
    evidence = editor.get(EVIDENCE_KEY)
    if not isinstance(evidence, dict) or evidence.get("stale") is True:
        return
    if not evidence.get("content_sha256"):
        return
    try:
        from ..ingest.intake import source_evidence
        before_parts = source_evidence.fingerprint_parts(before)
        after_parts = source_evidence.fingerprint_parts(after)
        if before_parts == after_parts:
            return
        evidence["content_sha256"] = source_evidence.content_fingerprint(after)
        if isinstance(evidence.get("field_sha256"), dict):
            evidence["field_sha256"] = after_parts
    except Exception:  # noqa: BLE001 - 指纹同步失败不阻断正文迁移
        return


def _walk_strings(node: Any, path: str, stats: dict[str, Any]) -> Any:
    if isinstance(node, str):
        if "\\fillin" not in node:
            return node
        updated = math_markdown.ensure_fillin_period(node)
        if updated != node:
            count = math_markdown.fillin_period_edit_count(node)
            stats["edits"] += count
            key = _top_field(path)
            stats["fields"][key] = stats["fields"].get(key, 0) + count
        return updated
    if isinstance(node, list):
        return [
            _walk_strings(item, f"{path}[{index}]" if path else f"[{index}]", stats)
            for index, item in enumerate(node)
        ]
    if isinstance(node, dict):
        return {
            str(key): _walk_strings(
                value, f"{path}.{key}" if path else str(key), stats)
            for key, value in node.items()
        }
    return node


def _transform_document(raw: str) -> tuple[str, int, dict[str, int]] | None:
    """一条 doc_json → (新 JSON 文本, 改写处数, 字段分布)；无改动或坏 JSON 回 None。"""
    try:
        original = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(original, dict):
        return None
    stats: dict[str, Any] = {"edits": 0, "fields": {}}
    updated = _walk_strings(original, "", stats)
    if not stats["edits"]:
        return None
    _sync_evidence(original, updated)
    encoded = json.dumps(updated, ensure_ascii=False, separators=(",", ":"))
    if encoded == raw:
        return None
    return encoded, int(stats["edits"]), dict(stats["fields"])


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _validate(conn: sqlite3.Connection) -> None:
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v18 迁移后 integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v18 迁移后 foreign_key_check 异常：{violations[:5]}")


def _run(conn: sqlite3.Connection, body, version: int) -> None:
    previous_factory = conn.row_factory
    previous_isolation = conn.isolation_level
    conn.isolation_level = None
    try:
        conn.execute("BEGIN")
        try:
            body(conn)
            conn.execute("PRAGMA user_version = " + str(version))
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise RuntimeError(f"v18 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = previous_isolation
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection, *, path_key: str = "") -> bool:
    """把 v17（或更早、已由旧迁移补齐结构）的中转站升到 v18；重复调用空操作。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"中转站结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if conn.in_transaction:
        raise RuntimeError("v18 迁移需要不带事务的连接")

    backup = _backup(conn, path_key) if version > 0 else None
    started = time.perf_counter()
    outcome: dict[str, Any] = {
        "scanned": 0, "changed": 0, "edits": 0,
        "fields": {}, "ids": [], "skipped": 0,
    }

    def body(active: sqlite3.Connection) -> None:
        names = _tables(active)
        fields: dict[str, int] = {}
        changed_ids: list[str] = []
        for table, key_column, column in DOC_COLUMNS:
            if table not in names:
                continue
            rows = active.execute(
                f"SELECT {key_column}, {column} FROM {table} ORDER BY {key_column}"
            ).fetchall()
            for row in rows:
                outcome["scanned"] += 1
                raw = row[1]
                if not isinstance(raw, str) or "\\fillin" not in raw:
                    continue
                try:
                    json.loads(raw)
                except (TypeError, ValueError):
                    outcome["skipped"] += 1
                    continue
                result = _transform_document(raw)
                if result is None:
                    continue
                encoded, edits, by_field = result
                active.execute(
                    f"UPDATE {table} SET {column} = ? WHERE {key_column} = ?",
                    (encoded, row[0]),
                )
                outcome["changed"] += 1
                outcome["edits"] += edits
                changed_ids.append(str(row[0]))
                for name, count in by_field.items():
                    fields[name] = fields.get(name, 0) + count
        _validate(active)
        outcome["fields"] = fields
        outcome["ids"] = changed_ids

    _run(conn, body, VERSION)
    report = MigrationReport(
        version_from=version,
        scanned_docs=int(outcome["scanned"]),
        changed_docs=int(outcome["changed"]),
        edits=int(outcome["edits"]),
        changed_fields=dict(outcome["fields"]),
        changed_ids=tuple(outcome["ids"]),
        skipped_docs=int(outcome["skipped"]),
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        backup=str(backup) if backup else "",
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v18 → v17：只退回版本号；已补的句点不逆向删除，需还原正文请用 ``.pre-v18.bak``。"""
    if conn.in_transaction:
        raise RuntimeError("v18 回滚需要不带事务的连接")
    _run(conn, lambda active: None, 17)


__all__ = [
    "BACKUP_SUFFIX", "DOC_COLUMNS", "MigrationReport", "VERSION",
    "last_report", "rollback", "upgrade",
]
