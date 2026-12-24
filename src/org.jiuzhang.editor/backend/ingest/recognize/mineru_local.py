"""MinerU 本地逐题识别：一张单题截图一次本地解析，回填只动那一道。

镜像云端 ``mineru.py`` 的逐题循环，但请求走本机隔离服务（mineru_service
懒起服）。本地 API 实测形状＝``/v1/tasks`` 四步批量（建任务→PUT 上传→
轮询→下载 result.zip 取 markdown.md），与云端 ``/api/v4`` 路径/载荷不同，
故本地请求函数住本文件，云端客户端语义不变。单题等待 900s（CPU 首题慢，
首次解析可能懒下载模型）；失败 ok=False 显性化，不级联、不偷换。
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any, Callable

from jzo_plugin_sdk import wire
from . import shared as recognize_shared
from . import mineru_badpages, mineru_download
from .. import local_guard

logger = logging.getLogger(__name__)

MINERU_LOCAL_WAIT_SECONDS = 900.0
REQUEST_TIMEOUT = 30
UPLOAD_TIMEOUT = 120
POLL_SECONDS = 2.0
MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_MARKDOWN_CHARS = 600_000


def _request(url: str, token: str, *, method: str = "GET",
             payload: dict[str, Any] | None = None, raw: bytes | None = None,
             timeout: float = REQUEST_TIMEOUT) -> bytes:
    headers = {"Accept": "application/json", "Authorization": "Bearer " + token}
    data = raw
    if payload is not None:
        data = wire.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        headers["Content-Type"] = "application/octet-stream"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(MAX_ZIP_BYTES)


def _error_text(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            body = wire.loads(exc.read().decode("utf-8", errors="replace"))
            detail = (body.get("error") or {}).get("message") if isinstance(body, dict) else None
            if detail:
                return str(detail)[:200]
        except (OSError, ValueError):
            pass
        return "HTTP %d" % exc.code
    return str(exc)[:200]


def _pick_markdown(blob: bytes) -> str:
    with mineru_download._safe_open(blob) as archive:
        infos = [info for info in archive.infolist()
                 if not info.filename.endswith("/")
                 and info.filename.lower().endswith(".md")]
        if not infos:
            return ""
        info = next(
            (item for item in infos
             if item.filename.rsplit("/", 1)[-1].lower() in ("markdown.md", "full.md")),
            infos[0])
        return mineru_download._safe_read(
            archive, info, mineru_download.MAX_MARKDOWN_BYTES,
            "Markdown 正文").decode("utf-8", errors="replace")


def _page_checks(blob: bytes) -> dict[str, Any]:
    try:
        package = mineru_download.pick_package_extended(blob, include_origin=False)
    except Exception:  # noqa: BLE001 - 坏包由 _pick_markdown 先报；这里按无可校验布局
        return {}
    checks = package.get("page_checks")
    return checks if isinstance(checks, dict) and checks.get("available") else {}


def _equation_boxes(blob: bytes) -> list[dict[str, Any]]:
    """结果包 middle_json.json 里的公式块坐标（T6 §4）：归一化 0–1 bbox。

    单题图解析只有一页，bbox 相对整张题图＝「同张题图」坐标（D12），
    审核重认按它裁块。只取显示公式块（interline_equation/equation/equation_interline，
    带 bbox）；行内公式 equation_inline 是无 bbox 的 span，裁不出，一律当没有，不猜。
    """
    try:
        with mineru_download._safe_open(blob) as archive:
            info = next((item for item in archive.infolist()
                         if item.filename.rsplit("/", 1)[-1] == "middle_json.json"), None)
            if info is None:
                return []
            raw = mineru_download._safe_read(
                archive, info, mineru_download.MAX_LAYOUT_BYTES, "版面清单")
            data = wire.loads(raw.decode("utf-8", errors="replace"))
    except (OSError, ValueError, zipfile.BadZipFile, mineru_download.ResultPackError):
        return []
    boxes: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            bbox = node.get("bbox")
            if (str(node.get("type") or "") in ("equation", "interline_equation",
                                                "equation_interline")
                    and isinstance(bbox, list) and len(bbox) == 4
                    and all(isinstance(v, (int, float)) for v in bbox)):
                boxes.append({"bbox": [float(v) for v in bbox],
                              "latex": str(node.get("content") or "")[:2000]})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return boxes[:32]


def parse_image(name: str, data: bytes, endpoint: dict[str, str], *,
                wait: float = MINERU_LOCAL_WAIT_SECONDS,
                sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """本地 MinerU 单图调用：整段四步串行。

    本地服务起服时钉死 ``--concurrency 1``，多槽并发只会把请求堆在服务队列
    里、还容易撞上客户端等待超时；客户端这里用一把锁把「建任务→上传→轮询→
    取结果」整段串行，服务侧口径与调用侧口径一致。
    """
    with local_guard.serialized("mineru_local"):
        return _parse_image(name, data, endpoint, wait=wait, sleep=sleep, clock=clock)


def _parse_image(name: str, data: bytes, endpoint: dict[str, str], *,
                 wait: float = MINERU_LOCAL_WAIT_SECONDS,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """本地 /v1/tasks 四步：建任务→上传→轮询→取 markdown；失败如实回报。"""
    base = str(endpoint.get("base_url") or "").rstrip("/")
    token = str(endpoint.get("token") or "")
    if not base.startswith("http://"):
        return {"ok": False, "detail": "本地 MinerU 服务地址缺失"}
    try:
        raw = _request(base + "/v1/tasks", token, method="POST", payload={
            "files": [{"file_name": name, "bytes": len(data)}],
            "output_formats": ["default"],
        })
        created = wire.loads(raw.decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "detail": "本地 MinerU 建任务失败：%s" % _error_text(exc)}
    files = created.get("files") if isinstance(created, dict) else None
    row = files[0] if isinstance(files, list) and files else None
    task_id = str((created or {}).get("task_id") or "")
    upload = (row or {}).get("upload") if isinstance(row, dict) else None
    if not task_id or not isinstance(upload, dict) or not upload.get("url"):
        return {"ok": False, "detail": "本地 MinerU 没有返回上传地址"}
    try:
        _request(str(upload["url"]), token, method="PUT", raw=data,
                 timeout=UPLOAD_TIMEOUT)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "detail": "本地 MinerU 上传题图失败：%s" % _error_text(exc)}
    deadline = clock() + max(1.0, wait)
    last_state = ""
    result_url = ""
    while clock() < deadline:
        sleep(POLL_SECONDS)
        try:
            raw = _request(base + "/v1/tasks/" + task_id, token)
            detail = wire.loads(raw.decode("utf-8", errors="replace"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return {"ok": False, "detail": "本地 MinerU 查询结果失败：%s" % _error_text(exc)}
        rows = detail.get("files") if isinstance(detail, dict) else None
        item = rows[0] if isinstance(rows, list) and rows else None
        if not isinstance(item, dict):
            continue
        last_state = str(item.get("status") or "")
        if last_state == "completed":
            result_url = str(item.get("result_url") or "")
            break
        if last_state in ("failed", "canceled"):
            message = ((item.get("error") or {}).get("message")
                       if isinstance(item.get("error"), dict) else "") or last_state
            return {"ok": False, "detail": "本地 MinerU 解析失败：%s" % message}
    if not result_url:
        return {"ok": False,
                "detail": "本地 MinerU 在等待时限内没有返回结果"
                          + ("（最后状态：%s）" % last_state if last_state else "")}
    try:
        blob = _request(result_url, token, timeout=UPLOAD_TIMEOUT)
        markdown = _pick_markdown(blob)
        boxes = _equation_boxes(blob)
    except (urllib.error.URLError, TimeoutError, OSError, zipfile.BadZipFile,
            mineru_download.ResultPackError) as exc:
        return {"ok": False, "detail": "本地 MinerU 结果包下载/解压失败：%s" % _error_text(exc)}
    if not markdown.strip():
        return {"ok": False, "detail": "本地 MinerU 结果包里没有 Markdown"}
    checks = _page_checks(blob)
    rejected = mineru_badpages.bad_page_numbers(checks)
    if rejected:
        return {"ok": False,
                "detail": "本地 MinerU 结果包第 %s 页版面校验未过，不采信"
                          % "、".join(str(number) for number in rejected),
                "page_checks": checks}
    outcome = {"ok": True, "markdown": markdown[:MAX_MARKDOWN_CHARS],
               "formula_boxes": boxes, "detail": "本地 MinerU 已识别"}
    if checks:
        outcome["page_checks"] = checks
    return outcome


def _page_png(entry: dict[str, Any]) -> bytes:
    """批次页图 → 原始 PNG；页图资产读不到返回空，绝不拿缩略图凑。"""
    from ...pending import assets

    name = str(entry.get("name") or "")
    if not name:
        return b""
    try:
        return assets.asset_path(name).read_bytes()
    except (OSError, ValueError):
        return b""


def _docs_by_number(documents: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    mapping: dict[str, list[dict[str, Any]]] = {}
    for document in documents:
        number = str((document.get("source") or {}).get("question_no") or "").strip()
        if number:
            mapping.setdefault(number, []).append(document)
    return mapping


def _take_document(mapping: dict[str, list[dict[str, Any]]],
                   item: dict[str, Any],
                   documents: list[dict[str, Any]],
                   used: set[int],
                   fallback_position: int,
                   expected: int) -> dict[str, Any] | None:
    """按原卷题号取整页拆出的那一道；只有整页题数与题块数相同才按顺序兜底。"""
    number = str(((item.get("question") or {}).get("source") or {})
                 .get("question_no") or "").strip()
    for document in mapping.get(number) or []:
        if id(document) not in used:
            used.add(id(document))
            return document
    if len(documents) == expected and fallback_position < len(documents):
        document = documents[fallback_position]
        if id(document) not in used:
            used.add(id(document))
            return document
    return None


def _continuation_text(markdown: str) -> str:
    """续页正文：去掉页码页脚；答案/解析页不并进上一题。"""
    lines = [line.strip() for line in str(markdown or "").splitlines()]
    text = "\n".join(line for line in lines
                     if line and not re.search(r"第\s*\d+\s*页", line))
    if not text or any(word in text for word in ("参考答案", "答案", "解析", "评分标准")):
        return ""
    return text[:2000]


async def run_pages(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
                    endpoint: dict[str, str], route: dict[str, Any],
                    on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """整页交本地 MinerU：一页一次识别，按题号拆回各道待审题。

    整页 OCR 覆盖公式与文字；题号对不上或整页失败才退回该题截图单题识别，
    只补缺，不重复、不猜公式。
    """
    if not indexes:
        return {"ok": True, "attempted": 0, "filled": 0, "filled_indexes": [],
                "detail": "没有需要交给本地 MinerU 的题"}
    from . import formula as recognize_formula
    from ..service import build_documents

    page_images, _pdf_bytes = await asyncio.to_thread(
        recognize_formula.batch_context, batch_id)
    pages = {}
    for entry in page_images:
        try:
            pages[int(entry.get("page") or 0)] = entry
        except (TypeError, ValueError):
            continue
    by_page: dict[int, list[int]] = {}
    for index in indexes:
        try:
            page_no = int(items[index].get("page_no") or 1)
        except (TypeError, ValueError):
            page_no = 1
        by_page.setdefault(page_no, []).append(index)
    filled_indexes: list[int] = []
    total = len(indexes)
    fallback: list[int] = []
    applied: dict[int, tuple[int, dict[str, Any]]] = {}
    page_order = sorted(by_page)
    for page_position, page_no in enumerate(page_order, start=1):
        page_indexes = by_page[page_no]
        route["note"] = "正在按页交本地 MinerU 整页识别（第 %d 页）..." % page_no
        route["recognize_progress"] = {"phase": "mineru_local_page",
                                       "done": page_position, "total": len(page_order)}
        _progress(on_progress, route)
        png = _page_png(pages.get(page_no) or {})
        documents: list[dict[str, Any]] = []
        if png:
            outcome = await asyncio.to_thread(
                parse_image, "第%d页.png" % page_no, png, endpoint,
                wait=MINERU_LOCAL_WAIT_SECONDS)
            if outcome.get("ok"):
                documents, _notes = build_documents(str(outcome.get("markdown") or ""))
            else:
                route["note"] = "第 %d 页整页识别没成功（%s），改逐题补识别。" % (
                    page_no, str(outcome.get("detail") or "")[:120])
                route["recognize_progress"] = {"phase": "mineru_local_page",
                                               "done": page_position,
                                               "total": len(page_order)}
                _progress(on_progress, route)
        mapping = _docs_by_number(documents)
        used: set[int] = set()
        for position, index in enumerate(page_indexes):
            item = items[index]
            document = _take_document(mapping, item, documents, used, position,
                                      len(page_indexes))
            if document is None:
                fallback.append(index)
                continue
            document = recognize_shared.merge_local(document, item.get("question") or {})
            if recognize_shared.save_back(item, document, batch_id,
                                          "ingest.mineru_local_page"):
                filled_indexes.append(index)
                applied[page_no] = (index, document)
    for page_no in sorted(applied):
        follow = page_no + 1
        if follow in by_page or follow not in pages:
            continue
        png = _page_png(pages[follow])
        if not png:
            continue
        route["note"] = "第 %d 页没有新题号，按上一页续段补识别..." % follow
        _progress(on_progress, route)
        outcome = await asyncio.to_thread(
            parse_image, "第%d页.png" % follow, png, endpoint,
            wait=MINERU_LOCAL_WAIT_SECONDS)
        if not outcome.get("ok"):
            continue
        documents, _notes = build_documents(str(outcome.get("markdown") or ""))
        if any(str((document.get("source") or {}).get("question_no") or "").strip()
               for document in documents):
            continue
        tail = _continuation_text(documents[0].get("stem") if documents else "")
        if not tail:
            continue
        index, document = applied[page_no]
        document["stem"] = (str(document.get("stem") or "").rstrip()
                            + "\n\n" + tail).strip()
        recognize_shared.save_back(items[index], document, batch_id,
                                   "ingest.mineru_local_page")
    for position, index in enumerate(fallback, start=1):
        item = items[index]
        data = recognize_shared.item_image_bytes(item)
        if not data:
            continue
        route["note"] = ("第 %d/%d 道整页对不上题号，改单题截图补识别..." %
                         (position, len(fallback)))
        route["recognize_progress"] = {"phase": "mineru_local_fallback",
                                       "done": position, "total": len(fallback)}
        _progress(on_progress, route)
        outcome = await asyncio.to_thread(
            parse_image, "补识别第%d道.png" % position, data, endpoint,
            wait=MINERU_LOCAL_WAIT_SECONDS)
        if not outcome.get("ok"):
            continue
        documents, _notes = build_documents(str(outcome.get("markdown") or ""))
        if not documents:
            continue
        document = recognize_shared.merge_local(documents[0], item.get("question") or {})
        if recognize_shared.save_back(item, document, batch_id, "ingest.mineru_local"):
            filled_indexes.append(index)
    filled = len(filled_indexes)
    return {
        "ok": filled > 0,
        "attempted": total,
        "filled": filled,
        "filled_indexes": filled_indexes,
        "detail": "" if filled == total else ("只有 %d/%d 道回来了" % (filled, total)),
    }


async def run(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
              endpoint: dict[str, str],
              route: dict[str, Any],
              on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """逐题交本地 MinerU；返回成功下标，失败显性不级联（router 口径）。"""
    if not indexes:
        return {"ok": True, "attempted": 0, "filled": 0, "filled_indexes": [],
                "detail": "没有需要交给本地 MinerU 的题"}
    from ..service import build_documents

    filled_indexes: list[int] = []
    total = len(indexes)
    for position, index in enumerate(indexes, start=1):
        item = items[index]
        note = "正在将第 %d/%d 题交本地 MinerU 解析（首次解析需下载/加载模型，可能较慢）..." % (
            position, total)
        logger.info(note)
        route["note"] = note
        route["recognize_progress"] = {"phase": "mineru_local", "done": position,
                                       "total": total}
        _progress(on_progress, route)
        data = recognize_shared.item_image_bytes(item)
        if not data:
            continue
        outcome = await asyncio.to_thread(
            parse_image, "第%d题.png" % position, data, endpoint,
            wait=MINERU_LOCAL_WAIT_SECONDS)
        if not outcome.get("ok"):
            route["note"] = "第 %d/%d 题本地 MinerU 没成功（%s），继续下一题。" % (
                position, total, str(outcome.get("detail") or "")[:120])
            route["recognize_progress"] = {"phase": "mineru_local", "done": position,
                                           "total": total}
            _progress(on_progress, route)
            continue
        documents, _notes = build_documents(str(outcome.get("markdown") or ""))
        if not documents:
            continue
        document = recognize_shared.merge_local(
            documents[0], item.get("question") or {})
        boxes = outcome.get("formula_boxes") or []
        if boxes:
            extensions = dict(document.get("extensions") or {})
            editor = dict(extensions.get("org.jiuzhang.editor") or {})
            editor["formula_boxes"] = boxes
            extensions["org.jiuzhang.editor"] = editor
            document["extensions"] = extensions
        if recognize_shared.save_back(item, document, batch_id, "ingest.mineru_local"):
            filled_indexes.append(index)
    filled = len(filled_indexes)
    return {
        "ok": filled > 0,
        "attempted": total,
        "filled": filled,
        "filled_indexes": filled_indexes,
        "detail": "" if filled == total else ("只有 %d/%d 道回来了" % (filled, total)),
    }


def _progress(callback: Callable[[dict[str, Any]], None] | None,
              route: dict[str, Any]) -> None:
    if callback is None:
        return
    try:
        callback(route)
    except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
        pass