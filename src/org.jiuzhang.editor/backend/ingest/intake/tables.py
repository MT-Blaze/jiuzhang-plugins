"""MinerU 表格 HTML → LaTeX ``tabular``：入库前一次性换掉，渲染层只认一种写法。

MinerU 的整卷 Markdown 会把表格直接吐成 ``<table><tr><td>…``；题面/选项/解析
落库前不分它是 HTML 还是 LaTeX，公式包裹看到 ``<`` 与 ``$`` 就按普通文本切，
实测会产出 ``<$td>`` 一类杂散美元符号。这里在包裹之前先把整张表换成
``\\begin{tabular}…\\end{tabular}``，正文里只剩一种表格表示。

做法都是**只搬原文**：

- 单元格里只去掉标签本身（``<br>`` 当空格），文字、公式、标点一个不改；
- MinerU 常留 ``$ $`` 空数学对，原样渲染只会多两个美元符号，按空白清掉；
- 单元格首尾若剩一个落单的 ``$``（旧链路包裹留下的），把落单的那一个摘掉；
- ``rowspan`` / ``colspan`` 用标准 LaTeX ``\\multirow`` / ``\\multicolumn``
  保留合并关系（不展开成重复行），渲染层据此还原 ``td[rowspan]/td[colspan]``；
- 转换失败（没有行列、标签残缺）时**原样保留整段 HTML**，不丢原文；
  渲染层仍按普通文本显示，包裹层把 ``<table>…</table>`` 整段保护起来。

幂等：转换后文本里不再有 ``<table>``，再跑一遍一字不动。

单题识别链路（云端与本地 VLM）还会吐 Markdown 竖线表，同一口径在
:func:`convert_markdown_tables` 里处理：只认「表头 + 分隔行 + 列数一致」的块，
其余原样保留；``stash_tables`` / ``restore_tables`` 给记号归一复用，避免表格被包成公式。
"""

from __future__ import annotations

import html
import re

_TABLE_RE = re.compile(r"<table\b[^>]*>([\s\S]*?)</table\s*>", re.I)
_ROW_RE = re.compile(r"<tr\b[^>]*>([\s\S]*?)</tr\s*>", re.I)
_CELL_RE = re.compile(r"<t[hd]\b([^>]*)>([\s\S]*?)</t[hd]\s*>", re.I)
# 合并单元格属性：大小写、单双引号、无引号、等号两侧空格都要认；值解析失败按 1。
_SPAN_ATTR_RE = re.compile(
    r"(?<![\w-])(rowspan|colspan)\s*=\s*"
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>/]+))",
    re.I)
