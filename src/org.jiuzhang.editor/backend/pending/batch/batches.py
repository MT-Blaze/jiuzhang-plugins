'中转站的批次与条目读写：``batches`` / ``pending_questions`` 两张表的账。'
from __future__ import annotations
import copy
import hashlib
import re
import threading
import time
from datetime import datetime
from typing import Any
from jzo_plugin_sdk import wire
from ...questions import store as questions
from ..db import (
    BATCH_ID_RE,
    PENDING_ID_RE,
    SOURCE_SHA256_RE,
    PendingError,
    PendingNotFound,
    connect,
    pending_db_path,
)
_LIST_CACHE_LOCK = threading.Lock()
_LIST_CACHE: dict[tuple[Any, ...], tuple[Any, Any]] = {}


def invalidate_batch_list_cache() -> None:
    '写路径落盘后清掉批次卡片内存缓存；读路径也按库文件指纹自动失效。'
    with _LIST_CACHE_LOCK:
        _LIST_CACHE.clear()


def _db_signature() -> tuple[Any, ...]:
    'pending.db（含 WAL）的文件指纹：任何提交都会改 mtime/size，缓存自然作废。'
    path = pending_db_path()
    parts: list[Any] = [str(path)]
    for suffix in ("", "-wal"):
        try:
            stat = (path.parent / (path.name + suffix)).stat()
            parts.extend((stat.st_mtime_ns, stat.st_size))
        except OSError:
            parts.extend((None, None))
    try:
        from ..meta import sync_jobs
        parts.append(sync_jobs.state_token())
    except Exception:  # noqa: BLE001
        parts.append(0)
    try:
        from ..meta import school_catalog
        parts.append(school_catalog.cache_generation())
    except Exception:  # noqa: BLE001
        parts.append("")
    return tuple(parts)


def meta_cache_key(raw_meta_json: Any) -> str:
    '展示快照缓存键：meta_json 内容 + 学校字典代号（进程启动即作废旧快照）。'
    from ..meta import school_catalog
    text = str(raw_meta_json or "{}")
    digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:32]
    return school_catalog.cache_generation() + ":" + digest


def strip_subject_meta(meta: Any) -> dict[str, Any]:
    '学科不再属于批次公共元数据：旧 meta_json 里的 subject / subject_id 读取时忽略。'
    data = dict(meta) if isinstance(meta, dict) else {}
    data.pop("subject", None)
    data.pop("subject_id", None)
    block = data.get("autofill")
    if isinstance(block, dict):
        cleaned = dict(block)
        fields = cleaned.get("fields")
        if isinstance(fields, dict) and ("subject" in fields or "subject_id" in fields):
            fields = dict(fields)
            fields.pop("subject", None)
            fields.pop("subject_id", None)
            cleaned["fields"] = fields
        if isinstance(cleaned.get("applied"), list):
            cleaned["applied"] = [item for item in cleaned["applied"]
                                  if item not in ("subject", "subject_id")]
        data["autofill"] = cleaned
    return data


def read_meta(row: sqlite3.Row) -> dict[str, Any]:
    """批次上的公共元数据；读不出来就当空对象，不猜。"""
    try:
        data = wire.loads(row["meta_json"] or "{}")
    except (TypeError, ValueError):
        return {}
    return strip_subject_meta(data) if isinstance(data, dict) else {}
def read_route(row: sqlite3.Row) -> dict[str, Any]:
    """解析路由体检；老批次或坏 JSON 一律当空对象，不猜。"""
    try:
        data = wire.loads(row["route_json"] or "{}")
    except (TypeError, ValueError, KeyError, IndexError):
        return {}
    return data if isinstance(data, dict) else {}
