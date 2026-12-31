"""来源绑定的拆题完整性复核（主体移植自参考项目 MathBank）。

来源：https://github.com/JudgePeach/math-question-bank
      ``mathbank/import_integrity.py``（GNU AGPL-3.0-only，© JudgePeach 及贡献者）
修改：九章算子（2026-12-25）按 AGPL-3.0-only 移植并改写——只保留不依赖
      SQLAlchemy/公式锁存量表的纯函数核（``_units`` / ``structural_gap`` /
      ``_omitted_unit`` / ``_mentions_missing_figure`` / ``_NUMBER`` 等），
      依赖的 ``content_locks`` / ``question_assets`` / ``ai_json`` 辅助改为本文件内的
      最小等价实现；入口改为单题 ``review(record, number, source_block)``，
      直接喂给九章的分块回填校验。另补一条九章扩展：小问标号从题干丢失时按
      原文小问集合报缺陷（MathBank 原版只在整段消失时判缺）。
原则沿用原文：Only omissions proven by exact, ordered witnesses are reversible.
"""

from __future__ import annotations

import re
import hashlib
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any

_POINTS = r"(?:\d+(?:\.\d+)?|[一二三四五六七八九十]+)"
_EXAM_SCORE = r"[（(][ \t]*本小?题[ \t]*(?:满分[ \t]*)?" + _POINTS + r"[ \t]*分[ \t]*[）)]"
_PART = re.compile(r"(?m)^[ \t]*[（(]([1-9]|Ⅰ|Ⅱ|Ⅲ|Ⅳ|Ⅴ|I{1,3}|IV|V)[）)][ \t]*(?=\S)")
_ROMAN = dict(zip(("Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ"), range(1, 6)))
_ROMAN.update(zip(("I", "II", "III", "IV", "V"), range(1, 6)))
_CHOICES = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.S)
_LABEL = re.compile(r"(?m)^[ \t]*(?:([A-H])[.．、]|[（(]([A-H])[）)])[ \t]*")
_FIGURE = re.compile(r"如[左右上下]?图(?:所示|[，,。.、：:（(\d\s]|$)|(?:见|参照)[左右上下]图|下图(?:所示|给出|表示|为)")
_UNSAFE = re.compile(r"插图待补|待核对|待复核|无法识别|\uFFFD|!\[|<|\\(?:includegraphics|verb|correct|begin\{(?:tikzpicture|tabular))|MBM_|MATHBANKGUARD|\[EXTRACTED_ORIGINAL\]")
_NUMBER = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]*)?(?:\\noindent[ \t]*)?"
    r"(?:(?:\\(?:textbf|textit|textrm)[ \t]*\{)|\*\*|__)?[ \t]*(?:【[ \t]*)?"
    r"(?:题(?:目)?[ \t]*)?"
    r"(?:(?:\\(?:textbf|textit|textrm)[ \t]*\{)|\*\*|__)?[ \t]*(\d{1,3})"
    r"[ \t]*(?:(?:\}|\*\*|__)[ \t]*)?(?:\\\.(?!\d)|[.．、](?!\d)|[：:])"
    r"|^[ \t]*(?:#{1,6}[ \t]*)?(?:第[ \t]*(\d{1,3})[ \t]*题|\\?[（(][ \t]*(\d{1,3})[ \t]*[）)])"
    r"[ \t]*(?:】[ \t]*)?(?:题[：:]?|" + _EXAM_SCORE + r")?",
    re.MULTILINE,
)
_LINE_OPT_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:#{0,4}[ \t]*)?[（(]?([A-H])[)）]?[ \t]*[.．、:：][ \t]*\S")
_INLINE_OPT_RE = re.compile(
    r"(?:(?<=[\s；;，,])|^)[（(]?([A-H])[)）]?[ \t]*[.．、][ \t]*\S")
_SUBPART_ANY_RE = re.compile(r"[（(]\s*([1-9]|10)\s*[)）]")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)|\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}")


# ---------------------------------------------------------------- 最小等价辅助
def markdown_literal_ranges(text: str, include_links: bool = True) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    value = str(text or "")
    for match in re.finditer(r"```[\s\S]*?```|`[^`\n]*`", value):
        ranges.append((match.start(), match.end()))
    if not include_links:
        for match in re.finditer(r"!\[[^\]]*\]\([^)]*\)|\[[^\]]*\]\([^)]*\)", value):
            ranges.append((match.start(), match.end()))
    return ranges


