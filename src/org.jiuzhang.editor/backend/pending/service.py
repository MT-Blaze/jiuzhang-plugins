'中转站（待审核池）：录题端与主库之间的**批次制**物理隔离暂存。'
from __future__ import annotations
import copy
import hashlib
import threading
from typing import Any
from jzo_plugin_sdk import wire
from ..ingest import answer_extract
from ..ingest.answer_join import strip_relative_images
from ..ingest.intake import math_wrap, notation
from .dedupe import engine as dedupe
from ..questions import store as questions
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk.errors import BankError
from jzo_plugin_sdk import dedupe as bank_dedupe
from .assets import (
    backup_path,
    decode_data_url,
    drop_assets,
    move_assets_to_uploads,
    restore_assets,
    rewrite_asset_uris,
    store_source_backup,
    write_pending_asset,
)
from .batch.bank_batches import (
    BatchPurgeError,
    _page_entries,
    _settle_batch,
    create_batch as _create_batch_impl,
    delete_batch,
    purge_batch_duplicates,
    set_batch_pages,
    set_batch_route,
)
from .batch.batches import (
    attach_batch_source,
    batch_card,
    batch_list,
    batch_progress,
    batch_row,
    find_source_batch,
    get_pending,
    item_parts,
    list_batch_questions,
    next_seq,
    read_batch_route,
    read_meta,
    refresh_batch,
    remember_approved,
    store_decorated_meta,
)
from .db import (
    BATCH_ID_RE,
    MAX_BATCH_QUESTIONS,
    PENDING_ASSET_URI_PREFIX,
    PENDING_ID_RE,
    SOURCE_SHA256_RE,
    PendingConflict,
    PendingDuplicate,
    PendingDuplicateAnswer,
    PendingError,
    PendingNotFound,
    batch_label,
    connect,
    local_now,
    new_pending_id,
    next_batch_id,
)
from .batch.finish import finish_pending
from . import image_blacklist
from .dedupe.engine import (
    answer_key,
    answer_mismatch,
    find_duplicate,
    similarity_report,
)
from .meta import autofill_store
from .meta.rules import (
    apply_meta_to_document,
    clean_text,
    contract_probe,
    ensure_contract_defaults,
    meta_history,
    normalize_batch_meta,
    remember_meta,
    sync_approved_sources,
    sync_batch_sources,
    sync_dictionary_schools,
)
def find_source_batch_by_sha(source_sha256: Any) -> dict[str, Any] | None:
    '文件级查重（v14）：同 sha 的已导入批次（含已录完）；没有就回 None。'
    return find_source_batch(source_sha256)
def find_source_name_matches(source_name: Any) -> list[dict[str, Any]]:
    """文件名归一后相同的其它批次（仅提示）。"""
    from .batch import batches as batch_mod
    return batch_mod.find_source_name_matches(source_name)
def source_dup_index() -> dict[str, Any]:
    '一次请求内建一次文件查重索引：同请求几十上百份文件时不再逐份扫库。'
    from .batch import source_dup
    return source_dup.build_index()
def find_source_batch_in_index(index: dict[str, Any],
                               source_sha256: Any) -> dict[str, Any] | None:
    from .batch import source_dup
    return source_dup.find_by_sha(index, source_sha256)
def find_source_name_in_index(index: dict[str, Any],
                              source_name: Any) -> list[dict[str, Any]]:
    from .batch import source_dup
    return source_dup.find_name_matches(index, source_name)
def remember_source_created(index: dict[str, Any], *, batch_id: str,
                            source_name: Any, source_sha256: Any,
                            pending_count: int = 0, approved_count: int = 0,
                            done: bool = False, created_at: str = "") -> None:
    from .batch import source_dup
    source_dup.remember_created(
        index, batch_id=batch_id, source_name=source_name,
        source_sha256=source_sha256, pending_count=pending_count,
        approved_count=approved_count, done=done, created_at=created_at)
