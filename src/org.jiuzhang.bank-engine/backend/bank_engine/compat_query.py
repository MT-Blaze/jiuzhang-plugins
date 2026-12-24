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
from jzo_plugin_sdk.errors import BankConflict, BankImportError

from . import compat_doc, compat_ext, writer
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


def _resolve_dim_ids(conn: sqlite3.Connection, table: str, value: str,
                     columns: tuple[str, ...]) -> set[int]:
    """把 id / code / name 解析成字典行 id 集合；解析不到返回空集。"""
    raw = str(value or "").strip()[:100]
    if not raw:
        return set()
    if raw.isdigit():
        return {int(raw)}
    for column in columns:
        rows = _fetch_all(conn, f"SELECT id FROM {table} WHERE {column} = ?", (raw,))
        if rows:
            return {int(row[0]) for row in rows}
    return set()


def _fetch_all(conn: sqlite3.Connection, sql: str, params: tuple | list = ()) -> list:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _chapter_subtree(conn: sqlite3.Connection, seeds: set[int]) -> set[int]:
    rows = _fetch_all(conn, "SELECT id, parent_id FROM dim_textbook_chapters")
    children: dict[int, list[int]] = {}
    for row in rows:
        parent = int(row[1]) if row[1] is not None else None
        if parent is not None:
            children.setdefault(parent, []).append(int(row[0]))
    found = set(seeds)
    stack = list(seeds)
    while stack:
        current = stack.pop()
        for child in children.get(current, ()):
            if child not in found:
                found.add(child)
                stack.append(child)
    return found


def _resolve_chapters(conn: sqlite3.Connection, value: str,
                      textbook_ids: set[int] | None) -> set[int]:
    raw = str(value or "").strip()[:100]
    if not raw:
        return set()
    if raw.isdigit():
        return {int(raw)}
    for column in ("name", "code"):
        if textbook_ids:
            marks = ",".join("?" for _ in textbook_ids)
            rows = _fetch_all(
                conn,
                f"SELECT id FROM dim_textbook_chapters WHERE {column} = ?"
                f" AND textbook_id IN ({marks})",
                (raw, *sorted(textbook_ids)),
            )
        else:
            rows = _fetch_all(
                conn, f"SELECT id FROM dim_textbook_chapters WHERE {column} = ?", (raw,))
        if rows:
            return {int(row[0]) for row in rows}
    return set()


def _points_of_chapters(conn: sqlite3.Connection, chapter_ids: set[int]) -> set[int]:
    if not chapter_ids:
        return set()
    rows = _fetch_all(
        conn,
        "SELECT knowledge_point_id FROM chapter_knowledge_map WHERE chapter_id IN ("
        + ",".join("?" for _ in chapter_ids) + ")",
        tuple(sorted(chapter_ids)),
    )
    return {int(row[0]) for row in rows}


def _knowledge_scope(conn: sqlite3.Connection, *, topic: str, chapter: str,
                     textbook: str) -> set[int] | None:
    """教材册次 / 章节 / 知识点 → 命中的知识点 id 集合（交集）。

    知识点即考点：任一关联命中即算，没有主 / 辅角色之分。
    """
    if not (topic or chapter or textbook):
        return None
    scopes: list[set[int]] = []
    textbook_ids: set[int] | None = None
    if textbook:
        textbook_ids = _resolve_dim_ids(
            conn, "dim_textbooks", textbook, ("code", "name", "volume_name"))
        if not textbook_ids:
            return set()
        marks = ",".join("?" for _ in textbook_ids)
        rows = _fetch_all(
            conn,
            "SELECT id FROM dim_textbook_chapters WHERE textbook_id IN ("
            + marks + ")",
            tuple(sorted(textbook_ids)),
        )
        chapter_ids = {int(row[0]) for row in rows}
        if not chapter_ids:
            return set()
        scopes.append(_points_of_chapters(conn, chapter_ids))
    if chapter:
        chapter_ids = _resolve_chapters(conn, chapter, textbook_ids)
        if not chapter_ids:
            return set()
        chapter_ids = _chapter_subtree(conn, chapter_ids)
        scopes.append(_points_of_chapters(conn, chapter_ids))
    if topic:
        if re.fullmatch(TOPIC_ID_RE, topic):
            # 旧考点节点 ID 在 v26 已退役：认不出就按空结果处理，绝不静默放宽。
            return set()
        point_ids = _resolve_dim_ids(
            conn, "dim_knowledge_points", topic, ("code", "name"))
        if not point_ids:
            return set()
        scopes.append(point_ids)
    if not scopes:
        return None
    return set.intersection(*scopes)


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


