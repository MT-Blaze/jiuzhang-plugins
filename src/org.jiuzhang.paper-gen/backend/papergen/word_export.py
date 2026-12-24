"""Word 导出：pandoc 可用时走 markdown → docx（原生公式），缺失时显式降级。

参考 JudgePeach/math-question-bank 的 word_export_helper.py（AGPL-3.0-only，已修改）：
这里不依赖 python-docx/lxml，降级路径用标准库写最小 OOXML，公式转为可读纯文本，
并在响应里带明确提示；pandoc 只作为本机离线格式转换器，不联网。
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from . import latex_content as content
from . import runtime
from .normalize import EXAM_19_STARTS, TYPE_SHORT_LABELS


def find_pandoc() -> str | None:
    override = os.environ.get("JZO_PANDOC", "").strip()
    if override and Path(override).is_file():
        return override
    found = shutil.which("pandoc")
    if found:
        return found
    home = Path.home()
    candidates = [
        home / "bin" / "pandoc.exe",
        home / "bin" / "pandoc" / "bin" / "pandoc.exe",
        home / "AppData" / "Local" / "Pandoc" / "pandoc.exe",
        Path(r"C:\Program Files\Pandoc\pandoc.exe"),
        Path(r"C:\Program Files (x86)\Pandoc\pandoc.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def pandoc_status() -> dict[str, Any]:
    path = find_pandoc()
    if not path:
        return {
            "available": False,
            "path": "",
            "version": "",
            "message": "未检测到 pandoc：Word 导出将降级为纯文本公式；安装后可导出原生公式。",
        }
    try:
        proc = subprocess.run([path, "--version"], capture_output=True, text=True,
                              timeout=10, encoding="utf-8", errors="replace")
        first = (proc.stdout or "").splitlines()[0] if proc.stdout else ""
        return {"available": True, "path": path, "version": first.strip(),
                "message": "pandoc 可用：" + first.strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "path": path, "version": "",
                "message": f"pandoc 启动失败：{exc}"}


def _latex_to_plain(text: str) -> str:
    value = str(text or "")
    value = re.sub(r"\\paren\*?(?:\s*\[([^\]]*)\])?", lambda m: "（" + (m.group(1) or "　") + "）", value)
    value = re.sub(r"\\fillin\*?(?:\s*\[([^\]]*)\])?", lambda m: (m.group(1) or "____"), value)
    value = re.sub(r"\\textbf\{([^{}]*)\}", r"\1", value)
    value = re.sub(r"\\textit\{([^{}]*)\}", r"\1", value)
    value = re.sub(r"\\underline\{([^{}]*)\}", r"\1", value)
    value = re.sub(r"\\text\{([^{}]*)\}", r"\1", value)
    for _ in range(4):
        value = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", value)
        value = re.sub(r"\\sqrt\{([^{}]*)\}", r"√(\1)", value)
    replacements = {
        r"\cdot": "·", r"\times": "×", r"\div": "÷", r"\pm": "±", r"\le": "≤",
        r"\geq": "≥", r"\ge": "≥", r"\neq": "≠", r"\in": "∈", r"\notin": "∉",
        r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\theta": "θ",
        r"\pi": "π", r"\lambda": "λ", r"\mu": "μ", r"\infty": "∞",
        r"\sum": "∑", r"\int": "∫", r"\left": "", r"\right": "",
        r"\quad": " ", r"\qquad": "  ", r"\,": " ", r"\;": " ",
    }
    for source, target in replacements.items():
        value = value.replace(source, target)
    value = value.replace("$", "")
    value = re.sub(r"\\[A-Za-z]+\*?", "", value)
    value = value.replace("{", "").replace("}", "")
    return re.sub(r"[ \t]{2,}", " ", value).strip()


def _markdown_image(alt: str, uri: str) -> str:
    path = content._safe_upload_path(runtime.uploads_dir(), uri)
    if path is not None:
        try:
            return f"![{alt or '配图'}]({path.resolve().as_uri()})"
        except ValueError:
            pass
    return f"![{alt or '配图'}]({uri})"


def _resolve_md_images(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        return _markdown_image(match.group(1), match.group(2))
    return re.sub(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+[^)]*)?\)", replace, text)


def _markdown_question_lines(item: dict[str, Any], number: int, config: dict[str, Any],
                             *, include_answers: bool) -> list[str]:
    question = item["question"]
    q_type = str(question.get("type") or "solution")
    stem = item.get("content_override") or question.get("stem") or ""
    text = str(stem)
    text = re.sub(r"\\paren\*?(?:\s*\[[^\]]*\])?", "（　）", text)
    text = re.sub(r"\\fillin\*?(?:\s*\[[^\]]*\])?", "____", text)
    text = re.sub(r"\\textbf\{([^{}]*)\}", r"**\1**", text)
    text = re.sub(r"\\underline\{([^{}]*)\}", r"<u>\1</u>", text)
    text = _resolve_md_images(text)
    lines = [f"**{number}.** {text.strip()}  "]
    for option in question.get("options") or []:
        if isinstance(option, dict):
            option_text = re.sub(r"\\fillin\*?(?:\s*\[[^\]]*\])?", "____",
                                 str(option.get("content") or ""))
            lines.append(f"{option.get('key', '')}. {_resolve_md_images(option_text)}  ")
    for image in question.get("images") or []:
        if not isinstance(image, dict):
            continue
        uri = str(image.get("uri") or "")
        if uri and uri not in text:
            lines.append(_markdown_image(str(image.get("alt") or "配图"), uri) + "  ")
    if include_answers:
        answer = content.answer_text(question)
        if answer:
            lines.append(f"> **答案：** {answer}  ")
        entries = content.solution_entries(question)
        for index, entry in enumerate(entries):
            title = entry.get("title")
            body_text = _resolve_md_images(str(entry["content"]))
            if title:
                lines.append(f"> **{title}：** {body_text}  ")
            elif len(entries) > 1:
                numeral = "一二三四五六七八"[index] if index < 8 else str(index + 1)
                lines.append(f"> **解法{numeral}：** {body_text}  ")
            else:
                lines.append(f"> **解析：** {body_text}  ")
        for image in question.get("images") or []:
            if isinstance(image, dict) and image.get("role") == "solution":
                lines.append(_markdown_image(str(image.get("alt") or "解析配图"),
                                             str(image.get("uri") or "")) + "  ")
    lines.append("")
    return lines


def _section_lines(payload: dict[str, Any], *, include_answers: bool) -> list[str]:
    config = payload["config"]
    sections = config["components"]["sections"]
    items = payload["questions"]
    paper_type = config["paper_type"]
    grouped: dict[str, list[dict[str, Any]]] = {}
    if sections["enabled"]:
        for item in items:
            q_type = str((item.get("question") or {}).get("type") or "solution")
            if q_type == "proof":
                q_type = "solution"
            grouped.setdefault(q_type, []).append(item)
        order = [q for q in sections["order"] if q in grouped] + [
            q for q in grouped if q not in sections["order"]]
    else:
        order = ["all"]
        grouped["all"] = list(items)
    lines: list[str] = []
    number = 1
    for q_type in order:
        group = grouped.get(q_type, [])
        if q_type != "all" and paper_type == "exam_19" and sections["number_mode"] == "gaokao19" \
                and q_type in EXAM_19_STARTS:
            number = EXAM_19_STARTS[q_type]
        if q_type != "all":
            label = sections["labels"].get(q_type) or TYPE_SHORT_LABELS.get(q_type, q_type)
            lines.append(f"## {label}")
            lines.append("")
        for item in group:
            lines.extend(_markdown_question_lines(item, number, config,
                                                  include_answers=include_answers))
            number += 1
    return lines


def _markdown_document(payload: dict[str, Any], *, include_answers: bool) -> str:
    title = payload["title"] + ("（参考答案与解析）" if include_answers else "")
    lines = [f"# {title}", ""]
    if payload.get("subtitle"):
        lines.extend([f"*{payload['subtitle']}*", ""])
    lines.extend(_section_lines(payload, include_answers=include_answers))
    return "\n".join(lines)


def _docx_from_pandoc(markdown: str, pandoc_path: str) -> bytes | None:
    with tempfile.TemporaryDirectory(prefix="jzo-papergen-word-") as temp_dir:
        target = Path(temp_dir) / "out.docx"
        try:
            proc = subprocess.run(
                [pandoc_path, "-f", "markdown+tex_math_dollars", "-t", "docx",
                 "-o", str(target), "-"],
                input=markdown.encode("utf-8"), capture_output=True, timeout=90,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            return None
        return target.read_bytes()


def _paragraph(text: str, *, bold: bool = False, size: int = 21) -> str:
    escaped = html.escape(str(text or ""), quote=False)
    properties = [f'<w:sz w:val="{size}"/>', f'<w:szCs w:val="{size}"/>']
    if bold:
        properties.append("<w:b/>")
    return (
        "<w:p><w:pPr><w:spacing w:after=\"80\"/></w:pPr><w:r><w:rPr>"
        + "".join(properties) + "</w:rPr><w:t xml:space=\"preserve\">"
        + escaped + "</w:t></w:r></w:p>"
    )


def _fallback_docx(payload: dict[str, Any], *, include_answers: bool) -> bytes:
    """无 pandoc 时用标准库生成最小 docx：公式走可读纯文本，绝不静默丢内容。"""
    config = payload["config"]
    lines: list[tuple[str, bool, int]] = [
        (payload["title"] + ("（参考答案与解析）" if include_answers else ""), True, 36),
    ]
    if payload.get("subtitle"):
        lines.append((payload["subtitle"], False, 24))
    items = payload["questions"]
    for index, item in enumerate(items, start=1):
        question = item["question"]
        q_type = str(question.get("type") or "solution")
        stem = item.get("content_override") or question.get("stem") or ""
        lines.append((f"{index}. " + _latex_to_plain(stem), False, 21))
        for option in question.get("options") or []:
            if isinstance(option, dict):
                lines.append(
                    (f"  {option.get('key', '')}. " + _latex_to_plain(option.get("content") or ""),
                     False, 21))
        if include_answers:
            answer = content.answer_text(question)
            if answer:
                lines.append(("  答案：" + _latex_to_plain(answer), True, 21))
            for entry in content.solution_entries(question):
                title = entry.get("title")
                prefix = f"  {title}：" if title else "  解析："
                lines.append((prefix + _latex_to_plain(entry["content"]), False, 21))
    body = "".join(_paragraph(text, bold=bold, size=size) for text, bold, size in lines)
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + body + (
            '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
            "</w:sectPr></w:body></w:document>"
        )
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    from io import BytesIO

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document_xml)
    return buffer.getvalue()


def build_word_document(payload: dict[str, Any], *, include_answers: bool = False) -> dict[str, Any]:
    pandoc = find_pandoc()
    notice = ""
    if pandoc:
        markdown = _markdown_document(payload, include_answers=include_answers)
        docx = _docx_from_pandoc(markdown, pandoc)
        if docx:
            return {"docx": docx, "notice": "", "engine": "pandoc", "pandoc": pandoc}
        notice = "pandoc 转换失败，已降级为纯文本公式的 Word 文档。"
    else:
        notice = ("未检测到 pandoc：已降级导出为纯文本公式的 Word 文档（内容完整、公式为可读文本）；"
                  "安装 pandoc 后可导出原生 Word 公式。")
    docx = _fallback_docx(payload, include_answers=include_answers)
    return {"docx": docx, "notice": notice, "engine": "fallback", "pandoc": pandoc or ""}


__all__ = ["build_word_document", "find_pandoc", "pandoc_status"]
