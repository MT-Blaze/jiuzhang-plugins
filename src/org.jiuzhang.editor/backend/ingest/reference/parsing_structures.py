"""整卷拆题后处理的结构/文本规则（源段对齐、选项找回、题型纠正、缺项告警）。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/parsing_pipeline.py``（源文切段对齐、解析泄漏截断、选项找回/合成、
题型纠正、缺选项/缺图告警）以及 ``latex_normalize`` 中少量必要性判据。
改动范围：按九章项目题目字段拆出纯函数模块；去掉参考私有 latex_normalize /
content_locks 依赖，选项与题型以九章 ``content``/``answer_markdown`` 文本规则为准；
把模型输出的 ``\\begin{choices}`` 环境先折算成 markdown 选项行，再走九章既有的
``whole_anchor`` 解析链。
"""

from __future__ import annotations

import re

_CHOICES_RE = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.S)
_ITEM_RE = re.compile(r"\\item\b")
_OPTION_LABEL_LINE_RE = re.compile(r"(?m)^[ \t]*([A-H])[ \t]*[.．、,，:：)）]?[ \t]*(?=\S|$)")
_INLINE_LABEL_RE = re.compile(r"[A-H][.．、,，:：)）]")
_IMAGE_REF_RE = re.compile(
    r"!\[[^\]]*\]\([^)]+\)|\\includegraphics(?:\[[^\]]*\])?\{[^}]+\}")
_SOLUTION_MARKER_RE = re.compile(r"【详解】|【解析】|【分析】|【解答】|详解[：:]|解析[：:]")
_STEM_SOLUTION_HEADING_RE = re.compile(
    r"【[ \t]*(?:分析|详解|解析|解答|参考详解|点睛|点评)[ \t]*】")
_STEM_OPTION_LINE_RE = re.compile(
    r"^[ \t]*[-*]?[ \t]*([A-H])[ \t]*(?:[.．、,，:：)）][ \t]*(?P<body>[^\n]*))?$")
_ANSWER_BLOCK_RE = re.compile(r"【(?:参考答案|答案)】[ \t]*[：:]?[ \t]*([^\n]*)")
_TEXTBF_OPEN_RE = re.compile(r"\\textbf\{")
_EMPTY_OPTION_LINE_RE = re.compile(
    r"^[ \t]*(?:\\item[ \t]*)?(?:[A-HＡ-Ｈ][ \t]*[.．、,，:：)）]?)?[ \t]*$")
_OPTION_LETTER_RE = re.compile(r"^[ \t]*(?:\\item[ \t]*)?([A-HＡ-Ｈ])?[ \t]*[.．、,，:：)）]?[ \t]*$")
_INLINE_RUN_RE = re.compile(r"(?:^|\s)([A-H])\s*[.．、:：)）]\s*")
_CHOICE_TYPES = ("single_choice", "multi_choice")
_REF_CHOICE_TYPES = ("single_choice", "multi_choice", "multiple_choice")


def choices_env_to_markdown(text: str) -> str:
    """``\\begin{choices}\\item ...\\end{choices}`` → Markdown ``A. ...`` 行。"""
    if not isinstance(text, str) or "\\begin{choices}" not in text:
        return text

    def replace(match: re.Match) -> str:
        parts = [part.strip() for part in _ITEM_RE.split(match.group(1))[1:]
                 if part.strip()]
        return "\n".join("%s. %s" % (chr(ord("A") + index), part)
                         for index, part in enumerate(parts))

    return _CHOICES_RE.sub(replace, text)


_QUESTION_NO_LINE_RE = re.compile(r"(?m)^[ \t]*(\d{1,3})[ \t]*[.．、][ \t]*(?![0-9])")


def _source_numbering_repeats(source_text: str) -> bool:
    """原文题号行重复出现（MinerU 把试卷版与答案解析版重复输出成两遍）。"""
    seen: set[str] = set()
    for match in _QUESTION_NO_LINE_RE.finditer(source_text or ""):
        number = match.group(1)
        if number in seen:
            return True
        seen.add(number)
    return False


