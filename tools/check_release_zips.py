#!/usr/bin/env python3
"""发行包一致性只读校验门禁。

对 ``plugins.json`` 的每个条目检查：
1. ``plugins/<id>.zip`` 与 ``src/<id>`` 逐文件哈希一致（文本按 CRLF/LF 归一），
   不允许缺文件、多文件或内容不同；打包排除口径与底座 ``tools/build_plugin.py`` 对齐；
2. zip 内 ``plugin.toml`` 与源码一致，且 ``version`` 与 ``plugins.json`` 一致；
3. zip 内不得含 ``__pycache__``、``*.pyc``、``models/``、``dev/``、``.tmp*``、
   ``*.db.part``、``model_prefs.toml``、``bank/assets/`` 等不该发行的东西；
4. ``org.jiuzhang.bank-engine`` 的 ``bank/schema.sql`` 表数量与 ``user_version``
   与源码一致。

只读：只读取文件与 zip 条目，不解压落盘、不修改任何文件。

用法：
    python tools/check_release_zips.py
    python tools/check_release_zips.py --root E:/JIUZHANG/jiuzhang-plugins
退出码：0 全部通过；1 发现不一致。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    tomllib = None  # type: ignore[assignment]

# 与底座 tools/build_plugin.py 的发行排除口径保持一致。
DENY_NAMES = {
    ".env",
    ".DS_Store",
    "Thumbs.db",
    ".local_token",
    "plugin.zip",
    "model_prefs.toml",
}
DENY_SUFFIXES = {
    ".pyc", ".pyo", ".zip", ".log", ".tmp", ".bak", ".db-shm", ".db-wal",
    ".db-journal", ".db", ".part",
    ".onnx", ".ort", ".pt", ".pth", ".ckpt", ".bin", ".safetensors",
    ".h5", ".pb", ".tflite",
}
DENY_DIRS = {
    "__pycache__", ".git", ".idea", ".vscode", "node_modules", ".pytest_cache",
    "dev", "models",
}
DENY_PAYLOAD_PREFIXES = ("bank/assets/",)

SCHEMA_PLUGIN_ID = "org.jiuzhang.bank-engine"
SCHEMA_RELATIVE_PATH = "bank/schema.sql"
MANIFEST_NAME = "plugin.toml"


@dataclass
class PluginReport:
    plugin_id: str
    zip_size: int = 0
    zip_sha256: str = ""
    zip_files: int = 0
    source_files: int = 0
    missing: int = 0
    extra: int = 0
    differing: int = 0
    schema_tables: int | None = None
    schema_user_version: int | None = None
    errors: list[str] = field(default_factory=list)


def normalize_bytes(data: bytes) -> bytes:
    """文本换行归一：CRLF 视同 LF。"""
    return data.replace(b"\r\n", b"\n")


def digest_bytes(data: bytes) -> str:
    """按归一化后的字节算 SHA-256。"""
    return hashlib.sha256(normalize_bytes(data)).hexdigest()


def _is_excluded(relative: PurePosixPath) -> bool:
    """判断源码相对路径是否属于发行排除项（对齐 build_plugin.py）。"""
    if any(part in DENY_DIRS for part in relative.parts):
        return True
    relative_posix = relative.as_posix()
    if any(relative_posix.startswith(prefix) for prefix in DENY_PAYLOAD_PREFIXES):
        return True
    if any(part.startswith(".") and part != ".gitkeep" for part in relative.parts):
        return True
    if relative.name in DENY_NAMES:
        return True
    if relative.suffix.lower() in DENY_SUFFIXES:
        return True
    return False


def source_payload(plugin_dir: Path) -> tuple[dict[str, Path], list[str]]:
    """列出发行应包含的源码文件；返回 (相对 posix 路径 -> 绝对路径, 错误列表)。"""
    files: dict[str, Path] = {}
    errors: list[str] = []
    for path in sorted(plugin_dir.rglob("*"), key=lambda item: item.as_posix()):
        relative = path.relative_to(plugin_dir)
        relative_posix = PurePosixPath(*relative.parts)
        if path.is_symlink():
            if not _is_excluded(relative_posix):
                errors.append(f"源码包含符号链接，拒绝打包：{relative_posix.as_posix()}")
            continue
        if not path.is_file():
            continue
        if _is_excluded(relative_posix):
            continue
        files[relative_posix.as_posix()] = path
    return files, errors


def forbidden_entry_reason(name: str) -> str | None:
    """zip 条目命中禁止发行规则时返回原因，否则返回 None。"""
    if not name or "\\" in name:
        return "路径为空或含反斜杠"
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return "绝对路径"
    if name.endswith("/"):
        return "zip 含目录条目（应为纯文件条目）"
    parts = PurePosixPath(name).parts
    if any(part in ("..", ".") for part in parts):
        return "非法相对路径（.. 或 .）"
    for part in parts:
        if part in DENY_DIRS:
            return f"命中禁止目录 {part}/"
    filename = parts[-1]
    if filename.startswith(".tmp") or any(part.startswith(".tmp") for part in parts):
        return "临时文件 .tmp*"
    if ".db.part" in filename:
        return "未完成数据库文件 *.db.part"
    if any(part.startswith(".") and part != ".gitkeep" for part in parts):
        return "隐藏文件"
    if filename in DENY_NAMES:
        return f"禁止文件名 {filename}"
    if PurePosixPath(filename).suffix.lower() in DENY_SUFFIXES:
        return f"禁止后缀 {PurePosixPath(filename).suffix}"
    # 负载前缀按插件根目录（去掉顶层 <id>/）判断，同时兼容未带顶层目录的写法。
    relative_candidates = (name, "/".join(parts[1:]) if len(parts) > 1 else name)
    for prefix in DENY_PAYLOAD_PREFIXES:
        if any(candidate.startswith(prefix) for candidate in relative_candidates):
            return f"禁止负载前缀 {prefix}"
    return None


def parse_schema_stats(text: str) -> tuple[int, int]:
    """返回 (CREATE TABLE 数量, PRAGMA user_version)。"""
    tables = len(re.findall(
        r"(?im)^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[\"`\[]?[A-Za-z_]\w*)",
        text,
    ))
    versions = re.findall(r"(?im)^\s*PRAGMA\s+user_version\s*=\s*(\d+)\s*;", text)
    if not versions:
        raise ValueError("schema.sql 缺少 PRAGMA user_version = N;")
    return tables, int(versions[-1])


def _load_manifest(data: bytes, label: str, errors: list[str]) -> dict | None:
    if tomllib is None:  # pragma: no cover
        errors.append("当前 Python 缺少 tomllib（需要 Python 3.11+）")
        return None
    try:
        return tomllib.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        errors.append(f"{label} 解析失败：{exc}")
        return None


def _preview(items: list[str], limit: int = 5) -> str:
    shown = "、".join(items[:limit])
    if len(items) > limit:
        shown += f" 等（共 {len(items)} 个）"
    return shown


def check_plugin(root: Path, entry: dict) -> PluginReport:
    """校验单个插件发行包，返回报告（错误写入 report.errors）。"""
    plugin_id = entry.get("id")
    report = PluginReport(plugin_id=str(plugin_id))
    errors = report.errors
    if not isinstance(plugin_id, str) or not plugin_id:
        errors.append("plugins.json 条目缺少合法 id")
        return report

    zip_path = root / "plugins" / f"{plugin_id}.zip"
    src_dir = root / "src" / plugin_id
    source_manifest_path = src_dir / MANIFEST_NAME

    expected, source_errors = source_payload(src_dir) if src_dir.is_dir() else ({}, [])
    errors.extend(source_errors)
    report.source_files = len(expected)
    if not src_dir.is_dir():
        errors.append(f"源码目录不存在：src/{plugin_id}")
    elif not source_manifest_path.is_file():
        errors.append(f"源码缺少 {MANIFEST_NAME}：src/{plugin_id}/{MANIFEST_NAME}")

    if not zip_path.is_file():
        errors.append(f"发行包不存在：plugins/{plugin_id}.zip")
        return report

    zip_bytes = zip_path.read_bytes()
    report.zip_size = len(zip_bytes)
    report.zip_sha256 = hashlib.sha256(zip_bytes).hexdigest()

    zip_data: dict[str, bytes] = {}
    zip_entry_count = 0
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                name = info.filename
                reason = forbidden_entry_reason(name)
                if reason:
                    errors.append(f"zip 含禁止内容：{name}（{reason}）")
                if name.endswith("/"):
                    continue
                zip_entry_count += 1
                symlink = (info.external_attr >> 16) & 0o170000 == 0o120000
                if symlink:
                    errors.append(f"zip 含符号链接：{name}")
                    continue
                prefix = f"{plugin_id}/"
                if not name.startswith(prefix):
                    errors.append(f"zip 条目顶层目录不是 {prefix}：{name}")
                    continue
                relative = name[len(prefix):]
                if relative in zip_data:
                    errors.append(f"zip 条目重复：{name}")
                    continue
                if info.flag_bits & 0x1:
                    errors.append(f"zip 条目被加密：{name}")
                    continue
                try:
                    zip_data[relative] = archive.read(info)
                except (RuntimeError, zipfile.BadZipFile, OSError) as exc:
                    errors.append(f"zip 条目读取失败：{name}（{exc}）")
    except (zipfile.BadZipFile, OSError) as exc:
        errors.append(f"zip 无法读取：{exc}")
        return report

    # 用 zip 内全部文件条目计数（含被禁止/顶层不符而未纳入 zip_data 的条目）。
    report.zip_files = zip_entry_count

    missing = sorted(set(expected) - set(zip_data))
    extra = sorted(set(zip_data) - set(expected))
    differing: list[str] = []
    for relative in sorted(set(expected) & set(zip_data)):
        try:
            source_bytes = expected[relative].read_bytes()
        except OSError as exc:
            errors.append(f"源码读取失败：src/{plugin_id}/{relative}（{exc}）")
            continue
        if digest_bytes(source_bytes) != digest_bytes(zip_data[relative]):
            differing.append(relative)

    report.missing = len(missing)
    report.extra = len(extra)
    report.differing = len(differing)
    if missing:
        errors.append(f"zip 缺少源码文件 {len(missing)} 个：{_preview(missing)}")
    if extra:
        errors.append(f"zip 多出源码之外的文件 {len(extra)} 个：{_preview(extra)}")
    if differing:
        errors.append(
            f"zip 与源码内容不同 {len(differing)} 个（已按 CRLF/LF 归一）：{_preview(differing)}")

    # 清单一致性：zip 内 plugin.toml 与源码一致，version 与 plugins.json 一致。
    declared_version = entry.get("version")
    zip_manifest_bytes = zip_data.get(MANIFEST_NAME)
    source_manifest_bytes = (
        source_manifest_path.read_bytes() if source_manifest_path.is_file() else None
    )
    if zip_manifest_bytes is not None and source_manifest_bytes is not None:
        if normalize_bytes(zip_manifest_bytes) != normalize_bytes(source_manifest_bytes):
            errors.append(f"zip 内 {MANIFEST_NAME} 与源码不一致")
    if source_manifest_bytes is None:
        errors.append(f"无法校验清单：源码缺少 {MANIFEST_NAME}")
    if zip_manifest_bytes is None:
        errors.append(f"无法校验清单：zip 缺少 {MANIFEST_NAME}")

    source_manifest = (
        _load_manifest(source_manifest_bytes, f"源码 {MANIFEST_NAME}", errors)
        if source_manifest_bytes is not None else None
    )
    zip_manifest = (
        _load_manifest(zip_manifest_bytes, f"zip 内 {MANIFEST_NAME}", errors)
        if zip_manifest_bytes is not None else None
    )
    source_version = source_manifest.get("version") if source_manifest else None
    zip_version = zip_manifest.get("version") if zip_manifest else None
    if source_manifest is not None and source_manifest.get("id") != plugin_id:
        errors.append(
            f"源码 {MANIFEST_NAME} id={source_manifest.get('id')!r} 与目录名 {plugin_id!r} 不一致")
    if zip_manifest is not None and zip_manifest.get("id") != plugin_id:
        errors.append(
            f"zip 内 {MANIFEST_NAME} id={zip_manifest.get('id')!r} 与目录名 {plugin_id!r} 不一致")
    if source_manifest is not None and zip_manifest is not None and source_version != zip_version:
        errors.append(
            f"zip 内 {MANIFEST_NAME} version={zip_version!r} 与源码 version={source_version!r} 不一致")
    if source_version != declared_version:
        errors.append(
            f"plugins.json version={declared_version!r} 与源 {MANIFEST_NAME} version={source_version!r} 不一致")
    if zip_manifest is not None and zip_version != declared_version:
        errors.append(
            f"plugins.json version={declared_version!r} 与 zip 内 {MANIFEST_NAME} version={zip_version!r} 不一致")

    # bank-engine：schema.sql 表数量 / user_version 与源码一致。
    if plugin_id == SCHEMA_PLUGIN_ID:
        source_schema_path = src_dir / SCHEMA_RELATIVE_PATH
        zip_schema_bytes = zip_data.get(SCHEMA_RELATIVE_PATH)
        if not source_schema_path.is_file():
            errors.append(f"源码缺少 {SCHEMA_RELATIVE_PATH}")
        if zip_schema_bytes is None:
            errors.append(f"zip 缺少 {SCHEMA_RELATIVE_PATH}")
        if source_schema_path.is_file() and zip_schema_bytes is not None:
            try:
                source_tables, source_user_version = parse_schema_stats(
                    source_schema_path.read_text(encoding="utf-8"))
                zip_tables, zip_user_version = parse_schema_stats(
                    zip_schema_bytes.decode("utf-8"))
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                errors.append(f"{SCHEMA_RELATIVE_PATH} 统计失败：{exc}")
            else:
                report.schema_tables = zip_tables
                report.schema_user_version = zip_user_version
                if source_tables <= 0:
                    errors.append(f"{SCHEMA_RELATIVE_PATH} 未找到 CREATE TABLE")
                if zip_tables != source_tables:
                    errors.append(
                        f"{SCHEMA_RELATIVE_PATH} CREATE TABLE 数量不一致："
                        f"zip={zip_tables} 源码={source_tables}")
                if zip_user_version != source_user_version:
                    errors.append(
                        f"{SCHEMA_RELATIVE_PATH} user_version 不一致："
                        f"zip={zip_user_version} 源码={source_user_version}")

    return report


def check_repo(root: Path) -> tuple[list[PluginReport], list[str]]:
    """校验整个发行仓库，返回 (各插件报告, 全局错误)。"""
    root = Path(root)
    global_errors: list[str] = []
    index_path = root / "plugins.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return [], [f"plugins.json 读取失败：{exc}"]

    entries = index.get("entries") if isinstance(index, dict) else None
    if not isinstance(entries, list) or not entries:
        global_errors.append("plugins.json 缺少非空 entries 数组")
        entries = []

    reports: list[PluginReport] = []
    known_ids: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            global_errors.append("plugins.json 存在非对象条目")
            continue
        plugin_id = entry.get("id")
        if not isinstance(plugin_id, str) or not plugin_id:
            global_errors.append("plugins.json 存在缺少 id 的条目")
            continue
        if plugin_id in known_ids:
            global_errors.append(f"plugins.json 条目 id 重复：{plugin_id}")
            continue
        known_ids.add(plugin_id)
        reports.append(check_plugin(root, entry))

    plugins_dir = root / "plugins"
    if plugins_dir.is_dir():
        for zip_path in sorted(plugins_dir.glob("*.zip")):
            if zip_path.stem not in known_ids:
                global_errors.append(f"plugins/ 存在索引未收录的 zip：{zip_path.name}")
    src_dir = root / "src"
    if src_dir.is_dir():
        for child in sorted(src_dir.iterdir()):
            if child.is_dir() and (child / MANIFEST_NAME).is_file() and child.name not in known_ids:
                global_errors.append(f"src/ 存在索引未收录的插件源码：{child.name}")

    return reports, global_errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验发行 zip 与源码/索引的一致性（只读）")
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parents[1]),
        help="插件仓库根目录（默认脚本上一级）",
    )
    args = parser.parse_args(argv)
    reports, global_errors = check_repo(Path(args.root))

    for report in reports:
        status = "OK" if not report.errors else "FAIL"
        line = (
            f"[{status}] {report.plugin_id}: zip {report.zip_files} 文件 / "
            f"src {report.source_files} 文件，缺 {report.missing} 多 {report.extra} "
            f"差异 {report.differing}"
        )
        if report.schema_tables is not None:
            line += (
                f"，schema {report.schema_tables} 张表 / "
                f"user_version={report.schema_user_version}"
            )
        line += (
            f"，{report.zip_size} 字节 ({report.zip_size / 1024:.1f} KB)，"
            f"sha256={report.zip_sha256}"
        )
        print(line)
        for error in report.errors:
            print(f"    - {error}")
    for error in global_errors:
        print(f"[FAIL] {error}")

    ok = bool(reports) and not global_errors and not any(r.errors for r in reports)
    print("=> 全部通过" if ok else "=> 校验失败")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
