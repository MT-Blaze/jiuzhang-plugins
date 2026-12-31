'中转站的查重口径：与 core-bank 指纹引擎同源，但配图按**内容哈希**比。'
from __future__ import annotations
import logging
import os
import sqlite3
import threading
from typing import Any
from jzo_plugin_sdk import wire
from ...questions import store as questions
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk import capabilities as services
from jzo_plugin_sdk.errors import BankError, BankNotFound
from jzo_plugin_sdk import dedupe as bank_dedupe
from ..batch.batches import batch_row
from ..db import PendingNotFound, connect, is_sqlite_corruption
from . import bankfile
from .compare import (  # noqa: F401
    _sha256_file,
    _text_key,
    _fingerprint,
    _upload_asset_path,
    _bank_image_hashes,
    _pending_image_hashes,
    find_duplicate,
    HIGH_SIMILARITY,
    MAX_COMPARE,
    LEVEL_IDENTICAL,
    LEVEL_HIGH,
    LEVEL_NONE,
    LEVELS_HIGH_OR_ABOVE,
    LEVEL_LABELS_TEXT,
    _answer_object,
    answer_key,
    answer_mismatch,
    answers_agree,
    similarity,
    confidence_of,
    similarity_report,
    _pair_confidence,
    _better,
    _candidate_entry,
    _bank_entry,
    peer_pool_candidates,
)
from .groups import (  # noqa: F401
    bank_fingerprint_map,
    _pool_entry,
    group_duplicates,
    drop_fingerprints,
    _group_from_entries,
)
from . import bankscan
from .bankscan import reset_fingerprints, scan_batch_size  # noqa: F401
from . import scanstore
from .scanstore import (  # noqa: F401
    _active_lock,
    _active_scans,
    _load_scan,
    _parse_progress,
    _persist_scan,
    _progress_message,
    _read_findings,
    _replace_findings,
    _restore_findings,
    _stored_findings,
    _stored_generation,
    _write_scan_rows,
    persist_scan_in_txn,
)
DUPLICATE_REASONS = ("batch", "bank", "pool")
def _read_bank_rows(method: str, provider_id: str) -> list[Any]:
    '经能力层读主库；开库前先验文件头，sqlite3 原始错误一律折成可读错。'
    bankfile.check_bank_database(provider_id)
    try:
        return list(backend_client.call("bank.provider", method))
    except bankfile.BankDatabaseCorrupt:
        raise
    except sqlite3.DatabaseError as exc:
        if not is_sqlite_corruption(exc):
            raise
        raise bankfile.from_sqlite_error(provider_id, exc) from exc
def bank_rows_snapshot(provider_id: str) -> list[Any]:
    '主库行快照：一次全表读，只回行，不读图也不算指纹。'
    active = services.active("bank.provider")
    if provider_id and active and str(provider_id) != active:
        raise BankNotFound(f"题库 {provider_id} 不是当前活跃题库")
    return _read_bank_rows("bank_rows_snapshot", provider_id)
