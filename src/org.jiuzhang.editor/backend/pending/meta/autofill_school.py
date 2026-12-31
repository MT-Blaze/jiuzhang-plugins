'学校字典的匹配口径：文件名里的校名片段 → dim_schools 的一行，附带地区与学年。'
from __future__ import annotations
import re
from typing import Any
SCHOOL_NAME_SUFFIXES = ("市", "省", "区", "县")
SCHOOL_NAME_MIN = 3
SCHOOL_ABBREVIATIONS: tuple[tuple[str, str], ...] = (
    ("附属中学", "附中"),
    ("师范大学", "师大"),
    ("外国语", "外语"),
    ("第一中学", "一中"),
    ("第二中学", "二中"),
    ("第三中学", "三中"),
)
_HAN_ONLY = re.compile(r"^[\u4e00-\u9fa5]+$")
SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,12}?(?:高级中学|实验中学|第[一二三四五六七八九十\d]+中学"
    r"|中学|附中|小学|学校|[一二三四五六七八九十\d]+中))"
)
ORG_RE = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fa5]{2,14}?(?:教育科学研究院|教科院|考试中心|考试院"
    r"|教育局|教研室|联盟|联合体|协作体))"
)
SHORT_SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{1,4}[一二三四五六七八九十\d]+中)(?!考|试|学|年级)")
def org_of(flat: str) -> str:
    """培训机构 / 教研单位：考试主体不是学校时的那一类。"""
    found = ORG_RE.search(flat)
    return found.group(1) if found else ""
def school_of(flat: str) -> str:
    '学校名：按后缀认，再剪掉「2024届 / 2024年」这类前缀噪音。'
    for found in SCHOOL_RE.finditer(flat):
        name = found.group(1)
        tail = flat[found.end(): found.end() + 1]
        if tail == "业" or "普通高中" in name:
            continue
        return re.sub(r"^[届年月日\d]+", "", name)
    short = SHORT_SCHOOL_RE.search(flat)
    if short is not None:
        return re.sub(r"^[届年月日\d]+", "", short.group(1))
    return ""
def school_name_forms(name: Any) -> list[str]:
    """一个校名在文件名里可能出现的写法：原样、去/加行政后缀、去末尾的「校」。"""
    core = str(name or "").strip()
    if not core:
        return []
    forms = {core}
    for suffix in SCHOOL_NAME_SUFFIXES:
        if core.endswith(suffix) and len(core) > len(suffix) + 2:
            forms.add(core[: -len(suffix)])
        forms.add(core + suffix)
    if core.endswith("校") and len(core) > 4:
        forms.add(core[:-1])
    return [form for form in forms if len(form) >= SCHOOL_NAME_MIN]
def is_subsequence(needle: str, hay: str) -> bool:
    """needle 是不是 hay 的子序列：按顺序出现、不要求连续（空串一律不算）。"""
    if not needle or len(needle) > len(hay):
        return False
    index = 0
    for char in hay:
        if char == needle[index]:
            index += 1
            if index == len(needle):
                return True
    return False
def school_name_canonical(name: Any) -> str:
    '校名的比较形：先去掉末尾的「校」，再把常见全称缩成简称形。'
    text = str(name or "").strip()
    if text.endswith("校") and len(text) > 4:
        text = text[:-1]
    for full, short in SCHOOL_ABBREVIATIONS:
        text = text.replace(full, short)
    return text
def _abbreviation_hit(flat: str,
                      pool: list[dict[str, Any]]) -> tuple[dict[str, Any], str, str] | None:
    '缩略子序列兜底：文件名「哈师大附中」→ dim_schools 的「哈尔滨师范大学附属中学」。'
    fragment = school_of(flat)
    core = fragment.strip()
    if len(core) < SCHOOL_NAME_MIN or not _HAN_ONLY.match(core):
        return None
    needle = school_name_canonical(core)
    if len(needle) < SCHOOL_NAME_MIN:
        return None
    best: tuple[int, dict[str, Any], str] | None = None
    for row in pool:
        for column in ("name", "short_name"):
            full = str(row.get(column) or "").strip()
            if not full:
                continue
            name = school_name_canonical(full)
            if not name or name[0] != needle[0] or name[-1] != needle[-1]:
                continue
            if not is_subsequence(needle, name):
                continue
            if best is None or len(name) < best[0]:
                best = (len(name), row, column)
    if best is None:
        return None
    return best[1], fragment, best[2]
