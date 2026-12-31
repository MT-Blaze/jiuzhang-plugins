"""题目插图引用的统一扫描口径。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/image_references.py`` 的 ``iter_question_image_references`` /
``iter_note_image_references``。改动范围：
- 只保留纯文本扫描（image_paths 字段 / ``\\includegraphics`` / Markdown 图 /
  ``<img src>`` / ``@mindmap`` image 字段），去掉依赖 Flask-SQLAlchemy 与上传目录的
  ``collect_referenced_assets``；
- 新增 ``reconcile_question_image_paths``：把正文/解析里已引用、但 image_paths 漏登的图
  并回台账（按 basename 去重），供整卷后处理写回前收敛「图在文中却未挂资产」。
"""

from __future__ import annotations

import json
import re
from typing import Any

_UPLOAD_URL_RE = re.compile(r"/static/(?:uploads|test_uploads)/[A-Za-z0-9_./-]+")
_INCLUDEGRAPHICS_RE = re.compile(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_IMG_SRC_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)


def _raw_path_values(raw_image_paths: Any) -> list[str]:
    if not raw_image_paths:
        return []
    if isinstance(raw_image_paths, str):
        try:
            parsed = json.loads(raw_image_paths)
        except (TypeError, json.JSONDecodeError):
            parsed = None
        if isinstance(parsed, list):
            return [str(value) for value in parsed if value]
        return []
    if isinstance(raw_image_paths, (list, tuple)):
        return [str(value) for value in raw_image_paths if value]
    return []


def iter_question_image_references(raw_image_paths=None, *texts: str) -> list[str]:
    """从 ``image_paths`` 字段与若干文本块里收集所有插图引用（原始字符串，未校验）。"""
    references: list[str] = _raw_path_values(raw_image_paths)

    blob = "\n".join(text or "" for text in texts)
    if not blob:
        return references

    references.extend(_UPLOAD_URL_RE.findall(blob))
    references.extend(_IMG_SRC_RE.findall(blob))
    for match in _INCLUDEGRAPHICS_RE.finditer(blob):
        value = match.group(1).strip()
        if value:
            references.append(value)
    for match in _MARKDOWN_IMAGE_RE.finditer(blob):
        raw = match.group(1).strip()
        value = raw.split()[0] if raw else ""
        if value:
            references.append(value)
    return references


def iter_note_image_references(content: str) -> list[str]:
    """知识块正文里的插图引用：``<img src>``、Markdown、``\\includegraphics``、@mindmap。"""
    references: list[str] = []
    text = str(content or "")
    if not text:
        return references
    if text.startswith("@mindmap"):
        try:
            data = json.loads(text[len("@mindmap"):].strip())
        except (TypeError, json.JSONDecodeError):
            data = None

        def walk(node) -> None:
            if isinstance(node, dict):
                image = node.get("image")
                if isinstance(image, str) and image.strip():
                    references.append(image.strip())
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(data)
    references.extend(_IMG_SRC_RE.findall(text))
    for match in _MARKDOWN_IMAGE_RE.finditer(text):
        raw = match.group(1).strip()
        value = raw.split()[0] if raw else ""
        if value:
            references.append(value)
    for match in _INCLUDEGRAPHICS_RE.finditer(text):
        value = match.group(1).strip()
        if value:
            references.append(value)
    return references


def image_reference_key(value: str) -> str:
    """引用归一键：去查询串/锚点后取 basename（统一斜杠）。"""
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.split("?")[0].split("#")[0].replace("\\", "/")
    return text.rsplit("/", 1)[-1]


def reconcile_question_image_paths(
    image_paths: list[str] | None,
    content: str = "",
    answer_markdown: str = "",
) -> tuple[list[str], list[str]]:
    """返回 ``(补齐后的 image_paths, 新增项)``；只并入正文/解析真实引用到的图。"""
    existing = [str(item) for item in (image_paths or []) if str(item or "").strip()]
    seen = {image_reference_key(item) for item in existing if image_reference_key(item)}
    added: list[str] = []
    for reference in iter_question_image_references(None, content, answer_markdown):
        if (not reference or reference.startswith(("http://", "https://", "data:", "asset://"))
                or ("/" not in reference and "." not in reference)):
            continue
        key = image_reference_key(reference)
        if not key or key in seen:
            continue
        seen.add(key)
        added.append(reference)
    return existing + added, added


__all__ = [
    "image_reference_key",
    "iter_note_image_references",
    "iter_question_image_references",
    "reconcile_question_image_paths",
]
