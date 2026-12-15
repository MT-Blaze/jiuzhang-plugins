"""中转站的公共元数据规则：卷名落库、学校 ID、以及向题目文档的同步。

三条口径（主公 2026-11-01 裁定；2026-12-05 卷名改由老师手定）：
- **学校只存 ID**：题目文档里写 ``school_id`` / ``school_ids``，校名一个字节都不进；
- **卷名不再自动拼装**：``display_name`` 就是老师定的正式卷名（默认原文件名，可改），
  ``source_name`` 只留原文件名的底档；两者都拿不到时留空，绝不按元数据回拼；
- **同步不硬塞**：同步不上的题一条也不动，如实报出原因，绝不为了「同步成功」改坏
  老师已经录好的题。

契约校验用的「影子文档」构造（``contract_probe``）与同步落地拆到了同目录兄弟文件
``sync.py``（AGENTS §9 的 550 行红线）：rules.py 管「元数据怎么拼、怎么规整」，
那边管「怎么同步进题、同步不过怎么办」。
"""

from __future__ import annotations

import copy
import re
import secrets
import sqlite3
from typing import Any

from ...questions import store as questions
from jzo_plugin_sdk.contract import CONTRACT_VERSION
from jzo_plugin_sdk.naming import semester_applies
from ..db import (
    GROUP_ITEM_SEP,
    GROUP_SEP,
    META_NAME_LIMIT,
    PendingError,
    connect,
)

from .ids import (
    META_ID_FIELDS,
    META_ID_LABELS,
    meta_id,
)
from .autofill import display_name_of
from .autofill_school import academic_year_of
from .sync import (  # noqa: F401 — 同步落地已拆到 sync.py，这里转出旧名字，导入路径不变
    apply_meta_to_document,
    contract_probe,
    sync_approved_sources,
    sync_batch_sources,
    sync_dictionary_schools,
)

_STEM_KEY_SAFE = re.compile(r"[^A-Za-z0-9_-]")


def stem_key_of(value: Any) -> str:
    """按题目号派生题干引用：s_ + 8–64 位 [A-Za-z0-9_-]（契约 STEM_KEY_RE）。"""
    raw = str(value or "").strip()
    suffix = _STEM_KEY_SAFE.sub("", raw[2:] if raw[:2] in ("q_", "p_") else raw)
    if not suffix:
        suffix = secrets.token_hex(8)
    if len(suffix) < 8:
        suffix = (suffix + "0" * 8)[:8]
    return "s_" + suffix[:64]


def ensure_contract_defaults(document: dict[str, Any]) -> dict[str, Any]:
    """写库前把 3.0 的三列必填补齐：stem_key / prompt / ordinal。

    中转文档（自动切题产出的 2.0/2.1 文档）没有这三列，而题库写库端
    prepare_new_question 会把版本归一成 3.0 再校验，缺一列就 422。
    这里只补缺，老师（或新前端）已经写好的值一律不动：
    - stem_key 由池内题目号（p_ 号）派生，同一道题反复入库得到同一个号；
    - prompt 单问法题允许空串（契约 minimum=0）；
    - ordinal 默认 1。
    """
    out = copy.deepcopy(document)
    if not str(out.get("schema_version") or "").strip():
        out["schema_version"] = CONTRACT_VERSION
    if not str(out.get("stem_key") or "").strip():
        out["stem_key"] = stem_key_of(out.get("id"))
    if not isinstance(out.get("prompt"), str):
        out["prompt"] = ""
    if not isinstance(out.get("ordinal"), int) or isinstance(out.get("ordinal"), bool):
        out["ordinal"] = 1
    return out


def clean_text(value: Any, limit: int) -> str:
    """去首尾空白、压掉中间空白；超长截断。"""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _school_ids_from_payload(payload: dict[str, Any]) -> list[str]:
    """考试主体只许**一所**学校：最多收一个字典 ID。

    2026-12-05 用户拍板：多校明细下线（界面上没有「再加一所」的入口），所以这里
    只认 ``school_id``（老师选中的那一所）——没带才退回 ``school_ids`` 的第一条；
    老客户端送校名时按名字找档（找不到就建档），同样只取第一个。
    题库写库时它落 ``exam_school_map``，一个主体对应一行。
    """
    from . import dictionary

    ids: list[str] = []
    primary = clean_text(payload.get("school_id"), 40)
    if primary and dictionary.SCHOOL_ID_RE.match(primary):
        ids.append(primary)
    if not ids:
        raw_ids = payload.get("school_ids")
        if isinstance(raw_ids, list):
            for item in raw_ids:
                school_id = clean_text(item, 40)
                if school_id and school_id not in ids:
                    ids.append(school_id)
                    break  # 单校约束：后面的一律不收
    if not ids:
        raw_names = payload.get("schools")
        if isinstance(raw_names, list):
            for item in raw_names:
                name = clean_text(item, 120)
                if not name:
                    continue
                try:
                    record = dictionary.find_or_create_by_name(name)
                except dictionary.MetaDictError as exc:
                    raise PendingError(str(exc)) from exc
                if record["id"] not in ids:
                    ids.append(record["id"])
                break  # 单校约束：只认第一所
    if ids:
        try:
            dictionary.get_schools(ids)
        except dictionary.MetaDictError as exc:
            raise PendingError(str(exc)) from exc
    return ids


