"""MinerU 兜底通道：纯扫描件没有文本层时，试一次云端 OCR。

只实现 MinerU 官方 v4 批量接口（与账号池里的 ``MinerU`` 账号配套）：

1. ``POST {base}/api/v4/file-urls/batch`` 申请上传地址；
2. ``PUT`` 原文件到签名地址；
3. 轮询 ``GET {base}/api/v4/extract-results/batch/{batch_id}``；
4. 下载 ``full_zip_url`` 里的 Markdown。

任何一步失败都返回 ``{ok: False, detail}``，由调用方退回切图模式：
MinerU 只是备选通道，绝不能因为它连不上就吞掉整批卷子。

整批识别走 ``extract_batch``（一次申请整批地址、并行上传、单循环轮询、
逐份 outcome 与入参同序）；生产路径的超量拆批调度在 ``mineru_batching``，
单题 ``extract`` 保留给单题重认路，一字不动。
"""

from __future__ import annotations

from jzo_plugin_sdk import wire# noqa: E402
import concurrent.futures
import http.client
import io
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Callable

REQUEST_TIMEOUT = 30
UPLOAD_TIMEOUT = 120
# 结果包下载：单包最多 3 次、每次 180s，失败退避 2s/5s；整卷与单题批送共用。
RESULT_DOWNLOAD_TIMEOUT = 180
RESULT_DOWNLOAD_ATTEMPTS = 3
RESULT_RETRY_DELAYS = (2.0, 5.0)
POLL_SECONDS = 2.0
# 单题截图可能排队很久：按 15 分钟等，逐题发送时由调用方显式传值。
MAX_WAIT_SECONDS = 900.0
MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_MARKDOWN_CHARS = 600_000
# 官方接口节逐字「单次申请链接不能超过 50 个」（总表写 200，取保守侧；
# 证据 docs/handoff/evidence/mineru-batch-recon/recon.md）。产品侧再收紧：
# 2026-11-20 拍板单批 40 页稳定，80 页会让第二批进云端排队、行为不可控，
# 故 40 页/批；生产路径的分批调度见 mineru_batching。
BATCH_MAX_FILES = 40
UPLOAD_WORKERS = 4
# 等待期心跳：云端 state 不变也每 20 秒报一次，证明后台还活着。
STAGE_HEARTBEAT_SECONDS = 20.0


def _api_root(base_url: str) -> str:
    text = str(base_url or "").rstrip("/")
    return text if text.endswith("/api/v4") else text + "/api/v4"


def _request(url: str, *, method: str = "GET", token: str = "",
             payload: dict[str, Any] | None = None,
             timeout: float = REQUEST_TIMEOUT) -> bytes:
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        data = wire.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(MAX_ZIP_BYTES)


def _put_raw(url: str, data: bytes, timeout: float) -> None:
    """签名地址上传必须线上零 Content-Type：OSS 没把它签进签名，带任何值都 403
    SignatureDoesNotMatch；urllib 对带 body 请求会自动补 x-www-form-urlencoded，
    删显式头也躲不掉，所以用 http.client 直发（2026-11-19 同 URL 双 PUT 实证）。"""
    parts = urllib.parse.urlsplit(url)
    connection_type = (http.client.HTTPSConnection if parts.scheme == "https"
                       else http.client.HTTPConnection)
    connection = connection_type(parts.hostname, parts.port, timeout=timeout)
    target = parts.path + ("?" + parts.query if parts.query else "")
    try:
        connection.request("PUT", target, body=data)
        response = connection.getresponse()
        response.read(MAX_ZIP_BYTES)
        if not 200 <= response.status < 300:
            raise urllib.error.HTTPError(
                url, response.status, response.reason, None, None)
    finally:
        connection.close()


def _pick_markdown(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".md")]
        if not names:
            return ""
        preferred = next(
            (name for name in names if name.rsplit("/", 1)[-1].lower() == "full.md"), names[0]
        )
        return archive.read(preferred).decode("utf-8", errors="replace")


