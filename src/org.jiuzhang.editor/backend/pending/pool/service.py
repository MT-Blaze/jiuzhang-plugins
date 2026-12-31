'重题池（军令 #32 · 第四步）：跨批次存活的重题候选，与四个裁决动作。'
from __future__ import annotations
import copy
from typing import Any
from jzo_plugin_sdk import wire
from .. import assets
from ..batch import batches
from ..dedupe import engine as dedupe
from ...questions import store as questions
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk.documents import SOURCE_FIELDS
from jzo_plugin_sdk.errors import BankError
from jzo_plugin_sdk import dedupe as bank_dedupe
from ..db import (
    PENDING_ASSET_URI_PREFIX,
    POOL_ID_RE,
    PendingConflict,
    PendingError,
    PendingNotFound,
    connect,
    new_pool_action_id,
    new_pool_id,
)
from ..meta.rules import contract_probe, ensure_contract_defaults
from .meta import (
    FIELD_LABELS as META_FIELD_LABELS,
    REQUIRED_UNIQUE_FIELDS,
    SOURCE_TITLE_FIELD,
    TYPE_LABELS,
    meta_diff as _meta_diff,
    meta_value as _unique_values,
    resolutions as _resolutions,
)
from .source import update_document  # noqa: F401
ACTIONS = ("merge_metadata", "add_solution", "keep_separate", "delete")
ANSWER_GATED = ("merge_metadata", "add_solution")
class PoolActionRefused(PendingError):
    """动作被规则锁死（当前只有「答案明确不同」），带机读码给前端上锁用。"""
    def __init__(self, message: str, *, code: str, action: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.action = action
        self.detail = detail
def _label(level: str) -> str:
    return dedupe.LEVEL_LABELS_TEXT.get(str(level or ""), "")
def _row_view(row: Any) -> dict[str, Any]:
    """列表视图：一条一题，带档位角标与可解释数字，不带两侧文档（详情接口才给）。"""
    level = str(row["level"] or "")
    return {
        "pool_id": str(row["pool_id"]),
        "item_id": str(row["item_id"]),
        "batch_id": str(row["batch_id"] or ""),
        "source_name": str(row["source_name"] or ""),
        "provider_id": str(row["provider_id"] or ""),
        "main_id": str(row["main_id"] or ""),
        "level": level,
        "label": _label(level),
        "percent": int(row["percent"] or 0),
        "similarity": float(row["similarity"] or 0.0),
        "signals": _json_list(row["signals_json"]),
        "asset_count": len(_json_list(row["assets_json"])),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }
def _json_list(raw: Any) -> list[Any]:
    try:
        value = wire.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []
def _json_object(raw: Any) -> dict[str, Any]:
    try:
        value = wire.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}
def _pool_row(pool_id: str) -> Any:
    if not POOL_ID_RE.match(str(pool_id or "")):
        raise PendingNotFound("重题池编号不合法")
    con = connect()
    try:
        row = con.execute("SELECT * FROM duplicate_pool WHERE pool_id = ?",
                          (str(pool_id),)).fetchone()
    finally:
        con.close()
    if row is None:
        raise PendingNotFound("重题池里没有这一条")
    return row
MAX_POOL_PAGE = 200
def list_pool(*, tier: Any = None, limit: Any = None,
              offset: Any = None) -> dict[str, Any]:
    '池子列表：默认按「像的程度」降序（判据 5.2 的排序口径由数据层给足）。'
    level = bank_dedupe.normalize_tier(tier) if tier else None
    page_size = _page_number(limit, MAX_POOL_PAGE)
    start = max(0, _page_number(offset, 0))
    con = connect()
    try:
        rows = con.execute(
            "SELECT * FROM duplicate_pool ORDER BY percent DESC, item_id ASC"
        ).fetchall()
    finally:
        con.close()
    items = [_row_view(row) for row in rows]
    if level is not None:
        items = [item for item in items if bank_dedupe.accepts(item["level"], level)]
    total = len(items)
    if page_size:
        items = items[start:start + page_size]
    return {"items": items, "total": total, "tier": level or "",
            "default_tier": bank_dedupe.DEFAULT_TIER,
            "limit": page_size, "offset": start}
