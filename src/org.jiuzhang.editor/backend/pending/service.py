"""中转站（待审核池）：录题端与主库之间的**批次制**物理隔离暂存。

老师录完的题不再直接砸进主库，而是先落进「中转站」，他看过、点头了才转成
正式题目入库。这一层存在的全部理由就是**隔离**，所以四件事必须各归各位：

1. **库文件独立**：``<工作区>/pending.db``，与主库 ``banks/<题库插件>.db``
   不是一个文件。中转站炸了，主库照常读写。
2. **配图独立**：``<工作区>/pending_assets/``。题目在池子里期间，配图不进
   ``uploads/``——被否决的题连一张图都不会留在主库的资源目录里。
3. **号段独立**：池子里的题目 id 一律 ``p_`` 前缀，绝不占用主库的 ``q_`` 号段。
   被否决的题连号都不占，将来入库的正式题号也就不会被它顶掉。
4. **批次独立**：一批来自同一份原卷的题挂在同一个 ``batch_id``（``B-001`` 起）
   下。批次表另记三样东西：录入时间、**原文件只读副本**的路径、批次总题数与
   未审数。未审数归零时，原文件副本与本批切图**物理删除**——磁盘不养废纸。

入库那一刻只做一件事：把暂存文档里的 ``p_`` 换成底座新签发的 ``q_``，把配图
从 ``pending_assets/`` 搬进 ``uploads/``，然后把这一条从 ``pending.db`` 里删掉。
**题库主权始终在底座**（AGENTS §3）：id 与时间戳由底座签发，插件给什么都不作数。

查重口径与 core-bank 的指纹引擎同源（``bank_dedupe``），但配图这一维按**内容
哈希**计：池子里的图叫 ``pimg_x.png``、主库里的图叫 ``img_x.png``，同一个文件
两个名字，按文件名比永远比不上，按内容哈希比才是真的同一张图。

四块实现在同目录（PLUGIN_SPEC §2.8 的单文件上限口径，Python 侧同理）：

- ``pending/db.py``       —— 库文件、号段、结构版本迁移与字典基线；
- ``pending/batch/batches.py``  —— 批次与条目的读写（``batches`` / ``pending_questions``）；
- ``pending/batch/bank_batches.py`` —— 批次生命周期（立批、挂页图、整批删、剔重收口）；
- ``pending/assets.py``   —— 暂存配图与原文件只读副本的落盘、入库时的搬迁；
- ``pending/dedupe/engine.py``   —— 与 core-bank 同源的查重口径（配图按内容哈希比）；
- ``pending/meta/rules.py``     —— 公共元数据规则与向题目文档的同步。

本文件留「审核动作」这一层：暂存（save_draft）、改公共元数据（set_batch_meta）、
存入主库（approve）、彻底删除（delete_pending），以及批次收口时的物理清理。
"""

from __future__ import annotations

import copy
import hashlib
import threading
from typing import Any

from jzo_plugin_sdk import wire
from ..ingest import answer_extract
from ..ingest.answer_join import strip_relative_images
from ..ingest.intake import math_wrap, notation
from .dedupe import engine as dedupe
from .dedupe import exam_dup
from ..questions import store as questions
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk.errors import BankError
from jzo_plugin_sdk import dedupe as bank_dedupe
from .assets import (
    backup_path,
    decode_data_url,
    drop_assets,
    move_assets_to_uploads,
    restore_assets,
    rewrite_asset_uris,
    store_source_backup,
    write_pending_asset,
)
from .batch.bank_batches import (
    BatchPurgeError,
    _page_entries,
    _settle_batch,
    create_batch as _create_batch_impl,
    delete_batch,
    purge_batch_duplicates,
    set_batch_pages,
    set_batch_route,
)
from .batch.batches import (
    batch_card,
    batch_list,
    batch_row,
    find_source_batch,
    get_pending,
    item_parts,
    list_batch_questions,
    next_seq,
    read_batch_route,
    read_meta,
    refresh_batch,
    remember_approved,
)
from .db import (
    BATCH_ID_RE,
    MAX_BATCH_QUESTIONS,
    PENDING_ASSET_URI_PREFIX,
    PENDING_ID_RE,
    SOURCE_SHA256_RE,
    PendingConflict,
    PendingDuplicate,
    PendingDuplicateAnswer,
    PendingError,
    PendingNotFound,
    batch_label,
    connect,
    local_now,
    new_pending_id,
    next_batch_id,
)
from .batch.finish import finish_pending
from . import image_blacklist
from .dedupe.engine import (
    answer_key,
    answer_mismatch,
    find_duplicate,
    similarity_report,
)
from .meta import autofill_store
from .meta.rules import (
    apply_meta_to_document,
    clean_text,
    contract_probe,
    ensure_contract_defaults,
    meta_history,
    normalize_batch_meta,
    remember_meta,
    sync_approved_sources,
    sync_batch_sources,
    sync_dictionary_schools,
)