def create_batch(*, source_backup: Any = "", source_name: Any = "",
                 scan: bool = False, file_time: Any = None,
                 source_sha256: Any = "") -> dict[str, Any]:
    '立批次后立刻按原文件名预填公共元数据（值 + 字典 ID + 每个字段的来源）。'
    result = _create_batch_impl(source_backup=source_backup,
                                source_name=source_name, scan=scan,
                                source_sha256=source_sha256)
    from .meta import autofill_store
    prefill: dict[str, Any] = {}
    try:
        prefill = autofill_store.prefill_batch(result.get("batch_id"), source_name,
                                               file_time=file_time) or {}
    except Exception:  # noqa: BLE001 - 预填失败不许拦住立批
        pass
    result["meta_autofill"] = prefill
    # 字典降级时立刻返回（后台补写线程会把字段补齐），不在这里多算一次拖慢首包。
    if not prefill.get("degraded"):
        try:
            from .meta import precompute
            precompute.precompute_batch_meta(result.get("batch_id"), require_warm=True)
        except Exception:  # noqa: BLE001 - 预计算失败不许拦住立批
            pass
    return result
def _page_no(item: Any) -> int | None:
    """一条暂存内容来自原卷第几页；没给或给坏了就回 ``None``（编辑回池时保留原页号）。"""
    raw = item.get("page_no") if isinstance(item, dict) else None
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return max(1, value)
def queue_evidence_review(batch_id: Any) -> bool:
    """题目落池后的原页证据复核（daemon 线程；只记诊断，不阻断入库）。"""
    target = str(batch_id or "").strip()
    if not target:
        return False
    try:
        from ..ingest.evidence import runner as evidence_runner
        return evidence_runner.queue_batch(target)
    except Exception:  # noqa: BLE001 - 复核挂接失败绝不拦录题
        import logging
        logging.getLogger(__name__).exception("原页证据复核挂接失败：%s", target)
        return False
def queue_meta_classify(batch_id: Any) -> bool:
    """题目落池后的 AI 元数据补全（难度/模块/知识点，daemon 线程）。"""
    target = str(batch_id or "").strip()
    if not target:
        return False
    def _work() -> None:
        import asyncio
        import logging
        from .meta import ai_classify
        try:
            asyncio.run(ai_classify.classify_batch_metadata(target))
        except Exception:  # noqa: BLE001 - 补全失败只记日志，不拦录题
            logging.getLogger(__name__).exception("元数据补全线程失败：批次 %s", target)
    threading.Thread(target=_work, name="jzo-meta-classify", daemon=True).start()
    return True
def queue_batch_meta_precompute(batch_id: Any) -> bool:
    """批次公共元数据后台预计算：解析收口/建批后把展示快照落库，进审核台直接读。"""
    target = str(batch_id or "").strip()
    if not target:
        return False
    try:
        from .meta import precompute
        return precompute.queue_precompute(target)
    except Exception:  # noqa: BLE001 - 预计算挂接失败不拦录题
        return False
