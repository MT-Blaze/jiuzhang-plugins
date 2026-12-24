"""中转站的批次与条目读写：``batches`` / ``pending_questions`` 两张表的账。

批次卡片上的未审数一律按池子里真实的行数算——存的 ``pending_count`` 只是缓存，
不是事实来源；``seq`` 是「录入次序」的正身：同一批题一次写进去、时间戳全一样，
光看时间分不出先后。

公共元数据的读法（``read_meta``）与「已入库题号」（``read_approved``）也在这里，
因为它们就是 ``batches`` 上的两个 JSON 列。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from jzo_plugin_sdk import wire
from ...questions import store as questions
from ..db import (
    BATCH_ID_RE,
    PENDING_ID_RE,
    SOURCE_SHA256_RE,
    PendingError,
    PendingNotFound,
    connect,
)

def read_meta(row: sqlite3.Row) -> dict[str, Any]:
    """批次上的公共元数据；读不出来就当空对象，不猜。"""
    try:
        data = wire.loads(row["meta_json"] or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_route(row: sqlite3.Row) -> dict[str, Any]:
    """解析路由体检；老批次或坏 JSON 一律当空对象，不猜。"""
    try:
        data = wire.loads(row["route_json"] or "{}")
    except (TypeError, ValueError, KeyError, IndexError):
        return {}
    return data if isinstance(data, dict) else {}


def read_batch_route(batch_id: str) -> dict[str, Any]:
    """只读一个批次的解析路由（失败显性化写侧保全旧账用）；批次不在就当空对象。"""
    if not BATCH_ID_RE.match(str(batch_id or "")):
        return {}
    con = connect()
    try:
        row = batch_row(con, batch_id)
        return read_route(row) if row is not None else {}
    finally:
        con.close()


def read_approved(row: sqlite3.Row) -> list[dict[str, Any]]:
    """这一批已经进主库的题号（公共元数据后改时还要补写它们）。"""
    try:
        data = wire.loads(row["approved_json"] or "[]")
    except (TypeError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def remember_approved(con: sqlite3.Connection, batch_id: str, question_id: str) -> None:
    """记一笔「这一批的哪道题进了主库」。

    记下来是为了公共元数据后改时能补写：题已经不在池子里了，
    但它仍属于这一批，标准名与明细学校照样得落到它的 ``sources`` 上。
    """
    if not batch_id or not question_id:
        return
    row = batch_row(con, batch_id)
    if row is None:
        return
    items = read_approved(row)
    if any(str(item.get("question_id") or "") == question_id for item in items):
        return
    items.append({"question_id": question_id, "approved_at": questions.now_iso()})
    con.execute(
        "UPDATE batches SET approved_json = ? WHERE batch_id = ?",
        (wire.dumps(items[-200:], ensure_ascii=False, separators=(",", ":")), batch_id),
    )


def _route_for_client(route: dict[str, Any]) -> dict[str, Any]:
    """发给界面的 route：整卷原文留库不留包。

    一份卷的 MinerU Markdown 动辄几十万字，只给「按题号回填」用；卡片与题目接口
    是界面轮询的热路径，整份塞进响应只会拖慢每一次刷新。原文本身仍留在
    ``route_json``（见 ingest.recognize.whole_text），这里只做减负。
    """
    from ...ingest.recognize.whole_text import STASH_KEY

    return {key: value for key, value in route.items() if key != STASH_KEY}


# 「已排队」提示只给最近这段时间内、还没开工过的批次：超过一天仍没有 route，
# 多半是宿主重启把内存队列丢了，不再冒充排队（老批次本身仍可正常删）。
QUEUE_HINT_HOURS = 24


def _queued_hint(route: dict[str, Any], source_name: Any,
                 live: int, total: int, created_at: Any) -> bool:
    """建批后、解析还没开工的卡片：给前端一个「已排队」标记。

    route 一旦落了 ``started_at`` / ``phase`` 就不再是排队；手工草稿没有源文件名，
    也不冒充。Word 批次的占位题、PDF 的空批次都算排队中。
    """
    if route or not str(source_name or "").strip():
        return False
    if int(total or 0) and not int(live or 0):
        return False
    try:
        then = datetime.fromisoformat(str(created_at))
        now = datetime.fromisoformat(questions.now_iso())
        if (then.tzinfo is None) != (now.tzinfo is None):
            then = then.replace(tzinfo=None)
            now = now.replace(tzinfo=None)
        return (now - then).total_seconds() <= QUEUE_HINT_HOURS * 3600
    except (TypeError, ValueError):
        return False


def batch_card(row: sqlite3.Row, live: int,
               con: sqlite3.Connection | None = None) -> dict[str, Any]:
    """批次卡片：时间、编号、未审数 / 总题数，外加原文件名与公共元数据。"""
    from ..meta import autofill_store
    from ..meta import dictionary

    batch_id = str(row["batch_id"])
    route = read_route(row)
    return {
        "batch_id": batch_id,
        "label": str(row["label"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        # 开始解析的时刻：解析开工第一次落盘路由时钉进 ``route_json.started_at``
        # （见 ``bank_batches.set_batch_route``），与建批次时刻可能差几秒到几分钟。
        # 老批次与不经解析通道立起来的批次没有这一格，给空串——底座不替它编一个。
        "parse_started_at": str(route.get("started_at") or ""),
        "source_backup": str(row["source_backup"] or ""),
        "source_name": str(row["source_name"] or ""),
        # 库里只有字典主键（region_id / exam_type_id …）：读回时先按字典反查名字，
        # 与 set_meta 的回执同一口径（hydrate_names 有 60s 快照缓存与 100ms 预算）。
        # 少了这一步，前端拿到的 meta 没有名字、只有 ID，首帧就会把输入框写成空、
        # 再把这版空值回传上来，整批字段被误封成 manual，预填从此再也覆盖不进来。
        "meta": dictionary.decorate_meta(
            autofill_store.hydrate_names(read_meta(row), con=con)),
        "approved_count": len(read_approved(row)),
        "total": int(row["total"] or 0),
        "pending_count": live,
        "done": live == 0,
        # 原卷批次：PDF 只落页面图、不落占位题。
        # 卡片据此仍可点开（老师进去自己框选切题），排序也仍排在有未审的批次一起。
        "page_only": live == 0 and int(row["total"] or 0) == 0 and bool(_page_images(row)),
        # 纯图片卷：批次级永久标记（v10 起落库），左栏据此铺整卷页图而非逐题原图。
        "scan_batch": bool(row["scan_batch"]) if "scan_batch" in row.keys() else False,
        # 解析路由体检（v11）：通道、文本层、乱码提示；只做展示，不自动调 AI。
        "route": _route_for_client(route),
        # 已建批、解析还没开工：前端卡片挂「已排队」，不让老师误以为卡死。
        "queued": _queued_hint(route, row["source_name"], live,
                               int(row["total"] or 0), row["created_at"]),
        "page_count": len(_page_images(row)),
        # 试卷级内容查重结论（route_json.exam_duplicate）：同卷不同格式也认得出。
        "exam_duplicate": (route.get("exam_duplicate")
                           if isinstance(route.get("exam_duplicate"), dict) else None),
    }


def batch_list() -> dict[str, Any]:
    """所有批次（卡片视图）。

    排序口径：**有未审的批次在前**（新到旧），**已审完的批次沉在最后**（新到旧）。
    未审数一律按池子里真实的行数算——存的计数只是缓存，不是事实来源。

    **一张卡片的所有读数出自同一快照**：``batches`` 行与待审行数在同一条读事务里取完。
    """
    con = connect()
    try:
        con.execute("BEGIN")
        try:
            rows = con.execute("SELECT * FROM batches").fetchall()
            live = {str(row["batch_id"]): int(row["n"]) for row in con.execute(
                "SELECT batch_id, COUNT(*) AS n FROM pending_questions GROUP BY batch_id"
            )}
            cards = [batch_card(row, live.get(str(row["batch_id"]), 0), con=con)
                     for row in rows]
        finally:
            con.rollback()
    finally:
        con.close()
    cards.sort(key=lambda card: (card["pending_count"] == 0 and not card["page_only"],
                                 _sort_key(card["created_at"], card["batch_id"])))
    return {"batches": cards}


def _sort_key(created_at: str, batch_id: str) -> tuple[str, str]:
    """倒序用的排序键：先看时间，时间相同再看批次号（号大的新）。"""
    return (str(created_at or ""), str(batch_id or ""))


def batch_row(con: sqlite3.Connection, batch_id: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()


def _source_name_key(name: Any) -> str:
    """文件名归一：去扩展名、空白与常见的微信转发后缀（(1)/副本/小一/小二…）。"""
    text = str(name or "").strip().lower()
    text = re.sub(r"\.[a-z0-9]{1,8}$", "", text)
    text = re.sub(r"[\(\[（【]\s*(?:\d{1,3}|副本|copy|扫描版?|文字版?)\s*[\)\]）】]", "", text)
    text = re.sub(r"(?:[-_ ]?(?:副本|copy|扫描版?|文字版?|小[一二三四五六七八九十\d]))+$", "", text)
    text = re.sub(r"[\s_\-（）()【】\[\]]+", "", text)
    return text


def find_source_batch(source_sha256: Any) -> dict[str, Any] | None:
    """按原文件 sha256 找导入过的批次（文件级查重，v14）。

    同一份文件字节（文件名怎么改都不影响 sha256）命中所有历史批次：优先报仍有
    未审题的那一批，没有就报最早录过的已完成批次。已录完的批次同样拦下，老师
    确需重录走【仍要导入】（force_import）。
    """
    text = str(source_sha256 or "").strip().lower()
    if not SOURCE_SHA256_RE.match(text):
        return None
    con = connect()
    try:
        rows = con.execute(
            "SELECT b.batch_id, b.source_name, b.created_at, b.approved_json,"
            " (SELECT COUNT(*) FROM pending_questions q WHERE q.batch_id = b.batch_id) AS live"
            " FROM batches b WHERE b.source_sha256 = ?"
            " ORDER BY b.created_at ASC, b.batch_id ASC",
            (text,),
        ).fetchall()
    finally:
        con.close()
    if not rows:
        return None
    chosen = next((row for row in rows if int(row["live"] or 0) > 0), rows[0])
    live = int(chosen["live"] or 0)
    try:
        approved = wire.loads(chosen["approved_json"] or "[]")
    except (TypeError, ValueError):
        approved = []
    return {
        "batch_id": str(chosen["batch_id"]),
        "source_name": str(chosen["source_name"] or ""),
        "created_at": str(chosen["created_at"] or ""),
        "pending_count": live,
        "approved_count": len(approved) if isinstance(approved, list) else 0,
        "done": live == 0,
    }


def find_source_name_matches(source_name: Any) -> list[dict[str, Any]]:
    """归一文件名相同的其它批次（不同字节）。只作提示，不拦导入。"""
    key = _source_name_key(source_name)
    if len(key) < 4:
        return []
    con = connect()
    try:
        rows = con.execute(
            "SELECT b.batch_id, b.source_name, b.created_at,"
            " (SELECT COUNT(*) FROM pending_questions q WHERE q.batch_id = b.batch_id) AS live"
            " FROM batches b ORDER BY b.created_at ASC, b.batch_id ASC"
        ).fetchall()
    finally:
        con.close()
    matches: list[dict[str, Any]] = []
    for row in rows:
        if _source_name_key(row["source_name"]) != key:
            continue
        live = int(row["live"] or 0)
        matches.append({
            "batch_id": str(row["batch_id"]),
            "source_name": str(row["source_name"] or ""),
            "pending_count": live,
            "done": live == 0,
        })
    return matches


def refresh_batch(con: sqlite3.Connection, batch_id: str) -> None:
    """把批次的未审数刷成池子里的真实行数（总题数另有其账，见 save_draft）。"""
    live = int(con.execute(
        "SELECT COUNT(*) FROM pending_questions WHERE batch_id = ?", (batch_id,)
    ).fetchone()[0])
    row = batch_row(con, batch_id)
    if row is None:
        return
    con.execute(
        "UPDATE batches SET pending_count = ?, updated_at = ? WHERE batch_id = ?",
        (live, questions.now_iso(), batch_id),
    )


def next_seq(con: sqlite3.Connection, batch_id: str) -> int:
    """这一批的下一个次序号。

    次序号是「录入次序」的正身：同一批题是一次写进去的，时间戳全一样，
    光看时间分不出先后，只能靠这个号。
    """
    row = con.execute(
        "SELECT COALESCE(MAX(seq), 0) AS top FROM pending_questions WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()
    return int(row["top"] or 0) + 1


def resequence_by_question_no(batch_id: str) -> list[dict[str, Any]]:
    """按原卷题号重排这一批的 ``seq``（补建新行后调用）。

    只改 ``seq``（以及批次 updated_at），id / created_at / 题目内容一个字不动；
    没有数字题号的行保留原相对次序排在后面。返回变更前的旧序对照。
    """
    text = str(batch_id or "").strip()
    if not BATCH_ID_RE.match(text):
        return []
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT id, seq, doc_json FROM pending_questions WHERE batch_id = ?"
            " ORDER BY seq ASC, id ASC", (text,)).fetchall()
        ordered: list[tuple[int, int, int, str]] = []
        for row in rows:
            try:
                document = wire.loads(row["doc_json"] or "{}")
            except (TypeError, ValueError):
                document = {}
            source = document.get("source") if isinstance(document, dict) else {}
            raw = str((source or {}).get("question_no") or "").strip()
            match = re.search(r"\d{1,3}", raw)
            number = int(match.group()) if match else 0
            ordered.append((0 if number > 0 else 1, number,
                            int(row["seq"] or 0), str(row["id"])))
        ordered.sort()
        changes: list[dict[str, Any]] = []
        for new_seq, (_has, _number, old_seq, pending_id) in enumerate(ordered, start=1):
            if new_seq == old_seq:
                continue
            con.execute(
                "UPDATE pending_questions SET seq = ? WHERE id = ? AND batch_id = ?",
                (new_seq, pending_id, text))
            changes.append({"id": pending_id, "old_seq": old_seq,
                            "new_seq": new_seq})
        if changes:
            con.execute("UPDATE batches SET updated_at = ? WHERE batch_id = ?",
                        (questions.now_iso(), text))
        con.commit()
        return changes
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def list_batch_questions(batch_id: str) -> dict[str, Any]:
    """按批次拉取待审题目（原卷题号升序；没有题号的按录入先后稳排在后）。"""
    if not BATCH_ID_RE.match(str(batch_id or "")):
        raise PendingNotFound("批次编号不合法")
    con = connect()
    try:
        batch = batch_row(con, batch_id)
        if batch is None:
            raise PendingNotFound("中转站里没有这个批次")
        rows = con.execute(
            "SELECT id, batch_id, doc_json, assets_json, origin, created_at, updated_at, page_no"
            " FROM pending_questions WHERE batch_id = ? ORDER BY seq ASC, id ASC",
            (batch_id,),
        ).fetchall()
    finally:
        con.close()
    items = [row_to_item(row) for row in rows]
    # seq 是本地切题/落池的先后：缺题后补进来的那道会被追加到末尾（如 Q1 排到 Q20 后）。
    # 展示与下游一律以原卷题号为准；没有数字题号的保持上面的录入次序稳排在后面。
    items.sort(key=_question_order_key)
    pages = _page_images(batch)
    _backfill_region_links(pages, items)
    return {
        "batch_id": batch_id,
        "items": items,
        "page_images": pages,
        "pending_count": len(rows),
        "total": int(batch["total"] or 0),
        "scan_batch": bool(batch["scan_batch"]) if "scan_batch" in batch.keys() else False,
        "route": _route_for_client(read_route(batch)),
    }


# 页框标签/正文开头的题号：``6. 已知函数…`` / ``10．下列说法…``。
_REGION_NO_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、]")
_DIGITS_RE = re.compile(r"\d{1,3}")


def _region_question_no(region: dict[str, Any]) -> str:
    """页框自带的题号；标签与正文都按原卷开头取，认不出就留空。"""
    for key in ("label", "text"):
        match = _REGION_NO_RE.match(str(region.get(key) or "").strip())
        if match:
            return str(int(match.group(1)))
    return ""


def _item_question_no(item: dict[str, Any]) -> str:
    """待审题自己的题号（source.question_no）；只认第一段数字。"""
    question = item.get("question")
    source = question.get("source") if isinstance(question, dict) else None
    raw = str(source.get("question_no") or "") if isinstance(source, dict) else ""
    match = _DIGITS_RE.search(raw)
    return str(int(match.group(0))) if match else ""


def _question_order_key(item: dict[str, Any]) -> tuple[int, int]:
    """原卷题号数字升序在前；无数字题号的排后（稳定排序保留录入次序）。"""
    number = _item_question_no(item)
    return (0, int(number)) if number else (1, 0)


def _backfill_region_links(pages: list[dict[str, Any]], items: list[dict[str, Any]]) -> None:
    """老批次补链：自动切图早期没把 pending_id 写回页图，框只显示「仅坐标」。

    页框标签与原卷题号同源，按「同一批里题号唯一」补回；同号多题时再按页号
    收窄，仍不唯一就宁可不补——绝不猜一个可能切错题的框。跨页题的两块同号
    落不同页，各自能对回同一道题。
    """
    by_no: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        pending_id = str(item.get("id") or "")
        number = _item_question_no(item)
        if pending_id and number:
            by_no.setdefault(number, []).append(item)
    used: set[tuple[int, str]] = set()   # 同一页同一个框只补一次
    for page in pages:
        try:
            page_no = int(page.get("page") or 0)
        except (TypeError, ValueError):
            continue
        for region in page.get("regions") or []:
            if not isinstance(region, dict) or region.get("pending_id"):
                continue
            number = _region_question_no(region)
            candidates = by_no.get(number) or []
            if len(candidates) > 1:
                same_page = [item for item in candidates
                             if int(item.get("page_no") or 1) == page_no]
                if len(same_page) == 1:
                    candidates = same_page
            if len(candidates) != 1:
                continue
            pending_id = str(candidates[0].get("id") or "")
            mark = (page_no, pending_id)
            if not pending_id or mark in used:
                continue
            region["pending_id"] = pending_id
            used.add(mark)


def _page_images(row: sqlite3.Row) -> list[dict[str, Any]]:
    """批次上的原卷页面图清单；读不出来就当没有，不猜。"""
    try:
        entries = wire.loads(row["page_assets_json"] or "[]")
    except (TypeError, ValueError, IndexError):
        return []
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    document = wire.loads(row["doc_json"])
    # 展示口径的最后一道兜底（2026-12-14）：旧批次里答案/解析可能是没有定界符的
    # 裸 LaTeX（``\frac{1}{2}``），读出来时按同一口径补 ``$...$``，不写库。
    # 新数据落库前已经过 ``apply_document``，这里再跑一次逐字不变。
    from ...ingest.intake import math_wrap

    math_wrap.apply_math_fields(document)
    document["id"] = row["id"]
    if isinstance(document.get("images"), list):
        from jzo_plugin_sdk.content.tikz_render import resolve_images

        document["images"] = resolve_images(document["images"])
    assets = wire.loads(row["assets_json"]) if row["assets_json"] else []
    return {
        "id": row["id"],
        "batch_id": row["batch_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "origin": row["origin"],
        "page_no": int(row["page_no"] or 1) if "page_no" in row.keys() else 1,
        "question": document,
        "assets": assets,
    }
def get_pending(pending_id: str) -> dict[str, Any]:
    """取池子里的一条；不在就是 404。"""
    if not PENDING_ID_RE.match(str(pending_id or "")):
        raise PendingNotFound("中转站编号不合法")
    con = connect()
    try:
        row = con.execute(
            "SELECT id, batch_id, doc_json, assets_json, origin, created_at, updated_at, page_no"
            " FROM pending_questions WHERE id = ?",
            (pending_id,),
        ).fetchone()
    finally:
        con.close()
    if row is None:
        raise PendingNotFound("中转站里没有这一条")
    return row_to_item(row)

def item_parts(item: Any) -> tuple[dict[str, Any], Any, str]:
    """把一条待暂存内容拆成「题目文档 + 配图清单 + 要更新的中转站号」。

    两种形状都收：``{"question": {...}, "assets": [...]}``（信封）与裸题目文档。
    信封里还可以带 ``pending_id``：带了就表示**就地更新**池子里那一条，而不是
    再塞一条新的进去——老师改完点【存为待审】，池子里不该多出一道重影。
    """
    if not isinstance(item, dict):
        raise PendingError("每一条待暂存内容都必须是对象")
    pending_id = str(item.get("pending_id") or "").strip()
    if pending_id and not PENDING_ID_RE.match(pending_id):
        raise PendingError("中转站编号不合法")
    if isinstance(item.get("question"), dict):
        return item["question"], item.get("assets"), pending_id
    return item, None, pending_id
