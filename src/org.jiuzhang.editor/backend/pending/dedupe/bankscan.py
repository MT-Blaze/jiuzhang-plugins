'主库查重的**分批读**与**增量指纹**：一页一行不攒全文，批间只留候选摘要与游标。'
from __future__ import annotations
import os
import sqlite3
import threading
from collections import OrderedDict
from typing import Any, Callable
from jzo_plugin_sdk import BackendUnavailable
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk import capabilities as services
from jzo_plugin_sdk import dedupe as bank_dedupe
from jzo_plugin_sdk.errors import BankNotFound
from ..db import is_sqlite_corruption
from . import bankfile
from .compare import (
    LEVEL_LABELS_TEXT,
    MAX_COMPARE,
    _bank_entry,
    _better,
    _candidate_entry,
    _pair_confidence,
    answers_agree,
    peer_pool_candidates,
)
from .fingerprintcache import keys_for_row, reset_fingerprints, row_stamp  # noqa: F401
from .groups import _group_from_entries, _pool_entry, group_duplicates
DEFAULT_BATCH_SIZE = 500
MAX_BATCH_SIZE = 5000
BATCH_SIZE_ENV = "JZO_DEDUPE_BATCH"
MAX_PAGES = 200000
MAX_CANDIDATES = 200
PEER_SCAN_LIMIT = 2000
_MISSING_METHOD_MARK = "没有实现"
_PAGE_IMAGES_KEY = "bank_page_images"
_PAGE_CACHE_LOCK = threading.Lock()
_PAGE_CACHE: "OrderedDict[tuple, tuple[tuple, list[dict[str, Any]], int]]" = OrderedDict()
_PAGE_CACHE_MAX = 512


def _bank_db_stamp(provider_id: str) -> tuple:
    """题库库文件（含非空 WAL）指纹：任何写入提交都让它变化，页缓存自然失效。"""
    path = bankfile.bank_db_path(provider_id)
    if path is None:
        return ("", None)
    parts: list[Any] = [str(path)]
    try:
        stat = path.stat()
        parts.extend((stat.st_mtime_ns, stat.st_size))
    except OSError:
        parts.extend((None, None))
    try:
        stat = os.stat(str(path) + "-wal")
        if stat.st_size > 0:
            parts.extend((stat.st_mtime_ns, stat.st_size))
    except OSError:
        pass
    return tuple(parts)


def reset_page_cache() -> None:
    '清空主库分页缓存（测试 / 换库用）。'
    with _PAGE_CACHE_LOCK:
        _PAGE_CACHE.clear()
def scan_batch_size(value: Any = None) -> int:
    """本次扫描的批大小：显式值 > 环境变量 > 默认 500，一律夹进 [1, MAX_BATCH_SIZE]。"""
    for candidate in (value, os.environ.get(BATCH_SIZE_ENV)):
        try:
            number = int(candidate)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return min(number, MAX_BATCH_SIZE)
    return DEFAULT_BATCH_SIZE
def _page_count(total: int, size: int) -> int:
    if total <= 0 or size <= 0:
        return 0
    return (total + size - 1) // size
