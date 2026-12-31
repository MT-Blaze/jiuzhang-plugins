"""题目来源证据的确定性校验与「编辑后作废」（参考 MathBank STALE 机制）。

- 回填入库/入池时给 ``extensions['org.jiuzhang.editor']['source_evidence']``
  盖上题干/选项/答案/解析的 SHA-256 指纹（首次见到证据时落盘）；
- 此后每次保存都重算指纹：与盖章时不一致 → 标 ``stale = True`` 并列出
  改动的字段；改回原样又恢复 ``stale = False``；
- 与 MathBank ``ImportIntegrity.finish`` 的口径一致：人工改动后，旧的
  原文核验结论不再冒充当前结论，但证据本身（偏移/页码）保留可追溯。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

EDITOR_NS = "org.jiuzhang.editor"
EVIDENCE_KEY = "source_evidence"
_FIELDS = ("stem", "options", "answer", "solution")


def _value_of(document: dict[str, Any], field: str) -> Any:
    if field == "options":
        rows = document.get("options")
        if not isinstance(rows, list):
            return "[]"
        pairs = [[str(row.get("key") or ""), str(row.get("content") or "")]
                 for row in rows if isinstance(row, dict)]
        return json.dumps(pairs, ensure_ascii=False, separators=(",", ":"))
    value = document.get(field)
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint_parts(document: dict[str, Any]) -> dict[str, str]:
    return {field: hashlib.sha256(_value_of(document, field).encode("utf-8")).hexdigest()
            for field in _FIELDS}


def content_fingerprint(document: dict[str, Any]) -> str:
    parts = fingerprint_parts(document)
    encoded = json.dumps(parts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _editor(document: dict[str, Any]) -> dict[str, Any] | None:
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        return None
    editor = extensions.get(EDITOR_NS)
    return editor if isinstance(editor, dict) else None


def inspect_document(document: dict[str, Any]) -> dict[str, Any] | None:
    """给带回填来源证据的题卡盖章/复核；没有证据的题原样返回 None。"""
    editor = _editor(document)
    if editor is None:
        return None
    evidence = editor.get(EVIDENCE_KEY)
    if not isinstance(evidence, dict):
        return None
    parts = fingerprint_parts(document)
    stamped = evidence.get("content_sha256")
    if not isinstance(stamped, str) or not stamped:
        evidence["content_sha256"] = content_fingerprint(document)
        evidence["stale"] = False
        evidence.pop("stale_fields", None)
        return evidence
    stamped_parts = evidence.get("field_sha256")
    if not isinstance(stamped_parts, dict):
        # 旧格式只有总指纹：只能判断「变没变」，给不出字段级明细。
        stale = content_fingerprint(document) != stamped
        evidence["stale"] = stale
        if stale:
            evidence.pop("stale_fields", None)
        else:
            evidence.pop("stale_fields", None)
        return evidence
    changed = [field for field in _FIELDS if stamped_parts.get(field) != parts[field]]
    evidence["stale"] = bool(changed)
    if changed:
        evidence["stale_fields"] = changed
        if evidence.get("verified_by"):
            previous = {"verified_by": evidence.get("verified_by"),
                        "verified_output_sha256": evidence.get("verified_output_sha256"),
                        "verified_at": evidence.get("verified_at")}
            evidence["previous_verification"] = previous
            for key in ("verified_by", "verified_output_sha256", "verified_at"):
                evidence.pop(key, None)
    else:
        evidence.pop("stale_fields", None)
    return evidence


def stamp_document(document: dict[str, Any]) -> dict[str, Any] | None:
    """首次盖章：写入内容总指纹与逐字段指纹（已有指纹时不覆盖）。"""
    editor = _editor(document)
    if editor is None:
        return None
    evidence = editor.get(EVIDENCE_KEY)
    if not isinstance(evidence, dict):
        return None
    if not evidence.get("content_sha256"):
        parts = fingerprint_parts(document)
        evidence["content_sha256"] = content_fingerprint(document)
        evidence["field_sha256"] = parts
        evidence["stale"] = False
        evidence.pop("stale_fields", None)
    return evidence


def mark_verified(document: dict[str, Any], *, by: str = "vision") -> dict[str, Any] | None:
    """写入视觉复核回执：按当前字段指纹盖章，清掉 stale 标记。"""
    editor = _editor(document)
    if editor is None:
        return None
    evidence = editor.get(EVIDENCE_KEY)
    if not isinstance(evidence, dict):
        evidence = {}
        editor[EVIDENCE_KEY] = evidence
    parts = fingerprint_parts(document)
    digest = content_fingerprint(document)
    evidence["content_sha256"] = digest
    evidence["field_sha256"] = parts
    evidence["stale"] = False
    evidence.pop("stale_fields", None)
    evidence["verified_by"] = str(by or "vision")
    evidence["verified_output_sha256"] = digest
    evidence["verified_at"] = __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return evidence


__all__ = ["EDITOR_NS", "EVIDENCE_KEY", "content_fingerprint", "fingerprint_parts",
           "inspect_document", "stamp_document", "mark_verified"]
