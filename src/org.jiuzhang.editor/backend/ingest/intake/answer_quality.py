"""答案/解析回填的质量门禁：能确定性修复的先修，修不准的判可疑、绝不硬填。

为什么要有这一层：答案页 OCR 会把上下叠放的分式拆成两行、把 ``3^{x}`` 读成
``3x``、把 ``\\log_{9}`` 读成 ``1og9``。这些问题如果直接落进答案/解析，老师看到
的就是「k=1 换行 2」「解析里掉出一个 83」。本模块把「回填正确性」变成可判定的
结果，而不是靠人逐题看：

1. **可确定修复**：只借本题题干/选项里已经印对的 LaTeX 作字典，把同一道题里
   同形的上标、对数底数、分式碎片修回来；题干里没有依据的一律不猜。
2. **可疑判定**：分数碎片、上下标残留、公式噪声、答案不在选项内、题号错位，
   任一命中就返回 ``ok=False`` 与中文原因；调用方据此留空并记账。
3. **数学定界**：修复后的公式若还没包在 ``$...$`` 里，补上行内定界，前端
   ``appendBody`` 才按公式渲染，而不是把 ``\\log`` 原样显示出来。

纯函数：无 IO、无数据库、不打印、不联网。题干字典只来自传入的 document。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from . import math_format

__all__ = [
    "Verdict",
    "check_answer",
    "check_solution",
    "repair_text",
    "superscript_pairs",
]

_CJK_RE = re.compile(r"[\u3400-\u9fff]")
# 公式段：$$...$$ 与 $...$。门禁只在段外补定界，段内一字不动。
_MATH_SPAN_RE = re.compile(r"\$\$[\s\S]*?\$\$|\$[^$\n]*\$")
_SCRIPT_SPAN_RE = re.compile(r"[\^_]\s*\{")
# 题干里的上标：3^{x}、9^{f(x)}、x^{2}、3^{-x}；只认一层花括号或单字符。
_SUP_RE = re.compile(
    r"(?<![\\A-Za-z0-9])([A-Za-z0-9])\s*\^\s*(?:\{([^{}]{1,24})\}|([A-Za-z0-9]))")
_LOG_CONFUSE_RE = re.compile(r"(?<![A-Za-z\\])[1lI|]og")
_LOG_BASE_RE = re.compile(r"(?<![\\A-Za-z])log\s*([0-9])")
_LOG_LETTER_RE = re.compile(r"(?<![\\A-Za-z])log\s*([A-Za-z])\s*([0-9])")
_NUMERIC_LINE_RE = re.compile(r"^\s*\d{1,3}\s*$")
_BLOCK_HEAD_RE = re.compile(r"^\s*(\d{1,2})\s*[.．、]")
# 「(3x + 3−x)」这类负指数：只在本题确实有 base^{letter} 时，且前面是数学边界。
_NEG_EXP_RE = re.compile(r"(?<![A-Za-z0-9\\])(\d)\s*[−-]\s*([A-Za-z])(?![A-Za-z0-9])")
_STAR_SCRIPT_RE = re.compile(r"(?<![A-Za-z0-9\\])(\d)\s*\*(?![A-Za-z0-9])")
_DOUBLE_SCRIPT_RE = re.compile(r"(?<![A-Za-z0-9\\])(\d)([2-9])([A-Za-z])(?![A-Za-z0-9])")
# 题干没有依据、但一眼就是 OCR 串味的碎片。
_NOISE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\]\s*u\s*\["), "区间符号错乱"),
    (re.compile(r"∑\s*[pPp]"), "求和碎片"),
    (re.compile(r"x\s*\|\s*x\d"), "集合符号错乱"),
    (re.compile(r"[=＝]\s*二\s*(?:$|\n)"), "汉字混入公式"),
    (re.compile(r"\+0\s*[\]\)]"), "无穷符号读坏"),
    (re.compile(r"\ufffd|\[无法辨认\]"), "无法辨认字符"),
)
_MATH_RUN_CHARS = r"A-Za-z0-9\\{}^_+\-−=<>≤≥×÷·√()\[\].,;:/ \t"
_MATH_RUN_RE = re.compile(r"[" + _MATH_RUN_CHARS + r"]{2,}")


@dataclass(frozen=True)
class Verdict:
    """一个部分的门禁结论：``ok`` 为假时调用方必须留空并记 ``reasons``。"""

    ok: bool
    reasons: tuple[str, ...] = ()
    text: str = ""
    fixed: tuple[str, ...] = ()


def _text_of(value: Any) -> str:
    return str(value or "").strip()


def _stem_sources(document: dict[str, Any]) -> Iterable[str]:
    """本题里已经印对的公式来源：题干 + 选项正文。解析本身不参与（它可能正是坏的）。"""
    yield _text_of(document.get("stem"))
    for option in document.get("options") or []:
        if isinstance(option, dict):
            yield _text_of(option.get("content"))


def _plain_key(base: str, exponent: str) -> str:
    return base + exponent.replace("−", "-").strip()


def _usable_exponent(exponent: str) -> bool:
    text = exponent.strip()
    if not text or len(text) > 16:
        return False
    if "\\" in text or "{" in text or "}" in text:
        return False
    if text.isdigit():
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9()+\-−]+", text))


def superscript_pairs(document: dict[str, Any]) -> dict[str, str]:
    """题干/选项里的 ``base^{exp}`` → OCR 常见的无花括号写法。

    只收「题干真的印了上标」的组合；返回的字典用于把同一道题的答案/解析修回来。
    长键优先由调用方排序。
    """
    pairs: dict[str, str] = {}
    for source in _stem_sources(document):
        for match in _SUP_RE.finditer(source):
            base = match.group(1)
            exponent = (match.group(2) or match.group(3) or "").strip()
            if not _usable_exponent(exponent):
                continue
            latex = "%s^{%s}" % (base, exponent)
            plain = _plain_key(base, exponent)
            if len(plain) >= 2 and not plain.isdigit():
                pairs.setdefault(plain, latex)
            # OCR 常把上标字母读成撇号/星号：3^{t} → 3'、3^{x} → 3*。
            if re.fullmatch(r"[A-Za-z]", exponent):
                pairs.setdefault(base + "'", latex)
                pairs.setdefault(base + "*", latex)
    return pairs


def _script_spans(text: str) -> list[tuple[int, int]]:
    """``^{...}`` / ``_{...}`` 的区间：替换上标时不许改到已经正确的上下标内部。"""
    spans: list[tuple[int, int]] = []
    for match in _SCRIPT_SPAN_RE.finditer(text):
        start = match.end() - 1
        depth = 0
        index = start
        while index < len(text):
            char = text[index]
            if char == "\\":
                index += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    spans.append((start, index + 1))
                    break
            index += 1
    return spans


def _inside(position: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)


def _replace_outside(text: str, pattern: re.Pattern[str], replacement: str,
                     protected: list[tuple[int, int]]) -> tuple[str, int]:
    hits = 0

    def _sub(match: re.Match[str]) -> str:
        nonlocal hits
        if _inside(match.start(), protected):
            return match.group(0)
        hits += 1
        return replacement

    return pattern.sub(_sub, text), hits


def _repair_logs(text: str) -> tuple[str, bool]:
    """``1og9`` → ``\\log_{9}``；``logm2`` → ``\\log_{m}2``。"""
    fixed = False
    cleaned = _LOG_CONFUSE_RE.sub("log", text)
    if cleaned != text:
        fixed = True
    text = cleaned
    text, hits = _LOG_LETTER_RE.subn(r"\\log_{\1}\2", text)
    fixed = fixed or bool(hits)
    text, hits = _LOG_BASE_RE.subn(r"\\log_{\1}", text)
    fixed = fixed or bool(hits)
    return text, fixed


def _repair_superscripts(text: str, pairs: dict[str, str]) -> tuple[str, list[str]]:
    """按题干字典把无花括号写法换回 LaTeX；长键优先，边界严进严出。"""
    fixed: list[str] = []
    protected = _script_spans(text)
    for plain in sorted(pairs, key=len, reverse=True):
        if plain not in text:
            continue
        pattern = re.compile(r"(?<![\w\\])" + re.escape(plain) + r"(?![A-Za-z0-9])")
        text, hits = _replace_outside(text, pattern, pairs[plain], protected)
        if hits:
            fixed.append(plain)
            protected = _script_spans(text)
    return text, fixed


def _repair_derived_scripts(text: str, pairs: dict[str, str]) -> tuple[str, list[str]]:
    """题干没直接印、但由同底上标可确定推出的写法：3−x → 3^{-x}、32x → 3^{2x}。

    只对本句题干里出现过的「底数+字母上标」生效；没有依据的 ``3-x`` 不动，宁可判可疑。
    """
    fixed: list[str] = []
    bases = {plain[0]: plain for plain in pairs
             if len(plain) == 2 and plain[0].isdigit() and plain[1].isalpha()}
    if not bases:
        return text, fixed

    def _neg(match: re.Match[str]) -> str:
        base, letter = match.group(1), match.group(2)
        key = base + letter
        if bases.get(base) != key:
            return match.group(0)
        fixed.append(key + "-" + letter)
        return "%s^{-%s}" % (base, letter)

    text = _NEG_EXP_RE.sub(_neg, text)

    def _star(match: re.Match[str]) -> str:
        base = match.group(1)
        key = bases.get(base)
        if not key:
            return match.group(0)
        fixed.append(key + "*")
        return pairs[key]

    text = _STAR_SCRIPT_RE.sub(_star, text)

    def _double(match: re.Match[str]) -> str:
        base, digit, letter = match.groups()
        if bases.get(base) != base + letter:
            return match.group(0)
        fixed.append(base + digit + letter)
        return "%s^{%s}" % (base, digit + letter)

    text = _DOUBLE_SCRIPT_RE.sub(_double, text)
    return text, fixed


def _wrap_unprotected_math(text: str) -> tuple[str, bool]:
    """把还裸着的公式段补上 ``$...$``；已有定界与汉字之外的普通文字不碰。"""
    pieces: list[str] = []
    cursor = 0
    changed = False
    for span in _MATH_SPAN_RE.finditer(text):
        pieces.append(_wrap_segment(text[cursor:span.start()]))
        pieces.append(span.group(0))
        cursor = span.end()
        changed = True
    pieces.append(_wrap_segment(text[cursor:]))
    return "".join(pieces), changed or any(piece != text for piece in pieces)


def _wrap_segment(segment: str) -> str:
    if not segment:
        return segment

    def _wrap(match: re.Match[str]) -> str:
        run = match.group(0)
        core = run.strip()
        if not core:
            return run
        if not (("\\" in core) or ("^" in core) or ("_" in core)):
            return run
        left = run[:len(run) - len(run.lstrip())]
        right = run[len(run.rstrip()):]
        return left + "$" + core + "$" + right

    return _MATH_RUN_RE.sub(_wrap, segment)


def repair_text(text: Any, document: dict[str, Any] | None) -> tuple[str, list[str]]:
    """按本题题干字典修复答案/解析里的 OCR 串味；返回（修后文本, 修复项）。"""
    value = _text_of(text)
    if not value:
        return "", []
    pairs = superscript_pairs(document or {})
    fixed: list[str] = []
    value, log_fixed = _repair_logs(value)
    if log_fixed:
        fixed.append("log")
    value, sup_fixed = _repair_superscripts(value, pairs)
    fixed.extend("上标:" + key for key in sup_fixed)
    value, derived_fixed = _repair_derived_scripts(value, pairs)
    fixed.extend("推导上标:" + key for key in derived_fixed)
    value, wrapped = _wrap_unprotected_math(value)
    if wrapped:
        fixed.append("公式定界")
    return value.strip(), list(dict.fromkeys(fixed))


def _numeric_fragment_lines(text: str) -> bool:
    """分式被拆行的残留：孤零零的数字行，且上下文明显是断的。"""
    lines = text.splitlines()
    numeric = [index for index, line in enumerate(lines)
               if _NUMERIC_LINE_RE.match(line)]
    for index in numeric:
        previous = lines[index - 1].strip() if index > 0 else ""
        following = lines[index + 1].strip() if index + 1 < len(lines) else ""
        if previous.endswith(("=", "＝", "-", "−")):
            return True
        if following and re.match(r"^[（(]\s*\d{1,2}\s*[)）]", following):
            return True
        if index + 1 in numeric and index + 1 < len(lines):
            return True
        # 单独一行数字夹在公式/式子中间（如「83」碎片）
        if previous and following and not previous.endswith(("。", "；", ";", "，", ",")):
            return True
    return False


def _bad_fraction(text: str) -> bool:
    """``\\frac`` 必须紧跟两个闭合花括号；读不干净就是坏碎片。"""
    index = 0
    while True:
        match = re.search(r"\\(?:c|d|t)?frac(?![A-Za-z])", text[index:])
        if match is None:
            return False
        position = index + match.end()
        for _ in range(2):
            while position < len(text) and text[position] == " ":
                position += 1
            if position >= len(text) or text[position] != "{":
                return True
            depth = 0
            while position < len(text):
                char = text[position]
                if char == "\\":
                    position += 2
                    continue
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        position += 1
                        break
                position += 1
            else:
                return True
            if depth != 0:
                return True
        index = position


def _lost_script(text: str, document: dict[str, Any]) -> bool:
    """题干有上标、正文却还是裸写法（或残留 3' / 3*）：判上下标丢失。"""
    pairs = superscript_pairs(document)
    protected = _script_spans(text)
    for plain in pairs:
        pattern = re.compile(r"(?<![\w\\])" + re.escape(plain) + r"(?![A-Za-z0-9])")
        for match in pattern.finditer(text):
            if not _inside(match.start(), protected):
                return True
    if re.search(r"(?<![\w\\])\d\s*['*]", text):
        return True
    if re.search(r"(?<![\w\\])\d[−-][A-Za-z](?![A-Za-z0-9])", text) and pairs:
        return True
    return False


