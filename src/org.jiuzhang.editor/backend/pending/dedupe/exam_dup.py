"""试卷级内容查重：不同文件字节的同一套试卷（扫描版 vs 文本层 PDF、微信重压缩）。

文件级查重（sha256）只能认字节完全相同的文件；同一套卷换了格式或编码，
字节就变了。本模块在题目落池之后，按**题目内容指纹**判断这一批是否就是
已经录过（或正在录）的那套试卷：

- 参考面：主库已有题目（``bank_rows_snapshot``）＋ 更早建立的其它批次；
- 命中判据：同一题型下题干/选项归一全等，或骨架高度相似且公式签名/数字序列一致；
- 整卷阈值：可用题目数 ≥ 2，命中数 ≥ 2 且命中比例 ≥ 80%；
- 判定结果写进批次 ``route_json["exam_duplicate"]``（不新增表结构）。

默认策略（用户 2026-12-15 拍板）：判为同一套试卷的批次**默认拦下，不再重复录入**；
老师确需重录时，在批次卡片点【仍要录入】显式解除拦截（``force_batch``）。
"""
from __future__ import annotations

import logging
from typing import Any

from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk import dedupe as bank_dedupe
from jzo_plugin_sdk import wire
from ...questions import store as questions
from ..batch.batches import batch_row, read_route
from ..db import BATCH_ID_RE, PendingError, PendingNotFound, connect

_LOGGER = logging.getLogger(__name__)

EXAM_DUP_KEY = "exam_duplicate"
MIN_QUESTIONS = 2       # 少于两题的小批次不做整卷判定，避免单题误伤
MIN_MATCH = 2
RATIO_NUM, RATIO_DEN = 4, 5   # 命中比例门槛：80%
PLACEHOLDER_MARKS = ("正在解析", "待识别", "待切题", "【待", "待补")
VERY_SIMILAR = bank_dedupe.SKELETON_LEVELS["very_similar"]
FAIRLY_SIMILAR = bank_dedupe.SKELETON_LEVELS["fairly_similar"]


def _entry(document: Any) -> dict[str, Any] | None:
    """题目文档 → 内容比对条目；占位题/空题干返回 None。"""
    if not isinstance(document, dict):
        return None
    stem = str(document.get("stem") or "").strip()
    if not stem or any(mark in stem for mark in PLACEHOLDER_MARKS):
        return None
    surface = bank_dedupe.surface_text(stem, document.get("options"))
    norm = bank_dedupe.normalize_text(surface)
    if len(norm) < 2:
        return None
    return {
        "type": str(document.get("type") or ""),
        "surface": surface,
        "norm": norm,
        "skeleton": bank_dedupe.skeleton(surface),
        "signature": bank_dedupe.formula_signature(surface),
        "numbers": list(bank_dedupe.number_sequence(surface)),
    }


def _row_entry(row: Any) -> dict[str, Any] | None:
    """主库快照行 → 内容比对条目（只认带 stem/options 的轻行）。"""
    if not isinstance(row, dict) and not hasattr(row, "keys"):
        return None
    try:
        stem = row["stem"]
        options = row["options"] if "options" in row.keys() else []
        qtype = row["type"] if "type" in row.keys() else ""
    except (KeyError, IndexError, TypeError):
        return None
    return _entry({"stem": stem, "options": options, "type": qtype})


