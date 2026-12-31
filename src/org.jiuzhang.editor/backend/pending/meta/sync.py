'把公共元数据真正落到题目文档与主库：契约影子、同步判定与字段白名单。'
from __future__ import annotations
import copy
import secrets
import sqlite3
from typing import Any
from jzo_plugin_sdk import wire
from jzo_plugin_sdk.naming import semester_applies
from ...questions import store as questions
from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk import capabilities as services
from ..batch.batches import (
    batch_row,
    read_approved,
)
from ..db import (
    UPLOAD_ASSET_URI_PREFIX,
    connect,
)
from .autofill import display_name_of
from .clears import cleared_fields_of
from .ids import (
    META_ID_FIELDS,
    editor_slot,
)


def contract_probe(document: dict[str, Any]) -> dict[str, Any]:
    '把暂存文档投影成「契约形状」的影子，用它跑真正的 Schema 校验。'
    probe = copy.deepcopy(document)
    probe["id"] = "q_" + secrets.token_hex(12)
    probe["schema_version"] = "2.1"
    images = probe.get("images")
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict):
                image["uri"] = UPLOAD_ASSET_URI_PREFIX + "_probe.png"
    return probe


def _non_empty(value: Any) -> bool:
    return value not in (None, "", [], {})


def batch_schools(meta: dict[str, Any]) -> list[dict[str, Any]]:
    '批次所选学校的字典实体（按 school_id/school_ids 取当前名称与地区）。'
    from . import dictionary
    ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
    if not ids and str(meta.get("school_id") or "").strip():
        ids = [str(meta.get("school_id")).strip()]
    if not ids:
        return []
    try:
        return dictionary.get_schools(ids, strict=False)
    except Exception:  # noqa: BLE001
        return []


