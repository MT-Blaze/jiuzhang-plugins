'MinerU 结果包版面块校验：逐页判「能不能采信」。'
from __future__ import annotations
import math
import re
from typing import Any
from ..intake.question_head import HEAD_RE
MAX_PAGE_BLOCKS = 400
MAX_PAGE_TEXT_CHARS = 30_000
MAX_BLOCK_TEXT_CHARS = 12_000
MAX_PAGE_GRAPHICS = 60
MAX_LAYOUT_PAGES = 2_000
MAX_PAGE_TEXT_RETURN = 4_000
ASSET_LIKE = re.compile(
    r"!\[[^\n]{0,200}\]\(|\\includegraphics\b|<\s*(?:img|script|iframe|svg|object|embed)\b",
    re.I)
KNOWN_TYPES = frozenset({
    "text", "title", "equation", "interline_equation", "equation_inline",
    "inline_equation", "image", "table", "code", "list", "algorithm",
    "page_number", "header", "footer", "page_header", "page_footer",
    "aside_text", "ref_text", "footnote", "caption", "table_caption",
    "image_caption", "table_footnote", "image_footnote", "list_item",
})
TEXT_TYPES = frozenset({"text", "title", "equation", "interline_equation",
                        "equation_inline", "inline_equation", "code", "list",
                        "algorithm", "list_item"})
GRAPHIC_TYPES = frozenset({"image", "table"})
FURNITURE_TYPES = frozenset({"page_number", "header", "footer", "page_header",
                             "page_footer"})
_PAGE_KEYS = ("page_idx", "page_index", "page_no", "page")
def _page_index(item: dict[str, Any]) -> int | None:
    for key in ("page_idx", "page_index"):
        value = item.get(key)
        if isinstance(value, bool):
            continue
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            continue
    for key in ("page_no", "page"):
        value = item.get(key)
        if isinstance(value, bool):
            continue
        try:
            return max(0, int(value) - 1)
        except (TypeError, ValueError):
            continue
    return None
