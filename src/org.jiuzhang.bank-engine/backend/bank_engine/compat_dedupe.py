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

from . import compat_doc, compat_ext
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
                ids = source.get("exam_point_ids")
                if ids is None:
                    ids = source.get("topic_ids")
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


def duplicate_groups() -> dict[str, Any]:
    with _session() as conn:
        rows = conn.execute(
            "SELECT * FROM questions WHERE deleted_at IS NULL ORDER BY id"
        ).fetchall()
        from .compat_doc import assemble

        documents = assemble(conn, rows)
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
    return {
        "scanned": len(documents),
        "group_count": len(grouped),
        "redundant": sum(len(items) - 1 for items in buckets.values() if len(items) >= 2),
        "truncated": max(0, len(grouped) - MAX_GROUPS),
        "groups": groups,
    }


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
    used = {normalize_text(item["content"]) for item in merged_solutions} - {""}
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

    def exam_point_ids_of(document: dict[str, Any]) -> list[str]:
        source = document.get("taxonomy") or {}
        ids = source.get("exam_point_ids")
        if ids is None:
            ids = source.get("topic_ids")
        return [item for item in (ids or []) if isinstance(item, str)]

    taxonomy = dict(documents[0].get("taxonomy") or {})
    taxonomy.pop("topic_ids", None)
    base_topics = set(exam_point_ids_of(documents[0]))
    topic_ids: list[str] = []
    for document in documents:
        for item in exam_point_ids_of(document):
            if item not in topic_ids:
                topic_ids.append(item)
    if topic_ids:
        taxonomy["exam_point_ids"] = topic_ids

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
            replaced = _replace_in(conn, primary, merged, sources=sources[1:],
                               preserve_sources=False)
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
        "moved": {"topics": sorted(set(topic_ids) - base_topics),
                  "sources": moved_sources,
                  "extensions": sorted(set(taken)),
                  "conflict_extensions": sorted(set(conflicts))},
        "solution_appended_from": appended,
        "questions_before": before,
        "questions_after": after,
        "primary": replaced,
    }