def _paged_bank_plan(provider_id: str, rows: list[Any],
                     batch_size: Any = None) -> tuple[dict[str, Any], int]:
    '逐页读主库算「一键剔除」清单：主库原文一页一过，页末即弃。'
    pool = [_pool_entry(row) for row in rows]
    exact = _group_from_entries(pool, [])
    batch_groups = [group for group in exact["groups"] if group["reason"] == "batch"]
    text_keys = {entry["text_key"] for entry in pool}
    main_map: dict[str, list[str]] = {}
    scanned = 0
    page = 1
    while page <= bankscan.MAX_PAGES:
        page_rows, total = bankscan.bank_row_page(provider_id, page, batch_size)
        if not page_rows:
            break
        scanned += len(page_rows)
        for fingerprint, ids in bank_fingerprint_map(page_rows, text_keys).items():
            main_map.setdefault(fingerprint, []).extend(ids)
        if total and scanned >= total:
            break
        page += 1
    covered = set(exact["drop_ids"]) | {str(group["keep"]) for group in batch_groups}
    bank_groups: list[dict[str, Any]] = []
    for entry in pool:
        if entry["id"] in covered:
            continue
        existing = main_map.get(entry["fingerprint"])
        if not existing:
            continue
        bank_groups.append({
            "reason": "bank", "keep": "", "drop": [entry["id"]],
            "fingerprint": entry["fingerprint"], "existing_id": min(existing),
        })
    bank_groups.sort(key=lambda group: group["drop"][0])
    batch_drop = sorted({item_id for group in batch_groups for item_id in group["drop"]})
    recompute = sorted(set(batch_drop) | {group["drop"][0] for group in bank_groups})
    return {
        "groups": batch_groups + bank_groups,
        "drop_ids": batch_drop,
        "recompute": recompute,
        "keep_ids": sorted(group["keep"] for group in batch_groups),
        "redundant": len(recompute),
        "scanned": len(pool),
        "drop_fingerprints": drop_fingerprints(batch_groups, bank_groups, pool),
    }, scanned
def batch_duplicate_groups(batch_id: str, provider_id: str, *,
                           main_rows: list[Any] | None = None) -> dict[str, Any]:
    '一键剔除前的清单（dry-run）：**只读不写**，池内行数与批次账目一个字都不动。'
    snapshot_at = questions.now_iso()
    con = connect()
    try:
        if batch_row(con, batch_id) is None:
            raise PendingNotFound("中转站里没有这个批次")
        rows = con.execute(
            "SELECT id, doc_json, assets_json, seq FROM pending_questions"
            " WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (batch_id,),
        ).fetchall()
    finally:
        con.close()
    if main_rows is None:
        planned, main_scanned = _paged_bank_plan(provider_id, rows)
    else:
        planned = group_duplicates(rows, main_rows)
        main_scanned = len(main_rows)
    scanned = len(rows)
    live_after = scanned - len(planned["drop_ids"])
    fingerprints = planned["drop_fingerprints"]
    return {
        "batch_id": batch_id,
        "provider_id": provider_id,
        "scanned": scanned,
        "redundant": planned["redundant"],
        "drop_fingerprints": fingerprints,
        "live_after": live_after,
        "will_empty": live_after == 0,
        "main_snapshot_at": snapshot_at,
        "main_scanned": main_scanned,
        "groups": planned["groups"],
        "drop_ids": planned["drop_ids"],
    }
_scan_lock = threading.Lock()
_scan_cache: dict[str, dict[str, Any]] = {}
_scan_seq = 0
_warm_lock = threading.Lock()
_warm_active: set[str] = set()
_warm_pending: dict[str, bool] = {}
MAX_CANDIDATES = bankscan.MAX_CANDIDATES
def _scan_view(stored: dict[str, Any], *, strip_generation: bool) -> dict[str, Any]:
    """缓存行 / 库行 → 对外注解：剥掉内部键，failed 一律如实带 code + retryable。"""
    out = dict(stored)
    if strip_generation:
        out.pop("seq", None)
    out.setdefault("candidates", [])
    out.setdefault("truncated", False)
    out.setdefault("tier", bank_dedupe.DEFAULT_TIER)
    return out