def valid_bbox(value: Any) -> list[float] | None:
    """校验并归一化 bbox；非法返回 None。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    if any(not math.isfinite(item) for item in numbers):
        return None
    if any(item < 0 for item in numbers) or max(numbers) > 1000.0:
        return None
    if max(numbers) > 1.0:
        numbers = [item / 1000.0 for item in numbers]
    x0, y0, x1, y1 = numbers
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if x1 > 1.0 or y1 > 1.0 or x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]
def _text_of_block(item: dict[str, Any]) -> str:
    for key in ("text", "content", "code_body"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
    lines = item.get("lines")
    if isinstance(lines, list):
        chunks: list[str] = []
        for line in lines:
            if not isinstance(line, dict):
                continue
            spans = line.get("spans")
            if isinstance(spans, list):
                for span in spans:
                    if not isinstance(span, dict):
                        continue
                    value = span.get("content") or span.get("text")
                    if isinstance(value, str) and value:
                        chunks.append(value)
            else:
                value = line.get("text") or line.get("content")
                if isinstance(value, str) and value:
                    chunks.append(value)
        if chunks:
            return "\n".join(chunks)
    for key in ("html", "table_body"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""
def _blocks_of_page(page: Any, inherited_page: int | None) -> list[dict[str, Any]]:
    """一页（middle.json 的 page 对象或裸块）→ 块清单。"""
    if isinstance(page, list):
        return [item for item in page if isinstance(item, dict)]
    if not isinstance(page, dict):
        return []
    for key in ("layout_dets", "blocks", "para_blocks", "items", "lines"):
        value = page.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return [page]
def collect_pages(data: Any) -> dict[int, list[dict[str, Any]]]:
    """content_list / middle.json 两种形状 → {0 基页: [块]}。"""
    pages: dict[int, list[dict[str, Any]]] = {}
    if isinstance(data, list):
        last: int | None = None
        for item in data:
            if not isinstance(item, dict):
                continue
            index = _page_index(item)
            if index is None:
                index = last if last is not None else 0
            last = index
            pages.setdefault(index, []).append(item)
        return pages
    if isinstance(data, dict):
        info = data.get("pdf_info")
        if isinstance(info, list):
            for position, page in enumerate(info):
                index = _page_index(page) if isinstance(page, dict) else None
                if index is None:
                    index = position
                blocks = _blocks_of_page(page, index)
                if blocks:
                    pages.setdefault(index, []).extend(blocks)
            return pages
        raw_pages = data.get("pages")
        if isinstance(raw_pages, list) and raw_pages:
            for position, page in enumerate(raw_pages):
                index = _page_index(page) if isinstance(page, dict) else None
                if index is None:
                    index = position
                blocks = _blocks_of_page(page, index)
                if blocks:
                    pages.setdefault(index, []).extend(blocks)
            return pages
        stack: list[tuple[Any, int | None]] = [(data, None)]
        while stack and sum(len(v) for v in pages.values()) < 12_000:
            node, inherited = stack.pop()
            if isinstance(node, dict):
                index = _page_index(node)
                if index is None:
                    index = inherited
                if node.get("type") and index is not None:
                    pages.setdefault(index, []).append(node)
                for value in node.values():
                    if isinstance(value, (dict, list)):
                        stack.append((value, index))
            elif isinstance(node, list):
                for value in node:
                    if isinstance(value, (dict, list)):
                        stack.append((value, inherited))
    return pages
def _inspect_page(index: int, blocks: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[str] = []
    texts: list[str] = []
    graphics = 0
    if len(blocks) > MAX_PAGE_BLOCKS:
        issues.append("too_many_blocks")
    for block in blocks:
        kind = str(block.get("type") or block.get("sub_type") or "").strip().lower()
        if not kind:
            issues.append("unknown_type")
            continue
        if kind not in KNOWN_TYPES:
            issues.append("unknown_type")
            continue
        if kind in GRAPHIC_TYPES:
            graphics += 1
            if graphics > MAX_PAGE_GRAPHICS:
                issues.append("too_many_graphics")
        if "bbox" in block and block.get("bbox") is not None:
            if valid_bbox(block.get("bbox")) is None:
                issues.append("invalid_bbox")
        text = _text_of_block(block)
        if kind in TEXT_TYPES and not text.strip():
            issues.append("empty_text")
        if text:
            if len(text) > MAX_BLOCK_TEXT_CHARS:
                issues.append("block_oversize")
            if ASSET_LIKE.search(text):
                issues.append("asset_marker")
            texts.append(text)
        elif kind in GRAPHIC_TYPES:
            path = block.get("img_path") or block.get("image_path") or block.get("path")
            if not (isinstance(path, str) and path.strip()):
                issues.append("empty_text")
    joined = "\n".join(texts)
    if len(joined) > MAX_PAGE_TEXT_CHARS:
        issues.append("page_oversize")
    ordered = list(dict.fromkeys(issues))
    return {
        "page_idx": int(index),
        "page": int(index) + 1,
        "ok": not ordered,
        "issues": ordered,
        "blocks": len(blocks),
        "text_chars": len(joined),
        "text": joined[:MAX_PAGE_TEXT_RETURN],
    }
def inspect_layout(data: Any) -> dict[str, Any]:
    """布局 JSON → 逐页校验结果；无可用页面时 ``available=False``，不误判。"""
    pages = collect_pages(data)
    if not pages:
        return {"available": False, "pages": [], "rejected": [], "warnings": []}
    rows = [_inspect_page(index, blocks)
            for index, blocks in sorted(pages.items())[:MAX_LAYOUT_PAGES]]
    rejected = [{"page": row["page"], "page_idx": row["page_idx"],
                 "issues": list(row["issues"])}
                for row in rows if not row["ok"]]
    return {"available": True, "pages": rows, "rejected": rejected, "warnings": []}
def empty_checks() -> dict[str, Any]:
    return {"available": False, "pages": [], "rejected": [], "warnings": []}
def merge_checks(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """分块结果合并：把每块校验结果按页码偏移拼成一份整卷页账。"""
    rows: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    warnings: list[str] = []
    available = False
    for part in parts:
        if not isinstance(part, dict):
            continue
        available = available or bool(part.get("available"))
        offset = int(part.get("page_offset") or 0)
        for row in part.get("pages") or []:
            if not isinstance(row, dict):
                continue
            page_idx = int(row.get("page_idx") or 0) + offset
            updated = dict(row)
            updated["page_idx"] = page_idx
            updated["page"] = page_idx + 1
            rows.append(updated)
        for item in part.get("rejected") or []:
            if not isinstance(item, dict):
                continue
            page_idx = int(item.get("page_idx") or 0) + offset
            rejected.append({"page": page_idx + 1, "page_idx": page_idx,
                             "issues": list(item.get("issues") or [])})
        warnings.extend(str(text) for text in part.get("warnings") or [] if str(text))
    rows.sort(key=lambda row: row.get("page_idx", 0))
    rejected.sort(key=lambda row: row.get("page_idx", 0))
    return {"available": available, "pages": rows, "rejected": rejected,
            "warnings": warnings}
def head_numbers(text: Any) -> list[int]:
    """页文本里的题号（行首题头）；只认真正行首，不猜正文数字。"""
    found: list[int] = []
    for line in str(text or "").splitlines():
        match = HEAD_RE.match(line)
        if match is None:
            continue
        raw = match.group(1) or match.group(2)
        try:
            number = int(raw)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in found:
            found.append(number)
    return found


def content_blocks_and_texts(data: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """layout JSON → (带 seq 的原始块清单, 逐页文本)；供整卷解析与坐标仲裁用。

    保持 ``content_list.json`` 的原始顺序；``middle.json`` 按页展开成同构块。
    """
    pages = collect_pages(data)
    blocks: list[dict[str, Any]] = []
    texts: list[str] = []
    if isinstance(data, list):
        max_page = -1
        for seq, item in enumerate(data):
            if not isinstance(item, dict):
                continue
            index = _page_index(item)
            if index is None:
                index = 0
            max_page = max(max_page, index)
            blocks.append(dict(item, seq=seq, page_idx=index))
            if len(texts) <= index:
                texts.extend([""] * (index + 1 - len(texts)))
            chunk = str(item.get("text") or item.get("table_body") or "").strip()
            if chunk:
                texts[index] = (texts[index] + "\n" + chunk).strip() if texts[index] else chunk
        return blocks, texts
    if not pages:
        return [], []
    max_page = max(pages)
    texts = [""] * (max_page + 1)
    seq = 0
    for index in sorted(pages):
        chunks: list[str] = []
        for item in pages[index]:
            if not isinstance(item, dict):
                continue
            blocks.append(dict(item, seq=seq, page_idx=index))
            seq += 1
            text = _text_of_block(item).strip()
            if text:
                chunks.append(text)
        texts[index] = "\n".join(chunks)
    return blocks, texts
