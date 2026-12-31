'批次公共元数据的后台预计算：把 hydrate + decorate 结果落成展示快照，进审核台直接读。'
from __future__ import annotations
import time
from typing import Any
from jzo_plugin_sdk import wire
from ...questions import store as questions
from .. import db
from ..batch import batches
from . import autofill_store, dictionary, school_catalog

WAIT_SECONDS = 2.0
__all__ = ["precompute_batch_meta", "queue_precompute"]


def _warm_dicts() -> None:
    # 不在这里长时间轮询：字典没热起来就按现有快照算，读侧还有 cache key 与
    # 后台刷新兜底，绝不让预计算线程拖延进程退出/测试清理。
    autofill_store.dict_snapshot(allow_stale=True)
    school_catalog.snapshot()


def _dicts_ready() -> bool:
    '非阻塞判断：字典快照已经现成（不触发等待/线程）。'
    return (getattr(autofill_store, "_DICT_DATA", None) is not None
            and getattr(school_catalog, "_catalog", None) is not None)


def precompute_batch_meta(batch_id: str, *, require_warm: bool = False) -> dict[str, Any]:
    '算好这一批的展示 meta（含 school_details）并写进 batches.meta_cache_json。'
    ident = str(batch_id or "").strip()
    if not ident:
        return {"ok": False, "reason": "no_batch"}
    if require_warm and not _dicts_ready():
        return {"ok": False, "reason": "cold"}
    _warm_dicts()
    con = db.connect()
    try:
        row = batches.batch_row(con, ident)
        if row is None:
            return {"ok": False, "reason": "no_batch"}
        meta = dictionary.decorate_meta(
            autofill_store.hydrate_names(batches.read_meta(row), con=con))
        raw = str(row["meta_json"] or "{}")
        payload = wire.dumps(
            {"key": batches.meta_cache_key(raw), "meta": meta},
            ensure_ascii=False, separators=(",", ":"))
        con.execute(
            "UPDATE batches SET meta_cache_json = ? WHERE batch_id = ? AND meta_json = ?",
            (payload, ident, raw),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    batches.invalidate_batch_list_cache()
    return {"ok": True, "batch_id": ident, "at": questions.now_iso()}


def queue_precompute(batch_id: str) -> bool:
    '后台线程跑预计算；失败只记日志，不拦录题。'
    import logging
    import threading
    ident = str(batch_id or "").strip()
    if not ident:
        return False
    def work() -> None:
        try:
            precompute_batch_meta(ident)
        except Exception:  # noqa: BLE001
            logging.getLogger("jzo.plugin.org.jiuzhang.editor").exception(
                "批次公共元数据预计算失败：%s", ident)
    threading.Thread(target=work, name="jzo-meta-precompute-%s" % ident,
                     daemon=True).start()
    return True
