"""v2 题库查重：全库分组与收敛合并（算法与底座中转站共用 SDK 的同一把尺子）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from jzo_plugin_sdk.dedupe import (
    append_solution,
    fingerprint,
    normalize_text,
    normalized_options,
    solution_label,
)
from jzo_plugin_sdk.errors import BankConflict, BankNotFound

from . import compat_batch, compat_cache, compat_doc, compat_exam_meta, compat_ext, compat_paper
from .compat_store import (
    _delete_in,
    _document,
    _replace_in,
    _session,
    connect,
    delete_question,
    get_question,
    replace_document,
)
from .dao_base import chunks, in_sql

MAX_GROUPS = 200
MAX_GROUP_SIZE = 20
MAX_COPIES = 20
EXT_IMAGES_KEY = compat_ext.EXT_IMAGES_KEY


class MergeRejected(BankConflict):
    pass


def _mark(document: dict[str, Any]) -> str:
    extensions = dict(document.get("extensions") or {})
    if document.get("images"):
        extensions[EXT_IMAGES_KEY] = {"images": document["images"]}
    return fingerprint(document.get("type"), document.get("stem"),
                       document.get("options"), extensions)


def _diff_fields(documents: list[dict[str, Any]]) -> list[str]:
    def values(key: str) -> set[str]:
        collected: set[str] = set()
        for item in documents:
            value = item.get(key)
            if key == "topic_ids":
                source = item.get("taxonomy") or {}
                ids = source.get("knowledge_point_ids")
                if ids is None:
                    ids = source.get("exam_point_ids") or source.get("topic_ids")
                value = ",".join(sorted(ids or []))
            elif key == "source":
                value = str((item.get("source") or {}).get("paper_title") or "")
            elif key == "extensions":
                value = ",".join(sorted(item.get("extensions") or {}))
            collected.add(normalize_text(value) if key == "solution" else str(value or ""))
        return collected

    fields: dict[str, set[str]] = {}
    labels = {"topic_ids": "topics", "source": "sources"}
    for key in ("answer", "solution", "difficulty", "grade", "topic_ids", "source", "extensions"):
        fields[key] = values(key)
    return sorted(labels.get(key, key) for key, seen in fields.items() if len(seen) > 1)


def _annotate_paper_groups(conn: sqlite3.Connection,
                           group: dict[str, Any]) -> None:
    """给一个重复组补上按来源卷分组的结果（只增字段，不改旧字段）。"""
    members = group["documents"]
    stem_ids = [str(item.get("stem_key") or "") for item in members]
    by_stem = compat_exam_meta.source_metas_for_stems(conn, stem_ids)
    store = compat_batch.load(conn)
    index = compat_exam_meta.dict_index(conn)
    doc_sources: list[tuple[str, list[dict[str, Any]]]] = []
    for member in members:
        stem = str(member.get("stem_key") or "")
        sources = list(by_stem.get(stem) or [])
        if not sources:
            primary = member.get("source")
            if isinstance(primary, dict) and primary.get("paper_title"):
                sources = [compat_exam_meta.contract_source_meta(primary, store, index)]
        doc_sources.append((str(member.get("id") or ""), sources))
    grouped = compat_paper.build_paper_groups(doc_sources)
    group["paper_groups"] = grouped["paper_groups"]
    group["document_paper"] = grouped["document_group"]
    group["doc_notes"] = grouped["doc_notes"]
    group["paper_classification"] = grouped["classification"]
    group["paper_count"] = grouped["sourced_paper_count"]


def duplicate_groups() -> dict[str, Any]:
    with _session() as conn:
        sig = compat_cache.signature(conn)
        pending_sig = compat_batch.signature(conn)
        key = (sig, pending_sig)
        cached = compat_cache.get("duplicate_groups", key)
        if cached is not None:
            return cached
        documents = compat_doc.snapshot_documents(conn)
    buckets: dict[str, list[dict[str, Any]]] = {}
    for document in documents:
        buckets.setdefault(_mark(document), []).append(document)
    grouped = sorted(
        (mark for mark, items in buckets.items() if len(items) >= 2),
        key=lambda mark: (-len(buckets[mark]), buckets[mark][0]["id"]),
    )
    picked = grouped[:MAX_GROUPS]
    groups = []
    for mark in picked:
        members = buckets[mark][:MAX_GROUP_SIZE]
        groups.append({
            "fingerprint": mark,
            "count": len(buckets[mark]),
            "type": members[0]["type"],
            "ids": [item["id"] for item in members],
            "differing_fields": _diff_fields(members),
            "documents": members,
        })
    if groups:
        with _session() as conn:
            for group in groups:
                _annotate_paper_groups(conn, group)
    result = {
        "scanned": len(documents),
        "group_count": len(grouped),
        "redundant": sum(len(items) - 1 for items in buckets.values() if len(items) >= 2),
        "truncated": max(0, len(grouped) - MAX_GROUPS),
        "same_paper_group_count": sum(
            1 for group in groups if group.get("paper_classification") == "same"),
        "mixed_paper_group_count": sum(
            1 for group in groups if group.get("paper_classification") == "mixed"),
        "groups": groups,
    }
    compat_cache.put("duplicate_groups", key, result, max_entries=1)
    return result


def _question_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.startswith("q_") or len(value) > 80:
        raise MergeRejected(f"{label} {value!r} 不是合法题目 ID")
    return value


def _document_sources(document: dict[str, Any]) -> list[dict[str, Any]]:
    """一道题挂的全部来源事实：直接读 stem_exams 逐行；老文档无关系行再回退 source 字段。"""
    stem_id = str(document.get("stem_key") or "")
    entries: list[dict[str, Any]] = []
    if stem_id:
        with _session() as conn:
            entries = compat_doc.sources_of(conn, stem_id)
    if not entries:
        primary = document.get("source")
        if isinstance(primary, dict) and primary.get("paper_title"):
            entries = [{**primary}]
    return [item for item in entries
            if isinstance(item, dict) and item.get("paper_title")]


def _merge_sources(groups: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for entries in groups:
        for item in entries:
            slot = (str(item.get("paper_title")), str(item.get("question_no") or ""))
            if slot in seen:
                continue
            seen.add(slot)
            merged.append(item)
    return merged


def _stem_exam_links(conn: sqlite3.Connection,
                     stem_ids: list[str]) -> dict[str, list[tuple[int, Any]]]:
    """逐题干读 stem_exams 原始关系行：(exam_id, question_no)。"""
    wanted = [str(item) for item in dict.fromkeys(stem_ids) if item]
    result: dict[str, list[tuple[int, Any]]] = {stem: [] for stem in wanted}
    for part in chunks(wanted, 200):
        clause, params = in_sql("stem_id", part)
        rows = conn.execute(
            "SELECT stem_id, exam_id, question_no FROM stem_exams WHERE " + clause
            + " ORDER BY stem_id, exam_id", params,
        ).fetchall()
        for row in rows:
            result.setdefault(str(row["stem_id"]), []).append(
                (int(row["exam_id"]), row["question_no"]))
    return result


def _write_merged_links(conn: sqlite3.Connection, primary_stem: str,
                        documents: list[dict[str, Any]],
                        source_groups: list[list[dict[str, Any]]],
                        links_by_stem: dict[str, list[tuple[int, Any]]]) -> None:
    """合并后把全部来源卷关系原样挂回保留项题干：按 exam_id 保留，不重造卷行。

    副本的 stem_exams 行逐条并入；同一张卷只留一行（保留项的题号优先）。
    只在老文档完全没有关系行时，才把契约来源快照补建成新卷。
    """
    links: dict[int, Any] = {}
    order: list[int] = []
    for document in documents:
        stem = str(document.get("stem_key") or "")
        for exam_id, question_no in links_by_stem.get(stem) or []:
            if exam_id not in links:
                links[exam_id] = question_no
                order.append(exam_id)
    legacy_needed = any(
        not (links_by_stem.get(str(document.get("stem_key") or "")) or [])
        for document in documents)
    if legacy_needed:
        from . import entry as entry_mod
        from .writer_exam import ensure_exam

        stem_row = conn.execute(
            "SELECT subject_id FROM stems WHERE id = ?", (primary_stem,)
        ).fetchone()
        subject_id = int(stem_row[0]) if stem_row is not None and stem_row[0] else 2
        grade_id = 12
        if order:
            exam_row = conn.execute(
                "SELECT grade_id FROM exams WHERE id = ?", (order[0],)
            ).fetchone()
            if exam_row is not None and exam_row[0] is not None:
                grade_id = int(exam_row[0])
        for document, entries in zip(documents, source_groups):
            stem = str(document.get("stem_key") or "")
            if links_by_stem.get(stem):
                continue
            for raw in entries:
                if not isinstance(raw, dict):
                    continue
                title = str(raw.get("paper_title") or "").strip()
                if not title:
                    continue
                existing = conn.execute(
                    "SELECT id FROM exams WHERE name = ? ORDER BY id LIMIT 1", (title,)
                ).fetchone()
                if existing is not None and int(existing[0]) in links:
                    continue
                exam_obj, exam_name = entry_mod._exam_from_source(
                    conn, {}, raw, subject_id=subject_id, grade_id=grade_id)
                if exam_obj is None:
                    continue
                exam_id = ensure_exam(conn, exam_obj, exam_name or title)
                if exam_id not in links:
                    links[exam_id] = raw.get("question_no")
                    order.append(exam_id)
    conn.execute("DELETE FROM stem_exams WHERE stem_id = ?", (primary_stem,))
    for exam_id in order:
        conn.execute(
            "INSERT OR REPLACE INTO stem_exams (stem_id, exam_id, question_no) "
            "VALUES (?, ?, ?)", (primary_stem, exam_id, links[exam_id]),
        )


def _merge_extensions(documents: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str], list[str]]:
    merged = dict(documents[0].get("extensions") or {})
    taken: list[str] = []
    conflicts: list[str] = []
    for document in documents[1:]:
        for key, value in (document.get("extensions") or {}).items():
            if key == EXT_IMAGES_KEY:
                continue
            if key not in merged:
                merged[key] = value
                taken.append(key)
            elif merged[key] != value:
                conflicts.append(key)
    images: list[dict[str, Any]] = list(documents[0].get("images") or [])
    seen = {str(item.get("uri") or "") for item in images}
    added = False
    for document in documents[1:]:
        for item in document.get("images") or []:
            if str(item.get("uri") or "") in seen:
                continue
            seen.add(str(item.get("uri") or ""))
            images.append(item)
            added = True
    if images and added:
        merged[EXT_IMAGES_KEY] = {"images": images}
        if EXT_IMAGES_KEY not in taken:
            taken.append(EXT_IMAGES_KEY)
    return merged, taken, conflicts


def _solution_entries(document: dict[str, Any]) -> list[dict[str, Any]]:
    """文档的全部解析条目：优先 solutions 数组，旧文档退化成单条 solution。"""
    raw = document.get("solutions")
    items: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            entry: dict[str, Any] = {"content": content}
            title = str(item.get("title") or "").strip()
            if title:
                entry["title"] = title
            items.append(entry)
        if items:
            primary = next(
                (index for index, item in enumerate(raw)
                 if isinstance(item, dict) and item.get("is_primary")), 0)
            if 0 < primary < len(items):
                items.insert(0, items.pop(primary))
            return items
    text = str(document.get("solution") or "").strip()
    return [{"content": text}] if text else []


def merge_questions(primary_id: Any, copy_ids: Any) -> dict[str, Any]:
    primary = _question_id(primary_id, "保留项")
    if not isinstance(copy_ids, (list, tuple)):
        raise MergeRejected("副本列表必须是题目 ID 数组")
    if not copy_ids:
        raise MergeRejected("副本列表为空：合并至少要有一条被吸收的题")
    copies: list[str] = []
    for item in copy_ids:
        value = _question_id(item, "副本")
        if value == primary:
            raise MergeRejected(f"保留项 {primary} 不能同时出现在副本列表里")
        if value in copies:
            raise MergeRejected(f"副本 {value} 重复出现")
        copies.append(value)
    if len(copies) > MAX_COPIES:
        raise MergeRejected(f"一次最多合并 {MAX_COPIES} 条副本")

    try:
        documents = [get_question(primary)] + [get_question(item) for item in copies]
    except BankNotFound as exc:
        raise BankNotFound(str(exc)) from exc

    base_mark = _mark(documents[0])
    mismatch = [item["id"] for item in documents[1:] if _mark(item) != base_mark]
    merged_ext, taken, conflicts = _merge_extensions(documents)
    source_groups = [_document_sources(item) for item in documents]
    sources = _merge_sources(source_groups)
    stems = [str(item.get("stem_key") or "") for item in documents]
    with _session() as conn:
        links_by_stem = _stem_exam_links(conn, stems)
    has_exact_links = any(links_by_stem.get(stem) for stem in stems)

    structured = any(
        isinstance(document.get("solutions"), list) and document.get("solutions")
        for document in documents
    )
    appended: list[str] = []
    solution = ""
    merged_solutions: list[dict[str, Any]] = []
    if structured:
        for index, item in enumerate(_solution_entries(documents[0])):
            merged_solutions.append({
                "title": item.get("title"),
                "content": item["content"],
                "is_primary": index == 0,
            })
    else:
        solution = str(documents[0].get("solution") or "")
    used = {normalize_text(item["content"]) for item in merged_solutions} - {""}
    if not structured and solution.strip():
        used.add(normalize_text(solution))
    for document in documents[1:]:
        if not structured:
            text = str(document.get("solution") or "")
            mark = normalize_text(text)
            if not mark or mark in used:
                continue
            used.add(mark)
            appended.append(document["id"])
            solution = append_solution(solution, text, len(appended))
            continue
        before = len(merged_solutions)
        for item in _solution_entries(document):
            mark = normalize_text(item["content"])
            if not mark or mark in used:
                continue
            used.add(mark)
            merged_solutions.append({
                "title": item.get("title") or solution_label(len(merged_solutions)),
                "content": item["content"],
                "is_primary": False,
            })
        if len(merged_solutions) > before:
            appended.append(document["id"])
    if structured and merged_solutions:
        solution = merged_solutions[0]["content"]

    def taxonomy_ids_of(document: dict[str, Any]) -> list[str]:
        source = document.get("taxonomy") or {}
        ids = source.get("knowledge_point_ids")
        if ids is None:
            ids = source.get("exam_point_ids") or source.get("topic_ids")
        return [item for item in (ids or []) if isinstance(item, str)]

    taxonomy = dict(documents[0].get("taxonomy") or {})
    for stale in ("topic_ids", "exam_point_ids", "exam_point_names",
                  "exam_direction_ids"):
        taxonomy.pop(stale, None)
    base_topics = set(taxonomy_ids_of(documents[0]))
    point_ids: list[str] = []
    names: dict[str, str] = {}
    for document in documents:
        source = document.get("taxonomy") or {}
        for item in taxonomy_ids_of(document):
            if item not in point_ids:
                point_ids.append(item)
        for code, name in (source.get("knowledge_names") or {}).items():
            names.setdefault(str(code), str(name))
    if point_ids:
        taxonomy["knowledge_point_ids"] = point_ids
    if names:
        taxonomy["knowledge_names"] = names

    merged = dict(documents[0])
    merged["extensions"] = merged_ext
    if structured and merged_solutions:
        merged["solutions"] = merged_solutions
        merged["solution"] = merged_solutions[0]["content"]
    elif solution:
        merged.pop("solutions", None)
        merged["solution"] = solution
    else:
        merged.pop("solution", None)
        merged.pop("solutions", None)
    if taxonomy:
        merged["taxonomy"] = taxonomy
    base_slots = {
        (str(item.get("paper_title")), str(item.get("question_no") or ""))
        for item in source_groups[0]
    }
    if sources:
        merged["source"] = sources[0]
    else:
        merged.pop("source", None)
    moved_sources = [
        f"{item.get('paper_title')}#{item.get('question_no') or ''}"
        for item in sources
        if (str(item.get("paper_title")), str(item.get("question_no") or "")) not in base_slots
    ]
    with _session() as conn:
        try:
            before = int(conn.execute(
                "SELECT COUNT(*) FROM questions WHERE deleted_at IS NULL"
            ).fetchone()[0])
            replaced = _replace_in(
                conn, primary, merged,
                sources=([] if has_exact_links else sources[1:]),
                preserve_sources=False,
                write_sources=not has_exact_links,
            )
            if has_exact_links:
                primary_row = conn.execute(
                    "SELECT stem_id FROM questions WHERE id = ?", (primary,)
                ).fetchone()
                primary_stem = str(primary_row[0]) if primary_row is not None else ""
                _write_merged_links(
                    conn, primary_stem, documents, source_groups, links_by_stem)
                replaced = _document(conn, primary)
            for item in copies:
                _delete_in(conn, item)
            after = int(conn.execute(
                "SELECT COUNT(*) FROM questions WHERE deleted_at IS NULL"
            ).fetchone()[0])
            leftover = conn.execute(
                "SELECT COUNT(*) FROM questions WHERE id IN (" + ",".join("?" for _ in copies)
                + ") AND deleted_at IS NULL", copies,
            ).fetchone()[0]
            foreign = conn.execute("PRAGMA foreign_key_check").fetchall()
            if leftover or foreign or after != before - len(copies):
                conn.rollback()
                raise MergeRejected("合并核对未通过：副本未摘净或题数不符")
            conn.commit()
        except MergeRejected:
            raise
        except sqlite3.Error as exc:
            conn.rollback()
            raise MergeRejected(f"合并中途失败，已回滚：{exc}") from exc
    return {
        "primary_id": primary,
        "merged": copies,
        "same_fingerprint": not mismatch,
        "fingerprint_mismatch": mismatch,
        "moved": {"topics": sorted(set(point_ids) - base_topics),
                  "sources": moved_sources,
                  "extensions": sorted(set(taken)),
                  "conflict_extensions": sorted(set(conflicts))},
        "solution_appended_from": appended,
        "questions_before": before,
        "questions_after": after,
        "primary": replaced,
    }