def save_draft(items: Any, *, batch_id: Any = None, source_backup: Any = "",
               source_name: Any = "", origin: Any = "",
               page_images: Any = None, position: Any = "",
               file_time: Any = None, source_sha256: Any = "",
               queue_dedupe: bool = False) -> dict[str, Any]:
    '把一道题或一批题存进中转站（**存为待审**）。'
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list) or not items:
        raise PendingError("没有要暂存的题目")
    if len(items) > MAX_BATCH_QUESTIONS:
        raise PendingError(f"一次最多暂存 {MAX_BATCH_QUESTIONS} 道题")
    backup_text = str(source_backup or "").strip()
    backup = backup_path(backup_text)
    name_text = clean_text(source_name, 120)
    sha_text = str(source_sha256 or "").strip().lower()
    if sha_text and not SOURCE_SHA256_RE.match(sha_text):
        raise PendingError("原文件指纹不合法")
    pages = _page_entries(page_images)
    prepared: list[tuple[dict[str, Any], list[dict[str, Any]], str, int | None]] = []
    prepare_warnings: list[str] = []
    for item in items:
        payload, assets, pending_id = item_parts(item)
        document, stored = _prepare_document(
            payload, assets, pending_id or None, prepare_warnings)
        prepared.append((document, stored, pending_id, _page_no(item)))
    if prepare_warnings:
        logging.getLogger(__name__).warning(
            "暂存题目时移除了未落盘配图引用：%s", "；".join(prepare_warnings[:10]))
    now = questions.now_iso()
    created_now = not str(batch_id or "").strip()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        target_batch = str(batch_id or "").strip()
        if target_batch:
            if not BATCH_ID_RE.match(target_batch):
                raise PendingError("批次编号不合法")
            if batch_row(con, target_batch) is None:
                raise PendingNotFound("中转站里没有这个批次")
        else:
            target_batch = next_batch_id(con)
            con.execute(
                "INSERT INTO batches"
                " (batch_id, label, created_at, updated_at, source_backup, source_name,"
                "  source_sha256, total, pending_count, assets_json, page_assets_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)",
                (target_batch, batch_label(local_now()), now, now, backup_text, name_text,
                 sha_text, "[]",
                 wire.dumps(pages or [], ensure_ascii=False, separators=(",", ":"))),
            )
        if pages is not None:
            con.execute(
                "UPDATE batches SET page_assets_json = ? WHERE batch_id = ?",
                (wire.dumps(pages, ensure_ascii=False, separators=(",", ":")), target_batch),
            )
        current = batch_row(con, target_batch)
        batch_meta = read_meta(current) if current is not None else {}
        if batch_meta:
            batch_meta = autofill_store.hydrate_names(batch_meta, con=con)
        if batch_meta:
            for document, _stored, _pending_id, _page in prepared:
                ok, reason, _notes = apply_meta_to_document(document, batch_meta)
                if not ok:
                    raise PendingError("这一批的公共元数据与题目对不上：" + reason)
        if backup_text and not str((current or {"source_backup": ""})["source_backup"] or ""):
            con.execute(
                "UPDATE batches SET source_backup = ? WHERE batch_id = ?",
                (backup_text, target_batch),
            )
        if name_text and not str((current or {"source_name": ""})["source_name"] or ""):
            con.execute(
                "UPDATE batches SET source_name = ? WHERE batch_id = ?",
                (name_text, target_batch),
            )
        if sha_text and current is not None and "source_sha256" in current.keys() \
                and not str(current["source_sha256"] or ""):
            con.execute(
                "UPDATE batches SET source_sha256 = ? WHERE batch_id = ?",
                (sha_text, target_batch),
            )
        names: list[str] = []
        inserted = 0
        seq = next_seq(con, target_batch)
        if str(position or "") == "top":
            row_top = con.execute(
                "SELECT MIN(seq) AS low FROM pending_questions WHERE batch_id = ?",
                (target_batch,),
            ).fetchone()
            if row_top is not None and row_top["low"] is not None:
                seq = int(row_top["low"]) - 1
        for document, stored, pending_id, page_no in prepared:
            if pending_id:
                names.extend(str(item.get("name") or "") for item in _replace_pending(
                    con, pending_id, document, stored, page_no))
                continue
            con.execute(
                "INSERT INTO pending_questions"
                " (id, batch_id, doc_json, assets_json, origin, created_at, updated_at, seq, page_no)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    document["id"], target_batch,
                    wire.dumps(document, ensure_ascii=False, separators=(",", ":")),
                    wire.dumps(stored, ensure_ascii=False, separators=(",", ":")),
                    str(origin or "")[:64], now, now, seq, page_no or 1,
                ),
            )
            seq += 1
            inserted += 1
            names.extend(str(item.get("name") or "") for item in stored)
        row = batch_row(con, target_batch)
        merged = list(wire.loads(row["assets_json"] or "[]"))
        merged.extend(name for name in names if name)
        con.execute(
            "UPDATE batches SET total = total + ?, assets_json = ?, updated_at = ?"
            " WHERE batch_id = ?",
            (inserted, wire.dumps(merged, ensure_ascii=False, separators=(",", ":")),
             now, target_batch),
        )
        refresh_batch(con, target_batch)
        live = int(con.execute(
            "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (target_batch,)
        ).fetchone()[0])
        card = batch_card(batch_row(con, target_batch), live)
        con.commit()
    except BaseException:
        con.rollback()
        for _document, stored, _pending_id, _page in prepared:
            drop_assets(stored)
        raise
    finally:
        con.close()
    prefill: dict[str, Any] = {}
    if created_now:
        try:
            prefill = autofill_store.prefill_batch(target_batch, name_text,
                                                   file_time=file_time) or {}
        except Exception:  # noqa: BLE001 - 预填失败不许拦住落池
            pass
        if not prefill.get("degraded"):
            try:
                from .meta import precompute
                precompute.precompute_batch_meta(target_batch, require_warm=True)
            except Exception:  # noqa: BLE001
                pass
    return {
        "batch_id": target_batch,
        "batch": card,
        "dedupe_queued": False,
        "meta_autofill": prefill,
        "warnings": prepare_warnings,
        "saved_ids": [document["id"] for document, _stored, _pending_id, _page in prepared],
        "saved_assets": [
            {
                "pending_id": pending_id or document["id"],
                "assets": [
                    {
                        "id": str(asset.get("image_id") or ""),
                        "name": str(asset.get("name") or ""),
                        "uri": PENDING_ASSET_URI_PREFIX + str(asset.get("name") or ""),
                        "mime": str(asset.get("mime") or ""),
                        "bytes": int(asset.get("bytes") or 0),
                    }
                    for asset in stored
                ],
            }
            for document, stored, pending_id, _page in prepared
        ],
    }
