'识别引擎共用的小零件：取题图、拼契约题目、单题回填。'
from __future__ import annotations
import logging
import sqlite3
import threading
import time
from typing import Any
from ...ai.recognition import fields as ai_fields
from ...ai.recognition import type_guard
from ...pending import assets
from jzo_plugin_sdk.content import question_rules
logger = logging.getLogger(__name__)
_URI_PREFIXES = ("/static/pending/", "/static/uploads/")
_MAX_DETAIL_ERRORS = 3
def first_image_uri(item: dict[str, Any]) -> str:
    """题图在池内的同源地址；没有就交空串。"""
    document = item.get("question") if isinstance(item.get("question"), dict) else {}
    for image in document.get("images") or []:
        if not isinstance(image, dict):
            continue
        uri = str(image.get("uri") or "")
        if uri.startswith(_URI_PREFIXES):
            return uri
    for asset in item.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name"):
            return "/static/pending/" + str(asset["name"])
    return ""
def item_image_bytes(item: dict[str, Any]) -> bytes:
    """单题截图的原始 PNG：优先按池内资产名取，取不到再看题面里的 uri。"""
    for asset in item.get("assets") or []:
        name = str((asset or {}).get("name") or "") if isinstance(asset, dict) else ""
        if not name:
            continue
        try:
            return assets.asset_path(name).read_bytes()
        except Exception:  # noqa: BLE001 - 单个资产读不到就试下一个，绝不编图
            continue
    uri = first_image_uri(item)
    if uri.startswith("/static/pending/"):
        try:
            return assets.asset_path(uri.rsplit("/", 1)[-1]).read_bytes()
        except Exception:  # noqa: BLE001
            return b""
    return b""
def context_of(item: dict[str, Any]) -> dict[str, Any]:
    """交给视觉模型的上下文只留能帮它定位的字段，别把整题再传一遍。"""
    document = item.get("question") if isinstance(item.get("question"), dict) else {}
    return {
        "type": str(document.get("type") or ""),
        "stem": str(document.get("stem") or "")[:6000],
        "question_no": str((document.get("source") or {}).get("question_no") or ""),
        "difficulty": str(document.get("difficulty") or ""),
    }
def _image_ids(value: Any) -> list[str]:
    """选项图 id 清单：只留合法字符串，最多 4 张（契约上限）。"""
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value if str(item or "").strip()][:4]
def merge_images(local: Any, incoming: Any) -> list[dict[str, Any]]:
    """本地图在前、新图在后，按 id 去重；本地整题截图一张都不丢。"""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in (local, incoming):
        for image in group if isinstance(group, list) else []:
            if not isinstance(image, dict):
                continue
            image_id = str(image.get("id") or "").strip()
            if image_id and image_id in seen:
                continue
            if image_id:
                seen.add(image_id)
            item = dict(image)
            if not str(item.get("role") or "").strip():
                item["role"] = "stem"
            merged.append(item)
    return merged
def document_from_ai(question: dict[str, Any], base: dict[str, Any],
                     task: str = "") -> dict[str, Any]:
    'AI 识别结果 → 契约题目；题图与来源沿用本地切题那一条，绝不丢。'
    from ..service import _document
    options = []
    for option in (question.get("options") or []):
        if not isinstance(option, dict):
            continue
        item = {
            "key": str(option.get("key") or ""),
            "content": str(option.get("content") or ""),
        }
        image_ids = _image_ids(option.get("image_ids"))
        if image_ids:
            item["image_ids"] = image_ids
        if item["content"].strip() or image_ids:
            options.append(item)
    kind, reason = type_guard.resolve_type(
        question.get("type"), options=options, answer=question.get("answer"))
    if kind is None:
        raise ValueError("AI 题型不合法：%s" % reason)
    document = _document(
        str(question.get("stem") or ""),
        options,
        type_guard.answer_text(question.get("answer")),
        1 if kind == "fill_blank" else 0,
        str(question.get("solution") or ""),
        str(question.get("question_no")
            or (base.get("source") or {}).get("question_no") or ""),
        difficulty=ai_fields.normalize_difficulty(question.get("difficulty")),
    )
    ai_options = {str(option.get("key") or "").upper(): option
                  for option in options}
    for option in document.get("options") or []:
        source_option = ai_options.get(str(option.get("key") or "").upper())
        if source_option and source_option.get("image_ids"):
            option["image_ids"] = _image_ids(source_option["image_ids"])
    document["type"] = kind
    module_code = str(question.get("module_code") or "").strip()
    if module_code:
        extensions = document.setdefault("extensions", {})
        editor = extensions.setdefault("org.jiuzhang.editor", {})
        if isinstance(editor, dict):
            editor["module_code"] = module_code
    knowledge_ids = question.get("knowledge_point_ids")
    if isinstance(knowledge_ids, list):
        ids = [str(item).strip() for item in knowledge_ids if str(item or "").strip()][:8]
        if ids:
            taxonomy = document.setdefault("taxonomy", {})
            if isinstance(taxonomy, dict):
                taxonomy["knowledge_point_ids"] = ids
                names = question.get("knowledge_names")
                if isinstance(names, dict):
                    kept = {key: str(value) for key, value in names.items()
                            if key in ids and str(value or "").strip()}
                    if kept:
                        taxonomy["knowledge_names"] = kept
    source = dict(base.get("source") or {})
    if question.get("question_no"):
        source["question_no"] = str(question["question_no"])
    if source:
        document["source"] = source
    images = merge_images(base.get("images"), question.get("images"))
    if images:
        document["images"] = images
    if str(type_guard.answer_text(document.get("answer")) or "").strip():
        from .. import answer_extract
        answer_extract.mark_answer_source(
            document, answer_extract.source_for_task(task))
    question_rules.apply_document_rules(document)
    return document