def find_source_batch_by_sha(source_sha256: Any) -> dict[str, Any] | None:
    """文件级查重（v14）：同 sha 的已导入批次（含已录完）；没有就回 None。

    只是把批次层的只读查询抬到审核动作层的门面上，解析器（ingest）不必知道
    批次表长什么样。判据全在 pending.batch.batches.find_source_batch。
    """
    return find_source_batch(source_sha256)


def find_source_name_matches(source_name: Any) -> list[dict[str, Any]]:
    """文件名归一后相同的其它批次（仅提示）。"""
    from .batch import batches as batch_mod

    return batch_mod.find_source_name_matches(source_name)


def create_batch(*, source_backup: Any = "", source_name: Any = "",
                 scan: bool = False, file_time: Any = None,
                 source_sha256: Any = "") -> dict[str, Any]:
    """立批次后立刻按原文件名预填公共元数据（值 + 字典 ID + 每个字段的来源）。

    预填是**加法**：失败一个字都不写，绝不把已经立好的批次带崩；
    幂等与「不覆盖手填」的规矩全在 ``meta/autofill_store.prefill_batch`` 里。
    ``file_time`` 是源文件时间（宿主上传时带的 ``file_mtime``）：只给文件名里
    没写的年份与月份兜底，拿不到就留空，绝不用「当前时间」瞎填。
    """
    result = _create_batch_impl(source_backup=source_backup,
                                source_name=source_name, scan=scan,
                                source_sha256=source_sha256)
    from .meta import autofill_store

    try:
        autofill_store.prefill_batch(result.get("batch_id"), source_name,
                                     file_time=file_time)
    except Exception:  # noqa: BLE001 - 预填失败不许拦住立批
        pass
    return result


def _page_no(item: Any) -> int | None:
    """一条暂存内容来自原卷第几页；没给或给坏了就回 ``None``（编辑回池时保留原页号）。"""
    raw = item.get("page_no") if isinstance(item, dict) else None
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return max(1, value)


def queue_exam_check(batch_id: Any) -> bool:
    """题目落池后的试卷级内容查重回填（daemon 线程，结论写进批次 route_json）。"""
    target = str(batch_id or "").strip()
    if not target:
        return False
    threading.Thread(target=exam_dup.check_batch_exam_duplicate,
                     args=(target,),
                     name="jzo-exam-check", daemon=True).start()
    return True


def queue_evidence_review(batch_id: Any) -> bool:
    """题目落池后的原页证据复核（daemon 线程；只记诊断，不阻断入库）。"""
    target = str(batch_id or "").strip()
    if not target:
        return False
    try:
        from ..ingest.evidence import runner as evidence_runner

        return evidence_runner.queue_batch(target)
    except Exception:  # noqa: BLE001 - 复核挂接失败绝不拦录题
        import logging

        logging.getLogger(__name__).exception("原页证据复核挂接失败：%s", target)
        return False


def queue_meta_classify(batch_id: Any) -> bool:
    """题目落池后的 AI 元数据补全（难度/模块/知识点，daemon 线程）。"""
    target = str(batch_id or "").strip()
    if not target:
        return False

    def _work() -> None:
        import asyncio
        import logging

        from .meta import ai_classify

        try:
            asyncio.run(ai_classify.classify_batch_metadata(target))
        except Exception:  # noqa: BLE001 - 补全失败只记日志，不拦录题
            logging.getLogger(__name__).exception("元数据补全线程失败：批次 %s", target)

    threading.Thread(target=_work, name="jzo-meta-classify", daemon=True).start()
    return True


