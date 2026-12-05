"""引擎库 v17 → v18：两层题干模型 + 模块/地区/引用/打标四类新对象。

v18 是破坏性结构变更：题目相关表按新定义整表重建（实测旧库 questions = 0），
exams 新增 name 卷名并保留粗粒度单值 region_id（不建地区映射表），
questions_fts 换成 stems_fts。v19 已删除 exams.volume_code：本迁移按 v19 的卷形状建表，
不再先补一列再让 v19 删掉。
旧 questions 一律拆成 stems（题干）+ questions（问法，prompt 空、ordinal = 1）；
旧 question_exams.score 丢弃（v18 无分值）。

迁移四律：先落文件备份、整段 SAVEPOINT 可回滚、对象全部幂等创建、版本号最后写；
重复调用是空操作。无法关闭外键且旧题目模块非空时拒绝迁移，避免静默丢数据。
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from .migrate_v18_sql import (
    BACKUP_SUFFIX,
    CREATE_INDEX_SQL,
    DIM_MODULES_DDL,
    EXAM_SCHOOL_MAP_DDL,
    EXAMS_DDL,
    EXPECTED_COLUMNS,
    LEGACY_QUESTION_TABLES,
    NEW_TABLES,
    REBUILT_QUESTION_TABLES,
    SAVEPOINT,
    STEMS_DDL,
    STEMS_FTS_DDL,
    STEM_EXAMS_DDL,
    STEM_OPTIONS_DDL,
    TEMP_PREFIX,
    TRIGGER_SQL,
    VERSION,
)
from .seeds.exam_seed import EXAM_TYPE_ROWS
from .seeds.module_seed import MODULE_ROWS


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if str(row[1]) == "main" and row[2]:
            return Path(str(row[2]))
    return None


def _backup(conn: sqlite3.Connection) -> Path | None:
    """进事务前落 <db>.pre-v18.bak；内存库跳过，已有备份不覆盖（幂等）。"""
    path = _database_file(conn)
    if path is None or not path.is_file():
        return None
    target = path.with_name(path.name + BACKUP_SUFFIX)
    if target.exists():
        return target
    try:
        # 显式 close：sqlite3 的连接上下文管理器只提交不关闭，漏关会把备份文件
        # 句柄留在 Windows 上，临时目录清理因此报 WinError 32。
        destination = sqlite3.connect(target)
        try:
            conn.backup(destination)
        finally:
            destination.close()
    except (sqlite3.Error, OSError):
        shutil.copy2(path, target)
    return target


def _disable_foreign_keys(conn: sqlite3.Connection) -> bool:
    """重建父表需要关外键；事务中 PRAGMA 无效，此时返回 False。"""
    if conn.in_transaction:
        return False
    enabled = int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
    if not enabled:
        return False
    conn.execute("PRAGMA foreign_keys = OFF")
    return True


def _ensure_dict_rows(conn: sqlite3.Connection) -> bool:
    changed = False
    tables = _tables(conn)
    if "dim_modules" not in tables:
        conn.execute(DIM_MODULES_DDL)
        changed = True
    if _count(conn, "dim_modules") == 0:
        conn.executemany(
            "INSERT OR IGNORE INTO dim_modules "
            "(id, code, name, sort_order, subject_id) VALUES (?, ?, ?, ?, ?)",
            MODULE_ROWS,
        )
        changed = True
    if "dict_exam_types" in tables:
        before = _count(conn, "dict_exam_types")
        conn.executemany(
            "INSERT OR IGNORE INTO dict_exam_types "
            "(id, name, code, sort_order) VALUES (?, ?, ?, ?)",
            EXAM_TYPE_ROWS,
        )
        changed = changed or _count(conn, "dict_exam_types") != before
    return changed


def _copy_stems(conn: sqlite3.Connection) -> None:
    tables = _tables(conn)
    if "questions" not in tables or _count(conn, "stems"):
        return
    conn.execute(
        "INSERT INTO stems (id, subject_id, stem, format_id, module_id, raw_id, "
        "deleted_at, created_at, updated_at, status, revision, author, schema_version) "
        "SELECT 's_' || substr(id, 3), subject_id, stem, question_type_id, NULL, "
        "raw_id, deleted_at, created_at, updated_at, status, revision, author, "
        "schema_version FROM questions"
    )


def _copy_stem_options(conn: sqlite3.Connection) -> None:
    tables = _tables(conn)
    if "question_options" not in tables or _count(conn, "stem_options"):
        return
    conn.execute(
        "INSERT INTO stem_options (id, stem_id, option_label, content, "
        "is_correct, sort_order) "
        "SELECT id, 's_' || substr(question_id, 3), option_label, content, "
        "is_correct, 0 FROM question_options"
    )


def _copy_stem_exams(conn: sqlite3.Connection) -> None:
    tables = _tables(conn)
    if "question_exams" not in tables or _count(conn, "stem_exams"):
        return
    conn.execute(
        "INSERT INTO stem_exams (stem_id, exam_id, question_no) "
        "SELECT 's_' || substr(question_id, 3), exam_id, question_no "
        "FROM question_exams"
    )


# 旧表 → 新表的数据搬运 SQL；新表名带 v18_ 前缀，搬完再改名
COPY_SQL: dict[str, str] = {
    "questions": (
        "INSERT INTO v18_questions (id, stem_id, ordinal, prompt, difficulty_id, "
        "quality_id, usage_count, deleted_at, created_at, updated_at, status, "
        "revision, author, schema_version) "
        "SELECT id, 's_' || substr(id, 3), 1, '', difficulty_id, quality_id, 0, "
        "deleted_at, created_at, updated_at, status, revision, author, "
        "schema_version FROM questions"
    ),
    "question_answers": (
        "INSERT INTO v18_question_answers (id, question_id, answer_kind, "
        "answer_content, is_primary, sort_order, created_at) "
        "SELECT id, question_id, 'text', answer_content, is_primary, sort_order, "
        "created_at FROM question_answers"
    ),
    "question_solutions": (
        "INSERT INTO v18_question_solutions (id, question_id, content, is_primary, "
        "sort_order, created_at) "
        "SELECT id, question_id, content, is_primary, sort_order, created_at "
        "FROM question_solutions"
    ),
    "question_remarks": (
        "INSERT INTO v18_question_remarks (question_id, remark) "
        "SELECT question_id, remark FROM question_remarks"
    ),
    "question_supplements": (
        "INSERT INTO v18_question_supplements (id, question_id, namespace, "
        "field_key, field_value, sort_order) "
        "SELECT id, question_id, namespace, field_key, field_value, sort_order "
        "FROM question_supplements"
    ),
    "question_images": (
        "INSERT INTO v18_question_images (id, stem_id, question_id, belongs_to, "
        "option_id, path, tikz_code, alt, sort_order, created_at) "
        "SELECT id, CASE WHEN belongs_to IN ('stem', 'option') "
        "THEN 's_' || substr(question_id, 3) END, "
        "CASE WHEN belongs_to IN ('answer', 'solution') THEN question_id END, "
        "belongs_to, option_id, path, tikz_code, alt, sort_order, created_at "
        "FROM question_images"
    ),
    "question_knowledge_map": (
        "INSERT INTO v18_question_knowledge_map (question_id, knowledge_point_id) "
        "SELECT question_id, knowledge_point_id FROM question_knowledge_map"
    ),
}


def _rebuild_question_cluster(conn: sqlite3.Connection, foreign_keys_off: bool) -> bool:
    tables = _tables(conn)
    if "questions" not in tables or "stem" not in _columns(conn, "questions"):
        return False
    if not foreign_keys_off and _count(conn, "questions"):
        raise RuntimeError(
            "v18 重建题目表需要关闭外键；请在未开启事务的连接上重试"
        )
    for table, ddl in (
        ("stems", STEMS_DDL),
        ("stem_options", STEM_OPTIONS_DDL),
        ("stem_exams", STEM_EXAMS_DDL),
    ):
        if table not in _tables(conn):
            conn.execute(ddl)
    _copy_stems(conn)
    _copy_stem_options(conn)
    _copy_stem_exams(conn)
    for new, old, ddl in REBUILT_QUESTION_TABLES:
        temp = TEMP_PREFIX + new
        if temp not in _tables(conn):
            conn.execute(ddl.replace("CREATE TABLE " + new, "CREATE TABLE " + temp))
        if old in _tables(conn) and not _count(conn, temp):
            conn.execute(COPY_SQL[new])
    for table in LEGACY_QUESTION_TABLES:
        if table in _tables(conn):
            conn.execute("DROP TABLE " + table)
    if "questions_fts" in _tables(conn):
        conn.execute("DROP TABLE questions_fts")
    for new, _old, _ddl in REBUILT_QUESTION_TABLES:
        conn.execute("ALTER TABLE " + TEMP_PREFIX + new + " RENAME TO " + new)
    return True


def _rebuild_exams(conn: sqlite3.Connection, *, already_v18: bool) -> bool:
    if "exams" not in _tables(conn):
        conn.execute(EXAMS_DDL)
        return True
    if already_v18 or "region_id" not in _columns(conn, "exams"):
        return False
    region_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM exams WHERE region_id IS NOT NULL"
        ).fetchone()[0]
    )
    school_rows: list[tuple[int, int]] = []
    if "exam_school_map" in _tables(conn):
        school_rows = [
            (int(row[0]), int(row[1]))
            for row in conn.execute("SELECT exam_id, school_id FROM exam_school_map")
        ]
    temp = TEMP_PREFIX + "exams"
    if temp not in _tables(conn):
        conn.execute(EXAMS_DDL.replace("CREATE TABLE exams", "CREATE TABLE " + temp))
    conn.execute(
        "INSERT INTO " + temp + " (id, name, year, region_id, exam_org_id, "
        "exam_level_id, month, exam_type_id, mock_round, grade_id, semester, "
        "subject_id, file_sha256, file_name, file_size, imported_at) "
        "SELECT id, NULL, year, region_id, exam_org_id, exam_level_id, month, "
        "exam_type_id, mock_round, grade_id, semester, subject_id, "
        "NULL, NULL, NULL, NULL FROM exams"
    )
    moved = int(
        conn.execute(
            "SELECT COUNT(*) FROM " + temp + " WHERE region_id IS NOT NULL"
        ).fetchone()[0]
    )
    if moved != region_count:
        raise RuntimeError("迁移后 exams.region_id 非空行数与旧表不符")
    for table in ("question_exams", "exam_school_map"):
        if table in _tables(conn):
            conn.execute("DROP TABLE " + table)
    conn.execute("DROP TABLE exams")
    conn.execute("ALTER TABLE " + temp + " RENAME TO exams")
    conn.execute(EXAM_SCHOOL_MAP_DDL)
    conn.executemany(
        "INSERT INTO exam_school_map (exam_id, school_id) VALUES (?, ?)",
        school_rows,
    )
    return True


def _ensure_remaining(conn: sqlite3.Connection) -> bool:
    tables = _tables(conn)
    changed = False
    for table, ddl in NEW_TABLES:
        if table not in tables:
            conn.execute(ddl)
            changed = True
    if "stems_fts" not in _tables(conn):
        conn.execute(STEMS_FTS_DDL)
        changed = True
    for sql in CREATE_INDEX_SQL + TRIGGER_SQL:
        conn.execute(sql)
    return changed


def _validate(conn: sqlite3.Connection) -> None:
    tables = _tables(conn)
    if "exam_region_map" in tables:
        raise RuntimeError("v18 迁移后不应存在 exam_region_map")
    for table, expected in EXPECTED_COLUMNS.items():
        if table not in tables:
            raise RuntimeError(f"v18 迁移后缺表：{table}")
        missing = expected - _columns(conn, table)
        if missing:
            raise RuntimeError(f"{table} 缺列：{'、'.join(sorted(missing))}")
    stems = _count(conn, "stems")
    questions = _count(conn, "questions")
    if stems != questions:
        raise RuntimeError(f"stems({stems}) 与 questions({questions}) 行数不等")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"迁移后 foreign_key_check 异常：{violations[:5]}")


def _read_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def upgrade(conn: sqlite3.Connection) -> bool:
    """把 v17 库升到 v18；重复调用是空操作。返回是否发生了结构变更。"""
    version = _read_version(conn)
    if version > VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {VERSION}，拒绝降级")
    if version < VERSION and not conn.in_transaction:
        _backup(conn)
    was_in_transaction = conn.in_transaction
    foreign_keys_off = _disable_foreign_keys(conn)
    conn.execute("SAVEPOINT " + SAVEPOINT)
    changed = False
    try:
        changed = _ensure_dict_rows(conn) or changed
        changed = _rebuild_question_cluster(conn, foreign_keys_off) or changed
        changed = _rebuild_exams(conn, already_v18=version >= VERSION) or changed
        changed = _ensure_remaining(conn) or changed
        _validate(conn)
        if version < VERSION:
            conn.execute(f"PRAGMA user_version = {VERSION}")
            changed = True
        conn.execute("RELEASE " + SAVEPOINT)
        if not was_in_transaction:
            conn.commit()
        if foreign_keys_off:
            conn.execute("PRAGMA foreign_keys = ON")
        return changed
    except BaseException:
        conn.execute("ROLLBACK TO " + SAVEPOINT)
        conn.execute("RELEASE " + SAVEPOINT)
        if foreign_keys_off:
            conn.execute("PRAGMA foreign_keys = ON")
        raise


__all__ = ["upgrade"]
