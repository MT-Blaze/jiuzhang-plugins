"""答案区紧凑排版归一（纯函数）：只拆结构、补题号空格，不改答案正文。

MinerU 把整卷答案速查压成很少几行时（`1——8 CADCCBAB`、`9.ABD 10.BCD`、
`13. ... 14.3 15. ...`、HTML 答案表），按题号定位会整段失明。这里把答案区
拆成「一题一行、题号后带空格的规范题头」，供 AI 分块切片与本地答案速查读取。
"""

from __future__ import annotations

import html
import re
from typing import Any

_FW = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨａｂｃｄｅｆｇｈ",
    "0123456789ABCDEFGHabcdefgh")

_RANGE_LINE_RE = re.compile(
    r"^\s*(\d{1,3})\s*[—–\-~～－]+\s*(\d{1,3})\s+"
    r"([A-Ha-hＡ-Ｈ]{2,})\s*$")
_HEAD_AT_START_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、:：]\s*")
_NEXT_HEAD_RE = re.compile(r"(\d{1,3})\s*[.．、:：]")
_TABLE_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.I | re.S)
_TABLE_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_HTML_TABLE_RE = re.compile(r"<table\b[^>]*>[\s\S]*?</table\s*>", re.I)
_PIPE_TABLE_RE = re.compile(r"^\s*\|.+\|\s*$")
_PIPE_SPLIT_RE = re.compile(r"\s*\|\s*")


def _letters(value: str) -> str:
    return "".join(ch for ch in value.translate(_FW).upper() if "A" <= ch <= "H")


def _table_rows(text: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for block in _HTML_TABLE_RE.findall(text):
        for tr in _TABLE_ROW_RE.findall(block):
            cells = [html.unescape(_TAG_RE.sub("", cell)).strip()
                     for cell in _TABLE_CELL_RE.findall(tr)]
            if cells:
                rows.append(cells)
    return rows


def _pair_table_rows(rows: list[list[str]]) -> list[str] | None:
    """横向「题号行 + 答案行」表 → `1. C` 逐题行；纵向表不猜。"""
    if len(rows) < 2:
        return None
    first, second = rows[0], rows[1]
    if len(first) != len(second) or not first:
        return None
    numbers: list[int] = []
    for cell in first:
        token = str(cell or "").translate(_FW).strip(" .．、:：")
        if not token.isdigit():
            return None
        numbers.append(int(token))
    if any(number < 1 for number in numbers):
        return None
    out = []
    for number, value in zip(numbers, second):
        text = str(value or "").translate(_FW).strip()
        if text:
            out.append("%d. %s" % (number, text))
    return out or None


def expand_answer_table_line(line: str) -> list[str]:
    """HTML/管道答案表行 → 逐题答案行；不是可识别的两行表就原样返回。"""
    text = str(line or "")
    if "<table" in text.lower() or _PIPE_TABLE_RE.match(text):
        if "<table" in text.lower():
            rows = _table_rows(text)
        else:
            rows = []
            for raw in text.split("\n"):
                if not _PIPE_TABLE_RE.match(raw):
                    continue
                cells = [cell.strip() for cell in _PIPE_SPLIT_RE.split(raw.strip().strip("|"))]
                rows.append(cells)
        paired = _pair_table_rows(rows)
        if paired:
            return paired
    return [text]


def _split_multi_head(line: str) -> list[str]:
    """一行里并排的多个顺序题头（含 `14.3` 这种连写）拆成各自一行。"""
    head = _HEAD_AT_START_RE.match(line)
    if not head:
        return [line]
    current = int(head.group(1))
    if current < 1:
        return [line]
    pieces: list[str] = []
    last = 0
    cursor = head.end()
    for match in _NEXT_HEAD_RE.finditer(line, cursor):
        number = int(match.group(1))
        if number != current + 1 or number > 99:
            continue
        before = line[match.start() - 1] if match.start() > 0 else ""
        if not (before.isspace() or "\u3400" <= before <= "\u9fff"
                or before in "）)】]"):
            continue
        after = line[match.end():match.end() + 1]
        if after.isdigit():
            # 「14.3」缺分隔：只在数字后面还有空白/收尾，且不是行首小数的
            # 误切（例如 1. 2.5 这种答案正文）时才认。
            tail = line[match.end():]
            run = re.match(r"\d+", tail)
            rest = tail[run.end():] if run else ""
            if match.start() <= head.end() or not (rest[:1].isspace() or not rest):
                continue
            if number < 10 and not _NEXT_HEAD_RE.search(rest):
                continue
        pieces.append(line[last:match.start()].rstrip())
        last = match.start()
        current = number
    if not pieces:
        return [line]
    pieces.append(line[last:].strip())
    out: list[str] = []
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        piece = re.sub(r"^(\d{1,3})\.(?=\d)", r"\1. ", piece)
        out.append(piece)
    return out or [line]


def split_answer_line(line: str) -> list[str]:
    """单行答案区 → 规范行列表；区间展开、一行多题拆开、连写题头补空格。"""
    stripped = str(line or "").strip()
    if not stripped:
        return [line]
    match = _RANGE_LINE_RE.match(stripped)
    if match:
        low, high = int(match.group(1)), int(match.group(2))
        letters = _letters(match.group(3))
        if 1 <= low <= high <= 99 and len(letters) == high - low + 1:
            return ["%d. %s" % (low + offset, letter)
                    for offset, letter in enumerate(letters)]
        return [line]
    return _split_multi_head(line)


def normalize_answer_lines(lines: Any) -> list[str]:
    """答案区行列表 → 归一后的行列表；只加换行/补题头空格，不改正文。"""
    source = lines.split("\n") if isinstance(lines, str) else list(lines or [])
    joined = "\n".join(str(line or "") for line in source)
    # 多行 HTML 表格先整体拆，再把其余行逐行归一。
    if "<table" in joined.lower():
        pieces: list[str] = []
        cursor = 0
        lower = joined.lower()
        while True:
            start = lower.find("<table", cursor)
            if start < 0:
                pieces.append(joined[cursor:])
                break
            end = lower.find("</table", start)
            if end < 0:
                pieces.append(joined[cursor:])
                break
            end = lower.find(">", end)
            end = len(joined) if end < 0 else end + 1
            pieces.append(joined[cursor:start])
            pieces.append("\n".join(expand_answer_table_line(joined[start:end])) + "\n")
            cursor = end
        joined = "".join(pieces)
    out: list[str] = []
    for line in joined.split("\n"):
        for expanded in expand_answer_table_line(line):
            out.extend(split_answer_line(expanded))
    return out


__all__ = [
    "expand_answer_table_line",
    "normalize_answer_lines",
    "split_answer_line",
]
