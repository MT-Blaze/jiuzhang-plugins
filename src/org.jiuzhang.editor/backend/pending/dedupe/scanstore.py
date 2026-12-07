"""初查结论的落库层（自 engine 拆出，任务卡「查重加分批读」）。

**为什么单独一个文件**：分批扫描接进来之后，engine 同时要管「编排（取池内行、跑一轮、
发布缓存）」和「两张表的读写（dedupe_scans 的进度/结论 + dedupe_findings 的候选摘要）」，
一超过 1000 行就得按兄弟文件拆开（铁律四：>1000 行必须拆）。本模块只管**读写与口径**，
不判重、不扫库、不看进程内缓存。

**边界**：
- 只被 pending.dedupe.engine 与 pending.pool.service 调用；名字在 engine 原位 re-export，
  外部照旧用 dedupe.<名字>；
- 表结构一个字没动：进度与游标全部挤进 dedupe_scans 现有列（status='running' +
  message 里的 cursor 尾巴），不新开表、不加列（任务卡禁止改 schema）；
- 结论与候选摘要是两张表的事，跨表拼装（账目 + findings）在 Python 层完成，不写 JOIN。

**进程内状态**：``_active_scans`` 记录「此刻真有线程在扫哪几批」——running 行只有在集合里
才算真在跑，否则读作 interrupted（上次被 kill 留下的检查点）。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from jzo_plugin_sdk import wire
from jzo_plugin_sdk import dedupe as bank_dedupe
from ...questions import store as questions
from ..db import connect
from .compare import LEVEL_LABELS_TEXT

# 进程内正在扫的批次：running 行只有在这里才算「真在扫」，否则是上次被 kill 留下的检查点。
_active_scans: set[str] = set()
_active_lock = threading.Lock()


def _write_scan_rows(con: Any, batch_id: str, state: dict[str, Any],
                     candidates: list[dict[str, Any]]) -> bool:
    """在**给定连接**里落初查结论：不 commit、不 close——调用方说了算。

    这是抽走事务要用的那一半（军令 #32 · S6 缺陷 2 收口）：「写池行＋删待审行＋
    刷新批次账目＋落 ``done``」必须一次提交同时对外可见，所以这几条 SQL 得跟着
    ``pool.admit_from_scan`` 那把 ``BEGIN IMMEDIATE`` 走，而不是等它提交完
    再另起连接补写——那正是「池里已经有题、卡片还说全在待审」这一拍的来源。

    回 ``True`` 表示真的写了这一代；被世代号挡下（库里已有更晚发起的结论）回 ``False``。
    """
    stored = con.execute("SELECT generation FROM dedupe_scans WHERE batch_id = ?",
                         (batch_id,)).fetchone()
    if stored is not None and int(stored["generation"] or 0) > int(state.get("seq") or 0):
        return False
    con.execute(
        "INSERT OR REPLACE INTO dedupe_scans (batch_id, provider_id, status, scanned,"
        " redundant, batch_redundant, bank_redundant, main_scanned, tier, truncated,"
        " code, retryable, message, finished_at, generation)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (batch_id, str(state.get("provider_id") or ""), str(state["status"]),
         int(state.get("scanned") or 0), int(state.get("redundant") or 0),
         int(state.get("batch_redundant") or 0), int(state.get("bank_redundant") or 0),
         int(state.get("main_scanned") or 0), str(state.get("tier") or bank_dedupe.DEFAULT_TIER),
         1 if state.get("truncated") else 0, str(state.get("code") or ""),
         1 if state.get("retryable") else 0, str(state.get("message") or ""),
         str(state.get("at") or questions.now_iso()),
         int(state.get("seq") or 0)))
    # 抹账只发生在「这一代要重写 findings」的时候（G2·S1）：``failed`` 态不动旧行——
    # 一次重扫失败就把上一轮已存的 findings 抹平，卡片与琥珀灯会同时断账（判据 3.3/3.4）。
    # 幂等口径定死为：**同一批的 findings 只由最新一代 done 拥有**，done 重扫整批替换、
    # 连扫两次同一数据行数不翻倍；failed／非 done 只更新 ``dedupe_scans`` 那一行。
    if state["status"] == "running":
        # 分批扫描的**检查点**：进度行与当前候选摘要一起写。读者不会把它当结论
        # （``_load_scan`` 只在 done 时回候选），但它是「kill 之后接着扫」的那份游标。
        _replace_findings(con, batch_id, candidates,
                          str(state.get("at") or questions.now_iso()))
        return True
    if state["status"] != "done":
        return True
    _replace_findings(con, batch_id, candidates,
                      str(state.get("at") or questions.now_iso()))
    return True


def _replace_findings(con: Any, batch_id: str, candidates: list[dict[str, Any]],
                      created_at: str) -> None:
    """整批替换这一批的 findings（幂等）：done 重扫不翻倍、running 检查点不累加。"""
    con.execute("DELETE FROM dedupe_findings WHERE batch_id = ?", (batch_id,))
    for item in candidates:
        con.execute(
            "INSERT OR REPLACE INTO dedupe_findings (batch_id, item_id, reason,"
            " keep_id, existing_id, level, percent, similarity, fingerprint,"
            " signals_json, peer_batch_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (batch_id, str(item["item_id"]), str(item["reason"]),
             str(item.get("keep_id") or ""), str(item.get("existing_id") or ""),
             str(item["level"]), int(item.get("percent") or 0),
             float(item.get("similarity") or 0.0),
             str(item.get("fingerprint") or ""),
             wire.dumps(item.get("signals") or [], ensure_ascii=False),
             str(item.get("peer_batch_id") or ""),
             created_at))


def persist_scan_in_txn(con: Any, batch_id: str, state: dict[str, Any]) -> bool:
    """给抽走事务用的挂点：把本轮结论写进调用方那条事务里（判据 3.3／3.5）。

    只在结论是 ``done``／``failed`` 时写；写了回 ``True``，让 ``_publish_scan``
    知道库里已经有这一代、不必再补一次（补了就是把同一份账写两遍，还多出一次可见翻转）。
    """
    if not isinstance(state, dict) or str(state.get("status") or "") not in ("done", "failed"):
        return False
    return _write_scan_rows(con, str(batch_id or ""), state,
                            list(state.get("candidates") or []))


def _persist_scan(batch_id: str, state: dict[str, Any], candidates: list[dict[str, Any]]) -> None:
    """把一次初查的结论写进 ``dedupe_scans`` + ``dedupe_findings``（判据 3.3）。

    世代号比库里那条大才写：两个后台线程同时在扫（重启后立刻又入题）时，
    落库顺序可能和发起顺序相反，旧代不能盖新代——与进程内缓存同一规矩。
    写失败只记日志、不改内存结论：初查是显形增强，绝不让它把导入牵连坏。

    同步入口（``admit=False``）走这一条自开连接；后台抽走链的结论由
    :func:`persist_scan_in_txn` 随池行一并提交，不再经过这里。
    """
    con = connect()
    try:
        _write_scan_rows(con, batch_id, state, candidates)
        con.commit()
    finally:
        con.close()


# ---------------------------------------------------------------- 进度文案
# 进度与游标**没有新表可用**（任务卡禁止改 schema）：全部住 dedupe_scans 现有列——
# status='running'、main_scanned=已扫行数、scanned=池内实读行数、三个冗余计数照写、
# message 里放一句人话 + 一段 cursor=... 的机器可读尾巴（游标只从这段读回，不猜中文）。
# 被 kill 之后重启，engine._resume_point 就从这段尾巴把页码与题号接回来。

_PROGRESS_MARK = "｜cursor="
_PROGRESS_FIELDS = ("page", "done", "total", "batch", "batches", "compared")


def _progress_message(snapshot: dict[str, Any]) -> str:
    """一页扫完写成的那句进度：前半给人看，cursor= 之后给续扫读。"""
    done = int(snapshot.get("done") or 0)
    total = int(snapshot.get("total") or 0)
    batch = int(snapshot.get("batch") or 0)
    batches = int(snapshot.get("batches") or 0)
    cursor = snapshot.get("cursor") or {}
    head = "扫描中：已完成 %d/%d 行（第 %d/%d 批）" % (done, total, batch, batches)
    payload = ";".join((
        "page=%d" % int(cursor.get("page") or 0),
        "id=%s" % str(cursor.get("id") or ""),
        "done=%d" % done,
        "total=%d" % total,
        "batch=%d" % batch,
        "batches=%d" % batches,
        "compared=%d" % int(snapshot.get("compared") or 0),
    ))
    return head + _PROGRESS_MARK + payload


def _parse_progress(message: Any) -> dict[str, Any]:
    """_progress_message 的逆操作：拿回页码、题号、已扫/总数与比较计数。"""
    text = str(message or "")
    out: dict[str, Any] = {"page": 0, "id": "", "done": 0, "total": 0,
                           "batch": 0, "batches": 0, "compared": 0}
    index = text.find(_PROGRESS_MARK)
    if index < 0:
        return out
    out["message"] = text[:index]
    for chunk in text[index + len(_PROGRESS_MARK):].split(";"):
        name, _, value = chunk.partition("=")
        name = name.strip()
        if name in _PROGRESS_FIELDS:
            try:
                out[name] = int(value)
            except (TypeError, ValueError):
                continue
        elif name == "id":
            out["id"] = value.strip()
    return out


def _load_scan(batch_id: str, con: Any = None) -> dict[str, Any] | None:
    """重启后回读初查结论；库里没有这一批就是真没扫过（``None`` → ``pending``）。

    ``con`` 传入时**只用这条连接**、既不自开也不关（G5）：批次卡片要在同一条读事务里
    把「结论＋待审数＋池内数」一次读齐，结论另开一条连接就会读到比计数更新的一代。
    """
    own = con is None
    if own:
        con = connect()
    try:
        row = con.execute("SELECT * FROM dedupe_scans WHERE batch_id = ?",
                          (batch_id,)).fetchone()
        if row is None:
            return None
        state: dict[str, Any] = {
            "status": str(row["status"]),
            "provider_id": str(row["provider_id"]),
            "tier": str(row["tier"] or bank_dedupe.DEFAULT_TIER),
            "truncated": bool(row["truncated"]),
            "at": str(row["finished_at"]),
            "seq": int(row["generation"] or 0),
        }
        if state["status"] == "running":
            # 分批扫描的检查点：报进度（done/total、第几批、游标），**不报结论**。
            # 真在扫（进程内有这一批）就是 running；否则这行是上次被 kill 留下的，
            # 读作 interrupted——两者都不给候选，抽走那条链只认 done。
            progress = _parse_progress(row["message"])
            with _active_lock:
                active = batch_id in _active_scans
            if not active:
                state["status"] = "interrupted"
            state["progress"] = progress
            if row["message"]:
                state["message"] = str(row["message"])
            state["candidates"] = []
            return state
        if state["status"] != "done":
            # 失败态只回失败态该有的键：把「0 条重复」的账目一起带回去，
            # 读的人就分不清「扫过没重复」和「压根没扫成」（判据 3.4）。
            if row["code"]:
                state["code"] = str(row["code"])
                state["retryable"] = bool(row["retryable"])
            if row["message"]:
                state["message"] = str(row["message"])
            state["candidates"] = []
            return state
        state.update({
            "scanned": int(row["scanned"] or 0),
            "redundant": int(row["redundant"] or 0),
            "batch_redundant": int(row["batch_redundant"] or 0),
            "bank_redundant": int(row["bank_redundant"] or 0),
            "main_scanned": int(row["main_scanned"] or 0),
        })
        # 与 ``collect_candidates`` 的成序**完全一致**（题号优先，再按档位）：
        # 重启前后是同一份账，差别只在内存里还是库里。
        candidates = _read_findings(con, batch_id)
        state["candidates"] = candidates
        state["candidate_count"] = len(candidates)
        # 跨批提示条数由已落盘的候选现数：不另开列，表结构少改一处就少一处对不齐。
        state["pool_redundant"] = sum(
            1 for item in candidates if str(item.get("reason") or "") == "pool")
        return state
    finally:
        if own:
            con.close()


def _read_findings(con: Any, batch_id: str) -> list[dict[str, Any]]:
    """这一批已落盘的候选摘要（任何状态都读得出来；是否可信由调用方按 status 判）。"""
    candidates: list[dict[str, Any]] = []
    for found in con.execute(
            "SELECT item_id, reason, keep_id, existing_id, level, percent,"
            " fingerprint, similarity, signals_json, peer_batch_id"
            " FROM dedupe_findings WHERE batch_id = ? ORDER BY item_id ASC",
            (batch_id,)):
        candidates.append({
            "item_id": str(found["item_id"]),
            "reason": str(found["reason"]),
            "keep_id": str(found["keep_id"] or ""),
            "existing_id": str(found["existing_id"] or ""),
            "level": str(found["level"]),
            "label": LEVEL_LABELS_TEXT.get(str(found["level"]), ""),
            "percent": int(found["percent"] or 0),
            "fingerprint": str(found["fingerprint"] or ""),
            "similarity": float(found["similarity"] or 0.0),
            # 跨批候选的对端批次号（v14）：只对 reason=pool 有意义，其余为空串。
            "peer_batch_id": str(found["peer_batch_id"] or ""),
            "signals": wire.loads(found["signals_json"] or "[]"),
        })
    candidates.sort(key=lambda item: (item["item_id"],
                                      bank_dedupe.level_rank(item["level"])))
    return candidates


def _stored_generation(batch_id: str) -> int:
    """库里这一批已落的那一代（读不到就当 0：宁可多取一个号，不许被世代闸门挡下）。"""
    try:
        con = connect()
        try:
            row = con.execute("SELECT generation FROM dedupe_scans WHERE batch_id = ?",
                              (batch_id,)).fetchone()
        finally:
            con.close()
    except Exception:  # 读不通不改变「取号」这件事：新号大一点只会更安全
        return 0
    return int(row["generation"] or 0) if row is not None else 0


def _stored_findings(batch_id: str) -> list[dict[str, Any]]:
    """扫前把上一代 findings 抄一份：扫失败时原样放回去（G2·S1 的「失败不抹账」）。"""
    con = connect()
    try:
        return _read_findings(con, batch_id)
    except Exception:  # 抄不到就不抄：失败路径本来也不许把初查拖垮
        return []
    finally:
        con.close()


def _restore_findings(batch_id: str, rows: list[dict[str, Any]]) -> None:
    """把扫前抄下的上一代 findings 放回去；放不回去只记日志。"""
    if not rows:
        return
    try:
        con = connect()
        try:
            _replace_findings(con, batch_id, rows, questions.now_iso())
            con.commit()
        finally:
            con.close()
    except Exception as error:
        logging.getLogger("uvicorn.error").warning(
            "待审批次初查失败后复原旧结论失败 batch=%s err=%r", batch_id, error)