def save_draft(items: Any, *, batch_id: Any = None, source_backup: Any = "",
               source_name: Any = "", origin: Any = "",
               page_images: Any = None, position: Any = "",
               file_time: Any = None, source_sha256: Any = "",
               queue_dedupe: bool = False) -> dict[str, Any]:
    """把一道题或一批题存进中转站（**存为待审**）。

    - ``batch_id`` 给了就并进那一批；没给就新开一批（``B-001`` 起）。
    - ``source_backup`` 是原文件只读副本在工作区 ``data/`` 里的相对路径；
      批次未审数归零时底座会**物理删掉**它，磁盘不留废纸。
    - ``source_name`` 是原文件名（老师拖进来的那份），只作展示，不参与解析。
    - ``file_time`` 是源文件时间：只给文件名里没写的年份与月份兜底，拿不到就留空。
    - ``page_images`` 是这一批的原卷页面图（批次层，不挂题身）；``None`` 表示
      这次暂存不动页面图，数组表示用这一份替换（重导 / 解析完成时给）。
    - ``position="top"`` 把新题排在批次最前（老师刚框选切出来的题要立刻看见）；
      不传就按老规矩续在末尾。就地更新已有条目时位置不动。
    - 录题阶段不做题级查重：``queue_dedupe`` 仅为兼容旧调用方保留，不再排任何查重任务。
    - 返回批次卡片与新题 id，前端据此刷新列表。

    一条都不写是失败：宁可报错，也不让老师以为存进去了。
    """
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list) or not items:
        raise PendingError("没有要暂存的题目")
    if len(items) > MAX_BATCH_QUESTIONS:
        raise PendingError(f"一次最多暂存 {MAX_BATCH_QUESTIONS} 道题")
    backup_text = str(source_backup or "").strip()
    backup = backup_path(backup_text)
    name_text = clean_text(source_name, 120)
    # 原文件内容指纹（v14）：只有解析通道知道原文件字节；手写暂存传空串，
    # 空串就是「这一批没有内容指纹」，绝不与别的批次误配。
    sha_text = str(source_sha256 or "").strip().lower()
    if sha_text and not SOURCE_SHA256_RE.match(sha_text):
        raise PendingError("原文件指纹不合法")
    pages = _page_entries(page_images)

    prepared: list[tuple[dict[str, Any], list[dict[str, Any]], str, int | None]] = []
    for item in items:
        payload, assets, pending_id = item_parts(item)
        document, stored = _prepare_document(payload, assets, pending_id or None)
        prepared.append((document, stored, pending_id, _page_no(item)))

    now = questions.now_iso()
    created_now = not str(batch_id or "").strip()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        target_batch = str(batch_id or "").strip()
        if target_batch:
            if not BATCH_ID_RE.match(target_batch):
                raise PendingError("批次编号不合法")
            if batch_row(con, target_batch) is None:
                raise PendingNotFound("中转站里没有这个批次")
        else:
            target_batch = next_batch_id(con)
            con.execute(
                "INSERT INTO batches"
                " (batch_id, label, created_at, updated_at, source_backup, source_name,"
                "  source_sha256, total, pending_count, assets_json, page_assets_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)",
                (target_batch, batch_label(local_now()), now, now, backup_text, name_text,
                 sha_text, "[]",
                 wire.dumps(pages or [], ensure_ascii=False, separators=(",", ":"))),
            )
        if pages is not None:
            # 重导 / 解析完成：这一批的原卷页以本次为准，旧清单整体换掉。
            con.execute(
                "UPDATE batches SET page_assets_json = ? WHERE batch_id = ?",
                (wire.dumps(pages, ensure_ascii=False, separators=(",", ":")), target_batch),
            )
        current = batch_row(con, target_batch)
        # 公共元数据是这一批的「共同出处」：每次暂存都按批次上的那一份重写，
        # 插件只报自己看得见的字段也抹不掉学校 ID 与标准名。
        batch_meta = read_meta(current) if current is not None else {}
        if batch_meta:
            # 库里只存主键：规则层要名字，读出来先按字典反查。
            batch_meta = autofill_store.hydrate_names(batch_meta, con=con)
        if batch_meta:
            for document, _stored, _pending_id, _page in prepared:
                ok, reason, _notes = apply_meta_to_document(document, batch_meta)
                if not ok:
                    raise PendingError("这一批的公共元数据与题目对不上：" + reason)
        if backup_text and not str((current or {"source_backup": ""})["source_backup"] or ""):
            con.execute(
                "UPDATE batches SET source_backup = ? WHERE batch_id = ?",
                (backup_text, target_batch),
            )
        if name_text and not str((current or {"source_name": ""})["source_name"] or ""):
            con.execute(
                "UPDATE batches SET source_name = ? WHERE batch_id = ?",
                (name_text, target_batch),
            )
        # 老批次（v14 前建的、或回填时副本已不在）没有内容指纹：这次带了就补上，
        # 下次再拖同一份文件才认得出。已有指纹的批次一个字都不动。
        if sha_text and current is not None and "source_sha256" in current.keys() \
                and not str(current["source_sha256"] or ""):
            con.execute(
                "UPDATE batches SET source_sha256 = ? WHERE batch_id = ?",
                (sha_text, target_batch),
            )
        names: list[str] = []
        inserted = 0
        seq = next_seq(con, target_batch)
        if str(position or "") == "top":
            # 新题置顶：次序号取现有最小值再减一，刷新后仍排在最前且互不重号。
            row_top = con.execute(
                "SELECT MIN(seq) AS low FROM pending_questions WHERE batch_id = ?",
                (target_batch,),
            ).fetchone()
            if row_top is not None and row_top["low"] is not None:
                seq = int(row_top["low"]) - 1
        for document, stored, pending_id, page_no in prepared:
            if pending_id:
                # 就地更新：号、批次与未审数都不动，只换内容。次序号也不动——
                # 老师改的是这一道题，它在批次里的位置还是原来那个位置。
                names.extend(str(item.get("name") or "") for item in _replace_pending(
                    con, pending_id, document, stored, page_no))
                continue
            con.execute(
                "INSERT INTO pending_questions"
                " (id, batch_id, doc_json, assets_json, origin, created_at, updated_at, seq, page_no)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    document["id"], target_batch,
                    wire.dumps(document, ensure_ascii=False, separators=(",", ":")),
                    wire.dumps(stored, ensure_ascii=False, separators=(",", ":")),
                    str(origin or "")[:64], now, now, seq, page_no or 1,
                ),
            )
            seq += 1
            inserted += 1
            names.extend(str(item.get("name") or "") for item in stored)
        row = batch_row(con, target_batch)
        merged = list(wire.loads(row["assets_json"] or "[]"))
        merged.extend(name for name in names if name)
        con.execute(
            "UPDATE batches SET total = total + ?, assets_json = ?, updated_at = ?"
            " WHERE batch_id = ?",
            (inserted, wire.dumps(merged, ensure_ascii=False, separators=(",", ":")),
             now, target_batch),
        )
        refresh_batch(con, target_batch)
        live = int(con.execute(
            "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (target_batch,)
        ).fetchone()[0])
        card = batch_card(batch_row(con, target_batch), live)
        con.commit()
    except BaseException:
        con.rollback()
        for _document, stored, _pending_id, _page in prepared:
            drop_assets(stored)
        raise
    finally:
        con.close()
    if created_now:
        # 新批次第一次落题：按原文件名把公共元数据预填好（值与字典 ID 一起），
        # 老师点进这一批时面板直接读现成的值。失败一个字都不写，不许拦住落池。
        try:
            autofill_store.prefill_batch(target_batch, name_text, file_time=file_time)
        except Exception:  # noqa: BLE001 - 预填失败不许拦住落池
            pass
    return {
        "batch_id": target_batch,
        "batch": card,
        # 录题阶段已取消题级后台查重：恒为 False，保留此键兼容旧前端。
        "dedupe_queued": False,
        "saved_ids": [document["id"] for document, _stored, _pending_id, _page in prepared],
        # 新落盘的配图清单：插件切完图要知道底座把字节写到哪个地址去了，
        # 题面里的 uri 得跟着换成真实的那一个，不然题里挂着一张取不到的图。
        "saved_assets": [
            {
                "pending_id": pending_id or document["id"],
                "assets": [
                    {
                        "id": str(asset.get("image_id") or ""),
                        "name": str(asset.get("name") or ""),
                        "uri": PENDING_ASSET_URI_PREFIX + str(asset.get("name") or ""),
                        "mime": str(asset.get("mime") or ""),
                        "bytes": int(asset.get("bytes") or 0),
                    }
                    for asset in stored
                ],
            }
            for document, stored, pending_id, _page in prepared
        ],
    }


