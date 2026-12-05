"""v20 保守回填：把能确定的「章节 → 模块」关系落成知识点—模块挂载行。

回填只认两种确定情形，别的一律留空（宁可空着，也不许用模糊猜法批量灌）：
1. 章节名里出现且只出现一个同科模块名（如「6.5 解三角形」→ 模块 6 解三角形）；
2. 该章节已挂的知识点里，已有的模块挂载指向同一个模块（老师已确认过）。

跳过规则同样硬：
- 章节名没命中模块名 / 命中多个模块名 → 整章跳过；
- 学科不同（物理章节对数学模块）→ 整章跳过；
- 知识点已经挂了任意模块 → 不再叠加，只统计；
- 非数学学科知识点本来就该留空。

脚本可重复执行：写库一律 INSERT OR IGNORE，第二次跑新增 0 条；
输出里带「新增 / 已存在 / 跳过知识点 / 命中章节 / 跳过章节 / 桥表总行数」六个数。

用法：
    python -m bank_engine.backfill_v20 --db <库文件路径>
必须显式给 --db：脚本绝不自己去猜工作区里的真库。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

TABLE = "knowledge_module_map"
CHUNK = 300


@dataclass(frozen=True)
class BackfillReport:
    """一次回填的账：数字必须能对上脚本输出。"""

    filled: int
    existing: int
    skipped_points: int
    chapters_matched: int
    chapters_skipped: int
    table_rows: int

    def lines(self) -> list[str]:
        return [
            f"回填新增：{self.filled} 条",
            f"已在桥表（不重复写）：{self.existing} 条",
            f"跳过知识点（模块未定）：{self.skipped_points} 个",
            f"命中章节：{self.chapters_matched} / 有章节关联的章节 {self.chapters_matched + self.chapters_skipped}",
            f"跳过章节：{self.chapters_skipped}",
            f"桥表总行数：{self.table_rows}",
        ]


def _chunks(values: list[int]) -> Iterable[list[int]]:
    for start in range(0, len(values), CHUNK):
        yield values[start:start + CHUNK]


def _in_clause(column: str, values: list[int]) -> tuple[str, list[int]]:
    return column + " IN (" + ",".join("?" for _ in values) + ")", list(values)


def _load_by_ids(
    conn: sqlite3.Connection, sql: str, ids: list[int]
) -> dict[int, sqlite3.Row]:
    found: dict[int, sqlite3.Row] = {}
    for part in _chunks(list(dict.fromkeys(ids))):
        clause, params = _in_clause("id", part)
        for row in conn.execute(sql + " WHERE " + clause, params):
            found[int(row["id"])] = row
    return found


def _module_rows(conn: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    return {
        int(row["id"]): row
        for row in conn.execute("SELECT id, name, subject_id FROM dim_modules")
    }


def _chapter_links(conn: sqlite3.Connection) -> dict[int, list[int]]:
    """章节 → 挂在该章节下的知识点 id（按桥表顺序）。单表读。"""
    links: dict[int, list[int]] = {}
    for row in conn.execute(
        "SELECT chapter_id, knowledge_point_id FROM chapter_knowledge_map "
        "ORDER BY chapter_id, sort_order, knowledge_point_id"
    ):
        links.setdefault(int(row[0]), []).append(int(row[1]))
    return links


def _point_modules(conn: sqlite3.Connection) -> dict[int, set[int]]:
    modules: dict[int, set[int]] = {}
    for row in conn.execute(
        "SELECT knowledge_point_id, module_id FROM " + TABLE
    ):
        modules.setdefault(int(row[0]), set()).add(int(row[1]))
    return modules


def _module_orders(conn: sqlite3.Connection) -> dict[int, int]:
    """每个模块下一个可用 sort_order = 现有最大值 + 1。"""
    orders: dict[int, int] = {}
    for row in conn.execute(
        "SELECT module_id, MAX(sort_order) FROM " + TABLE + " GROUP BY module_id"
    ):
        orders[int(row[0])] = int(row[1]) + 1
    return orders


def _match_module(name: str, subject_id: int, modules: dict[int, sqlite3.Row]) -> int | None:
    """章节名里出现且只出现一个同科模块名才算命中；多个同名模块即弃权。"""
    hits = [
        module_id
        for module_id, row in modules.items()
        if int(row["subject_id"]) == subject_id and str(row["name"]) in name
    ]
    return hits[0] if len(hits) == 1 else None


def _ensure_table(conn: sqlite3.Connection) -> None:
    names = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if TABLE not in names:
        raise RuntimeError("库里没有 " + TABLE + "：请先把结构迁到 v20")


def run(conn: sqlite3.Connection) -> BackfillReport:
    """按上面的确定规则回填；重复调用新增 0 条。返回本次账目。"""
    _ensure_table(conn)
    modules = _module_rows(conn)
    links = _chapter_links(conn)
    chapter_ids = sorted(links)
    chapters = _load_by_ids(
        conn, "SELECT id, name, textbook_id FROM dim_textbook_chapters", chapter_ids
    )
    book_ids = [
        int(row["textbook_id"]) for row in chapters.values() if row["textbook_id"] is not None
    ]
    books = _load_by_ids(conn, "SELECT id, subject_id FROM dim_textbooks", book_ids)
    point_ids = sorted({point for points in links.values() for point in points})
    points = _load_by_ids(
        conn, "SELECT id, name, subject_id, code FROM dim_knowledge_points", point_ids
    )
    mapped = _point_modules(conn)
    orders = _module_orders(conn)

    # 第一轮：章节名能确定模块的章节，整章挂上去。
    chapter_module: dict[int, int] = {}
    for chapter_id in chapter_ids:
        chapter = chapters.get(chapter_id)
        if chapter is None or chapter["textbook_id"] is None:
            continue
        book = books.get(int(chapter["textbook_id"]))
        if book is None:
            continue
        module_id = _match_module(
            str(chapter["name"]), int(book["subject_id"]), modules
        )
        if module_id is not None:
            chapter_module[chapter_id] = module_id

    # 第二轮：本章章节已挂的知识点全部指向同一个模块时，补到同章还没挂的点上。
    for chapter_id in chapter_ids:
        if chapter_id in chapter_module:
            continue
        known = {
            module
            for point in links[chapter_id]
            for module in mapped.get(point, set())
        }
        if len(known) == 1:
            chapter_module[chapter_id] = next(iter(known))

    filled = 0
    existing = 0
    touched: set[int] = set()
    try:
        for chapter_id in sorted(chapter_module):
            module_id = chapter_module[chapter_id]
            for point_id in links.get(chapter_id, []):
                point = points.get(point_id)
                if point is None:
                    continue
                # 学科必须与模块一致：物理章节绝不会被数学模块收走。
                if int(point["subject_id"]) != int(modules[module_id]["subject_id"]):
                    continue
                touched.add(point_id)
                if mapped.get(point_id):
                    existing += 1
                    continue
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO " + TABLE + 
                    " (module_id, knowledge_point_id, sort_order) VALUES (?, ?, ?)",
                    (module_id, point_id, orders.get(module_id, 0)),
                )
                if cursor.rowcount:
                    filled += 1
                    mapped.setdefault(point_id, set()).add(module_id)
                    orders[module_id] = orders.get(module_id, 0) + 1
                else:
                    existing += 1
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise

    mapped_ids = set(mapped)
    skipped_points = sum(1 for point in point_ids if point not in mapped_ids)
    table_rows = int(conn.execute("SELECT COUNT(*) FROM " + TABLE).fetchone()[0])
    return BackfillReport(
        filled=filled,
        existing=existing,
        skipped_points=skipped_points,
        chapters_matched=len(chapter_module),
        chapters_skipped=len(chapter_ids) - len(chapter_module),
        table_rows=table_rows,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="v20 章节 → 模块保守回填")
    parser.add_argument("--db", required=True, type=Path, help="引擎库文件路径（必填）")
    args = parser.parse_args(argv)
    path = Path(args.db)
    if not path.is_file():
        print("库文件不存在：" + str(path), file=sys.stderr)
        return 2
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        report = run(conn)
    finally:
        conn.close()
    print("回填库：" + str(path))
    for line in report.lines():
        print(line)
    return 0


__all__ = ["BackfillReport", "main", "run"]


if __name__ == "__main__":
    raise SystemExit(main())
