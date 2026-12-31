"""录题表单 / 3.0 契约文档 → 落库对象：把名字/编码解析成外键，并拆出题干层字段。

只做解析与归一，不写库；任何解析不了的词都在这里收成 ``EntryRejected``，
由路由原样回 422。所有字典查询都是单表 SELECT，跨表关系留给 writer 分步落库。

3.0 两层语义：``stem_key / prompt / ordinal / module_code`` 是题干-问法拆分后的
入口字段；旧 1.0/2.0/2.1 文档由契约层归一后再进来（compat_store），缺省 ``ordinal=1``。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

from . import dao_dictionary, dao_module_map, regions
from .models import (
    NewExam,
    NewImage,
    NewOption,
    NewQuestion,
    NewSolution,
    NewSupplement,
)
from .writer import EntryRejected, normalize_exam_type
from jzo_plugin_sdk.naming import parse_mock_round

_IMAGE_ROLES = {"stem": "stem", "option": "option", "solution": "solution", "answer": "answer"}
# 录题插件写私有数据的反向域名命名空间：批次面板选的考试层级就落在这里。
_EDITOR_EXTENSION = "org.jiuzhang.editor"

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class EntryQuestion:
    """``NewQuestion`` + 题干层字段（stem_key/prompt/ordinal/module_id/卷名）。

    用委托而不是改 ``models.NewQuestion``：老调用方与测试仍可只传 NewQuestion，
    writer 用 getattr 取缺省值；等两层模型稳定后再把字段收进 models。
    """

    base: NewQuestion
    stem_key: str = ""
    prompt: str = ""
    ordinal: int = 1
    module_id: int | None = None
    exam_name: str | None = None
    # 全部来源卷关系（每条 = (NewExam, 卷名)）；没有主次之分，全部写进 stem_exams。
    exams: tuple[tuple[Any, str | None], ...] = ()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.base, name)


def _text(value: Any, limit: int) -> str:
    return str("" if value is None else value).strip()[:limit]


def _int_or_none(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number


def _ids_of(values: Any) -> list[int | str]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        values = [values]
    return [item for item in values if isinstance(item, (int, str)) and str(item).strip()]


def _resolve_ids(
    conn: sqlite3.Connection, values: Any, lookup
) -> tuple[tuple[int, ...], tuple[str, ...]]:
    numeric: list[int] = []
    codes: list[str] = []
    for item in _ids_of(values):
        if isinstance(item, int) and not isinstance(item, bool):
            numeric.append(item)
        else:
            codes.append(str(item).strip())
    found_codes, missing = lookup(conn, codes)
    return tuple(dict.fromkeys([*numeric, *found_codes])), missing


def _stem_document(document: dict[str, Any]) -> dict[str, Any]:
    """3.0 题干文档可能直接以对象形式挂在 ``stem`` 上；拆出来便于逐字段归一。"""
    raw = document.get("stem")
    return raw if isinstance(raw, dict) else {}


def _stem_content(document: dict[str, Any], stem_doc: dict[str, Any]) -> str:
    raw = document.get("stem")
    if isinstance(raw, str) and raw.strip():
        return _text(raw, 50000)
    return _text(stem_doc.get("content") or stem_doc.get("stem_text"), 50000)


def _options_raw(document: dict[str, Any], stem_doc: dict[str, Any]) -> Any:
    if isinstance(stem_doc.get("options"), list):
        return stem_doc["options"]
    return document.get("options")


def _option_rows(raw: Any) -> tuple[NewOption, ...]:
    if not isinstance(raw, list):
        return ()
    options: list[NewOption] = []
    for index, item in enumerate(raw[:8]):
        if not isinstance(item, dict):
            continue
        label = _text(item.get("key") or item.get("label"), 1).upper() or "ABCDEFGH"[index]
        content = _text(item.get("content") or item.get("text"), 20000)
        image_ids = item.get("image_ids")
        if content or (isinstance(image_ids, list) and image_ids):
            options.append(NewOption(label, content, False))
    return tuple(options)


def _answer_text(document: dict[str, Any], is_choice: bool) -> tuple[str, list[str]]:
    answer = document.get("answer")
    letters: list[str] = []
    if isinstance(answer, dict):
        raw_letters = answer.get("choice_keys")
        if isinstance(raw_letters, list):
            letters = [_text(item, 1).upper() for item in raw_letters if _text(item, 1)]
        text = _text(answer.get("final") or answer.get("content"), 20000)
    else:
        text = _text(answer, 20000)
        letters = [letter for letter in text.upper() if letter in "ABCDEFGH"]
    if is_choice:
        letters = list(dict.fromkeys(letters))
        return "".join(letters), letters
    return text, []


def _mark_correct(options: tuple[NewOption, ...], letters: list[str]) -> tuple[NewOption, ...]:
    if not letters:
        return options
    return tuple(
        NewOption(option.label, option.content, option.label in letters) for option in options
    )


def _images(document: dict[str, Any]) -> tuple[NewImage, ...]:
    raw = document.get("images")
    if not isinstance(raw, list):
        return ()
    images: list[NewImage] = []
    for index, item in enumerate(raw[:32]):
        if not isinstance(item, dict):
            continue
        path = _text(item.get("uri") or item.get("path") or item.get("src"), 500)
        if not path:
            continue
        role = _IMAGE_ROLES.get(_text(item.get("role"), 16), "stem")
        images.append(
            NewImage(
                belongs_to=role,
                path=path,
                alt=_text(item.get("alt"), 200) or None,
                sort_order=index,
                option_label=_text(item.get("option_key"), 1).upper() or None,
                tikz_code=_text(item.get("tikz_code"), 20000) or None,
            )
        )
    return tuple(images)


def _supplements(document: dict[str, Any]) -> tuple[NewSupplement, ...]:
    raw = document.get("supplements")
    items: list[NewSupplement] = []
    seen: set[tuple[str, str]] = set()

    def add(namespace: str, field_key: str, value: str) -> None:
        if not namespace or not value or (namespace, field_key) in seen:
            return
        seen.add((namespace, field_key))
        items.append(NewSupplement(namespace, field_key, value, len(items)))

    if isinstance(raw, list):
        for item in raw[:32]:
            if not isinstance(item, dict):
                continue
            add(
                _text(item.get("namespace"), 32),
                _text(item.get("field_key"), 32) or "正文",
                _text(item.get("field_value") or item.get("value"), 20000),
            )
    # 引擎没有标签表：录题端收集的交叉标签按命名空间落进补充表，一条一个。
    tags = document.get("tags")
    if isinstance(tags, str):
        tags = [tag for tag in tags.replace("，", ",").split(",") if tag.strip()]
    if isinstance(tags, list):
        for tag in tags[:32]:
            text = _text(tag, 32)
            add("标签", text, text)
    return tuple(items)


def _taxonomy_ids(document: dict[str, Any], key: str) -> Any:
    taxonomy = document.get("taxonomy")
    if not isinstance(taxonomy, dict):
        return None
    return taxonomy.get(key)


DEFAULT_EXAM_GRADE_ID = 12


def _school_ids(conn: sqlite3.Connection, raw: dict[str, Any]) -> tuple[int, ...]:
    values = raw.get("school_ids")
    if not isinstance(values, list):
        values = []
    primary = raw.get("school_id")
    if primary not in (None, ""):
        values = [primary, *values]
    ids: list[int] = []
    missing: list[str] = []
    for item in values[:24]:
        school_id = _int_or_none(item)
        if school_id is None:
            code = _text(item, 40)
            row = conn.execute(
                "SELECT id FROM dim_schools WHERE code = ?", (code,)
            ).fetchone()
            school_id = None if row is None else int(row[0])
            if school_id is None:
                missing.append(code)
                continue
        if school_id not in ids:
            ids.append(school_id)
    if missing:
        raise EntryRejected("学校编码不在字典里：" + "、".join(missing))
    return tuple(ids)


def _region_id(conn: sqlite3.Connection, raw: dict[str, Any]) -> int | None:
    numeric = _int_or_none(raw.get("region_id"))
    if numeric is not None:
        row = conn.execute("SELECT id FROM dim_regions WHERE id = ?", (numeric,)).fetchone()
        if row is not None:
            return int(row[0])
    text = _text(raw.get("region"), 64)
    if not text:
        return None
    row = conn.execute(
        "SELECT id FROM dim_regions WHERE name = ? "
        "ORDER BY CASE level WHEN 0 THEN 0 WHEN 1 THEN 1 ELSE 2 END, id LIMIT 1",
        (text,),
    ).fetchone()
    if row is not None:
        return int(row[0])
    return regions.match_region_id(text)


def _exam_region_id(conn: sqlite3.Connection, raw: dict[str, Any]) -> int | None:
    """契约里 source.region 是单值文本；v18 粗粒度单值落 exams.region_id（可空）。"""
    return _region_id(conn, raw)


def _exam_level(
    conn: sqlite3.Connection, document: dict[str, Any], raw: dict[str, Any]
) -> str | None:
    """考试层级：批次面板选的字典 ID 在 extensions 里，必须优先认它。

    2026-12-04 起 ``apply_meta_to_document`` 不再把层级写进 ``source``（契约的 source
    白名单没有这一格），而是写进 ``extensions["org.jiuzhang.editor"]``：
    ``exam_level_id`` 是字典主键，``exam_level`` 是名字。这里先读扩展，读不到再回退
    ``source`` 的老字段，保证只带名字的老草稿仍能落库。

    脏 ID（不是正整数、或字典里查不到）不抛异常：记一条警告并按未填处理，
    不让一条过期下拉值把整批题的入库打断。
    """
    extensions = document.get("extensions")
    slot = extensions.get(_EDITOR_EXTENSION) if isinstance(extensions, dict) else None
    slot = slot if isinstance(slot, dict) else {}
    supplied = slot.get("exam_level_id")
    if supplied not in (None, "") and not isinstance(supplied, bool):
        level_id = _int_or_none(supplied)
        if level_id is not None and level_id > 0:
            row = conn.execute(
                "SELECT id FROM dict_exam_levels WHERE id = ?", (level_id,)
            ).fetchone()
            if row is not None:
                # writer 的 ``_exam_level_id`` 收数字串：把字典 ID 原样交给它落外键。
                return str(int(row[0]))
        _LOGGER.warning(
            "考试层级 ID 不在字典里，exams.exam_level_id 置空：%r", supplied
        )
        return None
    name = _text(slot.get("exam_level"), 32)
    if name:
        return name
    return _text(raw.get("exam_level") or raw.get("level"), 32) or None


def _source_batch(document: dict[str, Any]) -> dict[str, Any]:
    """录题端在私有扩展里带来的批次溯源：批次号 / 原文件名 / 原文件 SHA-256。

    契约根与 ``source`` 都不收批次号，只能走反向域名扩展；这里只读不写。
    """
    extensions = document.get("extensions")
    slot = extensions.get(_EDITOR_EXTENSION) if isinstance(extensions, dict) else None
    slot = slot if isinstance(slot, dict) else {}
    return {
        "source_batch_id": _text(slot.get("source_batch_id"), 64) or None,
        "file_name": _text(slot.get("source_file_name"), 200) or None,
        "file_sha256": _text(slot.get("source_file_sha256"), 64) or None,
    }


def _exam_from_source(
    conn: sqlite3.Connection,
    document: dict[str, Any],
    raw: dict[str, Any],
    *,
    subject_id: int,
    grade_id: int | None,
    batch_info: dict[str, Any] | None = None,
) -> tuple[NewExam | None, str | None]:
    """一条来源事实 → 一张卷（NewExam）；缺考试类型时不硬编假类型。"""
    exam_type = normalize_exam_type(raw.get("exam_type"))
    if not exam_type:
        return None, None
    year = _int_or_none(raw.get("year"))
    if year is None or not 1900 <= year <= 2100:
        year = 1900
    month = _int_or_none(raw.get("month"))
    if month is not None and not 1 <= month <= 12:
        month = None
    mock_round = _int_or_none(raw.get("mock_round"))
    if mock_round is None:
        mock_round = parse_mock_round(raw.get("exam_type"))
    if mock_round is not None and not 1 <= mock_round <= 10:
        mock_round = None
    semester = _text(raw.get("semester"), 8) or None
    if semester not in (None, "上学期", "下学期"):
        semester = None
    exam_name = _text(raw.get("paper_title"), 120) or None
    school_ids = _school_ids(conn, raw)
    exam_org = _text(
        raw.get("exam_org") or raw.get("exam_org_name")
        or raw.get("body") or raw.get("exam_subject") or raw.get("school"),
        120,
    ) or None
    if not exam_org and school_ids:
        # 学校按实体 ID 引用：来源里没带名称文本时，按 ID 从学校字典取当前全称。
        row = conn.execute(
            "SELECT name, short_name FROM dim_schools WHERE id = ?",
            (school_ids[0],),
        ).fetchone()
        if row is not None:
            exam_org = _text(row["name"] or row["short_name"], 120) or None
    batch = batch_info if isinstance(batch_info, dict) else {}
    exam = NewExam(
        year=year,
        exam_level=_exam_level(conn, document, raw),
        exam_org=exam_org,
        exam_org_type=_text(raw.get("exam_org_type"), 16) or None,
        region_id=_exam_region_id(conn, raw),
        month=month,
        mock_round=mock_round,
        semester=semester,
        subject_id=subject_id,
        grade_id=grade_id or DEFAULT_EXAM_GRADE_ID,
        exam_type=exam_type,
        question_no=_text(raw.get("question_no"), 20) or None,
        school_ids=school_ids,
        file_sha256=batch.get("file_sha256"),
        file_name=batch.get("file_name"),
        source_batch_id=batch.get("source_batch_id"),
    )
    return exam, exam_name


def _exam(
    conn: sqlite3.Connection,
    document: dict[str, Any],
    *,
    subject_id: int,
    grade_id: int | None,
) -> tuple[NewExam | None, str | None]:
    raw = document.get("source")
    if not isinstance(raw, dict):
        return None, None
    return _exam_from_source(conn, document, raw,
                             subject_id=subject_id, grade_id=grade_id,
                             batch_info=_source_batch(document))


def _extension_meta(document: dict[str, Any]) -> tuple[int | None, str]:
    """录题插件把模块塞在 extensions 里时，从扩展条目提升出来。

    返回 (module_id, module_code)；优先 org.jiuzhang.editor 命名空间。
    """
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        return None, ""
    preferred = extensions.get("org.jiuzhang.editor")
    candidates = [preferred, *(value for key, value in extensions.items()
                               if key != "org.jiuzhang.editor")]
    numeric: int | None = None
    code = ""
    for value in candidates:
        if not isinstance(value, dict):
            continue
        numeric = numeric or _int_or_none(value.get("module_id"))
        code = code or _text(value.get("module_code"), 64)
    return numeric, code


def _module_id(
    conn: sqlite3.Connection,
    document: dict[str, Any],
    stem_doc: dict[str, Any],
    *,
    subject_id: int,
) -> int | None:
    """模块是 v18 新增的平级字典：接受 module_id / module_code / module 名称。

    3.0 契约根上没有 module 字段，录题插件会把它放在 extensions（反向域名键）里，
    这里一并提升；根 ``module_code`` 优先，其次扩展条目。
    """
    ext_numeric, ext_code = _extension_meta(document)
    numeric = (
        _int_or_none(document.get("module_id") or stem_doc.get("module_id"))
        or ext_numeric
    )
    code = (
        _text(document.get("module_code"), 64)
        or _text(stem_doc.get("module_code"), 64)
        or ext_code
    )
    name = _text(document.get("module"), 64) or _text(stem_doc.get("module"), 64)
    if numeric is None and not code and not name:
        return None
    if numeric is not None:
        row = conn.execute(
            "SELECT id, subject_id FROM dim_modules WHERE id = ?", (numeric,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id, subject_id FROM dim_modules WHERE code = ? OR name = ? LIMIT 1",
            (code or name, name or code),
        ).fetchone()
    if row is None:
        raise EntryRejected("模块不在字典里：" + (code or name or str(numeric)))
    if int(row[1]) != int(subject_id):
        raise EntryRejected("模块与学科不匹配：" + (code or name or str(numeric)))
    return int(row[0])


def _stem_key(document: dict[str, Any], stem_doc: dict[str, Any]) -> str:
    return _text(document.get("stem_key") or stem_doc.get("stem_key"), 64)


def _ordinal(document: dict[str, Any]) -> int:
    value = _int_or_none(document.get("ordinal"))
    return 1 if value is None or not 1 <= value <= 99 else value


def _solution_rows(document: dict[str, Any]) -> tuple[NewSolution, ...]:
    """文档 → 多解行（最多 8 条，主解恰好一条，数组顺序即 sort_order）。

    老调用方只传 ``solution`` 时退化成单条主解；两者都有时以 ``solutions``
    为准，``solution`` 只用于缺省主解判定与一致性兜底。
    """
    raw = document.get("solutions")
    rows: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw[:8]:
            if not isinstance(item, dict):
                continue
            content = _text(item.get("content"), 50000)
            if not content.strip():
                continue
            title = _text(item.get("title"), 80).strip() or None
            rows.append({
                "content": content,
                "title": title,
                "primary": item.get("is_primary") is True,
            })
    legacy = _text(document.get("solution"), 50000)
    if not rows:
        if not legacy.strip():
            return ()
        return (NewSolution(content=legacy, title=None, is_primary=True, sort_order=0),)
    explicit = [index for index, row in enumerate(rows) if row["primary"]]
    if explicit:
        primary = explicit[0]
    elif legacy.strip():
        matched = [index for index, row in enumerate(rows) if row["content"] == legacy]
        primary = matched[0] if len(matched) == 1 else 0
    else:
        primary = 0
    return tuple(
        NewSolution(
            content=row["content"],
            title=row["title"],
            is_primary=index == primary,
            sort_order=index,
        )
        for index, row in enumerate(rows)
    )


def prepare_question(conn: sqlite3.Connection, document: Any, *, exact_type: bool = False,
                     sources: list[dict[str, Any]] | None = None) -> EntryQuestion:
    if not isinstance(document, dict):
        raise EntryRejected("题目必须是对象")
    dictionaries = dao_dictionary.load_dictionaries(conn)
    stem_doc = _stem_document(document)

    subject = dao_dictionary.resolve_subject(
        dictionaries,
        subject_id=_int_or_none(document.get("subject_id")),
        name=_text(document.get("subject"), 40),
        # 录题端目前只做数学：表单没带学科时默认收进数学，不把题写进空学科。
        code=_text(document.get("subject_code"), 32) or "mathematics",
    )
    if subject is None:
        raise EntryRejected("学科不在字典里：请从下拉候选里选")
    grade = dao_dictionary.resolve_grade(
        dictionaries,
        grade_id=_int_or_none(document.get("grade_id")),
        name=_text(document.get("grade"), 20),
        code=_text(document.get("grade_code"), 16),
    )
    type_text = _text(document.get("type"), 32) or _text(stem_doc.get("format"), 32)
    question_type = (
        dao_dictionary.resolve_question_type_exact(dictionaries, type_text)
        if exact_type
        else dao_dictionary.resolve_question_type(dictionaries, type_text)
    )
    if question_type is None:
        raise EntryRejected("题型不在字典里")
    difficulty = dao_dictionary.resolve_difficulty(
        dictionaries, _text(document.get("difficulty"), 8)
    )
    if difficulty is None:
        raise EntryRejected("难度不在字典里（L1–L5）")
    quality = dao_dictionary.resolve_quality(dictionaries, _text(document.get("quality"), 16))
    if quality is None:
        raise EntryRejected("质量分档不在字典里")

    is_choice = question_type.code in ("single_choice", "multiple_choice")
    options = _option_rows(_options_raw(document, stem_doc)) if is_choice else ()
    answer_text, letters = _answer_text(document, is_choice)
    options = _mark_correct(options, letters)

    point_ids, missing_points = _resolve_ids(
        conn,
        document.get("knowledge_point_ids") or _taxonomy_ids(document, "knowledge_point_ids"),
        dao_dictionary.knowledge_ids_by_codes,
    )
    if missing_points:
        raise EntryRejected("知识点编码不在字典里：" + "、".join(missing_points))

    # v20 题干模块的来源：老师显式指定优先；没指定时由选中的知识点自动带出，
    # 只有「全部知识点唯一指向同一个模块」才带，跨模块或没有模块一律留空。
    module_id = _module_id(conn, document, stem_doc, subject_id=subject.id)
    if module_id is None:
        module_id = dao_module_map.derived_module_id(conn, list(point_ids))

    exam, exam_name = _exam(
        conn,
        document,
        subject_id=subject.id,
        grade_id=None if grade is None else grade.id,
    )
    exam_links: list[tuple[Any, str | None]] = []
    if exam is not None:
        exam_links.append((exam, exam_name))
    for extra_raw in (sources or []):
        if not isinstance(extra_raw, dict):
            continue
        extra_exam, extra_name = _exam_from_source(
            conn, {}, extra_raw,
            subject_id=subject.id,
            grade_id=None if grade is None else grade.id,
        )
        if extra_exam is not None:
            exam_links.append((extra_exam, extra_name))
    solution_rows = _solution_rows(document)
    primary_solution = next(
        (row.content for row in solution_rows if row.is_primary), "")
    base = NewQuestion(
        stem=_stem_content(document, stem_doc),
        subject_id=subject.id,
        question_type_id=question_type.id,
        difficulty_id=difficulty.id,
        quality_id=quality.id,
        options=options,
        answer=answer_text,
        solution=primary_solution,
        solutions=solution_rows,
        remark=_text(document.get("remark"), 20000),
        supplements=_supplements(document),
        images=_images(document),
        knowledge_point_ids=point_ids,
        exam=exam,
    )
    return EntryQuestion(
        base=base,
        stem_key=_stem_key(document, stem_doc),
        prompt=_text(document.get("prompt"), 5000),
        ordinal=_ordinal(document),
        module_id=module_id,
        exam_name=exam_name,
        exams=tuple(exam_links),
    )


__all__ = ["EntryQuestion", "prepare_question"]