def _page_number(value: Any, cap: int) -> int:
    '分页参数归一：不是整数就当没传（0），负数当 0，上限夹到 cap。'
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    if number <= 0:
        return 0
    if cap and number > cap:
        return cap
    return number
def get_entry(pool_id: str, *, tier: Any = None) -> dict[str, Any]:
    """一条详情：左右两侧**完整文档**（供纯渲染对比）＋置信度明细＋当前档位。"""
    row = _pool_row(pool_id)
    entry = _row_view(row)
    entry["incoming"] = _json_object(row["doc_json"])
    entry["assets"] = _json_list(row["assets_json"])
    existing: dict[str, Any] = {}
    main_id = entry["main_id"]
    if main_id:
        try:
            existing = backend_client.call("bank.provider", "get_question", main_id)
        except BankError:
            entry["existing_missing"] = True
    entry["existing"] = existing
    entry["meta_diff"] = _meta_diff(existing, entry["incoming"])
    answer_state = dedupe.answer_mismatch(existing.get("answer"),
                                                 entry["incoming"].get("answer"))
    entry["answer"] = {
        "same": None if answer_state is None else not answer_state,
        "mismatch": answer_state is True,
        "main": dedupe.answer_key(existing.get("answer")),
        "incoming": dedupe.answer_key(entry["incoming"].get("answer")),
    }
    entry["locked_actions"] = [action for action in ANSWER_GATED if answer_state is True]
    entry["tier"] = bank_dedupe.normalize_tier(tier) if tier else bank_dedupe.DEFAULT_TIER
    entry["confidence"] = {
        "level": entry["level"],
        "label": entry["label"],
        "percent": entry["percent"],
        "similarity": entry["similarity"],
        "signals": entry["signals"],
        "tier": entry["tier"],
        "accepted": bool(entry["level"]) and bank_dedupe.accepts(entry["level"],
                                                                 entry["tier"]),
    }
    return entry
def _adjudicated_item_ids(con: Any) -> set[str]:
    """已裁决的进来题号：``pool_actions`` 里有过任何动作就永久占坑，不许复活。"""
    return {str(row["item_id"]) for row in con.execute(
        "SELECT DISTINCT item_id FROM pool_actions WHERE item_id <> ''")}
def _source_name(con: Any, batch_id: str) -> str:
    row = con.execute("SELECT source_name FROM batches WHERE batch_id = ?",
                      (batch_id,)).fetchone()
    return str(row["source_name"] or "") if row is not None else ""
_PENDING_COLUMNS = ("id, batch_id, doc_json, assets_json, origin,"
                   " created_at, updated_at, seq")