def _school_full_name(school_ids: list[str]) -> str:
    """按字典 ID 现查学校全称：题库落 ``dict_exam_orgs`` 时认这一个规范名。

    2026-12-05 起 ``exam_org_name`` **不再由客户端送**（机构下线，那一格没有手填的来源）；
    规范名一律由后端按 ``school_id`` 反查，客户端说什么都不作数。
    """
    if not school_ids:
        return ""
    from . import dictionary

    try:
        rows = dictionary.get_schools(school_ids, strict=False)
    except dictionary.MetaDictError:
        return ""
    for row in rows:
        name = clean_text(row.get("full_name"), 120)
        if name:
            return name
    return ""


def normalize_batch_meta(payload: Any, previous: Any = None) -> dict[str, Any]:
    """把老师填的公共字段规整成底座口径。

    - 明细学校只收字典 ID；老客户端送校名时先建档再换成 ID。
    - 卷名不再自动拼装：``display_name`` 是老师定的正式卷名（默认原文件名，可改）；
      ``source_name`` 只留原文件名底档，改卷名时一个字都不动。
    - 默认卷名去掉文件名扩展名（.pdf / .docx / …，大小写不敏感），底档保留后缀。
    - 两个名字都拿不到时留空——**不许**回退到按元数据拼名字。
    """
    from . import dictionary

    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise PendingError("公共元数据必须是对象")

    # PATCH 语义：没带来的字段沿用上一版；带来的空串才是「真的清空」。
    # 只改卷名时，其余元数据由这里原样沿用，不会被顺手清掉。
    prior = previous if isinstance(previous, dict) else None
    merged = dict(prior) if prior else {}
    if "school_ids" in payload or "schools" in payload:
        merged.pop("school_ids", None)
        merged.pop("schools", None)
    merged.update(payload)

    year: int | None = None
    raw_year = str(merged.get("year") or "").strip()
    if raw_year:
        if not raw_year.isdigit():
            raise PendingError("年份只能填数字")
        year = int(raw_year)
        if not 1900 <= year <= 2100:
            raise PendingError("年份要在 1900–2100 之间")

    month: int | None = None
    raw_month = str(merged.get("month") or "").strip()
    if raw_month:
        if not raw_month.isdigit():
            raise PendingError("月份只能填数字")
        month = int(raw_month)
        if not 1 <= month <= 12:
            raise PendingError("月份要在 1–12 之间")

    mock_round: int | None = None
    raw_round = str(merged.get("mock_round") or "").strip()
    if raw_round:
        if not raw_round.isdigit():
            raise PendingError("模考轮次只能填数字")
        mock_round = int(raw_round)
        if not 1 <= mock_round <= 10:
            raise PendingError("模考轮次要在 1–10 之间")

    semester = clean_text(merged.get("semester"), 8)
    if semester and semester not in ("上学期", "下学期"):
        raise PendingError("学期只能是上学期或下学期")

    # 机构下线（2026-12-05）：这两个键一律不从客户端收——旧客户端送来也当场丢掉。
    merged.pop("exam_org_id", None)
    merged.pop("exam_org_name", None)
    school_ids = _school_ids_from_payload(merged)
    school_id = school_ids[0] if school_ids else clean_text(merged.get("school_id"), 40)
    if school_id and not dictionary.SCHOOL_ID_RE.match(school_id):
        raise PendingError("学校编号不合法：请从学校候选里选")
    meta = {
        "year": year,
        "region": clean_text(merged.get("region"), 64),
        # 年级是契约的根字段（maxLength 20，落库在 sources.grade），跟着批次走。
        "grade": clean_text(merged.get("grade"), 20),
        "body": clean_text(merged.get("body"), 64),
        "exam_type": clean_text(merged.get("exam_type"), 64),
        "exam_level": clean_text(merged.get("exam_level"), 32),
        "month": month,
        "mock_round": mock_round,
        # 学期不适用（竞赛/自招/强基/模拟考/高考）：保存时强制清空。
        "semester": semester if semester_applies(merged.get("exam_type")) else "",
        # 学年是派生列：年份 + 学期一定，它就一定（老师手改年份时这里跟着重算；
        # 学期空着就留空，不替老师编一个区间）。
        "academic_year": academic_year_of(
            year, semester if semester_applies(merged.get("exam_type")) else ""),
        "subject": clean_text(merged.get("subject"), 64),
        "school_ids": school_ids,
        # 字典主键：带了就存下来，写库时优先按它落外键；没带（老草稿）留 None。
        "school_id": school_id,
        # 考试主体的题库侧规范名：**只由后端按 school_id 现查全称**，客户端说什么都不作数。
        "exam_org_name": _school_full_name(school_ids),
    }
    for field in META_ID_FIELDS:
        if field == "exam_org_id":
            # 机构下线：这一格恒为空，客户端送来的值在上面已经丢掉。
            # 键名保留只为与宿主中继的 META_ID_KEYS 逐枚对齐（tests/test_relay_meta_whitelist）。
            meta[field] = None
            continue
        meta[field] = meta_id(merged.get(field), META_ID_LABELS[field])

    # 卷名：display_name 是正式名；source_name 是原文件名底档。
    # 底档优先认上一版 meta 与预填留痕，老师改卷名不会把原文件名覆盖掉。
    archived = ""
    if prior is not None:
        archived = str(prior.get("source_name") or "")
        if not archived:
            block = prior.get("autofill")
            if isinstance(block, dict):
                archived = str(block.get("source_name") or "")
    if not archived:
        archived = str(merged.get("source_name") or "")
    source_name = clean_text(archived, META_NAME_LIMIT)

    if "display_name" in payload:
        # 老师显式给了（含清空）：清空就退回原文件名，绝不回拼。
        display = clean_text(display_name_of(payload.get("display_name")), META_NAME_LIMIT)
    elif prior is not None and str(prior.get("display_name") or "").strip():
        display = clean_text(display_name_of(prior.get("display_name")), META_NAME_LIMIT)
    else:
        display = clean_text(display_name_of(merged.get("source_name")), META_NAME_LIMIT)
    meta["source_name"] = source_name
    meta["display_name"] = display or display_name_of(source_name)
    return meta


