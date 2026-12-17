"""回填链的记号标准清洗：**只读**，绝不把整卷回填变成字典的写来源。

记号标准字典（``app.core.content.latex_norm`` 的 ``clean``）在写路上会把认不得的
命令登记进开集（``record_unknown`` 落库、hit+1）。回填是批量读改写，不能顺手往字典里
灌候选，所以这里自己拼合并字典——闭集（或静态兜底）＋开集 confirmed，再按同一口径做
传递闭包，保证一遍收敛；关系不等号的字符写法（``>``/``≥``）另取同一组当前默认命令。
然后交 ``latex_style_dict.clean_for_write`` 按命令切词改写。
两把尺子里用的是**写库那把**（保守：不动 ``\\left``/``\\right``、原有正文空格不动）。

库没初始化（``rewrite_aliases()`` / ``glyph_aliases()`` 回 None）时回落到静态表
``SYMBOL_ALIASES`` / ``SYMBOL_GLYPHS``，新装也不断档；库读坏了同样回落，
绝不拖垮整卷回填。

合并字典按 ``latex_norm`` 的写代数缓存：老师改过默认变体，下一次回填立即生效。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk.content import latex_norm, latex_style_dict

__all__ = ["aliases", "clean", "normalize_document_parens",
           "normalize_parens", "promote_fractions", "symbols"]

# 只缓存「代数 → 合并字典 / 字符写法」这一层；代数为空（读不到）时逐次现算，
# 绝不拿旧表充数。
_CACHE: dict[str, Any] = {"generation": None, "aliases": {},
                          "symbols_generation": None, "symbols": {}}


def _generation() -> int | None:
    """``latex_norm`` 的写代数：任何写口提交后 +1；取不到就放弃缓存。"""
    counter = getattr(latex_norm, "_GENERATION", None)
    if isinstance(counter, (list, tuple)) and counter:
        return int(counter[0])
    return None


def aliases() -> dict[str, str]:
    """闭集（或静态兜底）＋开集 confirmed 的合并字典，已做传递闭包。"""
    generation = _generation()
    if generation is not None and _CACHE["generation"] == generation:
        return _CACHE["aliases"]
    try:
        closed = latex_norm.rewrite_aliases()
        merged = dict(latex_style_dict.SYMBOL_ALIASES if closed is None else closed)
        merged.update(latex_norm.confirmed_corrections())
    except Exception:  # noqa: BLE001 - 字典库读坏了退回静态表，回填不能因此中断
        merged = dict(latex_style_dict.SYMBOL_ALIASES)
        generation = None
    for key in list(merged):
        seen, target = {key}, merged[key]
        while target in merged and target not in seen:
            seen.add(target)
            target = merged[target]
        merged[key] = target
    if generation is not None:
        _CACHE["generation"] = generation
        _CACHE["aliases"] = merged
    return merged


def symbols() -> dict[str, str]:
    """关系不等字符写法→闭集当前默认命令名；库空/读坏回落静态表。"""
    generation = _generation()
    cached = _CACHE.get("symbols")
    if (generation is not None and _CACHE.get("symbols_generation") == generation
            and cached is not None):
        return cached
    try:
        closed = latex_norm.glyph_aliases()
        glyphs = dict(closed or latex_style_dict.SYMBOL_GLYPHS)
    except Exception:  # noqa: BLE001 - 字典库读坏了退回静态表，回填不能因此中断
        glyphs = dict(latex_style_dict.SYMBOL_GLYPHS)
        generation = None
    if generation is not None:
        _CACHE["symbols_generation"] = generation
        _CACHE["symbols"] = glyphs
    return glyphs


def clean(text: Any) -> str:
    """洗一遍：只改数学段内的等价写法，正文与 ``\\text{}`` 里一个字不动。

    幂等（洗两遍与洗一遍逐字相同），不写库、不登记 unknown。
    """
    if not isinstance(text, str):
        return ""
    if not text:
        return text
    # 结构归一（分段函数 cases、数集粗体 mathbf）与底座同一口径；
    # 这里是纯函数，不读写字典库，回填链仍然只读。
    text = latex_norm.normalize_notation(text)
    return latex_style_dict.clean_for_write(text, aliases(), symbols())["text"]


# 答案区只收敛分数写法：``\\frac`` / ``\\tfrac`` → 当前默认的大分式。
_FRACTION_NAMES = ("frac", "tfrac")

# 指数位置（``^`` 的参数）里只许留小分式：``\dfrac`` 强制 display style，在上标里
# 会按正文大小排成大分数（2026-12-13 用户反馈 ``$3^{\dfrac{1}{10}} - 1$``）。
_SCRIPT_SHRINK_NAMES = ("dfrac", "tfrac")

# 认得出全部分式命令（``\cfrac`` 只用于判定「这个原子到哪结束」，不改它）。
_ALL_FRACTION_NAMES = ("frac", "dfrac", "tfrac", "cfrac")


def promote_fractions(text: Any) -> str:
    """答案区的独立分数统一用大分式，指数位置里的分数统一用小分式。

    两阶段：先按现有口径把数学段内的 ``\\frac`` / ``\\tfrac`` 收敛成字典当前
    默认的大分式（老师改过默认就跟着改，字典读不到时回落静态表
    ``SYMBOL_ALIASES``）；再把指数位置（``^`` 的参数）里的 ``\\dfrac`` /
    ``\\tfrac`` 降回 ``\\frac``——上标里的大分式会把指数撑得过重。段外正文、
    裸命令、``\\text{}`` 里的字与独立的 ``\\dfrac`` 一个都不碰，幂等。
    """
    if not isinstance(text, str) or not text:
        return "" if text is None else text
    table = aliases()
    picked = {name: table[name] for name in _FRACTION_NAMES if name in table}
    promoted = latex_style_dict.rewrite_alias_spans(text, picked, {}) if picked else text
    return _demote_script_fractions(promoted)


def _inside(position: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)


def _arg_end(text: str, index: int) -> int | None:
    """一个参数（花括号组 / 单字符 / 单条命令）之后的游标；读不出返回 None。"""
    index = latex_style_dict._skip_spaces(text, index)  # 同一份跳空格口径
    if index >= len(text):
        return None
    char = text[index]
    if char == "{":
        return latex_style_dict.match_group(text, index)
    if char == "\\":
        return latex_style_dict.read_command(text, index)[1]
    return index + 1


def _left_right_end(text: str, index: int) -> int:
    """``\\left`` 之后配对的 ``\\right`` 连同定界符的结束位置；未闭合吃到段尾。"""
    depth = 1
    while index < len(text):
        if text[index] != "\\":
            index += 1
            continue
        name, tail = latex_style_dict.read_command(text, index)
        if name == "left":
            depth += 1
        elif name == "right":
            depth -= 1
            if depth == 0:
                end = latex_style_dict._skip_spaces(text, tail)
                if end >= len(text):
                    return tail
                return (latex_style_dict.read_command(text, end)[1]
                        if text[end] == "\\" else end + 1)
        index = tail
    return len(text)


def _script_end(text: str, index: int) -> int | None:
    """``^`` 之后那个原子（指数参数）的结束位置；什么都没有返回 None。

    花括号组用配对花括号界定；分式命令连同它最多两个参数算一个原子
    （``\\dfrac12`` 这种不带花括号的参数也认）；``\\left...\\right`` 整段算一个
    原子；别的命令只连同紧贴的花括号组。
    """
    index = latex_style_dict._skip_spaces(text, index)
    if index >= len(text):
        return None
    char = text[index]
    if char == "{":
        return latex_style_dict.match_group(text, index)
    if char == "\\":
        name, tail = latex_style_dict.read_command(text, index)
        if name in _ALL_FRACTION_NAMES:
            for _ in range(2):
                end = _arg_end(text, tail)
                if end is None:
                    break
                tail = end
            return tail
        if name == "left":
            return _left_right_end(text, tail)
        if tail < len(text) and text[tail] == "{":
            return latex_style_dict.match_group(text, tail)
        return tail
    return index + 1


def _exponent_spans(segment: str, protected: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """段内每个 ``^`` 的指数参数区间；``\\text{}`` 等文字组里的 ``^`` 不算。"""
    spans: list[tuple[int, int]] = []
    index = 0
    length = len(segment)
    while index < length:
        char = segment[index]
        if char != "^":
            index = (latex_style_dict.read_command(segment, index)[1]
                     if char == "\\" else index + 1)
            continue
        if not _inside(index, protected):
            end = _script_end(segment, index + 1)
            if end is not None and end > index + 1:
                spans.append((index, end))
        index += 1
    return spans


def _shrink_segment(segment: str) -> str:
    """把一个数学段里落在指数位置的分式命令降成 ``\\frac``，别处分式不碰。"""
    if "dfrac" not in segment and "tfrac" not in segment:
        return segment
    protected = latex_style_dict._protected_spans(segment)  # 文字组不动的同一份清单
    spans = _exponent_spans(segment, protected)
    if not spans:
        return segment
    pieces: list[str] = []
    cursor = 0
    index = 0
    length = len(segment)
    while index < length:
        if segment[index] != "\\":
            index += 1
            continue
        name, tail = latex_style_dict.read_command(segment, index)
        if name is None:
            index = tail
            continue
        if (name in _SCRIPT_SHRINK_NAMES and _inside(index, spans)
                and not _inside(index, protected)):
            pieces.append(segment[cursor:index])
            pieces.append("\\frac")
            cursor = tail
        index = tail
    pieces.append(segment[cursor:])
    return "".join(pieces)


def _demote_script_fractions(text: str) -> str:
    """只改数学段内的指数位置；段外正文与裸命令原样搬运。"""
    if "^" not in text:
        return text
    pieces: list[str] = []
    cursor = 0
    for start, end, _unclosed in latex_style_dict.math_spans(text):
        pieces.append(text[cursor:start])
        pieces.append(_shrink_segment(text[start:end]))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


# ---------- 括号归一（单源纯函数，幂等） ----------
_MATH_SPAN_FIND_CLOSE = {"(": "\\)", "[": "\\]"}
_MATH_TEXT_CHARS = set(
    "0123456789０１２３４５６７８９"
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    " \t\r\n\u3000"
    "+-−±∓×÷·*/^_=<>≤≥≠≈≡∈∉∋∪∩⊆⊂⊇⊃⊄⊅∅∖∁∞′″°√π()[]{}|,，;；:：.．、!！?？'\"\\$&%"
)
_SUBITEM_NUMBER_RE = re.compile(r"(?:\d{1,2}|[一二三四五六七八九十]{1,2})")
_PURE_MATH_PUNCT = set(" \t\u3000,，;；、:：.")
_SUBITEM_PUNCT = "。；;！？!?"


def _find_delim(text: str, start: int, closer: str) -> int | None:
    index = text.find(closer, start)
    return index + len(closer) if index >= 0 else None


def _all_math_spans(text: str) -> list[tuple[int, int]]:
    """所有数学/文字组区间：$...$、$$...$$、\\(...\\)、\\[...\\]、\\left...\\right、\\text{}。"""
    spans = [(start, end) for start, end, _unclosed
             in latex_style_dict.math_spans(text)]
    index = 0
    length = len(text)
    while index < length:
        if text[index] != "\\":
            index += 1
            continue
        if index + 1 >= length:
            break
        nxt = text[index + 1]
        if nxt in "([":
            end = _find_delim(text, index + 2, _MATH_SPAN_FIND_CLOSE[nxt])
            if end is not None:
                spans.append((index, end))
                index = end
                continue
            index += 2
            continue
        if nxt == "\\":
            index += 2
            continue
        name, tail = latex_style_dict.read_command(text, index)
        if name == "left":
            end = _left_right_end(text, tail)
            spans.append((index, end))
            index = max(end, index + 1)
            continue
        if name == "text":
            brace = latex_style_dict._skip_spaces(text, tail)
            if brace < length and text[brace] == "{":
                end = latex_style_dict.match_group(text, brace)
                if end is not None:
                    spans.append((index, end))
                    index = end
                    continue
        index = tail if tail > index else index + 1
    return spans


def _merge_spans(spans: list[tuple[int, int]], length: int) -> list[tuple[int, int]]:
    cleaned = sorted((max(0, start), min(end, length)) for start, end in spans
                     if start < end)
    merged: list[tuple[int, int]] = []
    for start, end in cleaned:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _is_math_char(char: str) -> bool:
    if char in _MATH_TEXT_CHARS:
        return True
    code = ord(char)
    return 0x0370 <= code <= 0x03FF or 0x2190 <= code <= 0x22FF


def _is_pure_math_content(inner: str) -> bool:
    stripped = inner.strip()
    if not stripped:
        return False
    if not all(_is_math_char(char) for char in inner):
        return False
    return any(char not in _PURE_MATH_PUNCT for char in stripped)


def _is_subitem_marker(inner: str) -> bool:
    return bool(_SUBITEM_NUMBER_RE.fullmatch(inner.strip()))


def _is_subitem_position(text: str, open_index: int) -> bool:
    prefix = text[:open_index]
    line_start = prefix.rfind("\n") + 1
    if not prefix[line_start:].strip(" \t\u3000"):
        return True
    head = prefix.rstrip(" \t\u3000")
    if head and head[-1] in _SUBITEM_PUNCT:
        return True
    return bool(re.search(r"(?:答案为|答案)\s*[:：]\s*$", head))


def _is_subitem_reference(text: str, close_index: int) -> bool:
    pos = close_index + 1
    while pos < len(text) and text[pos] in " \t\u3000":
        pos += 1
    return pos < len(text) and text[pos] == "式"


def _after_latin_ident(text: str, open_index: int) -> bool:
    end = open_index
    start = end
    while start > 0:
        char = text[start - 1]
        if char.isascii() and (char.isalnum() or char == "_"):
            start -= 1
            continue
        break
    token = text[start:end]
    return bool(token) and any(char.isascii() and char.isalpha() for char in token)


def _match_fullwidth_close(text: str, start: int, in_math: bytearray) -> int | None:
    depth = 0
    index = start + 1
    while index < len(text):
        if text[index] == "\n":
            return None
        if in_math[index]:
            index += 1
            continue
        if text[index] == "（":
            depth += 1
        elif text[index] == "）":
            if depth == 0:
                return index
            depth -= 1
        index += 1
    return None


def _match_other_close(text: str, start: int, in_math: bytearray) -> int | None:
    """``（−∞,2]`` 这类左全角、右半角区间：找同一行里最近的 ``]`` / ``)``。"""
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == "\n" or char == "（":
            return None
        if not in_math[index] and char in "])":
            return index
        index += 1
    return None


def _closing_should_convert(text: str, close_index: int) -> bool:
    index = close_index - 1
    while index >= 0:
        char = text[index]
        if char == "\n" or char in _SUBITEM_PUNCT or char == "）":
            return False
        if char in "([":
            inner = text[index + 1:close_index]
            return (_is_pure_math_content(inner)
                    or _after_latin_ident(text, index))
        index -= 1
    return False


def normalize_parens(text: Any) -> str:
    """题干/选项/答案/解析括号归一：小问标记与数学语境转半角，中文语境保持全角。

    - 小问标记：行首/换行后/句末标点（。；;！？!?）/答案标签后的「（n）」
      转半角（含中文序号一~十）；「（1）式」这类引用不动；
    - 数学段（$...$、$$...$$、\\(...\\)、\\[...\\]、\\left...\\right、\\text{}）
      内全角括号一律转半角；
    - 正文里括号内容为纯数学，或括号紧跟拉丁字母/函数名（f（x）、（a,b）、
      （−∞,2]）时转半角；「（其中 a<b）」「（答）」这类中文语境保持全角。
    纯函数、幂等，只改括号字符，不动别的字。
    """
    if not isinstance(text, str):
        return ""
    if not text or ("（" not in text and "）" not in text):
        return text
    spans = _merge_spans(_all_math_spans(text), len(text))
    in_math = bytearray(len(text))
    chars = list(text)
    for start, end in spans:
        for pos in range(start, end):
            in_math[pos] = 1
            if chars[pos] == "（":
                chars[pos] = "("
            elif chars[pos] == "）":
                chars[pos] = ")"
    index = 0
    length = len(text)
    while index < length:
        if in_math[index]:
            index += 1
            continue
        if chars[index] == "（":
            close = _match_fullwidth_close(text, index, in_math)
            if close is not None:
                if not _is_subitem_reference(text, close):
                    inner = text[index + 1:close]
                    if ((_is_subitem_marker(inner)
                         and _is_subitem_position(text, index))
                            or _is_pure_math_content(inner)
                            or _after_latin_ident(text, index)):
                        chars[index] = "("
                        chars[close] = ")"
            else:
                close = _match_other_close(text, index, in_math)
                if close is not None:
                    inner = text[index + 1:close]
                    if (_is_pure_math_content(inner)
                            or _after_latin_ident(text, index)):
                        chars[index] = "("
        elif chars[index] == "）" and _closing_should_convert(text, index):
            chars[index] = ")"
        index += 1
    return "".join(chars)


def normalize_document_parens(document: Any) -> None:
    """把题目文档里的题干、选项、答案与解析就地做括号归一。

    尤其是大题小问标题「（1）（2）（3）」，统一收成半角 ``(1)(2)(3)``；
    中文语境的普通括号（如「（本小题满分 12 分）」「（其中 a<b）」）保持全角。
    """
    if not isinstance(document, dict):
        return
    stem = document.get("stem")
    if isinstance(stem, str):
        document["stem"] = normalize_parens(stem)
    options = document.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and isinstance(option.get("content"), str):
                option["content"] = normalize_parens(option["content"])
    answer = document.get("answer")
    if isinstance(answer, dict):
        for key in ("content", "final"):
            value = answer.get(key)
            if isinstance(value, str):
                answer[key] = normalize_parens(value)
    elif isinstance(answer, str):
        document["answer"] = normalize_parens(answer)
    solution = document.get("solution")
    if isinstance(solution, str):
        document["solution"] = normalize_parens(solution)
