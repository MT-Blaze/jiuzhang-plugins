'MinerU 表格 HTML → LaTeX ``tabular``：入库前一次性换掉，渲染层只认一种写法。'
from __future__ import annotations
import html
import re
_TABLE_RE = re.compile(r"<table\b[^>]*>([\s\S]*?)</table\s*>", re.I)
_ROW_RE = re.compile(r"<tr\b[^>]*>([\s\S]*?)</tr\s*>", re.I)
_CELL_RE = re.compile(r"<t[hd]\b([^>]*)>([\s\S]*?)</t[hd]\s*>", re.I)
_SPAN_ATTR_RE = re.compile(
    r"(?<![\w-])(rowspan|colspan)\s*=\s*"
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>/]+))",
    re.I)
_MAX_SPAN = 1000
_BR_RE = re.compile(r"<br\s*/?>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"[ \t\u3000\u00a0]+")
_EMPTY_MATH_RE = re.compile(r"\$\s*\$")
_ONLY_MARK_RE = re.compile(r"[\s$]*")
_TAG_DOLLAR_LEFT_RE = re.compile(r"<\s*\$")
_TAG_DOLLAR_RIGHT_RE = re.compile(r"\$\s*>")
def _clean_tag_pollution(body: str) -> str:
    return _TAG_DOLLAR_RIGHT_RE.sub(">", _TAG_DOLLAR_LEFT_RE.sub("<", body))
def _clean_cell(raw: str) -> str:
    """单元格 HTML → 一行纯文本：去标签、拆 BR、清空数学对、摘落单美元。"""
    text = _BR_RE.sub(" ", str(raw or ""))
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _SPACE_RE.sub(" ", text).strip()
    if not text:
        return ""
    while text.startswith("$ "):
        rest = text[2:].lstrip()
        if not rest.startswith("$"):
            break
        text = rest
    while text.endswith(" $") and text[:-2].rstrip().endswith("$"):
        text = text[:-2].rstrip()
    text = _EMPTY_MATH_RE.sub("", text).strip()
    if not text or _ONLY_MARK_RE.fullmatch(text):
        return ""
    if text.count("$") % 2 == 1:
        if text.startswith("$"):
            text = text[1:]
        elif text.endswith("$"):
            text = text[:-1]
        text = text.strip()
    if not text:
        return ""
    text = text.replace("&", r"\&")
    return text
def _spans_of(attrs: str) -> tuple[int, int]:
    """单元格属性 → ``(rowspan, colspan)``；非法、0、负值按 1，超大值夹到上限。"""
    spans = {"rowspan": 1, "colspan": 1}
    seen: set[str] = set()
    for match in _SPAN_ATTR_RE.finditer(attrs or ""):
        name = match.group(1).lower()
        if name in seen:
            continue
        seen.add(name)
        raw = next((value for value in match.groups()[1:] if value is not None), "")
        try:
            span = int(raw.strip())
        except (TypeError, ValueError):
            span = 1
        spans[name] = max(1, min(span, _MAX_SPAN))
    return spans["rowspan"], spans["colspan"]
def _rows_of(body: str) -> list[list[str]]:
    '表内 HTML → 直角行×单元格网格；一行都没认出来就交空清单（调用方保留原文）。'
    raw_rows: list[list[tuple[str, int, int]]] = []
    for row_match in _ROW_RE.finditer(body):
        cells: list[tuple[str, int, int]] = []
        for cell in _CELL_RE.finditer(row_match.group(1)):
            rowspan, colspan = _spans_of(cell.group(1))
            cells.append((_clean_cell(cell.group(2)), rowspan, colspan))
        if cells:
            raw_rows.append(cells)
    if not raw_rows:
        return []
    total_rows = len(raw_rows)
    occupied: set[tuple[int, int]] = set()
    grid: dict[tuple[int, int], str] = {}
    for row_index, cells in enumerate(raw_rows):
        column = 0
        for text, rowspan, colspan in cells:
            while (row_index, column) in occupied:
                column += 1
            span_rows = min(rowspan, total_rows - row_index)
            span_cols = 0
            while (span_cols < colspan
                   and (row_index, column + span_cols) not in occupied):
                span_cols += 1
            span_cols = max(1, span_cols)
            for row_offset in range(span_rows):
                for col_offset in range(span_cols):
                    target = (row_index + row_offset, column + col_offset)
                    if target in occupied:
                        continue
                    occupied.add(target)
                    grid[target] = text if col_offset == 0 else ""
            column += span_cols
    width = max((col for _row, col in occupied), default=-1) + 1
    width = max(1, width)
    return [[grid.get((row_index, col), "") for col in range(width)]
            for row_index in range(total_rows)]
def _span_rows_of(body: str) -> list[list[tuple[str, int, int]]]:
    """表内 HTML → 带 rowspan/colspan 的原始行（保留合并语义，不展开）。"""
    raw_rows: list[list[tuple[str, int, int]]] = []
    for row_match in _ROW_RE.finditer(body):
        cells: list[tuple[str, int, int]] = []
        for cell in _CELL_RE.finditer(row_match.group(1)):
            rowspan, colspan = _spans_of(cell.group(1))
            cells.append((_clean_cell(cell.group(2)), rowspan, colspan))
        if cells:
            raw_rows.append(cells)
    return raw_rows
def _layout_span_rows(
        raw_rows: list[list[tuple[str, int, int]]]
) -> tuple[list[list[tuple[str, int, int]]], int]:
    '原始单元格 → (每行锚点单元格, 总列数)；保留 rowspan/colspan 合并关系。'
    if not raw_rows:
        return [], 0
    total_rows = len(raw_rows)
    occupied: set[tuple[int, int]] = set()
    anchors: dict[tuple[int, int], tuple[str, int, int]] = {}
    for row_index, cells in enumerate(raw_rows):
        column = 0
        for text, rowspan, colspan in cells:
            while (row_index, column) in occupied:
                column += 1
            span_rows = max(1, min(rowspan, total_rows - row_index))
            span_cols = 0
            while (span_cols < colspan
                   and (row_index, column + span_cols) not in occupied):
                span_cols += 1
            span_cols = max(1, span_cols)
            anchors[(row_index, column)] = (text, span_rows, span_cols)
            for row_offset in range(span_rows):
                for col_offset in range(span_cols):
                    occupied.add((row_index + row_offset, column + col_offset))
            column += span_cols
    width = max((col for _row, col in occupied), default=-1) + 1
    width = max(1, width)
    rows: list[list[tuple[str, int, int]]] = []
    for row_index in range(total_rows):
        row: list[tuple[str, int, int]] = []
        column = 0
        while column < width:
            anchor = anchors.get((row_index, column))
            if anchor is not None:
                row.append(anchor)
                column += anchor[2]
            elif (row_index, column) in occupied:
                column += 1
            else:
                row.append(("", 1, 1))
                column += 1
        rows.append(row)
    return rows, width
def _cell_latex(text: str, rowspan: int, colspan: int) -> str:
    """单元格 → LaTeX：合并格用标准 ``\\multirow`` / ``\\multicolumn`` 承载。"""
    body = text
    if rowspan > 1:
        body = r"\multirow{%d}{*}{%s}" % (rowspan, body)
    if colspan > 1:
        body = r"\multicolumn{%d}{c}{%s}" % (colspan, body)
    return body
def _tabular(rows: list[list], columns: int | None = None) -> str:
    '行×单元格 → LaTeX tabular；单元格可为 str 或 ``(text, rowspan, colspan)``。'
    if columns is None:
        columns = max(
            sum(cell[2] if isinstance(cell, tuple) else 1 for cell in row)
            for row in rows)
    spec = "|" + "|".join("c" for _ in range(columns)) + "|"
    lines = [r"\begin{tabular}{" + spec + "}", r"\hline"]
    for row in rows:
        cells: list[str] = []
        for cell in row:
            if isinstance(cell, tuple):
                text, rowspan, colspan = cell
            else:
                text, rowspan, colspan = cell, 1, 1
            cells.append(_cell_latex(text, rowspan, colspan))
        lines.append(" & ".join(cells) + r" \\ \hline")
    lines.append(r"\end{tabular}")
    return "\n".join(lines)
_SEP_CELL_RE = re.compile(r":?-{3,}:?\Z")
def _split_md_row(line: str) -> list[str] | None:
    'Markdown 表格行 → 单元格原文；不是表格行返回 ``None``。'
    text = line.strip()
    if len(text) < 2 or not text.startswith("|") or not text.endswith("|"):
        return None
    cells: list[str] = []
    buf: list[str] = []
    in_math = False
    index = 1
    end = len(text) - 1
    while index < end:
        char = text[index]
        if char == "\\" and index + 1 < end:
            nxt = text[index + 1]
            if nxt == "|":
                buf.append("|")  # 转义竖线还原成正文里的一个字面竖线
            else:
                buf.append(char + nxt)
            index += 2
            continue
        if char == "$":
            in_math = not in_math
        elif char == "|" and not in_math:
            cells.append("".join(buf).strip())
            buf = []
            index += 1
            continue
        buf.append(char)
        index += 1
    cells.append("".join(buf).strip())
    return cells
def _is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(_SEP_CELL_RE.match(cell) for cell in cells)
def _split_collapsed_row(line: str) -> list[str]:
    """被折成一行、行间用 ``||`` 相连的 Markdown 表格 → 逐行；不像真表就原样返回。"""
    if "||" not in line:
        return [line]
    parts = [part.strip() for part in line.split("||")]
    if len(parts) < 2 or any(not part for part in parts):
        return [line]
    rows: list[str] = []
    cells_list: list[list[str]] = []
    for part in parts:
        if not part.startswith("|"):
            part = "|" + part
        if not part.endswith("|"):
            part = part + "|"
        cells = _split_md_row(part)
        if cells is None or len(cells) < 2:
            return [line]
        rows.append(part)
        cells_list.append(cells)
    if not any(_is_separator(cells) for cells in cells_list):
        return [line]
    return rows
def _expand_collapsed_tables(text: str) -> str:
    """把折成一行的 Markdown 表还原成逐行表；没有 ``||`` 时零改动。"""
    if "||" not in text:
        return text
    out: list[str] = []
    for line in text.split("\n"):
        out.extend(_split_collapsed_row(line))
    return "\n".join(out)
def _md_cell(text: str) -> str:
    """Markdown 单元格 → tabular 单元格：只转义列分隔符，原文与公式一字不改。"""
    return re.sub(r"(?<!\\)&", r"\\&", text.strip())
def convert_markdown_tables(text: str) -> str:
    """把 Markdown 竖线表换成 LaTeX tabular；不像表的段落原样保留。"""
    if not isinstance(text, str) or "|" not in text:
        return text
    lines = _expand_collapsed_tables(text).split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        head = _split_md_row(lines[index])
        sep = _split_md_row(lines[index + 1]) if index + 1 < len(lines) else None
        if (head is None or sep is None or len(head) < 2
                or len(sep) != len(head) or not _is_separator(sep)):
            out.append(lines[index])
            index += 1
            continue
        block = [head]
        cursor = index + 1
        same_width = True
        while cursor < len(lines):
            cells = _split_md_row(lines[cursor])
            if cells is None:
                break
            block.append(cells)
            if len(cells) != len(head):
                same_width = False
            cursor += 1
        if not same_width:
            out.extend(lines[index:cursor])
            index = cursor
            continue
        rows = [block[0]] + block[2:]  # block[1] 是分隔行，不是数据
        out.append(_tabular([[_md_cell(cell) for cell in row] for row in rows]))
        index = cursor
    return "\n".join(out)
def convert_tables(text: str) -> str:
    """HTML 表格优先，其次 Markdown 竖线表；两者都只搬原文、都可重复执行。"""
    return convert_markdown_tables(convert_html_tables(text))
_TABULAR_RE = re.compile(r"\\begin\{tabular\}[\s\S]*?\\end\{tabular\}")
_TABLE_PLACEHOLDER_RE = re.compile(r"\u0000TAB(\d+)\u0000")
def stash_tables(text: str) -> tuple[str, list[str]]:
    """把文本里的表格整段换成占位符；返回 ``(文本, 表格块清单)``，无表时零改动。"""
    if not isinstance(text, str) or not text:
        return text, []
    blocks: list[str] = []
    def replace(match: re.Match[str]) -> str:
        blocks.append(match.group(0))
        return "\u0000TAB%d\u0000" % (len(blocks) - 1)
    stashed = _TABULAR_RE.sub(replace, convert_tables(text))
    stashed = _TABLE_RE.sub(replace, stashed)
    return stashed, blocks
def restore_tables(text: str, blocks: list[str]) -> str:
    """把 :func:`stash_tables` 的占位符换回原表格；没有表格块时一字不动。"""
    if not blocks or not isinstance(text, str):
        return text
    def replace(match: re.Match[str]) -> str:
        index = int(match.group(1))
        return blocks[index] if 0 <= index < len(blocks) else match.group(0)
    return _TABLE_PLACEHOLDER_RE.sub(replace, text)
def convert_html_tables(text: str) -> str:
    """把文本里的 ``<table>…</table>`` 全部换成 LaTeX tabular；失败段原样保留。"""
    if not isinstance(text, str) or "<table" not in text.lower():
        return text
    def replace(match: re.Match[str]) -> str:
        try:
            raw_rows = _span_rows_of(_clean_tag_pollution(match.group(1)))
            rows, columns = _layout_span_rows(raw_rows)
        except Exception:  # noqa: BLE001 - 转换失败只保原文，绝不吞内容
            return match.group(0)
        if not rows:
            return match.group(0)
        try:
            return _tabular(rows, columns)
        except Exception:  # noqa: BLE001
            return match.group(0)
    return _TABLE_RE.sub(replace, text)
def convert_fields(document: dict) -> None:
    '原地转换题目里所有可能出表格的文本字段（题干/选项/解析/答案）。'
    if not isinstance(document, dict):
        return
    stem = document.get("stem")
    if isinstance(stem, str) and stem:
        document["stem"] = convert_tables(stem)
    options = document.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and isinstance(option.get("content"), str):
                option["content"] = convert_tables(option["content"])
    from . import solution_fields
    solution_fields.map_texts(document, convert_tables)
    answer = document.get("answer")
    if isinstance(answer, dict):
        for key in ("content", "final"):
            value = answer.get(key)
            if isinstance(value, str) and value:
                answer[key] = convert_tables(value)
__all__ = ["convert_fields", "convert_html_tables", "convert_markdown_tables",
           "convert_tables", "restore_tables", "stash_tables"]
