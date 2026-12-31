'整批打回文件收集框（2.20.0 卡§2）：源文件＋批次元数据原样交回插件。'
from __future__ import annotations
import base64
import mimetypes
from typing import Any
from ..ingest.intake import magic as file_magic
from ..ingest.intake.text import classify, suffix_of
from .assets import _sniff_mime, backup_paths
from .batch.batches import batch_row, read_approved, read_meta, read_route
from .batch.bank_batches import delete_batch
from .db import BATCH_ID_RE, PendingError, PendingNotFound, connect
def _clean_name(name: Any) -> str:
    """只留文件名本身：去掉目录、NUL 与首尾空白，防止把路径当名字回送。"""
    text = str(name or "").strip().replace("\x00", "")
    text = text.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return text[:200]
def _backup_tail(path: Any) -> str:
    """副本名剥掉 ``时间戳_随机串_`` 前缀；不是这个形状就原样用。"""
    stem = path.name.split("_", 2)
    return stem[2] if len(stem) == 3 else path.name
def _source_name(meta: dict[str, Any], path: Any,
                 single: bool, data: bytes) -> str:
    '打回筐里的文件名：必须带**正确后缀**，否则重录会被当成未知文件。'
    candidates: list[str] = []
    if single:
        candidates.append(_clean_name(meta.get("source_name")))
    candidates.append(_clean_name(_backup_tail(path)))
    candidates = [name for name in candidates if name]
    for name in candidates:
        if classify(name) not in ("unknown", "zip"):
            return name
    base = candidates[0] if candidates else _clean_name(path.name) or "原卷"
    suffix, why = file_magic.sniff(data)
    if suffix:
        return base + suffix
    raise PendingError(
        "原卷文件名没有可用后缀，内容也认不出格式（%s）：副本 %s 打回不了，"
        "请重新拖入原卷后再试。" % (why or "未知格式", path.name))
def return_batch(batch_id: Any) -> dict[str, Any]:
    """读原卷＋元数据＋入库账 → 删批（未入库作废）→ 交回收集框形状。"""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    con = connect()
    try:
        row = batch_row(con, text)
        if row is None:
            raise PendingNotFound("中转站里没有这个批次")
        meta = read_meta(row)
        route = read_route(row)
        kept = len(read_approved(row))
        discarded = int(con.execute(
            "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (text,)
        ).fetchone()[0])
        backups = backup_paths(str(row["source_backup"] or ""))
        single = len(backups) == 1
    finally:
        con.close()
    files: list[dict[str, Any]] = []
    for path in backups:
        if not path.is_file():
            continue
        payload = path.read_bytes()
        name = _source_name(meta, path, single, payload)
        stored = _clean_name(meta.get("source_name"))
        stem = name[:len(name) - len(suffix_of(name))]
        if single and stored and stored == stem:
            meta = dict(meta)
            meta["source_name"] = name
        mime = (_sniff_mime(payload)
                or mimetypes.guess_type(name)[0]
                or "application/octet-stream")
        files.append({"name": name,
                      "data_url": "data:%s;base64,%s" % (
                          mime, base64.b64encode(payload).decode("ascii"))})
    if not files:
        raise PendingError("原卷文件不在了，打回不了：批次 %s 的源副本已缺失，"
                           "请重新拖入原卷。" % text)
    delete_batch(text)
    return {"batch_id": text, "files": files, "meta": meta,
            "text_layer": route.get("text_layer"),
            "discarded": discarded, "kept": kept}
