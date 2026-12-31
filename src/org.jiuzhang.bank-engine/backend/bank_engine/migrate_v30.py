"""引擎库 v29 → v30：存量题库内容三类规范化。

口径与入库链共用 SDK 的 ``question_rules``：
1. 罗马数字小问题头：题头位置小写统一 ``$(i)$``、大写统一 ``$(\\mathrm{I})$``，
   正文引用不动；扫描范围沿用 v29 的内容列（含扩展文本/TikZ 文本）。
2. 选项图改判：某图只挂在单个选项上、其余选项都没有图且题干含配图指代词时，
   图片改判为题干图：``question_images.belongs_to='stem'``、``option_id=NULL``，
   扩展快照 ``org.jiuzhang.core-bank.images`` 同步改 ``role='stem'`` 并去掉
   ``option_key``；选项正文里的图片 Markdown 移除，题干末尾补独立 ``![](...)``
   块（已有引用不重复追加）。图片 id 保持稳定，不破坏已有引用。
3. 题头分值：只剥 ``stems.stem`` 最开头的整段分值括号；``stems_fts`` 由既有
   ``UPDATE OF stem`` 触发器同步，不直接写虚表。

四律沿用 v29：
1. 备份优先：动数据前先落 ``<db>.pre-v30.bak``（内存库跳过，已有不覆盖）；
2. 整段单事务：BEGIN → 逐列改写 → 改图片/扩展 → 校验 → user_version=30 → COMMIT；
3. 重复调用空操作：版本已是 30 直接返回 False；第二遍扫描 0 改动；
4. 失败整段回滚：任何一步不符就回滚并抛 RuntimeError，不重建整库。
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jzo_plugin_sdk.content import question_rules

VERSION = 30
BACKUP_SUFFIX = ".pre-v30.bak"
TEXT_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("stems", "stem", "id"),
    ("stem_options", "content", "id"),
    ("questions", "prompt", "id"),
    ("question_answers", "answer_content", "id"),
    ("question_solutions", "content", "id"),
    ("question_remarks", "remark", "question_id"),
    ("question_supplements", "field_value", "id"),
    ("question_images", "tikz_code", "id"),
)
EXTENSION_TABLE = "question_extensions"
EXTENSION_KEY = ("question_id", "namespace", "ext_key")
IMAGES_NAMESPACE = "org.jiuzhang.core-bank.images"
_IMAGE_MD_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s][^)]*?)\s*\)")


@dataclass(frozen=True)
class TableReport:
    table: str
    column: str
    rows_scanned: int = 0
    rows_hit: int = 0
    rows_changed: int = 0
    roman_lower_hits: int = 0
    roman_lower_changed: int = 0
    roman_upper_hits: int = 0
    roman_upper_changed: int = 0
    score_hits: int = 0
    score_changed: int = 0
    figure_rows: int = 0

    def label(self) -> str:
        return f"{self.table}.{self.column}"

    @property
    def roman_changed(self) -> int:
        return self.roman_lower_changed + self.roman_upper_changed

    def line(self) -> str:
        return (
            f"[v30] {self.label()}：扫描 {self.rows_scanned} 行，命中 {self.rows_hit} 行，"
            f"改动 {self.rows_changed} 行；罗马小写 {self.roman_lower_hits}/"
            f"{self.roman_lower_changed}、大写 {self.roman_upper_hits}/"
            f"{self.roman_upper_changed}，题头分值 {self.score_hits}/"
            f"{self.score_changed}，配图 {self.figure_rows}"
        )


@dataclass(frozen=True)
class FigureHit:
    stem_id: str
    option_key: str
    option_id: int | None
    row_ids: tuple[int, ...]
    paths: tuple[str, ...]
    append: tuple[str, ...]


@dataclass(frozen=True)
class FigureReport:
    stems_hit: int = 0
    images_converted: int = 0
    table_rows_updated: int = 0
    extension_entries_updated: int = 0
    stems_appended: int = 0
    samples: tuple[tuple[str, str, tuple[str, ...]], ...] = ()

    def lines(self) -> list[str]:
        sample = "；".join(
            f"{stem_id}/{key}→{','.join(paths)}"
            for stem_id, key, paths in self.samples[:8]
        ) or "无"
        return [
            f"[v30] 选项图改判：命中 {self.stems_hit} 题 / {self.images_converted} 张；"
            f"question_images 改行 {self.table_rows_updated}，扩展快照改 {self.extension_entries_updated} 条，"
            f"题干末尾追加图片 {self.stems_appended} 题",
            f"[v30] 改判样例：{sample}",
        ]


@dataclass(frozen=True)
class MigrationReport:
    version_from: int
    tables: tuple[TableReport, ...] = ()
    figures: FigureReport = field(default_factory=FigureReport)
    elapsed_ms: float = 0.0
    backup: str = ""

    @property
    def rows_scanned(self) -> int:
        return sum(item.rows_scanned for item in self.tables)

    @property
    def rows_hit(self) -> int:
        return sum(item.rows_hit for item in self.tables)

    @property
    def rows_changed(self) -> int:
        return sum(item.rows_changed for item in self.tables)

    @property
    def roman_lower_hits(self) -> int:
        return sum(item.roman_lower_hits for item in self.tables)

    @property
    def roman_lower_changed(self) -> int:
        return sum(item.roman_lower_changed for item in self.tables)

    @property
    def roman_upper_hits(self) -> int:
        return sum(item.roman_upper_hits for item in self.tables)

    @property
    def roman_upper_changed(self) -> int:
        return sum(item.roman_upper_changed for item in self.tables)

    @property
    def score_changed(self) -> int:
        return sum(item.score_changed for item in self.tables)

    def lines(self) -> list[str]:
        lines = [
            f"[v30] 起点版本 {self.version_from} → {VERSION}",
            f"[v30] 扫描 {len(self.tables)} 个文本列 / {self.rows_scanned} 行；"
            f"命中 {self.rows_hit} 行；改动 {self.rows_changed} 行",
            f"[v30] 罗马小问标号：小写命中 {self.roman_lower_hits} / 改动 {self.roman_lower_changed}，"
            f"大写命中 {self.roman_upper_hits} / 改动 {self.roman_upper_changed}",
            f"[v30] 题头分值：改动 {self.score_changed} 题",
        ]
        lines.extend(item.line() for item in self.tables
                     if item.rows_hit or item.rows_changed)
        lines.extend(self.figures.lines())
        lines.extend([
            f"[v30] 备份：{self.backup or '内存库跳过'}",
            f"[v30] 耗时 {self.elapsed_ms:.0f} ms；user_version = {VERSION}",
        ])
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


def _backup(conn: sqlite3.Connection) -> Path | None:
    path = _database_file(conn)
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


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%'")
    }


# ------------------------------------------------------------------ 选项图预扫描
def _option_image_hits(conn: sqlite3.Connection,
                       names: set[str]) -> list[FigureHit]:
    if not {"stems", "stem_options", "question_images"} <= names:
        return []
    table_rows = conn.execute(
        "SELECT id, stem_id, option_id, belongs_to, path FROM question_images "
        "WHERE belongs_to = 'option' ORDER BY stem_id, id").fetchall()
    option_rows = conn.execute(
        "SELECT id, stem_id, option_label, content FROM stem_options "
        "ORDER BY stem_id, sort_order, id").fetchall()
    options_by_stem: dict[str, list[Any]] = {}
    for row in option_rows:
        options_by_stem.setdefault(str(row[1]), []).append(row)
    rows_by_stem: dict[str, list[Any]] = {}
    for row in table_rows:
        rows_by_stem.setdefault(str(row[1]), []).append(row)
    # 扩展快照里 role=option 的图也参与判定（读取优先于 question_images）。
    ext_by_stem: dict[str, list[tuple[str, str, str]]] = {}
    if EXTENSION_TABLE in names and "questions" in names:
        ext_rows = conn.execute(
            "SELECT question_id, ext_key, ext_type, ext_value FROM question_extensions "
            "WHERE namespace = ? ORDER BY question_id, ext_key",
            (IMAGES_NAMESPACE,)).fetchall()
        grouped: dict[str, list[tuple[str, str, str]]] = {}
        for row in ext_rows:
            grouped.setdefault(str(row[0]), []).append(
                (str(row[1]), str(row[2]), str(row[3] or "")))
        if grouped:
            from . import compat_ext
            qrows = conn.execute(
                "SELECT id, stem_id FROM questions WHERE id IN ("
                + ",".join("?" for _ in grouped) + ")",
                list(grouped)).fetchall()
            stem_of = {str(row[0]): str(row[1]) for row in qrows if row[1]}
            for qid, items in grouped.items():
                stem_id = stem_of.get(qid)
                if not stem_id:
                    continue
                value = compat_ext.unflatten(items)
                images = value.get("images") if isinstance(value, dict) else None
                if not isinstance(images, list):
                    continue
                for item in images:
                    if not isinstance(item, dict):
                        continue
                    if str(item.get("role") or "") != "option":
                        continue
                    key = str(item.get("option_key") or "").strip().upper()
                    uri = str(item.get("uri") or item.get("path") or "").strip()
                    if key and uri:
                        bucket = ext_by_stem.setdefault(stem_id, [])
                        if (key, uri, qid) not in bucket:
                            bucket.append((key, uri, qid))

    md_stems = {
        str(row[1]) for row in option_rows
        if "![" in str(row[3] or "") or "<img" in str(row[3] or "").lower()
    }
    hits: list[FigureHit] = []
    for stem_id in sorted(set(rows_by_stem) | set(ext_by_stem) | md_stems):
        rows = rows_by_stem.get(stem_id) or []
        options = options_by_stem.get(stem_id) or []
        if not options:
            continue
        stem_row = conn.execute(
            "SELECT stem FROM stems WHERE id = ?", (stem_id,)).fetchone()
        stem = str(stem_row[0] or "") if stem_row else ""
        if not question_rules.figure_reference(stem):
            continue
        label_of_id = {int(row[0]): str(row[2] or "").strip().upper()
                       for row in options}
        option_by_label = {str(row[2] or "").strip().upper(): row
                           for row in options}
        with_images: set[str] = set()
        rows_by_label: dict[str, list[Any]] = {}
        for row in rows:
            label = label_of_id.get(int(row[2])) if row[2] is not None else ""
            if label:
                with_images.add(label)
                rows_by_label.setdefault(label, []).append(row)
        for row in options:
            content = str(row[3] or "")
            if "![" in content or "<img" in content.lower():
                label = str(row[2] or "").strip().upper()
                if label:
                    with_images.add(label)
        ext_entries = ext_by_stem.get(stem_id, [])
        for key, _uri, _qid in ext_entries:
            if key in option_by_label:
                with_images.add(key)
        if len(with_images) != 1:
            continue
        target = next(iter(with_images))
        target_option = option_by_label.get(target)
        if target_option is None:
            continue
        target_id = int(target_option[0])
        target_rows = rows_by_label.get(target, [])
        target_ext = [(uri, qid) for key, uri, qid in ext_entries if key == target]
        content = str(target_option[3] or "")
        md_uris = [match.group(1).strip()
                   for match in _IMAGE_MD_RE.finditer(content)]
        paths: list[str] = []
        for row in target_rows:
            path = str(row[4] or "").strip()
            if path and path not in paths:
                paths.append(path)
        for uri, _qid in target_ext:
            if uri and uri not in paths:
                paths.append(uri)
        for uri in md_uris:
            if uri and uri not in paths:
                paths.append(uri)
        if not target_rows and not target_ext and not md_uris:
            continue
        append = [f"![]({uri})" for uri in paths
                  if uri and uri not in stem and f"![]({uri})" not in stem]
        hits.append(FigureHit(
            stem_id=stem_id,
            option_key=target,
            option_id=target_id,
            row_ids=tuple(int(row[0]) for row in target_rows),
            paths=tuple(paths),
            append=tuple(append),
        ))
    return hits


def _remove_image_markdown(content: str, uris: list[str]) -> tuple[str, int]:
    wanted = {uri for uri in uris if uri}
    if not wanted or "![" not in content:
        return content, 0
    removed = [0]

    def replace(match: re.Match[str]) -> str:
        if match.group(1).strip() in wanted:
            removed[0] += 1
            return ""
        return match.group(0)

    updated = _IMAGE_MD_RE.sub(replace, content)
    if updated != content:
        updated = re.sub(r"[ \t]+\n", "\n", updated)
        updated = re.sub(r"\n{3,}", "\n\n", updated).strip()
    return updated, removed[0]


def _append_stem_images(stem: str, snippets: tuple[str, ...]) -> tuple[str, int]:
    existing = stem
    additions: list[str] = []
    for snippet in snippets:
        uri = snippet[4:-1] if snippet.startswith("![](") else ""
        if snippet in existing or (uri and uri in existing):
            continue
        additions.append(snippet)
    if not additions:
        return stem, 0
    body = stem.rstrip()
    joined = "\n\n".join(additions)
    return (body + "\n\n" + joined) if body else joined, len(additions)


# ------------------------------------------------------------------ 文本列改写
def _rewrite_text_tables(conn: sqlite3.Connection, names: set[str],
                         hits: list[FigureHit]) -> tuple[tuple[TableReport, ...], int]:
    append_map = {hit.stem_id: hit.append for hit in hits if hit.append}
    remove_map = {hit.option_id: list(hit.paths)
                  for hit in hits if hit.option_id is not None}
    reports: list[TableReport] = []
    stems_appended = 0
    for table, column, key in TEXT_COLUMNS:
        if table not in names:
            continue
        scanned = hit_rows = changed_rows = 0
        lower_hits = lower_changed = 0
        upper_hits = upper_changed = 0
        score_hits = score_changed = 0
        figure_rows = 0
        rows = conn.execute(
            f'SELECT "{key}", "{column}" FROM "{table}" '
            f'WHERE "{column}" IS NOT NULL ORDER BY "{key}"').fetchall()
        for row in rows:
            scanned += 1
            text = row[1]
            if not isinstance(text, str):
                continue
            updated = text
            row_hit = False
            if table == "stems" and column == "stem":
                updated, marker = question_rules.strip_leading_score_marker(updated)
                if marker:
                    score_hits += 1
                    row_hit = True
                    if updated != text:
                        score_changed += 1
                snippets = append_map.get(str(row[0]))
                if snippets:
                    appended_text, added = _append_stem_images(updated, snippets)
                    if added:
                        updated = appended_text
                        stems_appended += 1
                        figure_rows += 1
                        row_hit = True
            if table == "stem_options":
                uris = remove_map.get(int(row[0]))
                if uris:
                    cleaned, removed = _remove_image_markdown(updated, uris)
                    if removed:
                        updated = cleaned
                        figure_rows += 1
                        row_hit = True
            if "(" in updated or "（" in updated:
                romanized, stats = question_rules.normalize_roman_text(
                    updated, compact_answer=(table == "question_answers"))
                if stats.lower_hits or stats.upper_hits:
                    row_hit = True
                    lower_hits += stats.lower_hits
                    lower_changed += stats.lower_changed
                    upper_hits += stats.upper_hits
                    upper_changed += stats.upper_changed
                    updated = romanized
            if row_hit:
                hit_rows += 1
            if updated != text:
                changed_rows += 1
                conn.execute(
                    f'UPDATE "{table}" SET "{column}" = ? WHERE "{key}" = ?',
                    (updated, row[0]))
        reports.append(TableReport(
            table=table, column=column, rows_scanned=scanned,
            rows_hit=hit_rows, rows_changed=changed_rows,
            roman_lower_hits=lower_hits, roman_lower_changed=lower_changed,
            roman_upper_hits=upper_hits, roman_upper_changed=upper_changed,
            score_hits=score_hits, score_changed=score_changed,
            figure_rows=figure_rows))
    if EXTENSION_TABLE in names:
        scanned = hit_rows = changed_rows = 0
        lower_hits = lower_changed = upper_hits = upper_changed = 0
        rows = conn.execute(
            'SELECT "question_id", "namespace", "ext_key", "ext_value" '
            f'FROM "{EXTENSION_TABLE}" WHERE "ext_type" = ? '
            'AND "ext_value" IS NOT NULL '
            'ORDER BY "question_id", "namespace", "ext_key"', ("str",)).fetchall()
        for row in rows:
            scanned += 1
            text = row[3]
            if not isinstance(text, str) or ("(" not in text and "（" not in text):
                continue
            romanized, stats = question_rules.normalize_roman_text(text)
            if not (stats.lower_hits or stats.upper_hits):
                continue
            hit_rows += 1
            lower_hits += stats.lower_hits
            lower_changed += stats.lower_changed
            upper_hits += stats.upper_hits
            upper_changed += stats.upper_changed
            if romanized != text:
                changed_rows += 1
                conn.execute(
                    f'UPDATE "{EXTENSION_TABLE}" SET "ext_value" = ? '
                    'WHERE "question_id" = ? AND "namespace" = ? AND "ext_key" = ?',
                    (romanized, row[0], row[1], row[2]))
        reports.append(TableReport(
            table=EXTENSION_TABLE, column="ext_value", rows_scanned=scanned,
            rows_hit=hit_rows, rows_changed=changed_rows,
            roman_lower_hits=lower_hits, roman_lower_changed=lower_changed,
            roman_upper_hits=upper_hits, roman_upper_changed=upper_changed))
    return tuple(reports), stems_appended


def _apply_figure_rows(conn: sqlite3.Connection, hits: list[FigureHit]) -> int:
    updated = 0
    for hit in hits:
        for row_id in hit.row_ids:
            cursor = conn.execute(
                "UPDATE question_images SET belongs_to = 'stem', option_id = NULL "
                "WHERE id = ? AND (belongs_to != 'stem' OR option_id IS NOT NULL)",
                (row_id,))
            updated += max(0, int(cursor.rowcount or 0))
    return updated


def _apply_figure_extensions(conn: sqlite3.Connection,
                             names: set[str], hits: list[FigureHit]) -> int:
    if EXTENSION_TABLE not in names or "questions" not in names or not hits:
        return 0
    from . import compat_ext
    changed = 0
    for hit in hits:
        qids = [str(row[0]) for row in conn.execute(
            "SELECT id FROM questions WHERE stem_id = ?", (hit.stem_id,))]
        for qid in qids:
            rows = conn.execute(
                'SELECT "ext_key", "ext_type", "ext_value" FROM question_extensions '
                'WHERE question_id = ? AND namespace = ? ORDER BY ext_key',
                (qid, IMAGES_NAMESPACE)).fetchall()
            if not rows:
                continue
            value = compat_ext.unflatten(
                [(str(row[0]), str(row[1]), str(row[2] or "")) for row in rows])
            images = value.get("images") if isinstance(value, dict) else None
            if not isinstance(images, list):
                continue
            touched = False
            for item in images:
                if not isinstance(item, dict):
                    continue
                if str(item.get("role") or "") != "option":
                    continue
                key = str(item.get("option_key") or "").strip().upper()
                uri = str(item.get("uri") or item.get("path") or "").strip()
                if key != hit.option_key:
                    continue
                if hit.paths and uri not in hit.paths:
                    continue
                item["role"] = "stem"
                item.pop("option_key", None)
                changed += 1
                touched = True
            if touched:
                compat_ext.replace_namespace(conn, qid, IMAGES_NAMESPACE, value)
    return changed


def _validate(conn: sqlite3.Connection) -> None:
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise RuntimeError(f"v30 迁移后 integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"v30 迁移后 foreign_key_check 异常：{violations[:5]}")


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
            raise RuntimeError(f"v30 迁移失败（已回滚，原库未动）：{exc}") from exc
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = previous_isolation
        conn.row_factory = previous_factory


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v29 库升到 v30；重复调用是空操作。返回是否发生了变更。"""
    global _last_report
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version == VERSION:
        return False
    if version < VERSION - 1:
        raise RuntimeError(f"v30 迁移要求先升到 v29（当前 {version}）")
    names = _table_names(conn)
    if "stems" not in names:
        raise RuntimeError("v30 迁移找不到 stems，拒绝在坏库上动手")
    if conn.in_transaction:
        raise RuntimeError("v30 迁移需要不带事务的连接")

    backup = _backup(conn)
    started = time.perf_counter()
    outcome: dict[str, Any] = {}

    def body(active: sqlite3.Connection) -> None:
        hits = _option_image_hits(active, names)
        tables, stems_appended = _rewrite_text_tables(active, names, hits)
        rows_updated = _apply_figure_rows(active, hits)
        ext_updated = _apply_figure_extensions(active, names, hits)
        figure = FigureReport(
            stems_hit=len(hits),
            images_converted=sum(len(hit.paths) for hit in hits),
            table_rows_updated=rows_updated,
            extension_entries_updated=ext_updated,
            stems_appended=stems_appended,
            samples=tuple((hit.stem_id, hit.option_key, hit.paths)
                          for hit in hits[:8]),
        )
        _validate(active)
        outcome["tables"] = tables
        outcome["figures"] = figure

    _run(conn, body, VERSION)
    report = MigrationReport(
        version_from=version,
        tables=outcome["tables"],
        figures=outcome["figures"],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        backup=str(backup) if backup else "",
    )
    _last_report = report
    for line in report.lines():
        print(line, flush=True)
    return True


def rollback(conn: sqlite3.Connection) -> None:
    """v30 → v29：只退回版本号；已规范的正文不逆向撤回，真还原请用 ``.pre-v30.bak``。"""
    if conn.in_transaction:
        raise RuntimeError("v30 回滚需要不带事务的连接")
    _run(conn, lambda active: None, 29)


__all__ = [
    "BACKUP_SUFFIX", "EXTENSION_TABLE", "FigureHit", "FigureReport",
    "MigrationReport", "TEXT_COLUMNS", "TableReport", "VERSION",
    "last_report", "rollback", "upgrade",
]
