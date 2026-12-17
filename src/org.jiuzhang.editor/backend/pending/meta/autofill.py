"""批次公共元数据预填：文件名 → 字段建议，建批次那一刻就落库。

三件事各归各位：
- ``parse_source_name``：纯函数，只吃文件名（可选文件时间），不碰库、不碰网络；
- ``resolve_ids``：把认出来的名字换成引擎字典主键，一次字典查询，查不到就留空；
- ``prefill_batch``：把建议并进 ``batches.meta_json``——幂等、绝不覆盖手填。

口径与前端 ``dist/core_meta_parse.js`` 同一套（年级 / 学科 / 地区只认字典里真有的词，
学校按后缀认），另外补齐前端没有的几件事：
① 学年区间 → **考试实际发生的自然年**（下学期跨年取结束年）；
② 月份 / 学期 / 年份三者必须自洽，冲突时以月份为准、学期降级成「猜」；
③ 文件名没写的年份与月份按源文件时间兜底（标 ``file-time``），拿不到就留空；
④ 每个字段留 ``source``：``filename`` / ``filename-guess`` / ``file-time`` / ``unmatched`` /
   ``manual`` / ``school``（地区取学校所在地时的来源；优先级 学校 > 文件名）。
"""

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

# 考试层级与考试类型怎么判、关键词表与配套正则，都在同目录兄弟文件 autofill_school.py
# （exam_level_of / exam_type_of）：判据只留一处，550 行红线也靠这次搬迁守住
# （本文件原本就在 550 行顶格；类型顺序 2026-12-05 又调过一次）。

SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,12}?(?:高级中学|实验中学|第[一二三四五六七八九十\d]+中学"
    r"|中学|附中|小学|学校|[一二三四五六七八九十\d]+中))"
)
ORG_RE = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fa5]{2,14}?(?:教育科学研究院|教科院|考试中心|考试院"
    r"|教育局|教研室|联盟|联合体|协作体))"
)
# 学校简称：「哈三中」「市一中」这种 1–4 字前缀 + 序号 + 中。
_SHORT_SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{1,4}[一二三四五六七八九十\d]+中)(?!考|试|学|年级)")
_ACADEMIC_RE = re.compile(r"((?:19|20)\d{2})\s*[-–—~至]?\s*((?:19|20)\d{2})\s*学年")
_GRAD_YEAR_RE = re.compile(r"((?:19|20)\d{2})\s*届")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
_MONTH_RE = re.compile(r"(?:^|[^\d])(\d{1,2})月")
_ROUND_RE = re.compile(r"第?([一二三四五六七八九十\d]+)\s*次?\s*模")
# 「第一次月考」这类没写月份的月考：按学期与次序估一个惯常月份（只作建议，可手动改）。
_MONTHLY_EXAM_RE = re.compile(r"第?([一二三四五六七八九十\d]+)\s*次?\s*月考")
_MONTHLY_MONTHS = {
    "上学期": {1: 10, 2: 11, 3: 12, 4: 1},
    "下学期": {1: 3, 2: 4, 3: 5, 4: 6},
}
_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,6}\s*$")
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")
_SPLIT_RE = re.compile(r"[_\-—]+")
_SPACE_RE = re.compile(r"\s+")

# 值类字段：与 ``normalize_batch_meta`` 的输出键一一对应（不含 school_ids / 标准名）。
VALUE_FIELDS = ("year", "region", "grade", "body", "exam_type", "exam_level",
                "month", "mock_round", "semester", "subject")
# 名字 → 引擎字典主键：连 ID 一起落，前端打开批次就有现成的值。
ID_FIELDS = {"region": "region_id", "grade": "grade_id", "subject": "subject_id",
             "exam_type": "exam_type_id", "exam_level": "exam_level_id"}
# 地区的来源多一档（2026-12-06 主公定稿）：学校命中时地区取 dim_schools.region_id，
# 标 source=school；文件名字面认出的地区仍是 source=filename。优先级：学校 > 文件名。
SCHOOL_REGION_SOURCE = "school"


# ---------------------------------------------------------------- 文本清洗


def clean_name(raw: Any) -> str:
    """去扩展名、去括号杂项、把下划线/破折号折成空格：与前端 clean() 同一口径。"""
    text = str(raw or "")
    text = _EXT_RE.sub("", text)
    text = _PAREN_RE.sub(" ", text)
    text = _SPLIT_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", text).strip()


# 卷名默认值只去「文件名后缀」：只认常见文档 / 图片格式，大小写不敏感。
# 故意不用 _EXT_RE 那种「点后面任意 1–6 位」的宽口径——「2024.9月考」
# 这种名字里的 .9 是名字的一部分，绝不能当后缀切掉。
_DISPLAY_NAME_EXTS = (
    "pdf", "doc", "docx", "docm", "odt", "rtf", "wps",
    "md", "markdown", "txt", "tex",
    "png", "jpg", "jpeg", "gif", "bmp", "webp", "tif", "tiff", "heic",
)
_DISPLAY_NAME_EXT_RE = re.compile(
    r"\.(?:" + "|".join(_DISPLAY_NAME_EXTS) + r")\s*$", re.IGNORECASE)


def display_name_of(raw: Any) -> str:
    """卷名的默认值：去掉文件名末尾的扩展名，其余一个字都不动。

    source_name 是原文件名底档，带后缀原样保留；display_name 是老师看的
    正式卷名，…期中及答案0507.pdf 里的 .pdf 没有信息量，默认就去掉。
    只认 _DISPLAY_NAME_EXTS 里那几个常见后缀（大小写不敏感）；去掉后若是空串
    （文件本来就叫 .pdf），原样退回，绝不把卷名弄成空的。
    """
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
            # 浏览器 File.lastModified 是**毫秒**时间戳：量级超过 1e11 的一律当毫秒收，
            # 否则 datetime.fromtimestamp 会拿「1970 年往后 5 万年」的秒数去换算。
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


