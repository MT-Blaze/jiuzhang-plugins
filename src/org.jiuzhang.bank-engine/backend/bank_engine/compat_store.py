"""v2 题库对旧 ``bank.*`` 契约的读写兼容层。

旧插件与中转站只认 ``question_contract`` 文档：这里负责
「文档 → 准备对象 → v2 单表分步落库」以及反向装配（``compat_doc``）。
写入时把契约答案/来源/分类快照按命名空间存进 ``question_extensions``，
原生从表同步建立，读理由 ``compat_doc`` 优先回放快照、缺了再从表现场还原。
"""

from __future__ import annotations

import copy
import re
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterable, Iterator

from jzo_plugin_sdk import documents as sdk_docs
from jzo_plugin_sdk import questions as sdk_questions
from jzo_plugin_sdk.contract import CONTRACT_VERSION
from jzo_plugin_sdk.errors import BankConflict, BankNotFound

from . import compat_cache, compat_doc, compat_ext, dao_base, entry, paths, writer
from .writer import EntryRejected

MAX_BASKET = 200
TOPIC_ID_RE = r"^tp_[a-z0-9]+$"


def connect() -> sqlite3.Connection:
    return dao_base.connect()


@contextmanager
def _session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def _clean(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _status(value: Any) -> str:
    text = str(value or "published")
    return text if text in ("draft", "published", "archived") else "published"


def _subject_code(conn: sqlite3.Connection, document: dict[str, Any]) -> str:
    """学科缺省推断：v26 考点表已删，改按知识点编码取学科。"""
    taxonomy = document.get("taxonomy")
    taxonomy = taxonomy or {}
    codes = [item for item in (taxonomy.get("knowledge_point_ids") or [])
             if isinstance(item, str)]
    if codes:
        row = conn.execute(
            "SELECT subject_id FROM dim_knowledge_points WHERE code = ? LIMIT 1", (codes[0],)
        ).fetchone()
        if row is not None:
            subject = conn.execute(
                "SELECT code FROM dict_subjects WHERE id = ?", (int(row[0]),)
            ).fetchone()
            if subject is not None:
                return str(subject[0])
    return ""


def _subject_code_of(conn: sqlite3.Connection, question_id: str) -> str:
    """v18 学科挂在题干：编辑/合并时按 stem 回填，别拿「未分学科」把题拒收。"""
    row = conn.execute(
        "SELECT s.subject_id FROM questions q JOIN stems s ON s.id = q.stem_id"
        " WHERE q.id = ?", (question_id,)
    ).fetchone()
    if row is None or row[0] is None:
        return ""
    subject = conn.execute(
        "SELECT code FROM dict_subjects WHERE id = ?", (int(row[0]),)
    ).fetchone()
    return "" if subject is None else str(subject[0])


def _prepare(conn: sqlite3.Connection, document: dict[str, Any], *,
             subject_code: str = "",
             sources: list[dict[str, Any]] | None = None) -> Any:
    """契约文档 → ``NewQuestion``；学科缺省取调用方回填，再按考点推断，最后交给入口默认。"""
    payload = dict(document)
    # 录题端把工作区全局 subject_id 放在私有扩展里（契约根不接受 subject_id），
    # 到这里翻译成入口字段，subject_id 优先于知识点的学科推断。
    if payload.get("subject_id") in (None, ""):
        extensions = document.get("extensions")
        editor = extensions.get("org.jiuzhang.editor") if isinstance(extensions, dict) else None
        if isinstance(editor, dict) and editor.get("subject_id") not in (None, ""):
            payload["subject_id"] = editor.get("subject_id")
    payload["subject_code"] = (
        _clean(document.get("subject_code"), 32) or _clean(subject_code, 32)
        or _subject_code(conn, document)
    )
    try:
        return entry.prepare_question(conn, payload, exact_type=True, sources=sources)
    except EntryRejected as exc:
        raise sdk_questions.QuestionValidationError([str(exc)]) from exc


def _meta_of(document: dict[str, Any], *, status: str, revision: int) -> dict[str, Any]:
    meta = document.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    return {
        "status": status,
        "revision": max(1, int(revision)),
        "author": _clean(meta.get("author"), 80) or None,
        "schema_version": _clean(document.get("schema_version"), 32) or None,
        "created_at": _clean(meta.get("created_at"), 40) or None,
    }


def _store_snapshots(
    conn: sqlite3.Connection,
    question_id: str,
    document: dict[str, Any],
    sources: list[dict[str, Any]] | None,
    *,
    preserve_sources: bool = False,
) -> None:
    """写扩展快照：调用方扩展 + 答案/主来源/额外来源/分类；缺的命名空间直接清空。"""
    extensions = dict(document.get("extensions") or {})
    grade = _clean(document.get("grade"), 20)
    source = document.get("source")
    if not grade and isinstance(source, dict):
        grade = _clean(source.get("grade"), 20)
    if not grade:
        for value in extensions.values():
            if isinstance(value, dict) and _clean(value.get("grade"), 20):
                grade = _clean(value.get("grade"), 20)
                break
    if grade and not isinstance(extensions.get(compat_ext.EXT_GRADE_KEY), dict):
        extensions[compat_ext.EXT_GRADE_KEY] = {"grade": grade}
    images = document.get("images")
    if isinstance(images, list) and images:
        extensions[compat_ext.EXT_IMAGES_KEY] = {"images": images}
    if "tags" in document:
        tags = document.get("tags")
        tags = [str(item) for item in tags] if isinstance(tags, list) else []
        tags = [item for item in tags if item.strip()][:32]
        if tags:
            extensions[compat_ext.EXT_TAGS_KEY] = {"tags": tags}
        else:
            extensions.pop(compat_ext.EXT_TAGS_KEY, None)
    compat_ext.replace_client_extensions(conn, question_id, extensions)
    # 来源事实只住 stem_exams + exams 真关系（没有主来源/快照主次之分）：
    # 旧版本落过的 source/sources 扩展快照一律清掉，读路径不再依赖它们。
    for legacy_ns in (compat_ext.SOURCE_NS, compat_ext.SOURCES_NS):
        compat_ext.drop_namespace(conn, question_id, legacy_ns)
    for namespace, value in (
        (compat_ext.ANSWER_NS, document.get("answer")),
        (compat_ext.TAXONOMY_NS, document.get("taxonomy")),
    ):
        if namespace == compat_ext.TAXONOMY_NS and isinstance(value, dict):
            # 空数组只是「清空动作」的标记，不值得留一份空快照让回显误判。
            value = {key: item for key, item in value.items()
                     if item not in (None, "", [], {})}
        if value:
            compat_ext.replace_namespace(conn, question_id, namespace, value)
        else:
            compat_ext.drop_namespace(conn, question_id, namespace)


def _empty_document(question_id: str) -> dict[str, Any]:
    """v18 之前的老库没有题干层：题目行还在时返回空壳文档，绝不 IndexError。"""
    return {
        "schema_version": CONTRACT_VERSION, "id": question_id, "stem_key": "",
        "type": "solution", "prompt": "", "ordinal": 1, "stem": "",
        "difficulty": "L1", "usage_count": 0,
        "module": "", "module_code": "", "extensions": {},
        "meta": {"created_at": "", "updated_at": "", "revision": 1, "status": "published"},
    }


def _document(conn: sqlite3.Connection, question_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM questions WHERE id = ? AND deleted_at IS NULL", (question_id,)
    ).fetchone()
    if row is None:
        raise BankNotFound(f"题库中没有题目 {question_id}")
    documents = compat_doc.assemble(conn, [row])
    return documents[0] if documents else _empty_document(question_id)


def _drop_empty_solution(document: dict[str, Any]) -> dict[str, Any]:
    """解析为空时不带 solution / solutions 键：契约只收非空解析，空解析按「没有解析」落库。"""
    solutions = document.get("solutions")
    if isinstance(solutions, list) and not solutions:
        document.pop("solutions", None)
        document.pop("solution", None)
    elif "solutions" in document:
        # solutions 是主源；solution 缺省/空串交给契约从主解派生。
        if not str(document.get("solution") or "").strip():
            document.pop("solution", None)
    if not str(document.get("solution") or "").strip():
        document.pop("solution", None)
    return document


def _patch_legacy_solution(document: dict[str, Any], patch: dict[str, Any],
                            current: dict[str, Any]) -> None:
    """旧客户端只传 solution 时，多解题只改主解正文并保留其余解法。"""
    existing = current.get("solutions")
    value = patch.get("solution")
    if not isinstance(existing, list) or not existing:
        return
    if not isinstance(value, str) or not value.strip():
        document.pop("solutions", None)
        document.pop("solution", None)
        return
    items = [dict(item) for item in existing if isinstance(item, dict)]
    if not items:
        return
    primary = next(
        (index for index, item in enumerate(items) if item.get("is_primary")), 0)
    items[primary]["content"] = value
    document["solutions"] = items
    document["solution"] = value


def create_question(document: Any, *, sources: Any = None) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise sdk_questions.QuestionValidationError(["(root): 请求体必须是 JSON 对象"])
    prepared = sdk_questions.prepare_new_question(document)
    prepared = _drop_empty_solution(dict(sdk_docs.intake_document(prepared)))
    sdk_questions.validate_question(prepared)
    extra_sources = sdk_docs.normalize_sources(sources)
    meta = _meta_of(prepared, status="published", revision=1)
    with _session() as conn:
        question = _prepare(conn, prepared, sources=extra_sources)
        try:
            created = writer.create_question(
                conn, question, question_id=prepared["id"], **meta
            )
        except EntryRejected as exc:
            raise sdk_questions.QuestionValidationError([str(exc)]) from exc
        _store_snapshots(conn, created.id, prepared, extra_sources)
        conn.commit()
        return _document(conn, created.id)


def _clear_explicit_source_fields(conn: sqlite3.Connection, question_id: str,
                                  document: dict[str, Any]) -> None:
    """老师手动明确清空公共字段时，同步把 exams 表里会回读的派生列一起清掉。

    ``ensure_exam`` 用 COALESCE 更新地区 / 层级 / 年份等列，显式清空时 source 里没有
    这些键，旧列值会在读回时被重新拼进 source。只在扩展里带 ``cleared_fields``
    标记（录题工作台批次同步写入）时清理对应列，正常编辑一个字节都不动。
    """
    cleared: set[str] = set()
    extensions = document.get("extensions") if isinstance(document.get("extensions"), dict) else {}
    for value in extensions.values():
        if isinstance(value, dict) and isinstance(value.get("cleared_fields"), list):
            cleared.update(str(item) for item in value["cleared_fields"] if str(item))
    if not cleared:
        return
    row = conn.execute(
        "SELECT stem_id FROM questions WHERE id = ?", (question_id,)
    ).fetchone()
    if row is None:
        return
    exam_ids = [int(item[0]) for item in conn.execute(
        "SELECT exam_id FROM stem_exams WHERE stem_id = ?", (str(row[0]),)
    ).fetchall()]
    if not exam_ids:
        return
    columns = {
        "region": "region_id",
        "exam_level": "exam_level_id",
        "year": "year",
        "month": "month",
        "mock_round": "mock_round",
        "semester": "semester",
    }
    for field, column in columns.items():
        if field not in cleared:
            continue
        placeholders = ",".join("?" for _ in exam_ids)
        conn.execute(
            f"UPDATE exams SET {column} = NULL WHERE id IN ({placeholders})",
            exam_ids,
        )


def update_question(question_id: str, patch: Any, *, sources: Any = None) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise sdk_questions.QuestionValidationError(["(root): 请求体必须是 JSON 对象"])
    extra_sources = sdk_docs.normalize_sources(sources)
    remount_sources = sources is not None or "source" in patch
    # 编辑链路只重建文档里点名要改的桥表：键缺失 = 老师没碰，原关系原样保留；
    # 键在但为空数组 = 明确清空。绝不能拿回显文档的缺省值去覆盖整组关系。
    taxonomy_patch = patch.get("taxonomy") if isinstance(patch.get("taxonomy"), dict) else {}
    replace_knowledge_points = "knowledge_point_ids" in taxonomy_patch
    source_match = patch.get("source_match") if isinstance(patch.get("source_match"), dict) else None
    with _session() as conn:
        current = _document(conn, question_id)
        document = dict(current)
        # 3.0 两层入口字段也随补丁回写：stem_key/prompt/ordinal 缺一不可，
        # 否则编辑“问法文字/序号”会被静默丢掉。
        for key in ("stem", "stem_key", "prompt", "ordinal", "options", "answer",
                    "solution", "solutions", "type", "difficulty", "grade",
                    "taxonomy", "tags", "source", "images"):
            if key not in patch:
                continue
            if key == "source" and patch[key] is None:
                document.pop(key, None)
                continue
            document[key] = patch[key]
        if "solutions" in patch:
            if "solution" not in patch:
                # 以 solutions 为准：旧主解可能已被换掉，删掉让契约从主解派生。
                document.pop("solution", None)
        elif "solution" in patch:
            _patch_legacy_solution(document, patch, current)
        effective_extra: list[dict[str, Any]] | None = None
        if remount_sources:
            stem_row = conn.execute(
                "SELECT stem_id FROM questions WHERE id = ?", (question_id,)
            ).fetchone()
            current_sources = compat_doc.sources_of(conn, str(stem_row[0])) if stem_row else []
            if not current_sources and isinstance(current.get("source"), dict):
                current_sources = [dict(current["source"])]
            if sources is not None:
                base_source = (document.get("source") if "source" in patch
                               else (current_sources[0] if current_sources else None))
                source_list = list(extra_sources or [])
                if isinstance(base_source, dict) and base_source:
                    source_list = [base_source, *source_list]
            elif "source" in patch:
                new_source = patch.get("source")
                if isinstance(new_source, dict):
                    if source_match is not None:
                        match_slot = (str(source_match.get("paper_title") or ""),
                                      str(source_match.get("question_no") or ""))
                        replaced = False
                        source_list = []
                        for item in current_sources:
                            slot = (str(item.get("paper_title") or ""),
                                    str(item.get("question_no") or ""))
                            if not replaced and slot == match_slot:
                                source_list.append(new_source)
                                replaced = True
                            else:
                                source_list.append(item)
                        if not replaced:
                            new_slot = (str(new_source.get("paper_title") or ""),
                                        str(new_source.get("question_no") or ""))
                            kept = [item for item in current_sources
                                    if (str(item.get("paper_title") or ""),
                                        str(item.get("question_no") or "")) != new_slot]
                            source_list = [new_source, *kept]
                    else:
                        slot = (str(new_source.get("paper_title") or ""),
                                str(new_source.get("question_no") or ""))
                        kept = [item for item in current_sources
                                if (str(item.get("paper_title") or ""),
                                    str(item.get("question_no") or "")) != slot]
                        source_list = [new_source, *kept]
                else:
                    source_list = []
            else:
                source_list = current_sources
            if source_list:
                document["source"] = source_list[0]
                effective_extra = source_list[1:]
            else:
                document.pop("source", None)
                effective_extra = []
        if document.get("type") not in compat_doc.CHOICE_TYPES and "options" not in patch:
            # 改题型（选择题 → 解答/填空/证明）：旧文档根上的选项必须一并摘掉，
            # 否则 3.0 契约按「非选择题带 options」拒写；选项挂在题干侧，替换写会清空。
            document.pop("options", None)
        answer = document.get("answer")
        if isinstance(answer, dict) and answer.get("kind") == "choice" \
                and document.get("type") not in compat_doc.CHOICE_TYPES:
            letters = ",".join(item for item in (answer.get("choice_keys") or [])
                               if isinstance(item, str))
            body = letters or str(answer.get("final") or "")
            if body:
                document["answer"] = {"kind": "text", "content": body, "final": body[:2000]}
            else:
                document.pop("answer", None)
        document = _drop_empty_solution(
            dict(sdk_docs.intake_document(document, baseline=current)))
        sdk_questions.validate_question(document)

        clear = patch.get("clear_flags")
        clear = [clear] if isinstance(clear, str) else list(clear or [])
        unknown = [item for item in clear if item not in compat_ext.REVIEW_FLAGS]
        if unknown:
            raise sdk_questions.QuestionValidationError(
                [f"clear_flags: 未知审核标记 {', '.join(map(repr, unknown))}"]
            )
        extensions = dict(current.get("extensions") or {})
        entry_flags = extensions.get(compat_ext.EXT_MIGRATION_KEY)
        if isinstance(entry_flags, dict):
            remaining = [item for item in (entry_flags.get("flags") or [])
                         if item not in set(clear)]
            if remaining:
                extensions[compat_ext.EXT_MIGRATION_KEY] = {**entry_flags, "flags": remaining}
            else:
                extensions.pop(compat_ext.EXT_MIGRATION_KEY, None)
        patch_extensions = patch.get("extensions")
        if isinstance(patch_extensions, dict):
            for namespace, value in patch_extensions.items():
                if namespace in compat_ext.INTERNAL_NAMESPACES:
                    continue
                if isinstance(value, dict):
                    extensions[namespace] = value
        grade = _clean(document.pop("grade", None), 20)
        if grade:
            extensions[compat_ext.EXT_GRADE_KEY] = {"grade": grade}
        elif "grade" in patch:
            extensions.pop(compat_ext.EXT_GRADE_KEY, None)
        document["extensions"] = extensions
        document["meta"] = {
            **current["meta"],
            "updated_at": sdk_questions.now_iso(),
            "revision": int(current["meta"].get("revision") or 1) + 1,
        }

        question = _prepare(conn, document, subject_code=_subject_code_of(conn, question_id),
                            sources=effective_extra)
        try:
            writer.replace_question(
                conn, question_id, question,
                status=_status(current["meta"].get("status")),
                revision=int(document["meta"]["revision"]),
                author=_clean(current["meta"].get("author"), 80) or None,
                schema_version=_clean(document.get("schema_version"), 32) or None,
                replace_knowledge_points=replace_knowledge_points,
                replace_sources=remount_sources,
            )
        except EntryRejected as exc:
            raise sdk_questions.QuestionValidationError([str(exc)]) from exc
        if remount_sources:
            _clear_explicit_source_fields(conn, question_id, document)
        _store_snapshots(conn, question_id, document, extra_sources,
                         preserve_sources=not remount_sources)
        conn.commit()
        return _document(conn, question_id)


def _delete_in(conn: sqlite3.Connection, question_id: str) -> None:
    cursor = conn.execute(
        "UPDATE questions SET deleted_at = ?, updated_at = ? "
        "WHERE id = ? AND deleted_at IS NULL",
        (sdk_questions.now_iso(), sdk_questions.now_iso(), question_id),
    )
    if cursor.rowcount == 0:
        raise BankNotFound(f"题库中没有题目 {question_id}")


def delete_question(question_id: str) -> dict[str, Any]:
    """软删：留墓碑行（ID 不复用），读路径一律过滤 ``deleted_at``。"""
    with _session() as conn:
        _delete_in(conn, question_id)
        conn.commit()
    return {"id": question_id, "deleted": True}


def get_question(question_id: str) -> dict[str, Any]:
    if not isinstance(question_id, str) or not question_id.startswith("q_"):
        raise BankNotFound("题目 ID 非法")
    outer = compat_cache.file_signature(paths.engine_db_path())
    hit = compat_cache.get("document", (outer, question_id))
    if hit is not None:
        return copy.deepcopy(hit)
    with _session() as conn:
        sig = compat_cache.signature(conn)
        document = _document(conn, question_id)
        compat_cache.put("document", (sig, question_id), document)
        if sig != outer:
            compat_cache.put("document", (outer, question_id), document)
        return copy.deepcopy(document)


def get_many(ids: Iterable[str]) -> list[dict[str, Any]]:
    wanted = [item for item in ids if isinstance(item, str) and item.startswith("q_")][:MAX_BASKET]
    if not wanted:
        return []
    outer = compat_cache.file_signature(paths.engine_db_path())
    found: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for question_id in wanted:
        if question_id in found or question_id in missing:
            continue
        hit = compat_cache.get("document", (outer, question_id))
        if hit is not None:
            found[question_id] = hit
        else:
            missing.append(question_id)
    if missing:
        with _session() as conn:
            sig = compat_cache.signature(conn)
            if sig != outer:
                still: list[str] = []
                for question_id in missing:
                    hit = compat_cache.get("document", (sig, question_id))
                    if hit is not None:
                        found[question_id] = hit
                    else:
                        still.append(question_id)
                missing = still
            for part in dao_base.chunks(missing):
                clause = ",".join("?" for _ in part)
                rows = conn.execute(
                    "SELECT * FROM questions WHERE id IN (" + clause + ") AND deleted_at IS NULL",
                    part,
                ).fetchall()
                for document in compat_doc.assemble(conn, rows):
                    found[document["id"]] = document
                    compat_cache.put("document", (sig, document["id"]), document)
    return [copy.deepcopy(found[item]) for item in wanted if item in found]


_EXISTS_THRESHOLD = 4
_EXISTS_LOCK = threading.Lock()
_EXISTS_STATE: list = [None, 0]


def _active_question_ids(conn: sqlite3.Connection, sig: tuple) -> frozenset[str]:
    def build() -> frozenset[str]:
        return frozenset(str(row[0]) for row in conn.execute(
            "SELECT id FROM questions WHERE deleted_at IS NULL"))
    return compat_cache.cached("active_qids", (sig,), build)


def question_exists(question_id: str) -> bool:
    """轻量存在性校验：单次走主键点查，连续多次后升级为全库在册集合缓存。"""
    if not isinstance(question_id, str) or not question_id.startswith("q_"):
        return False
    outer = compat_cache.file_signature(paths.engine_db_path())
    known = compat_cache.get("active_qids", (outer,))
    if known is not None:
        return question_id in known
    memo = compat_cache.get("qexists", (outer, question_id))
    if memo is not None:
        return bool(memo)
    with _session() as conn:
        sig = compat_cache.signature(conn)
        known = compat_cache.get("active_qids", (sig,))
        if known is not None:
            return question_id in known
        with _EXISTS_LOCK:
            if _EXISTS_STATE[0] != sig:
                _EXISTS_STATE[:] = [sig, 0]
            _EXISTS_STATE[1] += 1
            misses = _EXISTS_STATE[1]
        if misses > _EXISTS_THRESHOLD:
            exists = question_id in _active_question_ids(conn, sig)
        else:
            exists = conn.execute(
                "SELECT 1 FROM questions WHERE id = ? AND deleted_at IS NULL LIMIT 1",
                (question_id,),
            ).fetchone() is not None
        compat_cache.put("qexists", (sig, question_id), exists)
        if sig != outer:
            compat_cache.put("qexists", (outer, question_id), exists)
        return exists


def question_sources(question_id: str) -> dict[str, Any]:
    """一题挂的全部来源事实：直接读 ``stem_exams`` 逐行（全部平等，没有主来源）。

    老库没有关系行时才回退旧扩展快照（并丢掉已移除的题源类型标签）。
    """
    with _session() as conn:
        row = conn.execute(
            "SELECT stem_id FROM questions WHERE id = ? AND deleted_at IS NULL",
            (question_id,),
        ).fetchone()
        if row is None:
            raise BankNotFound(f"题库中没有题目 {question_id}")
        items = compat_doc.sources_of(conn, str(row[0]))
        if not items:
            stored = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCES_NS)
            items = list(stored) if isinstance(stored, list) else []
            primary = compat_ext.namespace_value(conn, question_id, compat_ext.SOURCE_NS)
            if isinstance(primary, dict) and primary:
                slot = (str(primary.get("paper_title") or ""),
                        str(primary.get("question_no") or ""))
                known = {(str(item.get("paper_title") or ""),
                          str(item.get("question_no") or ""))
                         for item in items if isinstance(item, dict)}
                if slot not in known:
                    items.insert(0, primary)
    result: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not _clean(item.get("paper_title"), 160):
            continue
        entry = {
            "source_id": str(item.get("source_id") or f"src_{question_id}_{index}"),
            "paper_title": str(item.get("paper_title")),
            "question_no": str(item.get("question_no") or ""),
            "grade": str(item.get("grade") or ""),
        }
        for key, value in item.items():
            if key in ("source_id", "grade") or value in (None, ""):
                continue
            entry[key] = value
        result.append(entry)
    return {"question_id": question_id, "items": result}


