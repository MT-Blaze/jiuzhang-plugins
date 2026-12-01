"""无号题整卷拆题：用本地页区域文字当锚点，把被上一题吞掉的题从块里切出来。

整卷 MinerU Markdown 只按行首题号切块，原卷里没有题号的题（如 B-001 第 7 题）
会整段并进上一题块，被 ``question_parser`` 塞进上一题的 D 选项。本模块只搬原文：
把块和锚点做同一套「比对归一」，在块里找锚点前缀切点，切成「前段＋后段」；
找不到或不安全就保持原样并记说明，绝不补写、改写或生成题目内容。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# 题号行（与 mineru_whole 单源）：容忍行首 #/空格，写法「1.」「1、」「1．」「1：」「第1题」。
HEAD_RE = re.compile(r"^\s*#{0,6}\s*(?:第\s*(\d{1,3})\s*题|(\d{1,3})\s*[.．、:：])")
# 区域文字开头的题号：``第 N 题`` / ``N.`` / ``N、``，比对前先剥掉。
_NUMBER_LEAD_RE = re.compile(r"^\s*(?:第\s*\d{1,3}\s*题|\d{1,3}\s*[.．、:：)）])\s*")


def document_of(block: str, number: int) -> dict[str, Any]:
    """一块 Markdown → 契约题目；走既有 shapes＋parse_question 单段口径。"""
    from ..service import _document
    from ..intake import shapes
    from jzo_plugin_sdk.content import question_parser

    text = HEAD_RE.sub("", shapes.normalize(block)[0], count=1).strip()
    parsed = question_parser.parse_question(text)
    options = [{"key": str(option.get("label") or ""),
                "content": str(option.get("text") or "")}
               for option in parsed.get("options") or [] if isinstance(option, dict)]
    return _document(str(parsed.get("stem") or text).strip(), options,
                     str(parsed.get("answer") or ""), int(parsed.get("blanks") or 0),
                     "", str(number))


def region_anchors(batch_id: str) -> dict[int, str]:
    """批次页区域文字 → {题号: 区域原文}；读不到或结构不符给空字典，绝不打断识别。"""
    from ...pending import service

    try:
        data = service.list_batch_questions(batch_id)
    except Exception:  # noqa: BLE001 - 读库失败不该打断整卷识别
        return {}
    pages = data.get("page_images") if isinstance(data, dict) else None
    if not isinstance(pages, list):
        return {}
    anchors: dict[int, str] = {}
    for page in pages:
        regions = page.get("regions") if isinstance(page, dict) else None
        if not isinstance(regions, list):
            continue
        for region in regions:
            if not isinstance(region, dict):
                continue
            try:
                number = int(region.get("no") or 0)
            except (TypeError, ValueError):
                continue
            text = region.get("text")
            if not isinstance(text, str):
                continue
            text = _NUMBER_LEAD_RE.sub("", text.strip(), count=1).strip()
            if number > 0 and text:
                anchors[number] = text
    return anchors


# 已知 LaTeX 命令 → 符号；同一套比对两侧都用，保证 ``\sqrt`` 与 ``√`` 能对上。
_LATEX_SYMBOLS = {
    "\\sqrt": "√", "\\triangle": "△", "\\angle": "∠", "\\cdot": "·",
    "\\times": "×", "\\leq": "≤", "\\le": "≤", "\\geq": "≥", "\\ge": "≥",
    "\\neq": "≠", "\\ne": "≠", "\\pi": "π", "\\in": "∈",
}
# 比对时直接丢弃的字符：空白、LaTeX 包裹符与常见中英文标点。
_STRIP_CHARS = set(" \t\r\n\u3000$\\{}_&,，.。、;；:：()（）[]【】〔〕'\"“”‘’")
_PREFIX_SIZES = (12, 10, 8, 6)
_MIN_ANCHOR = 4
_MIN_HEAD = 20
_MIN_TAIL = 10


def _normalize(text: str) -> tuple[str, list[int]]:
    """比对归一：返回（归一后串，归一字符→原文下标）；只找切点，绝不回写原文。"""
    text = unicodedata.normalize("NFKC", text).replace("\u2212", "-")
    chars: list[str] = []
    origin: list[int] = []
    index, total = 0, len(text)
    while index < total:
        char = text[index]
        if char == "\\":
            end = index + 1
            while end < total and text[end].isalpha():
                end += 1
            symbol = _LATEX_SYMBOLS.get(text[index:end])
            if symbol is not None:
                chars.append(symbol)
                origin.append(index)
            index = end if end > index + 1 else index + 1
            continue
        if char == "^":  # ^2 / ^3 幂次拉平成普通数字（NFKC 后 ²/³ 也是数字）
            index += 1
            continue
        if char in _STRIP_CHARS:
            index += 1
            continue
        chars.append(char)
        origin.append(index)
        index += 1
    return "".join(chars), origin


def _cut_problem(block_text: str, cut: int) -> str:
    """切点安全检查；不安全返回原因，安全返回空串。"""
    if cut < _MIN_HEAD:
        return "切点太靠前（前段不足 %d 字）" % _MIN_HEAD
    if len(block_text) - cut < _MIN_TAIL:
        return "切点后正文太短（不足 %d 字）" % _MIN_TAIL
    if not block_text[:cut].strip():
        return "切完原题块会变空"
    if not block_text[cut:].strip():
        return "切完新题块会变空"
    return ""


def _find_cut(block_text: str, anchor_text: str) -> tuple[int | None, str]:
    """在块里找锚点前缀的切点；返回（原文下标或 None，没切成的说明）。"""
    norm_block, block_map = _normalize(block_text)
    norm_anchor, _ = _normalize(anchor_text)
    if len(norm_anchor) < _MIN_ANCHOR:
        return None, "本地锚点太短（不足 %d 字）" % _MIN_ANCHOR
    sizes = [size for size in _PREFIX_SIZES if size <= len(norm_anchor)]
    unsafe = ""
    for size in sizes or [len(norm_anchor)]:
        position = norm_block.find(norm_anchor[:size])
        if position < 0:
            continue
        cut = block_map[position]
        reason = _cut_problem(block_text, cut)
        if not reason:
            return cut, ""
        unsafe = unsafe or reason
    return None, unsafe or "在 Markdown 里找不到锚点前缀"


def repair(parsed: list[tuple[int, str]], expected_numbers: list[int],
           anchors: dict[int, str]) -> tuple[list[tuple[int, str]], list[str]]:
    """按本地锚点把缺失题从上一题块切出，返回（新 parsed，说明列表）。

    只搬原文：优先从题号更小且最近的已识别块切，切不成就保持原样并写清原因，
    交给调用方挂到 route 上。``expected_numbers`` 是本地应存在的题号。
    """
    blocks: list[list[Any]] = [[number, text] for number, text in parsed]
    notes: list[str] = []
    present = {number for number, _text in blocks}
    missing = [number for number in sorted(expected_numbers) if number not in present]
    for number in missing:
        anchor = anchors.get(number) if isinstance(anchors, dict) else None
        if not isinstance(anchor, str) or not anchor.strip():
            notes.append("第 %d 题缺本地页区域文字，保留占位" % number)
            continue
        order = [pos for pos in range(len(blocks)) if blocks[pos][0] < number]
        order.sort(key=lambda pos: blocks[pos][0], reverse=True)
        order += [pos for pos in range(len(blocks)) if blocks[pos][0] >= number]
        placed, unsafe = False, ""
        for pos in order:
            source_number, block_text = blocks[pos][0], blocks[pos][1]
            cut, reason = _find_cut(block_text, anchor)
            if cut is None:
                unsafe = unsafe or reason
                continue
            blocks[pos][1] = block_text[:cut].rstrip()
            blocks.insert(pos + 1, [number, block_text[cut:]])
            notes.append("第 %d 题按本地页区域锚点从第 %d 题块补拆"
                         % (number, source_number))
            placed = True
            break
        if not placed:
            notes.append("第 %d 题没补拆：%s，保留占位"
                         % (number, unsafe or "找不到可用的锚点切点"))
    return [(number, text) for number, text in blocks], notes
