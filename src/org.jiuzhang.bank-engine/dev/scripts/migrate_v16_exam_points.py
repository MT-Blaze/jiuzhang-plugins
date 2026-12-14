"""可重复执行的 v16 结构与「考点」迁移脚本（仅用于 v15 老库）。

v26 已整体删除考点字典，本脚本只作为历史 v15 → v16 样板保留；
新版库（v16 及以上）直接跳过，不建表、不改版本号。

用法（在插件仓根目录或任意目录均可）：
    python src/org.jiuzhang.bank-engine/dev/scripts/migrate_v16_exam_points.py
    python .../migrate_v16_exam_points.py --db <题库.db>
    python .../migrate_v16_exam_points.py --db <题库.db> --dry-run
    python .../migrate_v16_exam_points.py --db <题库.db> --no-backup

行为：
- 迁移前用 SQLite backup API 生成 ``<db>.bak-v16-<时间戳>``（WAL 中的数据也会一并带上）；
- 幂等：已经是 v16、或表/列/索引已经改过时，只补齐版本号，不重复改名；
- 迁移后核对 ``dim_exam_points`` / ``knowledge_exam_map`` / ``question_exam_map`` 行数，
  并跑 ``integrity_check`` 与 ``foreign_key_check``。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
# 开发树里底座 SDK 与插件仓是兄弟目录；装到宿主后 SDK 已在解释器路径上。
OPERATOR_ROOT = PLUGIN_ROOT.parents[2] / "jiuzhang-operator"
for _path in (PLUGIN_ROOT, OPERATOR_ROOT):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from backend.bank_engine import migrate_v16, paths  # noqa: E402


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _snapshot(conn: sqlite3.Connection) -> dict[str, int]:
    """按迁移后的逻辑名统计，避免改名前后字典键不同导致「行数变化」误报。"""
    tables = _table_names(conn)
    source = "dim_exam_points" if "dim_exam_points" in tables else "dim_exam_directions"
    result: dict[str, int] = {}
    for logical, physical in (
        ("dim_exam_points", source),
        ("knowledge_exam_map", "knowledge_exam_map"),
        ("question_exam_map", "question_exam_map"),
    ):
        if physical in tables:
            result[logical] = int(
                conn.execute(f"SELECT COUNT(*) FROM {physical}").fetchone()[0]
            )
        else:
            result[logical] = -1
    return result


def _backup(conn: sqlite3.Connection, db_path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = db_path.with_name(db_path.name + f".bak-v16-{stamp}")
    if target.exists():
        raise SystemExit(f"备份目标已存在，拒绝覆盖：{target}")
    with sqlite3.connect(target) as dest:
        conn.backup(dest)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="v16 考向 → 考点结构迁移")
    parser.add_argument("--db", type=Path, default=None, help="题库 SQLite 路径")
    parser.add_argument("--dry-run", action="store_true", help="只打印现状，不写库")
    parser.add_argument("--no-backup", action="store_true", help="跳过自动备份")
    args = parser.parse_args(argv)

    db_path = (args.db or paths.engine_db_path()).resolve()
    if not db_path.exists():
        raise SystemExit(f"题库不存在：{db_path}")

    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version >= 26:
            print(f"db       : {db_path}")
            print(f"version  : {version}")
            print("skip     : v26 已删除考点表，本脚本停用")
            return 0
        if version != 15:
            print(f"db       : {db_path}")
            print(f"version  : {version}")
            print("skip     : 本脚本只处理 v15 老库；请用 builder 升级")
            return 0
        before = _snapshot(conn)
        print(f"db       : {db_path}")
        print(f"version  : {version}")
        print(f"before   : {before}")
        if args.dry_run:
            print("dry-run  : 未做任何写入")
            return 0

        if version < 16 and not args.no_backup:
            print(f"backup   : {_backup(conn, db_path)}")

        changed = migrate_v16.upgrade(conn)
        after = _snapshot(conn)
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        foreign = conn.execute("PRAGMA foreign_key_check").fetchall()
        print(f"changed  : {changed}")
        print(f"after    : {after}")
        print(f"integrity: {integrity}")
        print(f"foreign  : {'ok' if not foreign else foreign[:5]}")
        if before != after:
            print("FAIL: 行数发生变化，请用备份回滚", file=sys.stderr)
            return 2
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