def _formulas(text: str, literal_ranges: list[tuple[int, int]] | None = None):
    """数学段范围列表（对象带 start/end/formula 字段）；尊重字面区。"""
    value = str(text or "")
    literal = list(literal_ranges or [])
    found = []
    pattern = re.compile(r"\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]")
    for match in pattern.finditer(value):
        if any(a <= match.start() < b for a, b in literal):
            continue
        found.append(type("F", (), {"start": match.start(), "end": match.end(),
                                    "formula": match.group(0)})())
    return found


def image_reference_spans(text: str, *, local_only: bool = False, tex_comments: bool = False) -> list[str]:
    return [m.group(1) or m.group(2) for m in _IMAGE_RE.finditer(str(text or ""))]


def _split_choice_items(body: str, *, keep_empty: bool = False) -> tuple[str, ...]:
    items = re.split(r"\\item(?![A-Za-z@])", str(body or ""))
    values = [item.strip() for item in items[1:]]
    return tuple(values) if keep_empty else tuple(v for v in values if v)


def normalize_subquestions_double_newlines(text: str) -> str:
    value = str(text or "").strip()
    return re.sub(r"(?<!\n)(?=[（(](?:[1-9]|10|Ⅰ|Ⅱ|Ⅲ|Ⅳ|Ⅴ|[i]{1,3}|iv|v)[）)])",
                  "\n\n", value)


# ------------------------------------------------- MathBank import_integrity 移植
def _without_number(text: str) -> str:
    value = str(text or "").strip()
    head = _NUMBER.match(value)
    return value[head.end():].strip() if head else value


def _parts(text: str):
    if not text or len(text) > 16000 or not _PART.search(text):
        return []
    literal = markdown_literal_ranges(text)
    protected = literal + [(f.start, f.end) for f in _formulas(text, literal_ranges=literal)]
    return [m for m in _PART.finditer(text)
            if not any(left <= m.start(1) < right for left, right in protected)]


def _number(match) -> int:
    raw = match.group(1) or match.group(2) or match.group(3)
    return int(raw) if raw and raw.isdigit() else _ROMAN[raw]


def _units(text: str):
    """仅识别末尾唯一的 choices 选项表，或连续显式小问；其余一律不认。"""
    if not text or len(text) > 16000 or markdown_literal_ranges(text, include_links=False):
        return None
    if r"\begin{choices}" in text:
        if text.count(r"\begin{choices}") != 1 or text.count(r"\end{choices}") != 1:
            return None
        match = _CHOICES.search(text)
        if not match or text[match.end():].strip() or not match[1].lstrip().startswith(r"\item"):
            return None
        values = _split_choice_items(match[1], keep_empty=True)
        if not 1 <= len(values) <= 8:
            return None
        return "options", text[:match.start()].strip(), tuple(v.strip() for v in values)
    labels = list(_LABEL.finditer(text))
    if 2 <= len(labels) <= 8 and not any(x in text for x in (r"\begin{", r"\end{")):
        letters = [(m[1] or m[2]) for m in labels]
        formulas = _formulas(text)
        if (letters == sorted(set(letters)) and letters[-1] <= "D"
                and not any(f.start <= m.start() < f.end for f in formulas for m in labels)):
            bounds = [m.start() for m in labels] + [len(text)]
            values = tuple(text[m.end():bounds[i + 1]].strip() for i, m in enumerate(labels))
            return "options", text[:bounds[0]].strip(), values
    parts = _parts(text)
    if not 1 <= len(parts) <= 9:
        return None
    starts = [m.start() for m in parts] + [len(text)]
    return "subparts", text[:starts[0]].strip(), tuple(text[a:b].strip() for a, b in zip(starts, starts[1:]))


def structural_gap(source: str, output: str):
    """Reject demonstrable loss. A different list style alone is inconclusive."""
    if not source or len(source) > 16000 or len(output) > 16000:
        return None
    expected = _units(source)
    if not expected:
        return None
    kind, prefix, units = expected
    actual = _units(output)
    if kind == "options":
        if len(units) != 4 or not all(units):
            return None
        if actual and actual[0] == kind:
            if len(actual[2]) != 4 or not all(actual[2]):
                return kind
        elif not re.search(r"(?m)^[ \t]*(?:[（(]?[A-D][）).．、]|\\choice\b)", output):
            return kind
    else:
        numbers = [_number(m) for m in _parts(source)]
        if len(numbers) < 2 or numbers != list(range(1, len(numbers) + 1)):
            return None
        visible = [_number(m) for m in _parts(output)]
        if visible and visible != numbers:
            flat = re.sub(r"(?<!\n)(?=[（(](?:[1-9]|[ⅠⅡⅢⅣⅤ]|I{1,3}|IV|V)[）)])", "\n", output)
            if [_number(m) for m in _parts(flat)] != numbers:
                return kind
        if not visible and output.strip() == _without_number(prefix):
            return kind
    return None


