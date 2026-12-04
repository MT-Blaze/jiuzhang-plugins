"""v2 兼容层的列表筛选、随机取题与导入导出。

筛选只做单表 / EXISTS，跨表（考点→章节→教材、字典 code→id）在 Python 层解析；
v18 两层模型下题干的题型 / 模块 / 学科走 ``stems``，难度 / 问法走 ``questions``，
两表用一次 2 表 JOIN 取回，不连第三张表。导入整批一个事务，任一道不过就整体回滚。
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Iterable

from jzo_plugin_sdk import documents as sdk_docs
from jzo_plugin_sdk.contract import normalize_difficulty
from jzo_plugin_sdk.errors import BankConflict, BankImportError, BankNotFound

from . import compat_doc, compat_ext, compat_outline, dao_base, writer
from .compat_store import _clean, _prepare, _session, _status, _store_snapshots

MAX_PAGE_SIZE = 200
MAX_SEARCH = 100
TOPIC_ID_RE = r"^tp_[a-z0-9]+$"
JOIN = "questions q JOIN stems s ON s.id = q.stem_id"


# ------------------------------------------------------------------ 列表筛选

def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _one(conn: sqlite3.Connection, sql: str, params: tuple | list = ()):
    try:
        return conn.execute(sql, params).fetchone()
    except sqlite3.Error:
        return None


def _exam_point_scope(
    conn: sqlite3.Connection, *, topic: str, chapter: str, textbook: str
) -> list[int] | None:
    """把考点/章节/教材名解析成考点 id 集合；都没给返回 None。"""
    if not (topic or chapter or textbook):
        return None
    if topic:
        if not re.fullmatch(TOPIC_ID_RE, topic):
            raise BankConflict("考点节点 ID 非法")
        return compat_outline.exam_point_ids_under(conn, topic)
    chapter_exam_points: set[int] = set()
    if chapter:
        rows = conn.execute(
            "SELECT id, parent_id FROM dim_textbook_chapters WHERE name = ?", (chapter,)
        ).fetchall()
        for row in rows:
            prefix = "ch" if row[1] is None else "se"
            chapter_exam_points.update(
                compat_outline.exam_point_ids_under(conn, f"tp_{prefix}{int(row[0]):08d}")
            )
        if not chapter_exam_points:
            return []
    exam_point_sql = "SELECT id, chapter_id FROM dim_exam_points"
    result: list[int] = []
    allowed_books: set[int] | None = None
    if textbook:
        allowed_books = {
            int(row[0]) for row in conn.execute(
                "SELECT id FROM dim_textbooks WHERE name = ?", (textbook,)
            )
        }
        if not allowed_books:
            return []
    chapters = {
        int(row[0]): int(row[1])
        for row in conn.execute("SELECT id, textbook_id FROM dim_textbook_chapters")
    }
    for row in conn.execute(exam_point_sql):
        exam_point_id = int(row[0])
        chapter_id = row[1]
        if chapter_id is None:
            continue
        chapter_id = int(chapter_id)
        if chapter_exam_points and exam_point_id not in chapter_exam_points:
            continue
        if allowed_books is not None and chapters.get(chapter_id) not in allowed_books:
            continue
        result.append(exam_point_id)
    return result


def _module_filter(conn: sqlite3.Connection, module: str, module_id: Any) -> int | None:
    """模块筛选：优先收 module_id，其次 name / code；认不出返回 -1（筛空）。"""
    if module_id not in (None, "", 0, "0"):
        try:
            return int(module_id)
        except (TypeError, ValueError):
            return -1
    name = str(module or "").strip()
    if not name:
        return None
    row = _one(conn, "SELECT id FROM dim_modules WHERE name = ? OR code = ? LIMIT 1",
               (name[:64], name[:64]))
    return int(row[0]) if row is not None else -1


def _exam_ids_of_kind(conn: sqlite3.Connection, kind: str) -> list[int]:
    """题源五类 → 卷 id 集合：单表查 exams，分类口径与 ``compat_doc._exam_kind`` 一致。

    4B 口径：real_exam=高考等正式考试（排除竞赛/模拟/校考类型）、mock=模拟考、
    school_exam=期中/期末/月考/周测/开学考、competition=竞赛。
    """
    types = compat_doc.source_scope(conn)["exam_types"]
    clauses: list[str] = []
    params: list[Any] = []
    if kind == "competition":
        clauses.append("exam_type_id = ?")
        params.append(types.get(compat_doc.COMPETITION_TYPE_CODE, -1))
    elif kind == "mock":
        clauses.append("exam_type_id = ?")
        params.append(types.get(compat_doc.MOCK_TYPE_CODE, -1))
    elif kind == "school_exam":
        school_ids = [types[code] for code in compat_doc.SCHOOL_EXAM_TYPE_CODES
                      if code in types]
        if not school_ids:
            return []
        clauses.append("exam_type_id IN (" + ",".join("?" for _ in school_ids) + ")")
        params.extend(school_ids)
    else:
        # real_exam：除竞赛 / 模拟 / 校考类型之外的卷（含学业水平、强基等正式考试）
        special = [types[code] for code in (
            compat_doc.COMPETITION_TYPE_CODE, compat_doc.MOCK_TYPE_CODE,
            *compat_doc.SCHOOL_EXAM_TYPE_CODES) if code in types]
        if not special:
            return [int(row[0]) for row in conn.execute("SELECT id FROM exams")]
        clauses.append("exam_type_id NOT IN (" + ",".join("?" for _ in special) + ")")
        params.extend(special)
    if not clauses:
        return []
    rows = conn.execute("SELECT id FROM exams WHERE " + " AND ".join(clauses), params).fetchall()
    return [int(row[0]) for row in rows]


def _source_kind_filter(conn: sqlite3.Connection, kind: str) -> tuple[str, list[Any]]:
    if kind not in compat_doc.SOURCE_KINDS:
        raise BankConflict(f"未知题源类型 {kind!r}，只认 {'/'.join(compat_doc.SOURCE_KINDS)}")
    if kind == "self_made":
        return "NOT EXISTS (SELECT 1 FROM stem_exams se WHERE se.stem_id = s.id)", []
    exam_ids = _exam_ids_of_kind(conn, kind)
    if not exam_ids:
        return "0", []
    marks = ",".join("?" for _ in exam_ids)
    return ("EXISTS (SELECT 1 FROM stem_exams se WHERE se.stem_id = s.id"
            " AND se.exam_id IN (" + marks + "))"), exam_ids


def _search_clauses(conn: sqlite3.Connection, term: str) -> tuple[list[str], list[Any]]:
    """关键词检索：题干 / 题号 / 旧扩展快照 / v18 卷名与学校名，命中任一路即算。"""
    like = _like(term)
    parts = [
        "s.stem LIKE ? ESCAPE '\\'",
        "q.id = ?",
        "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
        " AND e.namespace = ? AND e.ext_value LIKE ? ESCAPE '\\')",
        "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
        " AND e.namespace = ? AND e.ext_key = 'paper_title'"
        " AND e.ext_value LIKE ? ESCAPE '\\')",
        "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
        " AND e.namespace = ? AND e.ext_key LIKE 'school_ids.%'"
        " AND e.ext_value IN (SELECT code FROM dim_schools"
        " WHERE name LIKE ? ESCAPE '\\' OR short_name LIKE ? ESCAPE '\\'))",
    ]
    params: list[Any] = [like, term, compat_ext.EXT_TAGS_KEY, like,
                         compat_ext.SOURCE_NS, like, compat_ext.SOURCE_NS, like, like]
    exam_ids = {int(row[0]) for row in conn.execute(
        "SELECT id FROM exams WHERE name LIKE ? ESCAPE '\\'", (like,))}
    school_ids = [int(row[0]) for row in conn.execute(
        "SELECT id FROM dim_schools WHERE name LIKE ? ESCAPE '\\'"
        " OR short_name LIKE ? ESCAPE '\\'", (like, like))]
    if school_ids:
        marks = ",".join("?" for _ in school_ids)
        exam_ids.update(int(row[0]) for row in conn.execute(
            "SELECT exam_id FROM exam_school_map WHERE school_id IN (" + marks + ")",
            school_ids))
    if exam_ids:
        marks = ",".join("?" for _ in exam_ids)
        parts.append("EXISTS (SELECT 1 FROM stem_exams se WHERE se.stem_id = s.id"
                     " AND se.exam_id IN (" + marks + "))")
        params.extend(sorted(exam_ids))
    return ["(" + " OR ".join(parts) + ")"], params


def _build_where(
    conn: sqlite3.Connection,
    *,
    grade: str,
    difficulty: str,
    question_type: str,
    module: str,
    module_id: Any,
    source_kind: str,
    chapter: str,
    textbook: str,
    topic: str,
    search: str,
    flag: str,
) -> tuple[list[str], list[Any]]:
    where = ["q.deleted_at IS NULL", "s.deleted_at IS NULL"]
    params: list[Any] = []
    if difficulty and difficulty != "全部":
        code = str(normalize_difficulty(difficulty) or difficulty)[:8]
        row = _one(conn, "SELECT id FROM dict_difficulties WHERE code = ?", (code,))
        where.append("q.difficulty_id = ?")
        params.append(int(row[0]) if row is not None else -1)
    if question_type and question_type != "全部":
        row = _one(conn, "SELECT id FROM dict_question_types WHERE code = ?",
                   (question_type[:32],))
        where.append("s.format_id = ?")
        params.append(int(row[0]) if row is not None else -1)
    module_value = _module_filter(conn, module, module_id)
    if module_value is not None:
        where.append("s.module_id = ?")
        params.append(module_value)
    kind = str(source_kind or "").strip()
    if kind:
        clause, kind_params = _source_kind_filter(conn, kind[:32])
        where.append(clause)
        params.extend(kind_params)
    if grade and grade != "全部":
        where.append(
            "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
            " AND e.namespace = ? AND e.ext_key = 'grade' AND e.ext_value = ?)"
        )
        params.extend([compat_ext.EXT_GRADE_KEY, grade[:20]])
    scope = _exam_point_scope(conn, topic=topic, chapter=chapter, textbook=textbook)
    if scope is not None:
        if not scope:
            where.append("0")
        else:
            marks = ",".join("?" for _ in scope)
            where.append(
                "EXISTS (SELECT 1 FROM question_exam_map m WHERE m.question_id = q.id"
                " AND m.exam_point_id IN (" + marks + "))"
            )
            params.extend(scope)
    term = _clean(search, MAX_SEARCH)
    if term:
        clauses, search_params = _search_clauses(conn, term)
        where.extend(clauses)
        params.extend(search_params)
    if flag:
        if flag == "any":
            where.append(
                "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
                " AND e.namespace = ? AND e.ext_key LIKE 'flags.%')"
            )
            params.append(compat_ext.EXT_MIGRATION_KEY)
        elif flag in compat_ext.REVIEW_FLAGS:
            where.append(
                "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
                " AND e.namespace = ? AND e.ext_key LIKE 'flags.%' AND e.ext_value = ?)"
            )
            params.extend([compat_ext.EXT_MIGRATION_KEY, flag])
        else:
            raise BankConflict(
                f"未知审核标记 {flag!r}，只认 any/{'/'.join(compat_ext.REVIEW_FLAGS)}")
    return where, params


def list_questions(
    *,
    grade: str = "",
    difficulty: str = "",
    question_type: str = "",
    module: str = "",
    module_id: Any = None,
    source_kind: str = "",
    chapter: str = "",
    textbook: str = "",
    topic: str = "",
    search: str = "",
    flag: str = "",
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    with _session() as conn:
        if not compat_doc.has_stems(conn):
            return [], 0
        where, params = _build_where(
            conn, grade=grade, difficulty=difficulty, question_type=question_type,
            module=module, module_id=module_id, source_kind=source_kind,
            chapter=chapter, textbook=textbook, topic=topic, search=search, flag=flag,
        )
        clause = " WHERE " + " AND ".join(where)
        total = int(conn.execute(
            "SELECT COUNT(*) FROM " + JOIN + clause, params
        ).fetchone()[0])
        rows = conn.execute(
            "SELECT q.* FROM " + JOIN + clause + " ORDER BY q.id LIMIT ? OFFSET ?",
            [*params, page_size, (page - 1) * page_size],
        ).fetchall()
        return compat_doc.assemble(conn, rows), total


def random_question(**filters: Any) -> dict[str, Any] | None:
    with _session() as conn:
        if not compat_doc.has_stems(conn):
            return None
        where, params = _build_where(
            conn,
            grade=filters.get("grade", ""), difficulty=filters.get("difficulty", ""),
            question_type=filters.get("question_type", ""),
            module=filters.get("module", ""), module_id=filters.get("module_id"),
            source_kind=filters.get("source_kind", ""),
            chapter=filters.get("chapter", ""), textbook=filters.get("textbook", ""),
            topic=filters.get("topic", ""), search=filters.get("search", ""), flag="",
        )
        row = conn.execute(
            "SELECT q.* FROM " + JOIN + " WHERE " + " AND ".join(where)
            + " ORDER BY RANDOM() LIMIT 1",
            params,
        ).fetchone()
        return compat_doc.assemble(conn, [row])[0] if row is not None else None


def export_documents() -> list[dict[str, Any]]:
    documents: list[dict[str, Any]] = []
    page = 1
    while True:
        items, total = list_questions(page=page, page_size=MAX_PAGE_SIZE)
        documents.extend(items)
        if not items or len(documents) >= total:
            return documents
        page += 1


def import_questions(documents: Iterable[Any], *, mode: str = "upsert") -> dict[str, Any]:
    prepared, errors = sdk_docs.prepare_import_documents(documents)
    if errors:
        raise BankImportError(errors)
    with _session() as conn:
        known = {
            str(row[0]) for row in conn.execute("SELECT code FROM dim_exam_points")
        }
        known_knowledge = {
            str(row[0]) for row in conn.execute("SELECT code FROM dim_knowledge_points")
        }
        existing = {
            str(row[0]) for row in conn.execute("SELECT id FROM questions")
        }
        todo: list[dict[str, Any]] = []
        skipped = 0
        updated = 0
        dropped = 0
        dropped_knowledge = 0
        for document in prepared:
            if mode == "skip" and document["id"] in existing:
                skipped += 1
                continue
            if document["id"] in existing:
                updated += 1
            taxonomy = document.get("taxonomy")
            if isinstance(taxonomy, dict):
                # 旧文档可能还带 topic_ids / exam_direction_ids；只读兼容，
                # 清洗后统一写回 exam_point_ids；知识点沿用 knowledge_point_ids。
                raw = taxonomy.get("exam_point_ids")
                if raw is None:
                    raw = taxonomy.get("topic_ids")
                if raw is None:
                    raw = taxonomy.get("exam_direction_ids")
                wanted = [item for item in (raw or []) if isinstance(item, str)]
                allowed = [item for item in wanted if item in known]
                dropped += len(wanted) - len(allowed)
                knowledge_raw = taxonomy.get("knowledge_point_ids")
                knowledge_wanted = [
                    item for item in (knowledge_raw or []) if isinstance(item, str)
                ]
                knowledge_allowed = [
                    item for item in knowledge_wanted if item in known_knowledge
                ]
                dropped_knowledge += len(knowledge_wanted) - len(knowledge_allowed)
                aliases = ("exam_point_ids", "topic_ids", "exam_direction_ids",
                           "knowledge_point_ids")
                exam_provided = any(key in taxonomy for key in aliases[:3])
                knowledge_provided = "knowledge_point_ids" in taxonomy
                if (len(allowed) != len(wanted) or exam_provided or knowledge_provided):
                    taxonomy = {key: value for key, value in taxonomy.items()
                                if key not in aliases}
                    # 显式给出的空数组也要写回：导入端靠「键在但为空」清空旧关系。
                    if exam_provided:
                        taxonomy["exam_point_ids"] = allowed
                    if knowledge_provided:
                        taxonomy["knowledge_point_ids"] = knowledge_allowed
                    document = {**document, "taxonomy": taxonomy}
            todo.append(document)
        try:
            conn.execute("BEGIN")
            for document in todo:
                question = _prepare(conn, document)
                raw_meta = document.get("meta")
                raw_meta = raw_meta if isinstance(raw_meta, dict) else {}
                meta = {
                    "status": _status(raw_meta.get("status")),
                    "revision": int(raw_meta.get("revision") or 1),
                    "author": _clean(raw_meta.get("author"), 80) or None,
                    "schema_version": _clean(document.get("schema_version"), 32) or None,
                }
                if document["id"] in existing:
                    doc_taxonomy = document.get("taxonomy")
                    doc_taxonomy = doc_taxonomy if isinstance(doc_taxonomy, dict) else {}
                    writer.replace_question(
                        conn, document["id"], question, **meta,
                        manage_transaction=False, allow_missing_answer=True,
                        replace_exam_points="exam_point_ids" in doc_taxonomy,
                        replace_knowledge_points="knowledge_point_ids" in doc_taxonomy,
                    )
                else:
                    writer.create_question(
                        conn, question, question_id=document["id"], **meta,
                        created_at=_clean(raw_meta.get("created_at"), 40) or None,
                        manage_transaction=False, allow_missing_answer=True,
                    )
                existing.add(document["id"])
                _store_snapshots(conn, document["id"], document, None)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {
        "imported": len(todo),
        "updated": updated,
        "skipped": skipped,
        "dropped_topics": dropped,
        "dropped_knowledge": dropped_knowledge,
        "total": len(prepared),
    }
