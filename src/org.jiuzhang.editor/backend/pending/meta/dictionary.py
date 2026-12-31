'工作区级元数据字典：学校。'
from __future__ import annotations
import logging
import re
import secrets
from typing import Any
from jzo_plugin_sdk import wire
from .. import db
from ...questions import store as questions
from ...ai.platform import center as ai_center
from ...ai.platform import client as ai_client
from ...ai.platform.client import OpenAICompatibleProvider
from . import school_catalog
logger = logging.getLogger("jzo.plugin.org.jiuzhang.editor")
def _audit(action: str, full_name: str, note: str = "") -> str:
    """记一条字典写入的运行日志：谁改了什么，回溯时不用猜（宿主会落进【运行日志】）。"""
    detail = "（" + note + "）" if note else ""
    line = "[字典] " + action + "：" + full_name + detail + "；操作者=本机老师（录题工作台）"
    logger.info(line)
    return line
class MetaDictError(Exception):
    """字典操作失败（输入不合规、编号不存在等）。"""
class SchoolShortNameConflict(MetaDictError):
    """简称已被另一所学校占用。消息按主公裁定的原话，一字不改。"""
    def __init__(self, short_name: str, existing_full_name: str) -> None:
        super().__init__(f"❌ 简称冲突，已被【{existing_full_name}】占用")
        self.short_name = short_name
        self.existing_full_name = existing_full_name
SCHOOL_ID_RE = re.compile(r"^sch_[A-Za-z0-9_-]{4,40}$")
SCHOOL_LIMIT = 30
def _clean(value: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]
def _school(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "full_name": str(row["full_name"]),
        "short_name": str(row["short_name"]),
    }
def list_schools(query: str = "", limit: int = SCHOOL_LIMIT) -> dict[str, Any]:
    '按全称 / 简称模糊查学校：工作区字典 + 引擎 dim_schools（出厂 347 行）一起搜。'
    text = _clean(query, 60)
    size = max(1, min(int(limit or SCHOOL_LIMIT), 100))
    con = db.connect()
    try:
        rows = con.execute(
            "SELECT id, full_name, short_name FROM schools"
            " ORDER BY updated_at DESC, full_name ASC"
        ).fetchall()
    finally:
        con.close()
    engine = school_catalog.snapshot()
    pool: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        ident = str(row["id"])
        seen.add(ident)
        pool.append({
            "id": ident,
            "full_name": str(row["full_name"]),
            "short_name": str(row["short_name"]),
            "source": "workspace",
        })
    for row in engine["schools"]:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        item = dict(row)
        item.pop("engine_id", None)
        pool.append(item)
    by_code = {row["id"]: row for row in engine["schools"]}
    for item in pool:
        if item.get("source") == "workspace":
            hit = by_code.get(item["id"])
            item["region_id"] = hit.get("region_id") if hit else None
            for key in ("initials", "pinyin", "short_initials", "short_pinyin"):
                item[key] = (hit or {}).get(key) or ""
        item["source"] = item.get("source") or "dim_schools"
    pool = school_catalog.enrich(pool)
    return {"schools": school_catalog.rank(pool, text, size), "query": text}
def get_schools(school_ids: list[str], *, strict: bool = True) -> list[dict[str, Any]]:
    '按 ID 批量取学校；顺序照入参。'
    wanted = [str(item).strip() for item in school_ids if str(item).strip()]
    if not wanted:
        return []
    for school_id in wanted:
        if not SCHOOL_ID_RE.match(school_id):
            raise MetaDictError(f"学校编号不合法：{school_id[:40]}")
    unique = list(dict.fromkeys(wanted))
    placeholders = ",".join("?" for _ in unique)
    con = db.connect()
    try:
        rows = con.execute(
            f"SELECT id, full_name, short_name FROM schools WHERE id IN ({placeholders})",
            unique,
        ).fetchall()
    finally:
        con.close()
    found = {str(row["id"]): _school(row) for row in rows}
    missing = [school_id for school_id in unique if school_id not in found]
    if missing:
        for row in school_catalog.by_codes(missing):
            if strict:
                record = ensure_school(row["id"], row["full_name"], row["short_name"])
                if record is not None:
                    found[row["id"]] = record
                    logger.info("[字典] 登记学校：%s（%s）", record["full_name"], record["id"])
            else:
                found[row["id"]] = {
                    "id": row["id"],
                    "full_name": row["full_name"],
                    "short_name": row["short_name"],
                }
    if strict:
        missing = [school_id for school_id in unique if school_id not in found]
        if missing:
            raise MetaDictError(f"学校字典里没有编号：{missing[0]}")
    snapshot = school_catalog.snapshot()
    engine_by_code = {row["id"]: row for row in snapshot["schools"]}
    out: list[dict[str, Any]] = []
    for school_id in wanted:
        if school_id not in found:
            continue
        item = dict(found[school_id])
        hit = engine_by_code.get(school_id)
        region_id = hit.get("region_id") if hit else None
        city, province, province_id = school_catalog.places(region_id, snapshot["regions"])
        item["region_id"] = region_id
        item["region"] = city
        item["province"] = province
        item["province_id"] = province_id
        item["has_short"] = school_catalog.has_short(item)
        out.append(item)
    return out