def _noise_reason(text: str) -> str:
    for pattern, reason in _NOISE_PATTERNS:
        if pattern.search(text):
            return reason
    if re.search(r"(?<![A-Za-z\\])[1lI|]og", text):
        return "对数符号读坏"
    return ""


def _choice_reason(text: str, document: dict[str, Any]) -> str:
    options = [option for option in document.get("options") or []
               if isinstance(option, dict)]
    if not options:
        return ""
    if str(document.get("type") or "") not in ("single_choice", "multiple_choice"):
        return ""
    from .answer_apply import match_choice_keys  # 延迟导入，避开模块环
    keys = match_choice_keys(text, options)
    if not keys:
        return "答案对不上选项"
    return ""


_CHOICE_LINE_RE = re.compile(r"^[A-H](?:[\s,，、;；/]*[A-H])*$")


def _choice_keys_in(line: str) -> list[str]:
    upper = line.strip().upper()
    if not _CHOICE_LINE_RE.fullmatch(upper):
        return []
    return list(dict.fromkeys(re.sub(r"[\s,，、;；/]+", "", upper)))


def _salvage_choice(text: str, document: dict[str, Any]) -> str:
    """选择题答案行尾带杂质时，只取首行纯字母。

    答案页速查表常把下一段题干/水印拼进同一格：``A\\n[(3-a)x,…]``、
    ``B\\n试资讯``。首行是本题选项内的纯字母、后面各行再没有 A–H 字母，
    就按首行落；否则返回空串交给门禁判可疑（多行字母绝不截断）。
    """
    if str(document.get("type") or "") not in ("single_choice", "multiple_choice"):
        return ""
    options = [option for option in document.get("options") or []
               if isinstance(option, dict)]
    if not options:
        return ""
    known = {str(option.get("key") or "").strip().upper() for option in options}
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    if len(lines) < 2:
        return ""
    keys = _choice_keys_in(lines[0])
    if not keys or any(key not in known for key in keys):
        return ""
    if re.search(r"[A-H]", "\n".join(lines[1:])):
        return ""
    return "".join(keys)