def _pair_matches(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """同一题型下两条题面是否同一道题（宁严勿滥，防换数孪生题误判）。"""
    if left["type"] != right["type"]:
        return False
    if left["norm"] == right["norm"]:
        return True
    left_sk, right_sk = left["skeleton"], right["skeleton"]
    if not left_sk or not right_sk:
        return False
    shorter, longer = sorted((len(left["norm"]), len(right["norm"])))
    if longer and shorter / longer < 0.5:
        return False
    ratio = bank_dedupe.text_similarity(left_sk, right_sk)
    if ratio < FAIRLY_SIMILAR:
        return False
    has_formula = bool(left["signature"] or right["signature"])
    if has_formula:
        if left["signature"] != right["signature"]:
            return False
        return ratio >= VERY_SIMILAR
    if not bank_dedupe.number_sequence_equal(left["numbers"], right["numbers"]):
        return False
    return ratio >= 0.9


class _RefIndex:
    """按题型分桶的参考题索引：先比归一全等，再逐条比骨架/签名/数字。"""

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self.by_type: dict[str, dict[str, Any]] = {}
        for entry in entries:
            if entry is None:
                continue
            bucket = self.by_type.setdefault(entry["type"], {"norms": set(), "items": []})
            bucket["norms"].add(entry["norm"])
            bucket["items"].append(entry)

    def matches(self, entry: dict[str, Any]) -> bool:
        bucket = self.by_type.get(entry["type"])
        if not bucket:
            return False
        if entry["norm"] in bucket["norms"]:
            return True
        for ref in bucket["items"]:
            if _pair_matches(entry, ref):
                return True
        return False


def _documents_of(con: Any, batch_id: str) -> list[dict[str, Any]]:
    rows = con.execute(
        "SELECT doc_json FROM pending_questions WHERE batch_id = ? ORDER BY seq ASC, id ASC",
        (batch_id,),
    ).fetchall()
    documents: list[dict[str, Any]] = []
    for row in rows:
        try:
            value = wire.loads(row["doc_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            documents.append(value)
    return documents


def _bank_entries() -> list[dict[str, Any]]:
    """主库全量题目快照 → 比对条目；主库不可用时返回空表（不阻断识别落池）。"""
    try:
        rows = backend_client.call("bank.provider", "bank_rows_snapshot")
    except Exception as exc:  # noqa: BLE001 - 查重旁路失败不拦录题
        _LOGGER.warning("试卷查重读主库快照失败，本轮只比其它批次：%r", exc)
        return []
    entries: list[dict[str, Any]] = []
    for row in rows or []:
        entries.append(_row_entry(row))
    return [item for item in entries if item is not None]


def _prior_batch_ids(con: Any, batch_id: str, created_at: str) -> list[str]:
    """比当前批次更早建立的其它批次（同一时间按批次号升序论先后）。"""
    rows = con.execute(
        "SELECT batch_id, created_at FROM batches WHERE batch_id != ?"
        " ORDER BY created_at ASC, batch_id ASC",
        (batch_id,),
    ).fetchall()
    key = (str(created_at or ""), str(batch_id))
    return [str(row["batch_id"]) for row in rows
            if (str(row["created_at"] or ""), str(row["batch_id"])) < key]


def _store(batch_id: str, info: dict[str, Any]) -> None:
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = batch_row(con, batch_id)
        if row is None:
            con.rollback()
            return
        route = read_route(row)
        route[EXAM_DUP_KEY] = info
        con.execute(
            "UPDATE batches SET route_json = ? WHERE batch_id = ?",
            (wire.dumps(route, ensure_ascii=False, separators=(",", ":")), batch_id),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def _should_block(matched: int, total: int) -> bool:
    return (total >= MIN_QUESTIONS and matched >= MIN_MATCH
            and matched * RATIO_DEN >= total * RATIO_NUM)


def check_batch_exam_duplicate(batch_id: Any, *, rescan: bool = False) -> dict[str, Any] | None:
    """算一批的试卷级内容查重结论并记到批次 route_json；返回结论或 None。

    只对带原文件名的导入批次生效（手写草稿不算一套试卷）。已有结论且未要求
    重算时直接复用（老师已点【仍要录入】的 ``forced`` 也原样保留）。
    """
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return None
    con = connect()
    try:
        row = batch_row(con, text)
        if row is None:
            return None
        if not str(row["source_name"] or "").strip():
            return None
        route = read_route(row)
        existing = route.get(EXAM_DUP_KEY)
        if isinstance(existing, dict) and not rescan:
            return existing
        created_at = str(row["created_at"] or "")
        own_docs = _documents_of(con, text)
        own_entries = [item for item in (_entry(doc) for doc in own_docs) if item is not None]
        if len(own_entries) < MIN_QUESTIONS:
            # 占位题还没换成真题（如扫描卷待切/识别未完成）时不落缓存结论，
            # 等题目真的到齐后再算，避免把「暂时没题」误存成「不是重复卷」。
            return {
                "duplicate": False, "matched": 0, "total": len(own_entries),
                "ratio": 0.0, "main_matched": 0,
                "prior_batch_id": "", "source": "", "forced": False,
                "checked_at": questions.now_iso(),
            }
        main_index = _RefIndex(_bank_entries())
        main_matched = sum(1 for entry in own_entries if main_index.matches(entry))
        best_peer_id = ""
        best_peer_matched = 0
        for peer_id in _prior_batch_ids(con, text, created_at):
            peer_entries = [item for item in (_entry(doc) for doc in _documents_of(con, peer_id))
                            if item is not None]
            if not peer_entries:
                continue
            peer_index = _RefIndex(peer_entries)
            matched = sum(1 for entry in own_entries if peer_index.matches(entry))
            if matched > best_peer_matched:
                best_peer_matched = matched
                best_peer_id = peer_id
    finally:
        con.close()

    total = len(own_entries)
    main_dup = _should_block(main_matched, total)
    peer_dup = _should_block(best_peer_matched, total)
    keep_forced = bool(isinstance(existing, dict) and existing.get("forced"))
    if main_dup or peer_dup:
        if peer_dup and (not main_dup or best_peer_matched >= main_matched):
            source, matched, prior = "prior_batch", best_peer_matched, best_peer_id
        else:
            source, matched, prior = "main", main_matched, ""
        info = {
            "duplicate": True,
            "matched": int(matched),
            "total": int(total),
            "ratio": round(matched / total, 3) if total else 0.0,
            "main_matched": int(main_matched),
            "prior_batch_id": prior,
            "prior_matched": int(best_peer_matched),
            "source": source,
            "forced": keep_forced,
            "checked_at": questions.now_iso(),
        }
    else:
        info = {
            "duplicate": False,
            "matched": int(max(main_matched, best_peer_matched)),
            "total": int(total),
            "ratio": round(max(main_matched, best_peer_matched) / total, 3) if total else 0.0,
            "main_matched": int(main_matched),
            "prior_batch_id": "",
            "prior_matched": 0,
            "source": "",
            "forced": False,
            "checked_at": questions.now_iso(),
        }
    _store(text, info)
    return info


def block_message(info: dict[str, Any]) -> str:
    matched = int(info.get("matched") or 0)
    total = int(info.get("total") or 0)
    prior = str(info.get("prior_batch_id") or "")
    if prior:
        return (f"这套试卷已经录过（批次 {prior}，命中 {matched}/{total} 道相同题目），"
                "默认不再重复录入；确需录入请在批次卡片点【仍要录入】。")
    return (f"这套试卷已经录过（主库已有 {int(info.get('main_matched') or matched)}/{total} 道相同题目），"
            "默认不再重复录入；确需录入请在批次卡片点【仍要录入】。")


def guard_approve(item: dict[str, Any]) -> None:
    """存入主库前的整卷闸门：判为已录过且未确认强制 → 拒收。"""
    batch_id = str(item.get("batch_id") or "")
    if not batch_id:
        return
    info = check_batch_exam_duplicate(batch_id)
    if isinstance(info, dict) and info.get("duplicate") and not info.get("forced"):
        raise PendingError(block_message(info))


def force_batch(batch_id: Any) -> dict[str, Any]:
    """【仍要录入】：显式解除这一批的整卷查重拦截。"""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = batch_row(con, text)
        if row is None:
            con.rollback()
            raise PendingNotFound("中转站里没有这个批次")
        route = read_route(row)
        info = route.get(EXAM_DUP_KEY)
        if not isinstance(info, dict) or not info.get("duplicate"):
            con.rollback()
            raise PendingError("这一批没有需要确认的试卷查重拦截")
        info = dict(info)
        info["forced"] = True
        info["forced_at"] = questions.now_iso()
        route[EXAM_DUP_KEY] = info
        con.execute(
            "UPDATE batches SET route_json = ?, updated_at = ? WHERE batch_id = ?",
            (wire.dumps(route, ensure_ascii=False, separators=(",", ":")),
             questions.now_iso(), text),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"batch_id": text, "forced": True, "exam_duplicate": info}


__all__ = ["EXAM_DUP_KEY", "block_message", "check_batch_exam_duplicate",
           "force_batch", "guard_approve"]
