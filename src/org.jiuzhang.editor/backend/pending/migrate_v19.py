"""中转站 v18 → v19：存量题目文档三类规范化的统一迁移。

覆盖规则（规则单源 ``jzo_plugin_sdk.content.question_rules``）：
1. 罗马数字小问题头：题头位置小写统一 ``$(i)$``、大写统一 ``$(\\mathrm{I})$``，
   正文引用保守不动；``doc_json`` 内所有字符串值按题头口径收敛；
2. 选项图改判：某图只挂在单个选项上、其余选项无图且题干含配图指代词时，
   ``images[*].role`` 改 ``stem``、去掉 ``option_key``、选项 ``image_ids`` 移除、
   题干末尾补独立 ``![](...)`` 图片块（已有引用不重复追加）；
3. 题头分值：只剥题干最开头的整段分值括号（``（17分）`` / ``（本小题满分 12 分）``
   等），同步处理含 exam-zh 题干环境的源码字符串，避免编辑保存还原。

批量迁移遵守四律（沿用 v18）：
1. 备份优先：先落 ``pending.db.pre-v19.bak``（内存库/全新空库跳过，已有不覆盖）；
2. 整段单事务：BEGIN → 逐条改写 → integrity/foreign_key 校验 → user_version=19 → COMMIT；
3. 幂等：版本已是 19 直接空操作；第二遍 0 改动；
4. 失败回滚：异常整段 ROLLBACK，不留下半迁移的半批文档。

``source_evidence`` 未失效时按规范化后的正文同步重算指纹，避免纯写法规范化被误判成
人工改动；已标 ``stale`` 的旧证据不篡改。
"""

from __future__ import annotations

import copy
import json
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jzo_plugin_sdk.content import question_rules

VERSION = 19
BACKUP_SUFFIX = ".pre-v19.bak"
DOC_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("pending_questions", "id", "doc_json"),
    ("duplicate_pool", "pool_id", "doc_json"),
)
EDITOR_NS = "org.jiuzhang.editor"
EVIDENCE_KEY = "source_evidence"
_ENV_MARKERS = ("\\begin{question}", "\\begin{problem}")


@dataclass(frozen=True)
class MigrationReport:
    version_from: int
    scanned_docs: int
    changed_docs: int
    roman_lower_hits: int = 0
    roman_lower_changed: int = 0
    roman_upper_hits: int = 0
    roman_upper_changed: int = 0
    score_changed: int = 0
    source_score_changed: int = 0
    figure_docs: int = 0
    figure_images: int = 0
    changed_fields: dict[str, int] = field(default_factory=dict)
    changed_ids: tuple[str, ...] = ()
    figure_samples: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    samples: tuple[tuple[str, str, str], ...] = ()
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
        figures = "；".join(
            f"{qid}/{key}→{','.join(images)}" for qid, key, images in self.figure_samples[:8]
        ) or "无"
        lines = [
            f"[v19] 待审 doc_json：{self.version_from} → {VERSION}；"
            f"扫描 {self.scanned_docs} 条，改动 {self.changed_docs} 条"
            f"（字段：{fields}；跳过坏 JSON {self.skipped_docs} 条）",
            f"[v19] 罗马小问标号：小写命中 {self.roman_lower_hits} / 改动 {self.roman_lower_changed}，"
            f"大写命中 {self.roman_upper_hits} / 改动 {self.roman_upper_changed}",
            f"[v19] 题头分值：题干剥离 {self.score_changed} 题，源码环境剥离 {self.source_score_changed} 处",
            f"[v19] 选项图改判：命中 {self.figure_docs} 题 / {self.figure_images} 张；样例：{figures}",
            f"[v19] 改动题号：{listed or '无'}",
            f"[v19] 备份：{self.backup or '新库/内存库跳过'}",
            f"[v19] 耗时 {self.elapsed_ms:.0f} ms；user_version = {VERSION}",
        ]
        if self.samples:
            rendered = "；".join(
                f"{kind}:{before}→{after}" for kind, before, after in self.samples[:6]
            )
            lines.insert(2, f"[v19] 罗马样例：{rendered}")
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
        if not node:
            return node
        updated = node
        if any(marker in updated for marker in _ENV_MARKERS):
            updated, marker = question_rules.strip_score_in_source_env(updated)
            if marker:
                stats["source_score_changed"] += 1
                key = _top_field(path)
                stats["fields"][key] = stats["fields"].get(key, 0) + 1
        compact = _top_field(path) == "answer"
        updated, roman = question_rules.normalize_roman_text(
            updated, compact_answer=compact)
        if roman.lower_hits or roman.upper_hits:
            stats["roman_lower_hits"] += roman.lower_hits
            stats["roman_lower_changed"] += roman.lower_changed
            stats["roman_upper_hits"] += roman.upper_hits
            stats["roman_upper_changed"] += roman.upper_changed
            if len(stats["samples"]) < 8:
                stats["samples"].extend(
                    roman.samples[: 8 - len(stats["samples"])])
            changes = roman.lower_changed + roman.upper_changed
            if changes:
                key = _top_field(path)
                stats["fields"][key] = stats["fields"].get(key, 0) + changes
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