def _replace_pending(con: sqlite3.Connection, pending_id: str, document: dict[str, Any],
                     stored_assets: list[dict[str, Any]],
                     page_no: int | None = None) -> list[dict[str, Any]]:
    """就地更新池子里那一条：号、批次与未审数都不动，只换内容。

    旧配图一律留着：题面里的 uri 还指着它，删了就成死链。等这一批审完，
    ``_settle_batch`` 会把本批残留切图一次性清干净。
    """
    row = con.execute(
        "SELECT id, assets_json FROM pending_questions WHERE id = ?", (pending_id,)
    ).fetchone()
    if row is None:
        raise PendingNotFound("中转站里没有这一条")
    merged = list(wire.loads(row["assets_json"] or "[]"))
    known = {str(item.get("name") or "") for item in merged}
    for item in stored_assets:
        name = str(item.get("name") or "")
        if name and name not in known:
            known.add(name)
            merged.append(item)
    document["id"] = pending_id
    con.execute(
        "UPDATE pending_questions SET doc_json = ?, assets_json = ?, updated_at = ?,"
        " page_no = COALESCE(?, page_no) WHERE id = ?",
        (wire.dumps(document, ensure_ascii=False, separators=(",", ":")),
         wire.dumps(merged, ensure_ascii=False, separators=(",", ":")),
         questions.now_iso(), page_no, pending_id),
    )
    return merged


