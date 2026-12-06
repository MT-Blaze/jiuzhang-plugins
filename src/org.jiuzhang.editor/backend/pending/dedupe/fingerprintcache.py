"""增量指纹：主库题的题面文字键与指纹按 stamp 缓存，没变的行不重算。

**为什么单独一个文件**：分批扫描那一层（bankscan.py）管的是「怎么一页一页读、批间留
什么摘要」，指纹缓存管的是「这一行要不要重算、什么时候作废」——两件事各有自己的
生命周期（缓存跨扫描存活、可被 reset；扫描是一次性的）。按体积红线拆成同目录兄弟文件，
靠文件名区分，不开子目录。

**stamp 的口径**：updated_at ｜ revision ｜ 每张配图的 (size, mtime_ns)。前两项来自题目
文档的 meta，第三项只读文件元数据、不读字节——图被原地换掉（题面没改）也照样能发现。
stamp 没变的行，连题面归一都不再重算；图哈希只在文字键命中池内题时才算。

**边界**：
- 缓存住**进程内**（跨同一进程的多次扫描有效），不落库、不新开表（任务卡禁止改 schema）；
  进程重启后第一轮重算、之后照旧增量。跨重启的增量需要一份持久指纹仓，属 schema 变更，
  本轮不做（已在回传单里点名）。
- 只被 pending.dedupe.bankscan 调用；reset_fingerprints 经 bankscan / engine 原位 re-export。
"""

from __future__ import annotations

import threading
from typing import Any

from .compare import _bank_image_hashes, _fingerprint, _text_key, _upload_asset_path

# 缓存上限：超过就整库丢掉重来——宁可重算一轮，也不许无界长胖。
MAX_CACHE_ENTRIES = 200000

_fp_lock = threading.Lock()
_fp_cache: dict[str, dict[str, dict[str, Any]]] = {}


def reset_fingerprints(provider_id: Any = None) -> None:
    """丢指纹缓存（测试与「题库换了」时用）：只丢指定题库，不传就全丢。"""
    with _fp_lock:
        if provider_id:
            _fp_cache.pop(str(provider_id), None)
            return
        _fp_cache.clear()


def _cache_get(provider_id: str, question_id: str) -> dict[str, Any] | None:
    with _fp_lock:
        bucket = _fp_cache.get(provider_id)
        return bucket.get(question_id) if bucket else None


def _cache_put(provider_id: str, question_id: str, entry: dict[str, Any]) -> None:
    with _fp_lock:
        bucket = _fp_cache.setdefault(provider_id, {})
        if len(bucket) > MAX_CACHE_ENTRIES:
            bucket.clear()
        bucket[question_id] = entry


def row_stamp(document: dict[str, Any]) -> str:
    """增量指纹的版本号：updated_at ＋ revision ＋ 每张配图的 (size, mtime)。"""
    meta = document.get("meta") if isinstance(document.get("meta"), dict) else {}
    parts = [str(meta.get("updated_at") or ""), str(meta.get("revision") or "")]
    for uri in _image_uris(document.get("images")):
        parts.append(_file_stamp(uri))
    return "|".join(parts)


def _image_uris(images: Any) -> list[str]:
    if not isinstance(images, list):
        return []
    uris: list[str] = []
    for image in images:
        uri = str(image.get("uri") or "") if isinstance(image, dict) else str(image or "")
        if uri:
            uris.append(uri)
    return uris


def _file_stamp(uri: str) -> str:
    path = _upload_asset_path(uri)
    if path is None:
        return "bad:" + uri
    try:
        stat = path.stat()
    except OSError:
        return "missing"
    return str(stat.st_size) + ":" + str(stat.st_mtime_ns)


def keys_for_row(provider: str, row: dict[str, Any], pool_keys: set[Any],
                 stats: dict[str, int]) -> tuple[Any, str]:
    """一行主库题的（文字键, 指纹）；指纹为空串表示「文字键不命中池内题，图不用算」。

    增量口径：stamp 没变就整行跳过归一，命中缓存；stamp 变了才重算文字键，
    图哈希也只在文字键命中池内题时才算。计数写进调用方给的 stats。
    """
    row_id = str(row.get("id") or "")
    stamp = str(row.get("stamp") or "")
    entry = _cache_get(provider, row_id) if stamp else None
    if entry is not None and entry.get("stamp") == stamp:
        stats["text_reused"] += 1
        text_key = entry.get("text_key")
    else:
        text_key = _text_key(row["type"], row["stem"], row["options"])
        stats["text_recomputed"] += 1
        entry = None
        if stamp:
            entry = {"stamp": stamp, "text_key": text_key, "fingerprint": ""}
            _cache_put(provider, row_id, entry)
    if text_key not in pool_keys:
        return text_key, ""
    fingerprint = str((entry or {}).get("fingerprint") or "")
    if fingerprint:
        stats["fp_reused"] += 1
        return text_key, fingerprint
    fingerprint = _fingerprint(text_key, _bank_image_hashes(row["extensions"]))
    stats["fp_recomputed"] += 1
    if entry is not None:
        entry["fingerprint"] = fingerprint
    return text_key, fingerprint