def _omitted_unit(original: str, current: str) -> bool:
    """Restore one whole omitted unit. Never patch a changed unit by similarity."""
    if (not isinstance(current, str) or _UNSAFE.search(original) or _UNSAFE.search(current)
            or re.search(r"\\(?:input|include|write|openout|def|newcommand)\b", original)):
        return False
    before, after = _units(original), _units(current)
    if not before or not after or before[0] != after[0] or len(before[1]) < 8:
        return False
    units, kept = before[2], after[2]
    if len(units) != len(kept) + 1 or not all(units) or not all(kept):
        return False
    if before[0] == "options":
        # 九章适配：回填校验会把题干多余空白归一，前缀按去空白后比较（仍是逐字同文）。
        if (re.sub(r"\s+", "", before[1]) != re.sub(r"\s+", "", after[1])
                or len(units) != 4 or not all(units)
                or re.search(r"\\item\s*\[", original + current)):
            return False
        omitted = [i for i in range(4) if units[:i] + units[i + 1:] == kept]
        if len(omitted) != 1:
            return False
        if original.count(r"\item") == 4:
            if current.count(r"\item") == 3:
                return True
            letters = "".join(m[1] or m[2] for m in _LABEL.finditer(current))
            return letters == "ABCD".replace("ABCD"[omitted[0]], "")
        # 九章扩展：普通 Markdown 选项（A. … D. 四行，无 \\item）同样按有序见证唯一补回。
        before_labels = [(m[1] or m[2]) for m in _LABEL.finditer(original)]
        after_labels = [(m[1] or m[2]) for m in _LABEL.finditer(current)]
        if before_labels != list("ABCD") or current.count(r"\item"):
            return False
        return after_labels == list("ABCD".replace("ABCD"[omitted[0]], ""))
    starts = [m.start() for m in _parts(original)] + [len(original)]
    witnesses = 0
    for a, b in zip(starts, starts[1:]):
        residual = (original[:a] + original[b:]).strip()
        if residual == current.strip():
            witnesses += 1
        elif (normalize_subquestions_double_newlines(residual) == current.strip()
              and [f.formula for f in _formulas(residual)] == [f.formula for f in _formulas(current)]):
            witnesses += 1
    return witnesses == 1


def _mentions_missing_figure(content: str) -> bool:
    if not _FIGURE.search(content) or image_reference_spans(content):
        return False
    if any(t in content for t in (r"\begin{tikzpicture}", r"\includegraphics", "插图待补", "<svg")):
        return False
    literal = markdown_literal_ranges(content)
    protected = literal + [(f.start, f.end) for f in _formulas(content, literal_ranges=literal)]
    return any(not any(a <= m.start() < b for a, b in protected) for m in _FIGURE.finditer(content))


# ---------------------------------------------------------------- 九章接入入口
def render_record_body(record: dict[str, Any]) -> str:
    """回填记录 → 与原文可比的正文（题干 + A. B. C. D. 选项行）。"""
    lines = [str(record.get("stem") or "").strip()]
    if str(record.get("type") or "") in ("single_choice", "multiple_choice"):
        for option in record.get("options") or []:
            if isinstance(option, dict):
                lines.append("%s. %s" % (option.get("key") or "",
                                         str(option.get("content") or "").strip()))
    return "\n".join(line for line in lines if line).strip()


def source_option_keys(block: str) -> list[str]:
    """原文题块里顺序完整的选项标号（A、B、C… 从 A 起连续才算数）。"""
    text = str(block or "")
    best: list[str] = []
    for pattern in (_LINE_OPT_RE, _INLINE_OPT_RE):
        keys: list[str] = []
        for match in pattern.finditer(text):
            letter = match.group(1)
            if not keys:
                if letter == "A":
                    keys.append("A")
                continue
            expected = chr(ord(keys[-1]) + 1)
            if letter == expected:
                keys.append(letter)
            elif letter in keys:
                continue
            else:
                break
        # 行首模式先认出 A、B 就返回会漏掉同一行后半截的 C、D（混合排版）：
        # 两种模式都扫，取更完整的那个。
        if len(keys) > len(best):
            best = keys
    return best if len(best) >= 2 else []


