"""题库引擎 v2 的自动建库：按插件 schema 建 46 表，再灌入全量种子。

建库在临时文件里完成，原子替换目标库；任何一步失败都不留下半成品。
已有合法结构直接复用；低版本库先在原地迁移，只有显式 ``force`` 或结构损坏时才重建，
重建前先备份。
"""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from . import (
    legacy_textbook,
    migrate_legacy,
    migrate_v10,
    migrate_v11,
    migrate_v12,
    migrate_v13,
    migrate_v14,
    migrate_v15,
    migrate_v16,
    migrate_v17,
    migrate_v18,
    migrate_v19,
    migrate_v20,
    migrate_v21,
    migrate_v22,
    migrate_v23,
    migrate_v24,
    migrate_v25,
    migrate_v26,
    migrate_v27,
    migrate_v7,
    migrate_v8,
    migrate_v9,
    paths,
    seeding,
)
from .models import BuildReport

BASE_TABLES: tuple[str, ...] = (
    "dict_subjects",
    "dict_grades",
    "dict_question_types",
    "dict_difficulties",
    "dict_question_qualities",
    "dict_exam_types",
    "dict_exam_levels",
    "dict_exam_orgs",
    "dim_regions",
    "dim_schools",
    "dim_textbook_versions",
    "dim_textbooks",
    "dim_textbook_chapters",
    "exams",
    "exam_school_map",
    "dim_knowledge_points",
    "chapter_knowledge_map",
    "knowledge_module_map",
    "ingest_batches",
    "raw_questions",
    "dim_modules",
    "stems",
    "stem_options",
    "stem_exams",
    "questions",
    "question_images",
    "question_answers",
    "question_remarks",
    "question_solutions",
    "question_supplements",
    "question_usage",
    "question_tag_states",
    "question_knowledge_map",
    "dict_subject_thoughts",
    "dict_solution_methods",
    "dict_core_competencies",
    "solution_thought_map",
    "solution_method_map",
    "solution_competency_map",
    "question_extensions",
    "legacy_textbook_map",
    "bank_meta",
)
CREATE_TABLE_RE = re.compile(
    r"CREATE\s+(?:VIRTUAL\s+)?TABLE\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE
)


class EngineBuildError(RuntimeError):
    pass


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        table: int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])
        for table in seeding.EXPECTED_COUNTS
    }


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%'"
        )
    }


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(row[1]).lower() for row in conn.execute("PRAGMA table_info(" + table + ")")
    }


def validate_connection(conn: sqlite3.Connection, *, require_seeds: bool) -> dict[str, int]:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version != paths.SCHEMA_VERSION:
        raise EngineBuildError(f"结构版本 {version} != {paths.SCHEMA_VERSION}")
    names = _table_names(conn)
    missing = sorted(set(BASE_TABLES) - names)
    if missing:
        raise EngineBuildError("缺表：" + "、".join(missing))
    # v23 / v24：拼音列是「运行时零计算」的前提，缺一列就当结构不可用（迁移会补，不该缺）。
    missing_columns = sorted(
        f"{table}.{column}"
        for columns_by_table in (migrate_v23.COLUMNS, migrate_v24.COLUMNS)
        for table, columns in columns_by_table.items()
        for column in columns
        if column not in _column_names(conn, table)
    )
    if migrate_v27.COLUMN not in _column_names(conn, migrate_v27.TABLE):
        missing_columns.append(f"{migrate_v27.TABLE}.{migrate_v27.COLUMN}")
    if missing_columns:
        raise EngineBuildError("缺结构列：" + "、".join(missing_columns))
    integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity != ["ok"]:
        raise EngineBuildError(f"integrity_check 异常：{integrity}")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise EngineBuildError(f"foreign_key_check 异常：{violations[:5]}")
    counts = _counts(conn)
    if require_seeds:
        mismatched = {
            table: (counts[table], expected)
            for table, expected in seeding.EXPECTED_COUNTS.items()
            if counts[table] != expected
        }
        if mismatched:
            raise EngineBuildError(f"种子计数不符：{mismatched}")
    return counts


def _backup_invalid(path: Path) -> Path | None:
    if not path.is_file():
        return None
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    target = path.with_name(path.name + f".invalid-{stamp}.bak")
    path.replace(target)
    return target


