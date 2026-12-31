"""题库引擎 v2 的微内核服务层：短连接、参数校验与 Dataclass 出口。

对外只暴露 Python 对象，不序列化 JSON；数据库读写全部经 dao 模块的单表查询。
"""

from __future__ import annotations

import sqlite3
import tomllib
from pathlib import Path
from typing import Any

from .dao_base import session
from .service_module import (
    linkage_add_point_to_module,
    linkage_module_points,
    linkage_modules,
)
from . import (
    builder,
    dao_base,
    dao_console,
    dao_dictionary,
    dao_dimensions,
    dao_linkage,
    dao_module_map,
    dao_questions,
    entry,
    seeding,
    writer,
)
from .models import (
    Chapter,
    ChapterNode,
    CreatedQuestion,
    Dictionaries,
    EngineStatus,
    ImportReport,
    KnowledgeNode,
    KnowledgePoint,
    LinkedKnowledgePoint,
    Module,
    QuestionPage,
    QuestionRecord,
    ReferenceHit,
    Region,
    School,
    Textbook,
    TextbookTree,
    TextbookVersion,
)
DEFAULT_LIMIT = 20
MAX_LIMIT = 200


def _bounds(limit: int, offset: int) -> tuple[int, int]:
    if limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit 必须在 1..{MAX_LIMIT} 之间")
    if offset < 0:
        raise ValueError("offset 不能为负数")
    return limit, offset


def ensure_ready(db_path: Path | None = None) -> EngineStatus:
    '启动/验收检查：连库校验并**同步做一次**完整性检查（不是首屏热路径）。'
    with session(db_path) as conn:
        counts = builder.validate_connection(conn, require_seeds=False)
        return _status(conn, counts, deep=True)


def _status(conn: sqlite3.Connection, counts: dict[str, int], *,
            deep: bool = False) -> EngineStatus:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    integrity = "unchecked"
    violations = 0
    if deep:
        integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        violations = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    tables = int(conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0])
    return EngineStatus(
        db_path=str(conn.execute("PRAGMA database_list").fetchone()[2]),
        schema_version=version,
        integrity=integrity,
        foreign_key_violations=violations,
        table_count=tables,
        counts=counts,
        integrity_checked=deep,
    )


def status(db_path: Path | None = None) -> EngineStatus:
    '首屏轻状态：只做计数；完整性检查走 check_integrity() 按需触发。'
    with session(db_path) as conn:
        counts = {
            table: int(conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])
            for table in seeding.EXPECTED_COUNTS
        }
        return _status(conn, counts, deep=False)


def check_integrity(db_path: Path | None = None) -> dict[str, Any]:
    '按需完整性检查：PRAGMA integrity_check + foreign_key_check（可能耗时 1–2 秒）。'
    with session(db_path) as conn:
        integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        violations = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    return {
        "integrity": integrity,
        "foreign_key_violations": violations,
        "integrity_checked": True,
    }


def knowledge_points(
    *,
    subject_id: int | None = None,
    parent_id: int | None = None,
    roots_only: bool = False,
    keyword: str | None = None,
    limit: int = 200,
    offset: int = 0,
    db_path: Path | None = None,
) -> tuple[tuple[KnowledgePoint, ...], int]:
    limit, offset = _bounds(limit, offset)
    with session(db_path) as conn:
        items = dao_dimensions.list_knowledge_points(
            conn,
            subject_id=subject_id,
            parent_id=parent_id,
            roots_only=roots_only,
            keyword=keyword,
            limit=limit,
            offset=offset,
        )
        total = dao_dimensions.count_knowledge_points(
            conn,
            subject_id=subject_id,
            parent_id=parent_id,
            roots_only=roots_only,
            keyword=keyword,
        )
        return items, total


