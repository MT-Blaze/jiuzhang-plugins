'AI 整卷回填校验归一：题型/选项/答案/源文片段/难度模块校验。'
from __future__ import annotations
import re
import unicodedata
from typing import Any
from ...ai.recognition import fields as ai_fields
from .ai_backfill_common import CHOICE_TYPES, TYPES, catalog_data
_IMG_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)")
_COVER_STEM_RE = re.compile(
    r"考生注意|注意事项|答题前|考生作答|答题须知|考生须知|考试须知|"
    r"本试卷满分|试卷满分|本卷命题范围|密封线|准考证号")
_LATEX_ALIASES = {
    "\\le": "≤", "\\leq": "≤", "\\leqslant": "≤",
    "\\ge": "≥", "\\geq": "≥", "\\geqslant": "≥",
    "\\ne": "≠", "\\neq": "≠", "\\lt": "<", "\\gt": ">",
    "\\cdot": "·", "\\times": "×", "\\pi": "π",
    "\\circ": "°", "\\degree": "°",
    "\\cdots": "…", "\\ldots": "…", "\\dots": "…",
    "\\triangle": "△", "\\angle": "∠", "\\in": "∈", "\\because": "∵",
    "\\therefore": "∴", "\\cup": "∪", "\\cap": "∩", "\\varnothing": "∅",
    "\\emptyset": "∅",
}
_STRIP_COMMANDS = (
    "\\left", "\\right", "\\,", "\\;", "\\!", "\\quad", "\\qquad",
    "\\mathrm", "\\text", "\\mathbf", "\\operatorname",
)
_STRIP_CHARS_RE = re.compile(
    r"[\s$\\{}_^·•.,，。、;；:：!！?？()（）\[\]【】<>≤≥=+\-−*/|~'\"“”‘’]")
def _norm_match_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"\\(?:dfrac|tfrac)\b", r"\\frac", text)
    for token in _STRIP_COMMANDS:
        text = text.replace(token, "")
    text = _IMG_RE.sub("", text)
    text = re.sub(r"\\[A-Za-z]+",
                  lambda m: _LATEX_ALIASES.get(m.group(0), m.group(0)), text)
    text = _STRIP_CHARS_RE.sub("", text)
    return text.lower()
def _source_match(value: Any, source_norm: str) -> bool:
    norm = _norm_match_text(value)
    if not norm:
        return True
    if len(norm) <= 48:
        return norm in source_norm
    if norm in source_norm:
        return True
    window = 24
    chunks = [norm[i:i + window] for i in range(0, len(norm), window)]
    hit = sum(1 for chunk in chunks if chunk in source_norm)
    return bool(chunks) and hit / len(chunks) >= 0.6
def _image_refs(value: Any) -> list[str]:
    return [str(match).strip() for match in _IMG_RE.findall(str(value or ""))]
def _normalize_type(value: Any) -> str:
    text = str(value or "").strip().lower()
    aliases = {
        "single": "single_choice", "单选": "single_choice",
        "单选题": "single_choice", "单项选择": "single_choice",
        "multiple": "multiple_choice", "多选": "multiple_choice",
        "多选题": "multiple_choice", "多项选择": "multiple_choice",
        "fill_in_blank": "fill_blank", "fill": "fill_blank",
        "blank": "fill_blank", "填空": "fill_blank", "填空题": "fill_blank",
        "解答": "solution", "解答题": "solution",
        "证明": "proof", "证明题": "proof",
    }
    text = aliases.get(text, text)
    return text if text in TYPES else ""
def _reconcile_type(ai_type: str, section_kind: Any) -> tuple[str, str]:
    """大题标题（本地切题跟踪到的题型）优先；AI proof 在解答题下归一为 solution。"""
    section = _normalize_type(section_kind)
    if not ai_type:
        return section or "solution", ""
    if section and section != ai_type:
        return section, "题型按大题标题归一：%s→%s" % (ai_type, section)
    return ai_type, ""
def _choice_keys(record: dict[str, Any], option_keys: list[str]) -> tuple[list[str], str]:
    raw_keys = record.get("answer_keys")
    keys: list[str] = []
    if isinstance(raw_keys, list):
        for item in raw_keys:
            text = str(item or "").strip().upper()
            if not re.fullmatch(r"[A-H]", text):
                return [], "answer_keys 含非法字母：%r" % (item,)
            if text not in keys:
                keys.append(text)
    if not keys:
        answer = str(record.get("answer") or "").strip()
        compact = re.sub(r"[\s,，、;；$]", "", answer).upper()
        if compact:
            if re.fullmatch(r"[A-H]{1,8}", compact):
                keys = list(dict.fromkeys(compact))
            else:
                return [], "选择题答案不是纯选项字母：%r" % (answer[:40],)
    if not keys:
        return [], ""
    missing = [key for key in keys if key not in option_keys]
    if missing:
        return [], "答案字母 %s 不在选项里" % "".join(missing)
    return keys, ""