def remember_meta(con: sqlite3.Connection, meta: dict[str, Any]) -> None:
    """记住这次用过的公共字段与明细学校：下次自动带出。"""
    now = questions.now_iso()
    pairs: list[tuple[str, str]] = [
        ("region", str(meta.get("region") or "")),
        ("body", str(meta.get("body") or "")),
        ("exam_type", str(meta.get("exam_type") or "")),
        ("subject", str(meta.get("subject") or "")),
    ]
    school_ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
    schools: list[str] = []
    if school_ids:
        placeholders = ",".join("?" for _ in school_ids)
        rows = con.execute(
            f"SELECT id, short_name FROM schools WHERE id IN ({placeholders})", school_ids
        ).fetchall()
        # 名单顺序照老师挑选的先后排：IN (...) 的返回次序由数据库自定，不能拿来当顺序。
        by_id = {str(row["id"]): str(row["short_name"]) for row in rows}
        schools = [by_id[school_id] for school_id in school_ids if school_id in by_id]
    pairs.extend(("school", name) for name in schools)
    body = str(meta.get("body") or "").strip()
    if body and schools:
        # 主体 → 明细名单的对应关系：下次填同一主体时自动把名单带出来。
        # 同一个主体只留**最新**那一份名单：名单改了就把旧的抹掉，
        # 否则历史里会躺着几套同主体不同名单的记录，带出来的是哪套说不准。
        stale = [
            str(row["value"])
            for row in con.execute(
                "SELECT value FROM meta_history WHERE kind = 'group'"
            ).fetchall()
            if str(row["value"]).partition(GROUP_SEP)[0] == body
        ]
        for value in stale:
            con.execute(
                "DELETE FROM meta_history WHERE kind = 'group' AND value = ?", (value,)
            )
        pairs.append(("group", body + GROUP_SEP + GROUP_ITEM_SEP.join(schools)))
    for kind, value in pairs:
        text = value.strip()
        if not text:
            continue
        con.execute(
            "INSERT INTO meta_history (kind, value, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT(kind, value) DO UPDATE SET updated_at = excluded.updated_at",
            (kind, text, now),
        )

def meta_history(limit: int = 12) -> dict[str, Any]:
    """公共字段的历史值：最近用过的排前面，供下次开批次时自动带出。"""
    count = max(1, min(int(limit or 12), 50))
    con = connect()
    try:
        rows = con.execute(
            "SELECT kind, value FROM meta_history ORDER BY updated_at DESC, value ASC"
        ).fetchall()
    finally:
        con.close()
    history: dict[str, list[str]] = {}
    groups: dict[str, list[str]] = {}
    for row in rows:
        kind = str(row["kind"] or "")
        value = str(row["value"] or "")
        if not kind or not value:
            continue
        if kind == "group":
            body, _, raw = value.partition(GROUP_SEP)
            names = [name for name in raw.split(GROUP_ITEM_SEP) if name]
            if body and names and body not in groups and len(groups) < count:
                groups[body] = names
            continue
        items = history.setdefault(kind, [])
        if value not in items and len(items) < count:
            items.append(value)
    return {"history": history, "groups": groups}