def collect_candidates(pool_rows: list[Any], main_rows: list[Any], *,
                       tier: str | None = None,
                       fingerprints: dict[str, str] | None = None,
                       peer_rows: list[Any] | None = None) -> dict[str, Any]:
    '整批初查的**候选清单**（判据 3.1）：在既有判重口径之上产出「重题候选」。'
    limit = str(tier or bank_dedupe.DEFAULT_TIER)
    pool_entries = [_pool_entry(row) for row in pool_rows]
    main_hits = bank_fingerprint_map(main_rows,
                                     {entry["text_key"] for entry in pool_entries})
    exact = _group_from_entries(pool_entries, main_rows, main_hits)
    pooled: dict[str, dict[str, Any]] = {}
    for group in exact["groups"]:
        fingerprint = str(group.get("fingerprint") or "")
        bank_hit = str((main_hits.get(fingerprint) or [""])[0]) if group["reason"] == "batch" else ""
        existing_id = str(group.get("existing_id") or "") or bank_hit
        reason = "bank" if existing_id else "batch"
        members = ([group["keep"], *group["drop"]]
                   if (bank_hit and group.get("keep")) else list(group["drop"]))
        for item_id in members:
            pooled[item_id] = {
                "item_id": item_id,
                "reason": reason,
                "keep_id": str(group.get("keep") or "") if reason == "batch" else "",
                "existing_id": existing_id,
                "level": "certain",
                "label": LEVEL_LABELS_TEXT["certain"],
                "percent": 100,
                "fingerprint": fingerprint,
                "similarity": 1.0,
                "signals": [],
            }
    entries = pool_entries
    bank_entries = [_bank_entry(row) for row in main_rows]
    compared = 0
    truncated = False
    for entry in entries:
        if entry["id"] in pooled or not entry["surface"]:
            continue
        best: dict[str, Any] | None = None
        for peer in entries:
            if peer is entry or peer["id"] in pooled:
                continue
            if compared >= MAX_COMPARE:
                truncated = True
                break
            compared += 1
            if peer["type"] != entry["type"]:
                continue
            verdict = _pair_confidence(entry, peer)
            if not _better(verdict, best, limit):
                continue
            best = {**verdict, "item_id": entry["id"], "reason": "batch",
                    "keep_id": peer["id"], "existing_id": "", "fingerprint": ""}
        for peer in bank_entries:
            if compared >= MAX_COMPARE:
                truncated = True
                break
            compared += 1
            if peer["type"] != entry["type"]:
                continue
            verdict = _pair_confidence(entry, peer,
                                       answer_state=answers_agree(peer["answer"], entry["answer"]))
            if not _better(verdict, best, limit):
                continue
            best = {**verdict, "item_id": entry["id"], "reason": "bank", "keep_id": "",
                    "existing_id": peer["id"], "fingerprint": ""}
        if best is not None:
            pooled[best["item_id"]] = best
        if truncated:
            break
    peer_result: dict[str, Any] = {
        "candidates": {}, "compared": 0, "truncated": False,
        "mode": "off", "peer_scanned": 0, "peer_batches": 0,
    }
    if peer_rows:
        peer_result = peer_pool_candidates(
            dict(pooled), entries,
            {entry["id"]: entry["fingerprint"] for entry in pool_entries},
            list(peer_rows), limit=limit)
        pooled.update(peer_result["candidates"])
    ranked = sorted(pooled.values(),
                    key=lambda item: (item["item_id"], bank_dedupe.level_rank(item["level"])))
    for item in ranked:
        if item["level"] == "certain":
            item["fingerprint"] = ((fingerprints or {}).get(item["item_id"])
                                   or item.get("fingerprint") or "")
    kept = ranked[:MAX_CANDIDATES]
    dropped = max(0, len(ranked) - len(kept))
    pool_count = sum(1 for item in kept if str(item.get("reason") or "") == "pool")
    return {
        "candidates": kept,
        "pool_candidate_count": pool_count,
        "peer_scanned": int(peer_result.get("peer_scanned") or 0),
        "peer_compared": int(peer_result.get("compared") or 0),
        "peer_mode": str(peer_result.get("mode") or "off"),
        "peer_truncated": bool(peer_result.get("truncated")),
        "truncated": bool(truncated or dropped),
        "dropped": dropped,
        "compared": compared,
        "tier": limit,
        "fingerprints": {drop: str(group.get("fingerprint") or "")
                         for group in exact["groups"] for drop in group["drop"]},
        "groups": exact["groups"],
        "drop_ids": exact["drop_ids"],
        "recompute": exact["recompute"],
        "keep_ids": exact["keep_ids"],
        "redundant": exact["redundant"],
        "scanned": exact["scanned"],
    }