# ---------------------------------------------------------------- 纯解析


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
        # 9–12 月在上学期（起始年）；1 月跨年、2–8 月在下学期（结束年）。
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
    """文件名 → 字段建议。纯内存，不查库、不联网，可反复调用。

    ``dict_names`` 给 ``grades`` / ``subjects`` / ``regions`` 三份规范名；缺哪一份就
    不认哪一类（与前端「只认字典里真有的词」同口径），绝不凭空造名字。
    ``file_time`` 是源文件创建时间（拿不到就别传）：只用来兜底年份与交叉校验。
    """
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
    # 学校要在定层级之前认出来：认出了具体学校就是「学校统考」。
    school = school_of(flat)
    org = org_of(flat)
    exam_level = exam_level_of(flat, school)
    # 类型排在层级之后：层级是学校统考、名字里又没有期中/期末字样时，类型按月考算
    # （「阶段考试」「阶段性考试」「质量检测」这类含糊说法基本都是月考）。
    exam_type = exam_type_of(flat, exam_level)
    # 年份 / 学期只按文件名字面推：源文件时间只兜底「没写」的那一格，
    # 绝不拿「文件落到电脑上的月份」反过来推学年（那是文件时间，不是考试时间）。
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
        # 文件名没写月份：按源文件时间的月份兜底（source=file-time，与字面认出的区分开）。
        # 拿不到文件时间就留空——绝不拿「当前时间」瞎填一个月份。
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

# ---------------------------------------------------------------- 引擎字典


# 地区怎么认（去/加行政后缀、按「市 → 省 → 大区」的粗细顺序）也在兄弟文件里：
# 名字与匹配规则只有一处，autofill 与 autofill_store 共用同一份。
# ---------------------------------------------------------------- 学校字典
#
# 学校怎么认、认出来之后地区怎么定，全在同目录兄弟文件 autofill_school.py：
# 这里只留 import，解析主流程一个字都不用跟着改。


def resolve_ids(fields: dict[str, Any], dicts: dict[str, Any] | None,
                *, flat: str = "", school_lookup: Any = None) -> None:
    """把字段里的名字换成引擎字典主键；名字不在字典里就留空并记 unmatched。

    ID 只认字典里真有的行，绝不按相近字猜：匹配不上就是没匹配上。
    """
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
    # 学校先认：学校一认出来，参考地区就按学校所在地定（省级联动到父级）。
    school_record = fields.get("school")
    school_row: dict[str, Any] | None = None
    school_form = ""
    hit_school = school_hit(flat, found.get("schools")) if flat else None
    if hit_school is None:
        # 俗写（「大庆铁人」）要连区划一起看才认得出；认得的走与全称命中同一条路。
        hit_school = school_alias_hit(flat, found.get("schools"), found.get("regions"))
    if isinstance(school_record, dict):
        if hit_school is not None:
            school_row, school_form = hit_school[0], hit_school[1]
        else:
            # 引擎学校字典没命中：退回工作区字典（老师自己建档的学校），只补 ID。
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
        # 文件名里认出了字典学校（全称或简称），前面却没认出学校：这里补一条。
        school_row, school_form = hit_school[0], hit_school[1]
        school_record = _field(school_form, "filename")
        fields["school"] = school_record
        fields.setdefault("body", _field(school_form, "filename"))
    if school_row is not None:
        # 只存 ID：dim_schools 的 code 就是工作区字典里那个 sch_ 号，与题目同一份身份。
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
        # 落库那一步要按全称／简称把工作区字典对齐（_trace 只留白名单里的键，不进 meta）。
        school_record["full_name"] = str(school_row.get("name") or "")
        school_record["short_name"] = str(school_row.get("short_name") or "")
        fields.setdefault("body", _field(school_form, "filename"))
    region_record = fields.get("region")
    school_city, school_province = school_region(school_row, found.get("regions"))
    if school_city is not None:
        # 学校所在地说话（2026-12-06 定稿：学校 > 文件名）：参考地区就是学校那一行区划，
        # 省级由父级联动出来。region 文本与 region_id 永远取自同一行，绝不各说各话；
        # 文件名里写的地名与它不一致时，只在 note 里留一句原话，值一律按学校。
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
            # 文件名里没命中（字典晚到 / 只有省名）：按「去后缀」的规范键兜一次。
            canonical = canonical_region(region_record.get("value"))
            for candidate in found.get("regions") or []:
                if not isinstance(candidate, dict):
                    continue
                if canonical_region(candidate.get("name")) == canonical:
                    row = candidate
                    display = str(region_record.get("value") or "")
                    break
        if row is None:
            region_record["id"] = None
            region_record["id_source"] = "unmatched"
            region_record["note"] = (region_record.get("note") or "") + "；区划字典里没有这一条"
        else:
            # 展示文本照文件名原文（「黑龙江省」就留「黑龙江省」），ID 只有一份。
            region_record["value"] = display or str(row.get("name") or "")
            region_record["source"] = "filename"
            region_record["id"] = int(row["id"])
            region_record["id_source"] = "dictionary"
            region_record["note"] = "区划等级 " + str(int(row.get("level") or 0))
    # 学校一出，层级就是学校统考（2026-12-05 定稿）：判据只有「文件名字面有校名」，
    # 不再看考试类型，也不再让层级关键词（市级 / 省内 / 全国…）先说话。
    # 这里补的是解析阶段没认出来的那一路：校名只有引擎字典认得（简称写法特殊 / 带不带
    # 「市 / 省」后缀），解析侧的 school_of 没命中，但字典认出了学校——照样学校统考。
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