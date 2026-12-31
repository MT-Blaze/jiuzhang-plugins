"""AI 整卷回填分块定位：试卷版/答案解析版切分与按题号截取片段。"""
from __future__ import annotations
import re
from typing import Any
from ..answer_lines import normalize_answer_lines
from ..intake.question_head import HEAD_RE
ANSWER_FALLBACK_MAX_CHARS = 4000
_SECTION_START_RE = re.compile(
    r"^\s*#{0,6}\s*(?:[一二三四五六七八九十]{1,2}\s*[、.．]|"
    r"第\s*[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\s*卷)")
_ANSWER_HEAD_KEYS = ("参考答案", "答案与解析", "答案解析", "试题解析")
_NUMBERED_ANSWER_HEAD_RE = re.compile(r"^\s*【\s*\d{1,3}\s*题\s*答案\s*】")
_ANSWER_TITLE_RE = re.compile(
    r"^\s*#{1,6}\s+(?!\d{1,3}\s*[.．、:：)）])[^\n]{0,120}?"
    r"(?:参考答案|试题答案|答案解析|答案)(?:\s*[（(][^）)]{0,8}[）)])?\s*$")
def _number_of(line: str) -> int:
    match = HEAD_RE.match(line)
    if not match:
        return 0
    raw = match.group(1) or match.group(2)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return value if value > 0 else 0
def split_paper_answer(markdown: str) -> tuple[list[str], list[str]]:
    """整卷 Markdown → (试卷版行, 答案解析版行)；找不到答案区时后半段为空。"""
    lines = str(markdown or "").replace("\r\n", "\n").split("\n")
    first = next((line.strip() for line in lines if line.strip()), "")
    if first.startswith("#"):
        hits = [i for i, line in enumerate(lines) if line.strip() == first]
        if len(hits) >= 2:
            return lines[:hits[1]], lines[hits[1]:]
    from .mineru_split import _section_of
    seen_sections: set[str] = set()
    for index, line in enumerate(lines):
        text = line.strip()
        if len(text) <= 80 and (_ANSWER_TITLE_RE.match(text)
                                or _NUMBERED_ANSWER_HEAD_RE.match(text)
                                or any(key in text for key in _ANSWER_HEAD_KEYS)):
            return lines[:index], lines[index:]
        _kind, title = _section_of(line)
        if title:
            if title in seen_sections:
                return lines[:index], lines[index:]
            seen_sections.add(title)
    return lines, []
def question_positions(lines: list[str],
                       allow_bare: bool = False) -> dict[int, int]:
    '题号 → 行号；只在正式大节开始后按 1,2,3… 顺号认题头。'
    pos: dict[int, int] = {}
    expect = 1
    started = False
    bare_ok = allow_bare and not any(_SECTION_START_RE.match(line) for line in lines)
    for index, line in enumerate(lines):
        if not started:
            if _SECTION_START_RE.match(line):
                started = True
            elif bare_ok and _number_of(line) == 1:
                started = True
            else:
                continue
        number = _number_of(line)
        if not number:
            continue
        if number == expect and number not in pos:
            pos[number] = index
            expect += 1
        elif expect < number <= expect + 2 and number not in pos:
            pos[number] = index
            expect = number + 1
    return pos
def slice_section(lines: list[str], numbers: list[int],
                  allow_bare: bool = False) -> str:
    """按题号从一段卷面里截取对应题目原文片段（带最近大节标题）。"""
    if not lines or not numbers:
        return ""
    pos = question_positions(lines, allow_bare=allow_bare)
    present = [number for number in numbers if number in pos]
    if not present:
        return ""
    start = pos[min(present)]
    # 只认落在「上一道已识别题之后」的标题：再往上就跨进别题了，绝不把邻题并进来。
    previous = max((index for index in pos.values() if index < start), default=-1)
    for index in range(start - 1, max(-1, start - 12), -1):
        if index <= previous:
            break
        if lines[index].lstrip().startswith("#"):
            start = index
            break
    later = [pos[number] for number in pos if number > max(numbers)]
    end = min(later) if later else len(lines)
    wanted = {int(number) for number in numbers}
    # 下一题题号丢了（不在 pos 里）也按行首题号行截断，不把下一题内容吃进来。
    for index in range(start + 1, end):
        match = _LOOSE_HEAD_RE.match(lines[index])
        if match and int(match.group(1)) not in wanted:
            end = index
            break
    return "\n".join(lines[start:end]).strip()