def merge_local(incoming: dict[str, Any], local: dict[str, Any], *,
                question_no: Any = None) -> dict[str, Any]:
    '整卷文本定正文；本地裁图与来源只作对照/元数据。'
    if local.get("source"):
        incoming["source"] = dict(local["source"])
    if question_no is not None:
        source = dict(incoming.get("source") or {})
        source["question_no"] = str(question_no)
        incoming["source"] = source
    images = merge_images(local.get("images"), incoming.get("images"))
    if images:
        incoming["images"] = images
    question_rules.apply_document_rules(incoming)
    return incoming
def _failure_text(error: BaseException) -> str:
    '异常转一句人话成因：契约拒收抄前几条字段错误，其余只留类型与文本。'
    errors = getattr(error, "errors", None)
    if isinstance(errors, (list, tuple)) and errors:
        kept = "；".join(str(item)[:200] for item in errors[:_MAX_DETAIL_ERRORS])
        extra = len(errors) - _MAX_DETAIL_ERRORS
        if extra > 0:
            kept += "（另有 %d 条）" % extra
        return "%s: %s" % (type(error).__name__, kept)
    text = str(error).strip() or "无异常文本"
    return "%s: %s" % (type(error).__name__, text[:200])
# R-05 复发（2026-12-27 B-234 第 17、18 题）：23 份卷同时整卷回填时，
# 进程内多个 ingest 任务并发写 pending.db，原 3 次 ×（0.4/0.8s）退避扛不住长锁窗口。
# 现在：进程内先串行化写池，锁冲突按指数退避最多 8 次（总等待约 13.5s）。
_LOCK_ATTEMPTS = 8
_SAVE_DRAFT_LOCK = threading.Lock()


def _save_draft_retry(payload: dict[str, Any], batch_id: str, origin: str) -> None:
    """待审库写锁冲突（database is locked）时退避重试，不把整题白白丢掉。"""
    from ...pending import service
    for attempt in range(_LOCK_ATTEMPTS):
        try:
            with _SAVE_DRAFT_LOCK:
                service.save_draft([payload], batch_id=batch_id, origin=origin)
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt == _LOCK_ATTEMPTS - 1:
                raise
            time.sleep(min(0.3 * (2 ** attempt), 3.0))


def save_back(item: dict[str, Any], document: dict[str, Any], batch_id: str,
              origin: str, failure: list[str] | None = None,
              assets: list[dict[str, Any]] | None = None) -> bool:
    '单题回填；失败只丢这一道，不拖垮整批。'
    payload: dict[str, Any] = {
        "question": document, "pending_id": item.get("id"),
        "page_no": item.get("page_no", 1),
    }
    if assets:
        payload["assets"] = assets
    try:
        _save_draft_retry(payload, batch_id, origin)
        return True
    except Exception as exc:  # noqa: BLE001 - 单题失败只丢这一道，不拖垮整批
        detail = _failure_text(exc)
        logger.warning("识别结果回填失败（批次 %s）：%s", batch_id, detail)
        if failure is not None:
            failure.append(detail)
        return False
async def guard(call, *args) -> dict[str, Any]:
    """跑一级引擎；异常只记失败，交给下一级，不拖垮整批。"""
    try:
        return await call(*args)
    except Exception as exc:  # noqa: BLE001 - 单级异常只该降级
        return {"ok": False, "attempted": 0, "filled": 0,
                "filled_indexes": [], "detail": f"识别引擎异常：{exc}"}
def remaining(pending: list[int], outcome: dict[str, Any]) -> list[int]:
    """这一级回填成功后，还没人接手的下标。"""
    done = set(int(index) for index in outcome.get("filled_indexes") or [])
    return [index for index in pending if index not in done]
