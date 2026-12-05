"""全局设置兜底：文件名里没有学科时，用老师选的那一科补上。

从 ``autofill_store.py`` 拆出来的同目录兄弟文件（550 行红线）：那边管「预填怎么落库」，
这里只管「上传那一刻的全局设置怎么用」。优先级是**文件名解析 → 全局设置 → 留空**，
所以这里只补空着的那一格，手填过的与已经自动填过的一个字都不动。

全局设置（学段 / 学科 / 教材版本）住在宿主自己的本机存储里（键
``jzo.dictConsole.globals.v1``），插件沙箱读不到；宿主在上传时把它随请求一起送来，
这条通道就是它唯一的入口。
"""

from __future__ import annotations

from typing import Any

from jzo_plugin_sdk import wire

from .autofill import _field
from .autofill_store import _is_empty, _records, _trace, dict_snapshot


def apply_global_defaults(batch_id: Any, globals_hint: Any) -> dict[str, Any]:
    """上传那一刻的全局设置兜底：文件名里没有学科时，用老师选的学科补上。

    只补空着的那一格：老师填过的（source=manual）与已经自动填过的字段一律不动。
    ``globals_hint`` 是宿主取出来的学段 / 学科 / 教材版本——学科落 subject_id；
    学段与教材版本 meta 没有对应的列，只在 autofill.globals 里留一份来路，
    界面按学段收年级候选。
    """
    from .. import db

    text_id = str(batch_id or "").strip()
    hint = globals_hint if isinstance(globals_hint, dict) else {}
    subject_id = _int_or_zero(hint.get("subject_id"))
    if not text_id:
        return {"applied": False, "reason": "no_batch"}
    if not subject_id:
        return {"applied": False, "reason": "no_globals"}
    dicts, _spent = dict_snapshot()
    subject = next((row for row in (dicts or {}).get("subjects") or []
                    if isinstance(row, dict)
                    and _int_or_zero(row.get("id")) == subject_id), None)
    if subject is None:
        return {"applied": False, "reason": "subject_not_in_dict"}
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT meta_json FROM batches WHERE batch_id = ?", (text_id,)
        ).fetchone()
        if row is None:
            con.rollback()
            return {"applied": False, "reason": "no_batch"}
        try:
            meta = wire.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        records = _records(meta)
        prior = records.get("subject") if isinstance(records.get("subject"), dict) else None
        if prior is not None and str(prior.get("source") or "") == "manual":
            con.rollback()
            return {"applied": False, "reason": "subject_manual"}
        if not _is_empty(meta.get("subject_id")) or not _is_empty(meta.get("subject")):
            con.rollback()
            return {"applied": False, "reason": "subject_kept"}
        meta["subject_id"] = subject_id
        records["subject"] = _trace(_field(str(subject.get("name") or ""), "globals",
                                         ident=subject_id, id_source="dictionary"))
        records["subject"]["note"] = "文件名里没有学科，按全局设置补上"
        block = meta.get("autofill") if isinstance(meta.get("autofill"), dict) else {}
        applied = [name for name in (block.get("applied") or []) if name != "subject"]
        applied.append("subject")
        block.update({
            "applied": applied,
            "fields": records,
            "globals": {
                "stage": str(hint.get("stage") or "")[:20],
                "subject_id": subject_id,
                "version_id": _int_or_zero(hint.get("version_id")),
            },
        })
        meta["autofill"] = block
        con.execute(
            "UPDATE batches SET meta_json = ? WHERE batch_id = ?",
            (wire.dumps(meta, ensure_ascii=False, separators=(",", ":")), text_id),
        )
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"applied": True, "reason": "ok", "subject_id": subject_id}


def _int_or_zero(value: Any) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


__all__ = ["apply_global_defaults"]