def _take_scan_seq(minimum: int = 0) -> int:
    '取世代号：按「读取发起时刻」排序，取号必须早于真正开扫。'
    global _scan_seq
    with _scan_lock:
        _scan_seq = max(_scan_seq, int(minimum or 0)) + 1
        return _scan_seq
def _resume_point(batch_id: str, provider_id: str) -> dict[str, Any] | None:
    """上一轮被 kill 时留下的检查点：同题库、``running``、游标可读才算数。"""
    con = connect()
    try:
        row = con.execute("SELECT * FROM dedupe_scans WHERE batch_id = ?",
                          (batch_id,)).fetchone()
        if row is None or str(row["status"] or "") != "running":
            return None
        if str(row["provider_id"] or "") != str(provider_id or ""):
            return None
        progress = _parse_progress(row["message"])
        page = int(progress.get("page") or 0)
        if page <= 0:
            return None
        candidates = _read_findings(con, batch_id)
    finally:
        con.close()
    return {
        "page": page,
        "id": str(progress.get("id") or ""),
        "done": int(progress.get("done") or 0),
        "compared": int(progress.get("compared") or 0),
        "truncated": bool(row["truncated"]),
        "candidates": candidates,
        "generation": int(row["generation"] or 0),
    }
def _progress_writer(batch_id: str, provider_id: str, seq: int) -> Any:
    '一页一次的检查点：进度行＋候选摘要落库，并打一条 INFO 进度日志。'
    def write(snapshot: dict[str, Any]) -> None:
        state = {
            "status": "running",
            "provider_id": str(provider_id or ""),
            "scanned": int(snapshot.get("scanned") or 0),
            "redundant": int(snapshot.get("redundant") or 0),
            "batch_redundant": int(snapshot.get("batch_redundant") or 0),
            "bank_redundant": int(snapshot.get("bank_redundant") or 0),
            "main_scanned": int(snapshot.get("done") or 0),
            "tier": str(snapshot.get("tier") or bank_dedupe.DEFAULT_TIER),
            "truncated": bool(snapshot.get("truncated")),
            "message": _progress_message(snapshot),
            "at": questions.now_iso(),
            "seq": seq,
            "candidates": list(snapshot.get("candidates") or []),
        }
        try:
            con = connect()
            try:
                _write_scan_rows(con, batch_id, state, state["candidates"])
                con.commit()
            finally:
                con.close()
        except Exception as error:
            logging.getLogger("uvicorn.error").warning(
                "待审批次初查进度落库失败 batch=%s err=%r", batch_id, error)
            return
        logging.getLogger("uvicorn.error").info(
            "待审批次初查分批 batch=%s %s", batch_id, state["message"])
    return write
