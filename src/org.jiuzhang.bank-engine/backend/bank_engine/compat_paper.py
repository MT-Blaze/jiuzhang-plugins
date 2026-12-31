"""来源卷「同卷 / 不同卷」判定与查重组内按来源卷分组（纯函数，可单测）。

判定口径（用户确认）：
- 核心字段 6 项：学科 subject、年级 grade、年份 year、考试类型 exam_type、
  考试层级 exam_level、地区 region；
- 只比双方都非空的字段：空值不做否决；回退批次元数据后仍缺则不可比；
- 同文件 SHA-256 相同 / 同一录入批次号相同 → 直接判同一套卷；
- 否则必须学科、年级都非空且相同，至少 2 个核心字段可比，且不同的核心字段
  最多 1 个 → 同一套卷（0 项不同为确定同卷；1 项不同为疑似同卷，文案仍统一
  标「同一套卷」，另带 confidence=suspected）；其余一律「不同卷」。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from . import compat_batch

CORE_FIELDS = ("subject", "grade", "year", "exam_type", "exam_level", "region")
FIELD_LABELS = {
    "subject": "学科", "grade": "年级", "year": "年份", "exam_type": "考试类型",
    "exam_level": "考试层级", "region": "地区",
}
_SPACE_RE = re.compile(r"\s+")
SAME_LABEL = "同一套卷"
DIFF_LABEL = "不同卷"


def _text(value: Any) -> str:
    if value in (None, ""):
        return ""
    return _SPACE_RE.sub("", str(value)).casefold()


def _normalize(paper: Any) -> dict[str, str]:
    source = paper if isinstance(paper, dict) else {}
    values = {field: _text(source.get(field)) for field in CORE_FIELDS}
    values["file_sha256"] = str(source.get("file_sha256") or "").strip().lower()
    values["batch_id"] = str(source.get("batch_id") or "").strip()
    exam_id = source.get("exam_id")
    values["exam_id"] = "" if exam_id in (None, "") else str(exam_id)
    return values


def _note(reason: str, differing: list[str], missing: list[str]) -> str:
    if reason == "same_exam":
        return "同一来源卷"
    if reason == "same_file":
        return "同文件（SHA-256 相同）"
    if reason == "same_batch":
        return "同一录入批次"
    if reason == "all_same":
        base = "核心字段一致"
        return base + ("（仅部分字段可比）" if len(missing) >= 3 else "")
    if reason == "one_diff":
        labels = "、".join(FIELD_LABELS.get(item, item) for item in differing)
        return f"仅「{labels}」不同（疑似同卷）"
    if reason == "anchor_diff":
        return "学科或年级不同"
    if reason == "anchor_missing":
        return "学科或年级缺失，无法判定"
    if reason == "insufficient":
        return "可比核心字段不足 2 项"
    if reason == "too_many_diffs":
        labels = "、".join(FIELD_LABELS.get(item, item) for item in differing)
        return f"核心字段有 {len(differing)} 项不同：{labels}"
    return "无法判定"


def _result(verdict: str, confidence: str, reason: str, comparable: list[str],
            differing: list[str], missing: list[str]) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "label": SAME_LABEL if verdict == "same" else DIFF_LABEL,
        "confidence": confidence,
        "reason": reason,
        "comparable": comparable,
        "differing": differing,
        "missing": missing,
        "note": _note(reason, differing, missing),
    }


def compare_papers(left: Any, right: Any) -> dict[str, Any]:
    """对比两份来源卷元数据（纯函数）：返回 same / different 及依据。"""
    lhs = _normalize(left)
    rhs = _normalize(right)
    if lhs["exam_id"] and lhs["exam_id"] == rhs["exam_id"]:
        return _result("same", "exact", "same_exam", list(CORE_FIELDS), [], [])
    if lhs["file_sha256"] and lhs["file_sha256"] == rhs["file_sha256"]:
        return _result("same", "exact", "same_file", list(CORE_FIELDS), [], [])
    if lhs["batch_id"] and lhs["batch_id"] == rhs["batch_id"]:
        return _result("same", "exact", "same_batch", list(CORE_FIELDS), [], [])

    comparable = [field for field in CORE_FIELDS if lhs[field] and rhs[field]]
    missing = [field for field in CORE_FIELDS if field not in comparable]
    differing = [field for field in comparable if lhs[field] != rhs[field]]
    anchors_present = bool(lhs["subject"] and rhs["subject"]
                           and lhs["grade"] and rhs["grade"])
    if not anchors_present:
        return _result("different", "rejected", "anchor_missing", comparable,
                       differing, missing)
    if lhs["subject"] != rhs["subject"] or lhs["grade"] != rhs["grade"]:
        return _result("different", "rejected", "anchor_diff", comparable,
                       differing, missing)
    if len(comparable) < 2:
        return _result("different", "rejected", "insufficient", comparable,
                       differing, missing)
    if len(differing) > 1:
        return _result("different", "rejected", "too_many_diffs", comparable,
                       differing, missing)
    if len(differing) == 1:
        return _result("same", "suspected", "one_diff", comparable,
                       differing, missing)
    confidence = "definite" if len(comparable) >= 3 else "suspected"
    return _result("same", confidence, "all_same", comparable, differing, missing)


def _paper_meta(source: dict[str, Any]) -> dict[str, Any]:
    meta = dict(source.get("meta") or {})
    meta["batch_id"] = source.get("batch_id") or ""
    meta["exam_id"] = source.get("exam_id")
    return meta


def _paper_title(source: dict[str, Any]) -> str:
    return str(source.get("paper_title") or "").strip()


def _node_key(source: dict[str, Any], doc_id: str, index: int) -> str:
    exam_id = source.get("exam_id")
    if exam_id not in (None, ""):
        return "exam:" + str(exam_id)
    title = compat_batch.norm_title(_paper_title(source))
    if title:
        return "title:" + title
    return f"anon:{doc_id}:{index}"


def _confidence_of(cluster_nodes: list[dict[str, Any]]) -> tuple[str, str, str]:
    if len(cluster_nodes) == 1:
        return "exact", "single_source", "单一来源卷"
    first = _paper_meta(cluster_nodes[0]["source"])
    best_confidence = "exact"
    reason = ""
    notes: list[str] = []
    for node in cluster_nodes[1:]:
        result = compare_papers(first, _paper_meta(node["source"]))
        if result["confidence"] == "suspected":
            best_confidence = "suspected"
        elif best_confidence != "suspected" and result["confidence"] != "exact":
            best_confidence = "definite"
        if not reason:
            reason = result["reason"]
        notes.append(result["note"])
    unique_notes = list(dict.fromkeys(item for item in notes if item))
    note = unique_notes[0] if unique_notes else "多张来源卷核心字段一致"
    return best_confidence, reason, note


def _empty_meta() -> dict[str, Any]:
    return {field: "" for field in (
        "subject", "grade", "year", "exam_type", "exam_level", "region",
        "school", "org", "month", "semester", "mock_round", "file_name",
        "file_sha256")}


def build_paper_groups(doc_sources: Iterable[tuple[str, list[dict[str, Any]]]]
                       ) -> dict[str, Any]:
    """把一个重复题组按来源卷聚类：同卷（含元数据一致的不同卷行）归一组，不同卷分开。

    ``doc_sources`` 按文档顺序给出 ``(doc_id, [source_meta...])``；一题可挂多张卷，
    归入它来源最多的聚簇（并列取最先出现的聚簇），其余来源记在 ``doc_notes``。
    """
    docs: list[tuple[str, list[dict[str, Any]]]] = []
    for doc_id, sources in doc_sources:
        clean = [item for item in (sources or []) if isinstance(item, dict)]
        docs.append((str(doc_id), clean))

    # 1) 节点去重：同一 exam_id 是同一节点；无关系行的老文档按归一题名归并。
    nodes: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    doc_nodes: dict[str, list[str]] = {}
    for doc_id, sources in docs:
        keys: list[str] = []
        for index, source in enumerate(sources):
            key = _node_key(source, doc_id, index)
            if key not in nodes:
                nodes[key] = {"key": key, "source": source, "order": len(order)}
                order.append(key)
            if key not in keys:
                keys.append(key)
        doc_nodes[doc_id] = keys

    # 2) 并查集：两两比较，判同一套卷就归同一聚簇。
    parent = {key: key for key in order}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(left: str, right: str) -> None:
        root_l, root_r = find(left), find(right)
        if root_l != root_r:
            if nodes[root_l]["order"] <= nodes[root_r]["order"]:
                parent[root_r] = root_l
            else:
                parent[root_l] = root_r

    for i, left in enumerate(order):
        meta_left = _paper_meta(nodes[left]["source"])
        for right in order[i + 1:]:
            if compare_papers(meta_left, _paper_meta(nodes[right]["source"]))["verdict"] == "same":
                union(left, right)

    # 3) 聚簇按首次出现排序。
    cluster_nodes: dict[str, list[dict[str, Any]]] = {}
    for key in order:
        cluster_nodes.setdefault(find(key), []).append(nodes[key])
    clusters = sorted(cluster_nodes.values(), key=lambda items: items[0]["order"])
    node_cluster: dict[str, int] = {}
    for index, items in enumerate(clusters):
        for node in items:
            node_cluster[node["key"]] = index

    # 4) 每道题归入它来源最多的聚簇（并列取最先出现的）。
    assigned: dict[int, list[str]] = {index: [] for index in range(len(clusters))}
    doc_group: dict[str, int | None] = {}
    unsourced: list[str] = []
    for doc_id, _sources in docs:
        keys = doc_nodes.get(doc_id) or []
        if not keys:
            doc_group[doc_id] = None
            unsourced.append(doc_id)
            continue
        counts: dict[int, int] = {}
        for key in keys:
            index = node_cluster[key]
            counts[index] = counts.get(index, 0) + 1
        best = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
        doc_group[doc_id] = best
        assigned[best].append(doc_id)

    sourced_indices = [index for index, ids in assigned.items() if ids]
    reference_index = None
    for doc_id, _sources in docs:
        chosen = doc_group.get(doc_id)
        if chosen is not None and chosen in sourced_indices:
            reference_index = chosen
            break
    ordered_indices = ([reference_index] if reference_index is not None else [])
    ordered_indices += [index for index in sourced_indices if index != reference_index]

    reference_meta = None
    if reference_index is not None:
        reference_meta = _paper_meta(clusters[reference_index][0]["source"])

    groups: list[dict[str, Any]] = []
    output_key: dict[str, str] = {}
    for position, index in enumerate(ordered_indices):
        items = clusters[index]
        rep = items[0]["source"]
        titles = list(dict.fromkeys(
            _paper_title(node["source"]) for node in items if _paper_title(node["source"])))
        rep_meta = _paper_meta(rep)
        is_reference = index == reference_index
        differing: list[str] = []
        missing: list[str] = []
        comparable: list[str] = []
        if is_reference:
            confidence, reason, note = _confidence_of(items)
            verdict, label = "same", SAME_LABEL
            for node in items[1:]:
                compared = compare_papers(rep_meta, _paper_meta(node["source"]))
                for field in compared["differing"]:
                    if field not in differing:
                        differing.append(field)
                for field in compared["missing"]:
                    if field not in missing:
                        missing.append(field)
            comparable = [field for field in CORE_FIELDS if field not in missing]
        else:
            compared = compare_papers(reference_meta or {}, rep_meta)
            confidence = compared["confidence"]
            reason = compared["reason"] if compared["verdict"] == "different" else "separate_cluster"
            note = compared["note"] if compared["verdict"] == "different" else "与基准卷不同"
            differing = list(compared["differing"])
            missing = list(compared["missing"])
            comparable = list(compared["comparable"])
            verdict, label = "different", DIFF_LABEL
        fallback_fields = sorted({
            field for node in items
            for field in (node["source"].get("fallback_fields") or [])
        })
        key = f"paper-{position}"
        for doc_id in assigned[index]:
            output_key[doc_id] = key
        groups.append({
            "key": key,
            "title": titles[0] if titles else "未命名来源卷",
            "titles": titles,
            "meta": rep_meta,
            "meta_sources": dict(rep.get("meta_sources") or {}),
            "fallback_fields": fallback_fields,
            "label": label,
            "verdict": verdict,
            "confidence": confidence,
            "reason": reason,
            "note": note,
            "comparable": comparable,
            "differing": differing,
            "missing": missing,
            "is_reference": is_reference,
            "batch_ids": list(dict.fromkeys(
                str(node["source"].get("batch_id") or "") for node in items
                if str(node["source"].get("batch_id") or ""))),
            "exam_ids": list(dict.fromkeys(
                int(node["source"]["exam_id"]) for node in items
                if node["source"].get("exam_id") not in (None, ""))),
            "document_ids": list(assigned[index]),
            "count": len(assigned[index]),
            "source_count": len(items),
        })

    if unsourced:
        position = len(groups)
        key = f"paper-{position}"
        for doc_id in unsourced:
            output_key[doc_id] = key
        groups.append({
            "key": key,
            "title": "未标注来源",
            "titles": [],
            "meta": _empty_meta(),
            "meta_sources": {},
            "fallback_fields": [],
            "label": "未标注来源",
            "verdict": "unknown",
            "confidence": "",
            "reason": "unsourced",
            "note": "题目没有来源卷关系",
            "comparable": [],
            "differing": [],
            "missing": list(CORE_FIELDS),
            "is_reference": False,
            "batch_ids": [],
            "exam_ids": [],
            "document_ids": list(unsourced),
            "count": len(unsourced),
            "source_count": 0,
        })

    # 一题多源：记下它另挂的（不在归入聚簇里的）来源卷名。
    doc_notes: dict[str, dict[str, Any]] = {}
    for doc_id, _sources in docs:
        keys = doc_nodes.get(doc_id) or []
        chosen = doc_group.get(doc_id)
        if len(keys) <= 1 or chosen is None:
            continue
        others: list[str] = []
        for key in keys:
            if node_cluster[key] == chosen:
                continue
            title = _paper_title(nodes[key]["source"])
            if title and title not in others:
                others.append(title)
        if others:
            doc_notes[doc_id] = {"other_titles": others, "source_count": len(keys)}

    sourced_groups = len(sourced_indices)
    if sourced_groups == 0:
        classification = "unsourced"
    elif sourced_groups == 1 and not unsourced:
        classification = "same"
    else:
        classification = "mixed"
    return {
        "paper_groups": groups,
        "document_group": output_key,
        "doc_notes": doc_notes,
        "paper_count": len(groups),
        "sourced_paper_count": sourced_groups,
        "unsourced_document_ids": list(unsourced),
        "classification": classification,
        "mixed": classification == "mixed",
    }


__all__ = [
    "CORE_FIELDS", "DIFF_LABEL", "FIELD_LABELS", "SAME_LABEL",
    "build_paper_groups", "compare_papers",
]
