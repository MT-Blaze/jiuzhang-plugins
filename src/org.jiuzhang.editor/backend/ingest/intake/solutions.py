"""答案区割尾与解析：只照抄原卷印出来的答案与解析，绝不计算、绝不补写。

一套卷「前面是题、后面是答案」时，答案区从「参考答案与试题解析」这类标题开始。
``split_tail`` 把题面段与附录段劈开；``parse`` 从附录里读两样东西：速查表
（题号 → 字母/填空值）与逐题块（【答案】【分析】【解答】【点评】）。
纯函数：无 IO、无网络、不调用任何模型；认不出就留空，绝不猜。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..answer_lines import split_answer_line
from . import question_head
from . import tables as intake_tables
from .ownership import merged_problem

__all__ = ["AnswerEntry", "find_tail", "parse", "split_tail"]

# 答案区标题（长词优先，避免「答案与解析」先被「答案」截短）。
_TAIL_TITLES = ("参考答案与试题解析", "参考答案及解析", "答案与解析",
                "试题解析", "参考答案", "答案")
_TITLE_MAX_REST = 12
_MARKER_STRIP = re.compile(r"^[\s#*]+")
# 标题后缀允许「（解析版）」这类短括号说明；「答案：x=1」不算标题。
_WRAPPED_REST = re.compile(r"^[（(【\[][^）)】\]]{0,10}[）)】\]]$")

_FW = str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨａｂｃｄｅｆｇｈ",
                    "0123456789ABCDEFGHabcdefgh")
# 速查表到此为止：解析块头与解答正文都不再当速查表看。
_STOP_RE = re.compile(r"【(?:分析|解答|点评|答案|详解|解析)】")
_SECTION_RE = re.compile(
    r"^\s*[一二三四五六七八九十]{1,2}\s*[、.．]\s*"
    r"(单项选择题|多项选择题|不定项选择题|单选题|多选题|选择题|填空题|解答题|证明题)"
    r"(?![\u4e00-\u9fff])")
# 段标题 → 题型：速查表与逐题块都靠它知道答案该按哪种题回填。
_KINDS = {"单项选择题": "choice", "多项选择题": "choice",
          "不定项选择题": "choice", "单选题": "choice", "多选题": "choice",
          "选择题": "choice", "填空题": "fill", "解答题": "solution",
          "证明题": "solution"}
_RANGE_RE = re.compile(
    r"(\d{1,2})\s*[—–\-－~～]+\s*(\d{1,2})\s*[.．、:：]?\s*([A-H]{1,12})")
_SINGLE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:[、.．:：]\s*|\s+)([A-H]{1,8})(?![A-Za-z0-9])")
_FILL_HEAD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[、.．:：]")
_NUMBER_TOKEN_RE = re.compile(r"\d{1,3}")
_ANSWER_TOKEN_RE = re.compile(r"^[A-H]{1,8}$")
_QUICK_LINE_MAX = 60
_MAX_BLOCK_NO = 99
# 逐题块正文里的题号行带「（5 分）/求/已知」这类题面特征；速查表到此为止。
_QUESTION_HINT_RE = re.compile(r"[（(]|分\s*[)）]|求|已知|计算|证明|判断|如图|下列")
_CJK_RE = re.compile(r"[\u3400-\u9fff]")

# 逐题块块头：容忍「（多选）9．」前缀；块内分数、得分点里的「2 ．」不算新题。
# 题号后不能紧跟数字：「1.25×1013」「0.1」是解析里的数，不是题号（B-009 会因此
# 凭空多出 0、1 两题并截断 2-8）。也认题号后空格分隔的写法（带上下文守卫）。
_BLOCK_HEAD = re.compile(
    r"^\s*(?:[（(]\s*(?:多选|单选)\s*[)）])?\s*(\d{1,2})\s*"
    r"(?:[.．、:：。](?!\d)|\s+" + question_head.SPACE_GUARD + r")")
# 无标记解答块块首只有一层题号前缀（「15．」「（多选）9、」「20 已知…」），剥掉后正文照抄。
_BLOCK_PREFIX = re.compile(
    r"^\s*(?:[（(]\s*(?:多选|单选)\s*[)）])?\s*\d{1,2}\s*"
    r"(?:[.．、:：。]\s*|\s+)")
_SCORE_HINT_RE = re.compile(r"\d+\s*分\s*[)）]")
_MARK_RE = re.compile(r"【(答案|分析|解析|解答|点评|详解)】")
# 整卷解析段的独立标题：B-005 答案册先印速查表，再「【解析】」从 1 重排逐题详解。
# 只有紧跟其后的「1.」才认作重排起点，题块内部的【解析】标记不受影响。
_ANALYSIS_HEAD_RE = re.compile(r"^【(?:解析|详解)】$")
# 只有简要答案的答案页标题（如「## 10月月考答案」）：没有【解析】【详解】这类
# 讲解标记时，解答题后面的无标记块是答案原文，不是解析过程；不能当成解析吞掉。
_BRIEF_TITLE_RE = re.compile(r"^\s*#{1,6}\s+[^\n]{0,40}答案\s*$")
_IMAGE_LINE_RE = re.compile(r"^[ \t]*!\[[^\]]*\]\([^)]*\)[ \t]*$", re.M)
_TRAIL_PUNCT = " 　\t．。.,，；;：:"


@dataclass(frozen=True)
class AnswerEntry:
    """答案区里第 ``no`` 题的一条记录；答案与解析都可能是空串（原卷没印）。

    ``from_section`` 表示题型是从「三、填空题 / 四、解答题」这类分节标题读到的；
    只有这种有卷面证据的 fill 才能把识别成解答题的文档改判成填空题。
    """

    no: int
    answer: str = ""
    solution: str = ""
    kind: str = ""
    from_section: bool = False
    answer_only: bool = False


def _clean_title(line: str) -> str:
    return _MARKER_STRIP.sub("", str(line or "").strip()).strip()


def _title_of(line: str) -> bool:
    cleaned = _clean_title(line)
    if not cleaned or len(cleaned) > len(max(_TAIL_TITLES, key=len)) + _TITLE_MAX_REST:
        return False
    for title in _TAIL_TITLES:
        if not cleaned.startswith(title):
            continue
        rest = cleaned[len(title):].strip()
        if rest and not _WRAPPED_REST.match(rest):
            return False
        return True
    return False


def split_tail(text: str) -> tuple[str, str]:
    """文本 → (题面段, 答案区段)；答案标题取**最后一次**出现，找不到就整段当题面。"""
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cut = -1
    for index, line in enumerate(lines):
        if _title_of(line):
            cut = index
    if cut < 0:
        return "\n".join(lines), ""
    return "\n".join(lines[:cut]), "\n".join(lines[cut + 1:]).strip()


def find_tail(text: str) -> str:
    """只要答案区段（``split_tail`` 的后半段）。"""
    return split_tail(text)[1]


def _lines(data) -> list[str]:
    if isinstance(data, str):
        return data.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [str(line or "").replace("\r", "") for line in data or []]


def _norm_answer(value: str) -> str:
    text = str(value or "").translate(_FW).strip(_TRAIL_PUNCT)
    return re.sub(r"\s+", "", text).upper()


def _add_choice(entries: dict[int, AnswerEntry], no: int, keys: str,
                kind: str = "", from_section: bool = False) -> None:
    letters = [ch for ch in keys.translate(_FW).upper() if "A" <= ch <= "H"]
    if not letters or no < 1 or no in entries:
        return
    entries[no] = AnswerEntry(no, "".join(letters), "", kind or "choice",
                              from_section)


def _scan_line(line: str, entries: dict[int, AnswerEntry], kind: str = "",
               from_section: bool = False) -> None:
    """一行速查表：先拆范围式，再拆单题式，最后拆「12、1」这种填空式。"""
    text = line.translate(_FW)
    mask = list(text)

    def blank(start: int, stop: int) -> None:
        for pos in range(start, stop):
            mask[pos] = " "

    for match in _RANGE_RE.finditer(text):
        start, stop, letters = int(match.group(1)), int(match.group(2)), match.group(3)
        for offset in range(stop - start + 1):
            if offset < len(letters):
                _add_choice(entries, start + offset, letters[offset], kind,
                            from_section)
        blank(match.start(), match.end())

    rest = "".join(mask)
    mask = list(rest)
    for match in _SINGLE_RE.finditer(rest):
        _add_choice(entries, int(match.group(1)), match.group(2), kind,
                    from_section)
        blank(match.start(), match.end())

    rest = "".join(mask)
    heads = list(_FILL_HEAD_RE.finditer(rest))
    for order, match in enumerate(heads):
        stop = heads[order + 1].start() if order + 1 < len(heads) else len(rest)
        value = rest[match.end():stop].strip(_TRAIL_PUNCT)
        no = int(match.group(1))
        # 题号从 1 起；「0.1」这类小数不是速查表的第 0 题。
        if no < 1:
            continue
        # 以汉字开头且较长/带题面特征的是题干正文（逐题块块头），不是填空题
        # 答案；但「必要不充分」这类短结论词是合法填空题答案。
        if (value and _CJK_RE.match(value[0])
                and (len(value) > 10 or _QUESTION_HINT_RE.search(value))):
            continue
        if no not in entries:
            entries[no] = AnswerEntry(no, value, "", kind or "fill",
                                      from_section)


def _table_pair(lines: list[str], index: int,
                entries: dict[int, AnswerEntry], kind: str = "",
                from_section: bool = False) -> int:
    """「题号 1 2 3…」＋下一行「答案 B B B…」两行一对；多出的题号留空。"""
    numbers = [int(token) for token in _NUMBER_TOKEN_RE.findall(lines[index])]
    cursor = index + 1
    while cursor < len(lines) and not lines[cursor].strip():
        cursor += 1
    if cursor >= len(lines):
        return index + 1
    answer_line = _clean_title(lines[cursor])
    if not answer_line.startswith("答案"):
        return index + 1
    tokens = []
    for token in answer_line[len("答案"):].translate(_FW).split():
        if _ANSWER_TOKEN_RE.match(token.upper()):
            tokens.append(token.upper())
        elif tokens:
            break
    for order, no in enumerate(numbers):
        if no in entries:
            continue
        answer = tokens[order] if order < len(tokens) else ""
        entries[no] = AnswerEntry(no, answer, "", kind or "choice",
                                  from_section)
    return cursor + 1


_HTML_TABLE_RE = re.compile(r"<table\b[^>]*>([\s\S]*?)</table\s*>", re.I)
_CHOICE_CELL_RE = re.compile(r"^[A-H]{1,8}$")


def _table_answer_pairs(rows: list[list[str]]) -> list[tuple[int, str]]:
    """HTML 答案表 → [(题号, 答案)]；支持横向「题号行+答案行」与纵向「题号|答案」。

    MinerU 常把答案速查表吐成 ``<table><tr><td>1</td>…</tr><tr><td>B</td>…</tr></table>``，
    与纯文本速查表内容相同、只是版式不同；这里只拆结构，不猜题号。
    """
    cleaned = [[str(cell or "").strip() for cell in row]
               for row in (rows or []) if row]
    if not cleaned:
        return []
    # 纵向：每行至少两格，首格题号、次格答案（可带「题号/答案」表头行）。
    if len(cleaned) >= 2 and all(len(row) >= 2 for row in cleaned):
        vertical: list[tuple[int, str]] = []
        for row in cleaned:
            head = row[0].translate(_FW).strip(" .．、:：")
            if head in ("题号", "答案", "选项", "题"):
                continue
            token = head.lstrip("#")
            if not token.isdigit():
                vertical = []
                break
            value = row[1].strip()
            if value:
                vertical.append((int(token), value))
        if vertical:
            return vertical
    # 横向：题号行后面紧邻的一行是同一列的答案。
    pairs: list[tuple[int, str]] = []
    index = 0
    while index + 1 < len(cleaned):
        head_row = cleaned[index]
        numbers: list[int] = []
        for cell in head_row:
            token = cell.translate(_FW).strip(" .．、:：").lstrip("#")
            if token.isdigit():
                numbers.append(int(token))
            elif token in ("题号", "答案", "选项", "题"):
                continue
            else:
                numbers = []
                break
        if not numbers:
            index += 1
            continue
        value_row = list(cleaned[index + 1])
        if value_row:
            first = value_row[0].translate(_FW).strip(" .．、:：")
            if first in ("答案", "选项", "题号", "题"):
                value_row = value_row[1:]
        for offset, number in enumerate(numbers):
            value = value_row[offset].strip() if offset < len(value_row) else ""
            if number >= 1 and value:
                pairs.append((number, value))
        index += 2
    return pairs


def _absorb_answer_table(entries: dict[int, AnswerEntry],
                         rows: list[list[str]], kind: str,
                         from_section: bool) -> None:
    """把一张 HTML 答案表并入速查表条目；按当前分节题型写，无分节时按值形态判。"""
    pairs = _table_answer_pairs(rows)
    if not pairs:
        return
    normalized = [value.translate(_FW).strip(_TRAIL_PUNCT).upper()
                  for _number, value in pairs]
    looks_choice = all(_CHOICE_CELL_RE.match(value) for value in normalized)
    resolved = kind or ("choice" if looks_choice else "fill")
    for number, value in pairs:
        if number in entries:
            continue
        text = value.translate(_FW).strip(_TRAIL_PUNCT)
        if resolved == "choice":
            _add_choice(entries, number, text, kind or "choice", from_section)
        elif text:
            entries[number] = AnswerEntry(number, text, "", kind or "fill",
                                          from_section)


_INLINE_ANSWER_HEAD_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*[.．、:：]?\s*(?=【(?:答案|解析|分析|解答|点评|详解)】)")


def _expand_inline_answer_blocks(lines: list[str]) -> list[str]:
    """把一行里并排的多个「13. 【答案】… 14. 【答案】…」拆成各自一行。

    B-017 填空题答案区把 13～16 挤在同一段：``13. 【答案】3 14. 【答案】…``，
    ``_parse_blocks`` 会把它们当成第 13 题的一个块、答案整体并进 13 题。按题号+
    标记位置拆行只拆结构，不改任何答案正文，拆完逐题块与速查表按原口径处理。
    """
    out: list[str] = []
    for line in lines:
        starts = list(_INLINE_ANSWER_HEAD_RE.finditer(line))
        if len(starts) < 2:
            out.append(line)
            continue
        prefix = line[:starts[0].start()].strip()
        if prefix:
            out.append(prefix)
        for position, match in enumerate(starts):
            end = starts[position + 1].start() if position + 1 < len(starts) else len(line)
            piece = line[match.start():end].strip()
            if piece:
                out.append(piece)
    return out


_INLINE_HEAD_START = re.compile(r"^\s*(\d{1,2})\s*[.．、:：]\s*(?!\d)")
_INLINE_HEAD_ANY = re.compile(r"(?<!\d)(\d{1,2})\s*[.．、:：]\s*(?!\d)")
_QUICK_VALUE_BAD = re.compile(
    r"[，。；;：:]|【|解\s*[:：]|已知|求|证明|计算|判断|如图|下列|因为|所以|解得|设")


def _inline_quick_segments(line: str) -> list[tuple[int, str]]:
    """MinerU 压扁的速查行 → [(题号, 答案原文)]：只按 +1 的题号顺序切，不猜。

    ``1. A2. A3. D…`` / ``13. $…$ 14. 必要不充分 15. $…$`` 都在这里还原成
    一题一段；式子里的小数、分数不满足「下一题号 = 当前 + 1」就不会被当题头。
    """
    start = _INLINE_HEAD_START.match(line)
    if start is None:
        return []
    number = int(start.group(1))
    if number < 1 or number > _MAX_BLOCK_NO:
        return []
    segments: list[tuple[int, str]] = []
    cursor = start.end()
    current = number
    while True:
        following = None
        for match in _INLINE_HEAD_ANY.finditer(line, cursor):
            value = int(match.group(1))
            if value == current + 1 and value <= _MAX_BLOCK_NO:
                following = match
                break
        end = following.start() if following else len(line)
        segments.append((current, line[cursor:end].strip(_TRAIL_PUNCT)))
        if following is None:
            break
        current += 1
        cursor = following.end()
    return segments


def _quick_value_ok(value: str) -> bool:
    text = str(value or "").strip(_TRAIL_PUNCT)
    if not text:
        return False
    if re.fullmatch(r"[A-H]{1,8}", text.translate(_FW).upper()):
        return True
    if len(text) > 80 or _QUICK_VALUE_BAD.search(text):
        return False
    return True


def _expand_inline_quick_lines(lines: list[str]) -> list[str]:
    """把被 MinerU 并成一行的一串速查答案拆回每道题一行；认不准的原样保留。"""
    out: list[str] = []
    for line in lines:
        segments = _inline_quick_segments(line)
        if len(segments) >= 2 and all(_quick_value_ok(value)
                                     for _number, value in segments[:-1]):
            for number, value in segments:
                out.append("%d. %s" % (number, value) if value else "%d." % number)
        else:
            out.append(line)
    return out


def _quick_table(lines: list[str], conflicts: list[str] | None) -> dict[int, AnswerEntry]:
    entries: dict[int, AnswerEntry] = {}
    current_kind = ""
    current_sectioned = False
    index = 0
    while index < len(lines):
        raw = lines[index].strip()
        if not raw:
            index += 1
            continue
        if _STOP_RE.search(raw):
            break
        # 分节标题常比 60 字长：先认标题再谈长度截断（否则「一、选择题：本题共…」
        # 会把速查表直接截没）。
        section = _SECTION_RE.match(_clean_title(raw))
        if section:
            if section.group(1) in ("解答题", "证明题"):
                break
            current_kind = _KINDS.get(section.group(1), current_kind)
            current_sectioned = True
            index += 1
            continue
        if "<table" in raw.lower():
            # MinerU 的 HTML 答案表（可能跨多行）：拆成行×格后走同一套答案落表。
            chunks = [raw]
            cursor = index + 1
            while "</table" not in chunks[-1].lower() and cursor < len(lines):
                chunks.append(lines[cursor])
                cursor += 1
            table_text = "\n".join(chunks)
            for table_match in _HTML_TABLE_RE.finditer(table_text):
                _absorb_answer_table(
                    entries, intake_tables._rows_of(table_match.group(1)),
                    current_kind, current_sectioned)
            index = cursor
            continue
        if len(raw) > _QUICK_LINE_MAX:
            # 长行可能是 MinerU 压扁的一行多题答案（13. ... 14.3 15. ...）：
            # 先按顺序题头拆开，逐段都像答案值才扫；拆不开/像题面就按旧口径收尾。
            pieces = split_answer_line(raw)
            values = [re.sub(r"^\s*\d{1,3}\s*[.．、:：]\s*", "", piece)
                      for piece in pieces]
            if (len(pieces) > 1
                    and all(len(piece) <= _QUICK_LINE_MAX for piece in pieces)
                    and all(_quick_value_ok(value) for value in values[:-1])):
                for piece in pieces:
                    _scan_line(piece, entries, current_kind, current_sectioned)
                index += 1
                continue
            break
        starts_math = _BLOCK_PREFIX.sub("", raw, count=1).lstrip().startswith("$")
        if (_BLOCK_HEAD.match(raw) and _QUESTION_HINT_RE.search(raw)
                and (_CJK_RE.search(raw) or "分" in raw or not starts_math)):
            break  # 已经进逐题块正文，速查表收尾；纯公式答案行不算正文
        if _clean_title(raw).startswith("题号"):
            index = _table_pair(lines, index, entries, current_kind,
                                current_sectioned)
            continue
        _scan_line(raw, entries, current_kind, current_sectioned)
        index += 1
    return entries


def _unmarked_answer(body: str, kind: str) -> tuple[str, str]:
    """无【】标记的逐题解析块 → (答案, 解析)。

    只认行首直接写答案的版式（B-052「1. A $\\because$…」「12. $12\\pi cm^2$ 弧长…」）：
    选择题取开头连续的选项字母，填空题取开头一个行内公式；拿不准就留空。
    """
    text = _IMAGE_LINE_RE.sub("", _BLOCK_PREFIX.sub("", str(body or ""), count=1))
    text = text.strip()
    if not text:
        return "", ""
    if kind == "choice":
        match = re.match(r"^([A-H]{1,8})(?![A-Za-z0-9])\s*(.*)$", text, re.S)
        if not match:
            return "", ""
        return match.group(1), match.group(2).strip()
    if kind == "fill":
        match = re.match(r"^(\$\$[^$\n]+\$\$|\$[^$\n]+\$)\s*(.*)$", text, re.S)
        if not match:
            return "", ""
        return match.group(1), match.group(2).strip()
    return "", ""


def _sections_of(body: str, kind: str = "", brief: bool = False) -> tuple[str, str]:
    """逐题块正文 → (答案, 解析)；解析保留【分析】【解答】【点评】原文。

    完全没有【】标记的块：``brief``（简明答案页）整段算答案；有题型证据的
    选择题/填空题按行首答案提取，解答题整段算解析；题型不明时返回空，避免
    速查表「1. B 2. B」被当成逐题块塞进假解析。
    """
    if not _has_marker(body):
        if brief:
            text = _BLOCK_PREFIX.sub("", body, count=1)
            text = _IMAGE_LINE_RE.sub("", text)
            return re.sub(r"\n{3,}", "\n\n", text).strip(), ""
        if kind in ("choice", "fill"):
            return _unmarked_answer(body, kind)
        if kind not in ("solution", "proof"):
            return "", ""
        return "", _BLOCK_PREFIX.sub("", body, count=1).strip()
    parts = _MARK_RE.split(body)
    answer: list[str] = []
    solution: list[str] = []
    for order in range(1, len(parts), 2):
        key, value = parts[order], parts[order + 1].strip()
        if not value:
            continue
        if key == "答案":
            answer.append(value)
        else:
            solution.append(value)
    if not answer:
        lead = _leading_answer(parts[0], kind)
        if lead:
            answer.append(lead)
    return (" ".join(answer).strip(_TRAIL_PUNCT),
            "\n".join(solution).strip())


_LEAD_STEM_CUES = re.compile(
    r"已知|下列|如图|计算|证明|判断|正确的是|解\s*[:：]|因为|所以|解得|求")


def _leading_answer(lead: str, kind: str = "") -> str:
    """【解析】前的块首文字：``1.B 【解析】`` / ``22.（1）…【详解】`` 里的答案。

    有【答案】标记时以标记为准；这里只接「标记前直接写答案」的版式。选择题只认
    纯选项字母；其他题型认短结论（不含题面词、分值说明）。认不准返回空串。
    """
    text = _BLOCK_PREFIX.sub("", str(lead or ""), count=1)
    text = _IMAGE_LINE_RE.sub("", text).strip(_TRAIL_PUNCT).strip()
    if not text or len(text) > 200:
        return ""
    if _SCORE_HINT_RE.search(text) or _LEAD_STEM_CUES.search(text):
        return ""
    if kind == "choice":
        compact = re.sub(r"[\s,，、;；]+", "", text).upper()
        return compact if re.fullmatch(r"[A-H]{1,8}", compact) else ""
    if _CJK_RE.search(text) and len(text) > 40 and "。" in text:
        return ""
    return text


_GLUED_BLOCK_HEAD_RE = re.compile(
    r"([。！？；;])\s*(?=\d{1,2}\s*[.．、]\s*"
    r"(?:[（(][1-9]\d?[)）]|【(?:答案|解析|详解|分析|解答)】|[A-H](?![A-Za-z])|\\?\$))")


def _split_glued_block_heads(lines: list[str]) -> list[str]:
    """句末同行的新题块头（B-036 ``…转型。22.（1）…【详解】``）拆成独立行。"""
    out: list[str] = []
    for line in lines:
        if _GLUED_BLOCK_HEAD_RE.search(line):
            out.extend(part for part in _GLUED_BLOCK_HEAD_RE.sub("\\1\n", line).split("\n"))
        else:
            out.append(line)
    return out


def _has_marker(body: str) -> bool:
    return bool(_MARK_RE.search(body))


def _block_bodies(lines: list[str],
                  max_no: int = _MAX_BLOCK_NO) -> dict[int, tuple[str, str, bool]]:
    """按块头切逐题块 → {题号: (块正文, 块所在段的题型, 题型是否来自分节标题)}。

    块内的分数/得分点不是新题（重复号或非顺号一律当正文）；段标题行先收块再切换
    题型，标题本身不塞进上一题解析。块头必须是行首题头，且 ``larger_unseen``
    只在合法题号范围内（≤ 试卷最大题号或默认 99）起新块，避免解析正文里的
    大数字步骤被误切。
    """
    limit = max_no if isinstance(max_no, int) and max_no > 0 else _MAX_BLOCK_NO
    bodies: dict[int, tuple[str, str, bool]] = {}
    current: int | None = None
    current_kind = ""
    current_sectioned = False
    kind = ""
    buffer: list[str] = []
    last_no = 0
    analysis_reset = False
    analysis_mode = False

    def flush() -> None:
        if current is None:
            return
        joined = "\n".join(buffer).strip()
        if not joined:
            return
        saved = bodies.get(current)
        if saved is None:
            bodies[current] = (joined, current_kind, current_sectioned)
        elif not _has_marker(saved[0]) and _has_marker(joined):
            bodies[current] = (joined, current_kind, current_sectioned)

    for line in lines:
        # 只有「【解析】」的下一行才是重排起点；题块内部随后出现的「1.」步骤
        # 不会被当成整卷解析从 1 重来（B-009 实测）。
        line_is_analysis_head = bool(_ANALYSIS_HEAD_RE.match(line.strip()))
        section = _SECTION_RE.match(_clean_title(line))
        if section:
            flush()
            current, buffer = None, []
            kind = _KINDS.get(section.group(1), "")
            analysis_mode = False
            analysis_reset = line_is_analysis_head
            continue
        # 答案册里某题题号整体被 OCR 吞掉（B-009 第 1 题只剩「…相同的是（)」），
        # 首个【答案】出现时按上一题号 +1 认领前面这条无主题干，否则整题答案作废。
        if (current is None and not analysis_mode and _has_marker(line)
                and buffer and last_no < 99):
            current = last_no + 1
            last_no = current
            current_kind = kind
            current_sectioned = bool(kind)
        match = _BLOCK_HEAD.match(line)
        forced_no: int | None = None
        if match and int(match.group(1)) < 1:
            rest_head = _BLOCK_PREFIX.sub("", line, count=1).strip()
            maybe = last_no + 1
            # OCR 把第 19 题「19. 解：…」读成「0. 解：…」（B-052）：紧接上一题的
            # 顺号未收块，且后面是解答/证明/答案开头，按下一题收。
            if (str(match.group(1)) == "0" and last_no and maybe <= limit
                    and maybe not in bodies
                    and re.match(r"^(?:解(?:\s*[:：]|：)|答\s*[:：]|证明|【|"
                                 r"[（(]\s*1\s*[)）])", rest_head)):
                forced_no = maybe
            else:
                match = None
        if match and forced_no is None and int(match.group(1)) > limit:
            # 超出试卷合法题号范围的行不可能是新题块头，也不是正文续行：
            # 整行丢弃，既不凑出假题号也不污染上一题解析。
            continue
        starts = False
        if match:
            no = forced_no if forced_no is not None else int(match.group(1))
            sequential = no == last_no + 1
            restart = analysis_reset and no == 1 and last_no >= 8
            # 只有题号没有正文的裸行（如解析里的「6、」分数碎片），在已收题的
            # 标记块里不按 larger_unseen 起新题，避免截断正常答案块。
            bare_head = not _BLOCK_PREFIX.sub("", line).strip()
            larger_unseen = (1 <= no <= limit and no > last_no
                             and no not in bodies
                             and not (bare_head and current is not None
                                      and _has_marker("\n".join(buffer))))
            if restart:
                # 「【解析】」后题号从 1 重排：逐题详解盖过前面速查表凑出的块。
                analysis_mode = True
            if analysis_mode:
                starts = sequential or restart or larger_unseen
            else:
                # 没有正在收的块时（分节后的第一题、无主题干被认领前），
                # 题号出现就是新块起点；有块时用标记挡住块内伪题号，
                # 但更大且未见过的新题号一律起新块（不再要求严格顺号）。
                starts = (no not in bodies
                          and (current is None
                               or not _has_marker("\n".join(buffer))
                               or bool(_SCORE_HINT_RE.search(line))
                               or sequential or larger_unseen))
            if starts:
                flush()
                if analysis_mode:
                    bodies.pop(no, None)
                current, buffer, last_no = no, [line], no
                # 解析段里没有分节标题的块（B-005 第 17-22 题整段是「17.本题考查…」）
                # 按解答题收，否则无【】标记会被当速查表残行丢掉整段解析。
                current_kind = kind or ("solution" if analysis_mode else "")
                current_sectioned = bool(kind)
        if not starts:
            buffer.append(line)
        analysis_reset = line_is_analysis_head
    flush()
    return bodies


_CONCLUSION_RE = re.compile(
    r"(?:故选|应选|故选择|答案选|选)\s*[:：]?\s*([A-H]{1,8})(?![A-Za-z0-9])")


def _choice_from_solution(solution: str) -> str:
    """解析结尾的「故选：C」「选 D」→ 选项字母；没有明确结论返回空串。"""
    matches = list(_CONCLUSION_RE.finditer(str(solution or "")))
    if not matches:
        return ""
    return matches[-1].group(1)


def _parse_blocks(lines: list[str], conflicts: list[str] | None,
                  max_no: int = _MAX_BLOCK_NO, *,
                  brief: bool = False,
                  quick: dict[int, AnswerEntry] | None = None,
                  kinds: dict[int, str] | None = None) -> dict[int, AnswerEntry]:
    entries: dict[int, AnswerEntry] = {}
    for no, (body, kind, sectioned) in _block_bodies(lines, max_no).items():
        marked = _has_marker(body)
        resolved = str(kind or (kinds or {}).get(no) or "").strip()
        quick_hit = (quick or {}).get(no)
        if brief and not marked and quick_hit and quick_hit.answer:
            continue  # 速查表已经给出这一题的字母/填空答案，别让整行正文盖掉它
        if brief and not marked:
            if resolved in ("solution", "proof") or (not resolved and not kind) or kind == "solution":
                answer = _sections_of(body, resolved, brief=True)[0]
                problem = merged_problem(body, no) or merged_problem(answer, no)
                if problem:
                    if conflicts is not None:
                        conflicts.append("第 %d 题：%s，已拒收" % (no, problem))
                    continue
                entries[no] = AnswerEntry(no, answer, "", "solution", sectioned,
                                          answer_only=True)
                continue
        answer, solution = _sections_of(body, resolved, brief=brief)
        if not answer and resolved == "choice" and solution:
            derived = _choice_from_solution(solution)
            if derived:
                answer = derived
        problem = (merged_problem(body, no)
                   or merged_problem(answer, no)
                   or merged_problem(solution, no))
        if problem:
            if conflicts is not None:
                conflicts.append("第 %d 题：%s，已拒收" % (no, problem))
            continue
        entries[no] = AnswerEntry(no, answer, solution, resolved, sectioned)
    return entries


def parse(data, detailed: bool = True,
          conflicts: list[str] | None = None,
          max_no: int = _MAX_BLOCK_NO,
          kinds: dict[int, str] | None = None) -> dict[int, AnswerEntry]:
    """答案区 → {题号: AnswerEntry}；``detailed=False`` 只读速查表（扫描件专用）。

    ``max_no`` 是本次试卷的合法最大题号（调用方知道题面题号时传入）；
    逐题块的新块号必须落在该范围内，避免把解析正文里的大号步骤当新题。
    """
    lines = _expand_inline_quick_lines(_split_glued_block_heads(
        _expand_inline_answer_blocks(_lines(data))))
    entries = _quick_table(lines, conflicts)
    if not detailed:
        return entries
    brief = any(_BRIEF_TITLE_RE.match(line.strip())
                and not re.search(r"解析|详解", line)
                for line in lines if line.strip())
    for no, block in _parse_blocks(lines, conflicts, max_no,
                                   brief=brief, quick=entries, kinds=kinds).items():
        quick = entries.get(no)
        if quick is None:
            entries[no] = block
            continue
        answer = block.answer or quick.answer
        if quick.answer and block.answer and _norm_answer(quick.answer) != _norm_answer(block.answer):
            if conflicts is not None:
                conflicts.append("第 %d 题：速查表「%s」与解析块「%s」不一致，按解析块"
                                 % (no, quick.answer, block.answer))
            answer = block.answer
        entries[no] = AnswerEntry(
            no, answer, block.solution, block.kind or quick.kind,
            block.from_section if block.kind else quick.from_section,
            block.answer_only or quick.answer_only)
    return entries
