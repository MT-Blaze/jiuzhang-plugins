"""题库字典控制台的分类目录：数据归属题库引擎，界面插件只负责画。

宿主与看板侧栏都读这一份；表名、中文名和二级标签不在这里之外再抄一份。
"""

from __future__ import annotations

from typing import Any


def _subs(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"key": item.get("sub") or item["table"], "label": item["name"], "table": item["table"]}
        for item in items
    ]


_FOUNDATION = [
    {"table": "dict_subjects", "name": "学科", "desc": "语数英等 15 个一级学科。"},
    {"table": "dict_grades", "name": "年级", "desc": "小学到高三 12 个年级，含学段归属。"},
    {"table": "dict_question_types", "name": "题型", "desc": "单选 / 多选 / 填空 / 解答 / 证明五类。"},
    {"table": "dict_difficulties", "name": "难度", "desc": "L1–L5 五级难度。"},
    {"table": "dict_question_qualities", "name": "题目质量", "desc": "正常 / 待审 / 精品等质量标记。"},
    {"table": "dict_exam_levels", "name": "考试层级", "desc": "全国统考、省级联考、省内统考……学校统考 7 级。"},
    {"table": "dict_exam_types", "name": "考试类型", "desc": "高考、学业水平、模拟考、期中、期末、月考、周测、开学考、竞赛、强基计划、自主招生 11 类平级值。"},
    {"table": "dict_exam_orgs", "name": "考试主体", "desc": "出卷主体：学校 / 联考联盟 / 各级教育部门，学校主体挂 school_id。"},
]

_ENTITY = [
    {"table": "dim_regions", "name": "行政区划", "desc": "全国 / 东三省宏观节点 + 省 / 市两级区划，按 parent_id 合树。", "sub": "regions-schools"},
    {"table": "dim_schools", "name": "学校", "desc": "学校全称 / 简称，按 region_id 挂到地级市。", "sub": "regions-schools"},
    {"table": "dim_textbook_versions", "name": "教材版本", "desc": "各出版社教材版本，按学科区分。", "sub": "textbooks-chapters"},
    {"table": "dim_textbooks", "name": "教材册次", "desc": "版本下的必修一 / 七年级上册等册次。", "sub": "textbooks-chapters"},
    {"table": "dim_textbook_chapters", "name": "教材章节", "desc": "章 / 节目录树，按 parent_id 逐层展开。", "sub": "textbooks-chapters"},
    {"table": "dim_modules", "name": "模块", "desc": "学科模块（v18）：讲义按模块选节，题干挂 module_id；按学科区分。", "sub": "dim_modules"},
]

_TEACHING = [
    {"table": "dim_knowledge_points", "name": "知识点", "desc": "模块下挂知识点（v20）：双击改名、拖拽排序；教材章节是对照标签页。", "sub": "knowledge-modules"},
    {"table": "dim_exam_points", "name": "考点", "desc": "知识点下挂考点：新增 / 改名 / 辅助知识点标签。", "sub": "knowledge-modules"},
    {"table": "dict_subject_thoughts", "name": "学科思想", "desc": "数形结合、分类讨论等思想标签。"},
    {"table": "dict_solution_methods", "name": "解题方法", "desc": "配方法、换元法等 method 标签。"},
    {"table": "dict_core_competencies", "name": "核心素养", "desc": "三会导向的核心素养表现。"},
]

CATEGORIES: list[dict[str, Any]] = [
    {
        "key": "foundation",
        "title": "系统基石字典",
        "desc": "录题与检索共用的基础枚举：学科、年级、题型、难度、质量、考试层级、考试类型与考试主体。",
        "stage": 2,
        "items": _FOUNDATION,
        "subs": _subs(_FOUNDATION),
    },
    {
        "key": "entity",
        "title": "实体维度字典",
        "desc": "底层分表、前端合树：行政区划与学校一棵树，教材版本与章节一棵树；模块按学科平铺维护。",
        "stage": 2,
        "items": _ENTITY,
        "subs": [
            {"key": "regions-schools", "label": "行政区划与学校", "mode": "regions-schools"},
            {"key": "textbooks-chapters", "label": "教材与章节", "mode": "textbooks-chapters"},
            {"key": "dim_modules", "label": "模块", "table": "dim_modules"},
        ],
    },
    {
        "key": "teaching",
        "title": "教研属性字典",
        "desc": "教研核心：模块—知识点—考点是主线，教材章节只在「教材对照」里看；思想方法与核心素养平铺维护。",
        "stage": 3,
        "items": _TEACHING,
        "subs": [
            {"key": "knowledge-modules", "label": "知识点与考点", "mode": "module-linkage"},
            {"key": "knowledge-linkage", "label": "教材对照", "mode": "linkage"},
            {"key": "dict_subject_thoughts", "label": "学科思想", "table": "dict_subject_thoughts"},
            {"key": "dict_solution_methods", "label": "解题方法", "table": "dict_solution_methods"},
            {"key": "dict_core_competencies", "label": "核心素养", "table": "dict_core_competencies"},
            {"key": "focus-sync", "label": "同步考点", "mode": "focus-tree", "tree": "sync"},
            {"key": "focus-round1", "label": "一轮考点", "mode": "focus-tree", "tree": "round1"},
            {"key": "focus-round2", "label": "二轮考点", "mode": "focus-tree", "tree": "round2"},
        ],
    },
]


def categories() -> list[dict[str, Any]]:
    """返回目录的浅拷贝：调用方只读，改不动这里的单源。"""
    return [dict(category) for category in CATEGORIES]


__all__ = ["CATEGORIES", "categories"]
