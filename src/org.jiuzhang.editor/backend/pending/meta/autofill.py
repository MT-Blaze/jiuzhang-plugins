'批次公共元数据预填：文件名 → 字段建议，建批次那一刻就落库。'
from __future__ import annotations
import re
from datetime import date, datetime
from typing import Any
from .autofill_school import (
    academic_year_of,
    canonical_region,
    exam_level_of,
    exam_type_of,
    level_row,
    org_of,
    region_display_of as _region_display_of,
    region_hit as _region_hit,
    school_alias_hit,
    school_hit,
    school_of,
    school_region,
)
CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
             "七": 7, "八": 8, "九": 9, "十": 10}
SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,12}?(?:高级中学|实验中学|第[一二三四五六七八九十\d]+中学"
    r"|中学|附中|小学|学校|[一二三四五六七八九十\d]+中))"
)
ORG_RE = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fa5]{2,14}?(?:教育科学研究院|教科院|考试中心|考试院"
    r"|教育局|教研室|联盟|联合体|协作体))"
)
_SHORT_SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{1,4}[一二三四五六七八九十\d]+中)(?!考|试|学|年级)")
_ACADEMIC_RE = re.compile(r"((?:19|20)\d{2})\s*[-–—~至]?\s*((?:19|20)\d{2})\s*学年")
_GRAD_YEAR_RE = re.compile(r"((?:19|20)\d{2})\s*届")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
_MONTH_RE = re.compile(r"(?:^|[^\d])(\d{1,2})月")
_ROUND_RE = re.compile(r"第?([一二三四五六七八九十\d]+)\s*次?\s*模")
_MONTHLY_EXAM_RE = re.compile(r"第?([一二三四五六七八九十\d]+)\s*次?\s*月考")
_MONTHLY_MONTHS = {
    "上学期": {1: 10, 2: 11, 3: 12, 4: 1},
    "下学期": {1: 3, 2: 4, 3: 5, 4: 6},
}
_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,6}\s*$")
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")
_SPLIT_RE = re.compile(r"[_\-—]+")
_SPACE_RE = re.compile(r"\s+")
VALUE_FIELDS = ("year", "region", "grade", "body", "exam_type", "exam_level",
                "month", "mock_round", "semester")
ID_FIELDS = {"region": "region_id", "grade": "grade_id",
             "exam_type": "exam_type_id", "exam_level": "exam_level_id"}
SCHOOL_REGION_SOURCE = "school"
def clean_name(raw: Any) -> str:
    """去扩展名、去括号杂项、把下划线/破折号折成空格：与前端 clean() 同一口径。"""
    text = str(raw or "")
    text = _EXT_RE.sub("", text)
    text = _PAREN_RE.sub(" ", text)
    text = _SPLIT_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", text).strip()
_DISPLAY_NAME_EXTS = (
    "pdf", "doc", "docx", "docm", "odt", "rtf", "wps",
    "md", "markdown", "txt", "tex",
    "png", "jpg", "jpeg", "gif", "bmp", "webp", "tif", "tiff", "heic",
)
_DISPLAY_NAME_EXT_RE = re.compile(
    r"\.(?:" + "|".join(_DISPLAY_NAME_EXTS) + r")\s*$", re.IGNORECASE)
def display_name_of(raw: Any) -> str:
    '卷名的默认值：去掉文件名末尾的扩展名，其余一个字都不动。'
    text = str(raw or "").strip()
    hit = _DISPLAY_NAME_EXT_RE.search(text)
    if hit is None:
        return text
    stem = text[:hit.start()].rstrip()
    return stem or text
def flat_of(raw: Any) -> str:
    """压掉全部空白：年份、年级、学期都可能被空格隔开，按「连着的字」认最稳。"""
    return _SPACE_RE.sub("", clean_name(raw))
def to_number(raw: Any) -> int:
    """中文数字 / 阿拉伯数字 → 整数；认不出回 0。"""
    text = str(raw or "").strip()
    if text.isdigit():
        return int(text)
    total = 0
    for char in text:
        digit = CN_DIGITS.get(char)
        if not digit:
            return 0
        total += digit
    return total
def _longest_hit(flat: str, names: Any) -> str:
    """字典里最长的那个命中：短名先命中会把「实验中学」误认成「中学」。"""
    pool = sorted({str(item).strip() for item in (names or []) if str(item).strip()},
                  key=len, reverse=True)
    for name in pool:
        if name and name in flat:
            return name
    return ""
def _field(value: Any, source: str, *, ident: Any = None,
           id_source: str = "", conflict: str = "", note: str = "") -> dict[str, Any]:
    """一个字段的完整交代：值、来源、字典主键、冲突说明。"""
    return {"value": value, "source": source, "id": ident,
            "id_source": id_source, "conflict": conflict, "note": note}