def route_is_running(route: Any) -> bool:
    """解析是否还在跑（与前端 ``isRouteRunning`` 同一判据）。

    老批次只有 started_at 一个键不算在跑；扫描批次刚开工时可能只有
    phase/progress 还没来得及写 done，也算在跑——这时它还没有题，但不是
    「纯图卷暂无题」的兜底状态。
    """
    if not isinstance(route, dict) or not route:
        return False
    if route.get("done") is True:
        return False
    if route.get("done") is False:
        return True
    if route.get("phase") or route.get("recognize_progress"):
        return True
    progress = route.get("progress")
    return isinstance(progress, list) and bool(progress)


def read_batch_route(batch_id: str) -> dict[str, Any]:
    """只读一个批次的解析路由（失败显性化写侧保全旧账用）；批次不在就当空对象。"""
    if not BATCH_ID_RE.match(str(batch_id or "")):
        return {}
    con = connect()
    try:
        row = batch_row(con, batch_id)
        return read_route(row) if row is not None else {}
    finally:
        con.close()
def read_approved(row: sqlite3.Row) -> list[dict[str, Any]]:
    """这一批已经进主库的题号（公共元数据后改时还要补写它们）。"""
    try:
        data = wire.loads(row["approved_json"] or "[]")
    except (TypeError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
def remember_approved(con: sqlite3.Connection, batch_id: str, question_id: str) -> None:
    '记一笔「这一批的哪道题进了主库」。'
    if not batch_id or not question_id:
        return
    row = batch_row(con, batch_id)
    if row is None:
        return
    items = read_approved(row)
    if any(str(item.get("question_id") or "") == question_id for item in items):
        return
    items.append({"question_id": question_id, "approved_at": questions.now_iso()})
    con.execute(
        "UPDATE batches SET approved_json = ? WHERE batch_id = ?",
        (wire.dumps(items[-200:], ensure_ascii=False, separators=(",", ":")), batch_id),
    )


EDITOR_BATCH_NS = "org.jiuzhang.editor"


def source_batch_slot(batch_id: Any) -> dict[str, str]:
    '把批次的溯源三件套整理成题目扩展槽：批次号 / 原文件名 / 原文件 SHA-256。'
    text = str(batch_id or "").strip()
    if not text:
        return {}
    con = connect()
    try:
        row = batch_row(con, text)
        if row is None:
            return {}
        meta = read_meta(row)
        keys = set(row.keys()) if hasattr(row, "keys") else set()
        source_name = str(row["source_name"] or "") if "source_name" in keys else ""
        sha = str(row["source_sha256"] or "") if "source_sha256" in keys else ""
    finally:
        con.close()
    file_name = str(meta.get("source_name") or source_name or "").strip()
    slot = {"source_batch_id": text}
    if file_name:
        slot["source_file_name"] = file_name[:200]
    if sha:
        slot["source_file_sha256"] = sha[:64]
    return slot


def attach_batch_source(document: dict[str, Any], batch_id: Any) -> dict[str, Any]:
    '入库文档带上批次溯源（私有扩展槽，契约根不动）；批次不在就原样返回。'
    slot = source_batch_slot(batch_id)
    if not slot:
        return document
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        extensions = {}
        document["extensions"] = extensions
    current = extensions.get(EDITOR_BATCH_NS)
    merged = dict(current) if isinstance(current, dict) else {}
    merged.update(slot)
    extensions[EDITOR_BATCH_NS] = merged
    return document
_CLIENT_ROUTE_KEYS = ("done", "phase", "note", "garbled", "progress",
                      "failures", "recognize_progress", "layout_status",
                      "markdown_questions")
_LIGHT_ROUTE_KEYS = ("done", "phase", "note", "garbled", "recognize_progress")
_BADGE_FAILURE_CODES = ("whole_missing_local_crop",)


def _route_for_client(route: dict[str, Any]) -> dict[str, Any]:
    '发给界面的 route：只留界面真正用到的几项；整卷原文与过程账留库不留包。'
    finished = route.get("done") is True or str(route.get("phase") or "") == "done"
    out: dict[str, Any] = {}
    for key in _CLIENT_ROUTE_KEYS:
        if key not in route:
            continue
        if key == "progress" and finished:
            continue
        out[key] = route[key]
    return out


def _badge_failures(route: dict[str, Any]) -> list[dict[str, Any]]:
    """列表徽标只看 error 与「缺本地图」：warn/info 流水留在单批完整路由里按需读。"""
    entries = route.get("failures")
    if not isinstance(entries, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        severity = str(entry.get("severity") or "error")
        if severity not in ("info", "warn") or str(entry.get("code") or "") in _BADGE_FAILURE_CODES:
            out.append(entry)
    return out


def _route_for_light(route: dict[str, Any]) -> dict[str, Any]:
    """列表轻量状态摘要：不整段带 failures 流水 / 布局过程账 / 整卷题号清单。"""
    out: dict[str, Any] = {}
    for key in _LIGHT_ROUTE_KEYS:
        if key not in route:
            continue
        out[key] = route[key]
    failures = _badge_failures(route)
    if failures:
        out["failures"] = failures
    return out
QUEUE_HINT_HOURS = 24
def _queued_hint(route: dict[str, Any], source_name: Any,
                 live: int, total: int, created_at: Any) -> bool:
    '建批后、解析还没开工的卡片：给前端一个「已排队」标记。'
    if route or not str(source_name or "").strip():
        return False
    if int(total or 0) and not int(live or 0):
        return False
    try:
        then = datetime.fromisoformat(str(created_at))
        now = datetime.fromisoformat(questions.now_iso())
        if (then.tzinfo is None) != (now.tzinfo is None):
            then = then.replace(tzinfo=None)
            now = now.replace(tzinfo=None)
        return (now - then).total_seconds() <= QUEUE_HINT_HOURS * 3600
    except (TypeError, ValueError):
        return False
def _row_value(row: Any, key: str, default: Any = None) -> Any:
    try:
        if key in row.keys():
            return row[key]
    except Exception:  # noqa: BLE001
        return default
    return default


def decorated_meta_of(row: Any, con: sqlite3.Connection | None = None) -> dict[str, Any]:
    '批次展示 meta：命中按 meta_json + 字典代号缓存的快照就不现查学校明细。'
    from ..meta import autofill_store, dictionary
    raw = str(_row_value(row, "meta_json", "{}") or "{}")
    cache_raw = str(_row_value(row, "meta_cache_json", "") or "")
    if cache_raw:
        try:
            cached = wire.loads(cache_raw)
        except (TypeError, ValueError):
            cached = None
        if isinstance(cached, dict) and cached.get("key") == meta_cache_key(raw) \
                and isinstance(cached.get("meta"), dict):
            return copy.deepcopy(cached["meta"])
    return dictionary.decorate_meta(autofill_store.hydrate_names(read_meta(row), con=con))


def save_decorated_meta(con: sqlite3.Connection, batch_id: str,
                        raw_meta: str, meta: dict[str, Any]) -> None:
    payload = wire.dumps({"key": meta_cache_key(raw_meta), "meta": meta},
                         ensure_ascii=False, separators=(",", ":"))
    con.execute(
        "UPDATE batches SET meta_cache_json = ? WHERE batch_id = ? AND meta_json = ?",
        (payload, batch_id, raw_meta),
    )


def store_decorated_meta(batch_id: str, raw_meta: str, meta: dict[str, Any]) -> None:
    con = connect()
    try:
        save_decorated_meta(con, batch_id, raw_meta, meta)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    invalidate_batch_list_cache()


def _light_meta_of(row: Any) -> dict[str, Any]:
    """列表轻量 meta 摘要：只留预填降级判据，不带整份公共元数据 / 学校明细。"""
    try:
        meta = read_meta(row)
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, Any] = {}
    block = meta.get("autofill") if isinstance(meta.get("autofill"), dict) else {}
    if block.get("degraded"):
        out["autofill"] = {"degraded": True}
    for key in ("region_id", "region", "school_id", "school_ids",
                "exam_level_id", "exam_level"):
        value = meta.get(key)
        if value not in (None, "", []):
            out[key] = value
    return out


def batch_card(row: sqlite3.Row, live: int,
               con: sqlite3.Connection | None = None,
               pooled_counts_map: dict[str, int] | None = None,
               *, light: bool = False) -> dict[str, Any]:
    """批次卡片：时间、编号、未审数 / 总题数，外加原文件名与公共元数据。"""
    batch_id = str(row["batch_id"])
    route = read_route(row)
    queued = _queued_hint(route, row["source_name"], live,
                          int(row["total"] or 0), row["created_at"])
    card = {
        "batch_id": batch_id,
        "label": str(row["label"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "parse_started_at": str(route.get("started_at") or ""),
        "source_backup": str(row["source_backup"] or ""),
        "source_name": str(row["source_name"] or ""),
        "meta": _light_meta_of(row) if light else decorated_meta_of(row, con=con),
        "approved_count": len(read_approved(row)),
        "total": int(row["total"] or 0),
        "pending_count": live,
        "done": live == 0,
        # 纯原卷兜底：有页图但一题都没有、解析也没在跑/没排队（老式只挂页图）。
        # B-248 这类正在整卷自动识别的扫描批次虽然 live/total 还是 0，不算「待框选」。
        "page_only": (live == 0 and int(row["total"] or 0) == 0 and bool(_page_images(row))
                      and not route_is_running(route) and not queued),
        "scan_batch": bool(row["scan_batch"]) if "scan_batch" in row.keys() else False,
        "route": _route_for_light(route) if light else _route_for_client(route),
        "queued": queued,
        "page_count": len(_page_images(row)),
    }
    try:
        from ..dedupe import engine as dedupe_engine
        pooled = None
        if pooled_counts_map is not None:
            pooled = int(pooled_counts_map.get(batch_id, 0))
        card["dedupe"] = dedupe_engine.scan_state(batch_id, pooled=pooled, con=con)
    except Exception:  # noqa: BLE001 — 初查注解查不到不影响卡片主字段
        card["dedupe"] = {"status": "pending", "pooled": 0}
    try:
        from ..meta import sync_jobs
        sync_state = sync_jobs.status(batch_id)
        if sync_state is not None:
            card["meta_sync"] = sync_state
    except Exception:  # noqa: BLE001 — 同步状态只作提示，读不到不影响卡片
        pass
    return card
def batch_list(*, light: bool = False, ids: Any = None,
               summary: bool = False) -> dict[str, Any]:
    '所有批次（卡片视图）：按库文件指纹做内存缓存，写提交后自动失效；light 只回列表摘要。'
    wanted = tuple(sorted({str(item).strip() for item in (ids or [])
                           if str(item).strip()}))
    cache_key = (bool(light), wanted, bool(summary))
    sig = _db_signature()
    with _LIST_CACHE_LOCK:
        cached = _LIST_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            return copy.deepcopy(cached[1])
    con = connect()
    try:
        con.execute("BEGIN")
        try:
            rows = con.execute("SELECT * FROM batches").fetchall()
            if wanted:
                keep = set(wanted)
                rows = [row for row in rows if str(row["batch_id"]) in keep]
            live = {str(row["batch_id"]): int(row["n"]) for row in con.execute(
                "SELECT batch_id, COUNT(*) AS n FROM pending_questions GROUP BY batch_id"
            )}
            try:
                from ..dedupe import engine as dedupe_engine
                pooled_counts_map = dedupe_engine.pooled_counts(con=con)
            except Exception:  # noqa: BLE001
                pooled_counts_map = {}
            if summary:
                cards = [
                    {"batch_id": str(row["batch_id"]),
                     "pending_count": int(live.get(str(row["batch_id"]), 0))}
                    for row in rows
                ]
            else:
                cards = [batch_card(row, live.get(str(row["batch_id"]), 0), con=con,
                                    pooled_counts_map=pooled_counts_map, light=light)
                         for row in rows]
        finally:
            con.rollback()
    finally:
        con.close()
    if summary:
        cards.sort(key=lambda card: str(card["batch_id"]))
    else:
        cards.sort(key=lambda card: (card["pending_count"] == 0 and not card["page_only"],
                                     _sort_key(card["created_at"], card["batch_id"])))
    result = {"batches": cards}
    if summary:
        result["pending_total"] = sum(int(card["pending_count"]) for card in cards)
    with _LIST_CACHE_LOCK:
        _LIST_CACHE[cache_key] = (sig, copy.deepcopy(result))
    return result


def _progress_finished(card: dict[str, Any]) -> bool:
    route = card.get("route") if isinstance(card.get("route"), dict) else {}
    return route.get("done") is True or str(route.get("phase") or "") == "done"


def batch_progress(ids: Any = None) -> dict[str, Any]:
    '进度轮询用的轻卡片：只回解析进度需要的字段，不重复传整份公共元数据。'
    wanted = {str(item) for item in (ids or []) if str(item).strip()}
    cards = batch_list()["batches"]
    keys = ("batch_id", "pending_count", "total", "done", "page_only", "queued",
            "route", "meta_sync")
    if not wanted:
        # 不带 ids 的进度汇总：只回「还在跑/排队」的批次 + 已完成批号清单，
        # 几百批排队时一次就能收齐，不再把全部历史 route 原样回传。
        active: list[dict[str, Any]] = []
        done_ids: list[str] = []
        for card in cards:
            batch_id = str(card.get("batch_id") or "")
            route = card.get("route") if isinstance(card.get("route"), dict) else {}
            if not _progress_finished(card) and (route or card.get("queued")):
                active.append({key: card[key] for key in keys if key in card})
            else:
                done_ids.append(batch_id)
        return {"batches": active, "done_ids": done_ids}
    out: list[dict[str, Any]] = []
    for card in cards:
        batch_id = str(card.get("batch_id") or "")
        if batch_id not in wanted:
            continue
        out.append({key: card[key] for key in keys if key in card})
    return {"batches": out}
def _sort_key(created_at: str, batch_id: str) -> tuple[str, str]:
    """倒序用的排序键：先看时间，时间相同再看批次号（号大的新）。"""
    return (str(created_at or ""), str(batch_id or ""))
def batch_row(con: sqlite3.Connection, batch_id: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
def _source_name_key(name: Any) -> str:
    """文件名归一：去扩展名、空白与常见的微信转发后缀（(1)/副本/小一/小二…）。"""
    text = str(name or "").strip().lower()
    text = re.sub(r"\.[a-z0-9]{1,8}$", "", text)
    text = re.sub(r"[\(\[（【]\s*(?:\d{1,3}|副本|copy|扫描版?|文字版?)\s*[\)\]）】]", "", text)
    text = re.sub(r"(?:[-_ ]?(?:副本|copy|扫描版?|文字版?|小[一二三四五六七八九十\d]))+$", "", text)
    text = re.sub(r"[\s_\-（）()【】\[\]]+", "", text)
    return text
def find_source_batch(source_sha256: Any) -> dict[str, Any] | None:
    '按原文件 sha256 找导入过的批次（文件级查重，v14）。'
    text = str(source_sha256 or "").strip().lower()
    if not SOURCE_SHA256_RE.match(text):
        return None
    con = connect()
    try:
        rows = con.execute(
            "SELECT b.batch_id, b.source_name, b.created_at, b.approved_json,"
            " (SELECT COUNT(*) FROM pending_questions q WHERE q.batch_id = b.batch_id) AS live"
            " FROM batches b WHERE b.source_sha256 = ?"
            " ORDER BY b.created_at ASC, b.batch_id ASC",
            (text,),
        ).fetchall()
    finally:
        con.close()
    if not rows:
        return None
    chosen = next((row for row in rows if int(row["live"] or 0) > 0), rows[0])
    live = int(chosen["live"] or 0)
    try:
        approved = wire.loads(chosen["approved_json"] or "[]")
    except (TypeError, ValueError):
        approved = []
    return {
        "batch_id": str(chosen["batch_id"]),
        "source_name": str(chosen["source_name"] or ""),
        "created_at": str(chosen["created_at"] or ""),
        "pending_count": live,
        "approved_count": len(approved) if isinstance(approved, list) else 0,
        "done": live == 0,
    }
def find_source_name_matches(source_name: Any) -> list[dict[str, Any]]:
    """归一文件名相同的其它批次（不同字节）。只作提示，不拦导入。"""
    key = _source_name_key(source_name)
    if len(key) < 4:
        return []
    con = connect()
    try:
        rows = con.execute(
            "SELECT b.batch_id, b.source_name, b.created_at,"
            " (SELECT COUNT(*) FROM pending_questions q WHERE q.batch_id = b.batch_id) AS live"
            " FROM batches b ORDER BY b.created_at ASC, b.batch_id ASC"
        ).fetchall()
    finally:
        con.close()
    matches: list[dict[str, Any]] = []
    for row in rows:
        if _source_name_key(row["source_name"]) != key:
            continue
        live = int(row["live"] or 0)
        matches.append({
            "batch_id": str(row["batch_id"]),
            "source_name": str(row["source_name"] or ""),
            "pending_count": live,
            "done": live == 0,
        })
    return matches
def refresh_batch(con: sqlite3.Connection, batch_id: str) -> None:
    """把批次的未审数刷成池子里的真实行数（总题数另有其账，见 save_draft）。"""
    live = int(con.execute(
        "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (batch_id,)
    ).fetchone()[0])
    row = batch_row(con, batch_id)
    if row is None:
        return
    con.execute(
        "UPDATE batches SET pending_count = ?, updated_at = ? WHERE batch_id = ?",
        (live, questions.now_iso(), batch_id),
    )
def next_seq(con: sqlite3.Connection, batch_id: str) -> int:
    '这一批的下一个次序号。'
    row = con.execute(
        "SELECT COALESCE(MAX(seq), 0) AS top FROM pending_questions WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()
    return int(row["top"] or 0) + 1
def resequence_by_question_no(batch_id: str) -> list[dict[str, Any]]:
    '按原卷题号重排这一批的 ``seq``（补建新行后调用）。'
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return []
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT id, seq, doc_json FROM pending_questions WHERE batch_id = ?"
            " ORDER BY seq ASC, id ASC", (text,)).fetchall()
        ordered: list[tuple[int, int, int, str]] = []
        for row in rows:
            try:
                document = wire.loads(row["doc_json"] or "{}")
            except (TypeError, ValueError):
                document = {}
            source = document.get("source") if isinstance(document, dict) else {}
            raw = str((source or {}).get("question_no") or "").strip()
            match = re.search(r"\d{1,3}", raw)
            number = int(match.group()) if match else 0
            ordered.append((0 if number > 0 else 1, number,
                            int(row["seq"] or 0), str(row["id"])))
        ordered.sort()
        changes: list[dict[str, Any]] = []
        for new_seq, (_has, _number, old_seq, pending_id) in enumerate(ordered, start=1):
            if new_seq == old_seq:
                continue
            con.execute(
                "UPDATE pending_questions SET seq = ? WHERE id = ? AND batch_id = ?",
                (new_seq, pending_id, text))
            changes.append({"id": pending_id, "old_seq": old_seq,
                            "new_seq": new_seq})
        if changes:
            con.execute("UPDATE batches SET updated_at = ? WHERE batch_id = ?",
                        (questions.now_iso(), text))
        con.commit()
        return changes
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
def list_batch_questions(batch_id: str) -> dict[str, Any]:
    """按批次拉取待审题目（原卷题号升序；没有题号的按录入先后稳排在后）。"""
    if not BATCH_ID_RE.match(str(batch_id or "")):
        raise PendingNotFound("批次编号不合法")
    con = connect()
    try:
        batch = batch_row(con, batch_id)
        if batch is None:
            raise PendingNotFound("中转站里没有这个批次")
        rows = con.execute(
            "SELECT id, batch_id, doc_json, assets_json, origin, created_at, updated_at, page_no"
            " FROM pending_questions WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (batch_id,),
        ).fetchall()
    finally:
        con.close()
    school_cache: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    items = [row_to_item(row, school_cache) for row in rows]
    items.sort(key=_question_order_key)
    pages = _page_images(batch)
    _backfill_region_links(pages, items)
    return {
        "batch_id": batch_id,
        "items": items,
        "page_images": pages,
        "pending_count": len(rows),
        "total": int(batch["total"] or 0),
        "scan_batch": bool(batch["scan_batch"]) if "scan_batch" in batch.keys() else False,
        "route": _route_for_client(read_route(batch)),
    }
_REGION_NO_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、]")
_DIGITS_RE = re.compile(r"\d{1,3}")
def _region_question_no(region: dict[str, Any]) -> str:
    """页框自带的题号；标签与正文都按原卷开头取，认不出就留空。"""
    for key in ("label", "text"):
        match = _REGION_NO_RE.match(str(region.get(key) or "").strip())
        if match:
            return str(int(match.group(1)))
    return ""
def _item_question_no(item: dict[str, Any]) -> str:
    """待审题自己的题号（source.question_no）；只认第一段数字。"""
    question = item.get("question")
    source = question.get("source") if isinstance(question, dict) else None
    raw = str(source.get("question_no") or "") if isinstance(source, dict) else ""
    match = _DIGITS_RE.search(raw)
    return str(int(match.group(0))) if match else ""
def _question_order_key(item: dict[str, Any]) -> tuple[int, int]:
    """原卷题号数字升序在前；无数字题号的排后（稳定排序保留录入次序）。"""
    number = _item_question_no(item)
    return (0, int(number)) if number else (1, 0)
def _backfill_region_links(pages: list[dict[str, Any]], items: list[dict[str, Any]]) -> None:
    '老批次补链：自动切图早期没把 pending_id 写回页图，框只显示「仅坐标」。'
    by_no: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        pending_id = str(item.get("id") or "")
        number = _item_question_no(item)
        if pending_id and number:
            by_no.setdefault(number, []).append(item)
    used: set[tuple[int, str]] = set()   # 同一页同一个框只补一次
    for page in pages:
        try:
            page_no = int(page.get("page") or 0)
        except (TypeError, ValueError):
            continue
        for region in page.get("regions") or []:
            if not isinstance(region, dict) or region.get("pending_id"):
                continue
            number = _region_question_no(region)
            candidates = by_no.get(number) or []
            if len(candidates) > 1:
                same_page = [item for item in candidates
                             if int(item.get("page_no") or 1) == page_no]
                if len(same_page) == 1:
                    candidates = same_page
            if len(candidates) != 1:
                continue
            pending_id = str(candidates[0].get("id") or "")
            mark = (page_no, pending_id)
            if not pending_id or mark in used:
                continue
            region["pending_id"] = pending_id
            used.add(mark)
def _page_images(row: sqlite3.Row) -> list[dict[str, Any]]:
    """批次上的原卷页面图清单；读不出来就当没有，不猜。"""
    try:
        entries = wire.loads(row["page_assets_json"] or "[]")
    except (TypeError, ValueError, IndexError):
        return []
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]
def _decorate_question_schools(document: dict[str, Any],
                               cache: dict[tuple[str, ...], list[dict[str, Any]]] | None = None) -> None:
    '读侧按 school_id/school_ids 从学校字典派生当前简称/全称；旧文本快照不许盖过字典名。'
    source = document.get("source") if isinstance(document, dict) else None
    if not isinstance(source, dict):
        return
    ids = [str(item) for item in (source.get("school_ids") or []) if str(item).strip()]
    primary_id = str(source.get("school_id") or "").strip()
    if primary_id and primary_id not in ids:
        ids.insert(0, primary_id)
    if not ids:
        return
    key = tuple(ids)
    rows = cache.get(key) if cache is not None else None
    if rows is None:
        from ..meta import dictionary
        try:
            rows = dictionary.get_schools(ids, strict=False)
        except Exception:  # noqa: BLE001 - 字典读不到就保留原快照，不影响出题
            rows = []
        if cache is not None:
            cache[key] = rows
    if not rows:
        return
    extensions = document.get("extensions") if isinstance(document.get("extensions"), dict) else {}
    slot = extensions.get("org.jiuzhang.editor") if isinstance(extensions.get("org.jiuzhang.editor"), dict) else {}
    cleared = {str(item) for item in (slot.get("cleared_fields") or [])}
    row = rows[0]
    short = str(row.get("short_name") or row.get("full_name") or "").strip()
    full = str(row.get("full_name") or row.get("short_name") or "").strip()
    if "body" not in cleared:
        if short:
            source["school"] = short
            source["body"] = short
        if full:
            source["exam_org_name"] = full
    if "region" not in cleared and not str(source.get("region") or "").strip() and row.get("region"):
        source["region"] = str(row["region"])


def row_to_item(row: sqlite3.Row,
                school_cache: dict[tuple[str, ...], list[dict[str, Any]]] | None = None
                ) -> dict[str, Any]:
    document = wire.loads(row["doc_json"])
    from ...ingest.intake import math_wrap, tables
    # 读库与落库同一口径：旧数据里还留着 Markdown 竖线表/HTML 表的，展示前换成
    # tabular（含被折成一行、行间用 || 相连的形状），渲染层只认一种写法。
    tables.convert_fields(document)
    math_wrap.apply_math_fields(document)
    _decorate_question_schools(document, school_cache)
    document["id"] = row["id"]
    if isinstance(document.get("images"), list):
        from jzo_plugin_sdk.content.tikz_render import resolve_images
        document["images"] = resolve_images(document["images"])
    assets = wire.loads(row["assets_json"]) if row["assets_json"] else []
    from ..assets import document_assets
    assets = document_assets(assets, document)
    return {
        "id": row["id"],
        "batch_id": row["batch_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "origin": row["origin"],
        "page_no": int(row["page_no"] or 1) if "page_no" in row.keys() else 1,
        "question": document,
        "assets": assets,
    }
def get_pending(pending_id: str) -> dict[str, Any]:
    """取池子里的一条；不在就是 404。"""
    if not PENDING_ID_RE.match(str(pending_id or "")):
        raise PendingNotFound("中转站编号不合法")
    con = connect()
    try:
        row = con.execute(
            "SELECT id, batch_id, doc_json, assets_json, origin, created_at, updated_at, page_no"
            " FROM pending_questions WHERE id = ?",
            (pending_id,),
        ).fetchone()
    finally:
        con.close()
    if row is None:
        raise PendingNotFound("中转站里没有这一条")
    return row_to_item(row)
def item_parts(item: Any) -> tuple[dict[str, Any], Any, str]:
    '把一条待暂存内容拆成「题目文档 + 配图清单 + 要更新的中转站号」。'
    if not isinstance(item, dict):
        raise PendingError("每一条待暂存内容都必须是对象")
    pending_id = str(item.get("pending_id") or "").strip()
    if pending_id and not PENDING_ID_RE.match(pending_id):
        raise PendingError("中转站编号不合法")
    if isinstance(item.get("question"), dict):
        return item["question"], item.get("assets"), pending_id
    return item, None, pending_id