def _insert_school(con: Any, full_name: str, short_name: str,
                   school_id: str = "") -> dict[str, Any]:
    """插一行学校；``school_id`` 给了就用它（引擎学校字典的 sch_ 号要沿用）。"""
    now = questions.now_iso()
    fixed = str(school_id or "").strip()
    for _ in range(5):
        ident = fixed or ("sch_" + secrets.token_hex(8))
        if con.execute("SELECT 1 FROM schools WHERE id = ?", (ident,)).fetchone():
            if fixed:
                return {"id": ident, "full_name": full_name, "short_name": short_name}
            continue
        con.execute(
            "INSERT INTO schools (id, full_name, short_name, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (ident, full_name, short_name, now, now),
        )
        return {"id": ident, "full_name": full_name, "short_name": short_name}
    raise MetaDictError("签发学校编号失败，请重试")
def create_school(full_name: Any, short_name: Any = "", region: Any = "") -> dict[str, Any]:
    '新建学校 / 写回简称；同全称视为同一所，简称冲突按原话拦截。'
    full = _clean(full_name, 120)
    short = _clean(short_name, 60)
    if not full:
        raise MetaDictError("学校全称不能为空")
    if not short:
        short = full[:60]
    if len(full) < 2 or len(short) < 1:
        raise MetaDictError("学校名称太短，请写全")
    outcome: dict[str, Any]
    engine_job: tuple[dict[str, Any], str, str] | None = None
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute(
            "SELECT id, full_name, short_name FROM schools WHERE full_name = ?", (full,)
        ).fetchone()
        if existing is not None:
            current = _school(existing)
            if short == current["short_name"]:
                con.commit()
                return {"school": current, "created": False, "updated": False, "audit": []}
            if school_catalog.has_short(current):
                con.commit()
                raise MetaDictError(
                    "「" + current["full_name"] + "」已有简称「" + current["short_name"]
                    + "」，不能直接改写")
            engine_row = (school_catalog.by_codes([current["id"]]) or [None])[0]
            region_id = engine_row.get("region_id") if engine_row else None
            clash = school_catalog.conflict(region_id, short, current["id"])
            if clash is not None:
                raise SchoolShortNameConflict(short, str(clash["full_name"]))
            occupant = con.execute(
                "SELECT full_name FROM schools WHERE short_name = ? AND id <> ?",
                (short, current["id"]),
            ).fetchone()
            if occupant is not None:
                raise SchoolShortNameConflict(short, str(occupant["full_name"]))
            con.execute(
                "UPDATE schools SET short_name = ?, updated_at = ? WHERE id = ?",
                (short, questions.now_iso(), current["id"]),
            )
            con.commit()
            school = {"id": current["id"], "full_name": current["full_name"],
                      "short_name": short}
            engine_job = (dict(school), "",
                          "简称写回：「" + current["short_name"] + "」→「" + short + "」")
            outcome = {"school": school, "created": False, "updated": True}
        else:
            engine_row = school_catalog.find_by_name(full)
            ident = str((engine_row or {}).get("id") or "")
            current_short = str((engine_row or {}).get("short_name") or "")
            conflict = con.execute(
                "SELECT full_name FROM schools WHERE short_name = ? AND id <> ?",
                (short, ident),
            ).fetchone()
            if conflict is not None:
                raise SchoolShortNameConflict(short, str(conflict["full_name"]))
            if engine_row is not None and short != current_short:
                clash = school_catalog.conflict(engine_row.get("region_id"), short, ident)
                if clash is not None:
                    raise SchoolShortNameConflict(short, str(clash["full_name"]))
            area = _clean(region, 60)
            if not area:
                area, _region_id = school_catalog.derive_region(full)
            school = _insert_school(con, full, short, school_id=ident)
            con.commit()
            note = ("登记学校：简称「" + short + "」" if ident
                    else "新建学校：简称「" + short + "」")
            engine_job = (dict(school), area, note)
            outcome = {"school": school, "created": True, "updated": False}
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    audit: list[str] = []
    if engine_job is not None:
        record, area, note = engine_job
        school_catalog.upsert(record, area)
        audit.append(_audit("学校字典写入", record["full_name"], note))
        from . import autofill_store
        autofill_store.invalidate_dict_snapshot()
    outcome["audit"] = audit
    return outcome
