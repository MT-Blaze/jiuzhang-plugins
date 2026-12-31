'MinerU 转写四形状的确定性归一（BDP-01）：进 ``parse_question`` 之前把版式修直。'
from __future__ import annotations
import re
from jzo_plugin_sdk.content import question_parser
from .text import _ASK_RE, _HEAD_NUM_RE
__all__ = ["normalize"]
_IMAGE_LINE = re.compile(r"^[ \t]*!\[[^\]]*\]\([^)]*\)[ \t]*$")
_DISPLAY_WRAP = re.compile(r"^\s*\$\$\s*([\s\S]+?)\s*\$\$\s*$")
_SPLIT_NUM = re.compile(r"^(\s*)(\d{1,3})[ \t]+(\d{1,3})([ \t]*[\.．、:：])")
_CHOICE_HEAD = re.compile(r"^\s*(?:[（(]\s*[A-HＡ-Ｈ]\s*[)）]|[A-HＡ-Ｈ]\s*[.．、:：)）])")
_CHOICE_A = re.compile(r"^\s*(?:[（(]\s*[AＡ]\s*[)）]|[AＡ]\s*[.．、:：)）])")
_ESCAPED_UNDERSCORE = re.compile(r"\\_")
_PARA_SPLIT = re.compile(r"\n\s*\n+")
def _strip_image_lines(text: str) -> tuple[str, list[str], bool]:
    """剥掉整行只有 markdown 图片的行，逐条登记警告（不静默丢）。"""
    kept: list[str] = []
    dropped: list[str] = []
    for line in text.split("\n"):
        if _IMAGE_LINE.match(line):
            target = line[line.find("](") + 2:line.rfind(")")]
            dropped.append(target.strip())
        else:
            kept.append(line)
    if not dropped:
        return text, [], False
    warnings = ["题干图片行已剥离（MinerU 转写图，题图以本地切图为准）：%s" % name
                for name in dropped]
    return "\n".join(kept), warnings, True
def _unwrap_display(text: str) -> tuple[str, bool]:
    """整段恰是一个 ``$$…$$`` 块且块内有题号头时 unwrap，并修块首裂题号。"""
    match = _DISPLAY_WRAP.match(text)
    if not match:
        return text, False
    inner = match.group(1)
    split = _SPLIT_NUM.match(inner)
    if split:
        inner = (split.group(1) + split.group(2) + split.group(3)
                 + split.group(4) + inner[split.end():])
    if not _HEAD_NUM_RE.match(inner):
        return text, False
    return inner.strip(), True
def _rejoin_terminal_options(text: str) -> tuple[str, bool]:
    """把跑到文末、被空行劈碎的选项块并回题干，选项各占一行（规范形）。"""
    paragraphs = [part.strip() for part in _PARA_SPLIT.split(text) if part.strip()]
    if len(paragraphs) < 2:
        return text, False
    start = -1
    for index in range(1, len(paragraphs)):
        if not _CHOICE_A.match(paragraphs[index]):
            continue
        if all(_CHOICE_HEAD.match(part) for part in paragraphs[index:]):
            start = index
            break
    if start < 0:
        return text, False
    block = "\n".join(paragraphs[start:])
    split = question_parser.split_options(block)
    options = split.get("options") or []
    if not split.get("split") or len(options) < 2:
        return text, False
    canonical = "\n".join("%s. %s" % (option["label"], option["text"])
                          for option in options)
    stem = "\n\n".join(paragraphs[:start])
    return stem + "\n" + canonical, True
def _unescape_blanks(text: str) -> tuple[str, bool]:
    """无选项、无发问词的转义填空还原下划线，让 count_blanks 数得到空。"""
    if not _ESCAPED_UNDERSCORE.search(text):
        return text, False
    if _ASK_RE.search(text):
        return text, False
    if question_parser.split_options(text).get("split"):
        return text, False
    return text.replace("\\_", "_"), True
def normalize(text: str) -> tuple[str, list[str]]:
    """四形状归一；没认出形状就逐字原样返回 ``(text, [])``。"""
    if not isinstance(text, str) or not text.strip():
        return text, []
    warnings: list[str] = []
    working = text
    working, image_warnings, image_changed = _strip_image_lines(working)
    warnings.extend(image_warnings)
    working, display_changed = _unwrap_display(working)
    working, options_changed = _rejoin_terminal_options(working)
    working, blanks_changed = _unescape_blanks(working)
    if not (image_changed or display_changed or options_changed or blanks_changed):
        return text, []
    working = re.sub(r"\n{3,}", "\n\n", working).strip()
    return working, warnings
