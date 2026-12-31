'无号题整卷拆题：用本地页区域文字当锚点，把被上一题吞掉的题从块里切出来。'
from __future__ import annotations
import base64
import io
import re
import unicodedata
from typing import Any
from ..intake.question_head import HEAD_RE
_NUMBER_LEAD_RE = re.compile(r"^\s*(?:第\s*\d{1,3}\s*题|\d{1,3}\s*[.．、:：)）])\s*")
_IMAGE_REF_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)")
_HTML_IMAGE_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_IMAGE_PLACEHOLDER_RE = re.compile(r"@@JZOIMG(\d+)@@")
_STEM_RIGHT_MARGIN = 0.82
_STEM_EDGE_MARGIN = 0.02
_OPTION_LINE_RE = re.compile(r"^\s*([A-HＡ-Ｈ])\s*[.．、:：)）]\s*(.*)$")
_INLINE_OPTION_RE = re.compile(r"(?<=[ \t\u3000\u00a0])([A-HＡ-Ｈ])\s*[.．、:：)）]\s*")
_INLINE_CHAIN_LABEL_RE = re.compile(r"([A-Ha-hＡ-Ｈ])\s*([.．、:：)）])")
_BARE_LABEL_RE = re.compile(r"^\s*([A-Ha-hＡ-Ｈ])\s*[.．、:：)）]?\s*$")
_INLINE_LABEL_CANDIDATE = re.compile(r"([A-HＡ-Ｈ])\s*[.．、:：)）]")
_INLINE_LABEL_BOUNDARY = set(" \t\u3000\u00a0；;：:（(）)】]},，、")
_CJK_BEFORE_LABEL = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_CHOICE_CHAIN = ("A", "B", "C", "D")
_IMAGE_LINE_RE = re.compile(
    r"^\s*(?:" + _IMAGE_REF_RE.pattern + "|" + _HTML_IMAGE_RE.pattern + r")\s*$", re.I)
def _option_key(value: str) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).upper()
def _split_option_line(line: str) -> list[str]:
    '``B. … C. … D. …`` 一行多标签 → 独立选项行；标签不连续就整行不动。'
    match = _OPTION_LINE_RE.match(line)
    if match is None:
        return [line]
    key = _option_key(match.group(1))
    if not "A" <= key <= "H":
        return [line]
    expected = chr(ord(key) + 1)
    parts: list[str] = []
    start = 0
    cursor = match.start(2)  # 从标签后的正文起点找行内后续标签（group 2 吃到行尾）
    while cursor < len(line):
        inline = _INLINE_OPTION_RE.search(line, cursor)
        if inline is None:
            break
        label = _option_key(inline.group(1))
        if label == expected:
            parts.append(line[start:inline.start()].rstrip())
            start = inline.start()
            expected = chr(ord(expected) + 1)
        cursor = inline.end()
    tail = line[start:].strip()
    if tail:
        parts.append(tail)
    return [part for part in parts if part.strip()] if len(parts) >= 2 else [line]