def _as_datetime(value: Any) -> datetime | None:
    """文件时间：datetime / date / 秒级时间戳 / ISO 串都收，认不出就当没给。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, (int, float)):
        try:
            seconds = float(value)
            if abs(seconds) > 1e11:
                seconds /= 1000.0
            return datetime.fromtimestamp(seconds)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit():
        return _as_datetime(int(text))
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None
def _academic_span(flat: str) -> tuple[int, int] | None:
    """``2022-2023学年`` → (2022, 2023)；没有学年区间回 None。"""
    found = _ACADEMIC_RE.search(flat)
    if found is None:
        return None
    start, end = int(found.group(1)), int(found.group(2))
    if end != start + 1:
        return None
    return start, end
def _semester_of(flat: str) -> str:
    """文件名里明说的学期；只说「上/下」也算。"""
    if re.search(r"下学期|下期|第二学期", flat):
        return "下学期"
    if re.search(r"上学期|上期|第一学期", flat):
        return "上学期"
    return ""
def _month_of(flat: str) -> int | None:
    found = _MONTH_RE.search(flat)
    if found is None:
        return None
    month = int(found.group(1))
    return month if 1 <= month <= 12 else None
def _month_of_monthly_exam(flat: str, semester: str) -> int | None:
    """文件名只写「第 N 次月考」没写月份时，按学期和次序给一个惯常月份。"""
    if semester not in _MONTHLY_MONTHS:
        return None
    found = _MONTHLY_EXAM_RE.search(flat)
    if found is None:
        return None
    ordinal = to_number(found.group(1))
    return _MONTHLY_MONTHS[semester].get(ordinal)
def _mock_round_of(flat: str) -> int | None:
    found = _ROUND_RE.search(flat)
    if found is None:
        return None
    value = to_number(found.group(1))
    return value if 1 <= value <= 10 else None
def _round_from_grad(grad_year: int, grade: str) -> tuple[int, int]:
    """「2024届」= 毕业年；按年级回推这一学年的 (起始年, 结束年)。"""
    offset = {"高一": 2, "高二": 1, "高三": 0}.get(grade, 0)
    end = grad_year - offset
    return end - 1, end
def _semester_from_month(month: int | None) -> str:
    """月份定学期：9–12 与 1 月是上学期（1 月跨年），2–8 月是下学期。"""
    if month is None:
        return ""
    if month == 1 or month >= 9:
        return "上学期"
    return "下学期"
def _derive_year(spaced: str, flat: str, grade: str, month: int | None,
                 semester_text: str) -> tuple[int | None, str, str, str, list[str]]:
    """年份 / 学期一起定：返回 (year, year_source, semester, semester_source, conflicts)。"""
    conflicts: list[str] = []
    month_semester = _semester_from_month(month)
    span = _academic_span(spaced)
    grad = _GRAD_YEAR_RE.search(flat)
    if span is not None:
        start, end = span
        span_kind = "学年区间"
    elif grad is not None:
        start, end = _round_from_grad(int(grad.group(1)), grade)
        span_kind = "届别回推"
    else:
        start = end = 0
        span_kind = ""
    if not span_kind:
        single = _YEAR_RE.search(flat)
        if single is None:
            return None, "", semester_text, ("filename" if semester_text else ""), conflicts
        year = int(single.group(0))
        semester = month_semester or semester_text
        conflict = ""
        if month_semester and semester_text and month_semester != semester_text:
            conflict = (f"月份 {month} 月属于{month_semester}，"
                        f"文件名却写了{semester_text}；以月份为准")
            conflicts.append(conflict)
        return (year, "filename", semester,
                "filename-guess" if conflict else ("filename" if semester else ""),
                conflicts)
    if month is not None:
        year = start if month >= 9 else end
        semester = month_semester
        conflict = ""
        if semester_text and semester_text != month_semester:
            conflict = (f"月份 {month} 月属于{month_semester}，文件名却写了{semester_text}；"
                        "以月份为准")
            conflicts.append(conflict)
        return (year, "filename", semester,
                "filename-guess" if conflict else "filename", conflicts)
    if semester_text:
        year = start if semester_text == "上学期" else end
        return year, "filename", semester_text, "filename", conflicts
    return start, "filename-guess", "", "", conflicts
def parse_source_name(source_name: Any, *, dict_names: dict[str, Any] | None = None,
                      file_time: Any = None) -> dict[str, Any]:
    '文件名 → 字段建议。纯内存，不查库、不联网，可反复调用。'
    names = dict_names or {}
    flat = flat_of(source_name)
    fields: dict[str, Any] = {}
    warnings: list[str] = []
    if not flat:
        return {"fields": {}, "warnings": [], "flat": ""}
    month = _month_of(flat)
    semester_text = _semester_of(flat)
    round_no = _mock_round_of(flat)
    grade = _longest_hit(flat, names.get("grades"))
    subject = _longest_hit(flat, names.get("subjects"))
    region = _region_display_of(flat, names.get("regions"))
    moment = _as_datetime(file_time)
    school = school_of(flat)
    org = org_of(flat)
    exam_level = exam_level_of(flat, school)
    exam_type = exam_type_of(flat, exam_level)
    year, year_source, semester, semester_source, conflicts = _derive_year(
        clean_name(source_name), flat, grade, month, semester_text)
    year_conflict = ""
    if year is None and moment is not None:
        year, year_source = moment.year, "file-time"
        warnings.append(f"文件名里没有年份，按文件时间取 {moment:%Y-%m-%d} 的年份")
    elif year is not None and moment is not None and abs(year - moment.year) > 1:
        year_conflict = (f"文件名推得 {year} 年，文件时间是 {moment:%Y-%m-%d}，"
                         "相差超过一年，请核对")
        warnings.append(year_conflict)
    if conflicts:
        warnings.extend(conflicts)
    if year is not None:
        fields["year"] = _field(year, year_source, conflict=year_conflict,
                                note="考试实际发生的自然年")
    if month is not None:
        fields["month"] = _field(month, "filename")
    elif moment is not None:
        fields["month"] = _field(
            moment.month, "file-time",
            note=f"文件名没写月份，按源文件时间 {moment:%Y-%m-%d} 的月份兜底")
    else:
        guessed_month = _month_of_monthly_exam(flat, semester)
        if guessed_month is not None:
            fields["month"] = _field(
                guessed_month, "filename-guess",
                note=f"文件名只写了第 N 次月考，按{semester}月考次序估为 {guessed_month} 月，可手动改")
    if round_no is not None:
        fields["mock_round"] = _field(round_no, "filename")
    if semester:
        fields["semester"] = _field(semester, semester_source)
    if exam_type:
        fields["exam_type"] = _field(exam_type, "filename")
    if exam_level:
        fields["exam_level"] = _field(exam_level, "filename")
    if grade:
        fields["grade"] = _field(grade, "filename")
    if subject:
        fields["subject"] = _field(subject, "filename")
    if region:
        fields["region"] = _field(region, "filename")
    if org:
        fields["body"] = _field(org, "filename")
        if school and school != org:
            fields["school"] = _field(school, "filename")
    elif school:
        fields["body"] = _field(school, "filename")
        fields["school"] = _field(school, "filename")
    return {"fields": fields, "warnings": warnings, "flat": flat}
def resolve_ids(fields: dict[str, Any], dicts: dict[str, Any] | None,
                *, flat: str = "", school_lookup: Any = None) -> None:
    '把字段里的名字换成引擎字典主键；名字不在字典里就留空并记 unmatched。'
    if not isinstance(fields, dict) or not fields:
        return
    found = dicts or {}
    pools = {
        "grade": {str(row.get("name") or ""): row
                  for row in found.get("grades") or [] if isinstance(row, dict)},
        "subject": {str(row.get("name") or ""): row
                    for row in found.get("subjects") or [] if isinstance(row, dict)},
        "exam_type": {str(row.get("name") or ""): row
                      for row in found.get("exam_types") or [] if isinstance(row, dict)},
        "exam_level": {str(row.get("name") or ""): row
                       for row in found.get("exam_levels") or [] if isinstance(row, dict)},
    }
    for name, rows in pools.items():
        record = fields.get(name)
        if not isinstance(record, dict):
            continue
        row = rows.get(str(record.get("value") or ""))
        if row is None:
            record["id"] = None
            record["id_source"] = "unmatched"
            record["note"] = (record.get("note") or "") + "；字典里没有这一行，不猜 ID"
            continue
        record["id"] = int(row["id"])
        record["id_source"] = "dictionary"
    school_record = fields.get("school")
    school_row: dict[str, Any] | None = None
    school_form = ""
    hit_school = school_hit(flat, found.get("schools")) if flat else None
    if hit_school is None:
        hit_school = school_alias_hit(flat, found.get("schools"), found.get("regions"))
    if isinstance(school_record, dict):
        if hit_school is not None:
            school_row, school_form = hit_school[0], hit_school[1]
        else:
            school = (school_lookup(str(school_record.get("value") or ""))
                      if callable(school_lookup) else None)
            if school is None:
                school_record["id"] = ""
                school_record["id_source"] = "unmatched"
            else:
                school_record["id"] = str(school["id"])
                school_record["id_source"] = "dictionary"
                school_record["note"] = str(school.get("full_name") or "")
    elif hit_school is not None:
        school_row, school_form = hit_school[0], hit_school[1]
        school_record = _field(school_form, "filename")
        fields["school"] = school_record
        fields.setdefault("body", _field(school_form, "filename"))
    if school_row is not None:
        code = str(school_row.get("code") or "")
        school_record["value"] = school_form or str(school_row.get("name") or "")
        school_record["source"] = "filename"
        school_record["id"] = code
        school_record["id_source"] = "dictionary" if code else "unmatched"
        full_name = str(school_row.get("name") or "")
        school_note = ("学校全称：" + full_name
                       + "；dim_schools " + str(school_row.get("id") or ""))
        if school_form and school_form != full_name:
            school_note += "；文件名里写作「" + school_form + "」"
        school_record["note"] = school_note
        school_record["full_name"] = str(school_row.get("name") or "")
        school_record["short_name"] = str(school_row.get("short_name") or "")
        fields.setdefault("body", _field(school_form, "filename"))
    region_record = fields.get("region")
    school_city, school_province = school_region(school_row, found.get("regions"))
    if school_city is not None:
        city_name = str(school_city.get("name") or "")
        if not isinstance(region_record, dict):
            region_record = _field(city_name, SCHOOL_REGION_SOURCE)
            fields["region"] = region_record
        displayed = str(region_record.get("value") or "")
        region_record["value"] = city_name
        region_record["source"] = SCHOOL_REGION_SOURCE
        region_record["id"] = int(school_city["id"])
        region_record["id_source"] = "dictionary"
        level = int(school_city.get("level") or 0)
        kind = "市级区划" if level == 2 else ("省级区划" if level == 1 else "区划")
        note = ("来自学校 " + str(school_row.get("name") or school_form)
                + " 的所在地：" + kind + " " + city_name
                + "（" + str(int(school_city["id"])) + "）")
        if school_province is not None:
            note += ("；省级联动到父级 " + str(school_province.get("name") or "")
                     + "（" + str(int(school_province["id"])) + "）")
        elif level <= 1:
            note += "；这一格本身就是省级区划，不再往下编"
        if displayed and canonical_region(displayed) != canonical_region(city_name):
            note += "；文件名写的是「" + displayed + "」，按学校所在地算"
        region_record["note"] = note
    elif isinstance(region_record, dict):
        hit = _region_hit(flat, found.get("regions")) if flat else None
        row = hit[0] if hit else None
        display = hit[1] if hit else ""
        if row is None and region_record.get("value"):
            canonical = canonical_region(region_record.get("value"))
            for candidate in found.get("regions") or []:
                if not isinstance(candidate, dict):
                    continue
                if canonical_region(candidate.get("name")) == canonical:
                    row = candidate
                    display = str(region_record.get("value") or "")
                    break
        level = int(row.get("level") or 0) if row is not None else -1
        if row is None or level < 1:
            # 区划选择器只认省/市/区县（level 1–3）；「东三省」这类跨省大区（level 0）
            # 填不进三级联动，硬塞 region_id 会被前端当成默认省份显示成错地区。
            # 填不进去就允许为空，不猜。
            region_record["value"] = ""
            region_record["id"] = None
            region_record["id_source"] = "unmatched"
            note = (region_record.get("note") or "").strip("；")
            reason = ("跨省大区（区划等级 0），不填地区" if row is not None
                      else "区划字典里没有这一条")
            region_record["note"] = (note + "；" + reason).lstrip("；")
        else:
            region_record["value"] = display or str(row.get("name") or "")
            region_record["source"] = "filename"
            region_record["id"] = int(row["id"])
            region_record["id_source"] = "dictionary"
            region_record["note"] = "区划等级 " + str(level)
    if school_row is not None:
        level = level_row(found.get("exam_levels"), "school")
        if level is not None:
            name = str(level.get("name") or "学校统考")
            current = fields.get("exam_level")
            if not isinstance(current, dict) or str(current.get("value") or "") != name:
                note = "文件名字面认出学校「" + school_form + "」，层级按学校统考算"
                if isinstance(current, dict) and current.get("value"):
                    note += "（优先于层级关键词认出的「" + str(current.get("value")) + "」）"
                fields["exam_level"] = _field(name, "filename", ident=int(level["id"]),
                                              note=note)
                fields["exam_level"]["id_source"] = "dictionary"
__all__ = [
    "ID_FIELDS",
    "SCHOOL_REGION_SOURCE",
    "VALUE_FIELDS",
    "clean_name",
    "display_name_of",
    "flat_of",
    "parse_source_name",
    "resolve_ids",
    "to_number",
]