def bank_row_page(provider_id: str, page: Any = 1, batch_size: Any = None,
                  ) -> tuple[list[dict[str, Any]], int]:
    '主库第 page 页（1 起）的轻行 ＋ 主库总行数；一次只把这一页带进内存。'
    text_page = max(1, _int_or(page, 1))
    size = scan_batch_size(batch_size)
    active = services.active("bank.provider")
    if provider_id and active and str(provider_id) != active:
        raise BankNotFound(f"题库 {provider_id} 不是当前活跃题库")
    bankfile.check_bank_database(provider_id)
    stamp = _bank_db_stamp(provider_id)
    cache_key = (str(provider_id or ""), text_page, size)
    with _PAGE_CACHE_LOCK:
        hit = _PAGE_CACHE.get(cache_key)
        if hit is not None and hit[0] == stamp:
            _PAGE_CACHE.move_to_end(cache_key)
            return [dict(item) for item in hit[1]], hit[2]
    try:
        result = backend_client.call("bank.provider", "list_questions",
                                     page=text_page, page_size=size)
    except bankfile.BankDatabaseCorrupt:
        raise
    except BackendUnavailable as error:
        if _MISSING_METHOD_MARK not in str(error):
            raise
        return _snapshot_page(provider_id, text_page, size)
    except sqlite3.DatabaseError as error:
        if not is_sqlite_corruption(error):
            raise
        raise bankfile.from_sqlite_error(provider_id, error) from error
    rows, total = _split_page(result)
    built = [_page_row(item) for item in rows]
    with _PAGE_CACHE_LOCK:
        _PAGE_CACHE[cache_key] = (stamp, built, int(total or 0))
        _PAGE_CACHE.move_to_end(cache_key)
        while len(_PAGE_CACHE) > _PAGE_CACHE_MAX:
            _PAGE_CACHE.popitem(last=False)
    return [dict(item) for item in built], int(total or 0)
def _split_page(result: Any) -> tuple[list[Any], int]:
    """能力层回 (rows, total)；老口子只回列表时总数按这一页的行数算。"""
    if isinstance(result, tuple) and len(result) == 2:
        rows, total = result
        return list(rows or []), _int_or(total, len(rows or []))
    if isinstance(result, list):
        return result, len(result)
    return [], 0
def _snapshot_page(provider_id: str, page: int, size: int) -> tuple[list[dict[str, Any]], int]:
    """退化路径：整份快照切片。只在主库插件没有 list_questions 时被调到。"""
    try:
        snapshot = backend_client.call("bank.provider", "bank_rows_snapshot")
    except bankfile.BankDatabaseCorrupt:
        raise
    except sqlite3.DatabaseError as error:
        if not is_sqlite_corruption(error):
            raise
        raise bankfile.from_sqlite_error(provider_id, error) from error
    rows = [dict(row) for row in (snapshot or [])]
    start = (page - 1) * size
    return rows[start:start + size], len(rows)
def _page_row(document: Any) -> dict[str, Any]:
    '装配后的题目文档 → 查重轻行（与 bank_rows_snapshot 的行同形）。'
    doc = document if isinstance(document, dict) else {}
    images = doc.get("images")
    extensions: Any = {}
    if isinstance(images, list) and images:
        extensions = {_PAGE_IMAGES_KEY: {"images": images}}
    return {
        "id": str(doc.get("id") or ""),
        "type": str(doc.get("type") or ""),
        "stem": str(doc.get("stem") or ""),
        "options": doc.get("options") or [],
        "extensions": extensions,
        "answer": _answer_text(doc.get("answer"), doc.get("type")),
        "solution": str(doc.get("solution") or ""),
        "difficulty": str(doc.get("difficulty") or ""),
        "stamp": row_stamp(doc),
    }
def _answer_text(answer: Any, question_type: Any) -> str:
    """契约答案对象 → 库内答案文本（与主库快照同一口径：选择题按标号逗号分隔）。"""
    if isinstance(answer, dict):
        if str(answer.get("kind") or "") == "choice":
            keys = [str(item) for item in (answer.get("choice_keys") or [])]
            return ",".join(keys)
        return str(answer.get("content") or answer.get("final") or "")
    return str(answer or "")
