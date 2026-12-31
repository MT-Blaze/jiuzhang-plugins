"""组卷记录与选题配额的只读映射（paper-gen TOML ↔ MCP 工具）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
``plan_paper`` 的双部图配额匹配沿用参考项目 ``mathbank/mcp_papers.py`` 的
最大基数匹配思路；试卷历史改读九章 ``org.jiuzhang.paper-gen`` 的
``paper_gen_record_<id>.toml``，九章没有变式组字段与助手暂存试卷入口。
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 便携运行
    import tomli as tomllib  # type: ignore

from . import paths
from .reader import BankReader, ReadError, brief_question

RECORD_RE = re.compile(r"^pr_[0-9a-f]{12}$")
MAX_PAPER_SIZE = 100


def paper_records(storage_dir: Path | str | None = None) -> list[dict[str, Any]]:
    folder = Path(storage_dir) if storage_dir is not None else paths.workspace_storage_dir()
    if not folder.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(folder.glob("paper_gen_record_*.toml")):
        try:
            if path.is_symlink() or path.stat().st_size > 12 * 1024 * 1024:
                continue
            record = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, tomllib.TOMLDecodeError):
            continue
        if not isinstance(record, dict) or not RECORD_RE.fullmatch(str(record.get("id") or "")):
            continue
        rows.append(record)
    rows.sort(key=lambda row: (str(row.get("updated_at") or ""), str(row.get("id") or "")), reverse=True)
    return rows


def _date_ok(value: str | None, name: str) -> date | None:
    if value is None:
        return None
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ReadError(f"{name}须为 YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ReadError(f"{name}须为 YYYY-MM-DD")
    return parsed


def search_papers(*, query: str = "", paper_type: str | None = None, since: str | None = None,
                  until: str | None = None, page: int = 1, page_size: int = 10,
                  storage_dir: Path | str | None = None) -> dict[str, Any]:
    if not 1 <= page <= 10_000_000:
        raise ReadError("页码必须在 1 至 10000000 之间")
    if not 1 <= page_size <= 20:
        raise ReadError("每页条数必须在 1 至 20 之间")
    first, last = _date_ok(since, "保存起始日期"), _date_ok(until, "保存结束日期")
    if first and last and first > last:
        raise ReadError("保存起始日期不能晚于结束日期")
    needle = str(query or "").strip().casefold()
    rows = []
    for record in paper_records(storage_dir):
        title = str(record.get("title") or "")
        subtitle = str(record.get("subtitle") or "")
        if needle and needle not in (title + "\n" + subtitle).casefold():
            continue
        if paper_type and str(record.get("paper_type") or "") != paper_type:
            continue
        day = str(record.get("created_at") or "")[:10]
        if first and day < first.isoformat():
            continue
        if last and day > last.isoformat():
            continue
        rows.append({
            "paper_id": str(record["id"]), "id": str(record["id"]),
            "title": title, "subtitle": subtitle,
            "paper_type": str(record.get("paper_type") or ""),
            "created_at_utc": str(record.get("created_at") or ""),
            "updated_at": str(record.get("updated_at") or ""),
            "total_score": int(record.get("total_score") or 0),
            "question_count": int(record.get("question_count") or 0),
        })
    total = len(rows)
    pages = max(1, (total + page_size - 1) // page_size)
    start = (page - 1) * page_size
    return {"items": rows[start:start + page_size], "total": total, "page": page,
            "page_size": page_size, "total_pages": pages,
            "next_page": page + 1 if page < pages else None,
            "source": "org.jiuzhang.paper-gen 试卷记录"}


def find_paper(paper_id: str, storage_dir: Path | str | None = None) -> dict[str, Any]:
    if not isinstance(paper_id, str) or not RECORD_RE.fullmatch(paper_id):
        raise ReadError("试卷记录 ID 形如 pr_ + 12 位十六进制，请先用 search_papers 查询")
    for record in paper_records(storage_dir):
        if record.get("id") == paper_id:
            return record
    raise ReadError("找不到这份已保存试卷，请重新查找。")


def get_paper(reader: BankReader, *, paper_id: str, page: int = 1, page_size: int = 20,
              storage_dir: Path | str | None = None) -> dict[str, Any]:
    record = find_paper(paper_id, storage_dir)
    entries = record.get("questions") or []
    if not isinstance(entries, list):
        entries = []
    items_meta = []
    for index, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            continue
        items_meta.append({
            "paper_number": index,
            "id": str(entry.get("question_id") or ""),
            "score": int(entry.get("score") or 0),
            "has_content_override": bool(entry.get("content_override")),
        })
    start = (page - 1) * page_size
    page_rows = items_meta[start:start + page_size]
    ids = [row["id"] for row in page_rows if row["id"]]
    docs = {item["id"]: item for item in reader.items_by_ids(ids, profile="candidate")} if ids else {}
    items = []
    for row in page_rows:
        doc = docs.get(row["id"])
        if doc is None:
            items.append({**row, "missing": True})
            continue
        items.append({**row, **brief_question(doc),
                      "knowledge_points": doc.get("knowledge_points", [])})
    total = len(items_meta)
    pages = max(1, (total + page_size - 1) // page_size)
    types = Counter(row.get("question_type") or "unknown" for row in docs.values())
    return {
        "paper_id": str(record["id"]), "id": str(record["id"]),
        "title": str(record.get("title") or ""), "subtitle": str(record.get("subtitle") or ""),
        "paper_type": str(record.get("paper_type") or ""),
        "total_score": int(record.get("total_score") or 0),
        "created_at_utc": str(record.get("created_at") or ""),
        "updated_at": str(record.get("updated_at") or ""),
        "has_content_overrides": any(row["has_content_override"] for row in items_meta),
        "type_counts": dict(types), "items": items,
        "total": total, "page": page, "page_size": page_size, "total_pages": pages,
        "next_page": page + 1 if page < pages else None,
        "note": "题号为卷内顺序；has_content_override 为真时，卷内另有改写，请到九章组卷页核对。",
    }


def selection_hash(items: list[dict[str, Any]], scores: list[int]) -> str:
    payload = [[item["id"], item.get("revision_sha256") or item.get("paper_revision_sha256"), score]
               for item, score in zip(items, scores)]
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _match(pools: list[list[str]], quotas: list[int]) -> list[list[str]]:
    slots = [group for group, count in enumerate(quotas) for _ in range(count)]
    owners: dict[str, int] = {}
    chosen: dict[int, str] = {}

    def assign(slot: int, seen: set[str]) -> bool:
        for key in pools[slots[slot]]:
            if key in seen:
                continue
            seen.add(key)
            if key not in owners or assign(owners[key], seen):
                owners[key] = slot
                chosen[slot] = key
                return True
        return False

    for slot in sorted(range(len(slots)), key=lambda s: len(pools[slots[s]])):
        assign(slot, set())
    groups: list[list[str]] = [[] for _ in quotas]
    for slot in sorted(chosen):
        groups[slots[slot]].append(chosen[slot])
    return groups


def plan_paper(reader: BankReader, *, groups: list[dict[str, Any]], paper_scope: dict[str, Any],
               avoid_related: bool = True, seed: str | None = None) -> dict[str, Any]:
    target = sum(int(group.get("count") or 0) for group in groups)
    if target > MAX_PAPER_SIZE:
        raise ReadError(f"各组共计最多 {MAX_PAPER_SIZE} 道题。")
    if not 1 <= len(groups) <= 20:
        raise ReadError("请给出一到二十组配额")
    if seed is None:
        seed = str(random.SystemRandom().getrandbits(64))
    if not isinstance(seed, str) or not 1 <= len(seed) <= 128:
        raise ReadError("随机种子须为 1 至 128 个字符")
    rng = random.Random(seed)
    scope = {key: value for key, value in paper_scope.items() if value is not None}
    summaries, pools, cache = [], [], {}
    for number, group in enumerate(groups, 1):
        criteria = {key: value for key, value in group.items()
                    if key not in ("label", "count", "score") and value is not None}
        criteria.update(scope)
        key = json.dumps(criteria, ensure_ascii=False, sort_keys=True)
        if key not in cache:
            cache[key] = reader.candidate_ids(limit=target, seed=str(rng.getrandbits(64)), **criteria)
        pairs, count = cache[key]
        pools.append(pairs)
        summaries.append({
            "group": number, "label": str(group.get("label") or ""),
            "requested": int(group.get("count") or 0),
            "score": int(group.get("score") or 0),
            "candidate_count": count,
            "distinct_count": len(pairs),
        })
    matched = _match(pools, [int(group.get("count") or 0) for group in groups])
    ids: list[str] = []
    scores: list[int] = []
    for summary, picks in zip(summaries, matched):
        ids.extend(picks)
        scores.extend([summary["score"]] * len(picks))
        summary.update(ids=picks, selected=len(picks),
                       shortfall=summary["requested"] - len(picks))
    items = reader.items_by_ids(ids, profile="candidate") if ids else []
    by_id = {item["id"]: item for item in items}
    ordered_items = [by_id[qid] for qid in ids if qid in by_id]
    result: dict[str, Any] = {
        "groups": summaries, "items": [brief_question(item) for item in ordered_items],
        "requested": target, "selected": len(ids), "total_score": sum(scores),
        "complete": target == len(ids), "seed": seed, "avoid_related": bool(avoid_related),
        "associations_available": False,
        "note": "九章题库没有变式组字段：avoid_related 不会排除相似题，请自行核对同题。",
    }
    if result["complete"]:
        result["selection"] = {"ids": ids, "scores": scores,
                               "selection_sha256": selection_hash(ordered_items, scores)}
    else:
        result["note"] += " 题量不足或组间候选重叠，请报告各组缺口，不要自动放宽条件。"
    return result


__all__ = ["find_paper", "get_paper", "paper_records", "plan_paper", "search_papers",
           "selection_hash"]
