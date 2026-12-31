'中转站里「批次」这一层的生命周期：立批、挂原卷页图、整批删、剔重后收口。'
from __future__ import annotations
import math
from typing import Any
from jzo_plugin_sdk import wire
from ..dedupe import engine as dedupe
from ...questions import store as questions
from jzo_plugin_sdk.errors import BankError, BankNotFound
from ..assets import (backup_path, drop_assets,
                                     remove_batch_files)
from .batches import batch_card, batch_row, read_route, refresh_batch
from ..db import (
    BATCH_ID_RE,
    PENDING_ASSET_RE,
    PENDING_ASSET_URI_PREFIX,
    PENDING_ID_RE,
    PendingError,
    PendingNotFound,
    batch_label,
    connect,
    local_now,
    next_batch_id,
)
from ..meta.rules import clean_text
def _page_entries(raw: Any) -> list[dict[str, Any]] | None:
    """校验原卷页面图清单；``None`` 表示这次暂存不动现有的页图。"""
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise PendingError("页面图清单必须是数组")
    entries: list[dict[str, Any]] = []
    for index, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise PendingError("页面图的每一项都必须是对象")
        name = str(entry.get("name") or "")
        if not PENDING_ASSET_RE.match(name):
            raise PendingError("页面图文件名不合法")
        try:
            page = int(entry.get("page") or index)
        except (TypeError, ValueError) as exc:
            raise PendingError("页面图页码不合法") from exc
        clean = {"name": name, "uri": PENDING_ASSET_URI_PREFIX + name, "page": page}
        width = _page_size(entry.get("width"))
        height = _page_size(entry.get("height"))
        if width and height:
            clean["width"] = width
            clean["height"] = height
            regions = _page_regions(entry.get("regions"), width, height)
            if regions:
                clean["regions"] = regions
        entries.append(clean)
    return entries
def _page_size(raw: Any) -> float:
    """页面图边长：只收有限正数，别的当没给（前端会退回手动框选）。"""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) and 0 < value <= 100000 else 0.0
def _page_regions(raw: Any, width: float, height: float) -> list[dict[str, Any]]:
    """自动切分框清单：坐标一律夹在页面图范围内，坏条目直接丢。"""
    if not isinstance(raw, list):
        return []
    regions: list[dict[str, Any]] = []
    for item in raw[:100]:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("no") or 0)
        except (TypeError, ValueError):
            number = 0
        try:
            x = float(item.get("x"))
            y = float(item.get("y"))
            w = float(item.get("w"))
            h = float(item.get("h"))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in (x, y, w, h)):
            continue
        if w <= 0 or h <= 0 or x >= width or y >= height:
            continue
        x = max(0.0, x)
        y = max(0.0, y)
        w = min(w, width - x)
        h = min(h, height - y)
        if w < 4 or h < 4:
            continue
        region = {
            "no": number,
            "x": round(x, 1),
            "y": round(y, 1),
            "w": round(w, 1),
            "h": round(h, 1),
            "label": str(item.get("label") or "")[:64],
            "text": str(item.get("text") or "")[:1200],
        }
        pending_id = str(item.get("pending_id") or "")
        if PENDING_ID_RE.match(pending_id):
            region["pending_id"] = pending_id
        cross = item.get("cross_page")
        if isinstance(cross, dict) and isinstance(cross.get("pages"), list):
            try:
                region["cross_page"] = {
                    "pages": [int(p) for p in cross["pages"]][:2],
                    "top_box": [float(v) for v in (cross.get("top_box") or [])][:4],
                    "bottom_box": [float(v) for v in (cross.get("bottom_box") or [])][:4],
                    "seam_px": int(cross.get("seam_px") or 0),
                    "stop_kind": str(cross.get("stop_kind") or "")[:24],
                }
            except (TypeError, ValueError):
                pass
        regions.append(region)
    return regions
def _row_assets(row: Any) -> list[dict[str, Any]]:
    """行上的配图清单；读不出来就当空数组（账要清，配图清不了也不能拦住删题）。"""
    try:
        data = wire.loads(row["assets_json"] or "[]")
    except (TypeError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
def create_batch(*, source_backup: Any = "", source_name: Any = "",
                 scan: bool = False, source_sha256: Any = "") -> dict[str, Any]:
    '只立批次、不放题：PDF 在页面图渲染出来之前先要一个批次号。'
    backup_text = str(source_backup or "").strip()
    backup_path(backup_text)
    name_text = clean_text(source_name, 120)
    sha_text = str(source_sha256 or "").strip().lower()
    now = questions.now_iso()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        target_batch = next_batch_id(con)
        con.execute(
            "INSERT INTO batches"
            " (batch_id, label, created_at, updated_at, source_backup, source_name,"
            "  source_sha256, total, pending_count, assets_json, page_assets_json, scan_batch)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, '[]', '[]', ?)",
            (target_batch, batch_label(local_now()), now, now, backup_text, name_text,
             sha_text, 1 if scan else 0),
        )
        card = batch_card(batch_row(con, target_batch), 0)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"batch_id": target_batch, "batch": card, "saved_ids": [],
            "dedupe_queued": False}