def _subparts_any(text: str) -> set[int]:
    found = {int(match.group(1)) for match in _SUBPART_ANY_RE.finditer(str(text or ""))}
    if not found or 1 not in found:
        return set()
    top = max(found)
    return found if len(found) >= 2 and found >= set(range(1, top + 1)) else set()


def review(record: dict[str, Any], number: int, source_block: str
           ) -> tuple[list[str], list[str]]:
    """单题对照原文块复核，返回 (拒收问题, 提示)。可用有序证据唯一证明时补回原文。"""
    problems: list[str] = []
    notes: list[str] = []
    block = str(source_block or "")
    if not block.strip():
        return problems, notes
    original = _without_number(block)
    current = render_record_body(record)
    gap = structural_gap(original, current)
    if gap and _omitted_unit(original, current):
        restored = ""
        if gap == "options":
            units = _units(original)
            labels = [(m[1] or m[2]) for m in _LABEL.finditer(original)]
            if (units and units[0] == "options" and len(units[2]) == 4
                    and all(units[2]) and labels[:4] == list("ABCD")):
                record["options"] = [{"key": key, "content": text}
                                     for key, text in zip(labels[:4], units[2])]
                restored = "选项"
        elif gap == "subparts":
            record["stem"] = original.strip()
            restored = "小问"
        if restored:
            current = render_record_body(record)
            gap = structural_gap(original, current)
            notes.append("按原文补回整段漏掉的%s（有序证据唯一）" % restored)
    if gap:
        problems.append("选项或小问与原文的完整编号不对应（缺 %s）" % gap)
    # 九章扩展：原文小问标号齐全、回填题干却丢了标号时也算缺（MathBank 原版更保守）。
    expected_parts = _subparts_any(block)
    if expected_parts:
        got_parts = _subparts_any(str(record.get("stem") or ""))
        missing = sorted(expected_parts - got_parts)
        if missing:
            problems.append("题干漏小问：%s" % "、".join("(%d)" % n for n in missing))
    final_type = str(record.get("type") or "")
    if final_type in ("single_choice", "multiple_choice"):
        expected_keys = source_option_keys(block)
        got = {str(row.get("key") or "").upper() for row in (record.get("options") or [])
               if isinstance(row, dict)}
        if expected_keys:
            missing_keys = [key for key in expected_keys if key not in got]
            if missing_keys:
                problems.append("选项不完整：原文有 %s，缺 %s"
                                % ("".join(expected_keys), "".join(missing_keys)))
            extra_keys = sorted(key for key in got if key not in expected_keys)
            if extra_keys:
                problems.append("选项多出原文没有的标号：%s" % "".join(extra_keys))
    if _mentions_missing_figure(current):
        notes.append("题干提到配图，但未找到题干中的图片，请检查选页范围和原图")
    return problems, notes


# ------------------------------- MathBank import_integrity：字段绑定 / 答案错位移植
@dataclass(frozen=True)
class FieldEvidence:
    number: int
    start: int
    end: int
    text: str


def _validated_fields(source: str, records: list[dict[str, Any]], size: int
                      ) -> dict[tuple[int, str], FieldEvidence]:
    """MathBank ``_validated_fields`` 移植：校验 source_matches 偏移与原文逐字一致、唯一有序。"""
    rows = []
    for m in records or []:
        if not isinstance(m, dict):
            continue
        i, field, n, a, b = (m.get(k) for k in ("question_index", "field", "source_number",
                                                "source_start", "source_end"))
        if (field not in ("content", "answer_markdown")
                or any(type(v) is not int for v in (i, n, a, b))
                or not 0 <= i < size or not 0 < n <= 999 or not 0 <= a < b <= len(source)
                or b - a > 16000 or source[a:b] != m.get("source_excerpt")):
            continue
        rows.append((i, field, FieldEvidence(n, a, b, source[a:b])))
    ids = Counter((i, f) for i, f, _ in rows)
    owners = Counter((f, r.number) for _, f, r in rows)
    ordered = sorted(rows, key=lambda row: row[2].start)
    fields: dict[tuple[int, str], FieldEvidence] = {}
    right = 0
    for j, (i, f, r) in enumerate(ordered):
        previous, right = right, max(right, r.end)
        if (ids[i, f] != 1 or owners[f, r.number] != 1 or r.start < previous
                or (j + 1 < len(ordered) and ordered[j + 1][2].start < r.end)):
            continue
        if f == "content":
            head = _NUMBER.match(r.text.lstrip())
            if not head or _number(head) != r.number:
                continue
        fields[i, f] = r
    return fields


