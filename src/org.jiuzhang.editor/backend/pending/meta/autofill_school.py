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
# 层级判定的唯一判据是「文件名字面认得出一所学校」（见 autofill._exam_level_of）：
# 旧的 SCHOOL_LEVEL_TYPES（月考 / 期中 / 期末 / 开学考 / 周测）类型条件已于
# 2026-12-05 由主公去掉——认出学校就是学校统考，与考试类型无关。
# 中文缩略：文件名写「哈师大附中」，字典写「哈尔滨师范大学附属中学」。比较前把两边
# 都归到**简称形**（附属中学→附中、师范大学→师大、外国语→外语、第X中学→X中）。
# 只做「长 → 短」单向替换：表里没有任何两条互为反向，套一遍不会来回翻。
# 归一出来的串只用于比较，展示文本一律照文件名原文（主公 2026-12-05 定稿）。
SCHOOL_ABBREVIATIONS: tuple[tuple[str, str], ...] = (
    ("附属中学", "附中"),
    ("师范大学", "师大"),
    ("外国语", "外语"),
    ("第一中学", "一中"),
    ("第二中学", "二中"),
    ("第三中学", "三中"),
)
# 缩略子序列只认纯汉字的校名片段：掺了字母 / 数字的片段是年份、卷号，不是校名。
_HAN_ONLY = re.compile(r"^[\u4e00-\u9fa5]+$")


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
    """校名的比较形：先去掉末尾的「校」，再把常见全称缩成简称形。

    只给匹配用（``school_hit`` 的缩略兜底），**绝不**用来回写字典或展示：
    全称「哈尔滨师范大学附属中学」的比较形是「哈尔滨师大附中」。
    """
    text = str(name or "").strip()
    if text.endswith("校") and len(text) > 4:
        text = text[:-1]
    for full, short in SCHOOL_ABBREVIATIONS:
        text = text.replace(full, short)
    return text