def _prepare_document(payload: Any, assets: Any,
                      pending_id: str | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """把一条内容备成「带 ``p_`` 号的暂存文档 + 落盘的配图清单」。"""
    if not isinstance(payload, dict):
        raise PendingError("缺少待暂存的 question 对象")
    body = {key: value for key, value in payload.items() if key not in ("id", "meta", "pending_id")}
    body["id"] = pending_id or new_pending_id()
    document = questions.prepare_new_question(body)
    # 公式包裹的最后一道闸（2026-12-14）：识别/直取/手工保存最后都汇合到这里。
    # 题面与选项走保守口径；解析与答案允许把裸 LaTeX 命令包成公式，否则答案栏
    # 与解析会把 ``\frac`` 原样露出来。已有公式段与作答位不动，重复执行不变。
    math_wrap.apply_document(document)
    # 未落盘的相对图片引用（如 MinerU 的 ![](images/xxx.jpg)）在入库前统一摘掉：
    # 前端只认 /static、asset:// 等托管地址，留着只会渲染成「（配图未落盘）」。
    from ..ingest.intake import solution_fields
    if isinstance(document.get("stem"), str):
        document["stem"] = strip_relative_images(document["stem"])
    solution_fields.map_texts(document, strip_relative_images)
    for _option in document.get("options") or []:
        if isinstance(_option, dict) and isinstance(_option.get("content"), str):
            _option["content"] = strip_relative_images(_option["content"])
    # 只有解析也能进池子（2026-12-08 主公裁）：能从解析里认出答案就补上去并挂
    # answer_from = "solution" 的来源标记；认不出就让它空着。解答/证明题的答案
    # 本来就是解析本身，一条都不抽。这一步必须在契约校验之前——抽出来的答案要过同一道校验。
    answer_extract.apply(document)
    # 答案写入的最后一关：单选恰好 1 个、多选 2–8 个、字母必须在选项里；
    # 不合规只摘答案并挂 answer_guard 警告，题型/题干原样留待重识别或人工确认。
    answer_extract.enforce_choice_answer(document)
    # 答案/解析字段括号归一：小问标记与数学语境转半角，中文语境保持全角；
    # 审核保存最后一道收口，答案选择字母不受影响。
    notation.normalize_document_parens(document)

    stored_assets: list[dict[str, Any]] = []
    # 图片黑名单（sha256 精确 + pHash 相似）：已在池子里的图先按 uri 核一遍；
    # 新送来的 data URL 在落盘前核一遍。命中的图不写盘、不进 images/options、
    # 正文引用一并摘掉。match_* 命中会自己打 INFO 日志。
    blocked_ids: set[str] = set()
    blocked_uris: set[str] = set()
    for image in document.get("images") or []:
        if not isinstance(image, dict):
            continue
        uri = str(image.get("uri") or "")
        if uri and image_blacklist.match_uri(uri).hit:
            blocked_ids.add(str(image.get("id") or ""))
            blocked_uris.add(uri)
    if assets is not None:
        if not isinstance(assets, list):
            raise PendingError("assets 必须是数组")
        for entry in assets:
            if not isinstance(entry, dict):
                raise PendingError("assets 的每一项都必须是对象")
            image_id = str(entry.get("id") or "").strip()
            if not image_id:
                raise PendingError("配图缺少 id")
            mime, raw = decode_data_url(entry.get("data_url"))
            digest = hashlib.sha256(raw).hexdigest()
            # 落盘前核：字节完全一样或感知相似都算命中，直接不写盘。
            if image_blacklist.match_bytes(raw).hit:
                blocked_ids.add(image_id)
                continue
            name = write_pending_asset(raw, mime)
            stored_assets.append({
                "image_id": image_id,
                "name": name,
                "mime": mime,
                "bytes": len(raw),
                "sha256": digest,
            })
    if blocked_ids or blocked_uris:
        blocked_ids.discard("")
        image_blacklist.drop_blocked(document, blocked_ids, blocked_uris)

    images = document.get("images")
    by_id = {item["image_id"]: item["name"] for item in stored_assets}
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict):
                name = by_id.get(str(image.get("id") or ""))
                if name:
                    image["uri"] = PENDING_ASSET_URI_PREFIX + name

    # 正文里的临时 asset:// 占位一律换成真实地址：题干、选项、解析都可能有图，
    # 前端只认 /static/pending/。逐字段换，别只照顾解析。
    def fill_refs(value: Any) -> Any:
        if not isinstance(value, str) or "asset://" not in value:
            return value
        for image_id, name in by_id.items():
            value = value.replace("asset://" + image_id,
                                  PENDING_ASSET_URI_PREFIX + name)
        return value

    if isinstance(document.get("stem"), str):
        document["stem"] = fill_refs(document["stem"])
    solution_fields.map_texts(document, fill_refs)
    for option in document.get("options") or []:
        if isinstance(option, dict) and isinstance(option.get("content"), str):
            option["content"] = fill_refs(option["content"])

    try:
        questions.validate_question(contract_probe(document))
    except questions.QuestionValidationError:
        drop_assets(stored_assets)
        raise
    return document, stored_assets