def knowledge_points_with_modules(
    *,
    subject_id: int | None = None,
    keyword: str | None = None,
    limit: int = 200,
    offset: int = 0,
    db_path: Path | None = None,
) -> tuple[tuple[KnowledgePoint, ...], dict[int, tuple[Module, ...]], int]:
    """知识点检索 + 每个点已挂的模块：录题端据此判断能不能自动带出模块。

    三张表分三步读（知识点 / 桥表 / 模块），组装留在这一层，不做连级 JOIN。
    """
    limit, offset = _bounds(limit, offset)
    with session(db_path) as conn:
        items = dao_dimensions.list_knowledge_points(
            conn, subject_id=subject_id, keyword=keyword, limit=limit, offset=offset
        )
        total = dao_dimensions.count_knowledge_points(
            conn, subject_id=subject_id, keyword=keyword
        )
        modules = dao_module_map.point_modules_map(conn, [item.id for item in items])
        return items, modules, total


def knowledge_point(point_id: int, *, db_path: Path | None = None) -> KnowledgePoint | None:
    with session(db_path) as conn:
        return dao_dimensions.get_knowledge_point(conn, point_id)


def knowledge_tree(
    subject_id: int,
    *,
    db_path: Path | None = None,
) -> tuple[KnowledgeNode, ...]:
    with session(db_path) as conn:
        return dao_dimensions.knowledge_tree(conn, subject_id=subject_id)


def questions_of_point(
    point_id: int,
    *,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    db_path: Path | None = None,
) -> QuestionPage:
    limit, offset = _bounds(limit, offset)
    with session(db_path) as conn:
        return dao_questions.questions_by_knowledge_point(
            conn, point_id, limit=limit, offset=offset
        )


def question(question_id: str, *, db_path: Path | None = None) -> QuestionRecord | None:
    with session(db_path) as conn:
        return dao_questions.get_question(conn, question_id)


def dictionaries(*, db_path: Path | None = None) -> Dictionaries:
    """录题下拉框的五张小字典：每一张都单表读出，不做跨表拼接。"""
    with session(db_path) as conn:
        return dao_dictionary.load_dictionaries(conn)


def modules(
    *,
    subject_id: int | None = None,
    keyword: str | None = None,
    db_path: Path | None = None,
) -> tuple[Module, ...]:
    """v18 模块字典：录题端按 module_code 挂题干的候选来源。"""
    with session(db_path) as conn:
        return dao_dimensions.list_modules(conn, subject_id=subject_id, keyword=keyword)


def regions(
    *,
    keyword: str | None = None,
    level: int | None = None,
    db_path: Path | None = None,
) -> tuple[Region, ...]:
    """参考地区的模糊搜索字典：省 / 市两级行政区划。"""
    with session(db_path) as conn:
        return dao_dimensions.list_regions(conn, keyword=keyword, level=level)


def school_dict(*, db_path: Path | None = None) -> tuple[School, ...]:
    """学校字典（录题端预填用）：整份一把读完，拼音直接取库里的列。

    与控制台的 console_list 分开：预填不需要分页，更不能漏行；v23 起
    拼音是行上的列，这里只读不算。
    """
    with session(db_path) as conn:
        return dao_dimensions.list_school_dict(conn)


def create_question(document: Any, *, db_path: Path | None = None) -> CreatedQuestion:
    """表单 → 解析外键 → 主表与从表分步落库；不合法时抛 ``EntryRejected``。

    一次会话内完成解析与写入：解析看到的外键与写入时的库是同一份，
    避免两次开库之间维度表被改掉。
    """
    with session(db_path) as conn:
        prepared = entry.prepare_question(conn, document)
        return writer.create_question(conn, prepared)


def textbooks(
    *,
    subject_id: int | None = None,
    grade_id: int | None = None,
    version_id: int | None = None,
    stage: str | None = None,
    db_path: Path | None = None,
) -> tuple[Textbook, ...]:
    with session(db_path) as conn:
        return dao_dimensions.list_textbooks(
            conn, subject_id=subject_id, grade_id=grade_id, version_id=version_id,
            stage=stage,
        )


def textbook_versions(
    *,
    subject_id: int | None = None,
    stage: str | None = None,
    db_path: Path | None = None,
) -> tuple[TextbookVersion, ...]:
    """全局设置【教材版本】下拉框：只出纯净版本名，按学段收口，册次交给章节树。"""
    with session(db_path) as conn:
        return dao_dimensions.list_textbook_versions(
            conn, subject_id=subject_id, stage=stage
        )


