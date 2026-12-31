'题库库文件的只读体检：先解析路径、验文件头，再让能力层去开库。'
from __future__ import annotations
from pathlib import Path
from typing import Any
from jzo_plugin_sdk.config import settings
from ..db import PendingError
SQLITE_MAGIC = b"SQLite format 3\x00"
BANK_DB_SUFFIXES = (".v2.db", ".db")
_PROVIDER_ID_CHARS = "._-"
class BankDatabaseCorrupt(PendingError):
    '题库库文件存在但不是 SQLite；路径与字节数必须原样带出去。'
    def __init__(self, path: Any, size: Any = 0, *, reason: str = "") -> None:
        self.path = str(path)
        self.size = int(size or 0)
        message = f"题库库文件不是 SQLite：{self.path}（{self.size} 字节）"
        if reason:
            message += "；" + reason
        super().__init__(message + "。请从备份恢复或重建题库。")
def valid_provider_id(provider_id: Any) -> bool:
    """provider id 只许字母数字与 . _ -，杜绝路径穿越拼进 banks/。"""
    text = str(provider_id or "").strip()
    return bool(text) and all(ch.isalnum() or ch in _PROVIDER_ID_CHARS for ch in text)
def bank_db_path(provider_id: Any) -> Path | None:
    """活跃 provider 的物理库路径；provider id 不合法时回 None。"""
    provider = str(provider_id or "").strip()
    if not valid_provider_id(provider):
        return None
    root = Path(settings.data_dir) / "banks"
    for suffix in BANK_DB_SUFFIXES:
        candidate = root / (provider + suffix)
        if candidate.is_file():
            return candidate
    return root / (provider + BANK_DB_SUFFIXES[0])
def _size_of(path: Path) -> int:
    try:
        return int(path.stat().st_size)
    except OSError:
        return 0
def check_bank_database(provider_id: Any) -> Path | None:
    '开库前验文件头；坏文件抛带路径与大小的 :class:`BankDatabaseCorrupt`。'
    path = bank_db_path(provider_id)
    if path is None:
        return None
    if path.exists() and not path.is_file():
        raise BankDatabaseCorrupt(path, _size_of(path), reason="同名路径不是普通文件")
    if not path.is_file():
        return path
    size = _size_of(path)
    if size == 0:
        return path
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError as exc:
        raise BankDatabaseCorrupt(
            path, size, reason="文件读不出来：" + type(exc).__name__) from exc
    if head != SQLITE_MAGIC:
        raise BankDatabaseCorrupt(
            path, size, reason="文件头不是 SQLite format 3")
    return path
def from_sqlite_error(provider_id: Any, error: BaseException) -> BankDatabaseCorrupt:
    """能力层已经抛出 sqlite3 错误时，折算成同一条可读错（不夹带 SQLite 原文）。"""
    path = bank_db_path(provider_id)
    size = _size_of(path) if path is not None and path.is_file() else 0
    return BankDatabaseCorrupt(
        path or str(provider_id or ""), size,
        reason="SQLite 打开失败：" + type(error).__name__)
