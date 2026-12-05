"""把公共元数据真正落到题目文档与主库：契约影子、同步判定与字段白名单。

从 ``rules.py`` 拆出的同目录兄弟文件（AGENTS §9 的 550 行红线）：
rules.py 管「元数据怎么拼、怎么规整」，这里只管「怎么同步进题、同步不过怎么办」。

三条口径：
- **契约影子只换两处**：``contract_probe`` 只把暂存文档的 ``p_`` 号段与
  ``pending_assets/`` 图路换回契约形状，其余字段一字不改，于是「池子里不合规」
  与「入库时不合规」是同一把尺子量出来的；
- **source 是封闭字段集**：白名单外的键会让整题「同步后不合契约」被静默跳过，
  字典主键与考试层级一律落进契约明文允许的 extensions；
- **同步不硬塞**：同步不上的题一条也不动，如实报出原因，绝不为了「同步成功」
  改坏老师已经录好的题。
"""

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
from .ids import (
    META_ID_FIELDS,
    editor_slot,
)

def contract_probe(document: dict[str, Any]) -> dict[str, Any]:
    """把暂存文档投影成「契约形状」的影子，用它跑真正的 Schema 校验。

    暂存文档有两处刻意与契约不同：id 走 ``p_`` 号段，配图 uri 指向
    ``pending_assets/``。影子只把这两处换回契约认可的形状，其余字段一字不改——
    这样「暂存时不合规」与「入库时不合规」是同一把尺子量出来的，
    不会出现「池子里躺着、审核时才发现是废题」。
    """
    probe = copy.deepcopy(document)
    probe["id"] = "q_" + secrets.token_hex(12)
    probe["schema_version"] = "2.1"
    images = probe.get("images")
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict):
                image["uri"] = UPLOAD_ASSET_URI_PREFIX + "_probe.png"
    return probe


def apply_meta_to_document(document: dict[str, Any], meta: dict[str, Any]) -> tuple[bool, str, list[str]]:
    """把公共元数据（含卷名）写进一道题的 ``source`` 与根字段 ``grade``。

    学校只写 ``school_id`` / ``school_ids``，校名一个字节都不进题目文档。
    字典整数主键（地区 / 层级 / 类型 / 学科 / 年级 / 主体）**不往 source 里塞**：契约的 source
    字段集是封闭的，多一个键整题就「同步后不合契约」被静默跳过；它们和考试层级一起落进
    契约允许的 ``extensions["org.jiuzhang.editor"]``，题库写库时再按规范名解析成外键。

    返回 (是否写成功, 失败原因, 提示)。写不成的题**原样留着**并如实上报，
    绝不为了「同步成功」去改坏老师已经录好的题。
    """
    notes: list[str] = []
    source = document.get("source")
    updated = dict(source) if isinstance(source, dict) else {}
    updated.pop("school", None)
    exam_level = str(meta.get("exam_level") or "")
    # 契约的 source 字段集是**封闭的**（白名单里没有 exam_level）：塞进 source 会让整批题
    # 「同步后不合契约」被静默跳过。层级改走契约允许的 extensions，题库侧读同一格即可落列。
    editor_slot(document)["exam_level"] = exam_level
    national = exam_level == "全国统考"
    if meta.get("year"):
        updated["year"] = int(meta["year"])
    # 全国统考没有参考地区与考试主体：旧值一并清掉，绝不让上一版残留。
    if national:
        updated.pop("region", None)
    elif meta.get("region"):
        updated["region"] = str(meta["region"])
    for field in ("body", "exam_type"):
        value = str(meta.get(field) or "")
        if value:
            updated[field] = value
        else:
            updated.pop(field, None)
    # body 是面板给老师看的字（学校简称），exam_org_name 是题库落 dict_exam_orgs 的规范名。
    # 机构下线（2026-12-05）后 exam_org_name 只由 rules 层按 school_id 反查学校全称得到；
    # 这里仍留 body 兜底，是为了老草稿（只有主体名、没有学校 ID）照样同步得下去。
    org = "" if national else str(meta.get("exam_org_name") or meta.get("body") or "")
    if org:
        updated["exam_org_name"] = org
    else:
        updated.pop("exam_org_name", None)
    exam_type = str(meta.get("exam_type") or "")
    # 月份对所有类型都生效（学业水平/竞赛/自招/强基也带月份）；学期只属于有学期的
    # 类型：竞赛/自招/强基/模拟考/高考一律不落，旧值一并清掉。老师主动清空（值缺席）
    # 时同样从 source 里拿掉。
    for field, relevant in (
        ("month", True),
        ("mock_round", exam_type in ("模考", "模拟考")),
        ("semester", semester_applies(exam_type)),
    ):
        value = meta.get(field)
        if relevant and value not in (None, ""):
            updated[field] = value
        else:
            updated.pop(field, None)
    school_ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
    if school_ids:
        updated["school_ids"] = school_ids
        updated["school_id"] = school_ids[0]
    else:
        updated.pop("school_ids", None)
        updated.pop("school_id", None)
    # 字典主键一并落进同一个扩展命名空间：source 塞不进去的 ID，这里一字不丢。
    slot = editor_slot(document)
    for field in META_ID_FIELDS:
        value = meta.get(field)
        if value in (None, ""):
            slot.pop(field, None)
        else:
            slot[field] = int(value)
    # 卷名：老师定的 display_name 优先，拿不到才退原文件名底档；两者都空就不动旧值，
    # 绝不按元数据回拼一个名字。正式卷名统一去掉文件扩展名（底档本身不动）。
    name = display_name_of(
        str(meta.get("display_name") or meta.get("source_name") or "").strip())
    if name:
        # 卷名落进 sources.paper_title：题库写库时它就是 exams.name。
        updated["paper_title"] = name[:120]
    grade = str(meta.get("grade") or "")
    if grade:
        # 年级是契约的**根字段**（不在 source 里），存储层再落进 sources.grade。
        # 批次没填年级时一个字都不动：不许把老师逐题手写过的年级抹平。
        document["grade"] = grade
    document["source"] = updated

    try:
        questions.validate_question(contract_probe(document))
    except questions.QuestionValidationError as exc:
        return False, f"同步后不合契约：{exc.errors[0] if exc.errors else '未知'}", notes
    return True, "", notes


