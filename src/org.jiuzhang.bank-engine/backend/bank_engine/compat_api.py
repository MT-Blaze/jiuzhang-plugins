"""兼容能力的宿主出口：底座经 ``backend_client.call("bank.provider", …)`` 逐条调用。

这里只做参数转发与少量 v2 落点补足（学校登记、建库自举），业务口径都在
``compat_store`` / ``compat_query`` / ``compat_outline`` / ``compat_stats``。
"""

from __future__ import annotations

from typing import Any, Iterable

from . import (
    builder,
    compat_dedupe,
    compat_outline,
    compat_query,
    compat_stats,
    compat_store,
    pinyin_store,
    regions,
)

MAX_PAGE_SIZE = compat_query.MAX_PAGE_SIZE
LOCAL_TZ = compat_stats.LOCAL_TZ

__all__ = [
    "LOCAL_TZ",
    "MAX_PAGE_SIZE",
    "create_question",
    "delete_question",
    "ensure_bank",
    "export_documents",
    "get_many",
    "get_question",
    "bank_rows_for_candidates",
    "bank_rows_snapshot",
    "daily_counts",
    "dashboard_stats",
    "duplicate_groups",
    "import_questions",
    "list_questions",
    "merge_questions",
    "metadata",
    "question_sources",
    "random_question",
    "review_summary",
    "set_metadata",
    "stats",
    "textbook_id_for",
    "textbooks",
    "topics",
    "topic_notes",
    "update_question",
    "upsert_school",
]


def ensure_bank() -> dict[str, Any]:
    report = builder.build_engine()
    return {"path": str(report.db_path), "created": report.created}


def textbooks() -> list[dict[str, Any]]:
    return compat_outline.textbooks()


def textbook_id_for(legacy_id: str) -> int | None:
    return compat_outline.textbook_id_for(legacy_id)


def topics(*, parent_id: str = "", search: str = "",
           textbook_id: str = "") -> list[dict[str, Any]]:
    return compat_outline.topics(
        parent_id=parent_id, search=search, textbook_id=textbook_id
    )


def topic_notes(topic_id: str) -> dict[str, Any]:
    return compat_outline.topic_notes(topic_id)


def list_questions(**filters: Any) -> tuple[list[dict[str, Any]], int]:
    return compat_query.list_questions(**filters)


def random_question(**filters: Any) -> dict[str, Any] | None:
    return compat_query.random_question(**filters)


def export_documents() -> list[dict[str, Any]]:
    return compat_query.export_documents()


def import_questions(documents: Iterable[Any], *, mode: str = "upsert") -> dict[str, Any]:
    return compat_query.import_questions(documents, mode=mode)


def stats() -> dict[str, Any]:
    return compat_stats.stats()


def metadata() -> dict[str, Any]:
    return compat_stats.metadata()


def set_metadata(values: dict[str, Any]) -> None:
    compat_stats.set_metadata(values)


def dashboard_stats() -> dict[str, Any]:
    return compat_stats.dashboard_stats()


def daily_counts(days: int = 365) -> list[dict[str, Any]]:
    return compat_stats.daily_counts(days)


def review_summary() -> dict[str, Any]:
    return compat_stats.review_summary()


def bank_rows_snapshot() -> list[dict[str, Any]]:
    return compat_stats.bank_rows_snapshot()


def bank_rows_for_candidates() -> list[dict[str, Any]]:
    return compat_stats.bank_rows_for_candidates()


def duplicate_groups() -> dict[str, Any]:
    return compat_dedupe.duplicate_groups()


def merge_questions(primary_id: Any, copy_ids: Any) -> dict[str, Any]:
    return compat_dedupe.merge_questions(primary_id, copy_ids)


def create_question(document: Any, *, sources: Any = None) -> dict[str, Any]:
    return compat_store.create_question(document, sources=sources)


def update_question(question_id: str, patch: Any, *, sources: Any = None) -> dict[str, Any]:
    return compat_store.update_question(question_id, patch, sources=sources)


def delete_question(question_id: str) -> dict[str, Any]:
    return compat_store.delete_question(question_id)


def get_question(question_id: str) -> dict[str, Any]:
    return compat_store.get_question(question_id)


def get_many(ids: Iterable[str]) -> list[dict[str, Any]]:
    return compat_store.get_many(ids)


def question_sources(question_id: str) -> dict[str, Any]:
    return compat_store.question_sources(question_id)


def upsert_school(school: dict[str, Any], region: str = "") -> dict[str, Any]:
    """把工作区字典里的学校登记进 ``dim_schools``：``code`` 沿用字典 ID，名字可改。

    v18 修正：``region`` 文本能匹配到区划时同时回写 ``region_id``（原名只写文本，
    新学校在区划树上会落「未归属区划」桶）；匹配不到就只留文本，绝不瞎猜。
    """
    school_id = str(school.get("id") or "").strip()
    full_name = str(school.get("full_name") or "").strip()
    short_name = str(school.get("short_name") or "").strip() or full_name[:60]
    if not school_id or not full_name:
        raise ValueError("学校记录缺少 id 或全称")
    region_text = str(region or school.get("region") or "").strip()[:64] or None
    region_id = regions.match_region_id(region_text) if region_text else None
    # v23：拼音在建校这一刻算一次落库，读侧（预填字典 / meta）只取列不现算。
    # 口径与列宽同写库一致：全称截 120、简称截 60，拼音算的就是真正存进去的那两个串。
    spellings = pinyin_store.school_values(full_name[:120], short_name[:60])
    with compat_store._session() as conn:
        row = conn.execute(
            "SELECT id FROM dim_schools WHERE code = ?", (school_id,)
        ).fetchone()
        if row is None:
            clash = conn.execute(
                "SELECT id FROM dim_schools WHERE name = ?", (full_name[:120],)
            ).fetchone()
            if clash is None:
                conn.execute(
                    "INSERT INTO dim_schools "
                    "(name, short_name, code, region, region_id, "
                    "initials, pinyin, short_initials, short_pinyin) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        full_name[:120],
                        short_name[:60],
                        school_id,
                        region_text,
                        region_id,
                        *spellings,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE dim_schools SET short_name = ?, code = ?, "
                    "region = COALESCE(?, region), region_id = COALESCE(?, region_id), "
                    "initials = ?, pinyin = ?, short_initials = ?, short_pinyin = ? "
                    "WHERE id = ?",
                    (short_name[:60], school_id, region_text, region_id,
                     *spellings, int(clash[0])),
                )
        else:
            conn.execute(
                "UPDATE dim_schools SET name = ?, short_name = ?, "
                "region = COALESCE(?, region), region_id = COALESCE(?, region_id), "
                "initials = ?, pinyin = ?, short_initials = ?, short_pinyin = ? "
                "WHERE id = ?",
                (full_name[:120], short_name[:60], region_text, region_id,
                 *spellings, int(row[0])),
            )
        conn.commit()
    return {"id": school_id, "region_id": region_id}