def _option_problems(options: Any, source_norm: str,
                     md_text: str) -> tuple[list[dict[str, str]], list[str]]:
    problems: list[str] = []
    cleaned: list[dict[str, str]] = []
    if not isinstance(options, list):
        return [], ["options 不是数组"]
    for index, row in enumerate(options):
        if not isinstance(row, dict):
            problems.append("第 %d 个选项不是对象" % (index + 1))
            continue
        key = str(row.get("key") or "").strip().upper()
        content = str(row.get("content") or "").strip()
        # 模型偶尔把选项标号也写进 content（"A. …"）：同标的号前缀剥掉再对原文。
        if key:
            content = re.sub(r"^\s*[（(]?" + re.escape(key) + r"[)）]?\s*[.．、:：]\s*",
                             "", content).strip()
        if not re.fullmatch(r"[A-H]", key):
            problems.append("选项标号非法：%r" % (row.get("key"),))
            continue
        if not content and not _image_refs(row.get("content")):
            problems.append("选项 %s 内容为空" % key)
            continue
        if source_norm and content and not _source_match(content, source_norm):
            problems.append("选项 %s 在原文找不到（疑似改写）" % key)
        if md_text:
            for ref in _image_refs(content):
                if ref.startswith(("http://", "https://", "/static/",
                                   "asset://", "data:")):
                    continue
                if ref.replace("\\", "/").lstrip("./") not in md_text.replace("\\", "/"):
                    problems.append("选项 %s 图片引用不在原文：%s" % (key, ref))
        cleaned.append({"key": key, "content": content})
    keys_ = [row["key"] for row in cleaned]
    if len(set(keys_)) != len(keys_):
        problems.append("选项标号重复")
    if not 2 <= len(cleaned) <= 12:
        problems.append("选项数量非法：%d" % len(cleaned))
    cleaned.sort(key=lambda row: row["key"])
    return cleaned, problems
def _validate_with_source(record: dict[str, Any], number: int, section_kind: Any,
                          source_norm: str, md_text: str,
                          catalog: dict[str, Any] | None = None,
                          has_source_answers: bool = False
                          ) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    original = dict(record)
    try:
        record_no = int(original.get("question_no"))
    except (TypeError, ValueError):
        record_no = 0
    if record_no != number:
        return None, ["question_no 与请求题号不符：%r≠%d"
                      % (original.get("question_no"), number)], []
    ai_type = _normalize_type(original.get("type"))
    if not ai_type:
        return None, ["题型非法：%r" % (original.get("type"),)], []
    data = catalog_data(catalog)
    final_type, type_note = _reconcile_type(ai_type, section_kind)
    warnings = [type_note] if type_note else []
    field_notes: list[str] = []
    normalized_fields = ai_fields.normalize_ai_fields(
        {"difficulty": original.get("difficulty"),
         "module_code": original.get("module_code") or original.get("module")},
        {"modules": data.get("modules") or []}, field_notes)
    difficulty = str(normalized_fields.get("difficulty") or "L3")
    module_code = str(normalized_fields.get("module_code") or "")
    warnings.extend("元数据：%s" % note for note in field_notes)
    problems: list[str] = []
    stem = str(original.get("stem") or "").strip()
    lead = re.match(r"^\s*(?:第\s*)?%d\s*(?:题)?\s*[.．、:：)）]\s*" % number, stem)
    if lead:
        stem = stem[lead.end():].lstrip()
        warnings.append("已去除题干开头的题号前缀")
    solution = str(original.get("solution") or "").strip()
    answer = str(original.get("answer") or "").strip()
    if not stem:
        problems.append("题干为空")
    if stem and _COVER_STEM_RE.search(stem):
        problems.append("题干混入卷头/说明区")
    if source_norm and stem and not _source_match(stem, source_norm):
        problems.append("题干关键片段在原文找不到（疑似改写/幻觉）")
    if source_norm and solution and not _source_match(solution, source_norm):
        problems.append("解析关键片段在原文找不到（疑似改写/幻觉）")
    if md_text:
        for field_name, value in (("stem", stem), ("solution", solution)):
            for ref in _image_refs(value):
                if ref.startswith(("http://", "https://", "/static/", "asset://",
                                   "data:", "bbox:")):
                    continue  # bbox: 是云端整页转写的配图框标记，不是文件路径
                if ref.replace("\\", "/").lstrip("./") not in md_text.replace("\\", "/"):
                    problems.append("%s 图片引用不在原文：%s" % (field_name, ref))
    options: list[dict[str, str]] = []
    answer_keys: list[str] = []
    if final_type in CHOICE_TYPES:
        options, option_issues = _option_problems(original.get("options"),
                                                  source_norm, md_text)
        problems.extend(option_issues)
        option_keys = [row["key"] for row in options]
        answer_keys, key_issue = _choice_keys(original, option_keys)
        if key_issue:
            problems.append(key_issue)
        elif answer_keys:
            if final_type == "single_choice" and len(answer_keys) != 1:
                problems.append("单选题答案必须恰好 1 个字母")
            elif final_type == "multiple_choice" and not 2 <= len(answer_keys) <= 8:
                problems.append("多选题答案需 2–8 个字母")
        elif answer and not answer_keys:
            warnings.append("选择题答案为空")
    else:
        if original.get("options"):
            warnings.append("非选择题忽略 AI 返回的 options")
    if has_source_answers and not answer and not solution:
        warnings.append("源文有答案区但 AI 未返回答案/解析")
    if problems:
        return None, problems, warnings
    normalized = {
        "question_no": number,
        "type": final_type,
        "stem": stem,
        "options": options,
        "answer": "".join(answer_keys) if final_type in CHOICE_TYPES else answer,
        "answer_keys": answer_keys,
        "solution": solution,
        "difficulty": difficulty,
        "module_code": module_code,
    }
    return normalized, [], warnings
def validate_record(record: dict[str, Any], number: int,
                    section_kind: Any = None,
                    catalog: dict[str, Any] | None = None
                    ) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    """无源文口径的单题校验（测试/预检用）；正式提取走 _validate_with_source。"""
    return _validate_with_source(record, number, section_kind, "", "",
                                 catalog=catalog)