def _replace_pending(con: sqlite3.Connection, pending_id: str, document: dict[str, Any],
                     stored_assets: list[dict[str, Any]],
                     page_no: int | None = None) -> list[dict[str, Any]]:
    '就地更新池子里那一条：号、批次与未审数都不动，只换内容。'
    row = con.execute(
        "SELECT id, assets_json FROM pending_questions WHERE id = ?", (pending_id,)
    ).fetchone()
    if row is None:
        raise PendingNotFound("中转站里没有这一条")
    merged = list(wire.loads(row["assets_json"] or "[]"))
    known = {str(item.get("name") or "") for item in merged}
    for item in stored_assets:
        name = str(item.get("name") or "")
        if name and name not in known:
            known.add(name)
            merged.append(item)
    document["id"] = pending_id
    con.execute(
        "UPDATE pending_questions SET doc_json = ?, assets_json = ?, updated_at = ?,"
        " page_no = COALESCE(?, page_no) WHERE id = ?",
        (wire.dumps(document, ensure_ascii=False, separators=(",", ":")),
         wire.dumps(merged, ensure_ascii=False, separators=(",", ":")),
         questions.now_iso(), page_no, pending_id),
    )
    return merged
def _prepare_document(payload: Any, assets: Any,
                      pending_id: str | None = None,
                      warnings: list[str] | None = None
                      ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """把一条内容备成「带 ``p_`` 号的暂存文档 + 落盘的配图清单」。"""
    if not isinstance(payload, dict):
        raise PendingError("缺少待暂存的 question 对象")
    body = {key: value for key, value in payload.items() if key not in ("id", "meta", "pending_id")}
    body["id"] = pending_id or new_pending_id()
    document = questions.prepare_new_question(body)
    math_wrap.apply_document(document)
    from ..ingest.intake import solution_fields, source_evidence
    number = str((document.get("source") or {}).get("question_no") or "")
    def strip(value: Any) -> str:
        local: list[str] = []
        cleaned = strip_relative_images(value, local)
        if local and warnings is not None:
            warnings.extend("第 %s 题：%s" % (number or "?", note) for note in local)
        return cleaned
    if isinstance(document.get("stem"), str):
        document["stem"] = strip(document["stem"])
    solution_fields.map_texts(document, strip)
    for _option in document.get("options") or []:
        if isinstance(_option, dict) and isinstance(_option.get("content"), str):
            _option["content"] = strip(_option["content"])
    answer_extract.apply(document)
    answer_extract.enforce_choice_answer(document)
    notation.normalize_document_parens(document)
    from jzo_plugin_sdk.content import question_rules
    question_rules.apply_document_rules(document)
    stored_assets: list[dict[str, Any]] = []
    blocked_ids: set[str] = set()
    blocked_uris: set[str] = set()
    for image in document.get("images") or []:
        if not isinstance(image, dict):
            continue
        uri = str(image.get("uri") or "")
        if uri and image_blacklist.match_uri(uri).hit:
            blocked_ids.add(str(image.get("id") or ""))
            blocked_uris.add(uri)
    if assets is not None:
        if not isinstance(assets, list):
            raise PendingError("assets 必须是数组")
        for entry in assets:
            if not isinstance(entry, dict):
                raise PendingError("assets 的每一项都必须是对象")
            image_id = str(entry.get("id") or "").strip()
            if not image_id:
                raise PendingError("配图缺少 id")
            mime, raw = decode_data_url(entry.get("data_url"))
            digest = hashlib.sha256(raw).hexdigest()
            if image_blacklist.match_bytes(raw).hit:
                blocked_ids.add(image_id)
                continue
            name = write_pending_asset(raw, mime)
            stored_assets.append({
                "image_id": image_id,
                "name": name,
                "mime": mime,
                "bytes": len(raw),
                "sha256": digest,
            })
    if blocked_ids or blocked_uris:
        blocked_ids.discard("")
        image_blacklist.drop_blocked(document, blocked_ids, blocked_uris)
    images = document.get("images")
    by_id = {item["image_id"]: item["name"] for item in stored_assets}
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict):
                name = by_id.get(str(image.get("id") or ""))
                if name:
                    image["uri"] = PENDING_ASSET_URI_PREFIX + name
    def fill_refs(value: Any) -> Any:
        if not isinstance(value, str) or "asset://" not in value:
            return value
        for image_id, name in by_id.items():
            value = value.replace("asset://" + image_id,
                                  PENDING_ASSET_URI_PREFIX + name)
        return value
    if isinstance(document.get("stem"), str):
        document["stem"] = fill_refs(document["stem"])
    solution_fields.map_texts(document, fill_refs)
    for option in document.get("options") or []:
        if isinstance(option, dict) and isinstance(option.get("content"), str):
            option["content"] = fill_refs(option["content"])
    # 空解析键（"" / 纯空白）按「没有解析」处理：契约里 solution 一旦出现就要求至少 1 字。
    if isinstance(document.get("solution"), str) and not document["solution"].strip():
        document.pop("solution", None)
    try:
        questions.validate_question(contract_probe(document))
    except questions.QuestionValidationError:
        drop_assets(stored_assets)
        raise
    # 回填来源证据：首次落盘盖章；此后再保存若题干/选项/答案/解析变了就标 stale。
    source_evidence.stamp_document(document)
    source_evidence.inspect_document(document)
    return document, stored_assets
