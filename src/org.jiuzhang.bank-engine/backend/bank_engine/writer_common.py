"""录题写入的公共口径：身份签发、题干身份派生与两层字段读取。

从 ``writer.py`` 拆出的同目录兄弟文件，只为守住 500 行红线；这里不碰数据库写，
只放小题量常量与 getattr 取值，供 ``writer_validate`` / ``writer_exam`` / ``writer`` 共用。
"""

from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any

OPTION_LABEL_RE = re.compile(r"^[A-H]$")
STEM_KEY_RE = re.compile(r"^s_[A-Za-z0-9_-]{8,64}$")

# v18 两层模型的题型口径：题干格式 = dict_question_types；问法只用 difficulty/quality。
CHOICE_CODES = ("single_choice", "multiple_choice")
STEM_SLOT_ROLES = ("stem", "option")
IMAGE_ROLES = ("stem", "answer", "solution", "option")


def normalize_exam_type(text: str) -> str:
    """只做去空白：认不出就保留老师原话，绝不悄悄改成另一个类型。"""
    return str(text or "").strip()[:64]


def new_question_id() -> str:
    return "q_" + secrets.token_hex(6)


def stem_id_for(question_id: str, stem_key: str | None = None) -> str:
    """契约给了合法 stem_key 就用它；否则按题目 id 派生 ``s_<id 后缀>``。"""
    text = str(stem_key or "").strip()
    if STEM_KEY_RE.match(text):
        return text
    suffix = question_id[2:] if question_id.startswith("q_") else question_id
    suffix = re.sub(r"[^A-Za-z0-9_-]", "", suffix)
    if len(suffix) < 8:
        suffix = (suffix + "0" * 8)[:8]
    return "s_" + suffix[:64]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(text: object, limit: int) -> str:
    return str("" if text is None else text).strip()[:limit]


def stem_text(question: Any) -> str:
    return str(getattr(question, "stem", "") or "").strip()


def format_id(question: Any) -> int:
    return int(getattr(question, "question_type_id"))


def module_id(question: Any) -> int | None:
    value = getattr(question, "module_id", None)
    return None if value is None else int(value)


def prompt_text(question: Any) -> str:
    return str(getattr(question, "prompt", "") or "").strip()[:5000]


def ordinal_of(question: Any) -> int:
    try:
        value = int(getattr(question, "ordinal", 1) or 1)
    except (TypeError, ValueError):
        value = 1
    return value if 1 <= value <= 99 else 1


def format_code(conn: sqlite3.Connection, value: int) -> str:
    row = conn.execute(
        "SELECT code FROM dict_question_types WHERE id = ?", (value,)
    ).fetchone()
    return "" if row is None else str(row[0])


def answer_kind_of(code: str) -> str:
    if code in CHOICE_CODES:
        return "choice"
    if code == "proof":
        return "proof"
    return "text"


__all__ = [
    "CHOICE_CODES",
    "IMAGE_ROLES",
    "OPTION_LABEL_RE",
    "STEM_KEY_RE",
    "STEM_SLOT_ROLES",
    "answer_kind_of",
    "clean_text",
    "format_code",
    "format_id",
    "module_id",
    "new_question_id",
    "normalize_exam_type",
    "now_iso",
    "ordinal_of",
    "prompt_text",
    "stem_id_for",
    "stem_text",
]
