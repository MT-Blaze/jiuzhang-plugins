"""组卷配置与请求载荷的规范化。

前后端共用同一份字段口径：所有参数全放开、默认值照搬参考项目
（exam-zh 默认 A4 / 1in 页边距 / Times + STIX + Fandol，字号行距取
``PAPER_TYPOGRAPHY_BP``，解答题留白 exam_19=0cm、其余=7cm）。
"""

from __future__ import annotations

import math
import re
from typing import Any

PAPER_TYPES = ("exam_19", "exam", "quiz", "practice")
ANSWER_MODES = ("with_questions", "answers_only")
OUTPUT_MODES = ("student", "inplace", "explain", "answers", "sheet")
VIEW_MODES = ("edit", "pdf")
FONT_LATIN = ("times", "termes", "stix", "xits", "lm", "newcm", "garamond", "pala")
FONT_MATH = ("stix", "termes", "xits", "newcm")
FONT_CJK = ("fandol", "windows", "mac", "ubuntu")
NUMBER_MODES = ("auto", "continuous", "gaokao19")
MAX_MARGIN_CM = 6.0
MIN_MARGIN_CM = 0.8
MAX_SOLUTION_SPACE_CM = 30.0
SOLUTION_LINE_CM = 21.84 * 2.54 / 96
SOLUTION_LINE_BP = 21.84 * 72 / 96
MAX_QUESTIONS = 200
MAX_TITLE = 120
MAX_OVER_CM = 500_000
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

SECTION_ORDER = ("single_choice", "multiple_choice", "fill_blank", "solution", "proof")
DEFAULT_NOTICES = (
    "答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。",
    "回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，"
    "如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。"
    "写在本试卷上无效。",
    "考试结束后，将本试卷和答题卡一并交回。",
)
DEFAULT_SHEET_NOTICES = (
    "答题前，考生务必用黑色字迹的钢笔或签字笔将考场号、座位号、姓名和考生号填写在答题卡上，"
    "并用2B铅笔将考生号对应的数字涂黑。",
    "选择题的选出每小题答案后，用2B铅笔把答题卡上对应题目的答案标号涂黑。"
    "如需改动，用橡皮擦擦干净后，再选其它答案标号涂黑。非选择题的答案不能超出指定答题区域。",
    "答题卡保持卡面整洁，不要折叠和弄破。",
)
TYPE_LABELS = {
    "single_choice": "选择题",
    "multiple_choice": "多选题",
    "fill_blank": "填空题",
    "solution": "解答题",
    "proof": "解答题",
}
DEFAULT_SECTION_LABELS = dict(TYPE_LABELS)
TYPE_SHORT_LABELS = {
    "single_choice": "单选题",
    "multiple_choice": "多选题",
    "fill_blank": "填空题",
    "solution": "解答题",
    "proof": "解答题",
}
TYPE_TITLES = {
    "single_choice": "选择题",
    "multiple_choice": "多选题",
    "fill_blank": "填空题",
    "solution": "解答题",
    "proof": "解答题",
}
EXAM_19_STARTS = {
    "single_choice": 1,
    "multiple_choice": 9,
    "fill_blank": 12,
    "solution": 15,
}

_TYPOGRAPHY_DEFAULTS = {
    "title_size": 18.0, "title_leading": 24.0,
    "subject_size": 14.0, "subject_leading": 19.0,
    "subtitle_size": 10.5, "subtitle_leading": 16.0,
    "section_size": 11.0, "section_leading": 16.0,
    "body_size": 10.5, "body_leading": SOLUTION_LINE_BP,
}
_SCORE_DEFAULTS = {
    "single_choice": 5, "multiple_choice": 5, "fill_blank": 5,
    "solution": 12, "proof": 12,
}