def set_batch_meta(batch_id: str, payload: Any) -> dict[str, Any]:
    """改一批的公共元数据，这一批的题**立刻**同步。

    同步两处：池子里的待审题（``source`` 与学校 ID），
    以及这一批已经进主库的题（补写主库的 ``sources``）。
    同步不上的题一条也不动，并如实报出原因。
    """
    from .meta import dictionary

    if not BATCH_ID_RE.match(str(batch_id or "")):
        raise PendingNotFound("批次编号不合法")
    # 先读旧 meta 再规整：老客户端送校名时要先建档，建档会另开连接写字典；
    # 把这一步挪到事务外，避免与本地写锁互相顶住。
    con = connect()
    try:
        row = batch_row(con, batch_id)
        if row is None:
            raise PendingNotFound("中转站里没有这个批次")
        previous = read_meta(row)
        if previous:
            # 库里只有主键：读出来先反查名字，规则层才拼得出标准名、写得出题面出处。
            previous = autofill_store.hydrate_names(previous, con=con)
    finally:
        con.close()
    meta = normalize_batch_meta(payload, previous)
    # 老师改过哪个字段，就在这里记一笔 source=manual：以后的自动预填永不再碰它。
    meta = autofill_store.mark_manual(previous, meta)

    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if batch_row(con, batch_id) is None:
            raise PendingNotFound("中转站里没有这个批次")
        con.execute(
            "UPDATE batches SET meta_json = ?, updated_at = ? WHERE batch_id = ?",
            # 关系型口径：名称字符串不进库，只落主键 + 数值 + 派生标准名。
            (wire.dumps(autofill_store.strip_names(meta), ensure_ascii=False,
                        separators=(",", ":")),
             questions.now_iso(), batch_id),
        )
        # 批次卡片一直读 source_name 这一列做标题：卷名变了就跟着更新。
        # 原文件名底档在 meta.source_name，不在这里写，改卷名不会把它覆盖掉。
        display_name = clean_text(meta.get("display_name"), 120)
        if display_name:
            con.execute(
                "UPDATE batches SET source_name = ? WHERE batch_id = ?",
                (display_name, batch_id),
            )
        synced, skipped, warnings = sync_batch_sources(con, batch_id, meta)
        remember_meta(con, meta)
        refresh_batch(con, batch_id)
        live = int(con.execute(
            "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (batch_id,)
        ).fetchone()[0])
        # G6：同 :205 —— 卡片的所有读数出自本次事务这条连接。
        card = batch_card(batch_row(con, batch_id), live)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()

    patched, bank_warnings = sync_approved_sources(batch_id, meta)
    warnings.extend(bank_warnings)
    return {
        "batch_id": batch_id,
        "batch": card,
        "meta": dictionary.decorate_meta(autofill_store.hydrate_names(meta)),
        "synced": synced,
        "skipped": skipped,
        "patched": patched,
        "warnings": warnings,
    }
# 入库裁决：老师面对「主库已有高度相似题」时的两种**写库动作**。
# 放弃是纯前端动作（什么都不写，题留在池子里等改），所以不在这里。
ACTION_OVERWRITE = "overwrite"
ACTION_MERGE_SOLUTION = "merge_solution"
DERIVED_ACTIONS = (ACTION_OVERWRITE, ACTION_MERGE_SOLUTION)


def duplicate_report(pending_id: str, provider_id: str) -> dict[str, Any]:
    """入库前的后台查重：主库里的同题 / 高度相似题，连同**两侧完整文档**一起回。

    ``incoming`` 是池子里这一条、``existing`` 是主库那一条，两份都给标准结构而不是
    源码文本——插件拿去做左右**渲染**对比（对比渲染，不比源码）。``answer.same``
    为 ``None`` 表示有一边没写答案，此时不作任何裁决。
    """
    item = get_pending(pending_id)
    document = copy.deepcopy(item.get("question") or {})
    report = similarity_report(provider_id, document, item.get("assets") or [])
    report["pending_id"] = pending_id
    report["batch_id"] = str(item.get("batch_id") or "")
    report["incoming"] = document
    report["existing"] = {}
    existing_id = str(report.get("existing_id") or "")
    if existing_id:
        try:
            report["existing"] = backend_client.call("bank.provider", "get_question", existing_id)
        except BankError:
            # 主库那一条刚被别处删掉：报告照发，只是没有可对比的原文。
            report["existing_missing"] = True
    return report


def _refuse_different_answer(provider_id: str, existing_id: str,
                             document: dict[str, Any]) -> None:
    """答案不同就拦：覆盖等于拿错答案盖掉对答案，合并等于把两套矛盾的解法并进一道题。"""
    try:
        current = backend_client.call("bank.provider", "get_question", existing_id)
    except BankError:
        return
    if answer_mismatch(current.get("answer"), document.get("answer")) is not True:
        return
    raise PendingDuplicateAnswer(
        f"主库那道题（{existing_id}）的答案与这一条不同：覆盖会拿这边的答案盖掉那边的，"
        "合并会把两套互相矛盾的解法并进同一道题。请先核对答案，或放弃存入回池子里改。",
        existing_id,
        existing=answer_key(current.get("answer")),
        incoming=answer_key(document.get("answer")),
    )