def split_source_by_question_no(source_text: str) -> dict[str, str]:
    if not source_text:
        return {}
    pattern = _QUESTION_NO_LINE_RE
    matches = list(pattern.finditer(source_text))
    result = {}
    for index, match in enumerate(matches):
        number = match.group(1)
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(source_text)
        if number not in result:
            result[number] = source_text[start:end]
    return result


def _source_has_solution(source_segment: str) -> bool:
    if not source_segment:
        return False
    cleaned = re.sub(r"(?m)^[ \t]*#+[ \t]*", "", source_segment)
    return bool(_SOLUTION_MARKER_RE.search(cleaned))


def _match_source_segment(q: dict, index: int, segments: dict) -> str:
    if not segments:
        return ""
    no = str(q.get("paper_question_no") or "").strip()
    if no and no in segments:
        return segments[no]
    fallback = str(index + 1)
    seg = segments.get(fallback)
    if not seg:
        return ""
    content = (q.get("content") or "").strip()
    probe_match = re.search(r"[\u4e00-\u9fa5]{4,}", content)
    probe = probe_match.group(0)[:6] if probe_match else ""
    if probe and probe in seg:
        return seg
    for path in (q.get("image_paths") or []):
        name = str(path or "").rsplit("/", 1)[-1]
        if name and name in seg:
            return seg
    for match in re.finditer(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", content):
        name = match.group(1).rsplit("/", 1)[-1]
        if name and name in seg:
            return seg
    return ""


def truncate_ai_solutions(parsed_questions: list, source_text: str,
                          generate_answers_bool: bool) -> list:
    if not source_text or generate_answers_bool:
        return parsed_questions
    # MinerU 把试卷版和答案解析版重复输出时题号行会出现两遍；此时按「题号首次出现」切段
    # 只命中试卷版段（无解析标记），会把 AI 从原文答案解析版抽出的解析整段误裁
    # （B-222 第 17、18 题、B-223 全卷）。题号重复说明切段不可信，不做截断。
    if _source_numbering_repeats(source_text):
        return parsed_questions
    segments = split_source_by_question_no(source_text)
    for index, q in enumerate(parsed_questions):
        seg = _match_source_segment(q, index, segments)
        if not seg or _source_has_solution(seg):
            continue
        answer = q.get("answer_markdown") or ""
        match = _SOLUTION_MARKER_RE.search(answer)
        if match:
            q["answer_markdown"] = answer[:match.start()].rstrip()
    return parsed_questions


def _count_source_options(source_segment: str) -> int:
    if not source_segment:
        return 0
    cleaned = re.sub(r"(?m)^[ \t]*#+[ \t]*", "", source_segment)
    valid = set()
    for match in _OPTION_LABEL_LINE_RE.finditer(cleaned):
        line_end = cleaned.find("\n", match.start())
        if line_end == -1:
            line_end = len(cleaned)
        after = cleaned[match.end():line_end]
        if not _INLINE_LABEL_RE.search(after):
            valid.add(match.group(1))
    count = 0
    for letter in "ABCDEFGH":
        if letter in valid:
            count += 1
        else:
            break
    return count


def _count_segment_images(source_segment: str) -> int:
    return len(_IMAGE_REF_RE.findall(source_segment or ""))


def _count_ai_options(content: str) -> int:
    if not content:
        return 0
    if "\\begin{choices}" in content:
        block = _CHOICES_RE.search(content)
        if block:
            return len(_ITEM_RE.findall(block.group(1)))
    labels = set()
    for line in content.split("\n"):
        match = _STEM_OPTION_LINE_RE.match(line)
        if match:
            labels.add(match.group(1))
        for inline in _INLINE_RUN_RE.finditer(line):
            labels.add(inline.group(1))
    count = 0
    for letter in "ABCDEFGH":
        if letter in labels:
            count += 1
        else:
            break
    return count


def _append_review(q: dict, message: str) -> None:
    existing = str(q.get("review") or "").strip()
    if message and message not in existing:
        q["review"] = (existing + "\n" + message).strip() if existing else message


def flag_missing_options(parsed_questions: list, source_text: str) -> list:
    if not source_text:
        return parsed_questions
    segments = split_source_by_question_no(source_text)
    for index, q in enumerate(parsed_questions):
        if q.get("question_type") not in _REF_CHOICE_TYPES:
            continue
        seg = _match_source_segment(q, index, segments)
        if not seg:
            continue
        content = q.get("content") or ""
        ai_count = _count_ai_options(content)
        ai_imgs = len(_IMAGE_REF_RE.findall(content))
        src_count = _count_source_options(seg)
        src_imgs = _count_segment_images(seg)
        if src_count >= 2 and ai_count < src_count:
            _append_review(q, "[自动检测] 选项疑似缺失：原卷 %d 项，识别 %d 项，请核对补全。"
                           % (src_count, ai_count))
        if src_imgs >= 2 and ai_imgs < src_imgs:
            _append_review(q, "[自动检测] 选项图疑似缺失：原卷 %d 张配图，识别 %d 张，请核对补全。"
                           % (src_imgs, ai_imgs))
    return parsed_questions


def flag_missing_figures(parsed_questions: list, source_text: str) -> list:
    if not source_text:
        return parsed_questions
    segments = split_source_by_question_no(source_text)
    for index, q in enumerate(parsed_questions):
        seg = _match_source_segment(q, index, segments)
        if not seg:
            continue
        src_imgs = _count_segment_images(seg)
        if not src_imgs:
            continue
        refs = set(re.findall(r"!\[[^\]]*\]\(([^)]+)\)", q.get("content") or ""))
        refs.update(str(item) for item in (q.get("referenced_images") or []))
        refs.update(str(item) for item in (q.get("image_paths") or []))
        if len(refs) < src_imgs:
            _append_review(q, "[自动检测] 配图疑似缺失：原卷 %d 张，识别 %d 张，请核对。"
                           % (src_imgs, len(refs)))
    return parsed_questions


def answer_letters_from_markdown(answer: str) -> str:
    text = str(answer or "").replace("[EXTRACTED_ORIGINAL]", "")
    match = _ANSWER_BLOCK_RE.search(text)
    candidate = match.group(1) if match else ""
    if not candidate:
        tail = re.search(r"故\s*选\s*[:：]?\s*([A-H]{1,8})", text)
        candidate = tail.group(1) if tail else ""
    candidate = re.sub(r"\\(?:mathrm|text|mathbf|mathsf)\s*\{\s*([A-H])\s*\}",
                       r"\1", candidate).replace("$", "").strip().upper()
    letters = re.findall(r"[A-H]", candidate)
    residue = re.sub(r"[A-H\s,，、;；]", "", candidate)
    return "".join(dict.fromkeys(letters)) if letters and not residue else ""


def _stem_option_letters(content: str) -> list:
    if not content or "\\begin{choices}" in content:
        return []
    letters = []
    for line in content.split("\n"):
        match = _STEM_OPTION_LINE_RE.match(line)
        if match:
            letters.append(match.group(1))
    run = []
    for letter in "ABCDEFGH":
        if letter in letters:
            run.append(letter)
        else:
            break
    return run


def _inline_choice_run(line: str):
    matches = list(_INLINE_RUN_RE.finditer(line))
    if len(matches) < 3:
        return None
    for start_index, match in enumerate(matches):
        if match.group(1) != "A":
            continue
        chain = [match]
        expected = "B"
        for candidate in matches[start_index + 1:]:
            if candidate.group(1) != expected:
                break
            chain.append(candidate)
            expected = chr(ord(expected) + 1)
        if len(chain) < 3:
            continue
        prefix = line[:chain[0].start()].strip()
        options = []
        for pos, item in enumerate(chain):
            end = chain[pos + 1].start() if pos + 1 < len(chain) else len(line)
            options.append(line[item.end():end].strip())
        return prefix, options
    return None


def _place_solution_block(answer: str, block: str) -> str:
    if not answer:
        return block
    match = _ANSWER_BLOCK_RE.search(answer)
    if match is None:
        return "\n\n".join(part for part in (block, answer) if part)
    head = answer[:match.end()].rstrip()
    rest = answer[match.end():].strip()
    return "\n\n".join(part for part in (head, block, rest) if part)


def _recover_options_into_stem(head: str, tail: str) -> tuple:
    if not tail or "\\begin{choices}" in head or _stem_option_letters(head):
        return head, tail
    lines = tail.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return head, tail
    start = len(lines)
    while start - 1 >= 0 and _STEM_OPTION_LINE_RE.match(lines[start - 1]):
        start -= 1
    group = lines[start:]
    letters = [_STEM_OPTION_LINE_RE.match(line).group(1) for line in group]
    if len(letters) >= 3 and letters == list("ABCDEFGH"[:len(letters)]):
        rest = "\n".join(lines[:start]).strip()
        joined = "\n\n".join(part for part in (head.strip(), "\n".join(group)) if part)
        return joined, rest
    for position in range(len(lines) - 1, -1, -1):
        run = _inline_choice_run(lines[position])
        if run is None:
            continue
        prefix, options = run
        moved = ["%s．%s" % (letter, option)
                 for letter, option in zip("ABCDEFGH", options)]
        lines[position] = prefix.strip()
        rest = "\n".join(line for line in lines if line.strip()).strip()
        joined = "\n\n".join(part for part in (head.strip(), "\n".join(moved)) if part)
        return joined, rest
    return head, tail


def split_stem_solution_leakage(q: dict) -> str:
    content = q.get("content")
    if not isinstance(content, str) or not content or "【" not in content:
        return ""
    match = _STEM_SOLUTION_HEADING_RE.search(content)
    if match is None:
        return ""
    lines = content.split("\n")
    cut_line = -1
    cut_offset = 0
    for index, line in enumerate(lines):
        line_match = _STEM_SOLUTION_HEADING_RE.search(line)
        if line_match is not None:
            cut_line = index
            cut_offset = line_match.start()
            break
    if cut_line < 0:
        return ""
    line_text = lines[cut_line]
    head_part = line_text[:cut_offset]
    if len(_TEXTBF_OPEN_RE.findall(head_part)) > head_part.count("}"):
        previous = head_part.rfind("\\textbf{")
        if previous >= 0:
            cut_offset = previous
            head_part = line_text[:cut_offset]
    head_lines = lines[:cut_line] + ([head_part.rstrip()] if head_part.strip() else [])
    head = "\n".join(head_lines).strip()
    if not head:
        return ""
    tail_lines = [line_text[cut_offset:].strip()] + lines[cut_line + 1:]
    tail = "\n".join(line for line in tail_lines if line.strip()).strip()
    if not tail:
        return ""
    head, tail = _recover_options_into_stem(head, tail)
    q["content"] = head
    answer = (q.get("answer_markdown") or "").strip()
    q["answer_markdown"] = _place_solution_block(answer, tail)
    return tail


def promote_choice_type_from_stem(q: dict) -> str:
    if q.get("question_type") in _REF_CHOICE_TYPES:
        return ""
    if len(_stem_option_letters(q.get("content") or "")) < 3:
        return ""
    letters = answer_letters_from_markdown(q.get("answer_markdown") or "")
    q["question_type"] = "multi_choice" if len(letters) >= 2 else "single_choice"
    return q["question_type"]


def enforce_multi_choice_from_answer(q: dict) -> bool:
    before = q.get("question_type") or ""
    if before != "single_choice":
        return False
    letters = answer_letters_from_markdown(q.get("answer_markdown") or "")
    if len(letters) < 2:
        return False
    content = q.get("content") or ""
    if not (_stem_option_letters(content) or "\\begin{choices}" in content
            or _count_ai_options(content) >= 2):
        return False
    q["question_type"] = "multi_choice"
    return True


def dedupe_answer_image_refs(q: dict) -> list:
    answer = q.get("answer_markdown")
    if not isinstance(answer, str) or not answer:
        return []
    seen = {}
    for match in re.finditer(r"!\[[^\]]*\]\(([^)]+)\)", answer):
        name = match.group(1).split("?")[0].rsplit("/", 1)[-1]
        seen.setdefault(name, []).append(match.span())
    duplicates = []
    for name, spans in seen.items():
        if len(spans) <= 1:
            continue
        duplicates.append(name)
        for start, end in reversed(spans[:-1]):
            line_start = answer.rfind("\n", 0, start) + 1
            line_end = answer.find("\n", end)
            if line_end == -1:
                line_end = len(answer)
            if answer[line_start:start].strip() == "" and answer[end:line_end].strip() == "":
                answer = answer[:line_start] + answer[line_end + 1:]
            else:
                answer = answer[:start] + answer[end:]
    q["answer_markdown"] = answer.strip()
    return duplicates


def clean_question_structures(parsed_questions: list) -> None:
    for q in parsed_questions:
        if not isinstance(q, dict):
            continue
        split_stem_solution_leakage(q)
        promote_choice_type_from_stem(q)
        dedupe_answer_image_refs(q)
        for key in ("content", "answer_markdown"):
            if isinstance(q.get(key), str):
                q[key] = re.sub(r"\n{3,}", "\n\n", q[key]).strip()
        if isinstance(q.get("answer_markdown"), str) and q["answer_markdown"]:
            answer = q["answer_markdown"]
            if not answer.lstrip().startswith("【答案】"):
                has_solution = bool(_SOLUTION_MARKER_RE.search(answer))
                if q.get("question_type") == "detailed_answer":
                    q["answer_markdown"] = "【答案】见解析\n\n" + answer
                elif not has_solution:
                    q["answer_markdown"] = "【答案】" + answer.lstrip()


def backfill_choice_images(content: str, candidates: list,
                           question_type: str = "") -> tuple[str, list]:
    if not content or question_type not in _REF_CHOICE_TYPES:
        return content, []
    candidates = [url for url in (candidates or []) if url]
    if not candidates:
        return content, []
    unreferenced = [url for url in candidates if url not in content]
    if not unreferenced:
        return content, []
    lines = content.split("\n")
    slots = []
    has_content_item = False
    has_option_material = False
    for index, line in enumerate(lines):
        if "\\item" in line:
            has_option_material = True
            stripped = re.sub(r"\\item\b", "", line)
            stripped = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", stripped).strip()
            if not stripped or re.fullmatch(r"[A-HＡ-Ｈ]?[ \t]*[.．、,，:：)）]?", stripped):
                slots.append((index, None))
            elif stripped:
                has_content_item = True
            continue
        match = _STEM_OPTION_LINE_RE.match(line)
        if match:
            has_option_material = True
            body = (match.group("body") or "").strip()
            body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body).strip()
            if not body:
                slots.append((index, match.group(1)))
            else:
                has_content_item = True
        elif _INLINE_LABEL_RE.search(line) and _count_ai_options(line) >= 2:
            has_option_material = True
    if not has_option_material or not slots or has_content_item:
        return content, []
    if len(unreferenced) < len(slots):
        return content, []
    used = []
    for position, (line_index, key) in enumerate(slots):
        key = key or chr(ord("A") + position)
        lines[line_index] = "%s. ![](%s)" % (key, unreferenced[position])
        used.append(unreferenced[position])
    return "\n".join(lines), used


def synthesize_image_choices(content: str, candidates: list,
                             question_type: str = "") -> tuple[str, list]:
    if not content or question_type not in _REF_CHOICE_TYPES:
        return content, []
    if "![" in content or "\\includegraphics" in content:
        return content, []
    if "\\begin{choices}" in content or "\\item" in content:
        return content, []
    if re.search(r"^[ \t]*[-*]?\s*[A-H][\.、．]", content, re.MULTILINE):
        return content, []
    candidates = [url for url in (candidates or []) if url]
    if len(candidates) not in (2, 4):
        return content, []
    lines = ["%s. ![](%s)" % (chr(ord("A") + index), url)
             for index, url in enumerate(candidates)]
    return content.rstrip() + "\n\n" + "\n".join(lines), list(candidates)
