"""PDF 文本层兜底：MinerU 整卷 Markdown 漏题/漏选项时，用原卷 PDF 文本层补齐源文。

只做「把原文补回给 AI 提取」这一件事，不代替 AI 产出题目结构：
- MinerU 丢掉整道题（B-092 Q10）→ 从 PDF 文本层按题号找回题干与选项；
- MinerU 丢掉选项行（B-105 Q2）→ 从 PDF 文本层补回选项行；
- 同时给出题号 → 真实页码，供整卷建题回填 `page_no`。

PDF 读不出或文本层为空时返回空表，调用方保持原 Markdown 不变。
"""

from __future__ import annotations

import re
from typing import Any

from ..render import pdf as page_pdf

_SECTION_LINE_RE = re.compile(r"^\s*[一二三四五六七八九十]{1,2}\s*[、.．]")
_HEAD_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、:：]\s*(?!\d)")
_OPTION_START_RE = re.compile(r"(?m)(?:^|\s)([A-H])\s*[.．、:：)）]\s*")
_ANSWER_TITLE_RE = re.compile(
    r"(?:参考答案|答案与解析|答案解析|试题解析|评分标准|评分参考|"
    r"(?:数学|试题|试卷|答案)\s*答案\s*$|数学\s*答案\s*$)")
_SKIP_LINE_RE = re.compile(
    r"^\s*(?:第\s*\d+\s*页|学科网|www\.|.*第\s*\d+\s*页\s*/?\s*共\s*\d+\s*页)")
_FOOTER_NUM_RE = re.compile(r"^\s*\d{1,3}\s*$")


def _kind_of(line: str) -> str:
    try:
        from .mineru_split import _section_of

        kind, _title = _section_of(str(line or ""))
        return kind
    except Exception:  # noqa: BLE001 - 文本层标题识别失败不影响补题
        return ""


def _group_page_lines(lines: list[dict[str, Any]]) -> list[str]:
    """PDF 行碎片按纵向位置归并成阅读行（坐标原点在页面左下，top 大的在上）。"""
    ordered = sorted(
        (line for line in lines if str(line.get("text") or "").strip()),
        key=lambda line: (-float(line.get("top") or 0), float(line.get("left") or 0)))
    groups: list[dict[str, Any]] = []
    for line in ordered:
        top = float(line.get("top") or 0)
        left = float(line.get("left") or 0)
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        if groups and abs(groups[-1]["top"] - top) <= 6.0:
            groups[-1]["parts"].append((left, text))
        else:
            groups.append({"top": top, "parts": [(left, text)]})
    out: list[str] = []
    for group in groups:
        text = " ".join(part for _left, part in sorted(group["parts"],
                                                       key=lambda item: item[0]))
        text = re.sub(r"\s{2,}", " ", text).strip()
        if text:
            out.append(text)
    return out


def _is_skip_line(line: str) -> bool:
    return bool(_SKIP_LINE_RE.match(line) or _FOOTER_NUM_RE.match(line))


def question_blocks_from_pdf(data: bytes) -> dict[int, dict[str, Any]]:
    """PDF 字节 → {题号: {text（含题号前缀）, page_no, kind}}；只认试卷部分到大题正文。"""
    raw = bytes(data or b"")
    if len(raw) < 1024 or not raw.startswith(b"%PDF"):
        return {}
    try:
        pages = page_pdf.pdf_page_lines(raw)
    except Exception:  # noqa: BLE001 - 文本层读不到就退回原 Markdown
        return {}
    if not pages:
        return {}
    blocks: dict[int, dict[str, Any]] = {}
    current_no: int | None = None
    current_lines: list[str] = []
    current_page = 0
    current_kind = ""

    def flush() -> None:
        nonlocal current_no, current_lines
        if current_no is None:
            return
        text = "\n".join(line for line in current_lines if line).strip()
        if text:
            blocks[current_no] = {"text": text, "page_no": current_page,
                                  "kind": current_kind}
        current_no = None
        current_lines = []

    for page_index, page in enumerate(pages, start=1):
        lines = _group_page_lines(page.get("lines") or [])
        for line in lines:
            if _is_skip_line(line):
                continue
            stripped = line.strip()
            if len(stripped) <= 80 and _ANSWER_TITLE_RE.search(stripped) \
                    and not _HEAD_RE.match(stripped):
                flush()
                return blocks
            if _SECTION_LINE_RE.match(stripped):
                kind = _kind_of(stripped)
                if kind:
                    flush()
                    current_kind = kind
                    continue
            head = _HEAD_RE.match(line)
            if head and (current_no is not None or current_kind
                         or blocks):
                number = int(head.group(1))
                if 1 <= number <= 99:
                    flush()
                    if number in blocks:
                        current_no = None
                        current_lines = []
                        continue
                    current_no = number
                    current_page = page_index
                    current_lines = [stripped]
                    continue
            if current_no is not None:
                current_lines.append(stripped)
            # 尚未进入大题、也没有题号的卷头/说明区直接跳过。
    flush()
    return blocks


