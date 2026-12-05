"""考试主体：按名字懒创建 ``dict_exam_orgs`` 行，并推断主体类型。

不预建 347 所学校：老师第一次填到哪个主体，库里才落哪一行；
主体若是真实学校，顺手回挂 ``dim_schools`` 外键。

链接口径（2026-12-04）：**先按学校回挂，再按名字推断类型**。
录题端把「学校 / 机构」分开选，选中学校时正文里带的就是校名；
此时哪怕名字里没有「中学 / 学校」这类关键词（例如简称「大庆实验」），
也必须认出它是 ``dim_schools`` 里的那一行并把 ``school_id`` 挂上——
否则 ``exams.exam_org_id`` 会指向一条没有学校归属的脏档。
"""

from __future__ import annotations

import sqlite3

ORG_TYPES = ("学校", "联考联盟", "地市级", "省级", "国家级", "区县级", "其他")

_SCHOOL_HINTS = ("中学", "小学", "学校", "附中", "高中", "初中", "职高", "中专")


def infer_org_type(name: str) -> str:
    text = str(name or "").strip()
    if not text:
        return "其他"
    if "教育部" in text or text.startswith("全国"):
        return "国家级"
    if any(hint in text for hint in ("联盟", "联合体", "协作体", "共同体")):
        return "联考联盟"
    if "省" in text and any(hint in text for hint in ("教育厅", "考试院", "教科院", "教研室")):
        return "省级"
    if any(hint in text for hint in ("市教育局", "市考试院", "市教科院", "市教研室")):
        return "地市级"
    if any(hint in text for hint in ("区教育局", "县教育局", "区教研室", "县教研室")):
        return "区县级"
    if any(hint in text for hint in _SCHOOL_HINTS):
        return "学校"
    if "市" in text:
        return "地市级"
    return "其他"


def match_school(conn: sqlite3.Connection, name: str,
                 school_ids: tuple[int, ...] = ()) -> int | None:
    """把主体名认成 ``dim_schools`` 的一行：先认「本次选中的学校」，再认全库同名。

    ``school_ids`` 是这一批明细学校的整数 ID（题目来源里已解析过的 dim 主键）：
    主体名与哪一条的 name / short_name 逐字相同，就认定是那一所——
    这是「选了学校」最硬的证据，比按名字推断类型可靠得多。
    """
    text = str(name or "").strip()
    if not text:
        return None
    for raw in school_ids:
        try:
            school_id = int(raw)
        except (TypeError, ValueError):
            continue
        row = conn.execute(
            "SELECT id, name, short_name FROM dim_schools WHERE id = ?", (school_id,)
        ).fetchone()
        if row is not None and text in (str(row[1]), str(row[2])):
            return int(row[0])
    row = conn.execute(
        "SELECT id FROM dim_schools WHERE name = ? OR short_name = ? ORDER BY id LIMIT 1",
        (text, text),
    ).fetchone()
    return None if row is None else int(row[0])


def ensure_exam_org_with_school(
    conn: sqlite3.Connection,
    name: str | None,
    org_type: str | None = None,
    school_ids: tuple[int, ...] = (),
) -> tuple[int | None, int | None]:
    """返回 (考试主体 ID, 回挂的学校 ID)。

    学校 ID 一并交回调用方：``exam_school_map`` 要按它补一行，
    这样「主体是学校」的卷子在主库里也能按学校检索到。
    """
    text = str(name or "").strip()[:120]
    if not text:
        return None, None
    school_id = match_school(conn, text, school_ids)
    row = conn.execute("SELECT id, school_id FROM dict_exam_orgs WHERE name = ?",
                       (text,)).fetchone()
    if row is not None:
        org_id = int(row[0])
        if school_id is None and row[1] is not None:
            school_id = int(row[1])
        elif school_id is not None and row[1] is None:
            # 老行没挂学校：这次认出来了就补上，字典是权威、题库跟着改。
            conn.execute("UPDATE dict_exam_orgs SET school_id = ? WHERE id = ?",
                         (school_id, org_id))
        return org_id, school_id
    if school_id is not None:
        kind = "学校"
    elif org_type in ORG_TYPES:
        kind = str(org_type)
    else:
        kind = infer_org_type(text)
    cursor = conn.execute(
        "INSERT INTO dict_exam_orgs (name, org_type, school_id) VALUES (?, ?, ?)",
        (text, kind, school_id),
    )
    return int(cursor.lastrowid), school_id


def ensure_exam_org(
    conn: sqlite3.Connection,
    name: str | None,
    org_type: str | None = None,
    school_ids: tuple[int, ...] = (),
) -> int | None:
    """老口径：只要主体 ID。写入链路请用 ``ensure_exam_org_with_school``。"""
    return ensure_exam_org_with_school(conn, name, org_type, school_ids)[0]


__all__ = ["ORG_TYPES", "ensure_exam_org", "ensure_exam_org_with_school",
           "infer_org_type", "match_school"]