def _transform_document(raw: str) -> tuple[str, dict[str, Any]] | None:
    """一条 doc_json → (新 JSON 文本, 统计)；无改动或坏 JSON 回 None。"""
    try:
        original = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(original, dict):
        return None
    stats: dict[str, Any] = {
        "roman_lower_hits": 0, "roman_lower_changed": 0,
        "roman_upper_hits": 0, "roman_upper_changed": 0,
        "score_changed": 0, "source_score_changed": 0,
        "figure_docs": 0, "figure_images": 0,
        "fields": {}, "samples": [], "figure_samples": [],
    }
    before = copy.deepcopy(original)
    document = original
    stem = document.get("stem")
    if isinstance(stem, str) and stem:
        cleaned, marker = question_rules.strip_leading_score_marker(stem)
        if marker:
            document["stem"] = cleaned
            stats["score_changed"] += 1
            stats["fields"]["stem"] = stats["fields"].get("stem", 0) + 1
    updated = _walk_strings(document, "", stats)
    after = updated
    # 选项图改判在文本规范化之后：题干末尾追加的图片块不带罗马标号。
    fig = question_rules.reclassify_option_figures(after)
    if fig.hit:
        stats["figure_docs"] += 1
        stats["figure_images"] += len(fig.images) + fig.moved_markdown
        stats["fields"]["images"] = stats["fields"].get("images", 0) + 1
        if len(stats["figure_samples"]) < 8:
            stats["figure_samples"].append(
                (str(after.get("id") or ""), fig.option_key, tuple(fig.images)))
    if after == before:
        return None
    _sync_evidence(before, after)
    encoded = json.dumps(after, ensure_ascii=False, separators=(",", ":"))
    if encoded == raw:
        return None
    return encoded, stats


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _validate(conn: sqlite3.Connection) -> None:
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v19 迁移后 integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v19 迁移后 foreign_key_check 异常：{violations[:5]}")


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
            raise RuntimeError(f"v19 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = previous_isolation
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection, *, path_key: str = "") -> bool:
    """把 v18 的中转站升到 v19；重复调用空操作。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"中转站结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if version < VERSION - 1:
        raise RuntimeError(f"v19 迁移要求先升到 v18（当前 {version}）")
    if conn.in_transaction:
        raise RuntimeError("v19 迁移需要不带事务的连接")

    backup = _backup(conn, path_key)
    started = time.perf_counter()
    outcome: dict[str, Any] = {
        "scanned": 0, "changed": 0, "skipped": 0,
        "roman_lower_hits": 0, "roman_lower_changed": 0,
        "roman_upper_hits": 0, "roman_upper_changed": 0,
        "score_changed": 0, "source_score_changed": 0,
        "figure_docs": 0, "figure_images": 0,
        "fields": {}, "ids": [], "samples": [], "figure_samples": [],
    }

    def body(active: sqlite3.Connection) -> None:
        names = _tables(active)
        fields: dict[str, int] = {}
        changed_ids: list[str] = []
        samples: list[tuple[str, str, str]] = []
        figure_samples: list[tuple[str, str, tuple[str, ...]]] = []
        for table, key_column, column in DOC_COLUMNS:
            if table not in names:
                continue
            rows = active.execute(
                f"SELECT {key_column}, {column} FROM {table} ORDER BY {key_column}"
            ).fetchall()
            for row in rows:
                outcome["scanned"] += 1
                raw = row[1]
                if not isinstance(raw, str) or not raw.strip():
                    continue
                try:
                    json.loads(raw)
                except (TypeError, ValueError):
                    outcome["skipped"] += 1
                    continue
                result = _transform_document(raw)
                if result is None:
                    continue
                encoded, stats = result
                active.execute(
                    f"UPDATE {table} SET {column} = ? WHERE {key_column} = ?",
                    (encoded, row[0]),
                )
                outcome["changed"] += 1
                changed_ids.append(str(row[0]))
                for key in ("roman_lower_hits", "roman_lower_changed",
                            "roman_upper_hits", "roman_upper_changed",
                            "score_changed", "source_score_changed",
                            "figure_docs", "figure_images"):
                    outcome[key] += int(stats.get(key) or 0)
                for name, count in (stats.get("fields") or {}).items():
                    fields[name] = fields.get(name, 0) + int(count)
                if len(samples) < 8:
                    samples.extend((stats.get("samples") or [])[: 8 - len(samples)])
                if len(figure_samples) < 8:
                    figure_samples.extend(
                        (stats.get("figure_samples") or [])[: 8 - len(figure_samples)])
        _validate(active)
        outcome["fields"] = fields
        outcome["ids"] = changed_ids
        outcome["samples"] = samples
        outcome["figure_samples"] = figure_samples

    _run(conn, body, VERSION)
    report = MigrationReport(
        version_from=version,
        scanned_docs=int(outcome["scanned"]),
        changed_docs=int(outcome["changed"]),
        roman_lower_hits=int(outcome["roman_lower_hits"]),
        roman_lower_changed=int(outcome["roman_lower_changed"]),
        roman_upper_hits=int(outcome["roman_upper_hits"]),
        roman_upper_changed=int(outcome["roman_upper_changed"]),
        score_changed=int(outcome["score_changed"]),
        source_score_changed=int(outcome["source_score_changed"]),
        figure_docs=int(outcome["figure_docs"]),
        figure_images=int(outcome["figure_images"]),
        changed_fields=dict(outcome["fields"]),
        changed_ids=tuple(outcome["ids"]),
        figure_samples=tuple(outcome["figure_samples"]),
        samples=tuple(outcome["samples"]),
        skipped_docs=int(outcome["skipped"]),
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        backup=str(backup) if backup else "",
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v19 → v18：只退回版本号；已规范的正文不逆向撤回，真还原请用 ``.pre-v19.bak``。"""
    if conn.in_transaction:
        raise RuntimeError("v19 回滚需要不带事务的连接")
    _run(conn, lambda active: None, 18)


__all__ = [
    "BACKUP_SUFFIX", "DOC_COLUMNS", "MigrationReport", "VERSION",
    "last_report", "rollback", "upgrade",
]
