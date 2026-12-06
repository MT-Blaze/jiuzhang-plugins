"""主库查重的**分批读**与**增量指纹**：一页一行不攒全文，批间只留候选摘要与游标。

**为什么要这一层**（任务卡「查重加分页 / 增量指纹」）：初查原实现把主库整份快照读进内存，
再对每一行现算题面归一文本、对每条池内题把整库逐条比一遍。库长到万题级时，快照、
每行的 surface 文本与逐对比较的中间量会同时叠在峰值上，首屏查重也被拖成秒级。
本模块把「读主库」切成固定条数的页：每页算完只留三类摘要——命中指纹 → 主库题号、
每条池内题的最优候选、进度游标；主库原文在页末即被丢弃。

**增量**：指纹按 updated_at ＋ revision ＋ 配图文件 (size, mtime) 组成的 stamp 缓存。
stamp 没变的行连题面归一都不再重算，只比对一次 stamp；改过一道题就只重算那一道。
缓存住进程内（同一进程的多次扫描之间都有效），进程重启后第一轮重算、之后照旧增量。

**边界**：
- 只读主库，不写库、不写扫描状态——进度与游标由 pending.dedupe.engine 落 dedupe_scans，
  本模块只把摘要交给它；
- 判据口径全部沿用 compare / groups 那一把尺子：不新增阈值、不改指纹算法；
- 分页读只走能力层既有口子 list_questions(page, page_size)（返回 (docs, total)）；
  主库插件没有这个口子时退回整份 bank_rows_snapshot 再切片，绝不自己拼 SQL。

**内存口径**：一页主库行 ＋ 池内行 ＋ 候选摘要（不超过 MAX_CANDIDATES）。不保留任何全文。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from typing import Any, Callable

from jzo_plugin_sdk import BackendUnavailable
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk import capabilities as services
from jzo_plugin_sdk import dedupe as bank_dedupe
from jzo_plugin_sdk.errors import BankNotFound

from ..db import is_sqlite_corruption
from . import bankfile
from .compare import (
    LEVEL_LABELS_TEXT,
    MAX_COMPARE,
    _bank_entry,
    _bank_image_hashes,
    _better,
    _candidate_entry,
    _fingerprint,
    _pair_confidence,
    _text_key,
    _upload_asset_path,
    answers_agree,
)
from .groups import _pool_entry, group_duplicates

# 一批读多少行：500 是「一次库读 + 归一 + 比较」在老师机器上不卡手感的量级。
DEFAULT_BATCH_SIZE = 500
MAX_BATCH_SIZE = 5000
# 测试与运维用的批大小旋钮（与 JZO_POOL_ADMIT_DISABLED 同一套「只服务用例隔离」的用法）。
BATCH_SIZE_ENV = "JZO_DEDUPE_BATCH"
# 单次扫描最多翻多少页：防「分页读永远读不完」把后台线程钉死。
MAX_PAGES = 200000
# 指纹缓存上限：超过就整库丢掉重来——宁可重算一轮，也不许无界长胖。
MAX_CACHE_ENTRIES = 200000
# 候选上限：一批最多回投这么多条（按题号 + 档位成序截断），truncated 如实报截了多少。
MAX_CANDIDATES = 200
# 主库插件没实现分页读时的退化路径标记（client.py 的原话，见 BackendUnavailable）。
_MISSING_METHOD_MARK = "没有实现"
# 页行里的配图挂在 extensions 的哪个条目下：extension_entry 只按字段名找，不认插件 id。
_PAGE_IMAGES_KEY = "bank_page_images"


# ---------------------------------------------------------------- 批大小


def scan_batch_size(value: Any = None) -> int:
    """本次扫描的批大小：显式值 > 环境变量 > 默认 500，一律夹进 [1, MAX_BATCH_SIZE]。"""
    for candidate in (value, os.environ.get(BATCH_SIZE_ENV)):
        try:
            number = int(candidate)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return min(number, MAX_BATCH_SIZE)
    return DEFAULT_BATCH_SIZE


def _page_count(total: int, size: int) -> int:
    if total <= 0 or size <= 0:
        return 0
    return (total + size - 1) // size


# ---------------------------------------------------------------- 分页读


def bank_row_page(provider_id: str, page: Any = 1, batch_size: Any = None,
                  ) -> tuple[list[dict[str, Any]], int]:
    """主库第 page 页（1 起）的轻行 ＋ 主库总行数；一次只把这一页带进内存。

    走能力层既有的 list_questions(page=, page_size=)：它按 id 升序分页、跳过已删题，
    返回 (documents, total)。装配后的文档在这里被压成查重只需要的那几列
    （题号 / 题型 / 题干 / 选项 / 配图 / 答案 / stamp），文档本身随即被丢弃。

    主库插件没有分页口子（老版本）时退回整份 bank_rows_snapshot 再切片：结果等价，
    峰值退回老口径——这是兼容而不是主路径。

    异常口径与 engine.bank_rows_snapshot 一致：库文件坏折成 BankDatabaseCorrupt，
    连接类错误原样抛（调用方落 failed「初查失败、可重试」，绝不读成「主库没有重复」）。
    """
    text_page = max(1, _int_or(page, 1))
    size = scan_batch_size(batch_size)
    active = services.active("bank.provider")
    if provider_id and active and str(provider_id) != active:
        raise BankNotFound(f"题库 {provider_id} 不是当前活跃题库")
    bankfile.check_bank_database(provider_id)
    try:
        result = backend_client.call("bank.provider", "list_questions",
                                     page=text_page, page_size=size)
    except bankfile.BankDatabaseCorrupt:
        raise
    except BackendUnavailable as error:
        if _MISSING_METHOD_MARK not in str(error):
            raise
        return _snapshot_page(provider_id, text_page, size)
    except sqlite3.DatabaseError as error:
        if not is_sqlite_corruption(error):
            raise
        raise bankfile.from_sqlite_error(provider_id, error) from error
    rows, total = _split_page(result)
    return [_page_row(item) for item in rows], int(total or 0)


def _split_page(result: Any) -> tuple[list[Any], int]:
    """能力层回 (rows, total)；老口子只回列表时总数按这一页的行数算。"""
    if isinstance(result, tuple) and len(result) == 2:
        rows, total = result
        return list(rows or []), _int_or(total, len(rows or []))
    if isinstance(result, list):
        return result, len(result)
    return [], 0


def _snapshot_page(provider_id: str, page: int, size: int) -> tuple[list[dict[str, Any]], int]:
    """退化路径：整份快照切片。只在主库插件没有 list_questions 时被调到。"""
    try:
        snapshot = backend_client.call("bank.provider", "bank_rows_snapshot")
    except bankfile.BankDatabaseCorrupt:
        raise
    except sqlite3.DatabaseError as error:
        if not is_sqlite_corruption(error):
            raise
        raise bankfile.from_sqlite_error(provider_id, error) from error
    rows = [dict(row) for row in (snapshot or [])]
    start = (page - 1) * size
    return rows[start:start + size], len(rows)


def _page_row(document: Any) -> dict[str, Any]:
    """装配后的题目文档 → 查重轻行（与 bank_rows_snapshot 的行同形）。

    只搬查重真正要用的列：指纹要题型/题干/选项/配图，候选层要答案与题面文本。
    配图按 extension_entry 的找法挂进 extensions（它只认字段名 images），这样
    _bank_image_hashes 不必知道这一行是从分页读回来的。
    """
    doc = document if isinstance(document, dict) else {}
    images = doc.get("images")
    extensions: Any = {}
    if isinstance(images, list) and images:
        extensions = {_PAGE_IMAGES_KEY: {"images": images}}
    return {
        "id": str(doc.get("id") or ""),
        "type": str(doc.get("type") or ""),
        "stem": str(doc.get("stem") or ""),
        "options": doc.get("options") or [],
        "extensions": extensions,
        "answer": _answer_text(doc.get("answer"), doc.get("type")),
        "solution": str(doc.get("solution") or ""),
        "difficulty": str(doc.get("difficulty") or ""),
        "stamp": _row_stamp(doc),
    }


def _answer_text(answer: Any, question_type: Any) -> str:
    """契约答案对象 → 库内答案文本（与主库快照同一口径：选择题按标号逗号分隔）。"""
    if isinstance(answer, dict):
        if str(answer.get("kind") or "") == "choice":
            keys = [str(item) for item in (answer.get("choice_keys") or [])]
            return ",".join(keys)
        return str(answer.get("content") or answer.get("final") or "")
    return str(answer or "")


def _row_stamp(document: dict[str, Any]) -> str:
    """增量指纹的版本号：updated_at ＋ revision ＋ 每张配图的 (size, mtime)。

    只读文件元数据、不读字节——图被原地换掉（题面没改）也照样能发现。
    """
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


# ---------------------------------------------------------------- 增量指纹缓存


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


def _int_or(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


# ---------------------------------------------------------------- 分批扫描


def scan_batch(pool_rows: list[Any], provider_id: str, *,
               batch_size: Any = None,
               resume: dict[str, Any] | None = None,
               on_progress: Callable[[dict[str, Any]], None] | None = None,
               tier: Any = None) -> dict[str, Any]:
    """池内行 × 主库逐页扫描：出候选摘要 ＋ 账目，主库原文不跨页留存。

    与 engine.collect_candidates 同一把尺子，只是把「整库摆出来一次算完」换成
    「一页一页过」。逐条池内题与主库行的比较顺序（先批内成对、再主库按题号升序）
    与原实现一致；差别只有两处，且都只在大库上才看得见：

    1. MAX_COMPARE 的计数跨页累计，截断点可能落在不同题上（truncated 如实报）；
    2. 批内组里「后来才确认主库也有同题」的保留者，原实现在比较前就把它排除出候选池，
       这里是在整轮扫完后按同一口径回收（保留者不会因此多报一条候选）。

    resume 是上一轮落盘的进度：{"page", "id", "done", "compared", "truncated",
    "candidates"}。给了就从该页接着扫，页内题号不大于 id 的行跳过（它们已计入 done）；
    候选与计数先接回来再加，重扫同一页是幂等的（候选只会更准，不会翻倍）。

    on_progress 每扫完一页被调一次，拿到 {"done", "total", "batch", "batches",
    "page", "cursor", "candidates", "counts", "compared", "truncated", ...}——
    落库／打日志全由调用方决定，本函数不碰任何存储。
    """
    provider = str(provider_id or "")
    size = scan_batch_size(batch_size)
    level = str(tier or bank_dedupe.DEFAULT_TIER)
    exact = group_duplicates(pool_rows, [])
    pool = [_pool_entry(row) for row in pool_rows]
    pool_keys = {entry["text_key"] for entry in pool}
    candidates_in = [_candidate_entry(row) for row in pool_rows]
    batch_groups = list(exact["groups"])
    batch_drops = set(exact["drop_ids"])
    covered = set(batch_drops) | {str(group["keep"]) for group in batch_groups}

    main_hits: dict[str, set[str]] = {}
    # 两侧候选分开攒：批内成对（peer_best）与主库命中（bank_best）。
    # 合成时按原实现的先后（批内先比、主库后比）取更优的那侧：主库那侧只有在
    # **档位更靠前**时才顶掉批内那侧，同档仍留批内——与 collect_candidates 逐字一致。
    # 分开攒还解决一件事：批内那条「后来才确认主库也有同题」的保留者一旦成了确定档，
    # 原来指向它的批内候选就不该再算数，而主库那侧的最优仍然在手里（不必重扫）。
    peer_best: dict[str, dict[str, Any]] = {}
    bank_best: dict[str, dict[str, Any]] = {}
    compared = 0          # 与主库逐字比的次数：跨页累计，受 MAX_COMPARE 约束
    peer_compared = 0      # 批内成对的次数：每轮重算，不进游标（续扫重跑是幂等的）
    truncated = False
    stats = {"text_reused": 0, "text_recomputed": 0,
             "fp_reused": 0, "fp_recomputed": 0}

    done = 0
    page = 1
    skip_until = ""
    resumed_from: dict[str, Any] | None = None
    if isinstance(resume, dict):
        start_page = _int_or(resume.get("page"), 0)
        if start_page > 0:
            page = start_page
            skip_until = str(resume.get("id") or "")
            done = max(0, _int_or(resume.get("done"), 0))
            compared = max(0, _int_or(resume.get("compared"), 0))
            truncated = bool(resume.get("truncated"))
            for item in resume.get("candidates") or []:
                _seed_candidate(item, main_hits, peer_best, bank_best)
            resumed_from = {"page": page, "id": skip_until, "done": done}

    # ① 批内成对：池内行只在内存里，代价跟批大小走，与库有多大无关。
    certain_now = _certain_ids(batch_groups, batch_drops, main_hits)
    for entry in candidates_in:
        if entry["id"] in certain_now or not entry["surface"]:
            continue
        best = peer_best.get(entry["id"])
        for peer in candidates_in:
            if peer is entry or peer["id"] in certain_now:
                continue
            if peer_compared >= MAX_COMPARE:
                truncated = True
                break
            peer_compared += 1
            if peer["type"] != entry["type"]:
                continue
            verdict = _pair_confidence(entry, peer)
            if not _better(verdict, best, level):
                continue
            best = {**verdict, "item_id": entry["id"], "reason": "batch",
                    "keep_id": peer["id"], "existing_id": "", "fingerprint": ""}
        if best is not None:
            peer_best[entry["id"]] = best
        if peer_compared >= MAX_COMPARE:
            truncated = True
            break

    # ② 主库逐页：主库原文只在这一页里存活。
    total = 0
    # 批次号按「整体第几批」编号：续扫从第 2 页开始，这一页就是第 2 批，不从 1 重数。
    batch_index = page - 1
    last_id = ""
    while page <= MAX_PAGES:
        rows, total = bank_row_page(provider, page, size)
        batch_index += 1
        if not rows:
            batch_index -= 1
            break
        certain_now = _certain_ids(batch_groups, batch_drops, main_hits)
        pending = [entry for entry in candidates_in
                   if entry["id"] not in certain_now and entry["surface"]]
        processed = 0
        page_last_id = ""
        for row in rows:
            row_id = str(row.get("id") or "")
            if skip_until:
                if row_id <= skip_until:
                    # 续扫时这一页已被上次扫过：行已计入 done，但游标必须照旧立得住，
                    # 否则「整页被跳过」会把游标写成空串，再断一次就要从页首重数。
                    page_last_id = row_id
                    continue
                skip_until = ""
            processed += 1
            page_last_id = row_id
            _text_key_of, fingerprint = _row_keys(provider, row, pool_keys, stats)
            if fingerprint:
                main_hits.setdefault(fingerprint, set()).add(row_id)
            if not pending or compared >= MAX_COMPARE:
                continue
            row_type = str(row.get("type") or "")
            if not any(entry["type"] == row_type for entry in pending):
                continue
            bank_row = _bank_entry(row)
            for entry in pending:
                if entry["type"] != row_type:
                    continue
                if compared >= MAX_COMPARE:
                    truncated = True
                    break
                compared += 1
                verdict = _pair_confidence(
                    entry, bank_row,
                    answer_state=answers_agree(bank_row["answer"], entry["answer"]))
                if not _better(verdict, bank_best.get(entry["id"]), level):
                    continue
                bank_best[entry["id"]] = {**verdict, "item_id": entry["id"],
                                          "reason": "bank", "keep_id": "",
                                          "existing_id": row_id, "fingerprint": ""}
        done += processed
        last_id = page_last_id or last_id
        snapshot = _snapshot(pool, batch_groups, batch_drops, covered, main_hits,
                             peer_best, bank_best, level, done=done, total=total,
                             page=page, batch_index=batch_index, size=size,
                             cursor={"page": page, "id": last_id},
                             compared=compared, truncated=truncated,
                             stats=stats, resumed_from=resumed_from)
        if on_progress is not None:
            on_progress(snapshot)
        if total and done >= total:
            break
        page += 1

    return _snapshot(pool, batch_groups, batch_drops, covered, main_hits,
                     peer_best, bank_best, level, done=done, total=total, page=page,
                     batch_index=batch_index, size=size,
                     cursor={"page": page, "id": last_id},
                     compared=compared, truncated=truncated, stats=stats,
                     resumed_from=resumed_from)


def _seed_candidate(item: Any, main_hits: dict[str, set[str]],
                    peer_best: dict[str, dict[str, Any]],
                    bank_best: dict[str, dict[str, Any]]) -> None:
    """续扫：把上一轮已落盘的候选取回累加器（确定档补回主库命中，其余按来源归位）。"""
    if not isinstance(item, dict):
        return
    item_id = str(item.get("item_id") or "")
    if not item_id:
        return
    if str(item.get("level") or "") == "certain":
        fingerprint = str(item.get("fingerprint") or "")
        existing_id = str(item.get("existing_id") or "")
        if fingerprint and existing_id:
            main_hits.setdefault(fingerprint, set()).add(existing_id)
        return
    if str(item.get("reason") or "") == "bank":
        bank_best[item_id] = dict(item)
    else:
        peer_best[item_id] = dict(item)


def _row_keys(provider: str, row: dict[str, Any], pool_keys: set[Any],
              stats: dict[str, int]) -> tuple[Any, str]:
    """一行主库题的（文字键, 指纹）；指纹为空串表示「文字键不命中池内题，图不用算」。

    增量口径：stamp 没变就整行跳过归一，命中缓存；stamp 变了才重算文字键，
    图哈希也只在文字键命中池内题时才算。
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