def _canonical_answer(text: Any) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).strip()
    value = re.sub(r"^\s*(?:【\s*答案\s*】|答案\s*[:：])\s*", "", value)
    return re.sub(r"\s+", "", value)


def _answer_permutation(fields: dict[tuple[int, str], FieldEvidence],
                        questions: list[dict[str, Any]]) -> dict[int, int]:
    """MathBank ``_answer_permutation`` 移植：完整循环的唯一字面答案交叉对应才报。"""
    origins: dict[int, str] = {}
    for (i, field), answer in fields.items():
        stem = fields.get((i, "content"))
        if field != "answer_markdown" or not stem or stem.number != answer.number:
            continue
        value = _canonical_answer(answer.text)
        if 8 <= len(value) <= 12000:
            origins[i] = value
    values = [_canonical_answer(compose_card(question).get("answer_markdown")) for question in questions]
    printed, returned = Counter(origins.values()), Counter(values)
    owners = {value: i for i, value in origins.items()
              if printed[value] == returned[value] == 1}
    moved = {i: owners[values[i]] for i in origins
             if i < len(values) and values[i] in owners and values[i] != origins[i]}
    if 2 <= len(moved) <= 6 and set(moved) == set(moved.values()):
        return moved
    return {}


def _source_answer_list(fields: dict[tuple[int, str], FieldEvidence]) -> dict[int, str]:
    """原文有独立答案段的题：题号 → 原文字面答案（去空白）。"""
    listed: dict[int, str] = {}
    for (i, field), item in fields.items():
        if field != "answer_markdown":
            continue
        stem = fields.get((i, "content"))
        if stem and stem.number == item.number:
            listed[i] = _canonical_answer(item.text)
    return listed


# ---------------------------------- MathBank 整题漏题自动补回（按原文逐字重建）
_RESTORE_UNSAFE = re.compile(r"无法辨认|无法识别|待核对|待复核|\ufffd|\[无法")


def match_question_head(block: str, number: int) -> bool:
    head = _NUMBER.match(str(block or "").lstrip())
    try:
        return bool(head) and _number(head) == int(number)
    except Exception:  # noqa: BLE001 - 题头解析失败按不匹配处理
        return False


def restore_whole_question(block: str, number: int, section_kind: Any = None,
                           entry: Any = None) -> dict[str, Any] | None:
    """AI 整题漏回填时按原文题块逐字重建记录；条件不满足返回 None（不猜补）。"""
    text = str(block or "")
    if not text.strip() or len(text) > 12000:
        return None
    if not match_question_head(text, number):
        # 片段带了上一行大节标题（如 "## 四、解答题"）：从本题题头那一行起算。
        lines = text.split("\n")
        found = -1
        for index, line in enumerate(lines):
            if match_question_head(line, number):
                found = index
                break
        if found < 0:
            return None
        text = "\n".join(lines[found:])
    body = _without_number(text)
    if len(body) < 6 or _RESTORE_UNSAFE.search(body):
        return None
    units = _units(body)
    options: list[dict[str, str]] = []
    if units and units[0] == "options":
        labels = [(m[1] or m[2]) for m in _LABEL.finditer(body)]
        values = list(units[2])
        if len(labels) != len(values) or not 2 <= len(values) <= 8 or not all(values):
            return None
        stem = units[1]
        options = [{"key": key, "content": value} for key, value in zip(labels, values)]
    elif units and units[0] == "subparts":
        stem = body.strip()
    else:
        stem = body.strip()
    if not stem:
        return None
    kind = str(section_kind or "").strip()
    if kind not in ("single_choice", "multiple_choice", "fill_blank", "solution", "proof"):
        kind = ""
    if not kind:
        kind = "single_choice" if options else "solution"
    if kind in ("single_choice", "multiple_choice") and not options:
        return None
    answer = str(getattr(entry, "answer", "") or "").strip() if entry is not None else ""
    solution = str(getattr(entry, "solution", "") or "").strip() if entry is not None else ""
    if kind in ("single_choice", "multiple_choice") and answer:
        if re.fullmatch(r"[A-Ha-h\s,，、;；]+", answer):
            answer = "".join(dict.fromkeys(re.sub(r"[^A-H]", "", answer.upper())))
        else:
            # 答案区解析常把选项字母和后面解析粘在一起（"AC $z^2-..."）：只取开头字母串。
            lead = re.match(r"^[ \t]*([A-Ha-h]{1,8})(?![A-Za-z])", answer)
            if lead:
                answer = "".join(dict.fromkeys(lead.group(1).upper()))
    return {
        "question_no": int(number), "type": kind, "stem": stem, "options": options,
        "answer": answer, "solution": solution, "difficulty": "L3",
        "module_code": "", "source_whole_restored": True,
    }