def update_school(school_id: Any, full_name: Any, short_name: Any = "",
                  region: Any = "") -> dict[str, Any]:
    '按学校编号修改全称 / 简称 / 地区：ID 不变，题库按 school_id 的关联全部有效。'
    ident = _clean(school_id, 40)
    if not ident or not SCHOOL_ID_RE.match(ident):
        raise MetaDictError(f"学校编号不合法：{ident[:40]}")
    full = _clean(full_name, 120)
    short = _clean(short_name, 60)
    if not full:
        raise MetaDictError("学校全称不能为空")
    if not short:
        short = full[:60]
    if len(full) < 2 or len(short) < 1:
        raise MetaDictError("学校名称太短，请写全")
    area = _clean(region, 60)
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT id, full_name, short_name FROM schools WHERE id = ?", (ident,)
        ).fetchone()
        engine_row = (school_catalog.by_codes([ident]) or [None])[0]
        if row is None and engine_row is None:
            raise MetaDictError("学校字典里没有这所学校：" + ident)
        old_full = str(row["full_name"] if row is not None else engine_row["full_name"])
        old_short = str(row["short_name"] if row is not None else engine_row["short_name"])
        other_full = con.execute(
            "SELECT full_name FROM schools WHERE full_name = ? AND id <> ?", (full, ident)
        ).fetchone()
        same_engine = school_catalog.find_by_name(full)
        if other_full is not None:
            raise MetaDictError(
                "字典里已有同全称的学校「" + str(other_full["full_name"])
                + "」，不要重复建档。")
        if same_engine is not None and str(same_engine.get("id") or "") != ident:
            raise MetaDictError(
                "字典里已有同全称的学校「" + str(same_engine.get("full_name") or "")
                + "」，不要重复建档。")
        occupant = con.execute(
            "SELECT full_name FROM schools WHERE short_name = ? AND id <> ?", (short, ident)
        ).fetchone()
        if occupant is not None:
            raise SchoolShortNameConflict(short, str(occupant["full_name"]))
        region_id = engine_row.get("region_id") if engine_row else None
        if area:
            _area_name, matched = school_catalog.derive_region(area)
            if matched is not None:
                region_id = matched
        clash = school_catalog.conflict(region_id, short, ident)
        if clash is not None:
            raise SchoolShortNameConflict(short, str(clash["full_name"]))
        if row is not None:
            con.execute(
                "UPDATE schools SET full_name = ?, short_name = ?, updated_at = ? WHERE id = ?",
                (full, short, questions.now_iso(), ident),
            )
        else:
            _insert_school(con, full, short, school_id=ident)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    school = {"id": ident, "full_name": full, "short_name": short}
    school_catalog.upsert(school, area)
    changes: list[str] = []
    if full != old_full:
        changes.append("全称「" + old_full + "」→「" + full + "」")
    if short != old_short:
        changes.append("简称「" + old_short + "」→「" + short + "」")
    if area:
        changes.append("地区设为「" + area + "」")
    note = "；".join(changes) or "信息未变"
    audit = [_audit("学校修改", full, note)]
    from . import autofill_store
    autofill_store.invalidate_dict_snapshot()
    return {"school": school, "updated": bool(changes), "audit": audit}
def record_pick(code: Any) -> dict[str, Any]:
    '记一次「老师选中了这所学校」：只累加频次与时间，建档与学校行一个字节都不动。'
    ident = _clean(code, 40)
    if not SCHOOL_ID_RE.match(ident):
        logger.warning("学校频次回执的编号不合法：%s", ident[:40])
        return {"code": ident, "recorded": False, "pick_count": 0}
    try:
        con = db.connect()
        try:
            known = con.execute("SELECT 1 FROM schools WHERE id = ?", (ident,)).fetchone()
        finally:
            con.close()
        if known is None and not school_catalog.by_codes([ident]):
            logger.warning("学校频次回执指向字典里没有的学校：%s", ident)
            return {"code": ident, "recorded": False, "pick_count": 0}
        count = school_catalog.bump(ident)
    except Exception as exc:  # noqa: BLE001 - 频次失败只记日志，绝不升级成 500
        logger.warning("学校频次没记上（%s）：%s", ident, exc)
        return {"code": ident, "recorded": False, "pick_count": 0}
    return {"code": ident, "recorded": True, "pick_count": count}