def chapters(
    textbook_id: int,
    *,
    parent_id: int | None = None,
    roots_only: bool = True,
    db_path: Path | None = None,
) -> tuple[Chapter, ...]:
    with session(db_path) as conn:
        return dao_dimensions.list_chapters(
            conn, textbook_id, parent_id=parent_id, roots_only=roots_only
        )


# ---- 字典控制台（阶段二）：基础五表读写与删除防呆，dataclass 进出 ----


def console_list(
    table: str,
    *,
    keyword: str | None = None,
    filters: dict[str, Any] | None = None,
    limit: int = 50,
    offset: int = 0,
    db_path: Path | None = None,
) -> tuple[tuple[Any, ...], int]:
    limit, offset = _bounds(limit, offset)
    with session(db_path) as conn:
        return dao_console.list_rows(
            conn, table, keyword=keyword, filters=filters, limit=limit, offset=offset
        )


def console_row(table: str, row_id: int, *, db_path: Path | None = None) -> Any:
    with session(db_path) as conn:
        return dao_console.get_row(conn, table, row_id)


def console_references(
    table: str, row_id: int, *, db_path: Path | None = None
) -> tuple[ReferenceHit, ...]:
    with session(db_path) as conn:
        return dao_console.find_references(conn, table, row_id)


def console_insert(table: str, values: dict[str, Any], *, db_path: Path | None = None) -> Any:
    with session(db_path) as conn:
        return dao_console.insert_row(conn, table, values)


def console_update(
    table: str, row_id: int, values: dict[str, Any], *, db_path: Path | None = None
) -> Any:
    with session(db_path) as conn:
        return dao_console.update_row(conn, table, row_id, values)


def console_delete(table: str, row_id: int, *, db_path: Path | None = None) -> None:
    with session(db_path) as conn:
        dao_console.delete_row(conn, table, row_id)


def console_import(text: str, *, db_path: Path | None = None) -> ImportReport:
    try:
        data = tomllib.loads(text)
    except ValueError as exc:
        raise ValueError("TOML 解析失败：" + str(exc)) from exc
    with session(db_path) as conn:
        return dao_console.import_rows(conn, data)


# ---- 四栏联动（阶段三）：章节树 / 关联读写 / 拖拽排序，dataclass 进出 ----


def linkage_version_tree(
    version_id: int,
    *,
    stage: str | None = None,
    subject_id: int | None = None,
    db_path: Path | None = None,
) -> tuple[TextbookTree, ...]:
    with session(db_path) as conn:
        return dao_linkage.version_tree(
            conn, version_id, stage=stage, subject_id=subject_id
        )


def linkage_chapter_points(
    chapter_id: int, *, db_path: Path | None = None
) -> tuple[LinkedKnowledgePoint, ...]:
    with session(db_path) as conn:
        return dao_linkage.chapter_points(conn, chapter_id)


def linkage_reorder(
    map_key: str,
    group_id: int,
    member_ids: list[int],
    *,
    db_path: Path | None = None,
) -> None:
    with session(db_path) as conn:
        dao_linkage.reorder(conn, map_key, group_id, member_ids)


def linkage_add_point(
    chapter_id: int | None,
    name: str,
    code: str | None = None,
    sort_order: int | None = None,
    *,
    subject_id: int | None = None,
    db_path: Path | None = None,
) -> LinkedKnowledgePoint:
    """新建知识点：v20 起章节可选，不挂章节时必须给 subject_id。"""
    with session(db_path) as conn:
        return dao_linkage.add_point(
            conn, chapter_id, name, code=code, sort_order=sort_order,
            subject_id=subject_id,
        )


__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "chapters",
    "console_delete",
    "console_import",
    "console_insert",
    "console_list",
    "console_references",
    "console_row",
    "console_update",
    "create_question",
    "dictionaries",
    "check_integrity",
    "ensure_ready",
    "knowledge_point",
    "knowledge_points",
    "knowledge_points_with_modules",
    "knowledge_tree",
    "linkage_add_point_to_module",
    "linkage_chapter_points",
    "linkage_module_points",
    "linkage_modules",
    "linkage_reorder",
    "linkage_version_tree",
    "modules",
    "question",
    "questions_of_point",
    "regions",
    "session",
    "status",
    "textbook_versions",
    "textbooks",
]