def set_batch_meta(batch_id: str, payload: Any) -> dict[str, Any]:
    '改一批的公共元数据：请求内只落批次 meta；题目同步交给后台按批合并任务。'
    from .meta import dictionary, sync_jobs
    if not BATCH_ID_RE.match(str(batch_id or "")):
        raise PendingNotFound("批次编号不合法")
    comatch: set[str] = set()
    con = connect()
    try:
        row = batch_row(con, batch_id)
        if row is None:
            raise PendingNotFound("中转站里没有这个批次")
        previous = read_meta(row)
        comatch.add(str(row["source_name"] or ""))
        if previous:
            previous = autofill_store.hydrate_names(previous, con=con)
            for key in ("display_name", "source_name"):
                if str(previous.get(key) or "").strip():
                    comatch.add(str(previous.get(key)))
            block = previous.get("autofill") if isinstance(previous.get("autofill"), dict) else {}
            if str(block.get("source_name") or "").strip():
                comatch.add(str(block.get("source_name")))
    finally:
        con.close()
    from .meta.clears import is_name_only
    name_only = is_name_only(payload)
    meta = normalize_batch_meta(payload, previous)
    if name_only:
        # 改卷名只换 display_name：预填留痕原样保留，不重算/不重写其它字段。
        block = previous.get("autofill") if isinstance(previous, dict) else None
        if isinstance(block, dict):
            meta["autofill"] = copy.deepcopy(block)
        else:
            meta = autofill_store.mark_manual(previous, meta)
    else:
        meta = autofill_store.mark_manual(previous, meta)
    raw_meta = wire.dumps(autofill_store.strip_names(meta), ensure_ascii=False,
                          separators=(",", ":"))
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if batch_row(con, batch_id) is None:
            raise PendingNotFound("中转站里没有这个批次")
        con.execute(
            "UPDATE batches SET meta_json = ?, meta_cache_json = '', updated_at = ?"
            " WHERE batch_id = ?",
            (raw_meta, questions.now_iso(), batch_id),
        )
        display_name = clean_text(meta.get("display_name"), 120)
        if display_name:
            con.execute(
                "UPDATE batches SET source_name = ? WHERE batch_id = ?",
                (display_name, batch_id),
            )
        if not name_only:
            remember_meta(con, meta)
        refresh_batch(con, batch_id)
        live = int(con.execute(
            "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (batch_id,)
        ).fetchone()[0])
        row_after = batch_row(con, batch_id)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    # 展示 meta 先算好并落快照（学校字典非阻塞），后续 batch_list / 卡片直接读缓存。
    decorated = dictionary.decorate_meta(autofill_store.hydrate_names(meta))
    try:
        store_decorated_meta(batch_id, raw_meta, decorated)
    except Exception:  # noqa: BLE001 — 快照写不进只退化成下次现算，不拦返回
        pass
    try:
        card = batch_card(row_after, live)
    except Exception:  # noqa: BLE001
        card = None
    match_titles = comatch | {str(meta.get("display_name") or ""),
                              str(meta.get("source_name") or "")}
    sync_meta = dict(meta)
    if name_only:
        sync_meta["_name_only"] = True
    version = sync_jobs.schedule(batch_id, sync_meta, match_titles)
    result = sync_jobs.wait_for(batch_id, version, timeout=sync_jobs.INLINE_WAIT_SECONDS)
    sync_status = sync_jobs.status(batch_id)
    if isinstance(card, dict) and sync_status is not None:
        card["meta_sync"] = sync_status
    done = bool(result.get("done"))
    failed = bool(result.get("failed"))
    warnings = list(result.get("warnings") or [])
    if not done:
        warnings.append("公共元数据已保存，本批题目正在后台同步…")
    elif failed:
        warnings.append("公共元数据已保存，但后台同步没跑完，可重新点【确定】重试。")
    state = "failed" if failed else ("done" if done else "running")
    return {
        "batch_id": batch_id,
        "batch": card,
        "meta": decorated,
        "synced": int(result.get("synced") or 0),
        "skipped": int(result.get("skipped") or 0),
        "patched": int(result.get("patched") or 0),
        "warnings": warnings,
        "pending_sync": not done,
        "sync": {
            "version": version,
            "state": state,
            "pending": not done,
            "failed": failed,
            "synced": int(result.get("synced") or 0),
            "skipped": int(result.get("skipped") or 0),
            "patched": int(result.get("patched") or 0),
            "warnings": warnings[:5],
        },
    }
