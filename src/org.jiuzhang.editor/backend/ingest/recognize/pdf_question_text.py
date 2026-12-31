'PDF 文本层兜底：MinerU 整卷 Markdown 漏题/漏选项时，用原卷 PDF 文本层补齐源文。'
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
_NUMBERED_ANSWER_HEAD_RE = re.compile(r"^\s*【\s*\d{1,3}\s*题\s*答案\s*】")
_ANSWER_BODY_RE = re.compile(r"^\s*【\s*答案\s*】")
def answer_section_from_pdf(data: bytes) -> str:
    """PDF 文本层 → 答案区原文（从首个「【N 题答案】/【答案】」起逐行拼接）。

    学科网原卷的答案页常以「【1 题答案】」「【答案】B」排版；MinerU 整卷识别
    可能把答案页丢掉或截断。这里保留原始行（含公式碎片），交给答案解析器按
    题号归位，仅作整卷 Markdown 答案区缺失时的兜底。
    """
    raw = bytes(data or b"")
    if len(raw) < 1024 or not raw.startswith(b"%PDF"):
        return ""
    try:
        pages = page_pdf.pdf_page_lines(raw)
    except Exception:  # noqa: BLE001 - 文本层读不到就退回原 Markdown
        return ""
    collected: list[str] = []
    started = False
    for page in pages or []:
        lines = _group_page_lines(page.get("lines") or [])
        for line in lines:
            if _is_skip_line(line):
                continue
            stripped = line.strip()
            if not started:
                if (_NUMBERED_ANSWER_HEAD_RE.match(stripped)
                        or _ANSWER_BODY_RE.match(stripped)):
                    started = True
                else:
                    continue
            collected.append(stripped)
    return "\n".join(collected).strip()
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
    '把 PDF 文本层补回整卷 Markdown（补缺题/补选项），返回 (新 Markdown, 补回明细)。'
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
    # 云端 Markdown 题号粘连（如「…应选用哪个?18．…」）会让解析在 17 题就早早收尾；
    # PDF 文本层里紧接其后的 18、19 题是连续存在的，把补齐上界顺着连续题号续上。
    while top + 1 in pdf_blocks and top + 1 not in block_by_no:
        top += 1
    recovered: list[dict[str, Any]] = []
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
    "answer_section_from_pdf",
    "augment_markdown_from_pdf",
    "question_blocks_from_pdf",
]