def _run_scan(key: str, provider_id: str, seq: int) -> dict[str, Any]:
    '跑一整轮初查，**只算不发布**：回 ``done``／``failed`` 两种内存结论之一。'
    provider = str(provider_id or "")
    previous_findings: list[dict[str, Any]] = []
    try:
        pool_rows = _pool_rows_for_scan(key)
        try:
            peer_rows, peer_read_truncated = _peer_pool_rows_for_scan(key)
        except Exception as error:  # noqa: BLE001 - 跨批提示是增强，不许拖垮初查
            logging.getLogger("uvicorn.error").warning(
                "待审批次初查取别批行失败 batch=%s err=%r", key, error)
            peer_rows, peer_read_truncated = [], False
        resume = _resume_point(key, provider)
        previous_findings = _stored_findings(key)
        if resume is not None:
            logging.getLogger("uvicorn.error").info(
                "待审批次初查续扫 batch=%s 自 page=%s id=%s（已扫 %s 行）",
                key, resume.get("page"), resume.get("id") or "", resume.get("done"))
        with _active_lock:
            _active_scans.add(key)
        try:
            result = bankscan.scan_batch(
                pool_rows, provider,
                resume=None if resume is None else {
                    "page": resume["page"], "id": resume["id"],
                    "done": resume["done"], "compared": resume["compared"],
                    "truncated": resume["truncated"],
                    "candidates": resume["candidates"],
                },
                on_progress=_progress_writer(key, provider, seq),
                peer_rows=peer_rows,
            )
        finally:
            with _active_lock:
                _active_scans.discard(key)
    except Exception as error:  # 展示层初查：任何异常都只落缓存与一条日志，不冒回调用方
        logging.getLogger("uvicorn.error").warning(
            "待审批次初查失败 batch=%s err=%s", key, error)
        _restore_findings(key, previous_findings)
        corrupt = isinstance(error, bankfile.BankDatabaseCorrupt)
        state = {
            "status": "failed",
            "code": "dedupe_scan_bank_corrupt" if corrupt else "dedupe_scan_bank_unavailable",
            "retryable": True,
            "message": ("初查失败、可重试：" + str(error)) if corrupt
                       else "初查失败、可重试：主库读不通，本批结论未出。",
            "at": questions.now_iso(),
            "seq": seq,
            "provider_id": provider,
            "tier": bank_dedupe.DEFAULT_TIER,
            "candidates": [],
        }
        return state
    batch_count = int(result.get("batch_redundant") or 0)
    bank_count = int(result.get("bank_redundant") or 0)
    redundant_total = batch_count + bank_count
    candidates = list(result.get("candidates") or [])
    state = {
        "status": "done",
        "scanned": int(result.get("scanned") or 0),
        "redundant": redundant_total,
        "batch_redundant": batch_count,
        "bank_redundant": bank_count,
        "pool_redundant": int(result.get("pool_redundant") or 0),
        "peer_scanned": int(result.get("peer_scanned") or 0),
        "peer_compared": int(result.get("peer_compared") or 0),
        "peer_mode": str(result.get("peer_mode") or "off"),
        "peer_truncated": bool(result.get("peer_truncated") or peer_read_truncated),
        "main_scanned": int(result.get("main_scanned") or 0),
        "candidate_count": len(candidates),
        "truncated": bool(result.get("truncated")),
        "tier": str(result.get("tier") or bank_dedupe.DEFAULT_TIER),
        "at": questions.now_iso(),
        "seq": seq,
        "provider_id": provider,
        "candidates": candidates,
        "batches": int(result.get("batches") or 0),
        "batch_size": int(result.get("batch_size") or 0),
        "compared": int(result.get("compared") or 0),
        "cursor": dict(result.get("cursor") or {}),
        "resumed_from": result.get("resumed_from"),
        "text_keys_reused": int(result.get("text_keys_reused") or 0),
        "text_keys_recomputed": int(result.get("text_keys_recomputed") or 0),
        "fingerprints_reused": int(result.get("fingerprints_reused") or 0),
        "fingerprints_recomputed": int(result.get("fingerprints_recomputed") or 0),
    }
    return state
def _publish_scan(key: str, state: dict[str, Any], *, persist: bool = True) -> None:
    '把这一轮结论**一次**公开：先写进程内缓存，再落库（判据 3.3 的两级回读）。'
    seq = int(state.get("seq") or 0)
    with _scan_lock:
        old = _scan_cache.get(key)
        if old is not None and int(old.get("seq") or 0) > seq:
            return  # 更晚发起的读取已写过：过期世代不覆盖
        _scan_cache[key] = state
    if persist:
        _safe_persist(key, state, state.get("candidates") or [])
