"""学校字典的匹配口径：文件名里的校名片段 → dim_schools 的一行，附带地区与学年。

从 ``autofill.py`` 拆出来的同目录兄弟文件（550 行红线）：那边管「文件名整体怎么解析」，
这里只管「校名怎么认、认出来之后地区怎么定」这两件纯函数，不碰库、不碰网络。

地区（省 / 市两级区划）的认法也在这里：同一个区划名在文件名里有「加不加省字」
多种写法，规则只留一处，``autofill.py`` 与 ``autofill_store.py`` 共用。

为什么学校要单认一遍：``autofill.py`` 的正则只按「中学 / 附中 / X中」这类后缀认，
认出来的是一段字；而参考地区与考试主体要的是 **dim_schools 的主键**——
只有真字典行才带得出它在哪个市、父级是哪个省。
"""

from __future__ import annotations

import re

from typing import Any

# 学校名在文件名里的写法差异：全称常带「市 / 省」这类行政字，简称常省掉校名尾巴。
# 两边都补一遍再比：字典写「哈尔滨市第三中学校」、文件名写「哈尔滨市第三中学」，
# 或者反过来，都要认得出是同一所。
SCHOOL_NAME_SUFFIXES = ("市", "省", "区", "县")
# 少于 3 个字的写法一律不认：「一中」「二中」这种两字简称在文件名里遍地都是，
# 宁可不认，也不把「高一期中」认成某所学校。
SCHOOL_NAME_MIN = 3
# 学校统考只认这五类校内考试：认出了学校不等于卷子是学校自己出的
# （一模 / 二模 / 高考那种仍是市级 / 省级卷）。
SCHOOL_LEVEL_TYPES = ("月考", "期中", "期末", "开学考", "周测")


# 学校名 / 机构名的正则真源仍是 autofill.py 的 SCHOOL_RE / ORG_RE / _SHORT_SCHOOL_RE，
# 这里照抄同一套模式，只为了让「认名字」与「认字典行」住在同一处（不能反向 import：
# autofill.py 已经 import 本模块，反向再 import 就成环）。
SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,12}?(?:高级中学|实验中学|第[一二三四五六七八九十\d]+中学"
    r"|中学|附中|小学|学校|[一二三四五六七八九十\d]+中))"
)
ORG_RE = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fa5]{2,14}?(?:教育科学研究院|教科院|考试中心|考试院"
    r"|教育局|教研室|联盟|联合体|协作体))"
)
# 学校简称：「哈三中」「市一中」这种 1–4 字前缀 + 序号 + 中。
SHORT_SCHOOL_RE = re.compile(
    r"([\u4e00-\u9fa5]{1,4}[一二三四五六七八九十\d]+中)(?!考|试|学|年级)")

def org_of(flat: str) -> str:
    """培训机构 / 教研单位：考试主体不是学校时的那一类。"""
    found = ORG_RE.search(flat)
    return found.group(1) if found else ""


def school_of(flat: str) -> str:
    """学校名：按后缀认，再剪掉「2024届 / 2024年」这类前缀噪音。

    「普通高中学业水平」里的「中学」是「高中＋学业」跨词撞出来的假命中，
    所以命中后要看后一个字：跟着「业」的、或者整段是「普通高中」的，一律不算学校。
    全称认不出时退一步认简称（「哈三中」「市一中」）；简称后面紧跟「考/试/学/年级」
    的是「期中考试」「高一期中」这类词，不是学校，照样不认。
    """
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
        # 「哈尔滨市第三中学校」与「哈尔滨市第三中学」是同一所。
        forms.add(core[:-1])
    return [form for form in forms if len(form) >= SCHOOL_NAME_MIN]


def school_hit(flat: str, schools: Any) -> tuple[dict[str, Any], str, str] | None:
    """文件名 → dim_schools 的一行：全称/简称双向认，最长的那一条优先。

    返回 (字典行, 命中写法, 命中的是哪一列)；认不出回 None，绝不按相近字猜。
    学校片段取最长：「哈尔滨市第三中学校」必须压过同段的「三中」——否则一段校名
    先被短简称抢走，学校 ID 与地区就挂到另一所去了。
    """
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
        return None
    return best[2], best[3], best[4]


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
    """年份 + 学期 → 学年「2022-2023」；定不出来就回空串。

    上学期考在学年的起始年：Y 年 → Y-(Y+1)；下学期考在结束年：(Y-1)-Y。
    学期空着就不猜——学年只由这两格决定，宁可留空也不编一个区间。
    """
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


# ---------------------------------------------------------------- 地区字典


# 地区名的行政后缀：字典里存的是核心名（黑龙江 / 大庆），文件名常写「黑龙江省」。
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
    """区划的规范键：去掉行政后缀。「黑龙江」与「黑龙江省」是同一个地区。

    只用于按名找 ID；展示文本一律保留文件名里的原文（主公 2026-12-05 定稿）。
    """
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
    """按「市 → 省 → 大区」的粗细顺序认地区，返回 (字典行, 文件名里的原文写法)。

    同名的省与市（如「吉林」）优先给市：参考地区越细越有用。
    """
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
    """预填认出的学校来自 dim_schools：先把这一行登记进工作区字典。

    批次 meta 只存 sch_ 号；读回来要能按号反查名字，保存时还要过「学校编号必须在
    字典里」那一关。已有行一个字都不改（老师改过的简称比引擎里的更金贵）。
    登记失败绝不许拦住预填——最多是字典里少一行，老师手动补一下就有。
    """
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
    "SCHOOL_LEVEL_TYPES",
    "SCHOOL_NAME_MIN",
    "SCHOOL_NAME_SUFFIXES",
    "academic_year_of",
    "canonical_region",
    "level_row",
    "region_display_of",
    "region_hit",
    "region_forms",
    "school_hit",
    "school_name_forms",
    "school_region",
]