def _document_no(document: dict[str, Any]) -> int | None:
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    match = re.search(r"\d{1,3}", str(source.get("question_no") or ""))
    return int(match.group()) if match else None


def _number_reason(entry_no: int | None, document: dict[str, Any]) -> str:
    if not entry_no:
        return ""
    actual = _document_no(document)
    if actual is not None and int(entry_no) != actual:
        return "题号错位（答案第 %d 题 / 本题第 %d 题）" % (entry_no, actual)
    return ""


def _solution_reason(text: str, entry_no: int | None) -> str:
    match = _BLOCK_HEAD_RE.match(text)
    if match and entry_no and int(match.group(1)) != int(entry_no):
        return "解析串题（块头第 %s 题 / 本题第 %d 题）" % (
            match.group(1), entry_no)
    return ""


# 解析正文里的最终选项结论（「故选：AC」「答案为 D」），用于和已有选择题答案对账。
_CONCLUSION_RE = re.compile(
    r"(?:故\s*选|应\s*选|答\s*案\s*(?:为|是)?)\s*[:：]?\s*"
    r"([A-H](?:[\s,，、/]*[A-H])*)(?![A-Za-z])")


def _conclusion_reason(text: str, document: dict[str, Any],
                       answer_keys: list[str] | None = None) -> str:
    """选择题解析里写明的最终选项与答案不一致：多半是解析串到别题，拒收。"""
    if str(document.get("type") or "") not in ("single_choice", "multiple_choice"):
        return ""
    if answer_keys is None:
        answer = document.get("answer")
        answer_keys = (answer.get("choice_keys")
                       if isinstance(answer, dict) else []) or []
    keys = sorted({str(key).strip().upper() for key in answer_keys if str(key).strip()})
    if not keys:
        return ""
    plain = re.sub(r"\\(?:mathrm|text)\s*\{([^{}]*)\}", r"\1", str(text or ""))
    plain = plain.replace("$", "")
    for match in _CONCLUSION_RE.finditer(plain):
        letters = re.sub(r"[^A-H]", "", match.group(1))
        if letters and sorted(set(letters)) != keys:
            return "解析结论与答案不一致（解析 %s / 答案 %s）" % (
                "".join(sorted(set(letters))), "".join(keys))
    return ""