def _replace_in(
    conn: sqlite3.Connection,
    question_id: str,
    document: dict[str, Any],
    *,
    sources: list[dict[str, Any]] | None = None,
    preserve_sources: bool = True,
    write_sources: bool = True,
) -> dict[str, Any]:
    current = _document(conn, question_id)
    document = dict(document)
    document.setdefault("meta", {})
    document["meta"] = {
        **current["meta"],
        "revision": int(current["meta"].get("revision") or 1) + 1,
        "updated_at": sdk_questions.now_iso(),
    }
    _drop_empty_solution(document)
    sdk_questions.validate_question(document)
    question = _prepare(conn, document, subject_code=_subject_code_of(conn, question_id),
                        sources=sources)
    try:
        writer.replace_question(
            conn, question_id, question,
            status=_status(current["meta"].get("status")),
            revision=int(document["meta"]["revision"]),
            author=_clean(current["meta"].get("author"), 80) or None,
            schema_version=_clean(document.get("schema_version"), 32) or None,
            manage_transaction=False,
            replace_sources=write_sources,
        )
    except EntryRejected as exc:
        raise sdk_questions.QuestionValidationError([str(exc)]) from exc
    _store_snapshots(conn, question_id, document, sources,
                     preserve_sources=preserve_sources)
    return _document(conn, question_id)


def replace_document(
    question_id: str, document: dict[str, Any], *,
    sources: list[dict[str, Any]] | None = None,
    preserve_sources: bool = True,
) -> dict[str, Any]:
    """内部整文档覆盖（查重合并用）：调用方负责已合并好内容与分类。"""
    with _session() as conn:
        replaced = _replace_in(
            conn, question_id, document,
            sources=sources, preserve_sources=preserve_sources,
        )
        conn.commit()
        return replaced
