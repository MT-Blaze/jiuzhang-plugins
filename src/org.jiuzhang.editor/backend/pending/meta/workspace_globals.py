'工作区全局设置的镜像：批次 / 题目 / 试卷的学科统一继承这里的 subject_id。'
from __future__ import annotations
from typing import Any
from ...questions import store as questions
from .. import db


def _int_or_none(value: Any) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def remember(hint: Any) -> dict[str, Any]:
    '把宿主送来的全局设置（学段 / 学科 / 教材版本）记进工作区镜像；空值不覆盖旧值。'
    if not isinstance(hint, dict) or not hint:
        return {"applied": False, "reason": "no_globals"}
    stage = str(hint.get("stage") or "").strip()[:20]
    subject_id = _int_or_none(hint.get("subject_id"))
    version_id = _int_or_none(hint.get("version_id"))
    if not stage and subject_id is None and version_id is None:
        return {"applied": False, "reason": "nothing"}
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT stage, subject_id, version_id FROM workspace_globals WHERE id = 1"
        ).fetchone()
        old_stage = str(row["stage"] or "") if row is not None else ""
        old_subject = row["subject_id"] if row is not None else None
        old_version = row["version_id"] if row is not None else None
        next_stage = stage or old_stage
        next_subject = subject_id if subject_id is not None else old_subject
        next_version = version_id if version_id is not None else old_version
        if (next_stage, next_subject, next_version) == (old_stage, old_subject, old_version) \
                and row is not None:
            con.rollback()
            return {"applied": False, "reason": "unchanged",
                    "subject_id": next_subject, "stage": next_stage,
                    "version_id": next_version}
        con.execute(
            "INSERT INTO workspace_globals (id, stage, subject_id, version_id, updated_at)"
            " VALUES (1, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET stage = excluded.stage,"
            " subject_id = excluded.subject_id, version_id = excluded.version_id,"
            " updated_at = excluded.updated_at",
            (next_stage, next_subject, next_version, questions.now_iso()),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"applied": True, "reason": "ok", "subject_id": next_subject,
            "stage": next_stage, "version_id": next_version}


def load() -> dict[str, Any]:
    con = db.connect()
    try:
        row = con.execute(
            "SELECT stage, subject_id, version_id, updated_at FROM workspace_globals WHERE id = 1"
        ).fetchone()
    finally:
        con.close()
    if row is None:
        return {"stage": "", "subject_id": None, "version_id": None, "updated_at": ""}
    return {
        "stage": str(row["stage"] or ""),
        "subject_id": row["subject_id"],
        "version_id": row["version_id"],
        "updated_at": str(row["updated_at"] or ""),
    }


def subject_id() -> int | None:
    value = load().get("subject_id")
    return _int_or_none(value)


def inherit_subject(document: dict[str, Any]) -> dict[str, Any]:
    '题目文档没显式带学科时，继承工作区全局 subject_id（放进编辑器私有扩展，契约根不收）。'
    if not isinstance(document, dict):
        return document
    if document.get("subject_id") in (None, "") \
            and not str(document.get("subject") or "").strip() \
            and not str(document.get("subject_code") or "").strip():
        extensions = document.get("extensions")
        if not isinstance(extensions, dict):
            extensions = {}
            document["extensions"] = extensions
        slot = extensions.get("org.jiuzhang.editor")
        if not isinstance(slot, dict):
            slot = {}
            extensions["org.jiuzhang.editor"] = slot
        if slot.get("subject_id") not in (None, ""):
            return document
        sid = subject_id()
        if sid:
            slot["subject_id"] = sid
    return document


__all__ = ["inherit_subject", "load", "remember", "subject_id"]