def warm_batch_scan(batch_id: str, provider_id: str, *, admit: bool = False) -> None:
    '后台初查一个批次：判重仍走既有只读引擎，只把「只报数」换成「出候选」。'
    key = str(batch_id or "")
    if not key:
        return
    seq = _take_scan_seq(_stored_generation(key))
    with _scan_lock:
        _scan_cache.pop(key, None)
    state = _run_scan(key, provider_id, seq)
    persisted = False
    if admit and state.get("status") == "done":
        outcome = admit_into_pool(key, provider_id, state=state)
        persisted = bool(isinstance(outcome, dict) and outcome.get("scan_persisted"))
    _publish_scan(key, state, persist=not persisted)
def _safe_persist(batch_id: str, state: dict[str, Any], candidates: list[dict[str, Any]]) -> None:
    """落库失败只记日志：内存里的这一轮结论照样可用。"""
    try:
        _persist_scan(batch_id, state, candidates)
    except Exception as error:  # 中转站被别人的写锁占住时不能让初查把导入带崩
        logging.getLogger("uvicorn.error").warning(
            "待审批次初查落库失败 batch=%s err=%r", batch_id, error)
def _pool_rows_for_scan(batch_id: str) -> list[Any]:
    """本批池内行（候选层用的列），与 dry-run 同一份读法。"""
    con = connect()
    try:
        return con.execute(
            "SELECT id, doc_json, assets_json, seq FROM pending_questions"
            " WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (batch_id,),
        ).fetchall()
    finally:
        con.close()
def _peer_pool_rows_for_scan(batch_id: str,
                             limit: Any = None) -> tuple[list[Any], bool]:
    '别批的未审行（跨批候选的输入，v14）：只读、只产提示，绝不进剔除。'
    cap = int(limit or bankscan.PEER_SCAN_LIMIT)
    if cap <= 0:
        return [], False
    con = connect()
    try:
        rows = con.execute(
            "SELECT id, batch_id, doc_json, assets_json, seq FROM pending_questions"
            " WHERE batch_id <> ? ORDER BY batch_id ASC, seq ASC, id ASC LIMIT ?",
            (str(batch_id or ""), cap + 1),
        ).fetchall()
    finally:
        con.close()
    truncated = len(rows) > cap
    return list(rows[:cap]), truncated
def bank_rows_for_candidates(provider_id: str) -> list[Any]:
    '候选层要读主库答案列，快照少一列就会在这里静默漏报——单独一条读法。'
    return _read_bank_rows("bank_rows_for_candidates", provider_id)
def pooled_counts(con: Any = None) -> dict[str, int]:
    '按批次统计「已抽进重题池」的条数（判据 5.4 的账：未审数＋池内数对得上总数）。'
    own = con is None
    try:
        if own:
            con = connect()
        try:
            return {str(row["batch_id"]): int(row["n"]) for row in con.execute(
                "SELECT batch_id, COUNT(*) AS n FROM duplicate_pool GROUP BY batch_id")}
        finally:
            if own:
                con.close()
    except Exception as error:  # 读不到就报 0，但不能让批次卡片整体失败
        logging.getLogger("uvicorn.error").warning(
            "重题池条数回读失败 err=%r", error)
        return {}
def _pooled_count(batch_id: str) -> int:
    """单批的池内条数：``pooled_counts`` 的便捷壳（卡片之外的调用点仍走这一条）。"""
    if not batch_id:
        return 0
    return int(pooled_counts().get(batch_id, 0))
def scan_state(batch_id: str, *, pooled: int | None = None,
               con: Any = None) -> dict[str, Any]:
    '批次卡片上的初查注解，外加「这一批已抽走几条」（``pooled``）。'
    view = _scan_state_body(batch_id, con)
    view["pooled"] = (int(pooled) if pooled is not None
                      else _pooled_count(str(batch_id or "")))
    return view
