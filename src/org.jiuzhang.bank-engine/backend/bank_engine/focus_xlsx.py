"""考点对照 xlsx 读取（v26 起只保留解析，导入功能已下线）。

``exam_focus_nodes`` 已删除，命令行不再写库；``read_triples`` 仍可供离线核对
xlsx 内容。xlsx 是 zip + XML，这里只用标准库解析，不依赖 openpyxl。
"""

from __future__ import annotations

import argparse
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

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


def main() -> None:
    parser = argparse.ArgumentParser(description="读取考点对照 xlsx（导入功能 v26 已下线）")
    parser.add_argument("--xlsx", required=True, help="考点对照 xlsx 路径")
    args = parser.parse_args()
    triples = read_triples(args.xlsx)
    print("triples=" + str(len(triples)))
    print("import=已下线（v26 已删除 exam_focus_nodes）")


if __name__ == "__main__":
    main()
