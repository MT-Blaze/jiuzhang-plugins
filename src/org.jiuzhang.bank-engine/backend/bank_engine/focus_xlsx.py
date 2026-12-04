"""考点对照 xlsx → 一轮考点树：只取 章 / 讲 / 建议考点 三列，幂等导入。

用法（插件根目录执行）::

    python -m backend.bank_engine.focus_xlsx --db <引擎库> --xlsx <考点对照.xlsx>

xlsx 是 zip + XML，这里只用标准库解析，不依赖 openpyxl；年份等其余列一律不读。
导入按「父节点 + 名称」逐级查重，同路径已存在就复用，重复执行不产生新节点。
"""

from __future__ import annotations

import argparse
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from . import builder, dao_base, dao_focus, paths

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
CELL_RE = re.compile(r"^([A-Z]+)([0-9]+)$")
WANTED_COLUMNS = ("B", "C", "D")
SHEET_PATH = "xl/worksheets/sheet1.xml"
SHARED_PATH = "xl/sharedStrings.xml"


def _inline_text(cell: ElementTree.Element) -> str:
    return "".join(node.text or "" for node in cell.iter(NS + "t")).strip()


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if SHARED_PATH not in archive.namelist():
        return []
    root = ElementTree.fromstring(archive.read(SHARED_PATH))
    return [
        "".join(node.text or "" for node in item.iter(NS + "t")).strip()
        for item in root.findall(NS + "si")
    ]


def _cell_text(cell: ElementTree.Element, shared: list[str]) -> str:
    kind = cell.get("t") or ""
    if kind == "inlineStr":
        return _inline_text(cell)
    value = cell.findtext(NS + "v") or ""
    if kind == "s" and value.strip().isdigit():
        index = int(value.strip())
        if 0 <= index < len(shared):
            return shared[index]
    return value.strip()


def read_triples(path: str | Path) -> list[tuple[str, str, str]]:
    """读 sheet「考点对照」：跳过表头与空白行，只收 章 / 讲 / 建议考点 三列。"""
    with zipfile.ZipFile(path) as archive:
        sheet = ElementTree.fromstring(archive.read(SHEET_PATH))
        shared = _shared_strings(archive)
    triples: list[tuple[str, str, str]] = []
    for row in sheet.iter(NS + "row"):
        if int(row.get("r") or 0) <= 1:
            continue
        values: dict[str, str] = {}
        for cell in row.findall(NS + "c"):
            match = CELL_RE.match(cell.get("r") or "")
            if match and match.group(1) in WANTED_COLUMNS:
                values[match.group(1)] = _cell_text(cell, shared)
        chapter = values.get("B", "")
        talk = values.get("C", "")
        point = values.get("D", "")
        if chapter and talk and point:
            triples.append((chapter, talk, point))
    return triples


def ensure_schema(conn) -> None:  # type: ignore[no-untyped-def]
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version == paths.SCHEMA_VERSION:
        return
    if version > paths.SCHEMA_VERSION:
        raise RuntimeError(f"库结构版本 {version} 高于代码 {paths.SCHEMA_VERSION}，拒绝降级")
    builder.migrate(conn, version)
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version != paths.SCHEMA_VERSION:
        raise RuntimeError(f"迁移后结构版本仍为 {version}，期望 {paths.SCHEMA_VERSION}")


def run(db_path: str | Path, xlsx_path: str | Path, tree: str = "round1"):
    triples = read_triples(xlsx_path)
    conn = dao_base.connect(Path(db_path))
    try:
        ensure_schema(conn)
        return dao_focus.import_tree(conn, tree, triples)
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="把考点对照 xlsx 幂等导入考点树")
    parser.add_argument("--db", required=True, help="引擎库 .v2.db 路径")
    parser.add_argument("--xlsx", required=True, help="考点对照 xlsx 路径")
    parser.add_argument("--tree", default="round1", choices=dao_focus.TREES)
    args = parser.parse_args()
    report = run(args.db, args.xlsx, args.tree)
    print("tree=" + report.tree)
    for key in ("chapters", "talks", "points", "created", "existing"):
        print(key + "=" + str(getattr(report, key)))


if __name__ == "__main__":
    main()