def set_batch_pages(batch_id: Any, page_images: Any) -> dict[str, Any]:
    """给批次挂上原卷页面图（扫描版 PDF 的页图在识别之后才渲染完）。"""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    pages = _page_entries(page_images) or []
    now = questions.now_iso()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if batch_row(con, text) is None:
            raise PendingNotFound("中转站里没有这个批次")
        con.execute(
            "UPDATE batches SET page_assets_json = ?, updated_at = ? WHERE batch_id = ?",
            (wire.dumps(pages, ensure_ascii=False, separators=(",", ":")), now, text),
        )
        live = int(con.execute(
            "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (text,)
        ).fetchone()[0])
        card = batch_card(batch_row(con, text), live)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"batch_id": text, "batch": card, "page_images": pages}
ROUTE_STARTED_KEY = "started_at"
def _route_started_at(stored: dict[str, Any], incoming: dict[str, Any]) -> str:
    '开工时刻只钉一次：先认库里已钉的，再认本次载荷带的，都没有才用当下这一刻。'
    for source in (stored, incoming):
        value = str(source.get(ROUTE_STARTED_KEY) or "").strip()
        if value:
            return value
    return questions.now_iso()
def set_batch_route(batch_id: Any, payload: Any) -> dict[str, Any]:
    '记解析路由体检（通道 / 文本层 / 乱码）。内部探测器自己写，不接受前端输入。'
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    route = dict(payload) if isinstance(payload, dict) else {}
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = batch_row(con, text)
        if row is None:
            raise PendingNotFound("中转站里没有这个批次")
        route[ROUTE_STARTED_KEY] = _route_started_at(read_route(row), route)
        con.execute(
            "UPDATE batches SET route_json = ?, updated_at = ? WHERE batch_id = ?",
            (wire.dumps(route, ensure_ascii=False, separators=(",", ":")),
             questions.now_iso(), text),
        )
        live = int(con.execute(
            "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (text,)
        ).fetchone()[0])
        card = batch_card(batch_row(con, text), live)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"batch_id": text, "batch": card}
def delete_batch(batch_id: Any) -> dict[str, Any]:
    '彻底删除一整批：待审题、批次行、初查账与全部原卷资产一起清掉。'
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = batch_row(con, text)
        if row is None:
            raise PendingNotFound("中转站里没有这个批次")
        backup_text = str(row["source_backup"] or "")
        rows = con.execute(
            "SELECT id, assets_json FROM pending_questions WHERE batch_id = ?", (text,)
        ).fetchall()
        item_assets = [asset for one in rows for asset in _row_assets(one)]
        try:
            page_assets = wire.loads(row["page_assets_json"] or "[]")
        except (TypeError, ValueError):
            page_assets = []
        con.execute("DELETE FROM pending_questions WHERE batch_id = ?", (text,))
        con.execute("DELETE FROM dedupe_findings WHERE batch_id = ?", (text,))
        con.execute("DELETE FROM dedupe_scans WHERE batch_id = ?", (text,))
        con.execute("DELETE FROM parse_jobs WHERE batch_id = ?", (text,))
        con.execute("DELETE FROM batches WHERE batch_id = ?", (text,))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    files_failed = remove_batch_files(
        item_assets,
        [entry for entry in page_assets if isinstance(entry, dict)],
        backup_text)
    result = {
        "batch_id": text,
        "deleted": True,
        "deleted_questions": len(rows),
        "deleted_pages": len([entry for entry in page_assets if isinstance(entry, dict)]),
    }
    if files_failed:
        result["files_failed"] = files_failed
    return result
