'中转站的比对口径：四要素指纹、单条命中与软查重置信度（军令 #32 · S5b 拆出）。'
from __future__ import annotations
import functools
import hashlib
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any
from jzo_plugin_sdk import wire
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk.dedupe_ext import extension_entry
from jzo_plugin_sdk.documents import answer_from_storage
from jzo_plugin_sdk.errors import BankError
from jzo_plugin_sdk import dedupe as bank_dedupe
from jzo_plugin_sdk.config import settings
from ..db import (
    PENDING_ASSET_URI_PREFIX,
    UPLOAD_ASSET_URI_PREFIX,
    is_sqlite_corruption,
)
from . import bankfile
def _sha256_file_uncached(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()
@functools.lru_cache(maxsize=4096)
def _sha256_file_stamped(path_text: str, size: int, mtime_ns: int, ctime_ns: int) -> str:
    return _sha256_file_uncached(Path(path_text))
def _sha256_file(path: Path) -> str:
    """按 (路径, 大小, mtime, ctime) 缓存摘要：同一张图多道题共享按内容哈希不重读。"""
    stat = path.stat()
    return _sha256_file_stamped(str(path), int(stat.st_size),
                                int(stat.st_mtime_ns), int(stat.st_ctime_ns))
_TEXT_KEY_LOCK = threading.Lock()
_TEXT_KEY_CACHE: dict[Any, tuple[str, str, tuple[str, ...]]] = {}
_TEXT_KEY_LIMIT = 8192
def _text_key(question_type: Any, stem: Any, options: Any) -> tuple[str, str, tuple[str, ...]]:
    '题面文字键：题型 + 归一题干 + 归一选项（按内容排序）。'
    if isinstance(options, str):
        tag, raw = "s", options
    elif isinstance(options, list):
        tag, raw = "l", repr(options)
    else:
        tag, raw = "o", repr(options)
    stem_ok = isinstance(stem, str)
    key = (str(question_type or ""), stem if stem_ok else repr(stem), stem_ok, tag, raw)
    with _TEXT_KEY_LOCK:
        cached = _TEXT_KEY_CACHE.get(key)
        if cached is not None:
            return cached
    value = (
        str(question_type or ""),
        bank_dedupe.normalize_text(stem),
        tuple(bank_dedupe.normalized_options(options)),
    )
    with _TEXT_KEY_LOCK:
        if len(_TEXT_KEY_CACHE) >= _TEXT_KEY_LIMIT:
            _TEXT_KEY_CACHE.clear()
        _TEXT_KEY_CACHE[key] = value
    return value
def _fingerprint(text_key: tuple[str, str, tuple[str, ...]], image_hashes: list[str]) -> str:
    """题面指纹：文字键 + 配图内容哈希。配图按内容算，跨库同名不同名不影响判定。"""
    parts = [
        text_key[0],
        text_key[1],
        "\x1e".join(text_key[2]),
        "\x1e".join(sorted(image_hashes)),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
def _upload_asset_path(uri: str) -> Path | None:
    """``/static/uploads/x.png`` → 真实文件；不合规一律回空（不拼路径）。"""
    text = str(uri or "")
    if not text.startswith(UPLOAD_ASSET_URI_PREFIX):
        return None
    name = text[len(UPLOAD_ASSET_URI_PREFIX):]
    if not re.match(r"^[A-Za-z0-9_.-]{1,120}$", name) or ".." in name:
        return None
    root = Path(settings.uploads_dir).resolve()
    target = root / name
    try:
        target.resolve().relative_to(root)
    except ValueError:
        return None
    return target
def _bank_image_hashes(extensions_raw: Any) -> list[str]:
    """主库题的配图内容哈希。文件不在了就用「缺失」占位——它与任何一张图都不相等。"""
    entry = extension_entry(extensions_raw, "images")
    images = entry.get("images") if entry else None
    if not isinstance(images, list):
        return []
    hashes: list[str] = []
    for image in images:
        uri = str(image.get("uri") or "") if isinstance(image, dict) else str(image or "")
        path = _upload_asset_path(uri)
        if path is None or not path.is_file():
            hashes.append("missing:" + bank_dedupe.normalize_text(uri))
            continue
        try:
            hashes.append(_sha256_file(path))
        except OSError:
            hashes.append("missing:" + bank_dedupe.normalize_text(uri))
    return hashes
def _pending_image_hashes(document: dict[str, Any], assets: list[dict[str, Any]]) -> list[str]:
    """池中题的配图内容哈希：池子里的图用暂存时记下的 sha256，其余按磁盘上的算。"""
    by_name = {str(item.get("name") or ""): str(item.get("sha256") or "") for item in assets}
    images = document.get("images")
    if not isinstance(images, list):
        return []
    hashes: list[str] = []
    for image in images:
        uri = str(image.get("uri") or "") if isinstance(image, dict) else str(image or "")
        if uri.startswith(PENDING_ASSET_URI_PREFIX):
            name = uri[len(PENDING_ASSET_URI_PREFIX):]
            digest = by_name.get(name, "")
            hashes.append(digest or "missing:" + bank_dedupe.normalize_text(uri))
            continue
        path = _upload_asset_path(uri)
        if path is None or not path.is_file():
            hashes.append("missing:" + bank_dedupe.normalize_text(uri))
            continue
        try:
            hashes.append(_sha256_file(path))
        except OSError:
            hashes.append("missing:" + bank_dedupe.normalize_text(uri))
    return hashes
def find_duplicate(provider_id: str, document: dict[str, Any],
                   assets: list[dict[str, Any]]) -> str:
    '在主库里找同题，返回那道题的 id；没有就回空串。'
    text_key = _text_key(document.get("type"), document.get("stem"), document.get("options"))
    target = _fingerprint(text_key, _pending_image_hashes(document, assets))
    bankfile.check_bank_database(provider_id)
    try:
        rows = backend_client.call("bank.provider", "bank_rows_snapshot")
    except bankfile.BankDatabaseCorrupt:
        raise
    except BankError:
        return ""
    except sqlite3.DatabaseError as exc:
        if not is_sqlite_corruption(exc):
            raise
        raise bankfile.from_sqlite_error(provider_id, exc) from exc
    for row in rows:
        row_key = _text_key(row["type"], row["stem"], row["options"])
        if row_key != text_key:
            continue
        if _fingerprint(row_key, _bank_image_hashes(row["extensions"])) == target:
            return str(row["id"])
    return ""
HIGH_SIMILARITY = bank_dedupe.SKELETON_LEVELS["very_similar"]
MAX_COMPARE = 4000
PEER_FULL_COMPARE_LIMIT = 400
PEER_FULL_COMPARE_PAIRS = 800
MAX_PEER_COMPARE = 20000
LEVEL_IDENTICAL = "identical"
LEVEL_HIGH = "high"
LEVEL_NONE = "none"
LEVELS_HIGH_OR_ABOVE = (LEVEL_IDENTICAL, LEVEL_HIGH)
LEVEL_LABELS_TEXT = bank_dedupe.LEVEL_LABELS
def _answer_object(raw: Any) -> dict[str, Any]:
    """答案既能是对象（插件递进来的文档），也能是库里的 JSON 文本，两种都收。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip().startswith("{"):
        try:
            parsed = wire.loads(raw)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}
def answer_key(raw: Any) -> str:
    '答案的可比口径：选择题按标号集合，其余按归一后的答案正文。'
    answer = _answer_object(raw)
    if not answer:
        return ""
    keys = answer.get("choice_keys")
    if isinstance(keys, list):
        picked = [str(key).strip().upper() for key in keys if str(key).strip()]
        if picked:
            return "choice:" + ",".join(sorted(set(picked)))
    kind = str(answer.get("kind") or "").strip() or "text"
    body = bank_dedupe.normalize_text(answer.get("content"))
    if body:
        return f"{kind}:{body}"
    final = bank_dedupe.normalize_text(answer.get("final"))
    if final:
        return f"{kind}:{final}"
    return ""
def answer_mismatch(existing_raw: Any, incoming_raw: Any) -> bool | None:
    """两边答案是否**确定不同**。任一边没表态就回 ``None``（无法比较）。"""
    left, right = answer_key(existing_raw), answer_key(incoming_raw)
    if not left or not right:
        return None
    return left != right
def answers_agree(existing_raw: Any, incoming_raw: Any) -> bool | None:
    '两边答案是否**确定相同**。任一边没表态就回 ``None``（无法比较）。'
    verdict = answer_mismatch(existing_raw, incoming_raw)
    return None if verdict is None else (not verdict)
def similarity(left: str, right: str) -> float:
    '归一题干之间的相似比（0~1）。'
    return bank_dedupe.text_similarity(left, right)
def confidence_of(document: dict[str, Any], row: Any, *,
                  mark_equal: bool = False, tier: str | None = None) -> dict[str, Any]:
    '一条池内题面 vs 一行主库记录的置信度（判据 2.5 的唯一出口）。'
    verdict = bank_dedupe.confidence(
        bank_dedupe.surface_text(document.get("stem"), document.get("options")),
        bank_dedupe.surface_text(row["stem"], row["options"]),
        mark_equal=mark_equal,
        answer_state=answers_agree(answer_from_storage(row["answer"], row["type"]),
                                   document.get("answer")))
    verdict["tier"] = str(tier or bank_dedupe.DEFAULT_TIER)
    verdict["accepted"] = bool(verdict["level"]) and bank_dedupe.accepts(verdict["level"], tier)
    return verdict
_PREP_LOCK = threading.Lock()
_PREP_CACHE: dict[str, tuple[str, str, tuple[str, ...]]] = {}
_PREP_LIMIT = 8192
_PAIR_LOCK = threading.Lock()
_PAIR_CACHE: dict[tuple[str, str, Any], dict[str, Any]] = {}
_PAIR_LIMIT = 8192
def _prepared_surface(surface: str) -> tuple[str, str, tuple[str, ...]]:
    text = str(surface or "")
    with _PREP_LOCK:
        cached = _PREP_CACHE.get(text)
        if cached is not None:
            return cached
    skeleton = bank_dedupe.skeleton(text)
    try:
        tokens, numbers = bank_dedupe._scan_runs(text)
        signature = " ".join(tokens)
        number_seq = tuple(numbers)
    except Exception:  # noqa: BLE001 - SDK 私有口变化时退回公开函数
        signature = bank_dedupe.formula_signature(text)
        number_seq = tuple(bank_dedupe.number_sequence(text))
    value = (skeleton, signature, number_seq)
    with _PREP_LOCK:
        if len(_PREP_CACHE) >= _PREP_LIMIT:
            _PREP_CACHE.clear()
        _PREP_CACHE[text] = value
    return value
def _copy_verdict(verdict: dict[str, Any]) -> dict[str, Any]:
    copied = dict(verdict)
    copied["signals"] = [dict(row) for row in verdict.get("signals") or []]
    return copied
def _confidence_fast(left: Any, right: Any, *,
                     answer_state: Any = None) -> dict[str, Any]:
    """与 ``bank_dedupe.confidence`` 同口径的缓存实现（mark_equal=False）。"""
    left_text = str(left or "")
    right_text = str(right or "")
    key = (left_text, right_text, answer_state)
    with _PAIR_LOCK:
        cached = _PAIR_CACHE.get(key)
        if cached is not None:
            return _copy_verdict(cached)
    skeleton_left, signature_left, numbers_left = _prepared_surface(left_text)
    skeleton_right, signature_right, numbers_right = _prepared_surface(right_text)
    ratio = bank_dedupe.text_similarity(skeleton_left, skeleton_right)
    signature_equal = (bool(signature_left or signature_right)
                       and signature_left == signature_right)
    numbers_equal = bank_dedupe.number_sequence_equal(
        list(numbers_left), list(numbers_right))
    levels = bank_dedupe.SKELETON_LEVELS
    if signature_equal and ratio >= levels["very_similar"]:
        level = "very_similar"
    elif ratio >= levels["fairly_similar"]:
        level = "fairly_similar"
    elif ratio >= levels["possible"]:
        level = "possible"
    else:
        level = ""
    weights = bank_dedupe.SIGNAL_WEIGHTS
    raw = 0.0
    if signature_equal:
        raw += weights["signature"]
    raw += weights["skeleton"] * ratio
    if numbers_equal:
        raw += weights["numbers"]
    if answer_state is True:
        raw += weights["answer"]
    if level:
        floor, ceiling = bank_dedupe.LEVEL_FLOOR[level], bank_dedupe.LEVEL_CEILING[level]
        span = ceiling - floor
        scaled = 100.0 * raw / bank_dedupe.CALIBRATED_TOTAL
        percent = floor + min(span, round(span * scaled / 100.0))
    else:
        percent = 0
    signal = bank_dedupe._signal
    signals = [
        signal("mark", False, "指纹不等"),
        signal("signature", signature_equal,
               "签名全等" if signature_equal
               else "签名差异：%s ↔ %s" % (signature_left[:60], signature_right[:60])),
        signal("skeleton", ratio >= levels["possible"],
               "骨架相似度 %d%%" % round(ratio * 100)),
        signal("numbers", numbers_equal,
               "数字序列一致" if numbers_equal
               else "数字差异：%s ↔ %s" % (" ".join(numbers_left[:12]),
                                         " ".join(numbers_right[:12]))),
    ]
    if answer_state is None:
        signals.append(signal("answer", False, "有一边没写答案，无法比较"))
    else:
        signals.append(signal("answer", answer_state,
                              "答案一致" if answer_state else "答案明确不同"))
    verdict = {
        "level": level,
        "label": bank_dedupe.LEVEL_LABELS.get(level, ""),
        "percent": percent,
        "similarity": round(ratio, 4),
        "signature_equal": signature_equal,
        "numbers_equal": numbers_equal,
        "mark_equal": False,
        "answer_state": answer_state,
        "signals": signals,
        "note": "档位只表示写法像不像，不表示是不是同一道题；最终由老师肉眼定。",
    }
    with _PAIR_LOCK:
        if len(_PAIR_CACHE) >= _PAIR_LIMIT:
            _PAIR_CACHE.clear()
        _PAIR_CACHE[key] = verdict
    return _copy_verdict(verdict)
def _pair_confidence(left: dict[str, Any], right: dict[str, Any], *,
                     answer_state: Any = None) -> dict[str, Any]:
    """两条候选行 → 置信度 dict（含 label），判据 2.5 的唯一出口。"""
    verdict = _confidence_fast(left["surface"], right["surface"],
                               answer_state=answer_state)
    verdict["label"] = LEVEL_LABELS_TEXT.get(verdict["level"], "")
    return verdict
def clear_dedupe_caches() -> None:
    """测试/换库时清掉纯函数缓存（与 fingerprintcache.reset_fingerprints 同口径）。"""
    _PREP_CACHE.clear()
    _PAIR_CACHE.clear()
    with _TEXT_KEY_LOCK:
        _TEXT_KEY_CACHE.clear()
    _SHA_CLEAR = getattr(_sha256_file_stamped, "cache_clear", None)
    if _SHA_CLEAR is not None:
        _SHA_CLEAR()
def _better(verdict: dict[str, Any], current: dict[str, Any] | None,
            tier: str) -> bool:
    """新的一对是否比已选的那对更像；档位不达门槛直接不算。"""
    level = verdict["level"]
    if not level or not bank_dedupe.accepts(level, tier):
        return False
    if current is None:
        return True
    return bank_dedupe.level_rank(level) < bank_dedupe.level_rank(current["level"])
def _candidate_entry(row: Any) -> dict[str, Any]:
    """池内一行 → 候选比对行（题面文本 + 题型 + **契约答案对象**）。"""
    document = wire.loads(row["doc_json"] or "{}")
    return {
        "id": str(row["id"]),
        "seq": int(row["seq"] or 0),
        "type": str(document.get("type") or ""),
        "surface": bank_dedupe.surface_text(document.get("stem"), document.get("options")),
        "answer": document.get("answer"),
        "text_key": _text_key(document.get("type"), document.get("stem"),
                              document.get("options")),
    }
def _bank_entry(row: Any) -> dict[str, Any]:
    """主库一行 → 候选比对行。答案列存的是纯文本，先过 ``answer_from_storage`` 再比。"""
    answer = row["answer"] if "answer" in row.keys() else ""
    return {
        "id": str(row["id"]),
        "type": str(row["type"] or ""),
        "surface": bank_dedupe.surface_text(row["stem"], row["options"]),
        "answer": answer_from_storage(answer, row["type"]),
    }
def _peer_entry(row: Any) -> dict[str, Any]:
    '别批的一条未审行 → 跨批候选行（在 _candidate_entry 之上补批次号与指纹）。'
    document = wire.loads(row["doc_json"] or "{}")
    assets = wire.loads(row["assets_json"] or "[]") if row["assets_json"] else []
    text_key = _text_key(document.get("type"), document.get("stem"), document.get("options"))
    batch_id = str(row["batch_id"] or "") if "batch_id" in row.keys() else ""
    return {
        "id": str(row["id"]),
        "batch_id": batch_id,
        "seq": int(row["seq"] or 0),
        "type": str(document.get("type") or ""),
        "surface": bank_dedupe.surface_text(document.get("stem"), document.get("options")),
        "answer": document.get("answer"),
        "text_key": text_key,
        "fingerprint": _fingerprint(text_key, _pending_image_hashes(document, assets)),
    }
def peer_pool_candidates(pooled: dict[str, dict[str, Any]],
                         own_entries: list[dict[str, Any]],
                         own_fingerprints: dict[str, str],
                         peer_rows: list[Any], *,
                         limit: str) -> dict[str, Any]:
    '跨批候选（治本级）：本批每道题 vs 别批未审行，**只产候选、绝不产剔除项**。'
    if not peer_rows:
        return {"candidates": {}, "compared": 0, "truncated": False,
                "mode": "off", "peer_scanned": 0, "peer_batches": 0}
    peers = sorted((_peer_entry(row) for row in peer_rows),
                   key=lambda item: (item["batch_id"], item["seq"], item["id"]))
    full_compare = (
        (len(own_entries) + len(peers)) <= PEER_FULL_COMPARE_LIMIT
        and len(own_entries) * len(peers) <= PEER_FULL_COMPARE_PAIRS)
    by_fingerprint: dict[str, list[dict[str, Any]]] = {}
    by_text_key: dict[Any, list[dict[str, Any]]] = {}
    for peer in peers:
        by_fingerprint.setdefault(peer["fingerprint"], []).append(peer)
        by_text_key.setdefault(peer["text_key"], []).append(peer)
    out: dict[str, dict[str, Any]] = {}
    compared = 0
    truncated = False
    for entry in own_entries:
        item_id = entry["id"]
        if not entry["surface"]:
            continue
        if item_id in pooled and str(pooled[item_id].get("level") or "") == "certain":
            continue
        fingerprint = str(own_fingerprints.get(item_id) or "")
        exact = by_fingerprint.get(fingerprint) if fingerprint else None
        if exact:
            hit = exact[0]
            found = {
                "item_id": item_id, "reason": "pool", "keep_id": "",
                "existing_id": "", "peer_batch_id": hit["batch_id"],
                "level": "certain", "label": LEVEL_LABELS_TEXT["certain"],
                "percent": 100, "fingerprint": fingerprint, "similarity": 1.0,
                "signals": [],
            }
        else:
            found = None
            best: dict[str, Any] | None = None
            same_text = by_text_key.get(entry.get("text_key")) or []
            if same_text and compared < MAX_PEER_COMPARE:
                peer = same_text[0]
                compared += 1
                verdict = _pair_confidence(
                    entry, peer,
                    answer_state=answers_agree(peer["answer"], entry["answer"]))
                if _better(verdict, None, limit):
                    best = {**verdict, "item_id": item_id, "reason": "pool",
                            "keep_id": "", "existing_id": "",
                            "peer_batch_id": peer["batch_id"], "fingerprint": ""}
            if full_compare:
                for peer in peers:
                    if peer["type"] != entry["type"]:
                        continue
                    if compared >= MAX_PEER_COMPARE:
                        truncated = True
                        break
                    compared += 1
                    verdict = _pair_confidence(
                        entry, peer,
                        answer_state=answers_agree(peer["answer"], entry["answer"]))
                    if not _better(verdict, best, limit):
                        continue
                    best = {**verdict, "item_id": item_id, "reason": "pool",
                            "keep_id": "", "existing_id": "",
                            "peer_batch_id": peer["batch_id"], "fingerprint": ""}
            found = best
        if found is None:
            continue
        current = pooled.get(item_id)
        if current is not None and (
                bank_dedupe.level_rank(found["level"])
                >= bank_dedupe.level_rank(str(current.get("level") or ""))):
            continue
        out[item_id] = found
    return {
        "candidates": out,
        "compared": compared,
        "truncated": truncated,
        "mode": "full" if full_compare else "fingerprint",
        "peer_scanned": len(peers),
        "peer_batches": len({peer["batch_id"] for peer in peers}),
    }
def similarity_report(provider_id: str, document: dict[str, Any],
                      assets: list[dict[str, Any]], *,
                      threshold: float = HIGH_SIMILARITY,
                      tier: str | None = None) -> dict[str, Any]:
    '在主库里找**同题或高度相似题**，回一张可供老师裁决的报告。'
    text_key = _text_key(document.get("type"), document.get("stem"), document.get("options"))
    target = _fingerprint(text_key, _pending_image_hashes(document, assets))
    report: dict[str, Any] = {
        "hit": False,
        "level": LEVEL_NONE,
        "similarity": 0.0,
        "existing_id": "",
        "scanned": 0,
        "truncated": False,
        "answer": {"same": None, "existing": "", "incoming": answer_key(document.get("answer"))},
        "confidence": {"level": "", "label": "", "percent": 0, "signals": []},
        "tier": str(tier or bank_dedupe.DEFAULT_TIER),
    }
    bankfile.check_bank_database(provider_id)
    try:
        rows = backend_client.call("bank.provider", "bank_rows_snapshot")
    except bankfile.BankDatabaseCorrupt:
        raise
    except BankError:
        return report
    except sqlite3.DatabaseError as exc:
        if not is_sqlite_corruption(exc):
            raise
        raise bankfile.from_sqlite_error(provider_id, exc) from exc
    report["scanned"] = len(rows)
    surface = bank_dedupe.surface_text(document.get("stem"), document.get("options"))
    compared = 0
    best: tuple[Any, dict[str, Any]] | None = None
    for row in rows:
        if str(row["type"] or "") != text_key[0]:
            continue
        row_key = _text_key(row["type"], row["stem"], row["options"])
        if row_key == text_key and _fingerprint(
                row_key, _bank_image_hashes(row["extensions"])) == target:
            existing_answer = answer_from_storage(row["answer"], row["type"])
            verdict = confidence_of(document, row, mark_equal=True, tier=tier)
            report.update({"hit": True, "level": LEVEL_IDENTICAL, "similarity": 1.0,
                           "existing_id": str(row["id"]), "confidence": verdict})
            report["answer"]["existing"] = answer_key(existing_answer)
            report["answer"]["same"] = answers_agree(existing_answer, document.get("answer"))
            return report
        if compared >= MAX_COMPARE:
            report["truncated"] = True
            break
        compared += 1
        verdict = confidence_of(document, row, tier=tier)
        if best is None or verdict["percent"] > best[1]["percent"]:
            best = (row, verdict)
    if best is not None:
        row, verdict = best
        legacy_score = verdict["similarity"]
        hit = verdict["level"] == "certain" or bool(
            verdict["level"] and legacy_score >= threshold
            and bank_dedupe.accepts(verdict["level"], tier))
        if hit:
            existing_answer = answer_from_storage(row["answer"], row["type"])
            report.update({"hit": True, "level": LEVEL_HIGH,
                           "similarity": round(legacy_score, 4),
                           "existing_id": str(row["id"]), "confidence": verdict})
            report["answer"]["existing"] = answer_key(existing_answer)
            report["answer"]["same"] = answers_agree(existing_answer, document.get("answer"))
        else:
            report["similarity"] = round(legacy_score, 4)
    return report