def _download_markdown(url: str,
                       sleep: Callable[[float], None]) -> dict[str, Any]:
    """结果包 → Markdown：下载/解压失败重试 3 次（每次 180s，退避 2s、5s）。"""
    detail = "MinerU 没有返回结果包地址"
    for attempt in range(RESULT_DOWNLOAD_ATTEMPTS):
        if not url:
            break
        if attempt:
            sleep(RESULT_RETRY_DELAYS[attempt - 1])
        try:
            markdown = _pick_markdown(_request(url, timeout=RESULT_DOWNLOAD_TIMEOUT))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
                zipfile.BadZipFile) as exc:
            detail = f"MinerU 结果包下载/解压失败：{exc}"
            continue
        if not markdown.strip():
            return {"ok": False, "detail": "MinerU 结果包里没有 Markdown"}
        return {"ok": True, "markdown": markdown[:MAX_MARKDOWN_CHARS],
                "detail": "MinerU 已识别"}
    return {"ok": False, "detail": detail}


def extract(name: str, data: bytes, base_url: str, token: str, *,
            model: str = "", wait: float = MAX_WAIT_SECONDS,
            sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """提交一份文件并等结果；超时与错误都如实回报。"""
    if not token:
        return {"ok": False, "detail": "MinerU 账号没有可用的 API Key"}
    root = _api_root(base_url)
    if not root.startswith(("http://", "https://")):
        return {"ok": False, "detail": "MinerU Base URL 不是 http(s) 地址"}
    version = model if model in ("vlm", "pipeline") else "vlm"
    data_id = "jzo-" + secrets.token_hex(4)
    try:
        raw = _request(
            root + "/file-urls/batch",
            method="POST",
            token=token,
            payload={
                "enable_formula": True,
                "language": "ch",
                "files": [{"name": name, "data_id": data_id}],
                "model_version": version,
            },
        )
        document = wire.loads(raw.decode("utf-8", errors="replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
            ValueError) as exc:
        return {"ok": False, "detail": f"MinerU 申请上传地址失败：{exc}"}
    code = document.get("code") if isinstance(document, dict) else None
    if not isinstance(document, dict) or code is None or int(code) != 0:
        detail = document.get("msg") if isinstance(document, dict) else document
        return {"ok": False, "detail": f"MinerU 拒绝了这份文件：{detail}"}
    body = document.get("data") if isinstance(document.get("data"), dict) else {}
    batch_id = str(body.get("batch_id") or "")
    urls = body.get("file_urls") if isinstance(body.get("file_urls"), list) else []
    upload_url = str(urls[0] if urls else "")
    if not batch_id or not upload_url:
        return {"ok": False, "detail": "MinerU 没有返回上传地址或 batch_id"}

    try:
        _put_raw(upload_url, data, UPLOAD_TIMEOUT)
    except (urllib.error.URLError, urllib.error.HTTPError, http.client.HTTPException,
            TimeoutError, OSError) as exc:
        return {"ok": False, "detail": f"MinerU 上传原文件失败：{exc}"}

    deadline = clock() + max(1.0, wait)
    result_url = ""
    last_state = ""
    while clock() < deadline:
        sleep(POLL_SECONDS)
        try:
            raw = _request(root + "/extract-results/batch/" + batch_id, token=token)
            document = wire.loads(raw.decode("utf-8", errors="replace"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
                ValueError) as exc:
            return {"ok": False, "detail": f"MinerU 查询结果失败：{exc}"}
        body = document.get("data") if isinstance(document, dict) else {}
        rows = body.get("extract_result") if isinstance(body, dict) else None
        row = next(
            (item for item in (rows or []) if isinstance(item, dict)
             and str(item.get("data_id") or "") == data_id),
            (rows or [None])[0] if isinstance(rows, list) else None,
        )
        if not isinstance(row, dict):
            continue
        last_state = str(row.get("state") or "")
        if last_state == "done":
            result_url = str(row.get("full_zip_url") or "")
            break
        if last_state in ("failed", "error"):
            detail = row.get("err_msg") or row.get("message") or last_state
            return {"ok": False, "detail": f"MinerU 解析失败：{detail}"}
    if not result_url:
        return {
            "ok": False,
            "detail": "MinerU 在等待时限内没有返回结果"
                      + (f"（最后状态：{last_state}）" if last_state else ""),
        }

    return _download_markdown(result_url, sleep)


def extract_batch(files: list[tuple[str, bytes]], base_url: str, token: str, *,
                  model: str = "", wait: float = MAX_WAIT_SECONDS,
                  sleep: Callable[[float], None] = time.sleep,
                  clock: Callable[[], float] = time.monotonic,
                  on_progress: Callable[[int, int], None] | None = None,
                  on_stage: Callable[[dict[str, Any]], None] | None = None,
                  ) -> list[dict[str, Any]]:
    """整批提交 N 份文件并等结果；返回与入参同序的 outcome 列表。

    一次 POST 申请整批上传地址（file_urls 与 files 按下标对应，官方示例实证），
    并行 PUT（沿用 _put_raw 零 Content-Type 铁口径），单轮询循环按 data_id 认行；
    done 行并行取 zip 解 Markdown，failed/error 行逐份 err_msg。
    整批共用 wait 上限：到点已 done 的行照回填，未 done 的行逐题显性失败，不整批作废。
    on_progress(已结算份数, 总份数) 在结算数变化时回调（done＋failed 都算已回）。
    on_stage 按 apply→upload→wait→download→done 报阶段；回调异常一律吞掉。
    """
    total = len(files)
    if not total:
        return []
    if not token:
        return [{"ok": False, "detail": "MinerU 账号没有可用的 API Key"}
                for _ in files]
    root = _api_root(base_url)
    if not root.startswith(("http://", "https://")):
        return [{"ok": False, "detail": "MinerU Base URL 不是 http(s) 地址"}
                for _ in files]
    version = model if model in ("vlm", "pipeline") else "vlm"
    outcomes: list[dict[str, Any] | None] = [None] * total
    for start in range(0, total, BATCH_MAX_FILES):
        _extract_chunk(files[start:start + BATCH_MAX_FILES], start, root, token,
                       version, wait, sleep, clock, on_progress, on_stage, outcomes)
    return [outcome if outcome is not None
            else {"ok": False, "detail": "MinerU 没有返回这份文件的结果"}
            for outcome in outcomes]


def _extract_chunk(chunk: list[tuple[str, bytes]], offset: int, root: str,
                   token: str, version: str, wait: float,
                   sleep: Callable[[float], None], clock: Callable[[], float],
                   on_progress: Callable[[int, int], None] | None,
                   on_stage: Callable[[dict[str, Any]], None] | None,
                   outcomes: list[dict[str, Any] | None]) -> None:
    """一批（≤BATCH_MAX_FILES 份）的申请→上传→轮询→取包；outcome 写回全局同序表。"""
    count = len(chunk)
    total = len(outcomes)
    data_ids = ["jzo-%d-%s" % (offset + i, secrets.token_hex(4))
                for i in range(count)]
    zip_urls: dict[int, str] = {}
    began = clock()

    def stage_report(stage: str, state: str = "") -> None:
        if on_stage is None:
            return
        try:
            on_stage({"stage": stage, "state": state,
                      "elapsed": max(0.0, clock() - began)})
        except Exception:  # noqa: BLE001 - 阶段回调写不进去不该打断识别
            pass

    def notify() -> None:
        if on_progress is None:
            return
        settled = sum(1 for outcome in outcomes if outcome is not None) + len(zip_urls)
        try:
            on_progress(settled, total)
        except Exception:  # noqa: BLE001 - 进度写不进去不该打断识别
            pass

    def fail_all(detail: str) -> None:
        for i in range(count):
            outcomes[offset + i] = {"ok": False, "detail": detail}
        notify()

    stage_report("apply")
    try:
        raw = _request(
            root + "/file-urls/batch",
            method="POST",
            token=token,
            payload={
                "enable_formula": True,
                "language": "ch",
                "files": [{"name": name, "data_id": data_id}
                          for (name, _data), data_id in zip(chunk, data_ids)],
                "model_version": version,
            },
        )
        document = wire.loads(raw.decode("utf-8", errors="replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
            ValueError) as exc:
        fail_all(f"MinerU 申请上传地址失败：{exc}")
        return
    code = document.get("code") if isinstance(document, dict) else None
    if not isinstance(document, dict) or code is None or int(code) != 0:
        detail = document.get("msg") if isinstance(document, dict) else document
        fail_all(f"MinerU 拒绝了这批文件：{detail}")
        return
    body = document.get("data") if isinstance(document.get("data"), dict) else {}
    batch_id = str(body.get("batch_id") or "")
    urls = body.get("file_urls") if isinstance(body.get("file_urls"), list) else []
    if not batch_id or len(urls) != count:
        fail_all("MinerU 没有返回 batch_id，或上传地址数量与文件数不符")
        return

    stage_report("upload")
    uploaded: list[int] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
        futures = {pool.submit(_put_raw, str(urls[i]), chunk[i][1], UPLOAD_TIMEOUT): i
                   for i in range(count)}
        for future in concurrent.futures.as_completed(futures):
            i = futures[future]
            try:
                future.result()
                uploaded.append(i)
            except (urllib.error.URLError, urllib.error.HTTPError,
                    http.client.HTTPException, TimeoutError, OSError) as exc:
                outcomes[offset + i] = {
                    "ok": False, "detail": f"MinerU 上传原文件失败：{exc}"}
    notify()
    if not uploaded:
        return

    pending = set(uploaded)
    last_states: dict[int, str] = {}
    deadline = clock() + max(1.0, wait)
    poll_error = ""
    last_wait_state = ""
    last_wait_at = began
    stage_report("wait")
    while pending and clock() < deadline:
        sleep(POLL_SECONDS)
        try:
            raw = _request(root + "/extract-results/batch/" + batch_id, token=token)
            document = wire.loads(raw.decode("utf-8", errors="replace"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
                ValueError) as exc:
            poll_error = f"MinerU 查询结果失败：{exc}"
            break
        body = document.get("data") if isinstance(document, dict) else {}
        rows = body.get("extract_result") if isinstance(body, dict) else None
        by_id = {str(row.get("data_id") or ""): row
                 for row in (rows or []) if isinstance(row, dict)}
        for i in sorted(pending):
            row = by_id.get(data_ids[i])
            if not isinstance(row, dict):
                continue
            state = str(row.get("state") or "")
            last_states[i] = state
            if state == "done":
                zip_urls[i] = str(row.get("full_zip_url") or "")
                pending.discard(i)
            elif state in ("failed", "error"):
                detail = row.get("err_msg") or row.get("message") or state
                outcomes[offset + i] = {
                    "ok": False, "detail": f"MinerU 解析失败：{detail}"}
                pending.discard(i)
        notify()
        if pending:
            state_now = last_states.get(min(pending), "")
            if (state_now != last_wait_state
                    or clock() - last_wait_at >= STAGE_HEARTBEAT_SECONDS):
                last_wait_state = state_now
                last_wait_at = clock()
                stage_report("wait", state_now)
    for i in sorted(pending):
        if poll_error:
            detail = poll_error
        else:
            state = last_states.get(i, "")
            detail = ("MinerU 在等待时限内没有返回结果"
                      + (f"（最后状态：{state}）" if state else ""))
        outcomes[offset + i] = {"ok": False, "detail": detail}

    def load_page(i: int) -> dict[str, Any]:
        return _download_markdown(zip_urls[i], sleep)

    had_download = bool(zip_urls)
    if had_download:
        stage_report("download")
        with concurrent.futures.ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
            futures = {pool.submit(load_page, i): i for i in zip_urls}
            for future in concurrent.futures.as_completed(futures):
                i = futures[future]
                outcomes[offset + i] = future.result()
                del zip_urls[i]
                notify()
        stage_report("done")