ACTION_OVERWRITE = "overwrite"
ACTION_MERGE_SOLUTION = "merge_solution"
DERIVED_ACTIONS = (ACTION_OVERWRITE, ACTION_MERGE_SOLUTION)
def duplicate_report(pending_id: str, provider_id: str) -> dict[str, Any]:
    '入库前的后台查重：主库里的同题 / 高度相似题，连同**两侧完整文档**一起回。'
    item = get_pending(pending_id)
    document = copy.deepcopy(item.get("question") or {})
    report = similarity_report(provider_id, document, item.get("assets") or [])
    report["pending_id"] = pending_id
    report["batch_id"] = str(item.get("batch_id") or "")
    report["incoming"] = document
    report["existing"] = {}
    existing_id = str(report.get("existing_id") or "")
    if existing_id:
        try:
            report["existing"] = backend_client.call("bank.provider", "get_question", existing_id)
        except BankError:
            report["existing_missing"] = True
    return report
def _refuse_different_answer(provider_id: str, existing_id: str,
                             document: dict[str, Any]) -> None:
    """答案不同就拦：覆盖等于拿错答案盖掉对答案，合并等于把两套矛盾的解法并进一道题。"""
    try:
        current = backend_client.call("bank.provider", "get_question", existing_id)
    except BankError:
        return
    if answer_mismatch(current.get("answer"), document.get("answer")) is not True:
        return
    raise PendingDuplicateAnswer(
        f"主库那道题（{existing_id}）的答案与这一条不同：覆盖会拿这边的答案盖掉那边的，"
        "合并会把两套互相矛盾的解法并进同一道题。请先核对答案，或放弃存入回池子里改。",
        existing_id,
        existing=answer_key(current.get("answer")),
        incoming=answer_key(document.get("answer")),
    )