def _term_clauses(conn: sqlite3.Connection, term: str) -> tuple[list[str], list[Any]]:
    """单个关键词：``#题号`` 只查题号 / 题目 id，其余查题干、解析、来源、标签等。"""
    raw = term.strip()
    if raw.startswith("#") and len(raw) > 1:
        number = raw[1:][:20]
        like = _like(number)
        parts = [
            "q.id = ?",
            "q.id LIKE ? ESCAPE '\\'",
            "EXISTS (SELECT 1 FROM stem_exams se WHERE se.stem_id = s.id"
            " AND (se.question_no = ? OR se.question_no LIKE ? ESCAPE '\\'))",
        ]
        return ["(" + " OR ".join(parts) + ")"], [number, like, number, like]
    like = _like(raw)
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
        "EXISTS (SELECT 1 FROM question_answers qa WHERE qa.question_id = q.id"
        " AND qa.answer_content LIKE ? ESCAPE '\\')",
        "EXISTS (SELECT 1 FROM question_solutions qs WHERE qs.question_id = q.id"
        " AND qs.content LIKE ? ESCAPE '\\')",
    ]
    params: list[Any] = [like, raw[:80], compat_ext.EXT_TAGS_KEY, like,
                         compat_ext.SOURCE_NS, like, compat_ext.SOURCE_NS, like, like,
                         like, like]
    exam_rows = _fetch_all(
        conn,
        "SELECT id FROM exams WHERE name LIKE ? ESCAPE '\\'"
        " OR file_name LIKE ? ESCAPE '\\'",
        (like, like),
    )
    if not exam_rows:
        exam_rows = _fetch_all(
            conn, "SELECT id FROM exams WHERE name LIKE ? ESCAPE '\\'", (like,))
    exam_ids = {int(row[0]) for row in exam_rows}
    school_ids = [int(row[0]) for row in _fetch_all(
        conn,
        "SELECT id FROM dim_schools WHERE name LIKE ? ESCAPE '\\'"
        " OR short_name LIKE ? ESCAPE '\\'",
        (like, like),
    )]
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


def _search_clauses(conn: sqlite3.Connection, search: str) -> tuple[list[str], list[Any]]:
    """空格分隔多词 AND（最多 8 个）；每个词可分布在题干/解析/答案/来源/标签。"""
    terms = [item for item in re.split(r"\s+", str(search or "").strip()) if item][:8]
    clauses: list[str] = []
    params: list[Any] = []
    for term in terms:
        if len(term) > MAX_SEARCH:
            term = term[:MAX_SEARCH]
        part_clauses, part_params = _term_clauses(conn, term)
        clauses.extend(part_clauses)
        params.extend(part_params)
    return clauses, params


RULE_FIELDS = ("all", "stem", "answer", "solution", "source", "tags")
RULE_OPERATORS = ("include", "exclude")
MAX_RULES = 8


def parse_rules(raw: Any) -> list[tuple[str, str, str]]:
    """解析多条关键词条件：``field~operator~keyword``，最多 8 条。"""
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        rows = [str(item) for item in raw]
    else:
        rows = [line for line in str(raw).split("\n") if line.strip()]
    if len(rows) > MAX_RULES:
        raise ValueError(f"关键词条件最多 {MAX_RULES} 条")
    parsed: list[tuple[str, str, str]] = []
    for line in rows:
        parts = line.split("~", 2)
        if len(parts) != 3:
            raise ValueError("关键词条件格式应为 field~operator~keyword")
        field, operator, keyword = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if field not in RULE_FIELDS:
            raise ValueError(f"未知关键词字段：{field[:20]}")
        if operator not in RULE_OPERATORS:
            raise ValueError(f"未知关键词算子：{operator[:20]}")
        if not keyword or len(keyword) > MAX_SEARCH:
            raise ValueError("关键词条件的关键词不能为空且不超过 100 字")
        parsed.append((field, operator, keyword))
    return parsed