def _copy_row_assets(asset_list: list[Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    '把这一条的成品图逐份复制进 ``pool_assets/``，返回（池内资产清单，旧 uri → 新 uri）。'
    copied: list[dict[str, Any]] = []
    mapping: dict[str, str] = {}
    for asset in asset_list:
        if not isinstance(asset, dict) or not str(asset.get("name") or ""):
            continue
        old_name = str(asset["name"])
        entry = assets.copy_pending_asset_to_pool(asset)
        copied.append(entry)
        mapping[PENDING_ASSET_URI_PREFIX + old_name] = str(entry["uri"])
    return copied, mapping
def _swap_doc_uris(document_text: str, mapping: dict[str, str]) -> str:
    '把已序列化的题目文档里的池内图地址换成重题池的那一份。'
    text = document_text
    for old_uri, new_uri in mapping.items():
        text = text.replace(old_uri, new_uri)
    return text
def admit_from_scan(batch_id: str, *, provider_id: Any = None, tier: Any = None,
                    state: dict[str, Any] | None = None) -> dict[str, Any]:
    '**抽走**：一条事务里把初查命中的题从待审池搬进重题池（判据 3.5／3.6／4.1／4.2）。'
    state = dedupe.scan_state(batch_id) if state is None else dict(state)
    if str(state.get("status") or "") != "done":
        return {
            "batch_id": str(batch_id),
            "admitted": 0,
            "evicted": 0,
            "skipped_adjudicated": 0,
            "status": str(state.get("status") or "pending"),
            "code": str(state.get("code") or ""),
            "message": str(state.get("message") or "本批还没有可用的初查结论"),
            "pool_id": "",
        }
    limit = bank_dedupe.normalize_tier(tier if tier else state.get("tier"))
    resolved_provider = str(provider_id or state.get("provider_id") or "")
    candidates = [
        item for item in (state.get("candidates") or [])
        if str(item.get("reason") or "") == "bank"
        and str(item.get("existing_id") or "")
        and bank_dedupe.accepts(str(item.get("level") or ""), limit)
    ]
    con = connect()
    admitted: list[str] = []
    skipped_adjudicated = 0
    skipped: dict[str, list[str]] = {"missing_pending": [], "missing_asset": [],
                                     "already_in_pool": []}
    created_assets: list[dict[str, Any]] = []
    touched_batches: set[str] = set()
    try:
        con.execute("BEGIN IMMEDIATE")
        adjudicated = _adjudicated_item_ids(con)
        now = questions.now_iso()
        for candidate in candidates:
            item_id = str(candidate.get("item_id") or "")
            if not item_id or item_id in adjudicated:
                skipped_adjudicated += 1
                continue
            row = con.execute(
                f"SELECT {_PENDING_COLUMNS} FROM pending_questions WHERE id = ?",
                (item_id,),
            ).fetchone()
            if row is None:
                skipped["missing_pending"].append(item_id)
                continue
            if con.execute("SELECT 1 FROM duplicate_pool WHERE item_id = ?",
                           (item_id,)).fetchone() is not None:
                skipped["already_in_pool"].append(item_id)
                continue
            item_batch = str(row["batch_id"] or batch_id)
            try:
                pool_assets, mapping = _copy_row_assets(_json_list(row["assets_json"]))
            except PendingError:
                skipped["missing_asset"].append(item_id)
                continue
            created_assets.extend(pool_assets)
            doc_text = _swap_doc_uris(
                wire.dumps(_json_object(row["doc_json"]), ensure_ascii=False), mapping)
            con.execute(
                "INSERT OR IGNORE INTO duplicate_pool (pool_id, item_id, batch_id,"
                " source_name, provider_id, main_id, level, percent, similarity,"
                " signals_json, doc_json, assets_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_pool_id(), item_id, item_batch, _source_name(con, item_batch),
                    resolved_provider, str(candidate.get("existing_id") or ""),
                    str(candidate.get("level") or ""), int(candidate.get("percent") or 0),
                    float(candidate.get("similarity") or 0.0),
                    wire.dumps(candidate.get("signals") or [], ensure_ascii=False),
                    doc_text,
                    wire.dumps(pool_assets, ensure_ascii=False),
                    now, now,
                ),
            )
            if not con.execute("SELECT changes()").fetchone()[0]:
                continue                      # 唯一索引挡住的那次不算搬走，也不许删待审行
            cursor = con.execute("DELETE FROM pending_questions WHERE id = ?", (item_id,))
            if cursor.rowcount != 1:
                raise PendingConflict(
                    f"抽走失败：{item_id} 已进重题池，但待审池里那条没能删掉，整批回滚。")
            touched_batches.add(item_batch)
            admitted.append(item_id)
        for moved_batch in sorted(touched_batches):
            batches.refresh_batch(con, moved_batch)
        scan_persisted = bool(dedupe.persist_scan_in_txn(con, batch_id, state))
        con.commit()
    except BaseException:
        con.rollback()
        assets.drop_pool_assets(created_assets)
        raise
    finally:
        con.close()
    return {
        "batch_id": str(batch_id),
        "admitted": len(admitted),
        "admitted_item_ids": admitted,
        "evicted": len(admitted),
        "evicted_item_ids": admitted,
        "scan_persisted": scan_persisted,
        "skipped_adjudicated": skipped_adjudicated,
        "skipped_missing_pending": skipped["missing_pending"],
        "skipped_missing_asset": skipped["missing_asset"],
        "already_in_pool": skipped["already_in_pool"],
        "batches": _batch_cards(touched_batches),
        "status": "done",
        "tier": limit,
        "total": len(list_pool()["items"]),
    }
def _batch_cards(batch_ids: set[str]) -> list[dict[str, Any]]:
    '抽完之后把动过的批次卡片读回来（另起只读连接，事务已经提交了）。'
    if not batch_ids:
        return []
    con = connect()
    try:
        con.execute("BEGIN")  # 只读事务：本连接一行都不写
        try:
            cards: list[dict[str, Any]] = []
            for text in sorted(batch_ids):
                row = batches.batch_row(con, text)
                if row is None:
                    continue
                live = int(con.execute(
                    "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (text,)
                ).fetchone()[0])
                cards.append(batches.batch_card(row, live))
            return cards
        finally:
            con.rollback()
    finally:
        con.close()
def _answer_gate(row: Any, main: dict[str, Any], action: str) -> None:
    """答案明确不同 → 合并元数据与新增解析一起锁死（判据 4.8）。"""
    incoming = _json_object(row["doc_json"])
    if dedupe.answer_mismatch(main.get("answer"), incoming.get("answer")) is not True:
        return
    raise PoolActionRefused(
        "这一条与主库那道题的答案明确不同：合并会把两套互相矛盾的解法并到一道题上。"
        "请改走「不重复（分开存）」或删除。",
        code="answer_mismatch",
        action=action,
        main_answer=dedupe.answer_key(main.get("answer")),
        incoming_answer=dedupe.answer_key(incoming.get("answer")),
    )
def _source_entry(document: dict[str, Any]) -> dict[str, Any] | None:
    """池内这条的来源卷（只留契约认识的字段），没有原卷标题就当没有来源。"""
    raw = document.get("source")
    if not isinstance(raw, dict) or not str(raw.get(SOURCE_TITLE_FIELD) or "").strip():
        return None
    allowed = set(SOURCE_FIELDS)
    entry = {key: value for key, value in raw.items() if key in allowed}
    return entry or None
def _extra_sources(provider_id: str, main: dict[str, Any],
                   extra: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    '主库已挂的原卷整组读回来，加上池里这一条，按「同卷同题号只记一次」去重。'
    primary = main.get("source") if isinstance(main.get("source"), dict) else {}
    primary_key = (str(primary.get(SOURCE_TITLE_FIELD) or ""),
                   str(primary.get("question_no") or ""))
    allowed = set(SOURCE_FIELDS)
    try:
        mounted = backend_client.call("bank.provider", "question_sources", str(main.get("id") or ""))["items"]
    except BankError:
        mounted = []
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in mounted:
        entry = {key: value for key, value in item.items() if key in allowed}
        key = (str(entry.get(SOURCE_TITLE_FIELD) or ""), str(entry.get("question_no") or ""))
        if key == primary_key or key in seen:
            continue
        seen.add(key)
        merged.append(entry)
    if extra is not None:
        key = (str(extra.get(SOURCE_TITLE_FIELD) or ""), str(extra.get("question_no") or ""))
        if key != primary_key and key not in seen:
            merged.append(extra)
    return merged or None
def merge_metadata(pool_id: str, *, resolutions: Any = None) -> dict[str, Any]:
    '只并元数据：来源追加。'
    row = _pool_row(pool_id)
    main = _require_main(row)
    _answer_gate(row, main, "merge_metadata")
    incoming = _json_object(row["doc_json"])
    diff = _meta_diff(main, incoming)
    chosen = _resolutions(resolutions)
    missing = [field for field in diff["requires_resolution"] if field not in chosen]
    if missing:
        raise PoolActionRefused(
            "题型或难度两边不同，必须先决定保留哪一边再合并。",
            code="meta_conflict",
            action="merge_metadata",
            conflicts=[item for item in diff["conflicts"] if item["field"] in missing],
            requires_resolution=diff["requires_resolution"],
        )
    patch: dict[str, Any] = {}
    changed: dict[str, Any] = {}
    conflicts: list[dict[str, Any]] = []
    for field in REQUIRED_UNIQUE_FIELDS:
        main_value = _unique_values(main, field)
        incoming_value = _unique_values(incoming, field)
        if main_value == incoming_value:
            continue
        if chosen.get(field) == "incoming":
            patch[field] = incoming_value
            changed[field] = incoming_value
        elif not main_value and incoming_value:
            patch[field] = incoming_value
            changed[field] = incoming_value
    main_grade = str(main.get("grade") or "").strip()
    incoming_grade = str(incoming.get("grade") or "").strip()
    if main_grade and incoming_grade and main_grade != incoming_grade:
        conflicts.append({"field": "grade", "main": main_grade, "incoming": incoming_grade})
    elif not main_grade and incoming_grade:
        patch["grade"] = incoming_grade
        changed["grade"] = incoming_grade
    extra = _source_entry(incoming)
    sources = _extra_sources(row["provider_id"], main, extra)
    merged_source = extra is not None and sources is not None
    if merged_source:
        changed["source_appended"] = extra
    if patch or sources is not None:
        backend_client.call("bank.provider", "update_question", str(row["main_id"]),
                             patch or {}, sources=sources)
    return _finish(row, "merge_metadata", {
        "main_id": str(row["main_id"]),
        "changed": changed,
        "conflicts": conflicts,
        "question": backend_client.call("bank.provider", "get_question", str(row["main_id"])),
        "message": "已并入元数据，题面与答案未动。" if changed else "没有可并的元数据。",
    })
def add_solution(pool_id: str) -> dict[str, Any]:
    '把池里这条的解析接成主库那道题的下一个解法，并追加来源（判据 4.5）。'
    row = _pool_row(pool_id)
    main = _require_main(row)
    _answer_gate(row, main, "add_solution")
    from ...ingest.intake import solution_fields
    from ...ingest.answer_extract import solution_text as _solution_text
    incoming = _json_object(row["doc_json"])
    body = _solution_text(incoming)
    if not body:
        raise PendingError("这一条没有解析，没有能并成新解法的内容")
    base = str(main.get("solution") or "")
    mapping = assets.copy_pool_assets_to_uploads(_json_list(row["assets_json"]))
    rewritten = dict(incoming)
    rewritten["solution"] = assets.rewrite_uri_text(body, mapping)
    if isinstance(rewritten.get("solutions"), list):
        rewritten["solutions"] = [
            {**item, "content": assets.rewrite_uri_text(str(item.get("content") or ""), mapping)}
            if isinstance(item, dict) else item
            for item in rewritten["solutions"]
        ]
    structured = solution_fields.add_solutions(main, rewritten)
    if structured is not None:
        patch, ordinal = structured
    else:
        ordinal = base.count("**解法") + 1
        patch = {"solution": bank_dedupe.append_solution(base, rewritten["solution"], ordinal)}
    extra = _source_entry(incoming)
    sources = _extra_sources(row["provider_id"], main, extra)
    try:
        question = backend_client.call("bank.provider", "update_question", str(row["main_id"]),
                                        patch, sources=sources)
    except BaseException:
        assets.remove_uploaded_copies(mapping)
        raise
    return _finish(row, "add_solution", {
        "main_id": str(row["main_id"]),
        "solution_ordinal": ordinal,
        "source_appended": extra if sources is not None and extra else None,
        "question": question,
        "message": f"已并为主库那道题的{bank_dedupe.solution_label(ordinal)}。",
    })
def keep_separate(pool_id: str) -> dict[str, Any]:
    '当一道独立新题写进主库：主库原题不动，闸门照走**显式动作**（判据 4.6/5.5）。'
    row = _pool_row(pool_id)
    document = copy.deepcopy(_json_object(row["doc_json"]))
    document = ensure_contract_defaults(document)
    document.pop("id", None)
    missing = _missing_required(document)
    if missing:
        return {
            "ok": False,
            "action": "keep_separate",
            "pool_id": str(row["pool_id"]),
            "item_id": str(row["item_id"]),
            "main_id": str(row["main_id"] or ""),
            "written": False,
            "kept_in_pool": True,
            "missing": missing,
            "message": "这一条缺项，未写入主库：" + "、".join(missing) + "。请补齐后再裁决。",
        }
    asset_list = _json_list(row["assets_json"])
    mapping = assets.copy_pool_assets_to_uploads(asset_list)
    assets.rewrite_asset_uris(document, mapping)
    try:
        questions.validate_question(contract_probe(document))
        question = backend_client.call("bank.provider", "create_question", document)
    except questions.QuestionValidationError as error:
        assets.remove_uploaded_copies(mapping)
        return {
            "ok": False,
            "action": "keep_separate",
            "pool_id": str(row["pool_id"]),
            "item_id": str(row["item_id"]),
            "main_id": str(row["main_id"] or ""),
            "written": False,
            "kept_in_pool": True,
            "missing": [str(text) for text in (error.errors or [])],
            "message": "这一条不符合契约，未写入主库，仍留在池里。",
        }
    except BaseException:
        assets.remove_uploaded_copies(mapping)
        raise
    return _finish(row, "keep_separate", {
        "main_id": str(row["main_id"] or ""),
        "created_id": str(question.get("id") or ""),
        "question": question,
        "message": "已作为独立新题存入主库，主库原题未动。",
    })
def delete_entry(pool_id: str) -> dict[str, Any]:
    """只删池内这条与它在 ``pool_assets/`` 里的成品图；主库与批次一个字节都不动（判据 4.7）。"""
    row = _pool_row(pool_id)
    result = _finish(row, "delete", {
        "main_id": str(row["main_id"] or ""),
        "message": "已从池里删除，主库原题未动。",
    })
    return result
_ACTS = {
    "merge_metadata": merge_metadata,
    "add_solution": add_solution,
    "keep_separate": keep_separate,
    "delete": delete_entry,
}
def act(pool_id: str, action: Any, *, resolutions: Any = None) -> dict[str, Any]:
    '四个动作的唯一入口：动作名不认就是不认，不做「猜一个最像的」。'
    choice = str(action or "").strip()
    if choice not in _ACTS:
        raise PendingError(f"不认识的池内动作：{action}（只收 {'、'.join(ACTIONS)}）")
    if choice == "merge_metadata":
        return merge_metadata(pool_id, resolutions=resolutions)
    return _ACTS[choice](pool_id)
def _require_main(row: Any) -> dict[str, Any]:
    main_id = str(row["main_id"] or "")
    if not main_id:
        raise PendingError("这一条没有配主库原题，不能并进主库")
    return backend_client.call("bank.provider", "get_question", main_id)
def _missing_required(document: dict[str, Any]) -> list[str]:
    """入库两项先点名（答案、占位符），剩下的交给契约整体校验。"""
    missing: list[str] = []
    answer = document.get("answer")
    if answer is None or (isinstance(answer, str) and not answer.strip()):
        missing.append("答案")
    if _placeholder_hits(document):
        missing.append("占位符未清")
    return missing
_PLACEHOLDER_MARKS = ("（待识别", "(待识别", "待补", "【待", "___", "[公式图")
def _placeholder_hits(document: dict[str, Any]) -> list[str]:
    """题面里还留着识别占位文就是没审完——这三处都是正文，藏不住。"""
    haystack = [str(document.get("stem") or ""), str(document.get("solution") or "")]
    for option in (document.get("options") or []):
        body = option.get("content") if isinstance(option, dict) else option
        haystack.append(str(body or ""))
    return [mark for mark in _PLACEHOLDER_MARKS if any(mark in text for text in haystack)]
def _drop_unreferenced_assets(row: Any) -> int:
    '裁决退场时收掉这条在 ``pool_assets/`` 里的成品图（判据 4.7 的最终形态）。'
    return assets.drop_pool_assets(_json_list(row["assets_json"]))
def _finish(row: Any, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    '一条事务里做两件事：写裁决记录（审计＋防复活）与让条目退场（判据 4.9）。'
    record = {key: value for key, value in payload.items() if key != "question"}
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO pool_actions (action_id, pool_id, item_id, batch_id, main_id,"
            " action, result_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_pool_action_id(), str(row["pool_id"]), str(row["item_id"]),
                str(row["batch_id"] or ""), str(row["main_id"] or ""), action,
                wire.dumps(record, ensure_ascii=False), questions.now_iso(),
            ),
        )
        cursor = con.execute("DELETE FROM duplicate_pool WHERE pool_id = ?",
                             (str(row["pool_id"]),))
        if cursor.rowcount == 0:
            raise PendingConflict("这一条已经被处理过了")
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {
        "ok": True,
        "action": action,
        "pool_id": str(row["pool_id"]),
        "item_id": str(row["item_id"]),
        "batch_id": str(row["batch_id"] or ""),
        "main_id": str(row["main_id"] or ""),
        "written": action in ("merge_metadata", "add_solution", "keep_separate"),
        "removed_from_pool": True,
        "deleted_assets": _drop_unreferenced_assets(row),
        **payload,
    }