def _text(value: Any, limit: int, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    if any(ord(ch) < 0x20 and ch not in "\n\t" for ch in text):
        text = "".join(ch for ch in text if ord(ch) >= 0x20 or ch in "\n\t")
    return text[:limit]


def _number(value: Any, minimum: float, maximum: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return round(max(minimum, min(maximum, number)), 2)


def _integer(value: Any, minimum: int, maximum: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _choice(value: Any, allowed: tuple[str, ...], default: str) -> str:
    text = str(value or "").strip()
    return text if text in allowed else default


def _text_list(value: Any, limit: int, default: tuple[str, ...] = ()) -> list[str]:
    if not isinstance(value, list):
        return list(default)
    out: list[str] = []
    for item in value[:limit]:
        text = _text(item, 200)
        if text:
            out.append(text)
    return out


def _labels(raw: Any) -> dict[str, str]:
    source = raw if isinstance(raw, dict) else {}
    return {
        key: _text(source.get(key), 24, TYPE_LABELS[key]) or TYPE_LABELS[key]
        for key in SECTION_ORDER
    }


def normalize_config(raw: Any, *, fallback_type: str = "exam") -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    paper_type = _choice(source.get("paper_type"), PAPER_TYPES, fallback_type)
    default_space = 0.0 if paper_type == "exam_19" else 7.0

    raw_components = source.get("components") if isinstance(
        source.get("components"), dict) else {}
    cover_raw = raw_components.get("cover") if isinstance(
        raw_components.get("cover"), dict) else {}
    notice_raw = raw_components.get("notice") if isinstance(
        raw_components.get("notice"), dict) else {}
    candidate_raw = raw_components.get("candidate") if isinstance(
        raw_components.get("candidate"), dict) else {}
    sections_raw = raw_components.get("sections") if isinstance(
        raw_components.get("sections"), dict) else {}
    area_raw = raw_components.get("answer_area") if isinstance(
        raw_components.get("answer_area"), dict) else {}
    header_raw = raw_components.get("page_header") if isinstance(
        raw_components.get("page_header"), dict) else {}
    footer_raw = raw_components.get("page_footer") if isinstance(
        raw_components.get("page_footer"), dict) else {}
    sheet_raw = raw_components.get("answer_sheet") if isinstance(
        raw_components.get("answer_sheet"), dict) else {}

    page_raw = source.get("page") if isinstance(source.get("page"), dict) else {}
    fonts_raw = source.get("fonts") if isinstance(source.get("fonts"), dict) else {}
    typo_raw = source.get("typography") if isinstance(source.get("typography"), dict) else {}
    answer_raw = source.get("answer") if isinstance(source.get("answer"), dict) else {}
    output_raw = source.get("output") if isinstance(source.get("output"), dict) else {}
    scores_raw = source.get("scores") if isinstance(source.get("scores"), dict) else {}

    number_mode = _choice(sections_raw.get("number_mode"), NUMBER_MODES,
                          "gaokao19" if paper_type == "exam_19" else "continuous")
    if number_mode == "auto":
        number_mode = "gaokao19" if paper_type == "exam_19" else "continuous"
    order_raw = sections_raw.get("order")
    order = [item for item in order_raw if item in SECTION_ORDER] if isinstance(
        order_raw, list) else []
    order = list(dict.fromkeys(order + list(SECTION_ORDER)))

    typography = {
        key: _number(typo_raw.get(key), 6.0, 60.0, default)
        for key, default in _TYPOGRAPHY_DEFAULTS.items()
    }
    scores = {
        key: _integer(scores_raw.get(key), 0, 100, default)
        for key, default in _SCORE_DEFAULTS.items()
    }
    components = {
        "cover": {
            "enabled": _bool(cover_raw.get("enabled"), True),
            "show_secret": _bool(cover_raw.get("show_secret"), True),
            "show_exam_info": _bool(cover_raw.get("show_exam_info"), True),
            "subject": _text(cover_raw.get("subject"), 24, "数学") or "数学",
            "minutes": _integer(cover_raw.get("minutes"), 1, 600, 120),
        },
        "notice": {
            "enabled": _bool(notice_raw.get("enabled"), True),
            "title": _text(notice_raw.get("title"), 24, "注意事项：") or "注意事项：",
            "items": _text_list(notice_raw.get("items"), 12, DEFAULT_NOTICES),
        },
        "candidate": {
            "enabled": _bool(candidate_raw.get("enabled"), False),
            "layout": _choice(candidate_raw.get("layout"), ("inline", "block"), "inline"),
            "fields": _text_list(candidate_raw.get("fields"), 8, ("姓名", "班级", "考号")),
        },
        "sections": {
            "enabled": _bool(sections_raw.get("enabled"), True),
            "show_scores": _bool(sections_raw.get("show_scores"), True),
            "show_description": _bool(sections_raw.get("show_description"), True),
            "number_mode": number_mode,
            "labels": _labels(sections_raw.get("labels")),
            "order": order,
        },
        "questions": {"enabled": True},
        "answer_area": {
            "enabled": _bool(area_raw.get("enabled"), True),
            "solution_space_cm": _number(area_raw.get("solution_space_cm"), 0.0,
                                         MAX_SOLUTION_SPACE_CM, default_space),
            "show_space": _bool(area_raw.get("show_space"), True),
        },
        "page_header": {
            "enabled": _bool(header_raw.get("enabled"), False),
            "text": _text(header_raw.get("text"), 80, ""),
        },
        "page_footer": {
            "enabled": _bool(footer_raw.get("enabled"), True),
            "text": _text(footer_raw.get("text"), 100,
                          "数学  第 {page} 页（共 {pages} 页）"),
        },
        "answer_sheet": {
            "enabled": _bool(sheet_raw.get("enabled"), paper_type == "exam_19"),
            "title": _text(sheet_raw.get("title"), 60,
                           "数学答题卡") or "数学答题卡",
            "exam_title": _text(sheet_raw.get("exam_title"), 80,
                                "普通高等学校招生全国统一考试"),
            "notice_items": _text_list(sheet_raw.get("notice_items"), 8,
                                       DEFAULT_SHEET_NOTICES),
            "fields": _text_list(sheet_raw.get("fields"), 8,
                                 ("考场号", "座位号", "姓名", "班级")),
        },
    }
    return {
        "paper_type": paper_type,
        "components": components,
        "page": {
            "margin_top": _number(page_raw.get("margin_top"), MIN_MARGIN_CM,
                                  MAX_MARGIN_CM, 2.54),
            "margin_bottom": _number(page_raw.get("margin_bottom"), MIN_MARGIN_CM,
                                     MAX_MARGIN_CM, 2.54),
            "margin_left": _number(page_raw.get("margin_left"), MIN_MARGIN_CM,
                                   MAX_MARGIN_CM, 2.54),
            "margin_right": _number(page_raw.get("margin_right"), MIN_MARGIN_CM,
                                    MAX_MARGIN_CM, 2.54),
        },
        "fonts": {
            "latin": _choice(fonts_raw.get("latin"), FONT_LATIN, "times"),
            "math": _choice(fonts_raw.get("math"), FONT_MATH, "stix"),
            "cjk": _choice(fonts_raw.get("cjk"), FONT_CJK, "fandol"),
        },
        "typography": typography,
        "answer": {
            "mode": _choice(answer_raw.get("mode"), ANSWER_MODES, "with_questions"),
            "append_to_paper": _bool(answer_raw.get("append_to_paper"), False),
        },
        "output": {
            "default_view": _choice(output_raw.get("default_view"), VIEW_MODES, "edit"),
            "default_mode": _choice(output_raw.get("default_mode"), OUTPUT_MODES, "student"),
            "zoom": _number(output_raw.get("zoom"), 0.5, 1.6, 1.0),
        },
        "scores": scores,
        "title": _text(source.get("title"), MAX_TITLE, ""),
        "subtitle": _text(source.get("subtitle"), MAX_TITLE, ""),
    }


def normalize_template(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    template_id = _text(source.get("id"), 64, "")
    if not ID_RE.fullmatch(template_id or ""):
        raise ValueError("模板 id 不合法")
    name = " ".join((_text(source.get("name"), 24, "自定义模板") or "自定义模板").split())
    config = normalize_config(source.get("config"), fallback_type="exam")
    return {
        "id": template_id,
        "name": name,
        "builtin": False,
        "config": config,
    }


def normalize_config_document(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    templates_raw = source.get("templates")
    templates = []
    if isinstance(templates_raw, list):
        if len(templates_raw) > 60:
            raise ValueError("自定义模板最多 60 套")
        seen: set[str] = set()
        for item in templates_raw:
            template = normalize_template(item)
            if template["id"] in seen:
                raise ValueError("模板 id 重复")
            seen.add(template["id"])
            templates.append(template)
    active_id = _text(source.get("active_template_id"), 64, "")
    if active_id and not ID_RE.fullmatch(active_id):
        raise ValueError("active_template_id 不合法")
    current = normalize_config(source.get("current"), fallback_type="exam")
    output = {
        "default_view": _choice((source.get("output") or {}).get("default_view")
                                if isinstance(source.get("output"), dict) else None,
                                VIEW_MODES, "edit"),
        "default_mode": _choice((source.get("output") or {}).get("default_mode")
                                if isinstance(source.get("output"), dict) else None,
                                OUTPUT_MODES, "student"),
    }
    return {
        "version": 1,
        "active_template_id": active_id,
        "templates": templates,
        "current": current,
        "output": output,
    }


def normalize_question_item(item: Any, index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(f"第 {index + 1} 题数据格式不正确")
    question = item.get("question")
    if not isinstance(question, dict):
        raise ValueError(f"第 {index + 1} 题缺少题目文档")
    question_id = _text(question.get("id"), 80, "")
    if not question_id:
        raise ValueError(f"第 {index + 1} 题缺少 id")
    score = _integer(item.get("score"), 0, 100, 5)
    override = item.get("content_override")
    if override is not None:
        if not isinstance(override, str) or not override.strip():
            raise ValueError(f"第 {index + 1} 题本卷改文必须是非空文本")
        if len(override) > MAX_OVER_CM:
            raise ValueError(f"第 {index + 1} 题本卷改文过长")
    lines = item.get("solution_space_lines")
    if lines is not None:
        lines = _integer(lines, 0, 60, 0)
    space = item.get("solution_space_cm")
    if space is None:
        space = item.get("solution_space")
    space_cm = None if space is None else _number(space, 0.0, MAX_SOLUTION_SPACE_CM, 0.0)
    return {
        "question": question,
        "score": score,
        "content_override": override,
        "solution_space_lines": lines,
        "solution_space_cm": space_cm,
    }


def normalize_paper_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是对象")
    raw_items = payload.get("questions")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("卷面为空，试卷中至少需要包含一道题目")
    if len(raw_items) > MAX_QUESTIONS:
        raise ValueError(f"单份试卷不能超过 {MAX_QUESTIONS} 道题")
    seen: set[str] = set()
    items = []
    for index, raw in enumerate(raw_items):
        item = normalize_question_item(raw, index)
        question_id = item["question"]["id"]
        if question_id in seen:
            raise ValueError("同一道题不能在一份试卷中重复出现")
        seen.add(question_id)
        items.append(item)
    config = normalize_config(payload.get("config"), fallback_type="exam")
    title = _text(payload.get("title"), MAX_TITLE, "") or config["title"] or "九章算子 · 数学试题"
    subtitle = _text(payload.get("subtitle"), MAX_TITLE, "") or config["subtitle"]
    return {
        "title": title,
        "subtitle": subtitle,
        "config": config,
        "questions": items,
    }


__all__ = [
    "ANSWER_MODES",
    "DEFAULT_SECTION_LABELS",
    "EXAM_19_STARTS",
    "MAX_SOLUTION_SPACE_CM",
    "OUTPUT_MODES",
    "PAPER_TYPES",
    "SECTION_ORDER",
    "SOLUTION_LINE_BP",
    "SOLUTION_LINE_CM",
    "TYPE_LABELS",
    "TYPE_SHORT_LABELS",
    "TYPE_TITLES",
    "normalize_config",
    "normalize_config_document",
    "normalize_paper_payload",
    "normalize_template",
]