def school_hit(flat: str, schools: Any) -> tuple[dict[str, Any], str, str] | None:
    '文件名 → dim_schools 的一行：全称/简称双向认，最长的那一条优先。'
    pool = [row for row in (schools or []) if isinstance(row, dict)]
    if not flat or not pool:
        return None
    best: tuple[int, int, dict[str, Any], str, str] | None = None
    for row in pool:
        for column, mark in (("name", 1), ("short_name", 0)):
            for form in school_name_forms(row.get(column)):
                if form not in flat:
                    continue
                key = (len(form), mark)
                if best is None or key > (best[0], best[1]):
                    best = (len(form), mark, row, form, column)
    if best is None:
        return _abbreviation_hit(flat, pool)
    return best[2], best[3], best[4]
_ALIAS_TAILS = ("高级中学", "实验中学", "中学校", "中学", "附中", "小学", "学校", "高中", "中")
def school_alias_hit(flat: str, schools: Any,
                     regions: Any) -> tuple[dict[str, Any], str, str] | None:
    '城市名 + 特征词 → dim_schools 的一行：「大庆铁人」→ 大庆铁人中学。'
    if not flat:
        return None
    cities = {str(row.get("id")): str(row.get("name") or "")
              for row in (regions or [])
              if isinstance(row, dict) and int(row.get("level") or 0) == 2}
    best: tuple[dict[str, Any], str, str] | None = None
    for row in schools or []:
        if not isinstance(row, dict):
            continue
        area = cities.get(str(row.get("region_id") or ""), "")
        for column in ("short_name", "name"):
            name = str(row.get(column) or "").strip()
            core = next((name[: -len(tail)] for tail in _ALIAS_TAILS
                         if name.endswith(tail) and len(name) >= len(tail) + 2), "")
            form = area + core
            if (len(area) >= 2 and len(core) >= 2 and not core.startswith(area)
                    and form in flat and (best is None or len(form) > len(best[1]))):
                best = (row, form, column)
    return best
def school_region(school: Any, regions: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """学校 → (市级区划行, 省级父级行)：参考地区取学校所在地，省级联动到父级。"""
    rows = [row for row in (regions or []) if isinstance(row, dict)]
    wanted = school.get("region_id") if isinstance(school, dict) else None
    if wanted in (None, ""):
        return None, None
    city = next((row for row in rows if str(row.get("id")) == str(wanted)), None)
    if city is None:
        return None, None
    parent = city.get("parent_id")
    if parent in (None, ""):
        return city, None
    province = next((row for row in rows if str(row.get("id")) == str(parent)), None)
    return city, province
def academic_year_of(year: Any, semester: Any) -> str:
    '年份 + 学期 → 学年「2022-2023」；定不出来就回空串。'
    try:
        value = int(year)
    except (TypeError, ValueError):
        return ""
    if not 1900 <= value <= 2100:
        return ""
    term = str(semester or "").strip()
    if term == "上学期":
        start = value
    elif term == "下学期":
        start = value - 1
    else:
        return ""
    return f"{start}-{start + 1}"
def level_row(level_rows: Any, code: str) -> dict[str, Any] | None:
    """按 code 取一行考试层级（school / city / provincial …）。"""
    for row in level_rows or []:
        if isinstance(row, dict) and str(row.get("code") or "") == code:
            return row
    return None
EXAM_LEVEL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("市级联考", re.compile(r"市级联考|市联考|地市联考")),
    ("市级统考", re.compile(r"市级统考|市统考")),
    ("省级联考", re.compile(r"省级联考|省联考")),
    ("省内统考", re.compile(r"省内|省级")),
    ("区县统考", re.compile(r"区县|学区")),
    ("全国统考", re.compile(r"全国统考|全国卷|全国[甲乙丙]卷|新课标卷")),
    ("学校统考", re.compile(r"学校统考|校级考试|学校")),
)
_GAOKAO_RE = re.compile(r"高考")
_REGION_CLUE_RE = re.compile(r"省|市|自治区|自治州|盟")
_CITY_LEVEL_RE = re.compile(r"[\u4e00-\u9fa5A-Za-z]{1,6}市(?=\s*(?:19|20)\d{2}|届)")
def exam_level_of(flat: str, school: str) -> str:
    '文件名 → 考试层级名字；认不出回空串，绝不瞎填。'
    if school:
        return "学校统考"
    for name, pattern in EXAM_LEVEL_RULES:
        if pattern.search(flat):
            return name
    if _GAOKAO_RE.search(flat):
        return "省内统考" if _REGION_CLUE_RE.search(flat) else "全国统考"
    if _CITY_LEVEL_RE.search(flat):
        return "市级统考"
    return ""
