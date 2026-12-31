"""助手题卡格式口径：choices/fillin/配图标记与答案字母识别。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
参照参考项目 ``mathbank/mcp_question_format.py`` 的提示词与检查思路，
改写为九章题目契约（独立 options 数组、L1–L5 难度、q_ 稳定 id）口径；
不复制参考项目的 fillin/duplicates 内部模块。
"""

from __future__ import annotations

import re
import unicodedata

FORMAT_GUIDE = (
    r"单选、多选按原顺序写一个 \begin{choices} ... \end{choices}，每项以 \item 开头，"
    r"不重复写 A、B 等标号；也可改用 options 参数给出 [{key, content}]（key 为 A–H）。"
    r"例如 \begin{choices}\item $0$\item $1$\item $2$\item $5$\end{choices}。"
    r"保留原卷选项数，至少两项，不猜补。填空题每处空格用 \fillin，例如 $x=$\fillin。"
    r"九章 MCP 暂不支持材料配图，不要在题文中写文件路径、外链图片或 [[图1]] 标记。"
)
TEXT_FIELDS = ("content", "answer_markdown", "review")
MARKER = re.compile(r"\[\[图([1-9][0-9]?)\]\]")
_CHOICE_ENV = re.compile(r"\\(?:begin|end)\s*\{\s*choices\*?\s*\}")
_FILLIN = re.compile(r"\\fillin(?![A-Za-z@])\*?")
_ITEM = re.compile(r"\\item(?![A-Za-z@])")

QTYPE_ALIASES = {
    "multi_choice": "multiple_choice",
    "fill_in_blank": "fill_blank",
    "detailed_answer": "solution",
    "short_answer": "fill_blank",
    "choice": "single_choice",
}
DIFFICULTY_ALIASES = {"basic": "L1", "medium": "L2", "hard": "L3", "novel": "L4"}


class FormatError(ValueError):
    """用户可读的题卡格式错误。"""


def normalize_qtype(value: str) -> str:
    text = str(value or "").strip()
    return QTYPE_ALIASES.get(text, text)