def _canonicalize_image_label_pairs(block: str) -> str:
    '「整行图片 + 下一行裸标签」交替收尾 → ``A. ![](images/a.jpg)`` 一行一项。'
    lines = str(block or "").split("\n")
    nonempty = [index for index, line in enumerate(lines) if line.strip()]
    for start_pos, start_index in enumerate(nonempty):
        if not _IMAGE_LINE_RE.match(lines[start_index]):
            continue
        tail = nonempty[start_pos:]
        if len(tail) < 4 or len(tail) % 2:
            continue
        pairs: list[tuple[str, str]] = []
        valid = True
        for offset in range(0, len(tail), 2):
            image_line = lines[tail[offset]]
            label_line = lines[tail[offset + 1]]
            if not _IMAGE_LINE_RE.match(image_line):
                valid = False
                break
            label_match = _BARE_LABEL_RE.match(label_line)
            if label_match is None:
                valid = False
                break
            key = _option_key(label_match.group(1))
            expected = chr(ord("A") + offset // 2)
            if key != expected:
                valid = False
                break
            pairs.append((key, image_line.strip()))
        if not valid or len(pairs) < 2:
            continue
        head = "\n".join(lines[:start_index]).rstrip()
        built = ["%s. %s" % (key, image) for key, image in pairs]
        return "\n".join(([head] if head else []) + built)
    return str(block or "")
def _line_option_candidates(line: str, spans: list[tuple[int, int, bool]]
                            ) -> list[dict[str, Any]]:
    """单行里的选项标签候选（只认行首/空白后，或数学段开头的 ``$A.``）。"""
    candidates: list[dict[str, Any]] = []
    for match in _INLINE_CHAIN_LABEL_RE.finditer(line):
        position = match.start(1)
        raw = match.group(1)
        delimiter_char = match.group(2) or ""
        key = _option_key(raw)
        if raw.islower() and delimiter_char not in (".", "．"):
            continue
        span = next(((start, end) for start, end, _open in spans
                     if start <= position < end), None)
        delimiter = ""
        token_start = position
        if span is not None:
            start, _end = span
            prefix = line[start:position]
            if not re.fullmatch(r"\$+\s*", prefix):
                continue  # 数学段内部普通字母不是选项标签
            delimiter = prefix.strip()
            if delimiter not in ("$", "$$"):
                continue
            token_start = start
        elif position > 0 and line[position - 1] not in _INLINE_LABEL_BOUNDARY:
            if not (key == "A" and _CJK_BEFORE_LABEL.match(line[position - 1])):
                continue
        candidates.append({
            "key": key, "token_start": token_start,
            "label_end": match.end(), "delimiter": delimiter,
            "raw": raw, "lower": raw.islower(),
        })
    return candidates
def _best_choice_chain(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    best: list[dict[str, Any]] = []
    for start in range(len(candidates)):
        if candidates[start]["key"] != "A" or candidates[start].get("lower"):
            continue
        chain = [candidates[start]]
        expected = "B"
        for candidate in candidates[start + 1:]:
            if candidate["key"] != expected:
                break
            chain.append(candidate)
            expected = chr(ord(expected) + 1)
            if expected > "H":
                break
        if len(chain) > len(best):
            best = chain
    return best if len(best) >= 3 else []
def _flatten_inline_options(block: str) -> str:
    '把与题干同行（或夹在 ``$B.`` 数学段里、小写 ``c.``）的 A–D 拆成独立行。'
    from jzo_plugin_sdk.content import latex_style_dict
    built: list[str] = []
    for line in str(block or "").split("\n"):
        spans = latex_style_dict.math_spans(line)
        chain = _best_choice_chain(_line_option_candidates(line, spans))
        if not chain:
            built.append(line)
            continue
        prefix = line[:chain[0]["token_start"]].strip()
        if prefix:
            built.append(prefix)
        for position, candidate in enumerate(chain):
            end = (chain[position + 1]["token_start"]
                   if position + 1 < len(chain) else len(line))
            content = line[candidate["label_end"]:end].strip()
            if candidate["delimiter"]:
                content = candidate["delimiter"] + content
            built.append("%s. %s" % (candidate["key"], content))
    return "\n".join(built)
_LOOSE_OPTION_LINE_RE = re.compile(
    r"^(\s*)([A-Ha-hＡ-Ｈ])\s+(?=\$|[（(\\]|[\u4e00-\u9fff])")
def _repair_option_dots(line: str, start_key: str) -> str:
    r"""给选项区里漏写的「B $\cos…」「C $\left…」补回点号，只补链上下一项。"""
    from jzo_plugin_sdk.content import latex_style_dict
    out = line
    cursor = 0
    expected = chr(ord(start_key) + 1)
    while expected <= "H":
        pattern = re.compile(
            r"(?<![A-Za-z])" + re.escape(expected)
            + r"(?:[.．、:：)）]|\s+(?=\$|[（(]|\\|[\u4e00-\u9fff]))")
        spans = latex_style_dict.math_spans(out)
        found = next((m for m in pattern.finditer(out, cursor)
                      if not any(start <= m.start() < end
                                 for start, end, _open in spans)), None)
        if found is None:
            break
        if not re.match(r"[.．、:：)）]", out[found.start() + 1:found.end()]):
            out = out[:found.start() + 1] + "." + out[found.start() + 1:]
            cursor = found.start() + 2
        else:
            cursor = found.end()
        expected = chr(ord(expected) + 1)
    return out
def _split_inline_options(block: str) -> str:
    '只在选项区把一行多标签拆成独立行；正文/公式里的字母原样不动。'
    lines = str(block or "").split("\n")
    built: list[str] = []
    in_options = False
    expected = ""
    for line in lines:
        match = _OPTION_LINE_RE.match(line)
        if match is None:
            loose = _LOOSE_OPTION_LINE_RE.match(line)
            if loose is not None:
                key = _option_key(loose.group(2))
                if (not in_options and key == "A") or (in_options and key == expected):
                    line = loose.group(1) + loose.group(2) + ". " + line[loose.end():]
                    match = _OPTION_LINE_RE.match(line)
        if match is not None:
            key = _option_key(match.group(1))
            if not in_options or key == expected:
                pieces = _split_option_line(_repair_option_dots(line, key))
                built.extend(pieces)
                last_key = _option_key(_OPTION_LINE_RE.match(pieces[-1]).group(1))
                in_options = True
                expected = chr(ord(last_key) + 1)
                continue
            built.append(line)
            in_options = True
            expected = chr(ord(key) + 1)
            continue
        built.append(line)
        if in_options and line.strip() and not _IMAGE_LINE_RE.match(line):
            in_options = False
            expected = ""
    return "\n".join(built)
def _choice_chain(candidates: list[tuple[str, int, bool]]) -> set[int]:
    '从某个正常起头的 A 找完整 A→B→C→D 连续链，返回需补空格的标签下标。'
    chain = list(_CHOICE_CHAIN)
    for start in range(len(candidates)):
        if candidates[start][0] != "A" or candidates[start][2]:
            continue
        picked: list[int] = []
        expected = "A"
        for index in range(start, len(candidates)):
            if candidates[index][0] != expected:
                continue
            picked.append(index)
            if len(picked) == len(chain):
                break
            expected = chr(ord(expected) + 1)
        if len(picked) != len(chain):
            continue
        window = candidates[picked[0]:picked[-1] + 1]
        if [item[0] for item in window] != chain:
            continue
        return {candidates[index][1] for index in picked
                if candidates[index][2]}
    return set()
def _restore_line_gaps(line: str, offset: int,
                       spans: list[tuple[int, int, bool]]) -> set[int]:
    """单行找 A→B→C→D 链，返回紧贴前项的标签下标（行内位置）。"""
    candidates: list[tuple[str, int, bool]] = []
    for match in _INLINE_LABEL_CANDIDATE.finditer(line):
        position = match.start(1)
        if any(start <= offset + position < end for start, end, _open in spans):
            continue  # 公式内部的字母/数字不是选项标签
        previous = line[position - 1] if position else ""
        glued = bool(previous) and previous not in _INLINE_LABEL_BOUNDARY
        if glued and (previous == "\\"
                      or (previous.isascii() and previous.isalpha())):
            continue  # LaTeX 命令名或英文单词里的字母不碰
        candidates.append((_option_key(match.group(1)), position, glued))
    return {offset + position for position in _choice_chain(candidates)}
def _restore_inline_option_gaps(text: str) -> str:
    '整卷回填专用：行内选项缺分隔时补回一个空格，再交给既有解析。'
    if not isinstance(text, str) or not text:
        return text
    from jzo_plugin_sdk.content import latex_style_dict
    spans = latex_style_dict.math_spans(text)
    inserts: set[int] = set()
    offset = 0
    for line in text.split("\n"):
        inserts.update(_restore_line_gaps(line, offset, spans))
        offset += len(line) + 1
    if not inserts:
        return text
    pieces: list[str] = []
    last = 0
    for position in sorted(inserts):
        pieces.append(text[last:position])
        pieces.append(" ")
        last = position
    pieces.append(text[last:])
    return "".join(pieces)
def document_of(block: str, number: int, section: str = "") -> dict[str, Any]:
    """一块 Markdown → 契约题目；走既有 shapes＋parse_question 单段口径。"""
    from ..service import _document
    from ..intake import shapes
    from jzo_plugin_sdk.content import question_parser
    text = HEAD_RE.sub("", shapes.normalize(
        _split_inline_options(block))[0], count=1).strip()
    parsed = question_parser.parse_question(_restore_inline_option_gaps(text))
    options = [{"key": str(option.get("label") or ""),
                "content": str(option.get("text") or "")}
               for option in parsed.get("options") or [] if isinstance(option, dict)]
    return _document(str(parsed.get("stem") or text).strip(), options,
                     str(parsed.get("answer") or ""), int(parsed.get("blanks") or 0),
                     "", str(number), section=section)
def _mask_images(block: str) -> tuple[str, list[str]]:
    '把图片引用换成占位符，保留它在选项/题干里的位置。'
    refs: list[str] = []
    pattern = re.compile(_IMAGE_REF_RE.pattern + "|" + _HTML_IMAGE_RE.pattern, re.I)
    def replace(match: re.Match[str]) -> str:
        target = match.group(1) or match.group(2) or ""
        if not target:
            return ""
        refs.append(target.strip())
        return "@@JZOIMG%d@@" % (len(refs) - 1)
    return pattern.sub(replace, block), refs
_OPTION_ENDING_RE = re.compile(r"(?:[（(]\s*[）)]|\\fillin|_{2,})\s*$")
def _bind_unlabelled_images(lines: list[str], images: list[int]) -> str:
    """无任何 A-H 标签、题干以作答位收尾、后面只跟 2–4 张图 → 按 A–D 顺序绑。"""
    if not 2 <= len(images) <= 4:
        return ""
    image_set = set(images)
    last_text = max((index for index, line in enumerate(lines)
                     if line.strip() and index not in image_set), default=-1)
    if last_text < 0 or not _OPTION_ENDING_RE.search(lines[last_text].strip()):
        return ""
    if any(index < last_text for index in images):
        return ""
    if any(lines[index].strip() and index not in image_set
           for index in range(last_text + 1, len(lines))):
        return ""
    head = "\n".join(lines[:last_text + 1]).rstrip()
    body = ["%s. %s" % (chr(ord("A") + position), lines[index].strip())
            for position, index in enumerate(images)]
    return "\n".join([head] + body)
def _canonicalize_option_images(block: str) -> str:
    '把「标签与图片分行」的选项块补成 ``A. ![](images/a.jpg)`` 一行一项。'
    block = _flatten_inline_options(_canonicalize_image_label_pairs(block))
    split_block = _split_inline_options(block)
    lines = split_block.split("\n")
    labels: dict[int, tuple[str, str]] = {}
    images: list[int] = []
    for index, line in enumerate(lines):
        match = _OPTION_LINE_RE.match(line)
        if match:
            key = unicodedata.normalize("NFKC", match.group(1)).upper()
            labels[index] = (key, match.group(2).strip())
        elif _IMAGE_LINE_RE.match(line):
            images.append(index)
    if not labels:
        sealed = _bind_unlabelled_images(lines, images)
        return sealed or split_block
    if len(labels) < 2 or len(images) < 2:
        return split_block
    label_indexes = sorted(labels)
    keys = [labels[index][0] for index in label_indexes]
    if len(set(keys)) != len(keys) or keys != sorted(keys):
        return split_block
    first_label = label_indexes[0]
    first_key = labels[first_label][0]
    slots = ord(first_key) - ord("A")
    leading = [index for index in images if index < first_label]
    if slots < 0:
        return split_block
    if slots > 0 and len(leading) != slots:
        return split_block
    start = leading[0] if (slots > 0 and leading) else first_label
    block_images = [index for index in images if index >= start]
    if len(block_images) < 2:
        return split_block
    option_lines = set(label_indexes) | set(images)
    for index in range(start, len(lines)):
        if lines[index].strip() and index not in option_lines:
            return split_block
    built: list[str] = []
    head = "\n".join(lines[:start]).rstrip()
    if head.strip():
        built.append(head)
    for offset, index in enumerate(leading if slots > 0 else []):
        key = chr(ord(first_key) - len(leading) + offset)
        built.append("%s. %s" % (key, lines[index].strip()))
    if (slots == 0 and len(label_indexes) >= 2
            and len(block_images) == len(label_indexes)
            and all(not content for _key, content in labels.values())):
        for position, index in enumerate(label_indexes):
            key = labels[index][0]
            built.append("%s. %s" % (key, lines[block_images[position]].strip()))
        return "\n".join(built)
    for position, index in enumerate(label_indexes):
        key, content = labels[index]
        end = label_indexes[position + 1] if position + 1 < len(label_indexes) else len(lines)
        parts = ["%s." % key]
        if content:
            parts.append(content)
        parts.extend(lines[image].strip() for image in block_images
                     if index < image < end)
        built.append(" ".join(parts))
    return "\n".join(built)
def document_of_with_images(
        block: str, number: int, section: str = "", *, include_stem: bool = False
        ) -> tuple[Any, ...]:
    '一块 Markdown → (契约题目, {选项字母: [图片相对路径]}, [题干图位置])。'
    from ..service import _document
    from ..intake import shapes
    from jzo_plugin_sdk.content import question_parser
    masked, refs = _mask_images(_canonicalize_option_images(block))
    text = HEAD_RE.sub("", shapes.normalize(masked)[0], count=1).strip()
    parsed = question_parser.parse_question(_restore_inline_option_gaps(text))
    options: list[dict[str, str]] = []
    images_by_key: dict[str, list[str]] = {}
    for option in parsed.get("options") or []:
        if not isinstance(option, dict):
            continue
        key = str(option.get("label") or "").strip().upper()
        content = str(option.get("text") or "")
        indexes = [int(index) for index in _IMAGE_PLACEHOLDER_RE.findall(content)]
        content = _IMAGE_PLACEHOLDER_RE.sub("", content).strip()
        options.append({"key": key, "content": content})
        picked = [refs[index] for index in indexes
                  if 0 <= index < len(refs) and refs[index]]
        if key and picked:
            images_by_key[key] = picked
    stem_text = str(parsed.get("stem") or text)
    stem_refs: dict[int, str] = {}
    if include_stem:
        for index in _IMAGE_PLACEHOLDER_RE.findall(stem_text):
            position = int(index)
            if 0 <= position < len(refs) and refs[position]:
                stem_refs[position] = refs[position]
    else:
        stem_text = _IMAGE_PLACEHOLDER_RE.sub("", stem_text)
    document = _document(
        stem_text.strip(), options, str(parsed.get("answer") or ""),
        int(parsed.get("blanks") or 0), "", str(number), section=section)
    if include_stem:
        return document, images_by_key, stem_refs
    return document, images_by_key
def _image_bytes(package: dict[str, bytes], target: str) -> bytes:
    """按 Markdown 里的相对路径在结果包里找图；兼容去前缀/只留文件名。"""
    text = str(target or "").strip()
    if not text:
        return b""
    candidates = [text, text.lstrip("./"), text.split("?", 1)[0]]
    name = text.rsplit("/", 1)[-1]
    if name:
        candidates.append(name)
        candidates.append("images/" + name)
    for candidate in candidates:
        data = package.get(candidate)
        if data:
            return data
    return b""
_FIGURE_PAD_RATIO = 0.04
_FIGURE_PAD_MIN = 10
_FIGURE_PAD_MAX = 40
_FIGURE_EDGE_LIGHT = 200
def pad_figure_bytes(raw: bytes, *, ratio: float = _FIGURE_PAD_RATIO,
                     min_px: int = _FIGURE_PAD_MIN,
                     max_px: int = _FIGURE_PAD_MAX) -> bytes:
    """配图四周补白边（留白扩边）；四周已有 ``min_px`` 以上留白时原样返回（幂等）。"""
    if not raw:
        return raw
    try:
        from PIL import Image
        image = Image.open(io.BytesIO(raw))
        image.load()
        if image.mode == "P":
            image = image.convert("RGBA")
        elif image.mode not in ("RGB", "RGBA", "L"):
            image = image.convert("RGB")
        width, height = image.size
        if width <= 0 or height <= 0:
            return raw
        gray = image.convert("L")
        probe = max(1, min(max_px, width // 4, height // 4))
        def edge_depth(top: bool) -> int:
            depth = 0
            for index in range(probe):
                box = ((0, index, width, index + 1) if top
                       else (0, height - 1 - index, width, height - index))
                low, _high = gray.crop(box).getextrema()
                if low < _FIGURE_EDGE_LIGHT:
                    break
                depth += 1
            return depth
        def side_depth(left: bool) -> int:
            depth = 0
            for index in range(probe):
                box = ((index, 0, index + 1, height) if left
                       else (width - 1 - index, 0, width - index, height))
                low, _high = gray.crop(box).getextrema()
                if low < _FIGURE_EDGE_LIGHT:
                    break
                depth += 1
            return depth
        existing = min(edge_depth(True), edge_depth(False),
                       side_depth(True), side_depth(False))
        if existing >= min_px:
            return raw
        pad = min(max_px, max(min_px, int(round(min(width, height) * ratio))))
        if image.mode == "RGBA":
            canvas = Image.new("RGBA", (width + pad * 2, height + pad * 2),
                               (255, 255, 255, 255))
            canvas.paste(image, (pad, pad), image)
        elif image.mode == "L":
            canvas = Image.new("L", (width + pad * 2, height + pad * 2), 255)
            canvas.paste(image, (pad, pad))
        else:
            canvas = Image.new("RGB", (width + pad * 2, height + pad * 2),
                               (255, 255, 255))
            canvas.paste(image, (pad, pad))
        buffer = io.BytesIO()
        canvas.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:  # noqa: BLE001 - 加边失败保留原图，绝不拖垮挂图
        return raw
def _mime_of(data: bytes) -> str:
    """按魔数认图；不是 PNG/JPEG/WebP 返回空串。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return ""
def _ref_key(target: str) -> str:
    """图片相对路径归一：反斜杠换正斜杠、去掉 ``./`` 前缀。"""
    text = str(target or "").replace("\\", "/").strip()
    return text.lstrip("./")
def _layout_keys(target: str) -> list[str]:
    text = _ref_key(target)
    if not text:
        return []
    name = text.rsplit("/", 1)[-1]
    keys = [text, name]
    if name:
        keys.append("images/" + name)
    return [key for key in dict.fromkeys(keys) if key]
def _layout_index(layout: Any) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for record in layout if isinstance(layout, list) else []:
        if not isinstance(record, dict):
            continue
        path = str(record.get("path") or record.get("img_path") or "").strip()
        if not path:
            continue
        normalized = {"path": path, "page_idx": record.get("page_idx"),
                      "bbox": record.get("bbox")}
        for key in _layout_keys(path):
            index.setdefault(key, normalized)
    return index
def _layout_record(index: dict[str, dict[str, Any]],
                   target: str) -> dict[str, Any] | None:
    for key in _layout_keys(target):
        record = index.get(key)
        if record is not None:
            return record
    return None
def _stem_page_ok(record: dict[str, Any], page_no: int | None) -> bool:
    '版面页码与题目页码是否一致；``page_no<=1`` 视为「未回填的旧值」不拦截。'
    if not page_no or int(page_no) <= 1:
        return True
    page = record.get("page_idx")
    if page is None:
        return True
    try:
        return int(page) + 1 == int(page_no)
    except (TypeError, ValueError):
        return True
def _stem_margin(record: dict[str, Any]) -> bool:
    """图片中心落在右缘/上下装订边 → 判为页边水印图，不挂题干。"""
    bbox = record.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False
    try:
        x0, y0, x1, y1 = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return False
    center_x = (x0 + x1) / 2.0
    center_y = (y0 + y1) / 2.0
    return (center_x >= _STEM_RIGHT_MARGIN
            or center_y <= _STEM_EDGE_MARGIN
            or center_y >= 1.0 - _STEM_EDGE_MARGIN)
def _stem_blacklisted(raw: bytes, root: Any) -> bool:
    if not raw:
        return False
    try:
        from ...pending import image_blacklist
        return bool(image_blacklist.match_bytes(raw, root).hit)
    except Exception:  # noqa: BLE001 - 黑名单读失败不该打断整卷识别
        return False
def _looks_like_watermark(raw: bytes) -> bool:
    """浅灰单色水印图（如 B-106 Q17 的灰「考」字）没有深色墨迹：直接判水印。"""
    if not raw:
        return False
    try:
        from PIL import Image
        image = Image.open(io.BytesIO(raw))
        image.load()
        gray = image.convert("L")
        hist = gray.histogram()
        total = sum(hist)
        if total <= 0:
            return False
        darkest = next((level for level, count in enumerate(hist) if count), 255)
        dark_ratio = sum(hist[:128]) / float(total)
        return darkest >= 170 and dark_ratio < 0.002
    except Exception:  # noqa: BLE001 - 解不开图就按非水印处理，交给其它过滤
        return False
def batch_page_images(batch_id: str) -> list[bytes]:
    """批次的 200dpi 原卷页图字节（按页序）；读不到给空表，绝不打断整卷识别。"""
    from ...pending import assets, service
    try:
        data = service.list_batch_questions(batch_id)
    except Exception:  # noqa: BLE001 - 页图读不到只影响裁图增强
        return []
    pages = data.get("page_images") if isinstance(data, dict) else None
    if not isinstance(pages, list):
        return []
    out: list[bytes] = []
    for page in pages:
        uri = str((page or {}).get("uri") or "") if isinstance(page, dict) else ""
        name = uri.rsplit("/", 1)[-1]
        if not name:
            out.append(b"")
            continue
        try:
            out.append(assets.asset_path(name).read_bytes())
        except Exception:  # noqa: BLE001 - 单页读不到就留空占位
            out.append(b"")
    return out
def _recrop_from_page(raw: bytes, mime: str, record: dict[str, Any] | None,
                      pages: list[bytes] | None) -> bytes:
    'MinerU 裁出的图片常把外围方框的一条边切掉：用版面 bbox 外扩后回原页图重裁。'
    if not raw or not isinstance(record, dict) or not pages:
        return raw
    page_idx = record.get("page_idx")
    bbox = record.get("bbox")
    if page_idx is None or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return raw
    try:
        index = int(page_idx)
        x0, y0, x1, y1 = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return raw
    if index < 0 or index >= len(pages) or not pages[index]:
        return raw
    if not (x0 < x1 and y0 < y1) or x1 - x0 > 1.0 or y1 - y0 > 1.0:
        return raw
    try:
        from PIL import Image
        from ...ai.recognition import figure_frame
        page = Image.open(io.BytesIO(pages[index]))
        page.load()
        if page.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            page = page.convert("RGB")
        width, height = page.size
        raw_image = Image.open(io.BytesIO(raw))
        raw_width, raw_height = raw_image.size
        if width <= 0 or height <= 0 or raw_width <= 0 or raw_height <= 0:
            return raw
        left = max(0, int(round(x0 * width)))
        top = max(0, int(round(y0 * height)))
        right = min(width, int(round(x1 * width)))
        bottom = min(height, int(round(y1 * height)))
        if right <= left or bottom <= top:
            return raw
        ratio_w = (right - left) / float(raw_width)
        ratio_h = (bottom - top) / float(raw_height)
        if not (0.4 <= ratio_w <= 2.5 and 0.4 <= ratio_h <= 2.5):
            return raw
        pad_x = min(20, max(8, int(round((right - left) * 0.03))))
        pad_y = min(24, max(8, int(round((bottom - top) * 0.06))))
        left = max(0, left - pad_x)
        right = min(width, right + pad_x)
        top = max(0, top - pad_y)
        bottom = min(height, bottom + pad_y)
        try:
            gray = page.convert("L")
            left, top, right, bottom = figure_frame.expand_to_frame(
                gray, 160, width, height, left, top, right, bottom)
        except Exception:  # noqa: BLE001 - 方框线追不到就按留白后的框裁
            pass
        left, top, right, bottom = figure_frame.pad_outer(
            width, height, left, top, right, bottom)
        if right <= left or bottom <= top:
            return raw
        if (right - left) * (bottom - top) < raw_width * raw_height:
            return raw
        crop = page.crop((left, top, right, bottom))
        buffer = io.BytesIO()
        if mime == "image/jpeg":
            if crop.mode != "RGB":
                crop = crop.convert("RGB")
            crop.save(buffer, format="JPEG", quality=95)
        else:
            crop.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:  # noqa: BLE001 - 重裁失败保留 MinerU 原图
        return raw
def attach_stem_images(document: dict[str, Any],
                       stem_refs: dict[int, str] | None,
                       package: dict[str, bytes] | None, *,
                       layout: list[dict[str, Any]] | None = None,
                       page_no: int | None = None,
                       blacklist_root: Any = None,
                       pages: list[bytes] | None = None) -> list[dict[str, str]]:
    '把题干里的图片占位换成 ``asset://`` 引用，并返回 assets 清单。'
    if not isinstance(document, dict) or not isinstance(stem_refs, dict):
        return []
    stem = document.get("stem")
    if not isinstance(stem, str) or not stem:
        return []
    package = package if isinstance(package, dict) else {}
    images = document.setdefault("images", [])
    if not isinstance(images, list):
        return []
    number = document_no(document) or 0
    layout_index = _layout_index(layout)
    candidates: list[dict[str, Any]] = []
    for position in sorted(stem_refs):
        ref = str(stem_refs[position] or "")
        raw = _image_bytes(package, ref)
        mime = _mime_of(raw)
        if not raw or not mime:
            continue
        if _stem_blacklisted(raw, blacklist_root):
            continue
        record = _layout_record(layout_index, ref) if layout_index else None
        if record and pages:
            raw = _recrop_from_page(raw, mime, record, pages)
        candidates.append({"position": position, "ref": ref, "raw": raw,
                           "mime": mime, "record": record})
    if not candidates:
        document["stem"] = _IMAGE_PLACEHOLDER_RE.sub("", stem)
        return []
    def allowed_item(item: dict[str, Any]) -> bool:
        if _looks_like_watermark(item["raw"]):
            return False
        record = item.get("record")
        if not record:
            return True
        return (_stem_page_ok(record, page_no)
                and not _stem_margin(record))
    allowed = [item for item in candidates if allowed_item(item)]
    if not allowed:
        allowed = [item for item in candidates
                   if not _looks_like_watermark(item["raw"])]
    picked: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    for item in allowed:
        key = _ref_key(item["ref"])
        if key in seen_refs:
            continue
        seen_refs.add(key)
        picked.append(item)
    if not picked:
        document["stem"] = _IMAGE_PLACEHOLDER_RE.sub("", stem)
        return []
    assets: list[dict[str, str]] = []
    positions: dict[int, str] = {}
    counter = 0
    for item in picked:
        image_id = "img_fig_stem_%d_%d" % (number, counter)
        while any(str(row.get("id") or "") == image_id for row in images
                  if isinstance(row, dict)):
            counter += 1
            image_id = "img_fig_stem_%d_%d" % (number, counter)
        counter += 1
        images.append({"id": image_id, "role": "stem", "uri": ""})
        positions[int(item["position"])] = image_id
        padded = pad_figure_bytes(item["raw"])
        assets.append({
            "id": image_id,
            "data_url": "data:%s;base64,%s" % (
                _mime_of(padded) or item["mime"],
                base64.b64encode(padded).decode("ascii")),
        })
    def replace(match: re.Match[str]) -> str:
        position = int(match.group(1))
        image_id = positions.get(position)
        return "![](asset://%s)" % image_id if image_id else ""
    document["stem"] = _IMAGE_PLACEHOLDER_RE.sub(replace, stem)
    return assets
def attach_option_images(document: dict[str, Any],
                         refs_by_key: dict[str, list[str]],
                         package: dict[str, bytes] | None) -> list[dict[str, str]]:
    '把选项图挂进文档，并返回交给 ``save_draft`` 的 assets 清单。'
    if not isinstance(document, dict) or not refs_by_key:
        return []
    package = package if isinstance(package, dict) else {}
    number = document_no(document)
    options = [option for option in document.get("options") or []
               if isinstance(option, dict)]
    by_key = {str(option.get("key") or "").strip().upper(): option
              for option in options}
    images = document.setdefault("images", [])
    if not isinstance(images, list):
        return []
    assets: list[dict[str, str]] = []
    for key, refs in refs_by_key.items():
        option = by_key.get(key)
        if option is None:
            continue
        existing = option.get("image_ids")
        image_ids = list(existing) if isinstance(existing, list) else []
        for position, ref in enumerate(refs):
            if len(image_ids) >= 4:
                break
            raw = _image_bytes(package, ref)
            mime = _mime_of(raw)
            if not raw or not mime:
                continue
            image_id = "img_opt_%d_%s_%d" % (number or 0, key.lower(), position)
            if any(str(item.get("id") or "") == image_id for item in images
                   if isinstance(item, dict)):
                continue
            images.append({"id": image_id, "role": "option",
                           "option_key": key, "uri": ""})
            image_ids.append(image_id)
            padded = pad_figure_bytes(raw)
            assets.append({
                "id": image_id,
                "data_url": "data:%s;base64,%s" % (
                    _mime_of(padded) or mime,
                    base64.b64encode(padded).decode("ascii")),
            })
        if image_ids:
            option["image_ids"] = image_ids
    from jzo_plugin_sdk.content import question_rules
    question_rules.reclassify_option_figures(document)
    return assets
def attach_solution_images(document: dict[str, Any],
                           package: dict[str, bytes] | None,
                           warnings: list[str] | None = None) -> list[dict[str, str]]:
    '把解析正文里的 Markdown 图片挂成 ``role="solution"`` 的资源；取不到图就告警并移除引用。'
    if not isinstance(document, dict):
        return []
    solution = document.get("solution")
    if not isinstance(solution, str) or not solution:
        return []
    package = package if isinstance(package, dict) else {}
    images = document.setdefault("images", [])
    if not isinstance(images, list):
        return []
    number = document_no(document) or 0
    assets: list[dict[str, str]] = []
    pattern = re.compile(_IMAGE_REF_RE.pattern + "|" + _HTML_IMAGE_RE.pattern, re.I)
    counter = 0
    dropped = [False]
    def replace(match: re.Match[str]) -> str:
        nonlocal counter
        target = str(match.group(1) or match.group(2) or "").strip()
        if not target or target.startswith((
                "/static/", "asset://", "data:", "http://", "https://")):
            return match.group(0)
        raw = _image_bytes(package, target)
        mime = _mime_of(raw)
        if not raw or not mime:
            dropped[0] = True
            if warnings is not None:
                warnings.append(
                    "第 %s 题：解析配图 %s 既无原 PDF bbox 裁图也无结果包原图，已移除引用"
                    % (number or "?", target))
            return ""
        image_id = "img_sol_%d_%d" % (number, counter)
        counter += 1
        if not any(str(item.get("id") or "") == image_id for item in images
                   if isinstance(item, dict)):
            images.append({"id": image_id, "role": "solution", "uri": ""})
            padded = pad_figure_bytes(raw)
            assets.append({
                "id": image_id,
                "data_url": "data:%s;base64,%s" % (
                    _mime_of(padded) or mime,
                    base64.b64encode(padded).decode("ascii")),
            })
        return "![](asset://%s)" % image_id
    text = pattern.sub(replace, solution)
    if dropped[0]:
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    document["solution"] = text
    return assets
def document_no(document: dict[str, Any]) -> int | None:
    """题目文档里的原卷题号；取不到返回 None。"""
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    match = re.search(r"\d{1,3}", str(source.get("question_no") or ""))
    return int(match.group()) if match else None
def region_anchors(batch_id: str) -> dict[int, str]:
    """批次页区域文字 → {题号: 区域原文}；读不到或结构不符给空字典，绝不打断识别。"""
    from ...pending import service
    try:
        data = service.list_batch_questions(batch_id)
    except Exception:  # noqa: BLE001 - 读库失败不该打断整卷识别
        return {}
    pages = data.get("page_images") if isinstance(data, dict) else None
    if not isinstance(pages, list):
        return {}
    anchors: dict[int, str] = {}
    for page in pages:
        regions = page.get("regions") if isinstance(page, dict) else None
        if not isinstance(regions, list):
            continue
        for region in regions:
            if not isinstance(region, dict):
                continue
            try:
                number = int(region.get("no") or 0)
            except (TypeError, ValueError):
                continue
            text = region.get("text")
            if not isinstance(text, str):
                continue
            text = _NUMBER_LEAD_RE.sub("", text.strip(), count=1).strip()
            if number > 0 and text:
                anchors[number] = text
    return anchors
_LATEX_SYMBOLS = {
    "\\sqrt": "√", "\\triangle": "△", "\\angle": "∠", "\\cdot": "·",
    "\\times": "×", "\\leq": "≤", "\\le": "≤", "\\geq": "≥", "\\ge": "≥",
    "\\neq": "≠", "\\ne": "≠", "\\pi": "π", "\\in": "∈",
}
_STRIP_CHARS = set(" \t\r\n\u3000$\\{}_&,，.。、;；:：()（）[]【】〔〕'\"“”‘’")
_PREFIX_SIZES = (12, 10, 8, 6)
_MIN_ANCHOR = 4
_MIN_HEAD = 20
_MIN_TAIL = 10
def _normalize(text: str) -> tuple[str, list[int]]:
    """比对归一：返回（归一后串，归一字符→原文下标）；只找切点，绝不回写原文。"""
    text = unicodedata.normalize("NFKC", text).replace("\u2212", "-")
    chars: list[str] = []
    origin: list[int] = []
    index, total = 0, len(text)
    while index < total:
        char = text[index]
        if char == "\\":
            end = index + 1
            while end < total and text[end].isalpha():
                end += 1
            symbol = _LATEX_SYMBOLS.get(text[index:end])
            if symbol is not None:
                chars.append(symbol)
                origin.append(index)
            index = end if end > index + 1 else index + 1
            continue
        if char == "^":  # ^2 / ^3 幂次拉平成普通数字（NFKC 后 ²/³ 也是数字）
            index += 1
            continue
        if char in _STRIP_CHARS:
            index += 1
            continue
        chars.append(char)
        origin.append(index)
        index += 1
    return "".join(chars), origin
def _cut_problem(block_text: str, cut: int) -> str:
    """切点安全检查；不安全返回原因，安全返回空串。"""
    if cut < _MIN_HEAD:
        return "切点太靠前（前段不足 %d 字）" % _MIN_HEAD
    if len(block_text) - cut < _MIN_TAIL:
        return "切点后正文太短（不足 %d 字）" % _MIN_TAIL
    if not block_text[:cut].strip():
        return "切完原题块会变空"
    if not block_text[cut:].strip():
        return "切完新题块会变空"
    return ""
def _find_cut(block_text: str, anchor_text: str) -> tuple[int | None, str]:
    """在块里找锚点前缀的切点；返回（原文下标或 None，没切成的说明）。"""
    norm_block, block_map = _normalize(block_text)
    norm_anchor, _ = _normalize(anchor_text)
    if len(norm_anchor) < _MIN_ANCHOR:
        return None, "本地锚点太短（不足 %d 字）" % _MIN_ANCHOR
    sizes = [size for size in _PREFIX_SIZES if size <= len(norm_anchor)]
    unsafe = ""
    for size in sizes or [len(norm_anchor)]:
        position = norm_block.find(norm_anchor[:size])
        if position < 0:
            continue
        cut = block_map[position]
        reason = _cut_problem(block_text, cut)
        if not reason:
            return cut, ""
        unsafe = unsafe or reason
    return None, unsafe or "在 Markdown 里找不到锚点前缀"
def repair(parsed: list[tuple[int, str]], expected_numbers: list[int],
           anchors: dict[int, str]) -> tuple[list[tuple[int, str]], list[str]]:
    '按本地锚点把缺失题从上一题块切出，返回（新 parsed，说明列表）。'
    blocks: list[list[Any]] = [[number, text] for number, text in parsed]
    notes: list[str] = []
    present = {number for number, _text in blocks}
    missing = [number for number in sorted(expected_numbers) if number not in present]
    for number in missing:
        anchor = anchors.get(number) if isinstance(anchors, dict) else None
        if not isinstance(anchor, str) or not anchor.strip():
            notes.append("第 %d 题缺本地页区域文字，保留占位" % number)
            continue
        order = [pos for pos in range(len(blocks)) if blocks[pos][0] < number]
        order.sort(key=lambda pos: blocks[pos][0], reverse=True)
        order += [pos for pos in range(len(blocks)) if blocks[pos][0] >= number]
        placed, unsafe = False, ""
        for pos in order:
            source_number, block_text = blocks[pos][0], blocks[pos][1]
            cut, reason = _find_cut(block_text, anchor)
            if cut is None:
                unsafe = unsafe or reason
                continue
            blocks[pos][1] = block_text[:cut].rstrip()
            blocks.insert(pos + 1, [number, block_text[cut:]])
            notes.append("第 %d 题按本地页区域锚点从第 %d 题块补拆"
                         % (number, source_number))
            placed = True
            break
        if not placed:
            notes.append("第 %d 题没补拆：%s，保留占位"
                         % (number, unsafe or "找不到可用的锚点切点"))
    return [(number, text) for number, text in blocks], notes
