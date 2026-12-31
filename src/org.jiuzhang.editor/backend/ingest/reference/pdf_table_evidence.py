"""整卷表格证据：识别文本表格块并隔离版面里的表格块，避免误挂题图。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/latex_normalize.py`` 的 HTML/管道表格归一判据与
``mathbank/parsing_pipeline.py`` 的插图归属逻辑（表格块不是题图）。参考项目没有
独立的 ``pdf_table_evidence`` 模块，本模块把这两处判据收敛为统一证据层，供
MinerU 整卷、云端 AI OCR 与纯文本整卷共用，取代散在手写的表格/版面过滤。
"""

from __future__ import annotations

import re
from typing import Any

from .figure_common import FIGURE_BLOCK_TYPES, NOISE_BLOCK_TYPES

__all__ = [
    "collect_table_evidence",
    "is_figure_block",
    "partition_layout_blocks",
    "table_block_paths",
]

_HTML_TABLE_RE = re.compile(r"<table\b[^>]*>([\s\S]*?)</table\s*>", re.I)
_ROW_RE = re.compile(r"<tr\b[^>]*>([\s\S]*?)</tr\s*>", re.I)
_CELL_RE = re.compile(r"<t[hd]\b[^>]*>([\s\S]*?)</t[hd]\s*>", re.I)
_TABULAR_RE = re.compile(r"\\begin\{tabular\*?\}([\s\S]*?)\\end\{tabular\*?\}")
_PIPE_SEP_RE = re.compile(r"^\s*\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")
_MATH_RE = re.compile(r"\$|\\\(|\\\[|\\begin\{")
_SPAN_RE = re.compile(r"\b(?:rowspan|colspan)\s*=", re.I)


def _table_item(kind: str, text: str, index: int, rows: int, cols: int) -> dict[str, Any]:
    item: dict[str, Any] = {
        "kind": kind, "index": index, "rows": rows, "cols": cols,
        "chars": len(text), "has_math": bool(_MATH_RE.search(text)),
        "has_merge": bool(_SPAN_RE.search(text)) or "\\multicolumn" in text
                     or "\\multirow" in text,
    }
    return item


def _pipe_table_blocks(text: str) -> list[tuple[str, int, int]]:
    """Markdown 竖线表（表头 + 分隔行 + 连续数据行），返回 (块文本, 行数, 列数)。"""
    lines = text.split("\n")
    found: list[tuple[str, int, int]] = []
    index = 0
    while index + 1 < len(lines):
        head, sep = lines[index], lines[index + 1]
        if "|" not in head or not _PIPE_SEP_RE.match(sep):
            index += 1
            continue
        cols = len([cell for cell in head.strip().strip("|").split("|")])
        block = [head, sep]
        cursor = index + 2
        while cursor < len(lines) and "|" in lines[cursor] and lines[cursor].strip():
            block.append(lines[cursor])
            cursor += 1
        found.append(("\n".join(block), max(1, len(block) - 1), max(1, cols)))
        index = cursor
    return found


def collect_table_evidence(source_text: str) -> dict[str, Any]:
    """扫描整卷文本里的 HTML / tabular / 管道表格，输出只读证据清单。"""
    text = str(source_text or "")
    items: list[dict[str, Any]] = []
    for index, match in enumerate(_HTML_TABLE_RE.finditer(text)):
        rows = len(_ROW_RE.findall(match.group(1)))
        cells = [_CELL_RE.findall(row) for row in _ROW_RE.findall(match.group(1))]
        cols = max((len(row) for row in cells), default=0)
        items.append(_table_item("html", match.group(0), index, rows, cols))
    for index, match in enumerate(_TABULAR_RE.finditer(text)):
        body = match.group(0)
        rows = max(1, len(re.findall(r"\\\\", body)) + 1)
        cols = body.split("\n", 1)[0].count("&") + 1 if body else 0
        items.append(_table_item("tabular", body, index, rows, cols))
    for index, (block, rows, cols) in enumerate(_pipe_table_blocks(text)):
        items.append(_table_item("pipe", block, index, rows, cols))
    return {
        "kind": "pdf_table_evidence",
        "count": len(items),
        "html": sum(1 for item in items if item["kind"] == "html"),
        "tabular": sum(1 for item in items if item["kind"] == "tabular"),
        "pipe": sum(1 for item in items if item["kind"] == "pipe"),
        "items": items,
    }


def is_figure_block(record: Any) -> bool:
    """版面记录是否允许进入题图候选池（参考口径：表/页眉页脚不进）。"""
    if not isinstance(record, dict):
        return False
    kind = str(record.get("type") or "").strip().lower()
    # 空 type 的历史结果包按参考「未声明类型不拦截」口径放行；table/chart 等仍按白名单。
    return not kind or kind in FIGURE_BLOCK_TYPES


def partition_layout_blocks(layout: Any) -> dict[str, list[dict[str, Any]]]:
    """版面块按 figure / table / noise / other 分组，过滤判据单源。"""
    buckets: dict[str, list[dict[str, Any]]] = {
        "figure": [], "table": [], "noise": [], "other": []}
    for record in layout if isinstance(layout, list) else []:
        if not isinstance(record, dict):
            continue
        kind = str(record.get("type") or "").strip().lower()
        if kind == "table":
            buckets["table"].append(record)
        elif kind in NOISE_BLOCK_TYPES:
            buckets["noise"].append(record)
        elif is_figure_block(record):
            buckets["figure"].append(record)
        else:
            buckets["other"].append(record)
    return buckets


def table_block_paths(layout: Any) -> list[str]:
    """表格版面记录的图片路径（供证据/排查，绝不投放进题图池）。"""
    paths: list[str] = []
    for record in partition_layout_blocks(layout)["table"]:
        path = str(record.get("path") or record.get("img_path") or "").strip()
        if path:
            paths.append(path)
    return paths