def ensure_school(school_id: Any, full_name: Any, short_name: Any = "") -> dict[str, Any] | None:
    '把引擎学校字典里的那一所登记进工作区字典，ID 沿用引擎的 sch_ 号。'
    ident = _clean(school_id, 40)
    full = _clean(full_name, 120)
    short = _clean(short_name, 60) or full[:60]
    if not ident or not full:
        return None
    if not SCHOOL_ID_RE.match(ident):
        return None
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT id, full_name, short_name FROM schools WHERE id = ? OR full_name = ?"
            " LIMIT 1", (ident, full),
        ).fetchone()
        if row is not None:
            con.commit()
            return _school(row)
        _insert_school(con, full, short, school_id=ident)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"id": ident, "full_name": full, "short_name": short}
def find_or_create_by_name(name: Any) -> dict[str, Any]:
    '按全称或简称找一个学校，找不到就以这个名字建档。'
    text = _clean(name, 120)
    if not text:
        raise MetaDictError("学校名不能为空")
    con = db.connect()
    try:
        row = con.execute(
            "SELECT id, full_name, short_name FROM schools"
            " WHERE full_name = ? OR short_name = ? LIMIT 1",
            (text, text[:60]),
        ).fetchone()
    finally:
        con.close()
    if row is not None:
        return _school(row)
    return create_school(text, text[:60])["school"]
async def suggest_school_full_name(short_name: Any, region: Any = "") -> dict[str, Any]:
    """AI 补全学校全称；只输出建议，不落库——老师确认后才建档。"""
    short = _clean(short_name, 60)
    area = _clean(region, 60)
    if not short:
        raise MetaDictError("先填一个简称或别名，才能让 AI 补全")
    system_prompt = (
        "你是中国中学名称补全助手。老师会给一个学校简称或别名，"
        "请给出最可能的规范全称。只输出一行 JSON，格式："
        '{"full_name": "学校规范全称", "confidence": 0.0}。'
        "无法判断时 full_name 留空字符串，绝不编造。"
    )
    user_message = f"简称：{short}\n地区：{area or '未填写'}"
    binding = ai_center.resolve_task("meta")
    fallback_note = "" if binding.is_configured else "旧注册表回退（未配置【元数据】座位）"
    try:
        if binding.is_configured:
            client = OpenAICompatibleProvider(
                api_key=binding.api_key, base_url=binding.base_url,
                default_model=binding.model, timeout=60, label=binding.name)
            result = await client.chat_completion(
                system_prompt=system_prompt, user_message=user_message,
                temperature=0.2, max_tokens=200, task="meta",
                reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""),
            )
        else:
            result = await ai_client.chat_completion(
                system_prompt, user_message, temperature=0.2, max_tokens=200,
                task="meta", note=fallback_note,
            )
    except Exception as exc:  # noqa: BLE001 - 模型/网络故障要变成可读提示
        raise MetaDictError(f"AI 补全失败：{exc}") from exc
    content = str(result.get("content") or "").strip()
    full, confidence = _parse_suggestion(content)
    if not full:
        raise MetaDictError("AI 没有给出可用的全称，请手工填写后确认")
    return {
        "short_name": short,
        "full_name": full,
        "confidence": confidence,
        "mock": bool(result.get("mock")),
        "note": fallback_note,
        "model": str(result.get("model") or ""),
        "usage": result.get("usage") or {},
    }
def _parse_suggestion(content: str) -> tuple[str, float]:
    """模型回包可能是纯 JSON，也可能夹着 ``` 围栏；能认出就认，认不出就取首行。"""
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z]*\s*|\s*```$", "", text).strip()
    try:
        data = wire.loads(text)
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict):
        full = _clean(data.get("full_name"), 120)
        try:
            confidence = float(data.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        return full, max(0.0, min(confidence, 1.0))
    line = next((row.strip() for row in text.splitlines() if row.strip()), "")
    return _clean(line, 120), 0.0
def decorate_meta(meta: Any) -> dict[str, Any]:
    """给批次元数据补上学校明细：存储只留 ID，展示时才把名字查出来。"""
    data = dict(meta) if isinstance(meta, dict) else {}
    ids = [str(item) for item in (data.get("school_ids") or []) if str(item)]
    details = get_schools(ids, strict=False)
    data["school_details"] = details
    data["schools"] = [item["short_name"] for item in details]
    from .autofill import display_name_of
    name = display_name_of(str(data.get("display_name") or data.get("source_name") or "").strip())
    if name:
        data["display_name"] = name
    return data