def _merge_solution(pending_id: str, provider_id: str, existing_id: str,
                    document: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    '合并为解析二：主库那道题**一字不动**，只把池子里这条的解析并成下一段解法。'
    from ..ingest.intake import solution_fields
    from ..ingest.answer_extract import solution_text
    body = solution_text(document)
    if not body:
        raise PendingError("这一条没有解析，没有能并成「解法二」的内容")
    mapping = move_assets_to_uploads(item.get("assets") or [], pending_id)
    try:
        rewrite_asset_uris(document, mapping)
        current = backend_client.call("bank.provider", "get_question", existing_id)
        structured = solution_fields.add_solutions(current, document)
        if structured is not None:
            patch, ordinal = structured
            question = backend_client.call(
                "bank.provider", "update_question", existing_id, patch)
        else:
            base = str(current.get("solution") or "")
            ordinal = str(base).count("**解法") + 1
            merged = bank_dedupe.append_solution(
                base, str(document.get("solution") or ""), ordinal)
            question = backend_client.call(
                "bank.provider", "update_question", existing_id, {"solution": merged})
    except BaseException:
        restore_assets(mapping)
        raise
    finished = finish_pending(item, pending_id, existing_id)
    return {
        "pending_id": pending_id,
        "question_id": existing_id,
        "created": False,
        "overwritten": False,
        "merged_solution": True,
        "solution_ordinal": ordinal,
        "batch": finished,
        "question": question,
    }
def _refuse_placeholders(document: dict[str, Any]) -> None:
    """占位符判定只留池子那一份，这里只负责在入库前拦下。"""
    from .pool.service import _placeholder_hits
    hits = _placeholder_hits(document or {})
    if hits:
        raise PendingError(
            "题面还有未清占位符：" + "、".join(hits) + "；请补全后再通过。")
def approve(pending_id: str, provider_id: str, *, force: bool = False,
            action: str = "", engine: bool = False,
            document: dict[str, Any] | None = None) -> dict[str, Any]:
    '审核通过（**存入主库**）：``p_`` 转 ``q_`` 落进主库，配图搬进 ``uploads/``。'
    choice = str(action or "").strip().lower()
    if choice and choice not in DERIVED_ACTIONS:
        raise PendingError(f"不认识的入库动作：{action}（只收 overwrite / merge_solution）")
    overwrite = bool(force) or choice == ACTION_OVERWRITE
    merge = choice == ACTION_MERGE_SOLUTION
    item = get_pending(pending_id)
    if engine:
        from .batch.engine import approve_engine
        _refuse_placeholders(document if isinstance(document, dict)
                             else item.get("question") or {})
        return approve_engine(pending_id, item, document)
    assets = item.get("assets") or []
    document = copy.deepcopy(item["question"])
    document = ensure_contract_defaults(document)
    from .meta import workspace_globals
    workspace_globals.inherit_subject(document)
    document = attach_batch_source(document, item.get("batch_id"))
    document.pop("id", None)
    _refuse_placeholders(document)
    existing = find_duplicate(provider_id, document, assets)
    if existing and not overwrite and not merge:
        raise PendingDuplicate(
            f"主库已有该题（{existing}），可返回修改或强行覆盖。", existing
        )
    if existing:
        _refuse_different_answer(provider_id, existing, document)
    if existing and merge:
        return _merge_solution(pending_id, provider_id, existing, document, item)
    mapping = move_assets_to_uploads(assets, pending_id)
    rewrite_asset_uris(document, mapping)
    sync_dictionary_schools(provider_id, document)
    try:
        if existing:
            patch = {
                key: document[key]
                for key in ("stem", "options", "answer", "solution", "solutions", "type",
                            "difficulty", "grade", "taxonomy", "tags", "source", "images")
                if key in document
            }
            question = backend_client.call("bank.provider", "update_question", existing, patch)
            created = False
        else:
            question = backend_client.call("bank.provider", "create_question", document)
            created = True
    except BaseException:
        restore_assets(mapping)
        raise
    finished = finish_pending(item, pending_id, str(question.get("id") or ""))
    return {
        "pending_id": pending_id,
        "question_id": question.get("id") or "",
        "created": created,
        "overwritten": bool(existing) and not created,
        "merged_solution": False,
        "batch": finished,
        "question": question,
    }
def delete_pending(pending_id: str) -> dict[str, Any]:
    '彻底删除（**彻底删除**）：这一条连同它的配图从中转站消失，主库一个字节都不碰。'
    item = get_pending(pending_id)
    batch_id = str(item.get("batch_id") or "")
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM pending_questions WHERE id = ?", (pending_id,))
        row = batch_row(con, batch_id)
        if row is not None:
            con.execute(
                "UPDATE batches SET total = MAX(total - 1, 0), updated_at = ?"
                " WHERE batch_id = ?",
                (questions.now_iso(), batch_id),
            )
        refresh_batch(con, batch_id)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    drop_assets(item.get("assets") or [])
    finished = _settle_batch(batch_id)
    return {"pending_id": pending_id, "deleted": True, "batch": finished}
_APPROVE_JOBS: dict[str, dict[str, Any]] = {}
_APPROVE_JOB_LOCK = threading.Lock()
def _approve_job_snapshot(batch_id: str) -> dict[str, Any]:
    with _APPROVE_JOB_LOCK:
        job = _APPROVE_JOBS.get(batch_id)
        if not job:
            return {"batch_id": batch_id, "status": "idle", "total": 0, "done": 0,
                    "stored": 0, "failed": 0, "errors": [], "started_at": "",
                    "finished_at": ""}
        snapshot = dict(job)
        snapshot["errors"] = [dict(item) for item in job.get("errors") or []]
        return snapshot
def approve_job_status(batch_id: Any) -> dict[str, Any]:
    """查询某批后台整批入库的进度；没有跑过返回 status=idle。"""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingError("批次编号不合法")
    return _approve_job_snapshot(text)
def _run_approve_job(batch_id: str, provider_id: str, pending_ids: list[str],
                     job: dict[str, Any]) -> None:
    for pending_id in pending_ids:
        error_text = ""
        try:
            approve(pending_id, provider_id, engine=True)
        except Exception as exc:  # noqa: BLE001 - 单题失败不拖垮整批，如实记账
            error_text = str(exc) or type(exc).__name__
        with _APPROVE_JOB_LOCK:
            job["done"] = int(job.get("done") or 0) + 1
            if error_text:
                job["failed"] = int(job.get("failed") or 0) + 1
                errors = job.setdefault("errors", [])
                if len(errors) < 20:
                    errors.append({"pending_id": pending_id,
                                   "message": error_text[:300]})
            else:
                job["stored"] = int(job.get("stored") or 0) + 1
    with _APPROVE_JOB_LOCK:
        job["status"] = "done"
        job["finished_at"] = questions.now_iso()
def start_approve_all(batch_id: Any, provider_id: str) -> dict[str, Any]:
    '把这一批当前待审题交给后台线程逐题存入主库，立刻回进度快照。'
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    with _APPROVE_JOB_LOCK:
        current = _APPROVE_JOBS.get(text)
        if current and current.get("status") == "running":
            snapshot = dict(current)
            snapshot["errors"] = [dict(item) for item in current.get("errors") or []]
            return snapshot
    con = connect()
    try:
        if batch_row(con, text) is None:
            raise PendingNotFound("中转站里没有这个批次")
        rows = con.execute(
            "SELECT id FROM pending_questions WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (text,),
        ).fetchall()
    finally:
        con.close()
    pending_ids = [str(row["id"]) for row in rows]
    now = questions.now_iso()
    job: dict[str, Any] = {
        "batch_id": text, "status": "running" if pending_ids else "done",
        "total": len(pending_ids), "done": 0, "stored": 0, "failed": 0,
        "errors": [], "started_at": now, "finished_at": "" if pending_ids else now,
    }
    if pending_ids:
        with _APPROVE_JOB_LOCK:
            _APPROVE_JOBS[text] = job
        threading.Thread(
            target=_run_approve_job,
            args=(text, str(provider_id or ""), pending_ids, job),
            name="jzo-approve-%s" % text, daemon=True,
        ).start()
    else:
        with _APPROVE_JOB_LOCK:
            _APPROVE_JOBS[text] = job
    return _approve_job_snapshot(text)
