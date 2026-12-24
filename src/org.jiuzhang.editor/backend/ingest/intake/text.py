"""文本、Word 与题号切分：从字节到契约题目文档，不碰批次与网络。"""

from __future__ import annotations

import base64
import binascii
import io
import re
import unicodedata
import zipfile
from typing import Any

from . import boundaries, exam_zh, math_wrap, notation, solution_split, solutions
from .answer_apply import apply_entry, match_choice_keys
from .docx_extract import DocxExtract, extract_docx_document_full
from jzo_plugin_sdk.content import dollar_number, question_parser, question_text, unit_norm

__all__ = [
    "DEFAULT_DIFFICULTY",
    "DocxExtract",
    "IMAGE_MIME",
    "IMAGE_SUFFIXES",
    "IngestError",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MAX_IMAGE_BYTES",
    "TEXT_SUFFIXES",
    "apply_entry",
    "build_documents",
    "classify",
    "decode_bytes",
    "decode_text",
    "extract_docx_document",
    "extract_docx_document_full",
    "extract_docx_text",
    "suffix_of",
]

# 单个文件的上限：老师拖的是试卷，不是硬盘。
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_FILES = 20
# 单张图片的上限（OCR 走网络，再大也没意义）。
MAX_IMAGE_BYTES = 8 * 1024 * 1024
# 难度只能先给一个中性默认档（L3），不偏易也不偏难；机器不替老师判难度。
DEFAULT_DIFFICULTY = "L3"

TEXT_SUFFIXES = (".tex", ".md", ".markdown", ".txt", ".text")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
PDF_SUFFIXES = (".pdf",)
DOCX_SUFFIXES = (".docx",)
ZIP_SUFFIXES = (".zip",)

IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg",
              ".jpeg": "image/jpeg", ".webp": "image/webp"}

_DATA_URL_RE = re.compile(r"^data:([\w./+-]+);base64,([A-Za-z0-9+/=]+)$")

_ANSWER_HEAD_RE = re.compile(r"^\s*答案\s*[:：]\s*([^\n]*)")

# 行首选项标记：``A.`` / ``B、`` / ``C）``。选项正文被拆散、解析不出 options 时，
# 至少两个不同字母的行首标记仍是选择题的硬证据（2026-12-12 B-001 第 4 题）。
_OPTION_LINE_RE = re.compile(r"(?:^|\n)\s*([A-HＡ-Ｈ])\s*[.．、:：)）]")

# 主问题题号：边界规则单源在 boundaries；此处别名保留给既有调用方。
_HEAD_NUM_RE = boundaries.HEAD_NUM_RE

# 无题号兜底段的发问词：求、证、算、判这类才像是在问一道题。
_ASK_RE = re.compile(
    r"(求|证明|试证|解答|解方程|解不等式|计算|化简|判断|辨析|作图|作出|"
    r"填空|填写|写出|列举|讨论|估计|估算|回答|比较|试算|论述|探究)"
)
# 数学内容的痕迹：有公式、等号、上下标或数字。
_MATH_HINT_RE = re.compile(r"(\$|=|＝|≠|≤|≥|×|÷|\^|\d)")
# 题面里的「（多选）9．」前缀：不剥掉的话题号链在第 9 题断掉，后面全被并进上一题。
_MULTI_MARK_RE = re.compile(
    r"^(\s*)[（(]\s*(?:多选|单选)\s*[)）]\s*(?=\d{1,3}\s*[.．、:：])")
_DOC_NO_RE = re.compile(r"\d{1,3}")


class IngestError(Exception):
    """拖进来的东西没法处理（后缀不认识、文件太大、编码不对等）。"""


def suffix_of(filename: Any) -> str:
    """文件名后缀（小写，带点）。"""
    text = str(filename or "").strip()
    if "." not in text:
        return ""
    return "." + text.rsplit(".", 1)[-1].lower()


def classify(filename: Any) -> str:
    """按后缀分拣：text / docx / pdf / image / zip / unknown。"""
    suffix = suffix_of(filename)
    if suffix in TEXT_SUFFIXES:
        return "text"
    if suffix in DOCX_SUFFIXES:
        return "docx"
    if suffix in PDF_SUFFIXES:
        return "pdf"
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in ZIP_SUFFIXES:
        return "zip"
    return "unknown"


def decode_bytes(data: bytes) -> bytes:
    """data URL → 字节；不是 data URL 就当裸字节。"""
    if isinstance(data, str):
        match = _DATA_URL_RE.match(data.strip())
        if match:
            try:
                return base64.b64decode(match.group(2), validate=False)
            except (binascii.Error, ValueError) as exc:
                raise IngestError("文件内容不是合法的 base64") from exc
        raise IngestError("文件内容必须是 data URL")
    if not isinstance(data, (bytes, bytearray)):
        raise IngestError("文件内容必须是字节")
    return bytes(data)