def _option_block_text(text: str) -> str:
    """从 PDF 题块里截出选项部分（第一个 A. 起到块尾）；没有选项返回空串。"""
    body = str(text or "")
    match = _OPTION_START_RE.search(body)
    if not match:
        return ""
    return body[match.start():].strip()


def _has_options(text: str) -> bool:
    labels = {match.group(1) for match in _OPTION_START_RE.finditer(str(text or ""))}
    return len(labels) >= 2


def augment_markdown_from_pdf(markdown: str, parsed: list[tuple[int, str, str]],
                              expected_numbers: list[int],
                              pdf_blocks: dict[int, dict[str, Any]]
                              ) -> tuple[str, list[dict[str, Any]]]:
    """把 PDF 文本层补回整卷 Markdown（补缺题/补选项），返回 (新 Markdown, 补回明细)。

    只改试卷版对应位置，答案区与其它题原文一字不动；补回内容仍交给 AI 提取，
    本函数不产出题目结构。
    """
    if not pdf_blocks or not markdown:
        return markdown, []
    from .ai_backfill_chunk import split_paper_answer

    lines = str(markdown).replace("\r\n", "\n").split("\n")
    paper, answer = split_paper_answer("\n".join(lines))
    if not paper:
        return markdown, []
    paper_lines = list(paper)
    block_by_no = {int(number): (str(text or ""), str(kind or ""))
                   for number, text, kind in parsed}
    expected = {int(number) for number in expected_numbers if 0 < int(number) <= 99}
    expected.update(block_by_no)
    if not expected:
        return markdown, []
    top = max(expected)
    recovered: list[dict[str, Any]] = []
    # 先处理缺题（按题号从小到大插入，保持位置按题号递增）。
    missing = [number for number in sorted(pdf_blocks)
               if number <= top and number not in block_by_no
               and 1 <= number <= 99]
    for number in missing:
        info = pdf_blocks[number]
        text = str(info.get("text") or "").strip()
        if not text:
            continue
        insert_at = len(paper_lines)
        insert_kind = str(info.get("kind") or "")
        # 找下一个题号行（或下一大节标题），插在它前面。
        for index, line in enumerate(paper_lines):
            head = _HEAD_RE.match(line)
            if head and int(head.group(1)) > number:
                insert_at = index
                break
            bare = re.sub(r"^\s*#{1,6}\s*", "", line).strip()
            if _SECTION_LINE_RE.match(bare) and _kind_of(bare) \
                    and _kind_of(bare) != insert_kind and insert_kind:
                tail_heads = [int(m.group(1)) for m in
                              (_HEAD_RE.match(item) for item in paper_lines[index:])
                              if m]
                if tail_heads and min(tail_heads) > number:
                    insert_at = index
                    break
        while insert_at > 0 and not paper_lines[insert_at - 1].strip():
            insert_at -= 1
        paper_lines[insert_at:insert_at] = ["", text, ""]
        block_by_no[number] = (text, insert_kind)
        recovered.append({"question_no": number, "action": "insert",
                          "page_no": info.get("page_no")})
    # 再处理已有题块但选项缺失（如 B-105 Q2）：只补选项行，不覆盖原题干。
    choice_kinds = ("single_choice", "multiple_choice")
    for number in sorted(block_by_no):
        if number in {item["question_no"] for item in recovered}:
            continue
        local_text, local_kind = block_by_no[number]
        if local_kind and local_kind not in choice_kinds:
            continue
        if _has_options(local_text):
            continue
        info = pdf_blocks.get(number)
        if not info:
            continue
        if str(info.get("kind") or "") not in choice_kinds and not local_kind:
            continue
        options_text = _option_block_text(str(info.get("text") or ""))
        if not options_text:
            continue
        # 在该题块最后一行之后插入选项行，保持题干原文不动。
        start = None
        for index, line in enumerate(paper_lines):
            head = _HEAD_RE.match(line)
            if head and int(head.group(1)) == number:
                start = index
                break
        if start is None:
            continue
        end = start + 1
        while end < len(paper_lines):
            head = _HEAD_RE.match(paper_lines[end])
            if head and int(head.group(1)) != number:
                break
            bare = re.sub(r"^\s*#{1,6}\s*", "", paper_lines[end]).strip()
            if _SECTION_LINE_RE.match(bare) and _kind_of(bare):
                break
            end += 1
        while end > start + 1 and not paper_lines[end - 1].strip():
            end -= 1
        paper_lines[end:end] = ["", options_text, ""]
        recovered.append({"question_no": number, "action": "options",
                          "page_no": info.get("page_no")})
    if not recovered:
        return markdown, []
    new_md = "\n".join(paper_lines + answer)
    return new_md, recovered


__all__ = [
    "augment_markdown_from_pdf",
    "question_blocks_from_pdf",
]