def sync_batch_sources(con: sqlite3.Connection, batch_id: str,
                        meta: dict[str, Any]) -> tuple[int, int, list[str]]:
    """把公共元数据同步给这一批**池子里**的所有题。

    返回 (同步成功数, 跳过数, 提示)。跳过的题一条也不动。
    """
    rows = con.execute(
        "SELECT id, doc_json FROM pending_questions WHERE batch_id = ?"
        " ORDER BY seq ASC, id ASC",
        (batch_id,),
    ).fetchall()
    synced = 0
    skipped = 0
    warnings: list[str] = []
    for row in rows:
        try:
            document = wire.loads(row["doc_json"])
        except (TypeError, ValueError):
            skipped += 1
            warnings.append(f"{row['id']}：文档损坏，未同步")
            continue
        ok, reason, notes = apply_meta_to_document(document, meta)
        if not ok:
            skipped += 1
            warnings.append(f"{row['id']}：{reason}")
            continue
        con.execute(
            "UPDATE pending_questions SET doc_json = ?, updated_at = ? WHERE id = ?",
            (wire.dumps(document, ensure_ascii=False, separators=(",", ":")),
             questions.now_iso(), row["id"]),
        )
        synced += 1
        warnings.extend(f"{row['id']}：{note}" for note in notes)
    return synced, skipped, warnings


def sync_approved_sources(batch_id: str, meta: dict[str, Any]) -> tuple[int, list[str]]:
    """公共元数据后改时，补写这一批**已经进主库**的那些题。

    这一步是尽力而为：主库写不进去时如实报出来，绝不假装同步成功，
    也绝不因为主库暂时不可用就把池子里的同步一起回滚。
    """
    con = connect()
    try:
        row = batch_row(con, batch_id)
        if row is None:
            return 0, []
        approved = read_approved(row)
    finally:
        con.close()
    if not approved:
        return 0, []

    warnings: list[str] = []
    patched = 0
    try:
        plugin_id = services.active("bank.provider") or ""
    except Exception as exc:  # noqa: BLE001 — 题库不可用不该打断池子里的同步
        return 0, [f"已入库的题没补写：题库不可用（{exc}）"]

    for item in approved:
        question_id = str(item.get("question_id") or "")
        if not question_id:
            continue
        try:
            current = backend_client.call("bank.provider", "get_question", question_id)
        except Exception as exc:  # noqa: BLE001 — 单题失败不牵连别的题
            warnings.append(f"{question_id}：已入库的题没补写（{exc}）")
            continue
        document = dict(current)
        ok, reason, notes = apply_meta_to_document(document, meta)
        if not ok:
            warnings.append(f"{question_id}：{reason}")
            continue
        patch = {
            key: document[key]
            for key in ("source", "grade", "extensions")
            if key in document
        }
        try:
            sync_dictionary_schools(plugin_id, document)
            backend_client.call("bank.provider", "update_question", question_id, patch)
        except Exception as exc:  # noqa: BLE001 — 同上
            warnings.append(f"{question_id}：已入库的题没补写（{exc}）")
            continue
        patched += 1
        warnings.extend(f"{question_id}：{note}" for note in notes)
    return patched, warnings


def sync_dictionary_schools(provider_id: str, document: dict[str, Any]) -> None:
    """入库前把题目用到的学校登记进题库，ID 原样沿用。

    题目里只有 ``school_id``；题库的 ``sources.school_id`` 要指向一张真实存在的
    ``schools`` 行，否则来源表挂空、按学校名搜也搜不到。字典是权威，题库是副本。
    """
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
    schools = dictionary.get_schools(ids, strict=False)
    for school in schools:
        backend_client.call("bank.provider", "upsert_school", school, str(source.get("region") or ""))