def _certain_ids(batch_groups: list[dict[str, Any]], batch_drops: set[str],
                 main_hits: dict[str, set[str]]) -> set[str]:
    """当前已知「确定重复」的池内题号：批内组落选者 ＋ 已确认主库也有同题的保留者。"""
    certain = set(batch_drops)
    for group in batch_groups:
        if str(group.get("fingerprint") or "") in main_hits:
            certain.add(str(group["keep"]))
    return certain


def _first_hit(main_hits: dict[str, set[str]], fingerprint: Any) -> str:
    """同一指纹命中多道主库题时取题号最小的那道（与原实现 sorted(ids)[0] 同口径）。"""
    ids = main_hits.get(str(fingerprint or ""))
    return min(ids) if ids else ""


def _snapshot(pool: list[dict[str, Any]], batch_groups: list[dict[str, Any]],
              batch_drops: set[str], covered: set[str],
              main_hits: dict[str, set[str]],
              peer_best: dict[str, dict[str, Any]],
              bank_best: dict[str, dict[str, Any]],
              level: str, *, done: int, total: int, page: int, batch_index: int,
              size: int, cursor: dict[str, Any], compared: int, truncated: bool,
              stats: dict[str, int],
              resumed_from: dict[str, Any] | None) -> dict[str, Any]:
    """把累加器拍成本轮摘要：候选（含确定档）＋账目＋进度游标。"""
    certain: dict[str, dict[str, Any]] = {}
    for group in batch_groups:
        fingerprint = str(group.get("fingerprint") or "")
        hit = _first_hit(main_hits, fingerprint)
        existing = hit if str(group.get("reason") or "") == "batch" else ""
        reason = "bank" if existing else "batch"
        members = ([group["keep"], *group["drop"]]
                   if (existing and group.get("keep")) else list(group["drop"]))
        for item_id in members:
            certain[str(item_id)] = {
                "item_id": str(item_id), "reason": reason,
                "keep_id": str(group.get("keep") or "") if reason == "batch" else "",
                "existing_id": existing, "level": "certain",
                "label": LEVEL_LABELS_TEXT["certain"], "percent": 100,
                "fingerprint": fingerprint, "similarity": 1.0, "signals": [],
            }
    bank_groups: list[dict[str, Any]] = []
    for entry in pool:
        if entry["id"] in covered:
            continue
        hit = _first_hit(main_hits, entry["fingerprint"])
        if not hit:
            continue
        bank_groups.append({"reason": "bank", "keep": "", "drop": [entry["id"]],
                            "fingerprint": entry["fingerprint"], "existing_id": hit})
    bank_groups.sort(key=lambda group: group["drop"][0])
    # 主库分组的落选者也是「确定」档的候选（原实现由 group_duplicates 的 bank 组一并给出，
    # 分批读里 bank 组是扫出来的，候选得在这里补上——否则续扫时这条命中接不回来）。
    for group in bank_groups:
        item_id = str(group["drop"][0])
        certain[item_id] = {
            "item_id": item_id, "reason": "bank", "keep_id": "",
            "existing_id": str(group.get("existing_id") or ""),
            "level": "certain", "label": LEVEL_LABELS_TEXT["certain"],
            "percent": 100, "fingerprint": str(group.get("fingerprint") or ""),
            "similarity": 1.0, "signals": [],
        }

    pooled = dict(certain)
    for item_id in set(peer_best) | set(bank_best):
        if item_id in pooled:
            continue
        candidate: dict[str, Any] | None = None
        peer = peer_best.get(item_id)
        # 批内那侧的对端若已经成了确定档，这一条批内候选就不算数（原实现在比较前
        # 就把它排除出对端）；主库那侧的最优仍在手里，直接顶上，不必重扫。
        if peer is not None and str(peer.get("keep_id") or "") not in certain:
            candidate = peer
        bank = bank_best.get(item_id)
        if bank is not None and (candidate is None
                                 or bank_dedupe.level_rank(bank["level"])
                                 < bank_dedupe.level_rank(candidate["level"])):
            candidate = bank
        if candidate is not None:
            pooled[item_id] = candidate
    ranked = sorted(pooled.values(),
                    key=lambda item: (item["item_id"],
                                      bank_dedupe.level_rank(item["level"])))
    kept = ranked[:MAX_CANDIDATES]
    dropped = max(0, len(ranked) - len(kept))
    bank_drops = sorted(group["drop"][0] for group in bank_groups)
    return {
        "scanned": len(pool),
        "main_scanned": int(total or done),
        "done": int(done),
        "total": int(total or 0),
        "page": int(page),
        "batch": int(batch_index),
        "batches": _page_count(int(total or 0), size),
        "batch_size": int(size),
        "cursor": dict(cursor),
        "resumed_from": resumed_from,
        "compared": int(compared),
        "truncated": bool(truncated or dropped),
        "dropped": dropped,
        "tier": level,
        "candidates": kept,
        "candidate_count": len(kept),
        "groups": list(batch_groups) + bank_groups,
        "drop_ids": sorted(batch_drops),
        "bank_drop_ids": bank_drops,
        "redundant": len(batch_drops) + len(bank_drops),
        "batch_redundant": len(batch_drops),
        "bank_redundant": len(bank_drops),
        "text_keys_reused": int(stats["text_reused"]),
        "text_keys_recomputed": int(stats["text_recomputed"]),
        "fingerprints_reused": int(stats["fp_reused"]),
        "fingerprints_recomputed": int(stats["fp_recomputed"]),
    }
