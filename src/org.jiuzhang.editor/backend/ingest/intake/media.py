"""OCR 与单文件分拣：图片认字、Word 取文本，PDF 只交原卷大图。"""

from __future__ import annotations

import base64
from typing import Any

from . import docx_formula
from .text import (
    DEFAULT_DIFFICULTY,
    IMAGE_MIME,
    MAX_IMAGE_BYTES,
    build_documents,
    classify,
    decode_text,
    extract_docx_document_full,
    suffix_of,
)

__all__ = ["ocr_image", "_items_from_file", "_page_of", "_placeholder"]

OCR_SYSTEM_PROMPT = (
    "你是试卷转写助手。把图片里的题目**逐字**转成 Markdown + LaTeX 文本："
    "保留题号、题干、选项（A/B/C/D 各占一行）、答案与解析（原图有才抄，没有就留空）；"
    "公式写成 $...$ 或 $$...$$；看不清的地方写 [无法辨认]，"
    "绝不补写图片上没有的内容。原图没有答案或解析就留空，绝不自行解答。"
)


async def ocr_image(data: bytes, mime: str) -> tuple[str, str]:
    """图片 → 文字。返回 (文本, 失败原因)；失败时文本是空串。

    认不出就是认不出：失败时**不编**任何题目文字，由调用方记「待识别」。
    """
    from ...ai.platform import client as ai_client

    client = ai_client.get_client()
    if client.is_mock:
        return "", "本机没有配置可用的 AI Provider（缺密钥），图片认不出来"
    data_url = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
    try:
        result = await client.chat_completion(
            system_prompt=OCR_SYSTEM_PROMPT,
            user_message="请把这张图片里的题目逐字转写出来。",
            temperature=0.1,
            max_tokens=4000,
            images=[data_url],
            task="ocr",
        )
    except Exception as exc:  # noqa: BLE001 — 任何失败都如实报，绝不编题
        return "", f"OCR 调用失败：{exc}"
    return str(result.get("content") or ""), ""


def _placeholder(label: str) -> dict[str, Any]:
    """一条「待识别」的占位题：题干写明要老师补，不含任何编造内容。"""
    return {
        "type": "solution",
        "stem": label,
        "difficulty": DEFAULT_DIFFICULTY,
        "tags": ["待识别"],
    }


def _page_of(doc_pages: list[int], index: int) -> int:
    """第 index 道题落在原卷第几页；没有页号就退到第 1 页。"""
    if 0 <= index < len(doc_pages):
        return int(doc_pages[index]) or 1
    return 1


async def _items_from_file(name: str, data: bytes,
                           formula_entry: dict[str, Any] | None = None,
                           formula_reason: str = "") -> tuple[
        list[dict[str, Any]], list[str], str, str, bool]:
    """一个文件 → (题目文档, 警告, 分拣类别, 抽出来的源文本, 是否原卷大图)。

    最后一个 ``True`` 表示这份 PDF 只当原卷大图：**一道题都不落池**，
    只把每页渲染成页面图并附带文本层抽出的题块坐标，老师在左栏确认切分。
    C 类扫描 Word 在 word/media 页图渲染补齐前不走这条原卷分支，改落一条占位题。
    ``formula_entry/formula_reason`` 是本批一次选定的 Word 公式座与未就绪原因；
    B 类有 ``[公式图:N]`` 时逐张送识别，结果只替换正文占位。
    """
    kind = classify(name)
    warnings: list[str] = []
    if kind == "text":
        text = decode_text(data)
        documents, notes = build_documents(text)
        return documents, warnings + notes, kind, text, False
    if kind == "docx":
        extracted = extract_docx_document_full(data)
        warnings.extend(extracted.warnings)
        if extracted.page_only:
            # 页图渲染还不支持 word/media：先落一条占位题，绝不交空批次。
            label = f"（待识别：{name}，整页扫描件，原卷图暂不支持，请提供 PDF 或图片）"
            return [_placeholder(label)], warnings, kind, "", False
        text = extracted.text
        filled = 0
        if "[公式图:" in text and extracted.graphics:
            text, fill_notes, stats = await docx_formula.fill_formula_images(
                text, extracted.graphics, extracted.media_by_index,
                formula_entry, formula_reason)
            warnings.extend(fill_notes)
            filled = int(stats.get("ok") or 0)
        documents, split_notes = build_documents(text)
        if filled:
            for document in documents:
                extensions = document.setdefault("extensions", {})
                editor = extensions.setdefault(docx_formula.EDITOR_NS, {})
                editor["formula_pending"] = True
        return documents, warnings + split_notes, kind, text, False
    if kind == "pdf":
        # 这里只负责分拣：页图在后台解析完成后渲染；自动切题已关闭，交给左栏手动框选。
        warnings.append(
            f"{name}：已按原卷大图导入。页面图渲染完成后，"
            "可在左栏手动框选切题；自动切题已关闭，不再自动裁图。"
        )
        return [], warnings, kind, "", True
    if kind == "image":
        mime = IMAGE_MIME.get(suffix_of(name), "image/png")
        if len(data) > MAX_IMAGE_BYTES:
            return [], warnings + [f"{name}：图片太大（上限 8 MiB），没认"], kind, "", False
        text, reason = await ocr_image(data, mime)
        if not text.strip():
            warnings.append(f"{name}：{reason or '认不出文字'}，留了一条待识别")
            return [_placeholder(f"（待识别：{name}，图片认不出文字，请老师补录）")], \
                warnings, kind, "", False
        documents, notes = build_documents(text)
        if not documents:
            warnings.append(f"{name}：认出来了，但没拆出题目，留了一条待识别")
            return [_placeholder(f"（待识别：{name}，认出了文字但没拆出题目）")], \
                warnings, kind, text, False
        return documents, warnings + notes, kind, text, False
    return [], warnings, kind, "", False
