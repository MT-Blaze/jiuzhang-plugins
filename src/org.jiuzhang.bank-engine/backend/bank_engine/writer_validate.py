"""录题写入前的校验：题干/选项/答案口径、问法字段与卷/知识点外键。</"""""

from __future__ import annotations

import sqlite3
from typing import Any

from jzo_plugin_sdk import EntryRejected

from .writer_common import (
    CHOICE_CODES,
    OPTION_LABEL_RE,
    format_code,
    format_id,
    module_id,
    ordinal_of,
    prompt_text,
    stem_text,
)


def validate_exam(conn: sqlite3.Connection, exam: Any, subject_id: int,
                  problems: list[str]) -> None:
    """卷属性校验：v18 地区是 exams.region_id 单值可空，卷内无分值。"""
    if not exam.exam_type:
        problems.append("考试类型不能为空")
    if not 1900 <= int(exam.year) <= 2100:
        problems.append("试卷年份必须在 1900–2100 之间")
    if exam.month is not None and not 1 <= int(exam.month) <= 12:
        problems.append("试卷月份必须在 1–12 之间")
    if exam.mock_round is not None and not 1 <= int(exam.mock_round) <= 10:
        problems.append("模考轮次必须在 1–10 之间")
    if exam.semester not in (None, "上学期", "下学期"):
        problems.append("学期只能是上学期或下学期")
    if int(exam.subject_id) != int(subject_id):
        problems.append("试卷学科与题目学科不一致")
    for table, value, label in (
        ("dict_grades", exam.grade_id, "年级"),
        ("dict_subjects", exam.subject_id, "学科"),
    ):
        if conn.execute("SELECT 1 FROM " + table + " WHERE id = ?", (value,)).fetchone() is None:
            problems.append(f"试卷里的{label}不存在")
    region_id = getattr(exam, "region_id", None)
    if region_id is not None and conn.execute(
        "SELECT 1 FROM dim_regions WHERE id = ?", (region_id,)
    ).fetchone() is None:
        problems.append("试卷里的参考地区不存在：" + str(region_id))
    for school_id in dict.fromkeys(getattr(exam, "school_ids", ()) or ()):
        if conn.execute(
            "SELECT 1 FROM dim_schools WHERE id = ?", (school_id,)
        ).fetchone() is None:
            problems.append("试卷里的学校不存在：" + str(school_id))


def validate_question(conn: sqlite3.Connection, question: Any) -> None:
    """写给两层模型的前置校验；答案允许为空（2026-12-16：原卷可能没印答案，保存/入库不拦）。"""
    problems: list[str] = []
    text = stem_text(question)
    if not text:
        problems.append("题干不能为空")
    if len(text) > 50000:
        problems.append("题干过长（上限 50000 字）")
    for table, value, label in (
        ("dict_subjects", question.subject_id, "学科"),
        ("dict_question_types", format_id(question), "题型格式"),
        ("dict_difficulties", question.difficulty_id, "难度"),
        ("dict_question_qualities", question.quality_id, "质量分档"),
    ):
        if conn.execute("SELECT 1 FROM " + table + " WHERE id = ?", (value,)).fetchone() is None:
            problems.append(f"{label}不在字典里")
    place_module = module_id(question)
    if place_module is not None:
        row = conn.execute(
            "SELECT subject_id FROM dim_modules WHERE id = ?", (place_module,)
        ).fetchone()
        if row is None:
            problems.append("模块不在字典里")
        elif int(row[0]) != int(question.subject_id):
            problems.append("模块与学科不匹配")
    if len(prompt_text(question)) > 5000:
        problems.append("问法文字过长（上限 5000 字）")
    solution_rows = list(getattr(question, "solutions", ()) or ())
    if len(solution_rows) > 8:
        problems.append("解析最多 8 条")
    for index, row in enumerate(solution_rows):
        content = str(getattr(row, "content", "") or "")
        if not content.strip():
            problems.append(f"第 {index + 1} 条解析不能为空")
        elif len(content) > 50000:
            problems.append(f"第 {index + 1} 条解析过长（上限 50000 字）")
        title = str(getattr(row, "title", "") or "")
        if len(title) > 80:
            problems.append(f"第 {index + 1} 条解析标题过长（上限 80 字）")
    if not 1 <= ordinal_of(question) <= 99:
        problems.append("问法序号必须在 1–99 之间")
    image_options = {
        str(image.option_label) for image in question.images
        if image.belongs_to == "option" and image.option_label
    }
    labels: list[str] = []
    for option in question.options:
        if OPTION_LABEL_RE.match(option.label) is None:
            problems.append("选项标号只能是 A–H")
        if not option.content.strip() and option.label not in image_options:
            problems.append("选项 " + option.label + " 内容为空")
        if option.label in labels:
            problems.append("选项标号 " + option.label + " 重复")
        labels.append(option.label)
    code = format_code(conn, format_id(question))
    if code in CHOICE_CODES and len(question.options) < 2:
        problems.append("选择题至少要有两个选项")
    exam_links = getattr(question, "exams", ()) or ()
    exams = [exam for exam, _name in exam_links if exam is not None]
    if not exam_links and question.exam is not None:
        exams = [question.exam]
    for exam in exams:
        validate_exam(conn, exam, question.subject_id, problems)
    if problems:
        raise EntryRejected(problems)

    point_ids = list(dict.fromkeys(question.knowledge_point_ids))
    if point_ids:
        placeholders = ",".join("?" for _ in point_ids)
        rows = conn.execute(
            "SELECT id, subject_id FROM dim_knowledge_points "
            "WHERE id IN (" + placeholders + ")",
            point_ids,
        ).fetchall()
        found = {int(row[0]): int(row[1]) for row in rows}
        missing = [key for key in point_ids if key not in found]
        if missing:
            raise EntryRejected("知识点不存在：" + "、".join(str(key) for key in missing))
        wrong = [str(key) for key, subject in found.items() if subject != question.subject_id]
        if wrong:
            raise EntryRejected("知识点与学科不匹配：" + "、".join(wrong))


__all__ = ["validate_exam", "validate_question"]
