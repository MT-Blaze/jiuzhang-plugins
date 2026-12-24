"""OCR/AI 解析原文里「解法一 … 解法二 …」的保守拆分（纯函数）。

只在标题明确、至少两段、每段非空、标题前没有游离正文时才拆；认不准就原样
返回空列表，绝不为了多解把单解改坏。标题行只认行首的「解法/方法 + 序号」，
序号须从 1、2 起递增，标题标记支持 Markdown 粗体、井号与中文方括号。
"""

from __future__ import annotations

import re
from typing import Any

_NUMERALS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "1": 1, "2": 2, "3": 3, "4": 4, "5": 5,
    "6": 6, "7": 7, "8": 8, "9": 9,
}
_HEADING_RE = re.compile(
    r"^[】\]]?[ \t]*(?:[:：.．、\-—][ \t]*(.*?)[ \t]*)?$"
)
_HEAD_PREFIX_RE = re.compile(
    r"^[ \t]*#{1,6}[ \t]*|^[ \t]*(?:\*\*|__)[ \t]*|"
    r"[ \t]*(?:\*\*|__)[ \t]*$"
)


def _probe_heading(line: str) -> tuple[str, int, str] | None:
    """剥掉 Markdown 强调/标题记号后识别行首「解法/方法 + 序号」。"""
    probe = _HEAD_PREFIX_RE.sub("", line).strip()
    lead = re.match(r"^[【\[]?[ \t]*(解法|方法)[ \t]*([一二三四五六七八九十]|[1-9])",
                    probe)
    if lead is None:
        return None
    rest = probe[lead.end():].strip()
    tail = _HEADING_RE.match(rest)
    if tail is None:
        return None
    number = _NUMERALS.get(lead.group(2))
    if number is None:
        return None
    return lead.group(1) + lead.group(2), number, (tail.group(1) or "")


def split_solution_text(text: Any) -> list[dict[str, Any]]:
    """解析原文 → ``[{title, content, is_primary}, ...]``；不明确时返回空列表。"""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        return []
    lines = raw.split("\n")
    headings: list[tuple[int, str, int, str]] = []
    for index, line in enumerate(lines):
        hit = _probe_heading(line)
        if hit is None:
            continue
        headings.append((index, hit[0], hit[1], hit[2]))
    if len(headings) < 2:
        return []
    if any(line.strip() for line in lines[:headings[0][0]]):
        return []
    nums = [item[2] for item in headings]
    if nums[0] != 1 or nums[1] != 2 or nums != list(range(1, len(nums) + 1)):
        return []
    titles = [item[1] for item in headings]
    if len(set(titles)) != len(titles):
        return []
    sections: list[dict[str, Any]] = []
    for position, (line_no, title, _number, inline) in enumerate(headings):
        stop = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
        body_lines = ([inline] if inline.strip() else []) + lines[line_no + 1:stop]
        content = "\n".join(body_lines).strip()
        if not content:
            return []
        sections.append({
            "title": title,
            "content": content,
            "is_primary": position == 0,
        })
    return sections


def apply_split(document: dict[str, Any]) -> bool:
    """文档只有单值 ``solution`` 且原文明显分段时原地拆成 ``solutions``。

    已有 ``solutions`` 时不动；拆不出两段时返回 False、文档零改动。
    """
    if not isinstance(document, dict):
        return False
    if isinstance(document.get("solutions"), list) and document["solutions"]:
        return False
    sections = split_solution_text(document.get("solution"))
    if len(sections) < 2:
        return False
    document["solutions"] = sections
    document["solution"] = sections[0]["content"]
    return True


__all__ = ["apply_split", "split_solution_text"]