def _rule_clauses(conn: sqlite3.Connection, raw_rules: Any) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for field, operator, keyword in parse_rules(raw_rules):
        like = _like(keyword)
        if field == "all":
            inner, inner_params = _search_clauses(conn, keyword)
        elif field == "stem":
            inner, inner_params = ["s.stem LIKE ? ESCAPE '\\'"], [like]
        elif field == "answer":
            inner = [
                "(EXISTS (SELECT 1 FROM question_answers qa WHERE qa.question_id = q.id"
                " AND qa.answer_content LIKE ? ESCAPE '\\')"
                " OR EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
                " AND e.namespace = ? AND e.ext_value LIKE ? ESCAPE '\\'))"
            ]
            inner_params = [like, compat_ext.ANSWER_NS, like]
        elif field == "solution":
            inner = [
                "(EXISTS (SELECT 1 FROM question_solutions qs WHERE qs.question_id = q.id"
                " AND qs.content LIKE ? ESCAPE '\\')"
                " OR EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
                " AND e.namespace = ? AND e.ext_value LIKE ? ESCAPE '\\'))"
            ]
            inner_params = [like, compat_ext.ANSWER_NS, like]
        elif field == "source":
            inner = [
                "(EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
                " AND e.namespace = ? AND e.ext_value LIKE ? ESCAPE '\\')"
                " OR EXISTS (SELECT 1 FROM stem_exams se WHERE se.stem_id = s.id"
                " AND se.exam_id IN (SELECT id FROM exams WHERE name LIKE ? ESCAPE '\\'"
                " OR file_name LIKE ? ESCAPE '\\'))"
                " OR EXISTS (SELECT 1 FROM stem_exams se WHERE se.stem_id = s.id"
                " AND se.exam_id IN (SELECT em.exam_id FROM exam_school_map em"
                " WHERE em.school_id IN (SELECT id FROM dim_schools WHERE name LIKE ? ESCAPE '\\'"
                " OR short_name LIKE ? ESCAPE '\\'))))"
            ]
            inner_params = [compat_ext.SOURCE_NS, like, like, like, like, like]
        else:  # tags
            inner = [
                "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
                " AND e.namespace = ? AND e.ext_value LIKE ? ESCAPE '\\')"
            ]
            inner_params = [compat_ext.EXT_TAGS_KEY, like]
        condition = "(" + " AND ".join(inner) + ")"
        if operator == "exclude":
            condition = "NOT " + condition
        clauses.append(condition)
        params.extend(inner_params)
    return clauses, params


def _build_where(
    conn: sqlite3.Connection,
    *,
    grade: str,
    difficulty: str,
    question_type: str,
    module: str,
    module_id: Any,
    chapter: str,
    textbook: str,
    topic: str,
    search: str,
    flag: str = "",
    rules: Any = "",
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
    if grade and grade != "全部":
        where.append(
            "EXISTS (SELECT 1 FROM question_extensions e WHERE e.question_id = q.id"
            " AND e.namespace = ? AND e.ext_key = 'grade' AND e.ext_value = ?)"
        )
        params.extend([compat_ext.EXT_GRADE_KEY, grade[:20]])
    scope = _knowledge_scope(conn, topic=topic, chapter=chapter, textbook=textbook)
    if scope is not None:
        if not scope:
            where.append("0")
        else:
            ordered = sorted(scope)[:800]
            marks = ",".join("?" for _ in ordered)
            where.append(
                "EXISTS (SELECT 1 FROM question_knowledge_map qkm"
                " WHERE qkm.question_id = q.id AND qkm.knowledge_point_id IN ("
                + marks + "))"
            )
            params.extend(ordered)
    term = _clean(search, MAX_SEARCH)
    if term:
        clauses, search_params = _search_clauses(conn, term)
        where.extend(clauses)
        params.extend(search_params)
    rule_clauses, rule_params = _rule_clauses(conn, rules)
    where.extend(rule_clauses)
    params.extend(rule_params)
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
    chapter: str = "",
    textbook: str = "",
    topic: str = "",
    search: str = "",
    rules: Any = "",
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
            module=module, module_id=module_id,
            chapter=chapter, textbook=textbook, topic=topic, search=search,
            rules=rules, flag=flag,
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
                # 旧文档可能还带 exam_point_ids / topic_ids / exam_direction_ids；
                # v26 考点链路已删表，这些键只统计后丢弃；知识点沿用 knowledge_point_ids。
                exam_aliases = ("exam_point_ids", "topic_ids", "exam_direction_ids")
                exam_provided = any(key in taxonomy for key in exam_aliases)
                for key in exam_aliases:
                    dropped += len([
                        item for item in (taxonomy.get(key) or [])
                        if isinstance(item, str)
                    ])
                knowledge_raw = taxonomy.get("knowledge_point_ids")
                knowledge_wanted = [
                    item for item in (knowledge_raw or []) if isinstance(item, str)
                ]
                knowledge_allowed = [
                    item for item in knowledge_wanted if item in known_knowledge
                ]
                dropped_knowledge += len(knowledge_wanted) - len(knowledge_allowed)
                knowledge_provided = "knowledge_point_ids" in taxonomy
                if (exam_provided or knowledge_provided
                        or len(knowledge_allowed) != len(knowledge_wanted)):
                    aliases = exam_aliases + ("knowledge_point_ids",)
                    taxonomy = {key: value for key, value in taxonomy.items()
                                if key not in aliases}
                    # 显式给出的空数组也要写回：导入端靠「键在但为空」清空旧关系。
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
                        manage_transaction=False,
                        replace_knowledge_points="knowledge_point_ids" in doc_taxonomy,
                    )
                else:
                    writer.create_question(
                        conn, question, question_id=document["id"], **meta,
                        created_at=_clean(raw_meta.get("created_at"), 40) or None,
                        manage_transaction=False,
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