EXAM_TYPE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("期中", re.compile(r"期中")),
    ("期末", re.compile(r"期末")),
    ("模拟考", re.compile(r"模拟考|模拟考试|[一二三四五六七八九十\d]+模|模考|联考")),
    ("高考", re.compile(r"高考|全国卷|新高考")),
    # 「开学考」「数学考试卷」里含「学考」子串，必须先认开学考，并给学考加左边界。
    ("开学考", re.compile(r"开学考|开学考试|摸底考|入学考")),
    ("学业水平", re.compile(r"学业水平|合格性考试|合格考|会考|(?:^|[^开数教])学考")),
    ("周测", re.compile(r"周测|周考")),
    ("月考", re.compile(r"月考|月测|月度考")),
    ("竞赛", re.compile(r"竞赛|联赛")),
    ("强基计划", re.compile(r"强基计划|强基")),
    ("自主招生", re.compile(r"自主招生|自招")),
)
def exam_type_of(flat: str, exam_level: str = "") -> str:
    '文件名 → 考试类型；认不出回空串，绝不瞎填。'
    for name, pattern in EXAM_TYPE_RULES:
        if pattern.search(flat):
            return name
    if str(exam_level or "") == "学校统考":
        return "月考"
    return ""
REGION_SUFFIXES = ("特别行政区", "自治区", "自治州", "地区", "省", "市", "盟", "县")
def region_forms(name: Any) -> list[str]:
    """一个区划名在文件名里可能出现的写法：原样、去掉行政后缀、加上行政后缀。"""
    core = str(name or "").strip()
    if not core:
        return []
    forms = {core}
    for suffix in REGION_SUFFIXES:
        if core.endswith(suffix) and len(core) > len(suffix):
            forms.add(core[: -len(suffix)])
        forms.add(core + suffix)
    return [item for item in forms if item]
def canonical_region(name: Any) -> str:
    '区划的规范键：去掉行政后缀。「黑龙江」与「黑龙江省」是同一个地区。'
    text = str(name or "").strip()
    for suffix in REGION_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text
def region_display_of(flat: str, names: Any) -> str:
    """纯解析用：在文件名里找出地区原文（带不带「省 / 市」都照原文留）。"""
    pool = [str(name).strip() for name in (names or []) if str(name).strip()]
    pool.sort(key=len, reverse=True)
    best = ""
    for name in pool:
        for form in region_forms(name):
            if len(form) >= 2 and form in flat and len(form) > len(best):
                best = form
    return best
def region_hit(flat: str, regions: Any) -> tuple[dict[str, Any], str] | None:
    '按「市 → 省 → 大区」的粗细顺序认地区，返回 (字典行, 文件名里的原文写法)。'
    rows = [row for row in (regions or []) if isinstance(row, dict)]
    for level in (2, 1, 0):
        pool = [row for row in rows if int(row.get("level") or 0) == level]
        best: tuple[dict[str, Any], str] | None = None
        for row in pool:
            for form in region_forms(str(row.get("name") or "")):
                if len(form) < 2 or form not in flat:
                    continue
                if best is None or len(form) > len(best[1]):
                    best = (row, form)
        if best is not None:
            return best
    return None
def register_school(fields: dict[str, Any]) -> None:
    '预填认出的学校来自 dim_schools：先把这一行登记进工作区字典。'
    school = fields.get("school") if isinstance(fields, dict) else None
    if not isinstance(school, dict):
        return
    ident = str(school.get("id") or "").strip()
    full = str(school.get("full_name") or "").strip()
    if not ident or not full:
        return
    try:
        from . import dictionary
        dictionary.ensure_school(ident, full, school.get("short_name"))
    except Exception:  # noqa: BLE001 - 登记失败是小事，不许把预填带崩
        return
__all__ = [
    "ORG_RE",
    "SCHOOL_RE",
    "SHORT_SCHOOL_RE",
    "org_of",
    "register_school",
    "school_of",
    "REGION_SUFFIXES",
    "SCHOOL_ABBREVIATIONS",
    "SCHOOL_NAME_MIN",
    "SCHOOL_NAME_SUFFIXES",
    "academic_year_of",
    "canonical_region",
    "exam_level_of",
    "exam_type_of",
    "level_row",
    "region_display_of",
    "region_hit",
    "is_subsequence",
    "region_forms",
    "school_alias_hit",
    "school_hit",
    "school_name_canonical",
    "school_name_forms",
    "school_region",
]