class BatchPurgeError(PendingError):
    '一键剔除被拒：带域错误码、HTTP 状态与可否重试，路由层照这三个属性翻。'
    def __init__(self, message: str, *, code: str, status: int = 400,
                 retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.retryable = retryable
def _id_text_list(raw: Any) -> list[str]:
    """把「中转站编号数组」规整成字符串列表；不是数组回 ``None``（形状错，不猜）。"""
    if not isinstance(raw, list):
        return None
    return [item.strip() if isinstance(item, str) else "" for item in raw]
def purge_batch_duplicates(batch_id: str, provider_id: str, drop_ids: Any,
                           expected_drop_ids: Any,
                           allow_empty: bool = False) -> dict[str, Any]:
    '一键剔除本批次重复题：只删 ``drop_ids`` 里那几条池内条目，主库一个字节都不碰。'
    text_batch = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text_batch):
        raise BatchPurgeError("批次编号不合法", code="batch_purge_batch_not_found", status=404)
    selected = _id_text_list(drop_ids)
    if selected is None:
        raise BatchPurgeError("drop_ids 必须是中转站编号数组",
                              code="batch_purge_bad_pending_id")
    if not selected:
        raise BatchPurgeError("drop_ids 为空：没有要剔除的条目",
                              code="batch_purge_empty_drop_ids")
    for pending_id in selected:
        if not PENDING_ID_RE.match(pending_id):
            raise BatchPurgeError(f"中转站编号不合法：{pending_id or '(空)'}",
                                  code="batch_purge_bad_pending_id")
    expected = _id_text_list(expected_drop_ids)
    if expected is None or sorted(selected) != sorted(expected):
        raise BatchPurgeError("勾选清单与回显不一致（请重新扫描后再提交）",
                              code="batch_purge_expected_mismatch_client")
    try:
        main_rows = dedupe.bank_rows_snapshot(provider_id)
    except BankNotFound as exc:
        raise BatchPurgeError(str(exc) or "题库未安装或未启用",
                              code="batch_purge_bank_not_found", status=404) from exc
    except BankError as exc:
        raise BatchPurgeError(str(exc) or "主库暂时不可用，请稍后重试",
                              code="batch_purge_bank_unavailable", retryable=True) from exc
    con = connect()
    try:
        row = batch_row(con, text_batch)
        if row is None:
            raise BatchPurgeError("中转站里没有这个批次",
                                  code="batch_purge_batch_not_found", status=404)
        source_backup = str(row["source_backup"] or "")
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT id, doc_json, assets_json, seq FROM pending_questions"
            " WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (text_batch,),
        ).fetchall()
        known = {str(item["id"]) for item in rows}
        outsiders = [pending_id for pending_id in selected if pending_id not in known]
        if outsiders:
            raise BatchPurgeError(
                "这些条目不属于本批：" + "、".join(outsiders[:5]),
                code="batch_purge_pending_not_in_batch")
        planned = dedupe.group_duplicates(rows, main_rows)
        recompute = set(planned["recompute"])
        keeps = set(planned["keep_ids"])
        kept_back = [pending_id for pending_id in selected if pending_id in keeps]
        if kept_back:
            raise BatchPurgeError(
                "勾选里含本批要保留的那一条：" + "、".join(kept_back[:5]),
                code="batch_purge_keep_selected", status=409)
        stale = [pending_id for pending_id in selected if pending_id not in recompute]
        if stale:
            raise BatchPurgeError(
                "这些条目已不再重复：" + "、".join(stale[:5]) + "，请重新扫描",
                code="batch_purge_selection_stale", status=409, retryable=True)
        if len(rows) - len(selected) == 0 and allow_empty is not True:
            raise BatchPurgeError(
                "本次会把这一批剔空（原卷副本与本批残留切图会一并删除），需要显式确认",
                code="batch_purge_empty_not_confirmed")
        assets_by_id = {str(item["id"]): _row_assets(item) for item in rows}
        deleted: list[str] = []
        skipped: list[dict[str, str]] = []
        for pending_id in sorted(selected):
            cursor = con.execute(
                "DELETE FROM pending_questions WHERE id = ? AND batch_id = ?",
                (pending_id, text_batch),
            )
            if cursor.rowcount == 1:
                deleted.append(pending_id)
            else:
                skipped.append({"id": pending_id, "why": "row_gone"})
        con.execute(
            "UPDATE batches SET total = MAX(total - ?, 0), updated_at = ? WHERE batch_id = ?",
            (len(deleted), questions.now_iso(), text_batch),
        )
        refresh_batch(con, text_batch)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    files_failed: list[dict[str, str]] = []
    for pending_id in deleted:
        files_failed.extend(drop_assets(assets_by_id.get(pending_id) or []))
    settled = _settle_batch(text_batch)
    return {
        "batch_id": text_batch,
        "deleted": deleted,
        "skipped": skipped,
        "files_failed": files_failed,
        "batch": settled,
        "settled": bool(settled),
        "backup_removed": bool(source_backup) and settled.get("done") is True,
        "new_redundant": len(recompute - set(selected)),
    }
def _settle_batch(batch_id: str) -> dict[str, Any]:
    '批次未审数归零时：物理删掉原文件副本与本批残留切图，然后回一张卡片。'
    if not batch_id:
        return {}
    con = connect()
    try:
        con.execute("BEGIN")  # G6：只读事务把这张卡片的四个读数钉在同一份快照上
        try:
            row = batch_row(con, batch_id)
            if row is None:
                return {}
            live = int(con.execute(
                "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (batch_id,)
            ).fetchone()[0])
            card = batch_card(row, live)
            assets = wire.loads(row["assets_json"] or "[]")
            page_assets = wire.loads(row["page_assets_json"] or "[]")
        finally:
            con.rollback()  # 只读事务就地收尾：本连接一行都没写
    finally:
        con.close()
    if live:
        return card
    if int(row["total"] or 0) == 0 and page_assets:
        return card
    files_failed = remove_batch_files(
        [{"name": name} for name in assets],
        [entry for entry in page_assets if isinstance(entry, dict)],
        str(row["source_backup"] or ""))
    if files_failed:
        card["cleanup_failed"] = files_failed
    return card