def _names_of(schools: list[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for row in schools:
        for key in ("full_name", "short_name"):
            value = str(row.get(key) or "").strip()
            if value:
                names.add(value)
    return names


def school_name_texts(meta: dict[str, Any]) -> set[str]:
    '批次所选学校的当前名称文本（只用于识别旧文本快照，不写回题目）。'
    return _names_of(batch_schools(meta))


def apply_source_meta(source: Any, meta: dict[str, Any], *,
                      school_names: set[str] | None = None,
                      schools: list[dict[str, Any]] | None = None
                      ) -> dict[str, Any]:
    """按批次权威覆盖一份来源条目：空值（没填）不动原值；学校只认 ID。

    学校 ID 是权威；名称文本（school / exam_org_name / body）只在同步时按 ID
    从字典派生展示快照，读侧始终按 ID 取字典当前值，旧文本不会盖过字典名。
    """
    updated = dict(source) if isinstance(source, dict) else {}
    if meta.get("_name_only"):
        # 改卷名只更新卷名（paper_title），学校/地区/考试层级等一律不碰。
        if _non_empty(meta.get("paper_title")):
            updated["paper_title"] = display_name_of(str(meta.get("paper_title")).strip())[:120]
        name = display_name_of(
            str(meta.get("display_name") or meta.get("source_name") or "").strip())
        if name:
            updated["paper_title"] = name[:120]
        return updated
    cleared = cleared_fields_of(meta)
    body_cleared = "body" in cleared
    region_cleared = "region" in cleared
    # 老师明确清空：先把题目里继承的旧字段删掉，后面的「空值不动」不会把它们留下。
    if body_cleared:
        for key in ("school", "school_ids", "school_id", "body", "exam_org_name"):
            updated.pop(key, None)
    if region_cleared:
        updated.pop("region", None)
    if "year" in cleared:
        updated.pop("year", None)
        updated.pop("academic_year", None)
    if "grade" in cleared:
        updated.pop("grade", None)
    for key in ("exam_type", "month", "mock_round", "semester"):
        if key in cleared:
            updated.pop(key, None)
    exam_level = str(meta.get("exam_level") or "").strip()
    national = exam_level == "全国统考"
    if _non_empty(meta.get("paper_title")):
        updated["paper_title"] = display_name_of(str(meta.get("paper_title")).strip())[:120]
    name = display_name_of(
        str(meta.get("display_name") or meta.get("source_name") or "").strip())
    if name:
        updated["paper_title"] = name[:120]
    if "year" not in cleared and _non_empty(meta.get("year")):
        updated["year"] = int(meta["year"])
    if national or region_cleared:
        updated.pop("region", None)
    elif _non_empty(meta.get("region")):
        updated["region"] = str(meta["region"])
    if "exam_type" not in cleared and _non_empty(meta.get("exam_type")):
        updated["exam_type"] = str(meta["exam_type"])
    exam_type = str(meta.get("exam_type") or "")
    for field, relevant in (
        ("month", True),
        ("mock_round", exam_type in ("模考", "模拟考")),
        ("semester", semester_applies(exam_type)),
    ):
        value = meta.get(field)
        if field in cleared:
            continue
        if relevant and _non_empty(value):
            updated[field] = value
    school_ids = [] if body_cleared else [
        str(item) for item in (meta.get("school_ids") or []) if str(item)]
    if not school_ids and not body_cleared and str(meta.get("school_id") or "").strip():
        school_ids = [str(meta.get("school_id")).strip()]
    entities = schools if schools is not None else (batch_schools(meta) if school_ids else [])
    names = school_names if school_names is not None else _names_of(entities)
    if school_ids:
        updated["school_ids"] = school_ids
        updated["school_id"] = school_ids[0]
        by_id = {str(row.get("id") or ""): row for row in entities if isinstance(row, dict)}
        primary = by_id.get(school_ids[0]) or (entities[0] if entities else None)
        if primary:
            short = str(primary.get("short_name") or primary.get("full_name") or "").strip()
            full = str(primary.get("full_name") or primary.get("short_name") or "").strip()
            if short:
                updated["school"] = short
                updated["body"] = short
            if full:
                updated["exam_org_name"] = full
            # 学校实体所在地是权威：地区跟学校走；老师明确清空地区时留空。
            if not region_cleared:
                school_region = str(primary.get("region") or "").strip()
                if school_region:
                    updated["region"] = school_region
                elif _non_empty(meta.get("region")):
                    updated["region"] = str(meta["region"])
        else:
            # 字典暂时取不到实体时不保留旧名称文本盖过 ID；ID 本身已经落全。
            updated.pop("school", None)
            updated.pop("exam_org_name", None)
            updated.pop("body", None)
    else:
        if not body_cleared and _non_empty(meta.get("body")):
            updated["body"] = str(meta["body"])
        old_org = str(updated.get("exam_org_name") or "").strip()
        if old_org and old_org in names:
            updated.pop("exam_org_name", None)
        if not body_cleared and _non_empty(meta.get("exam_org_name")):
            updated["exam_org_name"] = str(meta["exam_org_name"])
    return updated


def apply_meta_to_document(document: dict[str, Any], meta: dict[str, Any],
                           *, validate: bool = True,
                           school_names: set[str] | None = None,
                           schools: list[dict[str, Any]] | None = None
                           ) -> tuple[bool, str, list[str]]:
    '把公共元数据（含卷名）写进一道题的 ``source`` 与根字段 ``grade``；显式清空会删旧继承值。'
    notes: list[str] = []
    cleared = cleared_fields_of(meta)
    document["source"] = apply_source_meta(
        document.get("source"), meta, school_names=school_names, schools=schools)
    if meta.get("_name_only"):
        return True, "", notes
    slot = editor_slot(document)
    slot.pop("subject", None)
    slot.pop("subject_id", None)
    if "region" in cleared:
        slot.pop("region_id", None)
    if "exam_level" in cleared:
        slot.pop("exam_level", None)
        slot.pop("exam_level_id", None)
    if "exam_type" in cleared:
        slot.pop("exam_type_id", None)
    if "grade" in cleared:
        slot.pop("grade_id", None)
        document.pop("grade", None)
    exam_level = str(meta.get("exam_level") or "").strip()
    if exam_level:
        slot["exam_level"] = exam_level
    if "exam_level" in cleared:
        slot.pop("exam_level_id", None)
    elif _non_empty(meta.get("exam_level_id")):
        slot["exam_level_id"] = int(meta["exam_level_id"])
    for field in META_ID_FIELDS:
        if field == "subject_id":
            continue
        if field == "region_id" and "region" in cleared:
            slot.pop("region_id", None)
            continue
        if field == "exam_level_id" and "exam_level" in cleared:
            continue
        if field == "exam_type_id" and "exam_type" in cleared:
            continue
        if field == "grade_id" and "grade" in cleared:
            continue
        value = meta.get(field)
        if _non_empty(value):
            slot[field] = int(value)
    # 学校实体所在地兜底：选了学校但批次 meta 没带 region_id 时，扩展里也按学校落。
    if "region" not in cleared and not _non_empty(meta.get("region_id")):
        ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
        if not ids and str(meta.get("school_id") or "").strip():
            ids = [str(meta.get("school_id")).strip()]
        pool = schools if schools is not None else (batch_schools(meta) if ids else [])
        primary = next((row for row in pool if isinstance(row, dict)
                        and str(row.get("id") or "") in ids[:1]), None)
        try:
            region_id = int((primary or {}).get("region_id"))
        except (TypeError, ValueError):
            region_id = 0
        if region_id > 0:
            slot["region_id"] = region_id
    if cleared:
        slot["cleared_fields"] = sorted(cleared)
    else:
        slot.pop("cleared_fields", None)
    grade = str(meta.get("grade") or "").strip()
    if grade:
        document["grade"] = grade
    if not validate:
        return True, "", notes
    try:
        questions.validate_question(contract_probe(document))
    except questions.QuestionValidationError as exc:
        return False, f"同步后不合契约：{exc.errors[0] if exc.errors else '未知'}", notes
    return True, "", notes


def sync_batch_sources(con: sqlite3.Connection, batch_id: str,
                       meta: dict[str, Any], *, validate: bool = False
                       ) -> tuple[int, int, list[str]]:
    '把公共元数据同步给这一批**池子里**的所有题：只改 source / grade / 编辑器扩展。'
    rows = con.execute(
        "SELECT id, doc_json FROM pending_questions WHERE batch_id = ?"
        " ORDER BY seq ASC, id ASC",
        (batch_id,),
    ).fetchall()
    synced = 0
    skipped = 0
    warnings: list[str] = []
    now = questions.now_iso()
    schools = batch_schools(meta)
    names = _names_of(schools)
    for row in rows:
        try:
            document = wire.loads(row["doc_json"])
        except (TypeError, ValueError):
            skipped += 1
            warnings.append(f"{row['id']}：文档损坏，未同步")
            continue
        if not isinstance(document, dict):
            skipped += 1
            warnings.append(f"{row['id']}：文档损坏，未同步")
            continue
        before = wire.dumps(document, ensure_ascii=False, separators=(",", ":"))
        ok, reason, notes = apply_meta_to_document(
            document, meta, validate=validate, school_names=names, schools=schools)
        if not ok:
            skipped += 1
            warnings.append(f"{row['id']}：{reason}")
            continue
        after = wire.dumps(document, ensure_ascii=False, separators=(",", ":"))
        if after != before:
            con.execute(
                "UPDATE pending_questions SET doc_json = ?, updated_at = ? WHERE id = ?",
                (after, now, row["id"]),
            )
        synced += 1
        warnings.extend(f"{row['id']}：{note}" for note in notes)
    return synced, skipped, warnings


def _sources_of(question_id: str) -> list[dict[str, Any]]:
    try:
        found = backend_client.call("bank.provider", "question_sources", question_id)
    except Exception:  # noqa: BLE001 — 老 provider 没有这个方法就退回主来源
        return []
    items = found.get("items") if isinstance(found, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _slot_of(source: Any) -> tuple[str, str]:
    if not isinstance(source, dict):
        return "", ""
    return (str(source.get("paper_title") or ""), str(source.get("question_no") or ""))


def match_titles_for(meta: dict[str, Any], extra: Any = None) -> set[str]:
    titles = {str(item) for item in (extra or []) if str(item).strip()}
    for key in ("display_name", "source_name"):
        value = str(meta.get(key) or "").strip()
        if value:
            titles.add(value)
            titles.add(display_name_of(value))
    block = meta.get("autofill") if isinstance(meta.get("autofill"), dict) else {}
    original = str(block.get("source_name") or "").strip()
    if original:
        titles.add(original)
        titles.add(display_name_of(original))
    return {item for item in titles if item.strip()}


def _upsert_schools(plugin_id: str, meta: dict[str, Any],
                    seen: set[str]) -> list[str]:
    from . import dictionary
    ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
    if not ids and str(meta.get("school_id") or "").strip():
        ids = [str(meta.get("school_id")).strip()]
    ids = [item for item in ids if item and item not in seen]
    if not ids:
        return []
    warnings: list[str] = []
    try:
        schools = dictionary.get_schools(ids, strict=False)
    except Exception as exc:  # noqa: BLE001
        return [f"学校字典没登记（{exc}）"]
    for school in schools:
        ident = str(school.get("id") or "")
        if not ident or ident in seen:
            continue
        try:
            backend_client.call("bank.provider", "upsert_school", school,
                                str(meta.get("region") or ""))
            seen.add(ident)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"学校 {ident} 没登记进题库（{exc}）")
    return warnings


def sync_approved_sources(batch_id: str, meta: dict[str, Any], *,
                          match_titles: Any = None) -> tuple[int, list[str]]:
    '批次权威覆盖本批**已入库**且来源匹配本卷的题：只改公共字段，其他来源原样保留。'
    con = connect()
    try:
        row = batch_row(con, batch_id)
        if row is None:
            return 0, []
        approved = read_approved(row)
        batch_source_name = str(row["source_name"] or "")
    finally:
        con.close()
    if not approved:
        return 0, []
    titles = match_titles_for(meta, [*(match_titles or []), batch_source_name])
    warnings: list[str] = []
    patched = 0
    try:
        plugin_id = services.active("bank.provider") or ""
    except Exception as exc:  # noqa: BLE001 — 题库不可用不该打断池子里的同步
        return 0, [f"已入库的题没补写：题库不可用（{exc}）"]
    seen_schools: set[str] = set()
    warnings.extend(_upsert_schools(plugin_id, meta, seen_schools))
    schools = batch_schools(meta)
    names = _names_of(schools)
    for item in approved:
        question_id = str(item.get("question_id") or "")
        if not question_id:
            continue
        try:
            current = backend_client.call("bank.provider", "get_question", question_id)
        except Exception as exc:  # noqa: BLE001 — 单题失败不牵连别的题
            warnings.append(f"{question_id}：已入库的题没补写（{exc}）")
            continue
        if not isinstance(current, dict):
            continue
        primary = current.get("source") if isinstance(current.get("source"), dict) else {}
        candidates = _sources_of(question_id)
        if not candidates:
            candidates = [primary] if primary else []
        matched = [entry for entry in candidates
                   if str(entry.get("paper_title") or "").strip() in titles]
        if not matched and isinstance(current.get("source"), dict):
            if str(primary.get("paper_title") or "").strip() in titles:
                matched = [primary]
        if not matched:
            item_title = str(item.get("paper_title") or "").strip()
            if item_title and item_title in titles and primary:
                matched = [primary]
        if not matched:
            continue
        patched_any = False
        for entry in matched:
            old_slot = _slot_of(entry)
            base = copy.deepcopy(primary) if _slot_of(primary) == old_slot else copy.deepcopy(entry)
            # question_sources 附带的读侧辅助键不属于契约 source，回写前摘掉。
            base.pop("source_id", None)
            base.pop("grade", None)
            working = copy.deepcopy(current)
            working["source"] = copy.deepcopy(base)
            ok, reason, notes = apply_meta_to_document(
                working, meta, validate=False, school_names=names, schools=schools)
            if not ok:
                warnings.append(f"{question_id}：{reason}")
                continue
            new_source = working.get("source") if isinstance(working.get("source"), dict) else base
            new_grade = str(working.get("grade") or "")
            new_exts = working.get("extensions") if isinstance(working.get("extensions"), dict) else {}
            cleared_set = cleared_fields_of(meta)
            patch: dict[str, Any] = {"source": new_source, "extensions": new_exts}
            if new_grade:
                patch["grade"] = new_grade
            elif "grade" in cleared_set and str(current.get("grade") or ""):
                patch["grade"] = ""
            if old_slot != _slot_of(new_source) or _slot_of(entry) != _slot_of(primary):
                patch["source_match"] = {"paper_title": old_slot[0], "question_no": old_slot[1]}
            ext_changes = {
                key: value for key, value in new_exts.items()
                if value != (current.get("extensions") or {}).get(key)
            }
            changed = (new_source != base) or bool(ext_changes)
            if new_grade and new_grade != str(current.get("grade") or ""):
                changed = True
            if "grade" in cleared_set and str(current.get("grade") or ""):
                changed = True
            if not changed:
                continue
            # 只发送发生变化的扩展命名空间，内部派生命名空间绝不回写。
            if ext_changes:
                patch["extensions"] = ext_changes
            else:
                patch.pop("extensions", None)
            try:
                backend_client.call("bank.provider", "update_question", question_id, patch)
            except Exception as exc:  # noqa: BLE001 — 同上
                warnings.append(f"{question_id}：已入库的题没补写（{exc}）")
                continue
            patched += 1
            patched_any = True
            warnings.extend(f"{question_id}：{note}" for note in notes)
    return patched, warnings


def sync_dictionary_schools(provider_id: str, document: dict[str, Any],
                            *, seen: set[str] | None = None) -> None:
    '入库前把题目用到的学校登记进题库，ID 原样沿用（同批同一学校只 upsert 一次）。'
    from . import dictionary
    source = document.get("source")
    if not isinstance(source, dict):
        return
    ids = [str(item) for item in (source.get("school_ids") or []) if str(item)]
    primary = str(source.get("school_id") or "")
    if primary and primary not in ids:
        ids.insert(0, primary)
    if not ids:
        return
    cache = seen if seen is not None else set()
    pending = [ident for ident in ids if ident not in cache]
    if not pending:
        return
    schools = dictionary.get_schools(pending, strict=False)
    for school in schools:
        ident = str(school.get("id") or "")
        if not ident or ident in cache:
            continue
        backend_client.call("bank.provider", "upsert_school", school,
                            str(source.get("region") or ""))
        cache.add(ident)