def _merge_solution(pending_id: str, provider_id: str, existing_id: str,
                    document: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """合并为解析二：主库那道题**一字不动**，只把池子里这条的解析并成下一段解法。

    配图照旧先搬进 ``uploads/`` 再改 URI，因为解析正文里可能引用了池子里的图；
    写库失败就把图搬回去，池子里那条原样留着。
    """
    from ..ingest.intake import solution_fields
    from ..ingest.answer_extract import solution_text

    body = solution_text(document)
    if not body:
        raise PendingError("这一条没有解析，没有能并成「解法二」的内容")
    mapping = move_assets_to_uploads(item.get("assets") or [], pending_id)
    try:
        rewrite_asset_uris(document, mapping)
        current = backend_client.call("bank.provider", "get_question", existing_id)
        structured = solution_fields.add_solutions(current, document)
        if structured is not None:
            patch, ordinal = structured
            question = backend_client.call(
                "bank.provider", "update_question", existing_id, patch)
        else:
            base = str(current.get("solution") or "")
            ordinal = str(base).count("**解法") + 1
            merged = bank_dedupe.append_solution(
                base, str(document.get("solution") or ""), ordinal)
            question = backend_client.call(
                "bank.provider", "update_question", existing_id, {"solution": merged})
    except BaseException:
        restore_assets(mapping)
        raise
    finished = finish_pending(item, pending_id, existing_id)
    return {
        "pending_id": pending_id,
        "question_id": existing_id,
        "created": False,
        "overwritten": False,
        "merged_solution": True,
        "solution_ordinal": ordinal,
        "batch": finished,
        "question": question,
    }


def _refuse_placeholders(document: dict[str, Any]) -> None:
    """占位符判定只留池子那一份，这里只负责在入库前拦下。"""
    from .pool.service import _placeholder_hits

    hits = _placeholder_hits(document or {})
    if hits:
        raise PendingError(
            "题面还有未清占位符：" + "、".join(hits) + "；请补全后再通过。")


def approve(pending_id: str, provider_id: str, *, force: bool = False,
            action: str = "", engine: bool = False,
            document: dict[str, Any] | None = None) -> dict[str, Any]:
    """审核通过（**存入主库**）：``p_`` 转 ``q_`` 落进主库，配图搬进 ``uploads/``。

    顺序是刻意的：先把配图搬进主库资源目录，再写题库——写库失败就把配图搬回去，
    池子里那一条原样留着，绝不出现「图进了主库、题没进」或反过来的半截状态。

    **查重**：主库里已有同题（题型、归一题干、归一选项、配图内容全一致）时，
    默认拦下来并把那道题的 id 报回去，让老师决定怎么处置。三种处置里这个函数收两种：

    - ``force=True`` 或 ``action="overwrite"``：以池子里这条为准覆盖主库那一条，
      题目 id 不变；
    - ``action="merge_solution"``：主库那题原样留着，把这条的解析并成「解法二」；
    - 放弃不写库，题留在池子里，由前端本地收口，不必走到这里。

    **答案不同一律拦**（:class:`PendingDuplicateAnswer`），覆盖与合并两条路都封死：
    那多半是两道不同的题，或者其中一道抄错了答案。
    """
    choice = str(action or "").strip().lower()
    if choice and choice not in DERIVED_ACTIONS:
        raise PendingError(f"不认识的入库动作：{action}（只收 overwrite / merge_solution）")
    overwrite = bool(force) or choice == ACTION_OVERWRITE
    merge = choice == ACTION_MERGE_SOLUTION

    item = get_pending(pending_id)
    exam_dup.guard_approve(item)
    if engine:
        from .batch.engine import approve_engine

        _refuse_placeholders(document if isinstance(document, dict)
                             else item.get("question") or {})
        return approve_engine(pending_id, item, document)
    assets = item.get("assets") or []
    document = copy.deepcopy(item["question"])
    # 旧中转文档没有 3.0 必填的 stem_key/prompt/ordinal：写库端会归一成 3.0 再校验，先补齐再抹池号。
    document = ensure_contract_defaults(document)
    document.pop("id", None)
    _refuse_placeholders(document)

    existing = find_duplicate(provider_id, document, assets)
    if existing and not overwrite and not merge:
        raise PendingDuplicate(
            f"主库已有该题（{existing}），可返回修改或强行覆盖。", existing
        )
    if existing:
        _refuse_different_answer(provider_id, existing, document)
    if existing and merge:
        return _merge_solution(pending_id, provider_id, existing, document, item)

    mapping = move_assets_to_uploads(assets, pending_id)
    rewrite_asset_uris(document, mapping)
    sync_dictionary_schools(provider_id, document)
    try:
        if existing:
            patch = {
                key: document[key]
                for key in ("stem", "options", "answer", "solution", "solutions", "type",
                            "difficulty", "grade", "taxonomy", "tags", "source", "images")
                if key in document
            }
            question = backend_client.call("bank.provider", "update_question", existing, patch)
            created = False
        else:
            question = backend_client.call("bank.provider", "create_question", document)
            created = True
    except BaseException:
        # 写库没过：配图搬回去，池子里那一条原样等老师再审一次。
        restore_assets(mapping)
        raise

    finished = finish_pending(item, pending_id, str(question.get("id") or ""))
    return {
        "pending_id": pending_id,
        "question_id": question.get("id") or "",
        "created": created,
        "overwritten": bool(existing) and not created,
        "merged_solution": False,
        "batch": finished,
        "question": question,
    }


def delete_pending(pending_id: str) -> dict[str, Any]:
    """彻底删除（**彻底删除**）：这一条连同它的配图从中转站消失，主库一个字节都不碰。

    删掉的是「这一道题」，不是「这一批」：批次本身留着，未审数减一。
    """
    item = get_pending(pending_id)
    batch_id = str(item.get("batch_id") or "")
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM pending_questions WHERE id = ?", (pending_id,))
        row = batch_row(con, batch_id)
        if row is not None:
            con.execute(
                "UPDATE batches SET total = MAX(total - 1, 0), updated_at = ?"
                " WHERE batch_id = ?",
                (questions.now_iso(), batch_id),
            )
        refresh_batch(con, batch_id)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    drop_assets(item.get("assets") or [])
    finished = _settle_batch(batch_id)
    return {"pending_id": pending_id, "deleted": True, "batch": finished}




# ---------------------------------------------------------------- 整批后台存入主库
# 全部保存不在前端逐题发 N 次 pending.approve：那会触发 N 次画布重绘/批次重拉，
# 既闪屏又撞宿主 80 次/10 秒的中继限流。这里改成一次调用把整批待审题交给后台
# 线程顺序入库，前端可以立刻退回列表；进度由 approve_job_status 查询。
_APPROVE_JOBS: dict[str, dict[str, Any]] = {}
_APPROVE_JOB_LOCK = threading.Lock()


def _approve_job_snapshot(batch_id: str) -> dict[str, Any]:
    with _APPROVE_JOB_LOCK:
        job = _APPROVE_JOBS.get(batch_id)
        if not job:
            return {"batch_id": batch_id, "status": "idle", "total": 0, "done": 0,
                    "stored": 0, "failed": 0, "errors": [], "started_at": "",
                    "finished_at": ""}
        snapshot = dict(job)
        snapshot["errors"] = [dict(item) for item in job.get("errors") or []]
        return snapshot


def approve_job_status(batch_id: Any) -> dict[str, Any]:
    """查询某批后台整批入库的进度；没有跑过返回 status=idle。"""
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingError("批次编号不合法")
    return _approve_job_snapshot(text)


def _run_approve_job(batch_id: str, provider_id: str, pending_ids: list[str],
                     job: dict[str, Any]) -> None:
    for pending_id in pending_ids:
        error_text = ""
        try:
            approve(pending_id, provider_id, engine=True)
        except Exception as exc:  # noqa: BLE001 - 单题失败不拖垮整批，如实记账
            error_text = str(exc) or type(exc).__name__
        with _APPROVE_JOB_LOCK:
            job["done"] = int(job.get("done") or 0) + 1
            if error_text:
                job["failed"] = int(job.get("failed") or 0) + 1
                errors = job.setdefault("errors", [])
                if len(errors) < 20:
                    errors.append({"pending_id": pending_id,
                                   "message": error_text[:300]})
            else:
                job["stored"] = int(job.get("stored") or 0) + 1
    with _APPROVE_JOB_LOCK:
        job["status"] = "done"
        job["finished_at"] = questions.now_iso()


def start_approve_all(batch_id: Any, provider_id: str) -> dict[str, Any]:
    """把这一批当前待审题交给后台线程逐题存入主库，立刻回进度快照。

    同一批次已有任务在跑时直接返回那份任务，绝不重复起第二个线程。
    题目在开始时按 seq 固定清单；中途被老师删掉/改过的以逐题实际结果为准，
    单题失败留在池子里等人工处理，不影响其余题。
    """
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        raise PendingNotFound("批次编号不合法")
    with _APPROVE_JOB_LOCK:
        current = _APPROVE_JOBS.get(text)
        if current and current.get("status") == "running":
            snapshot = dict(current)
            snapshot["errors"] = [dict(item) for item in current.get("errors") or []]
            return snapshot
    con = connect()
    try:
        if batch_row(con, text) is None:
            raise PendingNotFound("中转站里没有这个批次")
        rows = con.execute(
            "SELECT id FROM pending_questions WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (text,),
        ).fetchall()
    finally:
        con.close()
    pending_ids = [str(row["id"]) for row in rows]
    now = questions.now_iso()
    job: dict[str, Any] = {
        "batch_id": text, "status": "running" if pending_ids else "done",
        "total": len(pending_ids), "done": 0, "stored": 0, "failed": 0,
        "errors": [], "started_at": now, "finished_at": "" if pending_ids else now,
    }
    if pending_ids:
        with _APPROVE_JOB_LOCK:
            _APPROVE_JOBS[text] = job
        threading.Thread(
            target=_run_approve_job,
            args=(text, str(provider_id or ""), pending_ids, job),
            name="jzo-approve-%s" % text, daemon=True,
        ).start()
    else:
        with _APPROVE_JOB_LOCK:
            _APPROVE_JOBS[text] = job
    return _approve_job_snapshot(text)