# 防御 OCR 坏值（如 colspan=999999）：限制展开规模，避免一次转换吃爆内存。
_MAX_SPAN = 1000
_BR_RE = re.compile(r"<br\s*/?>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"[ \t\u3000\u00a0]+")
_EMPTY_MATH_RE = re.compile(r"\$\s*\$")
_ONLY_MARK_RE = re.compile(r"[\s$]*")
# 标签被污染成 ``<$td>`` / ``</td$>``：美元符号插进了标签括号里，标签就认不出。
# 只摘紧贴 ``<`` 或 ``>`` 的那一个，正常的 ``$x$</td>``（$ 在 < 前、但不是紧贴
# 标签名）不受影响。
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
    # MinerU 会在真公式两侧再带一对空数学对（如 ``$ $x$ $``）。紧贴空白的
    # 首/尾美元若后面/前面仍是公式定界符，那是污染而不是公式边界；先摘掉。
    # ``$ x $`` 这种合法写法不满足条件，保持原样。
    while text.startswith("$ "):
        rest = text[2:].lstrip()
        if not rest.startswith("$"):
            break
        text = rest
    while text.endswith(" $") and text[:-2].rstrip().endswith("$"):
        text = text[:-2].rstrip()
    # ``$ $`` / ``$  $`` 是 MinerU 留下的空数学对，渲染出来只剩两个孤零零的美元。
    text = _EMPTY_MATH_RE.sub("", text).strip()
    if not text or _ONLY_MARK_RE.fullmatch(text):
        return ""
    # 落单的 $（数为奇数）只可能是旧包裹或污染留下的：摘掉首/尾那一个。
    if text.count("$") % 2 == 1:
        if text.startswith("$"):
            text = text[1:]
        elif text.endswith("$"):
            text = text[:-1]
        text = text.strip()
    if not text:
        return ""
    # 列分隔符必须转义，否则单元格正文里的 & 会被当成下一列。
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
    """表内 HTML → 直角行×单元格网格；一行都没认出来就交空清单（调用方保留原文）。

    ``rowspan`` 在后续被跨行的同列重复同一文本（纯 LaTeX tabular 与现有渲染器都能
    直观显示合并关系）；``colspan`` 首列放文本、其余占位补空串。所有行补空到最宽列，
    越界/重叠的合并按先到先得夹紧，不抛异常。
    """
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
            # 当前行后续列若已被上面的 rowspan 占了，colspan 截断到第一个冲突前。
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
    """原始单元格 → (每行锚点单元格, 总列数)；保留 rowspan/colspan 合并关系。

    - 被前序行的 ``rowspan`` 占住的列不在后续行重复出格（浏览器按 td[rowspan]
      自动占位）；空位补 ``("", 1, 1)``，保证每行锚点 + 占位覆盖满总列数。
    - 越界/重叠的合并按先到先得夹紧：``rowspan`` 不超出表尾，``colspan`` 不跨进
      已被占住的列，不抛异常。
    """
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
    """行×单元格 → LaTeX tabular；单元格可为 str 或 ``(text, rowspan, colspan)``。

    列数缺省按各行 colspan 之和的最大值定；合并关系原样保留，不展开成重复行。
    """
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


# ---------------------------------------------------------------------------
# Markdown 竖线表（识别链路兜底）
#
# 单题 AI 识别/本地 VLM 常把表格写成 ``| a | b |`` + ``| --- | --- |``。
# 这种表一旦进了 ``clean_recognized_text`` 的折行合并就被并成一行，再也认不出是表，
# 所以必须在清洗前换成 tabular。只做保守识别：首尾都要有竖线、紧跟着分隔行、
# 每行列数一致；有一条不符合就整段原样留着，绝不猜。
# ---------------------------------------------------------------------------
_SEP_CELL_RE = re.compile(r":?-{3,}:?\Z")


def _split_md_row(line: str) -> list[str] | None:
    """Markdown 表格行 → 单元格原文；不是表格行返回 ``None``。

    ``$...$`` 里的竖线（``$|x|$``）与 ``\\|`` 转义都不当列分隔，避免把公式切坏。
    """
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


def _md_cell(text: str) -> str:
    """Markdown 单元格 → tabular 单元格：只转义列分隔符，原文与公式一字不改。"""
    return re.sub(r"(?<!\\)&", r"\\&", text.strip())


def convert_markdown_tables(text: str) -> str:
    """把 Markdown 竖线表换成 LaTeX tabular；不像表的段落原样保留。"""
    if not isinstance(text, str) or "|" not in text:
        return text
    lines = text.split("\n")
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
            # 列数对不上就不猜：整段竖线表原样留着。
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


# 表格保护占位：记号归一（本地 VLM 的裸公式补 ``$``）会把 tabular 包成公式，
# 先换占位跳过去，归一再换回来。占位符不是空白、也不是数学字符，清洗链全程不动它。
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
    # HTML 转换失败留下的原样表格也一起保护，同样不许被包成公式。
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
    """原地转换题目里所有可能出表格的文本字段（题干/选项/解析/答案）。

    入库走 ``math_wrap.apply_document``，这里先换表再包裹；重复执行不变。
    HTML 表格优先，其次 Markdown 竖线表（单题识别链路会吐后者）。
    """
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
