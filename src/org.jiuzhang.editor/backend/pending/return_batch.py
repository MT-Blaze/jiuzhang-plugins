"""整批打回文件收集框（2.20.0 卡§2）：源文件＋批次元数据原样交回插件。

语义钉死：未入库题随批作废、已入库题留库不动——复用 delete_batch 的既有口径
（它只清中转站，主库一个字节不碰）。原卷字节在删批之前读出来：delete_batch
提交后会物理删副本，顺序反了就只能打回一张空壳。

路由体检里的 text_layer 一并交回（三态：True/False/None＝没体检过），
插件据此把组合路对纯图卷灰掉；元数据给 read_meta 的原始形状，重新入库时
经 set_batch_meta 规整落批，PATCH 合并口径保证原样往返。

**文件名必须带后缀**：``batches.source_name`` 是列表卡片用的去后缀展示名，
不能直接当回送文件名；优先取 ``meta.source_name`` 底档，底档也丢了后缀时
按已读字节的魔数补回 .pdf / .docx / 图片后缀（2026-12-14 打回重录事故）。
"""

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
    """打回筐里的文件名：必须带**正确后缀**，否则重录会被当成未知文件。

    优先级：``meta.source_name`` 底档 → 原卷副本名；两者都丢了后缀时，
    按已读字节的魔数补一个（PDF / Word / 图片）。**绝不用**
    ``batches.source_name``——那一列是列表卡片用的去后缀展示名。
    """
    candidates: list[str] = []
    if single:
        candidates.append(_clean_name(meta.get("source_name")))
    candidates.append(_clean_name(_backup_tail(path)))
    candidates = [name for name in candidates if name]
    for name in candidates:
        # .zip 在入库入口会被静默忽略，不能当「可用后缀」回送。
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
        # 底档也顺手修一次：老批次重录时 meta.source_name 可能已被写成无后缀，
        # 这里补齐后再随元数据交回；只补「同名前缀」的那一种，绝不覆盖老师改过的名字。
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