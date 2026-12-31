'结构化题目 → exam-zh 源码（方案 A 的底座侧套壳）。'
from __future__ import annotations
import re
from typing import Any
from jzo_plugin_sdk.content import question_text
from jzo_plugin_sdk.content.question_parser import normalize_latex
OPTION_KEYS = "ABCDEFGH"
_CHOICES_ENV = re.compile(r"\\begin\{choices\}[\s\S]*?\\end\{choices\}")
def _normal(value: Any) -> str:
    """正文一律按契约归一：``\\(`` / ``\\[`` 必须落成 ``$`` / ``$$``。"""
    return normalize_latex(str(value or "")).strip()
def ensure_choice_bracket(stem: str, multi: bool) -> str:
    """选择题作答位：规则单源在 ``question_text.clean_answer_slot``（军令 #52）。"""
    kind = "multiple_choice" if multi else "single_choice"
    return question_text.clean_answer_slot(str(stem or "").rstrip(), kind)["text"]
def answer_text(question: dict[str, Any]) -> str:
    answer = question.get("answer")
    if isinstance(answer, dict):
        keys = answer.get("choice_keys")
        if isinstance(keys, list) and keys:
            return "".join(str(item) for item in keys)
        for name in ("final", "content"):
            value = str(answer.get(name) or "").strip()
            if value:
                return value
        return ""
    return str(answer or "").strip()
def answer_block(question: dict[str, Any]) -> str:
    text = _normal(answer_text(question))
    if not text:
        return ""
    kind = str(question.get("type") or "")
    answer = question.get("answer")
    choice = kind in ("single_choice", "multiple_choice") or (
        isinstance(answer, dict)
        and (answer.get("kind") == "choice" or bool(answer.get("choice_keys"))))
    if choice:
        letters = text.replace("$", "").strip().upper()
        if re.fullmatch(r"[A-H]+", letters):
            return "$" + letters + "$"
    return text
def analysis_block(question: dict[str, Any]) -> str:
    return _normal(question.get("solution"))
def normalize_env_spacing(text: Any) -> str:
    """环境之间不留空行；同一环境没有内容时 begin/end 之间留一个空行。"""
    out = str(text or "")
    out = re.sub(r"(\\end\{[A-Za-z]+\})[ \t\r\n]*(?=\\begin\{)", r"\1\n", out)
    out = re.sub(r"(\\begin\{([A-Za-z]+)\})[ \t\r\n]*(?=\\end\{\2\})", r"\1\n\n", out)
    return out
def build_exam_source(question: dict[str, Any]) -> str:
    item = question or {}
    kind = str(item.get("type") or "solution")
    stem = _normal(_CHOICES_ENV.sub("", str(item.get("stem") or "")))
    out = ""
    if kind in ("single_choice", "multiple_choice"):
        options = [option for option in (item.get("options") or [])
                   if str(option.get("content") or "").strip() or option.get("image_ids")]
        lines = ["  \\item " + _normal(option.get("content")) for option in options]
        out += ("\\begin{question}\n" + ensure_choice_bracket(stem, kind == "multiple_choice")
                + "\n\\begin{choices}\n" + "\n".join(lines) + "\n\\end{choices}\n"
                + "\\end{question}\n")
    elif kind == "fill_blank":
        out += "\\begin{question}\n" + stem + "\n\\end{question}\n"
    else:
        out += "\\begin{problem}\n" + stem + "\n\\end{problem}\n"
    entries: list[tuple[str, str]] = []
    raw = item.get("solutions")
    if isinstance(raw, list):
        pairs: list[tuple[bool, str, str]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            content = _normal(entry.get("content"))
            if not content:
                continue
            pairs.append((
                entry.get("is_primary") is True,
                str(entry.get("title") or "").strip(),
                content,
            ))
        if pairs:
            primary = next(
                (index for index, pair in enumerate(pairs) if pair[0]), 0)
            if primary > 0:
                pairs.insert(0, pairs.pop(primary))
            entries = [(title, content) for _flag, title, content in pairs]
    if not entries:
        entries = [("", analysis_block(item))]
    blocks = []
    for title, content in entries:
        head = "\\begin{analysis}\n"
        if title:
            head += "% jzo-solution-title: " + title + "\n"
        blocks.append(head + content + "\n\\end{analysis}\n")
    return normalize_env_spacing(
        out + "\\begin{answer}\n" + answer_block(item) + "\n\\end{answer}\n"
        + "\n".join(blocks))