def normalize_difficulty(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return DIFFICULTY_ALIASES.get(text, text)


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    pos = index - 1
    while pos >= 0 and text[pos] == "\\":
        backslashes += 1
        pos -= 1
    return backslashes % 2 == 1


def _visible(text: str) -> str:
    """忽略行内代码与链接目标，避免把示例代码当真的选项/填空。"""
    masked = list(text)
    for match in re.finditer(r"`[^`]*`", text):
        for i in range(match.start(), match.end()):
            masked[i] = " "
    for match in re.finditer(r"\]\([^)]*\)", text):
        for i in range(match.start(), match.end()):
            masked[i] = " "
    return "".join(masked)


def _group_end(text: str, start: int) -> int | None:
    depth = 0
    for pos in range(start, len(text)):
        char = text[pos]
        if char == "{" and not _is_escaped(text, pos):
            depth += 1
        elif char == "}" and not _is_escaped(text, pos):
            depth -= 1
            if depth == 0:
                return pos + 1
    return None


def _fillin_issue(text: str) -> str:
    found = False
    for match in _FILLIN.finditer(text):
        if _is_escaped(text, match.start()):
            continue
        found = True
        pos = match.end()
        for _ in range(2):
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if text[pos:pos + 1] != "[":
                break
            end = _group_end(text, pos)
            if end is None:
                return r"请补全 \fillin 的方括号参数。"
            pos = end
    return "" if found else r"请在填空题题干的每个作答位置写 \fillin，例如 $x=$\fillin。"


def _split_items(body: str) -> list[str]:
    starts = [match.start() for match in _ITEM.finditer(body)
              if not _is_escaped(body, match.start())]
    if not starts:
        return []
    items = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(body)
        chunk = body[start:end]
        chunk = _ITEM.sub("", chunk, count=1).strip()
        if chunk.startswith("[") and not chunk.startswith("[]"):
            # 跳过 \item[标签] 的可选参数；真值从其后开始。
            close = _group_end(chunk.replace("[", "{", 1), 0)
            if close is not None:
                chunk = chunk[close:].strip()
        items.append(chunk)
    return items


def parse_choices(content: str) -> tuple[str, list[dict[str, str]]] | None:
    """解析 \\begin{choices}...\\end{choices}；不在时返回 None。"""
    matches = [match for match in _CHOICE_ENV.finditer(content)
               if not _is_escaped(content, match.start())]
    if not matches:
        return None
    if len(matches) != 2 or matches[0].group(0).startswith(r"\end"):
        raise FormatError(r"请把全部选项放入一对 \begin{choices} 和 \end{choices} 中，每项以 \item 开头。")
    body = content[matches[0].end():matches[1].start()]
    raw_items = _split_items(body)
    if not raw_items:
        raise FormatError(r"请在 choices 中用 \item 开始每个选项，去掉手写选项标号。")
    labels = "ABCDEFGH"
    if len(raw_items) > len(labels):
        raise FormatError("选项最多 8 项（A–H）。")
    options = []
    for index, item in enumerate(raw_items, 1):
        if not item.strip(" \n\t\r{}$\u200b"):
            raise FormatError(f"第 {index} 个选项为空，请核对原题并在 \\item 后补全内容。")
        options.append({"key": labels[index - 1], "content": item.strip()})
    if len(options) < 2:
        raise FormatError(r"至少需要两个独立的选项，请核对原题并为每项添加 \item。")
    stem = (content[:matches[0].start()] + content[matches[1].end():]).strip()
    return stem, options


def validate_explicit_options(options: list[dict[str, str]] | None) -> list[dict[str, str]]:
    if not options:
        return []
    if len(options) < 2:
        raise FormatError("选择题至少需要两个选项。")
    seen: set[str] = set()
    cleaned = []
    for index, option in enumerate(options, 1):
        key = str(option.get("key") or "").strip().upper()
        content = str(option.get("content") or "").strip()
        if not re.fullmatch(r"[A-H]", key):
            raise FormatError(f"第 {index} 个选项 key 必须是 A–H。")
        if key in seen:
            raise FormatError(f"选项 {key} 重复，请核对。")
        if not content:
            raise FormatError(f"第 {index} 个选项内容为空，请补全。")
        seen.add(key)
        cleaned.append({"key": key, "content": content})
    return sorted(cleaned, key=lambda item: item["key"])


def answer_letters(answer_markdown: str) -> list[str]:
    """从答案解析中识别选择题正确项字母（显式 choice_keys 缺失时的兜底）。"""
    text = str(answer_markdown or "").strip()
    if not text:
        return []
    patterns = (
        r"(?:【答案】|答案|故选|选)\s*[:：]?\s*\(?([A-H](?:[\s,，、和与]*[A-H])*)\)?",
        r"^\(?([A-H](?:[\s,，、和与]*[A-H])*)\)?(?:\s|$|[。.；;，,])",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        letters = [ch for ch in match.group(1) if "A" <= ch <= "H"]
        unique = list(dict.fromkeys(letters))
        if unique:
            return unique
    return []


def format_issue(row: dict, *, explicit_options: list | None = None) -> str:
    """检查一张题卡的格式问题；返回空串表示通过。"""
    if explicit_options is not None and len(explicit_options) > 0:
        try:
            validate_explicit_options(explicit_options)
        except FormatError as exc:
            return str(exc)
    markers = set()
    for field in TEXT_FIELDS:
        value = str(row.get(field) or "")
        if "[[图" in value:
            visible = _visible(value)
            if "[[图" in MARKER.sub("", value) or MARKER.findall(value) != MARKER.findall(visible):
                return "请在正文中用完整的 [[图1]] 等标记引用配图，避免放在代码或链接里。"
            markers.update(int(n) for n in MARKER.findall(visible))
    if markers:
        return "九章 MCP 暂不支持材料配图，请删除 [[图N]] 标记后再提交。"
    qtype = normalize_qtype(str(row.get("question_type") or ""))
    content = _visible(str(row.get("content") or ""))
    if qtype in ("single_choice", "multiple_choice"):
        if explicit_options:
            return ""
        try:
            parsed = parse_choices(content)
        except FormatError as exc:
            return str(exc)
        if parsed is None:
            return r"请把全部选项放入一对 \begin{choices} 和 \end{choices} 中，每项以 \item 开头。"
        return ""
    if qtype == "fill_blank":
        return _fillin_issue(content)
    return ""


def clean_text(value: object, limit: int) -> str:
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    return text[:limit]


__all__ = [
    "DIFFICULTY_ALIASES",
    "FORMAT_GUIDE",
    "FormatError",
    "QTYPE_ALIASES",
    "TEXT_FIELDS",
    "answer_letters",
    "clean_text",
    "format_issue",
    "normalize_difficulty",
    "normalize_qtype",
    "parse_choices",
    "validate_explicit_options",
]