_LOOSE_HEAD_RE = re.compile(r"^\s*#{0,6}\s*(\d{1,3})\s*[.．、:：)）]\s*(?!\d)")
_INLINE_OPTION_RE = re.compile(r"(?:^|(?<=[\s；;，,]))([A-H])[.．、]\s*")


def split_inline_options(text: str) -> str:
    """把挤在同一行的连续选项（A. … B. … C. … D. …）拆成逐行，方便 AI 回填拆选项。"""
    result: list[str] = []
    for line in str(text or "").split("\n"):
        marks = list(_INLINE_OPTION_RE.finditer(line))
        labels = [match.group(1) for match in marks]
        consecutive = (len(labels) >= 2
                       and labels == [chr(ord(labels[0]) + offset)
                                      for offset in range(len(labels))])
        if not consecutive:
            result.append(line)
            continue
        pieces: list[str] = []
        cursor = 0
        for match in marks:
            if match.start() <= cursor:
                continue
            pieces.append(line[cursor:match.start()].rstrip())
            cursor = match.start()
        pieces.append(line[cursor:].strip())
        result.extend(piece for piece in pieces if piece)
    return "\n".join(result)


def _loose_slice(lines: list[str], numbers: list[int]) -> str:
    """兜底：不依赖大节起始检测，直接按行首题号截取这些题的原文片段。"""
    want = {int(number) for number in numbers}
    out: list[str] = []
    capture = False
    for line in lines or []:
        match = _LOOSE_HEAD_RE.match(line)
        if match:
            number = int(match.group(1))
            if number in want:
                capture = True
            elif capture:
                capture = False
        if capture:
            out.append(line)
    return "\n".join(out).strip()


def chunk_snippet(paper: list[str], answer: list[str],
                  numbers: list[int], markdown: str = "") -> str:
    if not numbers:
        return str(markdown or "").strip()
    a = slice_section(paper, numbers)
    b = slice_section(answer, numbers, allow_bare=True)
    if not a:
        a = _loose_slice(paper, numbers)
    if not b:
        b = _loose_slice(answer, numbers)
    a = split_inline_options(a)
    b = split_inline_options(b)
    answer_text = "\n".join(answer).strip()
    if (not b and answer_text
            and not question_positions(answer, allow_bare=True)
            and len(answer_text) <= ANSWER_FALLBACK_MAX_CHARS):
        b = answer_text
    if not a and not b and len(numbers) == 1:
        return str(markdown or "").strip()
    parts: list[str] = []
    if a:
        parts.append("# 【试卷版片段】\n" + a)
    if b:
        parts.append("# 【答案解析版片段】\n" + b)
    return "\n\n".join(parts).strip()
def normalize_markdown(markdown: str) -> tuple[str, dict[str, Any]]:
    '整卷 Markdown 的答案区先归一（紧凑区间/一行多题/表格 → 逐题行）。'
    md = str(markdown or "").replace("\r\n", "\n")
    lines = md.split("\n")
    paper, answer = split_paper_answer(md)
    before_paper = sorted(question_positions(paper))
    before_answer = sorted(question_positions(answer, allow_bare=True))
    if not answer:
        return md, {"changed": False, "before_answer_positions": before_answer,
                    "after_answer_positions": before_answer}
    new_answer = normalize_answer_lines(list(answer))
    after_answer = sorted(question_positions(new_answer, allow_bare=True))
    if new_answer == list(answer):
        return md, {"changed": False, "before_answer_positions": before_answer,
                    "after_answer_positions": after_answer}
    new_md = "\n".join(list(lines[:len(paper)]) + new_answer)
    return new_md, {"changed": True, "before_answer_positions": before_answer,
                    "after_answer_positions": after_answer}
def expected_range(expected_numbers: Any, paper: list[str], answer: list[str]) -> list[int]:
    """本地题号 + 卷面/答案定位题号的闭区间；B-094 缺 11 也能被补齐进范围。"""
    known: set[int] = set()
    for value in expected_numbers or []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if 0 < number <= 99:
            known.add(number)
    known.update(n for n in question_positions(paper) if 0 < n <= 99)
    known.update(n for n in question_positions(answer, allow_bare=True)
                 if 0 < n <= 99)
    if not known:
        return []
    return list(range(min(known), max(known) + 1))
def build_ranges(numbers: list[int], chunk_size: int) -> list[list[int]]:
    if not numbers:
        return []
    size = max(1, int(chunk_size or DEFAULT_CHUNK_SIZE))
    return [numbers[i:i + size] for i in range(0, len(numbers), size)]
