"""题目契约 3.x → exam-zh LaTeX 正文。

改编自 JudgePeach/math-question-bank 的 paper_helper.py 清洗与选项/图片处理思路
（AGPL-3.0-only，已修改）：保留 Markdown+LaTeX 混排、图片/TikZ 收集、选择括号与
填空作答位；按本项目 Question 3.2 契约（options/answer/solution/solutions/images）
重写，支持一题多解（主解在前、带标题）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+[^)]*)?\)")
MATH_SPLIT_RE = re.compile(
    r"(\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$[^$\n]*?\$)"
)
TIKZ_BEGIN = r"\begin{tikzpicture}"
CHOICE_TYPES = ("single_choice", "multiple_choice")
WRITTEN_TYPES = ("solution", "proof")
EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")


class FigureCollector:
    """收集被正文引用的配图：按 basename 去重，供 zip 与编译临时目录复制。"""

    def __init__(self, uploads_dir: Path) -> None:
        self.uploads_dir = Path(uploads_dir)
        self.files: dict[str, Path] = {}

    def add(self, path: Path) -> str:
        name = path.name
        if name not in self.files:
            self.files[name] = path
        return name

    def paths(self) -> list[Path]:
        return list(self.files.values())


def _safe_upload_path(uploads_dir: Path, reference: str) -> Path | None:
    raw = str(reference or "").strip()
    if not raw:
        return None
    if raw.startswith("asset://"):
        stem = raw[len("asset://"):].strip()
        if not stem or "/" in stem or "\\" in stem or ".." in stem:
            return None
        for suffix in EXTENSIONS:
            candidate = uploads_dir / (stem + suffix)
            if candidate.is_file():
                return candidate
        return None
    raw = raw.split("?", 1)[0].split("#", 1)[0]
    if raw.startswith("/static/uploads/"):
        raw = raw[len("/static/uploads/"):]
    elif raw.startswith("uploads/"):
        raw = raw[len("uploads/"):]
    name = Path(raw).name
    if not name or name.startswith(".") or ".." in name:
        return None
    candidate = uploads_dir / name
    try:
        candidate.resolve().relative_to(uploads_dir.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _find_image_entry(images: list[dict[str, Any]], reference: str) -> dict[str, Any] | None:
    ref = str(reference or "").strip()
    base = Path(ref.split("?", 1)[0]).name
    for entry in images:
        if not isinstance(entry, dict):
            continue
        uri = str(entry.get("uri") or "")
        if uri == ref or (base and Path(uri.split("?", 1)[0]).name == base):
            return entry
        if ref.startswith("asset://") and entry.get("id") == ref[len("asset://"):]:
            return entry
    if ref.startswith("asset://"):
        image_id = ref[len("asset://"):]
        for entry in images:
            if isinstance(entry, dict) and entry.get("id") == image_id:
                return entry
    return None


def _tikz_latex(code: str) -> str:
    body = str(code or "").strip()
    if not body:
        return ""
    if TIKZ_BEGIN not in body:
        body = "\\begin{tikzpicture}\n" + body + "\n\\end{tikzpicture}"
    return (
        "\\begin{center}\n"
        "\\adjustbox{max width=0.9\\linewidth,max height=6.0cm,keepaspectratio}{"
        + body + "}\n"
        "\\end{center}\n"
    )


def _figure_latex(reference: str, images: list[dict[str, Any]], collector: FigureCollector,
                  *, small: bool = False, inline: bool = False) -> str:
    entry = _find_image_entry(images, reference)
    if entry and str(entry.get("tikz_code") or "").strip():
        rendered = _tikz_latex(str(entry.get("tikz_code")))
    else:
        path = _safe_upload_path(collector.uploads_dir, reference)
        if path is None and entry:
            path = _safe_upload_path(collector.uploads_dir, str(entry.get("uri") or ""))
        if path is None:
            return "\\textit{（配图缺失）}"
        name = collector.add(path)
        width = "4.0cm" if small else "9.0cm"
        height = "3.0cm" if small else "6.0cm"
        image = (
            rf"\includegraphics[max width={width},max height={height},keepaspectratio]{{{name}}}"
        )
        if inline or small:
            rendered = rf"\adjustbox{{max width=\linewidth}}{{{image}}}"
        else:
            rendered = "\n\\begin{center}\n" + image + "\n\\end{center}\n"
    return rendered


def _escape_prose(text: str) -> str:
    """仅转义会破坏 LaTeX 的裸字符；命令与花括号原样保留。"""
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            match = re.match(r"\\[A-Za-z]+", text[index:])
            if match:
                out.append(match.group(0))
                index += len(match.group(0))
                continue
            out.append(text[index:index + 2])
            index += 2
            continue
        if char == "%":
            out.append("\\%")
        elif char == "&":
            out.append("\\&")
        elif char == "#":
            out.append("\\#")
        elif char == "_":
            out.append("\\_")
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _format_prose(segment: str, images: list[dict[str, Any]], collector: FigureCollector,
                  *, inline: bool = False) -> str:
    literal_figures: list[str] = []

    def replace_image(match: re.Match[str]) -> str:
        literal_figures.append(_figure_latex(match.group(2), images, collector, inline=True))
        return f"@@JZOPAPERIMG{len(literal_figures) - 1}@@"

    text = IMAGE_RE.sub(replace_image, segment)
    text = _escape_prose(text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\\textbf{\1}", text)
    text = re.sub(r"__([^_\n]+)__", r"\\textbf{\1}", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\\textit{\1}", text)
    text = re.sub(r"`([^`\n]+)`", r"\\texttt{\1}", text)
    for index, rendered in enumerate(literal_figures):
        text = text.replace(f"@@JZOPAPERIMG{index}@@", rendered)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if inline:
        return re.sub(r"\s+", " ", text).strip()
    return text


def content_to_latex(content: str, images: list[dict[str, Any]] | None,
                     collector: FigureCollector, *, inline: bool = False) -> str:
    """Markdown + LaTeX 混排 → LaTeX：数学段原样保留，文字段做轻量 Markdown 转换。"""
    text = str(content or "")
    if not text.strip():
        return ""
    text = text.replace(r"\(", "$").replace(r"\)", "$")
    image_list = images if isinstance(images, list) else []
    parts: list[str] = []
    for segment in MATH_SPLIT_RE.split(text):
        if not segment:
            continue
        if MATH_SPLIT_RE.fullmatch(segment):
            parts.append(segment)
        else:
            parts.append(_format_prose(segment, image_list, collector, inline=inline))
    return "".join(parts).strip()


def _clean_choice_stem(stem: str) -> str:
    """去掉题干末尾的空括号占位，统一由 ``\\paren`` 接管。"""
    text = re.sub(r"\\paren\*?(?:\s*\[[^\]]*\])?", "", stem)
    text = re.sub(
        r"(?:\s*[（(]\s*(?:\\quad|\\qquad|\\hspace\{[^{}]*\}|[\s\u3000_])*\s*[)）])+\s*$",
        "",
        text,
    )
    return text.rstrip()


def _choice_answer(q: dict[str, Any]) -> str:
    answer = q.get("answer") if isinstance(q.get("answer"), dict) else {}
    keys = answer.get("choice_keys")
    if isinstance(keys, list) and keys:
        return "".join(str(item) for item in keys if str(item).strip())
    final = str(answer.get("final") or "").strip()
    return final


def answer_text(q: dict[str, Any]) -> str:
    answer = q.get("answer") if isinstance(q.get("answer"), dict) else {}
    if q.get("type") in CHOICE_TYPES:
        choice = _choice_answer(q)
        if choice:
            return choice
    for key in ("content", "final"):
        value = str(answer.get(key) or "").strip()
        if value:
            return value
    return ""


def solution_entries(q: dict[str, Any]) -> list[dict[str, Any]]:
    """一题多解：主解在前、其余保持原顺序；无 solutions 时回退单 solution。"""
    raw = q.get("solutions")
    entries: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and str(item.get("content") or "").strip():
                entries.append({
                    "title": str(item.get("title") or "").strip() or None,
                    "content": str(item.get("content") or "").strip(),
                    "is_primary": bool(item.get("is_primary")),
                })
    if entries:
        primary = next((idx for idx, item in enumerate(entries) if item["is_primary"]), 0)
        if primary != 0:
            entries = [entries[primary]] + [
                item for idx, item in enumerate(entries) if idx != primary
            ]
        return entries
    single = str(q.get("solution") or "").strip()
    if single:
        return [{"title": None, "content": single, "is_primary": True}]
    return []


def _split_blank_answers(text: str) -> list[str]:
    parts = re.split(r"[；;]\s*", str(text or "").strip())
    return [part.strip() for part in parts if part.strip()]


def _inject_fill_answers(stem: str, answers: list[str], *, inplace: bool) -> str:
    count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal count
        if not inplace:
            count += 1
            return r"\fillin"
        value = answers[count] if count < len(answers) else ""
        count += 1
        return rf"\fillin[{value}]" if value else r"\fillin"

    pattern = re.compile(r"\\fillin\*?(?:\s*\[[^\]]*\])?")
    text = pattern.sub(replace, stem)
    if count == 0:
        if inplace and answers:
            text = text.rstrip() + " " + " ".join(
                rf"\fillin[{item}]" for item in answers)
        else:
            text = text.rstrip() + r"\ \fillin"
    return text


def _option_content(option: dict[str, Any], images: list[dict[str, Any]],
                    collector: FigureCollector, q_type: str) -> str:
    key = str(option.get("key") or "")
    content = str(option.get("content") or "")
    content = re.sub(r"^\s*[A-H]\s*[.、．)]\s*", "", content)
    rendered = content_to_latex(content, images, collector, inline=True)
    linked: list[str] = []
    for image_id in option.get("image_ids") or []:
        entry = next((item for item in images
                      if isinstance(item, dict) and item.get("id") == image_id), None)
        uri = str((entry or {}).get("uri") or ("asset://" + str(image_id)))
        linked.append(_figure_latex(uri, images, collector, small=True, inline=True))
    extra = [
        _figure_latex(str(entry.get("uri") or ("asset://" + str(entry.get("id") or ""))),
                      images, collector, small=True, inline=True)
        for entry in images
        if isinstance(entry, dict) and entry.get("role") == "option"
        and entry.get("option_key") == key and entry.get("id") not in (option.get("image_ids") or [])
    ]
    figures = [item for item in linked + extra if item]
    if figures:
        rendered = (rendered + " " if rendered else "") + " ".join(figures)
    return rendered


def build_choices(q: dict[str, Any], images: list[dict[str, Any]],
                  collector: FigureCollector) -> str:
    options = q.get("options")
    if not isinstance(options, list) or not options:
        return ""
    lines = [r"\begin{choices}"]
    for option in options:
        if not isinstance(option, dict):
            continue
        body = _option_content(option, images, collector, str(q.get("type") or ""))
        lines.append(r"  \item " + body)
    lines.append(r"\end{choices}")
    return "\n".join(lines)


def stem_with_answer_slot(q: dict[str, Any], images: list[dict[str, Any]],
                          collector: FigureCollector, *, inplace: bool,
                          content_override: str | None = None) -> str:
    """题干（选择/填空注入作答位；解答题原样）。"""
    q_type = str(q.get("type") or "solution")
    raw = content_override if content_override is not None else q.get("stem")
    raw = str(raw or "")
    rendered = content_to_latex(raw, images, collector)
    referenced_ids = set()
    for match in IMAGE_RE.finditer(raw):
        entry = _find_image_entry(images, match.group(2))
        if entry and entry.get("id"):
            referenced_ids.add(str(entry["id"]))
    extra_figures = [
        _figure_latex(str(entry.get("uri") or ("asset://" + str(entry.get("id") or ""))),
                      images, collector)
        for entry in images
        if isinstance(entry, dict) and entry.get("role") == "stem"
        and str(entry.get("id") or "") not in referenced_ids
    ]
    if extra_figures:
        rendered = rendered + "\n" + "\n".join(item for item in extra_figures if item)
    if q_type in CHOICE_TYPES:
        ans = _choice_answer(q) if inplace else ""
        stem = _clean_choice_stem(rendered)
        slot = rf"\paren[{ans}]" if ans else r"\paren"
        rendered = stem + "\n" + slot
    elif q_type == "fill_blank":
        answers = _split_blank_answers(answer_text(q)) if inplace else []
        rendered = _inject_fill_answers(rendered, answers, inplace=inplace)
    return rendered


def solution_body_latex(q: dict[str, Any], images: list[dict[str, Any]],
                        collector: FigureCollector, *, include_titles: bool = True) -> str:
    """答案 + 全部解析（主解在前、带标题）；没有答案也没有解析时返回空串。"""
    entries = solution_entries(q)
    answer = answer_text(q)
    blocks: list[str] = []
    if answer:
        blocks.append(r"\textbf{答案：}" + content_to_latex(answer, images, collector))
    solution_images = [
        entry for entry in images
        if isinstance(entry, dict) and entry.get("role") == "solution"
    ]
    solution_text = "\n".join([str(entry.get("content") or "") for entry in entries])
    for index, entry in enumerate(entries):
        content = content_to_latex(entry["content"], images, collector)
        title = entry.get("title")
        heading = ""
        if include_titles:
            if title:
                heading = r"\textbf{" + content_to_latex(title, [], collector, inline=True) + r"：}"
            elif len(entries) > 1:
                numeral = "一二三四五六七八"[index] if index < 8 else str(index + 1)
                heading = r"\textbf{解法" + numeral + r"：}"
        blocks.append(heading + content)
    extra_images = []
    for entry in solution_images:
        uri = str(entry.get("uri") or "")
        image_id = str(entry.get("id") or "")
        if image_id:
            referenced = ("asset://" + image_id) in solution_text or uri in solution_text
        else:
            referenced = bool(uri) and uri in solution_text
        if not referenced:
            rendered = _figure_latex(uri or ("asset://" + image_id), images, collector)
            if rendered:
                extra_images.append(rendered)
    if extra_images:
        blocks.append("\n".join(extra_images))
    return "\n\n".join(block for block in blocks if block.strip())


def types_with_questions(items: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for item in items:
        q_type = str((item.get("question") or {}).get("type") or "solution")
        if q_type not in seen:
            seen.append(q_type)
    return seen


__all__ = [
    "CHOICE_TYPES",
    "FigureCollector",
    "WRITTEN_TYPES",
    "answer_text",
    "build_choices",
    "content_to_latex",
    "solution_body_latex",
    "solution_entries",
    "stem_with_answer_slot",
]
