"""断点续跑的两个动作：作业从原文件副本读字节；中断批次复位到初始占位态。"""
from __future__ import annotations
import logging
from typing import Any
from jzo_plugin_sdk import wire
from ..pending.assets import backup_paths, drop_assets
from ..pending.batch import batches as batches_mod
from ..pending.db import BATCH_ID_RE, connect
from ..questions import store as questions
from .intake.media import _placeholder
logger = logging.getLogger(__name__)


def load_job_source(batch_id: str, job: Any) -> tuple[bytes | None, str]:
    '''作业的原始字节：显式带的 ``data`` 优先（老作业/测试），否则读建批时落盘的原文件副本。'''
    raw = (job or {}).get("data") if isinstance(job, dict) else None
    if isinstance(raw, (bytes, bytearray)) and raw:
        return bytes(raw), ""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return None, f"批次编号不合法：{text or '(空)'}，读不到原文件副本"
    try:
        con = connect()
        try:
            row = batches_mod.batch_row(con, text)
            backup_text = str(row["source_backup"] or "") if row is not None else ""
        finally:
            con.close()
    except Exception as error:  # noqa: BLE001 - 库读不通如实报，不假装是空文件
        return None, f"批次 {text} 的原文件副本路径读不出来：{error}"
    if row is None:
        return None, f"批次 {text} 已经不在了，原文件副本无从读取"
    if not backup_text:
        return None, f"批次 {text} 没有登记原文件副本，无法解析"
    try:
        paths = backup_paths(backup_text)
    except Exception as error:  # noqa: BLE001 - 副本清单损坏按缺失处理
        return None, f"批次 {text} 的原文件副本清单损坏：{error}"
    for path in paths:
        if not path.is_file():
            continue
        try:
            return path.read_bytes(), ""
        except OSError as error:
            return None, f"批次 {text} 的原文件副本读不出来：{error}"
    return None, f"批次 {text} 的原文件副本不在了，无法解析"


def reset_interrupted_batch(row: dict[str, Any]) -> str | None:
    '''上次「正在跑」被中断的批次：清掉半成品，回到刚建批的占位态，再从备份重跑。

    返回新的占位题 id（非扫描批次）或空串（扫描批次）；批次已不在时返回 ``None``。
    '''
    batch_id = str((row or {}).get("batch_id") or "")
    if not BATCH_ID_RE.match(batch_id):
        return None
    pending_id = str((row or {}).get("pending_id") or "")
    name = str((row or {}).get("source_name") or "")
    page_only = bool((row or {}).get("page_only"))
    item_assets: list[dict[str, Any]] = []
    page_assets: list[dict[str, Any]] = []
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        batch = batches_mod.batch_row(con, batch_id)
        if batch is None:
            con.rollback()
            return None
        rows = con.execute(
            "SELECT assets_json FROM pending_questions WHERE batch_id = ?", (batch_id,)
        ).fetchall()
        for entry in rows:
            try:
                stored = wire.loads(entry["assets_json"] or "[]")
            except (TypeError, ValueError):
                stored = []
            if isinstance(stored, list):
                item_assets.extend(item for item in stored if isinstance(item, dict))
        try:
            pages = wire.loads(batch["page_assets_json"] or "[]")
        except (TypeError, ValueError):
            pages = []
        if isinstance(pages, list):
            page_assets = [{"name": str(entry.get("name") or "")}
                           for entry in pages if isinstance(entry, dict)]
        con.execute("DELETE FROM pending_questions WHERE batch_id = ?", (batch_id,))
        con.execute(
            "UPDATE batches SET total = 0, pending_count = 0, assets_json = '[]',"
            " page_assets_json = '[]', route_json = '{}', updated_at = ?"
            " WHERE batch_id = ?",
            (questions.now_iso(), batch_id),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    try:
        drop_assets(list(item_assets) + list(page_assets))
    except Exception:  # noqa: BLE001 - 清残图失败不拦重跑
        logger.exception("复位批次 %s 时清残图失败", batch_id)
    if pending_id and not page_only:
        from ..pending import service as pending_service
        saved = pending_service.save_draft(
            [{"question": _placeholder(f"（正在解析：{name}）")}],
            batch_id=batch_id, origin="ingest")
        ids = saved.get("saved_ids") or []
        return str(ids[0]) if ids else ""
    return ""


__all__ = ["load_job_source", "reset_interrupted_batch"]