# ------------------------------------------- MathBank content_locks 整卷对账移植
def compose_card(record: dict[str, Any]) -> dict[str, Any]:
    """九章回填记录 → MathBank reconcile 需要的题卡（content / answer_markdown）。"""
    answer = str(record.get("answer") or "").strip()
    solution = str(record.get("solution") or "").strip()
    answer_markdown = answer
    if solution:
        answer_markdown = (answer + "\n\n" + solution).strip() if answer else solution
    return {"content": render_record_body(record), "answer_markdown": answer_markdown}


def reconcile_records(source: str, records: dict[int, dict[str, Any]]
                      ) -> dict[str, Any]:
    """用 MathBank 移植的公式锁 + 源文对账，把整卷记录绑定回原文位置。

    返回每题的 content/answer 是否唯一匹配、原文偏移与整卷公式锁汇总；
    任何失败只返回空证据，绝不抛给回填主流程。
    """
    from ..reference import content_locks as locks_api

    text = str(source or "")
    numbers = sorted(int(no) for no in records)
    result: dict[str, Any] = {"matched": {}, "unmatched_numbers": [],
                              "summary": {}, "warnings": []}
    if not text.strip() or not numbers:
        return result
    try:
        _locked, locks = locks_api.lock_visible_math(text, "JZO")
        cards = [compose_card(records[no]) for no in numbers]
        report = locks_api.reconcile_visible_math(cards, locks, text, tex_comments=False)
    except Exception as exc:  # noqa: BLE001 - 参考实现异常绝不打断回填
        result["warnings"].append("源文公式对账未执行：%s" % str(exc)[:160])
        return result
    by_index: dict[int, dict[str, Any]] = {index: {} for index in range(len(numbers))}
    for match in report.get("source_matches") or []:
        index = match.get("question_index")
        if not isinstance(index, int) or index not in by_index:
            continue
        slot = by_index[index].setdefault(match.get("field") or "", match)
        if match.get("source_number"):
            by_index[index]["source_number"] = match["source_number"]
    for index, no in enumerate(numbers):
        content = by_index[index].get("content")
        answer = by_index[index].get("answer_markdown")
        if content is None:
            result["unmatched_numbers"].append(no)
            continue
        result["matched"][no] = {
            "source_number": by_index[index].get("source_number"),
            "source_start": int(content.get("source_start") or 0),
            "source_end": int(content.get("source_end") or 0),
            "answer_matched": answer is not None,
        }
    # 拆前原文清单（MathBank ImportIntegrity.__init__ 的 inventory 口径）：
    # 独立于模型清点原文里唯一题号的题干条数、选项数、小问数、图片数，再与回填结果对账。
    inventory: list[dict[str, Any]] = []
    try:
        parts = locks_api._source_parts(text, locks, excluded_literal_ranges=())
        stems = [part for part in parts if part.field == "content" and part.number]
        counts = Counter(part.number for part in stems)
        for part in stems:
            body = _without_number(part.text)
            if counts[part.number] != 1 or len(body) < 6:
                continue
            units = _units(body)
            inventory.append({
                "number": int(part.number),
                "choices": len(units[2]) if units and units[0] == "options" else 0,
                "subparts": len(units[2]) if units and units[0] == "subparts" else 0,
                "images": len(image_reference_spans(body)),
                "source_start": int(part.source_start),
                "source_end": int(part.source_end),
            })
    except Exception:  # noqa: BLE001 - 清单统计失败不影响主对账
        inventory = []
    gaps: list[str] = []
    if inventory:
        expected_numbers = {int(row["number"]) for row in inventory}
        missing_numbers = sorted(expected_numbers - set(numbers))
        extra_numbers = sorted(set(numbers) - expected_numbers)
        if missing_numbers:
            gaps.append("原文清单有 %d 道题未出现在回填结果：第 %s 题"
                        % (len(missing_numbers), "、".join(str(n) for n in missing_numbers)))
        if extra_numbers:
            gaps.append("回填结果有 %d 道题不在原文题号清单：第 %s 题"
                        % (len(extra_numbers), "、".join(str(n) for n in extra_numbers)))
        by_number = {int(row["number"]): row for row in inventory}
        for no in sorted(set(numbers) & expected_numbers):
            row = by_number[no]
            record = records.get(no) or {}
            if row["choices"] and str(record.get("type") or "") in ("single_choice", "multiple_choice"):
                got = len([item for item in (record.get("options") or []) if isinstance(item, dict)])
                if got != row["choices"]:
                    gaps.append("第 %d 题选项数 %d 与原文清单 %d 不一致" % (no, got, row["choices"]))
            if row["subparts"]:
                got_parts = len(_subparts_any(str(record.get("stem") or "")))
                if got_parts != row["subparts"]:
                    gaps.append("第 %d 题小问数 %d 与原文清单 %d 不一致"
                                % (no, got_parts, row["subparts"]))
            if row["images"]:
                body = render_record_body(record)
                if len(image_reference_spans(body)) < row["images"]:
                    gaps.append("第 %d 题图片引用少于原文清单（%d < %d）"
                                % (no, len(image_reference_spans(body)), row["images"]))
    # 字段绑定（MathBank _validated_fields）＋答案交叉错位检测（_answer_permutation）。
    source_matches = list(report.get("source_matches") or [])
    fields = _validated_fields(text, source_matches, len(cards))
    bound = {i: f for (i, f) in fields if f == "content"}
    transposed = _answer_permutation(fields, cards)
    answer_orders: dict[int, int] = {}
    for i, j in transposed.items():
        no = numbers[i]
        other = numbers[j]
        answer_orders[no] = other
        record = records.get(no)
        if isinstance(record, dict):
            record["answer_order_suspect"] = other
        gaps.append("第 %d 题答案疑似与第 %d 题交叉对应（整组循环），请核对题号与解析"
                    % (no, other))
    source_answers = _source_answer_list(fields)
    for i, original in source_answers.items():
        if i >= len(numbers) or not original:
            continue
        no = numbers[i]
        record = records.get(no) or {}
        given = _canonical_answer(compose_card(record).get("answer_markdown"))
        if not given:
            gaps.append("第 %d 题原文有独立答案/解析，但回填答案与解析为空" % no)
    result["answer_orders"] = answer_orders
    result["validated_fields"] = sorted("%s:%s" % (numbers[i], f) for i, f in fields)
    result["inventory"] = inventory
    result["inventory_gaps"] = gaps
    result["warnings"].extend(gaps)
    summary = {key: int(report.get(key) or 0) for key in (
        "math_locks_created", "math_locks_restored", "math_locks_overwritten",
        "math_locks_missing", "math_locks_duplicated")}
    summary["matched"] = len(result["matched"])
    summary["questions"] = len(numbers)
    summary["inventory_stems"] = len(inventory)
    summary["inventory_gaps"] = len(gaps)
    summary["validated_fields"] = len(fields)
    summary["answer_orders"] = len(answer_orders)
    summary["unmatched_source"] = len(report.get("unmatched_source") or [])
    result["summary"] = summary
    if any(summary[key] for key in ("math_locks_overwritten", "math_locks_missing",
                                    "math_locks_duplicated")):
        result["warnings"].append(
            "公式定位标记异常（缺 %d / 重 %d / 改 %d），回填公式需对照原卷核对"
            % (summary["math_locks_missing"], summary["math_locks_duplicated"],
               summary["math_locks_overwritten"]))
    if summary["unmatched_source"]:
        result["warnings"].append(
            "原文有 %d 段未被任何题目覆盖，可能漏题或答案区未对应" % summary["unmatched_source"])
    return result


__all__ = ["review", "render_record_body", "source_option_keys", "structural_gap",
           "_units", "_omitted_unit", "_mentions_missing_figure",
           "reconcile_records", "compose_card", "FieldEvidence",
           "_validated_fields", "_answer_permutation", "restore_whole_question",
           "match_question_head"]