def _reasons(text: str, document: dict[str, Any], entry_no: int | None,
             is_answer: bool, answer_keys: list[str] | None = None) -> list[str]:
    found: list[str] = []
    if _numeric_fragment_lines(text):
        found.append("分数碎片")
    if _bad_fraction(text):
        found.append("分数未闭合")
    if _lost_script(text, document):
        found.append("上下标丢失")
    noise = _noise_reason(text)
    if noise:
        found.append("公式噪声：" + noise)
    found.extend(math_format.math_format_reasons(text))
    number = _number_reason(entry_no, document)
    if number:
        found.append(number)
    if is_answer:
        choice = _choice_reason(text, document)
        if choice:
            found.append(choice)
    else:
        mismatch = (_solution_reason(text, entry_no)
                    or _conclusion_reason(text, document, answer_keys))
        if mismatch:
            found.append(mismatch)
    return found


def check_answer(text: Any, document: dict[str, Any],
                 entry_no: int | None = None) -> Verdict:
    """答案门禁：先按题干字典修复，再判可不可落库。"""
    raw = _text_of(text)
    if not raw:
        return Verdict(True, (), "", ())
    repaired, fixed = repair_text(raw, document)
    salvaged = _salvage_choice(repaired, document)
    if salvaged:
        repaired = salvaged
        fixed = list(fixed) + ["答案行尾杂质已剔除"]
    reasons = _reasons(repaired, document, entry_no, True)
    return Verdict(not reasons, tuple(reasons), repaired, tuple(fixed))


def check_solution(text: Any, document: dict[str, Any],
                   entry_no: int | None = None,
                   answer_keys: list[str] | None = None) -> Verdict:
    """解析门禁：与答案同一把尺子，另查块头题号是否串到别题、结论是否与答案一致。"""
    raw = _text_of(text)
    if not raw:
        return Verdict(True, (), "", ())
    repaired, fixed = repair_text(raw, document)
    reasons = _reasons(repaired, document, entry_no, False, answer_keys)
    return Verdict(not reasons, tuple(reasons), repaired, tuple(fixed))
