"""九章题库 v2 的只读快照读取器（stdio MCP 与测试共用，不写库）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
参照参考项目 ``mathbank/agent_reads.py`` 的「只读事务 + 投影 + 稳定修订哈希」
思路重写，数据源改为九章 ``org.jiuzhang.bank-engine.v2.db`` 的纯关系表
（stems/questions/stem_options/question_answers/question_solutions/
question_images/question_knowledge_map/...）；没有主/辅考点角色，任何关联即算；
没有 seq_num 网页题号，改用稳定 ``q_`` id 与按入库时间倒序的列表序号。
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from . import paths

PROFILES = ("candidate", "teaching", "evidence")
MAX_BATCH_SIZE = 10
IMAGE_ROLE_BELONGS = {
    "content": ("stem", "option"),
    "answer": ("answer", "solution"),
    "review": (),
}
EMBEDDED_IMAGE = re.compile(r"(/static/uploads/[A-Za-z0-9_.-]{1,120})")


class ReadError(ValueError):
    """可展示给用户的只读诊断，不含本机路径。"""


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _revision(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _int(value: Any, name: str, minimum: int = 1, maximum: int = 2**63 - 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ReadError(f"{name} 必须在 {minimum} 至 {maximum} 之间")
    return value


def _text(value: Any, name: str, maximum: int = 500) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
        raise ReadError(f"{name} 必须是不超过 {maximum} 字符的文本")
    return value.strip()


def _qids(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)) or not values or len(values) > MAX_BATCH_SIZE:
        raise ReadError(f"题目 ID 必须是 1 至 {MAX_BATCH_SIZE} 项的数组")
    result: list[str] = []
    for value in values:
        if not isinstance(value, str) or not re.fullmatch(r"q_[A-Za-z0-9_-]{8,64}", value):
            raise ReadError("题目 ID 必须是 q_ 开头的稳定编号")
        if value in result:
            raise ReadError("题目 ID 不能重复")
        result.append(value)
    return result


def _json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


@dataclass
class Selection:
    clauses: list[str]
    params: list[Any]
    query: str = ""
    query_fields: tuple[str, ...] = ()
    source: str = ""
    matched_codes: tuple[str, ...] = ()
    resolved_points: tuple[dict[str, Any], ...] = ()
    notes: tuple[str, ...] = ()


class ReaderBase:
    """单一只读 SQLite 事务；上下文管理器退出即回滚关闭，绝不建库或迁移。"""

    def __init__(self, db_path: Path | str | None = None, *, uploads_dir: Path | str | None = None,
                 workspace_storage_dir: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else paths.bank_db_path()
        self.uploads_dir = Path(uploads_dir) if uploads_dir is not None else paths.uploads_dir()
        self.workspace_storage_dir = (
            Path(workspace_storage_dir) if workspace_storage_dir is not None
            else paths.workspace_storage_dir())
        self.connection: sqlite3.Connection | None = None
        self._dict_cache: dict[str, Any] | None = None
        self._ordinals: dict[str, int] | None = None
        self._exam_cache: dict[int, dict[str, Any]] | None = None

    def __enter__(self) -> "ReaderBase":
        if self.connection is not None:
            raise ReadError("读取会话已经打开")
        if not self.db_path.is_file():
            raise FileNotFoundError("题库数据库不存在")
        uri = self.db_path.resolve().as_uri() + "?mode=ro"
        try:
            self.connection = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA query_only=ON")
            self.connection.execute("BEGIN")
            tables = {row[0] for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"questions", "stems"}.issubset(tables):
                raise ReadError("当前文件不是九章题库引擎 v2 数据库")
        except Exception:
            self.close()
            raise
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def close(self) -> None:
        if self.connection is not None:
            try:
                self.connection.rollback()
            finally:
                self.connection.close()
                self.connection = None

    # ------------------------------------------------------------------ 基础
    def _execute(self, sql: str, params: Any = ()) -> sqlite3.Cursor:
        if self.connection is None:
            raise ReadError("请在 with BankReader(...) 会话中查询")
        return self.connection.execute(sql, params)

    def _dicts(self) -> dict[str, Any]:
        if self._dict_cache is not None:
            return self._dict_cache
        def rows(table: str) -> list[sqlite3.Row]:
            return list(self._execute(f"SELECT * FROM {table}"))
        self._dict_cache = {
            "question_types": {int(r["id"]): r for r in rows("dict_question_types")},
            "difficulties": {int(r["id"]): r for r in rows("dict_difficulties")},
            "qualities": {int(r["id"]): r for r in rows("dict_question_qualities")},
            "subjects": {int(r["id"]): r for r in rows("dict_subjects")},
            "modules": {int(r["id"]): r for r in rows("dim_modules")},
            "grades": {int(r["id"]): r for r in rows("dict_grades")},
        }
        return self._dict_cache

    def _dict_maps(self) -> dict[str, Any]:
        d = self._dicts()
        return {
            "type_by_id": {k: str(v["code"]) for k, v in d["question_types"].items()},
            "type_label": {k: str(v["name"]) for k, v in d["question_types"].items()},
            "type_id_by_code": {str(v["code"]): k for k, v in d["question_types"].items()},
            "diff_by_id": {k: str(v["code"]) for k, v in d["difficulties"].items()},
            "diff_label": {k: str(v["name"]) for k, v in d["difficulties"].items()},
            "diff_id_by_code": {str(v["code"]): k for k, v in d["difficulties"].items()},
            "quality": {k: str(v["code"]) for k, v in d["qualities"].items()},
            "subject": {k: str(v["name"]) for k, v in d["subjects"].items()},
            "module": {k: (str(v["code"]), str(v["name"])) for k, v in d["modules"].items()},
            "grade": {k: str(v["name"]) for k, v in d["grades"].items()},
        }

    def _ordinal_map(self) -> dict[str, int]:
        if self._ordinals is None:
            rows = self._execute(
                "SELECT q.id FROM questions q JOIN stems s ON s.id=q.stem_id"
                " WHERE q.deleted_at IS NULL AND s.deleted_at IS NULL"
                " ORDER BY q.created_at DESC, q.id DESC")
            self._ordinals = {str(row[0]): index for index, row in enumerate(rows, 1)}
        return self._ordinals

    def ordinal_for(self, question_id: str) -> int | None:
        return self._ordinal_map().get(str(question_id or ""))

    def is_active(self, question_id: str) -> bool:
        return str(question_id or "") in self._ordinal_map()

    def import_catalog(self, compulsory: str = "") -> dict[str, Any]:
        """九章口径的录入目录：教材册列表 / 指定册的章节目录 + 模块与学科。"""
        compulsory = _text(compulsory, "教材册名", 100)
        maps = self._dict_maps()
        books = [{
            "id": int(row["id"]), "name": str(row["name"]), "code": str(row["code"]),
            "volume_name": str(row["volume_name"] or ""),
            "subject": maps["subject"].get(int(row["subject_id"]), ""),
            "grade": maps["grade"].get(int(row["grade_id"]), "") if row["grade_id"] else "",
        } for row in self._execute(
            "SELECT * FROM dim_textbooks ORDER BY subject_id, sort_order, id")]
        result: dict[str, Any] = {
            "version_code": "jiuzhang", "subject": "数学",
            "note": "九章题库没有教材版本/册章节的强制分类；submit_questions 可按知识点编码与题型/难度提交，"
                    "教材册章节可选写入 taxonomy。",
            "modules": [{"code": code, "name": name} for _mid, (code, name) in
                        sorted(maps["module"].items())],
            "question_types": [{"value": code, "label": maps["type_label"][tid]}
                               for tid, code in sorted(maps["type_by_id"].items())],
            "difficulties": [{"value": code, "label": maps["diff_label"][did]}
                             for did, code in sorted(maps["diff_by_id"].items())],
        }
        if compulsory:
            matched = [book for book in books
                       if compulsory in (book["name"], book["code"], book["volume_name"])]
            if not matched:
                raise ReadError("没有该教材册名，请先省略 compulsory 查阅目录。")
            book_ids = [book["id"] for book in matched]
            marks = ",".join("?" for _ in book_ids)
            chapters = []
            for row in self._execute(
                    "SELECT id,name,code,parent_id,sort_order FROM dim_textbook_chapters"
                    " WHERE textbook_id IN (" + marks + ") ORDER BY parent_id IS NOT NULL,"
                    " sort_order, id", book_ids):
                chapters.append({"id": int(row["id"]), "name": str(row["name"]),
                                 "code": str(row["code"]), "parent_id": row["parent_id"]})
            result["compulsory"] = compulsory
            result["chapters"] = chapters[:400]
            result["chapters_truncated"] = len(chapters) > 400
        else:
            result["textbooks"] = books[:300]
            result["textbooks_truncated"] = len(books) > 300
            result["textbooks_total"] = len(books)
        return result

    # ------------------------------------------------------------------ 能力
    def capabilities(self) -> dict[str, Any]:
        maps = self._dict_maps()
        total = self._execute(
            "SELECT COUNT(*) FROM questions q JOIN stems s ON s.id=q.stem_id"
            " WHERE q.deleted_at IS NULL AND s.deleted_at IS NULL").fetchone()[0]
        type_counts = {int(r[0]): int(r[1]) for r in self._execute(
            "SELECT s.format_id, COUNT(*) FROM questions q JOIN stems s ON s.id=q.stem_id"
            " WHERE q.deleted_at IS NULL AND s.deleted_at IS NULL GROUP BY s.format_id")}
        diff_counts = {int(r[0]): int(r[1]) for r in self._execute(
            "SELECT q.difficulty_id, COUNT(*) FROM questions q JOIN stems s ON s.id=q.stem_id"
            " WHERE q.deleted_at IS NULL AND s.deleted_at IS NULL GROUP BY q.difficulty_id")}
        question_types = [
            {"value": code, "label": maps["type_label"][tid], "count": type_counts.get(tid, 0)}
            for tid, code in sorted(maps["type_by_id"].items())
        ]
        difficulties = [
            {"value": code, "label": maps["diff_label"][did], "count": diff_counts.get(did, 0)}
            for did, code in sorted(maps["diff_by_id"].items())
        ]
        return {
            "read_only": True,
            "schema_version": int(self._execute("PRAGMA user_version").fetchone()[0]),
            "total_questions": int(total),
            "question_types": question_types,
            "difficulties": difficulties,
            "subjects": [{"id": sid, "name": name} for sid, name in sorted(maps["subject"].items())],
            "modules": [{"id": mid, "code": code, "name": name}
                        for mid, (code, name) in sorted(maps["module"].items())],
            "profiles": list(PROFILES),
            "default_page_size": 10,
            "max_page_size": 20,
            "max_batch_size": MAX_BATCH_SIZE,
            "knowledge_points_available": True,
            "query_is_literal": True,
            "identity_note": "题目稳定身份是 q_ 开头的 id；seq_num 是按入库时间倒序的列表序号，会随增删变化，引用请用 id。",
            "knowledge_note": "九章题库知识点无主/辅角色，任一关联即算；knowledge_points 仅返回 code 与 name。",
            "quality_note": "has_answer 表示有答案或解析；has_review 表示有评析或备注，不证明题目已人工核验。",
            "mcp_workspace_note": "submit_questions 只进助手待审工作区；只有 preview_import 通过且 commit_import 凭预检码才写入主库。",
        }

    # ------------------------------------------------------------------ 知识点
    def knowledge_points(self, query: str = "", *, offset: int = 0, limit: int = 10,
                         compulsory: str = "", chapter: str = "", knowledge: str = "",
                         version_code: str | None = None) -> dict[str, Any]:
        del version_code
        query = _text(query, "知识点搜索", 200)
        limit = _int(limit, "目录返回条数", 1, 100)
        offset = _int(offset, "目录偏移", 0, 100_000_000)
        clauses, params = [], []
        if query:
            if query.startswith("#"):
                clauses.append("k.code = ?")
                params.append(query[1:].strip())
            else:
                pattern = _like(query)
                clauses.append("(k.code LIKE ? ESCAPE '\\' OR k.name LIKE ? ESCAPE '\\'"
                               " OR COALESCE(k.pinyin,'') LIKE ? ESCAPE '\\'"
                               " OR COALESCE(k.initials,'') LIKE ? ESCAPE '\\')")
                params.extend([pattern] * 4)
        textbook_filter = _text(compulsory, "教材册名", 100)
        chapter_filter = _text(chapter, "章名", 100) or _text(knowledge, "小节名", 100)
        if textbook_filter or chapter_filter:
            self._apply_chapter_filter(clauses, params, textbook_filter, chapter_filter)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        total = self._execute("SELECT COUNT(*) FROM dim_knowledge_points k" + where, params).fetchone()[0]
        rows = self._execute(
            "SELECT k.* FROM dim_knowledge_points k" + where +
            " ORDER BY k.sort_order, k.code LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
        maps = self._dict_maps()
        items = []
        for row in rows:
            path_names = []
            current = row
            guard = 0
            while current is not None and guard < 8:
                path_names.append(str(current["name"]))
                parent_id = current["parent_id"]
                current = self._execute(
                    "SELECT * FROM dim_knowledge_points WHERE id = ?", (parent_id,)).fetchone() \
                    if parent_id is not None else None
                guard += 1
            items.append({
                "id": str(row["code"]), "code": str(row["code"]), "name": str(row["name"]),
                "parent_id": row["parent_id"], "subject": maps["subject"].get(int(row["subject_id"]), ""),
                "path": list(reversed(path_names)),
                "initials": str(row["initials"] or ""), "pinyin": str(row["pinyin"] or ""),
            })
        return {"items": items, "total": int(total), "limit": limit, "offset": offset,
                "next_offset": offset + limit if offset + limit < total else None,
                "truncated": offset + len(items) < total}

    def _apply_chapter_filter(self, clauses: list[str], params: list[Any],
                              textbook: str, chapter: str) -> None:
        point_ids: set[int] | None = None
        if textbook or chapter:
            tb_clauses, tb_params = [], []
            if textbook:
                tb_clauses.append("(name = ? OR code = ? OR volume_name = ?)")
                tb_params.extend([textbook, textbook, textbook])
            if chapter:
                ch_clauses = "name = ? OR code = ?"
                if tb_clauses:
                    tb_sql = "SELECT id FROM dim_textbooks WHERE " + " AND ".join(tb_clauses)
                    rows = self._execute(
                        "SELECT id FROM dim_textbook_chapters WHERE (" + ch_clauses + ")"
                        " AND textbook_id IN (" + tb_sql + ")", [chapter, chapter, *tb_params]).fetchall()
                else:
                    rows = self._execute(
                        "SELECT id FROM dim_textbook_chapters WHERE " + ch_clauses,
                        (chapter, chapter)).fetchall()
            else:
                rows = self._execute(
                    "SELECT id FROM dim_textbooks WHERE " + " AND ".join(tb_clauses), tb_params).fetchall()
                chapter_rows = self._execute(
                    "SELECT id FROM dim_textbook_chapters WHERE textbook_id IN (" +
                    ",".join("?" for _ in rows) + ")", [int(r[0]) for r in rows]).fetchall() if rows else []
                rows = chapter_rows
            chapter_ids = [int(r[0]) for r in rows]
            if not chapter_ids:
                clauses.append("0=1")
                return
            marks = ",".join("?" for _ in chapter_ids)
            mapping = self._execute(
                "SELECT knowledge_point_id FROM chapter_knowledge_map WHERE chapter_id IN (" + marks + ")",
                chapter_ids).fetchall()
            point_ids = {int(r[0]) for r in mapping}
        if point_ids is not None:
            if not point_ids:
                clauses.append("0=1")
            else:
                ordered = sorted(point_ids)
                clauses.append("k.id IN (" + ",".join("?" for _ in ordered) + ")")
                params.extend(ordered)

    # ------------------------------------------------------------------ 筛选
    def _matching_exam_ids(self, keyword: str) -> set[int]:
        needle = keyword.casefold()
        result = set()
        for exam in self._source_cache().values():
            if needle in exam["text"].casefold():
                result.add(exam["exam_id"])
        return result

    def _source_cache(self) -> dict[int, dict[str, Any]]:
        if self._exam_cache is not None:
            return self._exam_cache
        exams = list(self._execute("SELECT * FROM exams"))
        maps = self._dict_maps()
        exam_types = {int(r["id"]): str(r["name"]) for r in self._execute("SELECT id,name FROM dict_exam_types")}
        orgs = {int(r["id"]): str(r["name"]) for r in self._execute("SELECT id,name FROM dict_exam_orgs")}
        regions = {int(r["id"]): str(r["name"]) for r in self._execute("SELECT id,name FROM dim_regions")}
        cache: dict[int, dict[str, Any]] = {}
        for row in exams:
            pieces = [str(row["name"] or ""), str(row["file_name"] or "")]
            if row["year"]:
                pieces.append(str(row["year"]))
            if row["exam_org_id"]:
                pieces.append(orgs.get(int(row["exam_org_id"]), ""))
            if row["exam_type_id"]:
                pieces.append(exam_types.get(int(row["exam_type_id"]), ""))
            if row["region_id"]:
                pieces.append(regions.get(int(row["region_id"]), ""))
            grade_id = row["grade_id"]
            if grade_id:
                pieces.append(maps["grade"].get(int(grade_id), ""))
            text = " ".join(piece for piece in pieces if piece)
            cache[int(row["id"])] = {"exam_id": int(row["id"]), "row": row, "text": text}
        self._exam_cache = cache
        return cache

    def _source_exam_clause(self, keyword: str) -> tuple[str, list[Any]]:
        ids = sorted(self._matching_exam_ids(keyword))
        if not ids:
            return "0=1", []
        marks = ",".join("?" for _ in ids)
        return ("EXISTS (SELECT 1 FROM stem_exams se WHERE se.stem_id = s.id"
                " AND se.exam_id IN (" + marks + "))", ids)

    def _resolve_points(self, codes: list[str] | None, query: str) -> list[dict[str, Any]]:
        resolved: list[dict[str, Any]] = []
        if codes:
            marks = ",".join("?" for _ in codes)
            rows = self._execute(
                "SELECT code, name FROM dim_knowledge_points WHERE code IN (" + marks + ")",
                codes).fetchall()
            found = {str(r["code"]): {"code": str(r["code"]), "name": str(r["name"])} for r in rows}
            missing = [code for code in codes if code not in found]
            if missing:
                raise ReadError("未知知识点编码：" + "、".join(missing[:5]) + "，请先查 search_knowledge_points")
            resolved = [found[code] for code in codes]
        if query:
            if query.startswith("#"):
                rows = self._execute(
                    "SELECT code,name FROM dim_knowledge_points WHERE code = ?",
                    (query[1:].strip(),)).fetchall()
            else:
                pattern = _like(query)
                rows = self._execute(
                    "SELECT code,name FROM dim_knowledge_points WHERE code LIKE ? ESCAPE '\\'"
                    " OR name LIKE ? ESCAPE '\\' ORDER BY name,code LIMIT 65",
                    (pattern, pattern)).fetchall()
            if len(rows) > 64:
                raise ReadError("知识点名称匹配超过64项，请先查询目录并选择明确编码")
            resolved.extend({"code": str(r["code"]), "name": str(r["name"])} for r in rows)
        if not resolved:
            return []
        deduped = {item["code"]: item for item in resolved}
        return list(deduped.values())


__all__ = ["MAX_BATCH_SIZE", "PROFILES", "EMBEDDED_IMAGE", "ReadError", "Selection", "ReaderBase"]
