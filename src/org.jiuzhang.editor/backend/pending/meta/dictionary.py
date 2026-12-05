"""工作区级元数据字典：学校。

字典住 ``<工作区>/pending.db``，与中转站同一份文件、同一套边界（AGENTS §2）：
插件拿不到数据库，只能经 Host API 读写；题目文档里只落 ``school_id``，
学校名永远留在字典表里，改一次名不必回写每一道题。

``schools``：``sch_xxx`` / 全称 / 简称。简称唯一，冲突时按主公裁定的原话拦截。
``scene_types`` 与 ``exam_types`` 两张旧字典表的表结构原样保留（禁止删表），
本版不再提供候选，也不再写入。

查 AI 补全学校全称时只把简称与地区发出去，密钥始终留在底座进程里。
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from jzo_plugin_sdk import wire
from .. import db
from ...questions import store as questions
from ...ai.platform import center as ai_center
from ...ai.platform import client as ai_client
from ...ai.platform.client import OpenAICompatibleProvider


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


def _like(term: str) -> str:
    """把用户输入包成 LIKE 模式：``\\``、``%``、``_`` 先转义。

    老师手打的通配符不该悄悄变成「什么都匹配」——声明了 ESCAPE 就得照规矩转义。
    """
    escaped = str(term).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _school(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "full_name": str(row["full_name"]),
        "short_name": str(row["short_name"]),
    }


# ---------------------------------------------------------------- 学校


def list_schools(query: str = "", limit: int = SCHOOL_LIMIT) -> dict[str, Any]:
    """按全称/简称模糊查学校；最近改过的排前面。"""
    text = _clean(query, 60)
    size = max(1, min(int(limit or SCHOOL_LIMIT), 100))
    con = db.connect()
    try:
        if text:
            pattern = _like(text)
            rows = con.execute(
                "SELECT id, full_name, short_name FROM schools"
                " WHERE full_name LIKE ? ESCAPE '\\' OR short_name LIKE ? ESCAPE '\\'"
                " ORDER BY updated_at DESC, full_name ASC LIMIT ?",
                (pattern, pattern, size),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT id, full_name, short_name FROM schools"
                " ORDER BY updated_at DESC, full_name ASC LIMIT ?",
                (size,),
            ).fetchall()
    finally:
        con.close()
    return {"schools": [_school(row) for row in rows], "query": text}


def get_schools(school_ids: list[str], *, strict: bool = True) -> list[dict[str, Any]]:
    """按 ID 批量取学校；顺序照入参。``strict`` 时未知 ID 直接报错。"""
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
    if strict:
        missing = [school_id for school_id in unique if school_id not in found]
        if missing:
            raise MetaDictError(f"学校字典里没有编号：{missing[0]}")
    return [found[school_id] for school_id in wanted if school_id in found]


def _insert_school(con: Any, full_name: str, short_name: str,
                   school_id: str = "") -> dict[str, Any]:
    """插一行学校；``school_id`` 给了就用它（引擎学校字典的 sch_ 号要沿用）。"""
    now = questions.now_iso()
    fixed = str(school_id or "").strip()
    for _ in range(5):
        ident = fixed or ("sch_" + secrets.token_hex(8))
        if con.execute("SELECT 1 FROM schools WHERE id = ?", (ident,)).fetchone():
            if fixed:
                # 这个号已经登记过（引擎字典里先有的）：直接用，不重复插入。
                return {"id": ident, "full_name": full_name, "short_name": short_name}
            continue
        con.execute(
            "INSERT INTO schools (id, full_name, short_name, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (ident, full_name, short_name, now, now),
        )
        return {"id": ident, "full_name": full_name, "short_name": short_name}
    raise MetaDictError("签发学校编号失败，请重试")


def create_school(full_name: Any, short_name: Any = "") -> dict[str, Any]:
    """新建学校；同全称视为幂等命中，简称冲突按原话拦截。

    全称必填：老师只写了一个简称时，先走 AI 补全、确认后再落到这里。
    """
    full = _clean(full_name, 120)
    short = _clean(short_name, 60)
    if not full:
        raise MetaDictError("学校全称不能为空")
    if not short:
        short = full[:60]
    if len(full) < 2 or len(short) < 1:
        raise MetaDictError("学校名称太短，请写全")
    con = db.connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute(
            "SELECT id, full_name, short_name FROM schools WHERE full_name = ?", (full,)
        ).fetchone()
        if existing is not None:
            con.commit()
            return {"school": _school(existing), "created": False}
        conflict = con.execute(
            "SELECT full_name FROM schools WHERE short_name = ?", (short,)
        ).fetchone()
        if conflict is not None:
            raise SchoolShortNameConflict(short, str(conflict["full_name"]))
        school = _insert_school(con, full, short)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return {"school": school, "created": True}


def ensure_school(school_id: Any, full_name: Any, short_name: Any = "") -> dict[str, Any] | None:
    """把引擎学校字典里的那一所登记进工作区字典，ID 沿用引擎的 sch_ 号。

    预填认出的学校来自 dim_schools（出厂种子 347 行），工作区字典里可能还没有它。
    批次 meta 只存 sch_ 号，读回来要能反查名字、保存时要能过 ID 校验，所以这里
    按「同号优先、同全称次之」补齐一行；已有行一个字都不改（老师改过的简称更金贵）。
    """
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
    """按全称或简称找一个学校，找不到就以这个名字建档。

    给老插件/旧数据留的兼容口：它们只会送校名，字典仍要替它们把 ID 补上，
    这样题目文档从第一天起就不必存校名。
    """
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
    # 座位优先级：【元数据】在 AI 配置中心指派了模型就走它——旧 Provider 注册表读不到
    # 那次指派，等于座位空转、永远 Mock；没指派才回落旧注册表（缺密钥时它自降 Mock，
    # 保证前端不挂）。两条路都带 task="meta"，用量行进【运行日志】。
    binding = ai_center.resolve_task("meta")
    try:
        if binding.is_configured:
            client = OpenAICompatibleProvider(
                api_key=binding.api_key, base_url=binding.base_url,
                default_model=binding.model, timeout=60, label=binding.name)
            result = await client.chat_completion(
                system_prompt=system_prompt, user_message=user_message,
                temperature=0.2, max_tokens=200, task="meta",
            )
        else:
            result = await ai_client.chat_completion(
                system_prompt, user_message, temperature=0.2, max_tokens=200, task="meta"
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
        # 用量与模型名一并回传：宿主只拿来做日志核对，界面不展示密钥与原文。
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


# ---------------------------------------------------------------- 响应装饰


def decorate_meta(meta: Any) -> dict[str, Any]:
    """给批次元数据补上学校明细：存储只留 ID，展示时才把名字查出来。"""
    data = dict(meta) if isinstance(meta, dict) else {}
    ids = [str(item) for item in (data.get("school_ids") or []) if str(item)]
    details = get_schools(ids, strict=False)
    data["school_details"] = details
    data["schools"] = [item["short_name"] for item in details]
    # 卷名回退顺序：display_name → source_name → 空；老批次没有 display_name 时现补。
    # 回退来的名字是原文件名，默认卷名要去掉扩展名（底档本身一个字不动）。
    from .autofill import display_name_of

    name = display_name_of(str(data.get("display_name") or data.get("source_name") or "").strip())
    if name:
        data["display_name"] = name
    return data
