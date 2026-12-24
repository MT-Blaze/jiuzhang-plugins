"""试卷记录存储：按工作区每卷一份 ``paper_gen_record_<id>.toml``。

记录里保存题序、分值、单题留白、本卷改文、完整卷面配置与题目只读快照；
加载后即使题库题被改过或删掉，卷面仍可原样复现（提示快照来源）。
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jzo_plugin_sdk import state as sdk_state

from . import runtime
from .normalize import (
    MAX_QUESTIONS,
    normalize_config,
    normalize_question_item,
)

RECORD_ID_RE = re.compile(r"^pr_[0-9a-f]{12}$")
FILE_PREFIX = "paper_gen_record_"
MAX_RECORDS = 200
MAX_RECORD_FILE_BYTES = 12 * 1024 * 1024
LOCAL_TZ = timezone(timedelta(hours=8))


def _now() -> str:
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def _record_path(record_id: str) -> Path:
    if not RECORD_ID_RE.fullmatch(record_id):
        raise ValueError("记录 id 不合法")
    return runtime.workspace_storage_dir() / (FILE_PREFIX + record_id + ".toml")


def _record_files() -> list[Path]:
    folder = runtime.workspace_storage_dir()
    if not folder.is_dir():
        return []
    return sorted(folder.glob(FILE_PREFIX + "*.toml"))


def _serialize_questions(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for item in items:
        snapshot = item.get("question_snapshot")
        if not isinstance(snapshot, dict):
            snapshot = item.get("question") if isinstance(item.get("question"), dict) else {}
        row: dict[str, Any] = {
            "question_id": str(item["question_id"]),
            "score": int(item["score"]),
        }
        for key in ("solution_space_cm", "solution_space_lines", "content_override"):
            value = item.get(key)
            if value is not None:
                row[key] = value
        row["question_snapshot"] = snapshot
        serialized.append(row)
    return serialized


def _validate_snapshot(snapshot: Any, index: int) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        return {}
    question_id = str(snapshot.get("id") or "")
    if not question_id:
        raise ValueError(f"第 {index + 1} 题快照缺少 id")
    if not isinstance(snapshot.get("stem"), str):
        snapshot = {**snapshot, "stem": str(snapshot.get("stem") or "")}
    return snapshot


def save_record(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是对象")
    title = str(payload.get("title") or "").strip()[:120]
    if not title:
        raise ValueError("试卷标题不能为空")
    subtitle = str(payload.get("subtitle") or "").strip()[:120]
    raw_items = payload.get("questions")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("试卷中至少需要包含一道题目")
    if len(raw_items) > MAX_QUESTIONS:
        raise ValueError(f"单份试卷不能超过 {MAX_QUESTIONS} 道题")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            raise ValueError(f"第 {index + 1} 题格式不正确")
        question_id = str(raw.get("question_id") or "").strip()
        if not question_id:
            raise ValueError(f"第 {index + 1} 题缺少 question_id")
        if question_id in seen:
            raise ValueError("同一道题不能在一份试卷中重复出现")
        seen.add(question_id)
        snapshot = _validate_snapshot(raw.get("question_snapshot"), index)
        normalized = normalize_question_item({
            "question": {"id": question_id, "stem": snapshot.get("stem", "")},
            "score": raw.get("score", 5),
            "solution_space_cm": raw.get("solution_space_cm"),
            "solution_space_lines": raw.get("solution_space_lines"),
            "content_override": raw.get("content_override"),
        }, index)
        items.append({
            "question_id": question_id,
            "score": normalized["score"],
            "solution_space_cm": normalized["solution_space_cm"],
            "solution_space_lines": normalized["solution_space_lines"],
            "content_override": normalized["content_override"],
            "question_snapshot": snapshot,
        })
    config = normalize_config(payload.get("config"), fallback_type="exam")
    requested_id = str(payload.get("id") or "").strip()
    if requested_id:
        if not RECORD_ID_RE.fullmatch(requested_id):
            raise ValueError("记录 id 不合法")
        path = _record_path(requested_id)
        existing = sdk_state.load_table(path, {}) if path.is_file() else {}
        record_id = requested_id
        created_at = str(existing.get("created_at") or _now())
    else:
        if len(_record_files()) >= MAX_RECORDS:
            raise ValueError(f"试卷记录最多保存 {MAX_RECORDS} 份，请先删除旧记录")
        record_id = "pr_" + secrets.token_hex(6)
        created_at = _now()
        path = _record_path(record_id)
    total_score = sum(item["score"] for item in items)
    record = {
        "schema_version": 1,
        "id": record_id,
        "title": title,
        "subtitle": subtitle,
        "paper_type": config["paper_type"],
        "template_id": str(payload.get("template_id") or "").strip()[:64],
        "created_at": created_at,
        "updated_at": _now(),
        "total_score": total_score,
        "question_count": len(items),
        "config": config,
        "questions": _serialize_questions(items),
    }
    # 先用临时文件序列化检查体积，再原子落盘。
    sdk_state.save(path, record)
    if path.stat().st_size > MAX_RECORD_FILE_BYTES:
        path.unlink(missing_ok=True)
        raise ValueError("试卷记录体积过大，无法保存")
    return record


def _summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(record.get("id") or ""),
        "title": str(record.get("title") or ""),
        "subtitle": str(record.get("subtitle") or ""),
        "paper_type": str(record.get("paper_type") or "exam"),
        "template_id": str(record.get("template_id") or ""),
        "created_at": str(record.get("created_at") or ""),
        "updated_at": str(record.get("updated_at") or ""),
        "total_score": int(record.get("total_score") or 0),
        "question_count": int(record.get("question_count") or 0),
    }


def list_records() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for path in _record_files():
        record = sdk_state.load_table(path, {})
        if not isinstance(record, dict) or not RECORD_ID_RE.fullmatch(
                str(record.get("id") or "")):
            continue
        rows.append(_summary(record))
    rows.sort(key=lambda row: (row["updated_at"], row["id"]), reverse=True)
    return {"items": rows, "total": len(rows)}


def get_record(record_id: str) -> dict[str, Any] | None:
    try:
        path = _record_path(record_id)
    except ValueError:
        return None
    if not path.is_file():
        return None
    record = sdk_state.load_table(path, {})
    if not isinstance(record, dict) or record.get("id") != record_id:
        return None
    return record


def delete_record(record_id: str) -> bool:
    try:
        path = _record_path(record_id)
    except ValueError:
        return False
    if not path.is_file():
        return False
    path.unlink()
    return True


__all__ = ["delete_record", "get_record", "list_records", "save_record"]