def _int_or(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback
def scan_batch(pool_rows: list[Any], provider_id: str, *,
               batch_size: Any = None,
               resume: dict[str, Any] | None = None,
               on_progress: Callable[[dict[str, Any]], None] | None = None,
               tier: Any = None,
               peer_rows: list[Any] | None = None) -> dict[str, Any]:
    '池内行 × 主库逐页扫描：出候选摘要 ＋ 账目，主库原文不跨页留存。'
    provider = str(provider_id or "")
    size = scan_batch_size(batch_size)
    level = str(tier or bank_dedupe.DEFAULT_TIER)
    pool = [_pool_entry(row) for row in pool_rows]
    exact = _group_from_entries(pool, [])
    pool_keys = {entry["text_key"] for entry in pool}
    candidates_in = pool
    batch_groups = list(exact["groups"])
    batch_drops = set(exact["drop_ids"])
    covered = set(batch_drops) | {str(group["keep"]) for group in batch_groups}
    main_hits: dict[str, set[str]] = {}
    peer_best: dict[str, dict[str, Any]] = {}
    bank_best: dict[str, dict[str, Any]] = {}
    compared = 0          # 与主库逐字比的次数：跨页累计，受 MAX_COMPARE 约束
    peer_compared = 0      # 批内成对的次数：每轮重算，不进游标（续扫重跑是幂等的）
    truncated = False
    stats = {"text_reused": 0, "text_recomputed": 0,
             "fp_reused": 0, "fp_recomputed": 0}
    done = 0
    page = 1
    skip_until = ""
    resumed_from: dict[str, Any] | None = None
    if isinstance(resume, dict):
        start_page = _int_or(resume.get("page"), 0)
        if start_page > 0:
            page = start_page
            skip_until = str(resume.get("id") or "")
            done = max(0, _int_or(resume.get("done"), 0))
            compared = max(0, _int_or(resume.get("compared"), 0))
            truncated = bool(resume.get("truncated"))
            for item in resume.get("candidates") or []:
                _seed_candidate(item, main_hits, peer_best, bank_best)
            resumed_from = {"page": page, "id": skip_until, "done": done}
    certain_now = _certain_ids(batch_groups, batch_drops, main_hits)
    for entry in candidates_in:
        if entry["id"] in certain_now or not entry["surface"]:
            continue
        best = peer_best.get(entry["id"])
        for peer in candidates_in:
            if peer is entry or peer["id"] in certain_now:
                continue
            if peer_compared >= MAX_COMPARE:
                truncated = True
                break
            peer_compared += 1
            if peer["type"] != entry["type"]:
                continue
            verdict = _pair_confidence(entry, peer)
            if not _better(verdict, best, level):
                continue
            best = {**verdict, "item_id": entry["id"], "reason": "batch",
                    "keep_id": peer["id"], "existing_id": "", "fingerprint": ""}
        if best is not None:
            peer_best[entry["id"]] = best
        if peer_compared >= MAX_COMPARE:
            truncated = True
            break
    existing: dict[str, dict[str, Any]] = {
        item_id: {"level": "certain"} for item_id in covered}
    existing.update(peer_best)
    peer_result = peer_pool_candidates(
        existing, candidates_in,
        {entry["id"]: entry["fingerprint"] for entry in pool},
        list(peer_rows or []), limit=level)
    pool_best = dict(peer_result["candidates"])
    total = 0
    batch_index = page - 1
    last_id = ""
    while page <= MAX_PAGES:
        rows, total = bank_row_page(provider, page, size)
        batch_index += 1
        if not rows:
            batch_index -= 1
            break
        certain_now = _certain_ids(batch_groups, batch_drops, main_hits)
        pending = [entry for entry in candidates_in
                   if entry["id"] not in certain_now and entry["surface"]]
        processed = 0
        page_last_id = ""
        for row in rows:
            row_id = str(row.get("id") or "")
            if skip_until:
                if row_id <= skip_until:
                    page_last_id = row_id
                    continue
                skip_until = ""
            processed += 1
            page_last_id = row_id
            _text_key_of, fingerprint = keys_for_row(provider, row, pool_keys, stats)
            if fingerprint:
                main_hits.setdefault(fingerprint, set()).add(row_id)
            if not pending or compared >= MAX_COMPARE:
                continue
            row_type = str(row.get("type") or "")
            if not any(entry["type"] == row_type for entry in pending):
                continue
            bank_row = _bank_entry(row)
            for entry in pending:
                if entry["type"] != row_type:
                    continue
                if compared >= MAX_COMPARE:
                    truncated = True
                    break
                compared += 1
                verdict = _pair_confidence(
                    entry, bank_row,
                    answer_state=answers_agree(bank_row["answer"], entry["answer"]))
                if not _better(verdict, bank_best.get(entry["id"]), level):
                    continue
                bank_best[entry["id"]] = {**verdict, "item_id": entry["id"],
                                          "reason": "bank", "keep_id": "",
                                          "existing_id": row_id, "fingerprint": ""}
        done += processed
        last_id = page_last_id or last_id
        snapshot = _snapshot(pool, batch_groups, batch_drops, covered, main_hits,
                             peer_best, bank_best, level, done=done, total=total,
                             page=page, batch_index=batch_index, size=size,
                             cursor={"page": page, "id": last_id},
                             compared=compared, truncated=truncated,
                             stats=stats, resumed_from=resumed_from,
                             pool_best=pool_best, peer_result=peer_result)
        if on_progress is not None:
            on_progress(snapshot)
        if total and done >= total:
            break
        page += 1
    return _snapshot(pool, batch_groups, batch_drops, covered, main_hits,
                     peer_best, bank_best, level, done=done, total=total, page=page,
                     batch_index=batch_index, size=size,
                     cursor={"page": page, "id": last_id},
                     compared=compared, truncated=truncated, stats=stats,
                     resumed_from=resumed_from, pool_best=pool_best,
                     peer_result=peer_result)
def _seed_candidate(item: Any, main_hits: dict[str, set[str]],
                    peer_best: dict[str, dict[str, Any]],
                    bank_best: dict[str, dict[str, Any]]) -> None:
    """续扫：把上一轮已落盘的候选取回累加器（确定档补回主库命中，其余按来源归位）。"""
    if not isinstance(item, dict):
        return
    item_id = str(item.get("item_id") or "")
    if not item_id:
        return
    if str(item.get("level") or "") == "certain":
        fingerprint = str(item.get("fingerprint") or "")
        existing_id = str(item.get("existing_id") or "")
        if fingerprint and existing_id:
            main_hits.setdefault(fingerprint, set()).add(existing_id)
        return
    if str(item.get("reason") or "") == "bank":
        bank_best[item_id] = dict(item)
    else:
        peer_best[item_id] = dict(item)
def _certain_ids(batch_groups: list[dict[str, Any]], batch_drops: set[str],
                 main_hits: dict[str, set[str]]) -> set[str]:
    """当前已知「确定重复」的池内题号：批内组落选者 ＋ 已确认主库也有同题的保留者。"""
    certain = set(batch_drops)
    for group in batch_groups:
        if str(group.get("fingerprint") or "") in main_hits:
            certain.add(str(group["keep"]))
    return certain
def _first_hit(main_hits: dict[str, set[str]], fingerprint: Any) -> str:
    """同一指纹命中多道主库题时取题号最小的那道（与原实现 sorted(ids)[0] 同口径）。"""
    ids = main_hits.get(str(fingerprint or ""))
    return min(ids) if ids else ""
def _snapshot(pool: list[dict[str, Any]], batch_groups: list[dict[str, Any]],
              batch_drops: set[str], covered: set[str],
              main_hits: dict[str, set[str]],
              peer_best: dict[str, dict[str, Any]],
              bank_best: dict[str, dict[str, Any]],
              level: str, *, done: int, total: int, page: int, batch_index: int,
              size: int, cursor: dict[str, Any], compared: int, truncated: bool,
              stats: dict[str, int],
              resumed_from: dict[str, Any] | None,
              pool_best: dict[str, dict[str, Any]] | None = None,
              peer_result: dict[str, Any] | None = None) -> dict[str, Any]:
    '把累加器拍成本轮摘要：候选（含确定档）＋账目＋进度游标。'
    certain: dict[str, dict[str, Any]] = {}
    for group in batch_groups:
        fingerprint = str(group.get("fingerprint") or "")
        hit = _first_hit(main_hits, fingerprint)
        existing = hit if str(group.get("reason") or "") == "batch" else ""
        reason = "bank" if existing else "batch"
        members = ([group["keep"], *group["drop"]]
                   if (existing and group.get("keep")) else list(group["drop"]))
        for item_id in members:
            certain[str(item_id)] = {
                "item_id": str(item_id), "reason": reason,
                "keep_id": str(group.get("keep") or "") if reason == "batch" else "",
                "existing_id": existing, "level": "certain",
                "label": LEVEL_LABELS_TEXT["certain"], "percent": 100,
                "fingerprint": fingerprint, "similarity": 1.0, "signals": [],
            }
    bank_groups: list[dict[str, Any]] = []
    for entry in pool:
        if entry["id"] in covered:
            continue
        hit = _first_hit(main_hits, entry["fingerprint"])
        if not hit:
            continue
        bank_groups.append({"reason": "bank", "keep": "", "drop": [entry["id"]],
                            "fingerprint": entry["fingerprint"], "existing_id": hit})
    bank_groups.sort(key=lambda group: group["drop"][0])
    for group in bank_groups:
        item_id = str(group["drop"][0])
        certain[item_id] = {
            "item_id": item_id, "reason": "bank", "keep_id": "",
            "existing_id": str(group.get("existing_id") or ""),
            "level": "certain", "label": LEVEL_LABELS_TEXT["certain"],
            "percent": 100, "fingerprint": str(group.get("fingerprint") or ""),
            "similarity": 1.0, "signals": [],
        }
    pooled = dict(certain)
    for item_id in set(peer_best) | set(bank_best):
        if item_id in pooled:
            continue
        candidate: dict[str, Any] | None = None
        peer = peer_best.get(item_id)
        if peer is not None and str(peer.get("keep_id") or "") not in certain:
            candidate = peer
        bank = bank_best.get(item_id)
        if bank is not None and (candidate is None
                                 or bank_dedupe.level_rank(bank["level"])
                                 < bank_dedupe.level_rank(candidate["level"])):
            candidate = bank
        if candidate is not None:
            pooled[item_id] = candidate
    for item_id, candidate in (pool_best or {}).items():
        if item_id in certain:
            continue
        current = pooled.get(item_id)
        if current is not None and (
                bank_dedupe.level_rank(candidate["level"])
                >= bank_dedupe.level_rank(str(current.get("level") or ""))):
            continue
        pooled[item_id] = candidate
    ranked = sorted(pooled.values(),
                    key=lambda item: (item["item_id"],
                                      bank_dedupe.level_rank(item["level"])))
    kept = ranked[:MAX_CANDIDATES]
    dropped = max(0, len(ranked) - len(kept))
    bank_drops = sorted(group["drop"][0] for group in bank_groups)
    pool_count = sum(1 for item in kept if str(item.get("reason") or "") == "pool")
    peer_stats = dict(peer_result or {})
    return {
        "scanned": len(pool),
        "main_scanned": int(total or done),
        "done": int(done),
        "total": int(total or 0),
        "page": int(page),
        "batch": int(batch_index),
        "batches": _page_count(int(total or 0), size),
        "batch_size": int(size),
        "cursor": dict(cursor),
        "resumed_from": resumed_from,
        "compared": int(compared),
        "truncated": bool(truncated or dropped),
        "dropped": dropped,
        "tier": level,
        "candidates": kept,
        "candidate_count": len(kept),
        "groups": list(batch_groups) + bank_groups,
        "drop_ids": sorted(batch_drops),
        "bank_drop_ids": bank_drops,
        "redundant": len(batch_drops) + len(bank_drops),
        "batch_redundant": len(batch_drops),
        "bank_redundant": len(bank_drops),
        "pool_redundant": pool_count,
        "pool_candidate_count": pool_count,
        "peer_scanned": int(peer_stats.get("peer_scanned") or 0),
        "peer_compared": int(peer_stats.get("compared") or 0),
        "peer_mode": str(peer_stats.get("mode") or "off"),
        "peer_truncated": bool(peer_stats.get("truncated")),
        "text_keys_reused": int(stats["text_reused"]),
        "text_keys_recomputed": int(stats["text_recomputed"]),
        "fingerprints_reused": int(stats["fp_reused"]),
        "fingerprints_recomputed": int(stats["fp_recomputed"]),
    }