def _abbreviation_hit(flat: str,
                      pool: list[dict[str, Any]]) -> tuple[dict[str, Any], str, str] | None:
    """缩略子序列兜底：文件名「哈师大附中」→ dim_schools 的「哈尔滨师范大学附属中学」。

    文件名里的校名片段常常是「城市简称 + 中文缩略」：哈师大附中 / 大庆实验 / 哈三中，
    字典里存的却是全称。四条判据缺一不可：
    ① 片段是**纯汉字、≥3 字**（掺字母数字的是年份、卷号，不是校名）；
    ② 两边都归到简称形后，片段是全称的**字符子序列**（按顺序出现、不要求连续：
       哈…师大…附中）；
    ③ 片段的**首字与全称首字相同**、**末字与全称末字相同**——缩略写法总保留头一个字
       （城市或校名首字）与尾巴（中 / 学 / 校），中间才省。首字这一条挡住「外国语学校」
       这种通用尾巴去认「长春外国语学校」，末字这一条挡住「哈师大附小」去认附属中学；
       两条都只认「头尾都在、中间省了」的那一种缩写。
    命中多条时取全称最短的一条（覆盖度最高，与字面命中的「最长优先」同一个道理）。
    认不出回 None，绝不按相近字猜。
    """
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
    """文件名 → dim_schools 的一行：全称/简称双向认，最长的那一条优先。

    返回 (字典行, 命中写法, 命中的是哪一列)；认不出回 None，绝不按相近字猜。
    学校片段取最长：「哈尔滨市第三中学校」必须压过同段的「三中」——否则一段校名
    先被短简称抢走，学校 ID 与地区就挂到另一所去了。
    字面写法全落空时再走一次缩略子序列兜底（``_abbreviation_hit``）：
    「哈师大附中」既不是全称、也不是简称，但缩略后的字符子序列就是那所学校的全称。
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
        # 全称 / 简称的字面写法一个都没落上：退一步按缩略子序列认
        # （「哈师大附中」→「哈尔滨师范大学附属中学」），认不出仍旧回 None。
        return _abbreviation_hit(flat, pool)
    return best[2], best[3], best[4]


# 校名的俗写：城市名 + 特征词（「大庆铁人」就是大庆铁人中学，文件名把「中学」省了）。
# 全称 / 简称 / 缩略子序列三种认法都在上面；这一种要城市名做前缀，得连区划字典一起看，
# 所以调用方要把 regions 一并传进来（别的认法不需要）。
_ALIAS_TAILS = ("高级中学", "实验中学", "中学校", "中学", "附中", "小学", "学校", "高中", "中")


def school_alias_hit(flat: str, schools: Any,
                     regions: Any) -> tuple[dict[str, Any], str, str] | None:
    """城市名 + 特征词 → dim_schools 的一行：「大庆铁人」→ 大庆铁人中学。

    三条判据缺一不可：特征词（校名去掉「中学 / 高中 / 中」这类尾巴）≥2 字、城市名是
    这所学校自己的市级区划（dim_schools.region_id 那一行）、拼出来的整段原样出现在
    文件名里；特征词自己已经带城市名的（「大庆实验」「哈三中」）不再拼，免得拼出怪串。
    认不出回 None，绝不按相近字猜。
    """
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


# ---------------------------------------------------------------- 考试层级

# 考试层级关键词表：与 dict_exam_levels 的 7 个名字一一对应（2026-12-05 改名后），
# 只在文件名字面上认，先命中先算；名字改了这张表必须跟着改，否则层级认不出来。
# 这张表排在**学校之后**：文件名字面出现了具体学校的全称 / 简称就是学校统考
# （见 exam_level_of 的①），学校一个都没认出来才轮到这些关键词说话。
EXAM_LEVEL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("市级联考", re.compile(r"市级联考|市联考|地市联考")),
    ("市级统考", re.compile(r"市级统考|市统考")),
    ("省级联考", re.compile(r"省级联考|省联考")),
    ("省内统考", re.compile(r"省内|省级")),
    ("区县统考", re.compile(r"区县|学区")),
    # 「高考」不在这张表里：省高考要保住地区（见 exam_level_of 的高考分支）。
    ("全国统考", re.compile(r"全国统考|全国卷|全国[甲乙丙]卷|新课标卷")),
    ("学校统考", re.compile(r"学校统考|校级考试|学校")),
)

# 「高考」两个字的卷：先看有没有具体省/市的线索，决定省内统考还是全国统考。
_GAOKAO_RE = re.compile(r"高考")
# 地区线索只认行政通名：「黑龙江省」「哈尔滨市」「内蒙古自治区」都算，
# 「省」出现在「省实验中学」这类校名里也算——那是省会的卷，仍属地缘卷。
_REGION_CLUE_RE = re.compile(r"省|市|自治区|自治州|盟")

# 不带「市级」二字的市域卷：「XX市2024…」「XX市…届」按市域统考算。
_CITY_LEVEL_RE = re.compile(r"[\u4e00-\u9fa5A-Za-z]{1,6}市(?=\s*(?:19|20)\d{2}|届)")


def exam_level_of(flat: str, school: str) -> str:
    """文件名 → 考试层级名字；认不出回空串，绝不瞎填。

    口径（2026-12-05 主公定稿，先命中先算）：
    ① **学校排最前**：文件名字面出现了某所学校的全称或简称（「哈三中」「大庆实验中学」）
       → 学校统考。**不看考试类型**（月考 / 期中 / 模拟考 / 阶段考试 / 高考都一样），
       也不让「XX市」「XX省」这类层级关键词抢在前面：同一份文件既写了学校又写了
       地市，那就是这所学校的卷。
    ② 学校一个都没认出来，才看层级关键词（省内 / 省级 / 市级联考 / 市级统考 / 区县 / 全国卷 …）；
    ②b 只写「高考」的：带省/市线索 → 省内统考（保住地区），无线索 → 全国统考；
    ③ 「XX市2024…」「XX市…届」这种不带「市级」二字的市域卷 → 市级统考。
    三条都没命中就回空串：层级留空等老师自己选，绝不猜。

    旧口径（2026-12-05 前）要求「认出学校 **且** 类型 ∈ 月考/期中/期末/开学考/周测」
    才判学校统考，于是「大庆实验中学…阶段考试」层级空着、老师还得手选；主公当场把
    判据改成「见校名即学校统考」，考试类型不再是条件。学校要排在最前，也与这条同源。
    """
    if school:
        return "学校统考"
    for name, pattern in EXAM_LEVEL_RULES:
        if pattern.search(flat):
            return name
    # 高考：省高考必须保住地区（判成全国统考会被 sync 层把地区与主体清空），
    # 只有「全网都一样的全国卷」才是全国统考；地区线索一个字都没写的也按全国算。
    if _GAOKAO_RE.search(flat):
        return "省内统考" if _REGION_CLUE_RE.search(flat) else "全国统考"
    if _CITY_LEVEL_RE.search(flat):
        return "市级统考"
    return ""


# ---------------------------------------------------------------- 考试类型

# 考试类型关键词表（2026-12-05 主公定稿的**优先顺序**，先命中先算）：
# ① 期中 / 期末；② 模拟考一族（一模…、模考、联考）；③ 高考；④ 学业水平；
# ⑤ 月考 / 周测 / 开学考 / 竞赛 / 强基 / 自主招生（月考字面写着就认，不必等兜底）。
# 与前端 core_meta_parse.js 的 EXAM_RULES 同源，顺序按这次口径重排过：
# 期中 / 期末提到最前，模拟考一族合并（含「联考」），强基与自主招生补进来。
EXAM_TYPE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("期中", re.compile(r"期中")),
    ("期末", re.compile(r"期末")),
    ("模拟考", re.compile(r"模拟考|模拟考试|[一二三四五六七八九十\d]+模|模考|联考")),
    ("高考", re.compile(r"高考|全国卷|新高考")),
    ("学业水平", re.compile(r"学业水平|合格性考试|合格考|会考|学考")),
    ("周测", re.compile(r"周测|周考")),
    ("开学考", re.compile(r"开学考|开学考试|摸底考")),
    ("月考", re.compile(r"月考|月测|月度考")),
    ("竞赛", re.compile(r"竞赛|联赛")),
    ("强基计划", re.compile(r"强基计划|强基")),
    ("自主招生", re.compile(r"自主招生|自招")),
)


def exam_type_of(flat: str, exam_level: str = "") -> str:
    """文件名 → 考试类型；认不出回空串，绝不瞎填。

    七段口径（先命中先算，2026-12-05 主公定稿）：
    ① 期中 / 期末最高：这两类文件名基本都会写，写了一定是它（「期中模拟考」是期中）；
    ② 模拟考一族：一模 / 二模 / 三模 / 模拟考 / 模考 / 联考——**排在月考之前**，
       所以「哈三中…一模」是模拟考，不是月考；
    ③ 高考（含全国卷 / 新高考卷）；④ 学业水平 / 合格性考试；
    ⑤ 月考 / 周测 / 开学考 / 竞赛 / 强基 / 自主招生（字面写了「月考」就认，不必等兜底）；
    ⑥ 上面全落空、而层级是**学校统考**（文件名字面认得出一所学校）→ 月考：
       学校自己的卷子只会是月考 / 期中 / 期末这类，期中期末①②已经认过了，
       剩下那些「阶段考试」「阶段性考试」「质量检测」的含糊说法就是月考；
    ⑦ 一条都没命中就回空串，留空等老师自己选。
    """
    for name, pattern in EXAM_TYPE_RULES:
        if pattern.search(flat):
            return name
    if str(exam_level or "") == "学校统考":
        return "月考"
    return ""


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