def _scan_state_body(batch_id: str, con: Any = None) -> dict[str, Any]:
    '批次卡片上的初查注解：**先看进程内缓存，未命中回读库**（判据 3.3）。'
    key = str(batch_id or "")
    if con is not None:
        try:
            pinned = _load_scan(key, con)
        except Exception as error:
            logging.getLogger("uvicorn.error").warning(
                "待审批次初查回读失败 batch=%s err=%r", key, error)
            pinned = None
        if pinned is None:
            return {"status": "pending"}
        return _scan_view(pinned, strip_generation=True)
    with _scan_lock:
        cached = _scan_cache.get(key)
    if cached is not None:
        return _scan_view(cached, strip_generation=True)
    try:
        stored = _load_scan(key)
    except Exception as error:  # 库读不通就照实说没扫过，不编一个结论出来
        logging.getLogger("uvicorn.error").warning(
            "待审批次初查回读失败 batch=%s err=%r", key, error)
        stored = None
    if stored is None:
        return {"status": "pending"}
    with _scan_lock:
        cached = _scan_cache.get(key)
        if cached is None or int(cached.get("seq") or 0) <= int(stored.get("seq") or 0):
            _scan_cache[key] = stored      # 回填缓存：一次回读，之后都走内存
            return _scan_view(stored, strip_generation=True)
        return _scan_view(cached, strip_generation=True)
def _warm_scan_once(batch_id: str, *, admit: bool) -> None:
    """单轮后台初查：线程内自行取活跃 provider 后交给 ``warm_batch_scan``。"""
    provider_id = ""
    try:
        provider_id = str(services.active("bank.provider") or "")
    except Exception as error:  # 只作降级：取不到题库就把空 id 交给下游的 failed 分支
        logging.getLogger("uvicorn.error").warning(
            "待审批次初查取题库失败 batch=%s err=%r", batch_id, error)
    warm_batch_scan(batch_id, provider_id, admit=admit)
def warm_dedupe_scan(batch_id: str, *, admit: bool = True) -> None:
    '后台初查任务体（core→core 同层，零出网零写库）。'
    key = str(batch_id or "")
    if not key:
        return
    with _warm_lock:
        if key in _warm_active:
            _warm_pending[key] = bool(_warm_pending.get(key, False) or admit)
            return
        _warm_active.add(key)
    try:
        while True:
            try:
                _warm_scan_once(key, admit=admit)
            except Exception as error:  # noqa: BLE001 - 后台初查不许把合并标记卡死
                logging.getLogger("uvicorn.error").warning(
                    "待审批次初查异常 batch=%s err=%r", key, error)
            with _warm_lock:
                if key in _warm_pending:
                    admit = _warm_pending.pop(key)
                    again = True
                else:
                    _warm_active.discard(key)
                    again = False
            if not again:
                return
    except BaseException:
        with _warm_lock:
            _warm_active.discard(key)
            _warm_pending.pop(key, None)
        raise
def admit_into_pool(batch_id: str, provider_id: str, *,
                    state: dict[str, Any] | None = None) -> dict[str, Any]:
    '把初查判出的主库命中**抽走**（判据 3.5）：只搬、不发布，结论归调用方。'
    disabled = {"admitted": 0, "evicted": 0, "status": "admit_disabled"}
    if str(os.environ.get("JZO_POOL_ADMIT_DISABLED") or "") == "1":
        return disabled
    try:
        from ..pool import service as pool
        result = pool.admit_from_scan(batch_id, provider_id=provider_id,
                                             state=state)
    except Exception as error:  # 抽走是增强，任何异常都只落一条日志
        logging.getLogger("uvicorn.error").warning(
            "重题池抽走失败 batch=%s err=%r", batch_id, error)
        return {"admitted": 0, "evicted": 0, "status": "error"}
    if result.get("admitted"):
        logging.getLogger("uvicorn.error").info(
            "重题池抽走 batch=%s admitted=%s evicted=%s",
            batch_id, result.get("admitted"), result.get("evicted"))
    return result