def migrate(conn: sqlite3.Connection, version: int) -> bool:
    if version == paths.SCHEMA_VERSION:
        return False
    if version not in (
        2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23,
        24, 25, 26,
    ):
        raise EngineBuildError(f"无法从结构版本 {version} 迁移到 {paths.SCHEMA_VERSION}")
    if version < 6:
        migrate_legacy.run(conn, version)
    # v7 的迁移含 sort_order 回填，只对 v6 及更老的库执行；v7 库直接进 v8，
    # 否则会按主键序重排老师已经拖好的顺序。
    if version in (2, 3, 4, 5, 6):
        migrate_v7.upgrade(conn)
    if version < 8:
        migrate_v8.upgrade(conn)
    if version < 9:
        migrate_v9.upgrade(conn)
    if version < 10:
        migrate_v10.upgrade(conn)
    if version < 11:
        migrate_v11.upgrade(conn)
    if version < 12:
        migrate_v12.upgrade(conn)
    if version < 13:
        migrate_v13.upgrade(conn)
    if version < 14:
        migrate_v14.upgrade(conn)
    if version < 15:
        migrate_v15.upgrade(conn)
    if version < 16:
        migrate_v16.upgrade(conn)
    if version < 17:
        migrate_v17.upgrade(conn)
    if version < 18:
        migrate_v18.upgrade(conn)
    if version < 19:
        migrate_v19.upgrade(conn)
    if version < 20:
        migrate_v20.upgrade(conn)
    if version < 21:
        migrate_v21.upgrade(conn)
    if version < 22:
        migrate_v22.upgrade(conn)
    if version < 23:
        migrate_v23.upgrade(conn)
    if version < 24:
        migrate_v24.upgrade(conn)
    if version < 25:
        migrate_v25.upgrade(conn)
    if version < 26:
        migrate_v26.upgrade(conn)
    if version < 27:
        migrate_v27.upgrade(conn)
    return True


def _build_into(path: Path, schema: Path) -> dict[str, int]:
    temp = path.with_name(path.name + ".part")
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(temp) + suffix)
        if candidate.exists():
            candidate.unlink()
    body = schema.read_text(encoding="utf-8")
    declared = {name.lower() for name in CREATE_TABLE_RE.findall(body)}
    missing = sorted(name for name in BASE_TABLES if name not in declared)
    if missing:
        raise EngineBuildError("schema 缺表：" + "、".join(missing))
    conn = sqlite3.connect(temp, timeout=30.0)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        # 临时表/语句日志放内存，不走系统 TEMP（被安全软件钉住时 SQLite 会 CANTOPEN）。
        conn.execute("PRAGMA temp_store = MEMORY")
        # 建库期就落 WAL：否则首启并发连接各自切日志模式抢排它锁致 database is locked。
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(body)
        with conn:
            counts = seeding.apply_seeds(conn)
            migrate_v7.backfill_sort_order(conn)
            legacy_textbook.ensure_mapping(conn)
            # v23 / v24：种子行灌完就地补拼音，出厂库与重建库一样「运行时零计算」。
            for line in migrate_v23.backfill(conn).lines():
                print(line, flush=True)
            for line in migrate_v24.backfill(conn).lines():
                print(line, flush=True)
        validate_connection(conn, require_seeds=True)
    finally:
        conn.close()
    os.replace(temp, path)
    return counts


def build_engine(
    *,
    force: bool = False,
    db_path: Path | None = None,
    schema: Path | None = None,
) -> BuildReport:
    target = Path(db_path) if db_path else paths.engine_db_path()
    schema_file = Path(schema) if schema else paths.schema_path()
    if not schema_file.is_file():
        raise EngineBuildError(f"缺 schema：{schema_file}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and not force:
        conn = sqlite3.connect(target, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            # 临时表/语句日志放内存，不走系统 TEMP（被安全软件钉住时 SQLite 会 CANTOPEN）。
            conn.execute("PRAGMA temp_store = MEMORY")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            migrate(conn, version)
            conn.commit()
            counts = validate_connection(conn, require_seeds=False)
        except (sqlite3.Error, EngineBuildError):
            conn.close()
            _backup_invalid(target)
        except BaseException:
            # 迁移自己回滚后抛出的中止信号（v21 删数据迁移）：关连接原样上报，
            # 绝不落到下面的「备份后重建」——那等于把老师的题库清空。
            conn.close()
            raise
        else:
            conn.close()
            return BuildReport(str(target), False, counts)
    elif target.is_file():
        _backup_invalid(target)
    counts = _build_into(target, schema_file)
    return BuildReport(str(target), True, counts)
