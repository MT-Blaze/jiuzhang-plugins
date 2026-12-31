"""分块 MinerU 结果按原页序拼回整卷（从 ``mineru_whole`` 拆出）。"""
from __future__ import annotations
import re
from typing import Any
from . import mineru_blocks, mineru_verify
def part_files(decision: dict[str, Any],
               chunks: list[dict[str, Any]]) -> list[tuple[str, bytes]]:
    """拆出的子 PDF → 送云文件清单：名字带原卷主语、块序号与页码段。"""
    stem = str(decision.get("name") or "原卷.pdf").rsplit(".", 1)[0] or "原卷"
    files: list[tuple[str, bytes]] = []
    for index, chunk in enumerate(chunks, start=1):
        name = "%s_part%02d_p%d-%d.pdf" % (
            stem[:60], index, int(chunk.get("page_start") or 0),
            int(chunk.get("page_end") or 0))
        files.append((name, bytes(chunk.get("data") or b"")))
    return files
def namespace_part(part_no: int, markdown: str, images: Any, layout: Any,
                   page_offset: int) -> tuple[str, dict[str, bytes], list[dict[str, Any]]]:
    """一块结果改成全局命名：图片加块前缀防重名，版面页码平移回原卷页序。"""
    blobs = images if isinstance(images, dict) else {}
    mapping: dict[str, str] = {}
    renamed: dict[str, bytes] = {}
    for old_path, blob in blobs.items():
        basename = str(old_path or "").replace("\\", "/").rsplit("/", 1)[-1]
        if not basename or not isinstance(blob, (bytes, bytearray)):
            continue
        new_path = "images/c%d_%s" % (part_no, basename)
        renamed[new_path] = bytes(blob)
        mapping[basename] = new_path
    text = str(markdown or "")
    if mapping:
        names = sorted(mapping, key=len, reverse=True)
        pattern = re.compile(r"(?:images/)?(" + "|".join(re.escape(n) for n in names) + r")")
        text = pattern.sub(lambda match: mapping.get(match.group(1), match.group(0)), text)
    merged_layout: list[dict[str, Any]] = []
    for record in layout if isinstance(layout, list) else []:
        if not isinstance(record, dict):
            continue
        path = str(record.get("path") or record.get("img_path") or "").replace("\\", "/")
        basename = path.rsplit("/", 1)[-1]
        new_path = mapping.get(basename, "images/c%d_%s" % (part_no, basename) if basename else path)
        page_idx = record.get("page_idx")
        try:
            shifted = int(page_idx) + int(page_offset) if page_idx is not None else None
        except (TypeError, ValueError):
            shifted = page_idx
        updated = dict(record)
        updated["path"] = new_path
        updated["page_idx"] = shifted
        merged_layout.append(updated)
    return text, renamed, merged_layout
def stitch_outcomes(chunks: list[dict[str, Any]],
                    outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    """分块 MinerU 结果按原页序拼成一份整卷结果；任一块失败/原件不符整份显性失败。"""
    total = len(chunks)
    if len(outcomes) != total:
        return {"ok": False, "detail": "分块结果数量不符：发出 %d 块，收回 %d 块"
                % (total, len(outcomes))}
    parts: list[str] = []
    images: dict[str, bytes] = {}
    layout: list[dict[str, Any]] = []
    content_blocks: list[dict[str, Any]] = []
    page_texts: list[str] = []
    validations: list[dict[str, Any]] = []
    checks_parts: list[dict[str, Any]] = []
    for index, (chunk, outcome) in enumerate(zip(chunks, outcomes), start=1):
        data = outcome if isinstance(outcome, dict) else {}
        first = int(chunk.get("page_start") or 0)
        last = int(chunk.get("page_end") or 0)
        if not data.get("ok"):
            detail = str(data.get("detail") or "接口没返回成功").strip()
            return {"ok": False,
                    "detail": "分块识别失败（第 %d/%d 块，第 %d–%d 页）：%s"
                              % (index, total, first, last, detail)}
        markdown = str(data.get("markdown") or "")
        if not markdown.strip():
            return {"ok": False,
                    "detail": "分块识别失败（第 %d/%d 块，第 %d–%d 页）：结果包里没有 Markdown"
                              % (index, total, first, last)}
        validation = mineru_verify.validate_outcome_origin(
            data, bytes(chunk.get("data") or b""))
        validation["chunk"] = index
        validations.append(validation)
        if not validation.get("ok"):
            return {
                "ok": False,
                "detail": "分块原件绑定校验未通过（第 %d/%d 块，第 %d–%d 页）：%s"
                          % (index, total, first, last,
                             validation.get("reason") or "结果包与原卷不一致"),
                "bundle_validation": {"ok": False, "mode": "chunked",
                                      "chunks": validations},
            }
        checks = data.get("page_checks")
        if isinstance(checks, dict) and (checks.get("available")
                                         or checks.get("rejected")
                                         or checks.get("pages")):
            copied = dict(checks)
            copied["page_offset"] = max(0, first - 1)
            checks_parts.append(copied)
        text, part_images, part_layout = namespace_part(
            index, markdown, data.get("images"), data.get("layout"), max(0, first - 1))
        parts.append(text.strip())
        images.update(part_images)
        layout.extend(part_layout)
        offset = max(0, first - 1)
        rename = {}
        for old_path in (data.get("images") or {}):
            base = str(old_path or "").replace("\\", "/").rsplit("/", 1)[-1]
            if base:
                rename[base] = "images/c%d_%s" % (index, base)
        for block in data.get("content_blocks") or []:
            if not isinstance(block, dict):
                continue
            patched = dict(block)
            try:
                patched["page_idx"] = int(block.get("page_idx") or 0) + offset
            except (TypeError, ValueError):
                pass
            raw_path = str(block.get("img_path") or block.get("image_path") or "")
            base = raw_path.replace("\\", "/").rsplit("/", 1)[-1]
            if base and base in rename:
                if "img_path" in patched:
                    patched["img_path"] = rename[base]
                if "image_path" in patched:
                    patched["image_path"] = rename[base]
            content_blocks.append(patched)
        part_texts = [str(item or "") for item in (data.get("page_texts") or [])]
        if part_texts:
            while len(page_texts) < offset:
                page_texts.append("")
            for position, value in enumerate(part_texts):
                at = offset + position
                if at < len(page_texts):
                    page_texts[at] = (page_texts[at] + "\n" + value).strip() \
                        if value and page_texts[at] else (page_texts[at] or value)
                else:
                    page_texts.append(value)
    result: dict[str, Any] = {
        "ok": True, "markdown": "\n\n".join(parts), "images": images,
        "layout": layout, "chunks": total,
        "content_blocks": content_blocks, "page_texts": page_texts,
        "detail": "MinerU 已识别（分 %d 块拼接）" % total,
        "bundle_validation": {"ok": True, "mode": "chunked", "chunks": validations},
    }
    if checks_parts:
        result["page_checks"] = mineru_blocks.merge_checks(checks_parts)
    return result
__all__ = ["namespace_part", "part_files", "stitch_outcomes"]