def decode_text(data: bytes) -> str:
    """文本解码：UTF-8 优先，GBK 兜底；返回前换行单源归一 LF（防 \\r 致行尾正则失配）。"""
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def extract_docx_text(data: bytes) -> str:
    """``.docx`` → 纯文本。

    docx 就是个 zip：正文在 ``word/document.xml`` 里。这里只用标准库解，
    不引第三方依赖——题库侧不因老师拖进来一个 Word 就多背一个包。
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            part = "word/document.xml"
            if part not in names:
                candidates = [name for name in names
                              if name.startswith("word/") and name.endswith(".xml")]
                if not candidates:
                    raise IngestError("这个 Word 文件里没有正文（document.xml）")
                part = candidates[0]
            raw = archive.read(part)
    except zipfile.BadZipFile as exc:
        raise IngestError("这个 .docx 文件损坏，解不开") from exc
    text = raw.decode("utf-8", errors="replace")
    # XML 里元素之间的空白没有意义：先收掉，否则每个段落之间会多出一个空行，
    # 切题时一段题会被劈成好几段。
    text = re.sub(r">\s+<", "><", text)
    # 段落与换行先变成真字符，再把剩下的元素剥掉。
    text = re.sub(r"</w:p>", "\n", text)
    text = re.sub(r"<w:br[^>]*/>", "\n", text)
    text = re.sub(r"<w:tab[^>]*/>", "\t", text)
    text = re.sub(r"<[^>]+>", "", text)
    return _unescape_xml(text)


def _unescape_xml(text: str) -> str:
    return (text.replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&"))


def extract_docx_document(data: bytes) -> tuple[str, list[str], bool]:
    """``.docx`` → (文本, 警告, 是否整页扫描图)；薄包装，解析只在 full 一处。"""
    extracted = extract_docx_document_full(data)
    return extracted.text, extracted.warnings, extracted.page_only


def _document_no(document: dict[str, Any]) -> int | None:
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    match = _DOC_NO_RE.search(str(source.get("question_no") or ""))
    return int(match.group()) if match else None


def _apply_appendix(documents: list[dict[str, Any]],
                    entries: dict[int, solutions.AnswerEntry],
                    warnings: list[str]) -> None:
    """逐题把附录条目合进题面文档；答案卷多出来的题号如实警示。"""
    seen: set[int] = set()
    for document in documents:
        number = _document_no(document)
        if number is None:
            continue
        seen.add(number)
        entry = entries.get(number)
        if entry is not None:
            apply_entry(document, entry, warnings)
    for number in sorted(entries):
        if number not in seen:
            warnings.append("答案卷有第 %d 题，题面卷没有对应题目" % number)


def _strip_multi_marks(text: str) -> str:
    """题面行的「（多选）9．」前缀剥掉，让题号链连续到第 9 题。"""
    return "\n".join(_MULTI_MARK_RE.sub(r"\1", line) for line in text.split("\n"))


def _document(stem: str, options: list[dict[str, str]], answer_text: str,
              blanks: int, solution: str = "", question_no: str = "",
              warnings: list[str] | None = None, section: str = "",
              difficulty: str = "", solutions: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """按解析结果拼一道**契约口径**的题目文档。

    ``section`` 是整卷扫描时跟踪到的大题题型（权威判据）；空串才退回按选项/
    作答位/正文特征推断。标题与契约冲突时如实记警告，绝不静默改题型。
    """
    warnings = warnings if warnings is not None else []
    # 静态写法表（normalize_latex）之后紧跟记号标准（只读、不登记 unknown）：
    # 整份文档的题干/选项/答案/解析都走这一处，保证同一文本只洗一遍。
    stem = notation.clean(question_parser.normalize_latex(stem))
    stem = dollar_number.unwrap_bare_number_dollars(stem)[0]
    # 卷面大题标题只用来定题型（标题写了「填空题」就按填空收），标题本身由
    # clean_recognized_text 剥掉、不许留在题干里（2026-12-08）。整段只剩标题
    # （剥完是空串）时题型仍按正文特征收敛，不拿标题给空壳题定类型。
    head = question_text.strip_section_heads(stem)
    section = str(section or "").strip() or (head["kind"] if head["changed"] else "")
    if section not in ("single_choice", "multiple_choice", "fill_blank",
                       "solution", "proof"):
        section = ""
    clean_options = [
        {"key": option["key"],
         "content": dollar_number.unwrap_bare_number_dollars(
             notation.clean(question_parser.normalize_latex(option["content"])))[0]}
        for option in options
    ]
    if section in ("single_choice", "multiple_choice"):
        # 大题标题是权威判据：标题说单选就单选，不因答案/选项个数改判。
        kind = section
        keys = match_choice_keys(answer_text, clean_options) if clean_options else []
        if not clean_options:
            warnings.append("大题标题判定为%s，但正文没有解析出选项；题型以标题为准，"
                            "答案暂不写入，请人工核对"
                            % ("单选题" if kind == "single_choice" else "多选题"))
        elif answer_text and not keys:
            warnings.append("答案「%s」对不上选项，未写入" % answer_text)
    elif section == "fill_blank":
        kind, keys = "fill_blank", []
        if clean_options:
            warnings.append("大题标题判定为填空题，但正文解析出选项；题型以标题为准，"
                            "答案暂不写入，请人工核对")
    elif section in ("solution", "proof"):
        kind, keys = section, []
        if clean_options:
            warnings.append("大题标题判定为%s，但正文解析出选项；题型以标题为准，"
                            "答案暂不写入，请人工核对"
                            % ("解答题" if kind == "solution" else "证明题"))
    elif clean_options:
        keys = match_choice_keys(answer_text, clean_options)
        # 速查表里 2 个以上字母就是多选：答案本身就是最硬的依据，不靠题干自报。
        multi = (len(keys) >= 2 or "（多选）" in stem or "(多选)" in stem
                 or section == "multiple_choice")
        kind = "multiple_choice" if multi else "single_choice"
    elif len({unicodedata.normalize("NFKC", key).upper()
              for key in _OPTION_LINE_RE.findall(stem)}) >= 2:
        # 选项被 OCR 拆散、parse_question 没拼出 options 时，行首仍留着至少两个
        # 不同字母的选项标记：题型按选择题收（2026-12-12 B-001 第 4 题，四幅图
        # 选项只剩 C./D. 标签，题干末尾「（）」被当成填空位而误判填空）。
        # 判定优先级：大题标题 > 解析出的 options > ≥2 个不同选项标记 > 空位/
        # 填空标题 > 解答/证明标题 > 默认解答。
        multi = ("（多选）" in stem or "(多选)" in stem
                 or section == "multiple_choice")
        kind, keys = ("multiple_choice" if multi else "single_choice"), []
    elif blanks > 0 or section == "fill_blank":
        # 填空横线被识别甩丢了也要按填空收：标题说填空就是填空。
        kind, keys = "fill_blank", []
    elif section in ("solution", "proof"):
        kind, keys = section, []
    else:
        kind, keys = "solution", []
    # 识别/直取出口统一清洗：折行、漏网记号、作答位（军令 #52）。
    cleaned = question_text.clean_recognized_text(stem, kind, "题干")
    warnings.extend(cleaned["warnings"])
    # 作答位命令保留 \fillin 原样入库（军令 #52）。
    stem = cleaned["text"]
    for index, option in enumerate(clean_options):
        label = "选项%s" % (option["key"] or chr(ord("A") + index))
        polished = question_text.clean_recognized_text(option["content"], "", label)
        option["content"] = polished["text"]
        warnings.extend(polished["warnings"])
    level = str(difficulty or "").strip().upper()
    if level not in ("L1", "L2", "L3", "L4", "L5"):
        level = DEFAULT_DIFFICULTY
    document: dict[str, Any] = {"stem": stem, "difficulty": level}
    if clean_options:
        document["type"] = kind
        document["options"] = clean_options
        if keys:
            from ..answer_extract import choice_key_problem

            problem = choice_key_problem(kind, keys)
            if problem:
                warnings.append("%s：%s，答案未写入"
                                % (("第 %s 题" % question_no) if question_no else "本题",
                                   problem))
            else:
                document["answer"] = {"kind": "choice", "choice_keys": keys,
                                      "final": "".join(keys)}
    else:
        document["type"] = kind
        if answer_text:
            # 答案不重跑 normalize_latex（旧链路也没有），只按记号标准洗一遍。
            answer_clean = notation.clean(answer_text)
            document["answer"] = {"kind": "text", "content": answer_clean,
                                  "final": answer_clean}
    if solution:
        polished = question_text.clean_recognized_text(solution, "", "解析")
        warnings.extend(polished["warnings"])
        document["solution"] = notation.clean(
            question_parser.normalize_latex(polished["text"]))
    clean_solutions: list[dict[str, Any]] = []
    for entry in (solutions or []):
        if not isinstance(entry, dict):
            continue
        content = str(entry.get("content") or "").strip()
        if not content:
            continue
        polished = question_text.clean_recognized_text(content, "", "解析")
        warnings.extend(polished["warnings"])
        cleaned = notation.clean(question_parser.normalize_latex(polished["text"]))
        item: dict[str, Any] = {
            "content": cleaned, "is_primary": not clean_solutions}
        title = str(entry.get("title") or "").strip()
        if title:
            item["title"] = title
        clean_solutions.append(item)
    if clean_solutions:
        document["solutions"] = clean_solutions
        document["solution"] = clean_solutions[0]["content"]
    if question_no:
        document["source"] = {"question_no": question_no}
    # OCR 原文里明确分了「解法一/解法二」：先拆成多解再走统一包装。
    solution_split.apply_split(document)
    # 裸数学保守包 $...$：只处理题干与选项，在单位归一之前补一次。
    math_wrap.apply_document(document)
    # 全部识别/文字直取路径都从这里出最终题目 dict：单位归一只做这一遍。
    unit_pending: list[dict[str, Any]] = []
    document = unit_norm.normalize_question(document, unit_pending)
    if unit_pending:
        extensions = document.setdefault("extensions", {})
        editor = extensions.setdefault("org.jiuzhang.editor", {})
        editor["unit_pending"] = unit_pending
    return document


def _document_from_exam_zh(block: dict[str, Any],
                           warnings: list[str] | None = None) -> dict[str, Any] | None:
    """一段 exam-zh 源码 → 一道题；拆不出题干就返回 None（如实跳过）。"""
    body, choices = exam_zh.choices_of(block["body"])
    stem = body.strip()
    if not stem:
        return None
    answer_text = str(block.get("answer") or "").strip()
    analysis = str(block.get("analysis") or "").strip()
    solution = str(block["solution"] or "").strip()
    if answer_text or analysis:
        if not analysis and solution:
            head = _ANSWER_HEAD_RE.match(solution)
            if head:
                if not answer_text:
                    answer_text = head.group(1).strip()
                analysis = solution[head.end():].strip()
            else:
                analysis = solution
    elif solution:
        head = _ANSWER_HEAD_RE.match(solution)
        if head:
            answer_text = head.group(1).strip()
            analysis = solution[head.end():].strip()
        else:
            analysis = solution
    options = [{"key": chr(ord("A") + index), "content": item}
               for index, item in enumerate(choices)]
    blanks = question_parser.count_blanks(stem)
    solutions = block.get("solutions") if isinstance(block.get("solutions"), list) else []
    return _document(stem, options, answer_text, blanks, analysis,
                     warnings=warnings, solutions=solutions)


def _split_numbered(text: str) -> list[tuple[str, str, str]]:
    """按题号切段；题号不成串就退回按空行切段。返回 [(段落, 题号, 大题题型)]。

    主问题题号成串时优先用它，``（1）``/``(1)`` 小问标号不再截断 15 题
    以后的主问题；整卷只有小问标号时才退回旧的统一切法。大题标题在段与段
    之间出现时只带走题型，标题行本身不并进上一题。
    """
    lines = text.split("\n")
    for pattern in (boundaries.HEAD_NUM_RE, boundaries.SUB_HEAD_NUM_RE):
        run = _longest_number_run(_heads_of(lines, pattern))
        if len(run) < 2:
            continue
        kept = boundaries.strip_furniture("\n".join(lines)).split("\n")
        if kept != lines:
            lines = kept
            run = _longest_number_run(_heads_of(lines, pattern))
        return _segments_from(lines, run)
    return [(part.strip(), "", "") for part in _split_paragraphs(text)]


def _heads_of(lines: list[str], pattern: re.Pattern[str]) -> list[tuple[int, int]]:
    heads: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        match = pattern.match(line)
        if not match:
            continue
        number = match.group(1) or match.group(2)
        if number:
            heads.append((index, int(number)))
    return heads


def _segments_from(lines: list[str],
                   run: list[tuple[int, int]]) -> list[tuple[str, str, str]]:
    segments: list[tuple[str, str, str]] = []
    kind = ""
    scanned = 0
    for order, (line_index, number) in enumerate(run):
        # 标题行在上一题段尾与本题题号之间：只记题型，不并进任何题干。
        while scanned < line_index:
            found = question_text.section_kind(lines[scanned])
            if found:
                kind = found
            scanned += 1
        stop = run[order + 1][0] if order + 1 < len(run) else len(lines)
        # 段尾若又出现大题标题（下一大题的第一题前），标题连同其说明都不属本题：
        # 题型已在上面记下，正文到标题行为止，标题行本身一个字都不进题干。
        end = stop
        for position in range(line_index, stop):
            if question_text.section_kind(lines[position]):
                end = position
                break
        segment = "\n".join(lines[line_index:end]).strip()
        if segment:
            segments.append((segment, str(number), kind))
    return segments


def _longest_number_run(heads: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """找出最长的一段「题号连续递增」的题号链。

    只有连续递增才算一列题；孤零零一个「2.」多半是句子里的数字，不切。
    题内分数碎片会把长链打散成「6、」「5、」这类小碎段：若碎段之后题号
    正好接回上一段末号+1，就把两段接成一条，碎段本身不算题。
    """
    runs: list[list[tuple[int, int]]] = []
    for head in heads:
        if runs and head[1] == runs[-1][-1][1] + 1:
            runs[-1].append(head)
        else:
            runs.append([head])
    merged: list[list[tuple[int, int]]] = []
    index = 0
    while index < len(runs):
        current = list(runs[index])
        cursor = index + 1
        while (cursor < len(runs) and cursor - index <= 6
               and len(runs[cursor]) < 3
               and runs[cursor][0][1] != current[-1][1] + 1):
            cursor += 1
        if (cursor < len(runs)
                and runs[cursor][0][1] == current[-1][1] + 1):
            current.extend(runs[cursor])
            index = cursor + 1
        else:
            index += 1
        merged.append(current)
    return max(merged, key=len) if merged else []


def _split_paragraphs(text: str) -> list[str]:
    """按空行切段：没有题号的纸卷也只能这么切。"""
    parts = re.split(r"\n\s*\n+", text)
    return [part.strip() for part in parts if len(part.strip()) >= 8]


def _looks_like_question(segment: str, parsed: dict[str, Any]) -> bool:
    """无题号的兜底段要**像一道数学题**才收下。

    早先的兜底是「有字就算题」，于是老师拖进来一段说明文字，审核台里就躺着一道
    「题」——内容确实是老师的原话，但它不是题。这里只收有数学题特征的段：
    有选项、有空、有答案标记，或者有求/证这类发问词且带数学内容。
    """
    if parsed.get("options"):
        return True
    if int(parsed.get("blanks") or 0) > 0:
        return True
    if str(parsed.get("answer") or "").strip():
        return True
    if not _ASK_RE.search(segment):
        return False
    return bool(_MATH_HINT_RE.search(segment))


def build_documents(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """整段文本 → 一批题目文档（契约口径）与警告。

    先劈答案区：题面段才切题，附录段只取答案/解析按题号回填；原卷没有的答案
    绝不编造，附录里解析也照抄原文。题面切法：先认 exam-zh 版式，再按题号切，
    最后按空行切。
    """
    warnings: list[str] = []
    body, tail = solutions.split_tail(text)
    entries = solutions.parse(tail, detailed=True) if tail else {}
    blocks = exam_zh.split_exam_zh(body)
    if blocks:
        documents: list[dict[str, Any]] = []
        for block in blocks:
            document = _document_from_exam_zh(block, warnings)
            if document is None:
                warnings.append("有一段 exam-zh 源码没拆出题干，已跳过")
                continue
            documents.append(document)
        if documents:
            _apply_appendix(documents, entries, warnings)
            return documents, warnings
    documents = []
    from . import shapes
    normalized, shape_warnings = shapes.normalize(_strip_multi_marks(body))
    warnings.extend(shape_warnings)
    segments = _split_numbered(normalized)
    single = len(segments) == 1
    for segment, number, section in segments:
        parsed = question_parser.parse_question(segment)
        note = str(parsed.get("option_note") or "").strip()
        if note:
            warnings.append("第 %s 题：%s" % (number or "无号", note))
        if not str(parsed.get("stem") or "").strip():
            continue
        numbered = bool(number) or (single and bool(_HEAD_NUM_RE.match(segment)))
        if not numbered and not _looks_like_question(segment, parsed):
            continue
        options = [
            {"key": str(option.get("label") or ""), "content": str(option.get("text") or "")}
            for option in parsed.get("options") or []
        ]
        documents.append(_document(
            str(parsed.get("stem") or ""),
            options,
            str(parsed.get("answer") or ""),
            int(parsed.get("blanks") or 0),
            question_no=number,
            warnings=warnings,
            section=section,
        ))
    _apply_appendix(documents, entries, warnings)
    if not documents:
        warnings.append("这份文件里没拆出任何题目")
    return documents, warnings
