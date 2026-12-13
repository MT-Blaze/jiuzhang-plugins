"""MinerU 结果包下载器：只走 IPv4、总预算 180 秒、20 秒没新字节就停、带阶段心跳。

MinerU 的 API 申请/上传/轮询一字不动，只把"取 ``full_zip_url`` 这一个结果包"
单独接出来（2026-12-01 主公口径，B-001 曾三次 IPv6 连接拖了 15 分钟）：

- 域名只解析 A 记录、只发 IPv4 连接；TLS 仍按原域名做 SNI，Host 仍写原域名，
  证书校验一个字不放；重定向逐跳重新按 IPv4 解析，host 没有 A 记录就显性失败
  "结果包 host 没有 IPv4 地址"，绝不偷偷换 IPv6，也不改整机网络。
- 整个下载阶段（3 次尝试、退避、连接、TLS、读正文、解压）共用 180 秒总预算，
  不是"每次 180 秒 × 3"。
- 单次尝试内 20 秒没有新字节就让底层读循环自己停（不靠外层 future.result 假杀
  线程）；字节持续在流可以一直读到预算用完。
- 下载期间每 20 秒一条阶段心跳（第几次/共几次、已用多久、已收字节、总预算），
  每次开始/失败/重试都留人话流水；每次尝试的 host、remote IPv4、连接/TLS 用时、
  Content-Length、已收字节与最后异常类型都进诊断串。
"""

from __future__ import annotations

import http.client
import io
import json
import math
import socket
import ssl
import time
import urllib.parse
import zipfile
from typing import Any, Callable

# 整个下载阶段的总预算（含所有重试、退避、连接、TLS、读正文与解压）。
RESULT_DOWNLOAD_BUDGET = 180.0
RESULT_DOWNLOAD_ATTEMPTS = 3
RESULT_RETRY_DELAYS = (2.0, 5.0)
# 单次尝试内多久没有新字节就中止本次。
NO_DATA_SECONDS = 20.0
HEARTBEAT_SECONDS = 20.0
CHUNK_BYTES = 64 * 1024
MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_MARKDOWN_CHARS = 600_000
MAX_REDIRECTS = 3
# 结果包里的配图：只收常见位图，单张 8 MiB、总量 32 MiB、最多 64 张。
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES_TOTAL = 32 * 1024 * 1024
MAX_IMAGES = 64
# 结构化版面清单（content_list.json / middle.json）：只留图片路径、页码、bbox。
# 清单比图片小得多，但仍是外部输入，按文件大小与条数设上限，坏 JSON 一律跳过。
MAX_LAYOUT_BYTES = 16 * 1024 * 1024
MAX_LAYOUT_ITEMS = 5000
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
_LAYOUT_BASENAMES = ("content_list.json", "middle.json")
REDIRECT_STATUSES = (301, 302, 303, 307, 308)


class ResultPackTimeout(Exception):
    """整段预算或单次无数据窗口到点：本次尝试立刻收口。"""


class ResultPackError(Exception):
    """结果包取不回来（无 IPv4、HTTP 错、太大、重定向异常）：成因原样带出。"""


def size_text(count: int) -> str:
    """字节数说人话：MB / KB / B。"""
    if count >= 1024 * 1024:
        return "%.1f MB" % (count / (1024.0 * 1024.0))
    if count >= 1024:
        return "%.0f KB" % (count / 1024.0)
    return "%d B" % count


def _is_package_image(name: str, size: int) -> bool:
    """结果包里的配图：位于 images 目录、常见位图后缀、单张不超上限。"""
    lowered = name.lower()
    if not lowered.endswith(_IMAGE_SUFFIXES):
        return False
    if "/images/" not in "/" + lowered:
        return False
    return 0 < size <= MAX_IMAGE_BYTES


def _is_layout_file(name: str) -> bool:
    base = name.rsplit("/", 1)[-1].lower()
    return (base in _LAYOUT_BASENAMES
            or (base.startswith("content_list") and base.endswith(".json"))
            or (base.startswith("middle") and base.endswith(".json")))


def _layout_page_index(item: dict[str, Any]) -> int | None:
    """版面条目 → 0 基页码；``page_idx`` 原样用，只有 ``page_no`` 时减 1。"""
    for key in ("page_idx", "page_index"):
        value = item.get(key)
        if isinstance(value, bool):
            continue
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            continue
    for key in ("page_no", "page"):
        value = item.get(key)
        if isinstance(value, bool):
            continue
        try:
            return max(0, int(value) - 1)
        except (TypeError, ValueError):
            continue
    return None


def _layout_image_path(item: dict[str, Any]) -> str:
    for key in ("img_path", "image_path", "path"):
        value = item.get(key)
        if isinstance(value, str) and value.strip().lower().endswith(_IMAGE_SUFFIXES):
            return value.strip()
    return ""


def _normalized_bbox(value: Any) -> list[float] | None:
    """bbox → ``[x0, y0, x1, y1]`` 归一坐标；像素坐标按 /1000 兜底，坏值给 None。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    if any(not math.isfinite(number) for number in numbers):
        return None
    if max(numbers) > 1.0:
        if max(numbers) > 1000.0:
            return None
        numbers = [number / 1000.0 for number in numbers]
    x0, y0, x1, y1 = numbers
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    x0, x1 = max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))
    y0, y1 = max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _collect_layout(data: Any) -> list[dict[str, Any]]:
    """从 content_list / middle.json 里只抽图片版面：路径、0 基页、归一 bbox。"""
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, tuple[float, ...] | None]] = set()
    stack: list[tuple[Any, int | None]] = [(data, None)]
    while stack and len(records) < MAX_LAYOUT_ITEMS:
        node, inherited_page = stack.pop()
        if isinstance(node, dict):
            page = _layout_page_index(node)
            if page is None:
                page = inherited_page
            path = _layout_image_path(node)
            bbox = _normalized_bbox(node.get("bbox"))
            if path and bbox:
                key = (path, page, tuple(bbox))
                if key not in seen:
                    seen.add(key)
                    records.append({"path": path, "page_idx": page, "bbox": bbox})
            for key, value in node.items():
                if key in ("bbox", "page_idx", "page_index", "page_no", "page"):
                    continue
                if isinstance(value, (dict, list)):
                    stack.append((value, page))
        elif isinstance(node, list):
            for value in node:
                if isinstance(value, (dict, list)):
                    stack.append((value, inherited_page))
    return records


def _layout_from_archive(archive: zipfile.ZipFile) -> list[dict[str, Any]]:
    """结果包 → 结构化图片版面清单；没有、太大、坏 JSON 都给空表，绝不打断识别。"""
    candidates = [info for info in archive.infolist()
                  if _is_layout_file(info.filename)
                  and 0 < info.file_size <= MAX_LAYOUT_BYTES]
    candidates.sort(key=lambda info: (
        0 if info.filename.rsplit("/", 1)[-1].lower() == "content_list.json" else
        1 if info.filename.rsplit("/", 1)[-1].lower().startswith("content_list") else
        2 if info.filename.rsplit("/", 1)[-1].lower() == "middle.json" else 3,
        info.filename))
    for info in candidates:
        try:
            raw = archive.read(info)
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except (KeyError, RuntimeError, zipfile.BadZipFile, OSError, ValueError):
            continue
        records = _collect_layout(data)
        if records:
            return records
    return []


def pick_package_full(blob: bytes) -> tuple[str, dict[str, bytes], list[dict[str, Any]]]:
    """结果包 → (整卷 Markdown, 配图字节, 结构化图片版面)。

    Markdown 优先 ``full.md``，没有就取第一个 ``.md``；配图只取 ``images/`` 下的
    PNG/JPEG/WebP，单张 8 MiB、总量 32 MiB、最多 64 张——超限的跳过，绝不把
    结果包当解压炸弹。结构化版面清单只抽图片路径、页码与 bbox，用于把题干图
    限定在原题区域、排除页边水印；清单缺失时返回空表，调用方走保守兜底。
    """
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".md")]
        if not names:
            return "", {}, []
        preferred = next(
            (name for name in names if name.rsplit("/", 1)[-1].lower() == "full.md"),
            names[0])
        markdown = archive.read(preferred).decode("utf-8", errors="replace")
        images: dict[str, bytes] = {}
        total = 0
        for info in archive.infolist():
            if len(images) >= MAX_IMAGES:
                break
            if not _is_package_image(info.filename, info.file_size):
                continue
            if total + info.file_size > MAX_IMAGES_TOTAL:
                continue
            try:
                data = archive.read(info)
            except (KeyError, RuntimeError, zipfile.BadZipFile, OSError):
                continue
            if not data or len(data) > MAX_IMAGE_BYTES:
                continue
            images[info.filename] = data
            total += len(data)
        return markdown, images, _layout_from_archive(archive)


def pick_package(blob: bytes) -> tuple[str, dict[str, bytes]]:
    """结果包 → (整卷 Markdown, 配图字节)；保留旧二元组口径给现有调用方。"""
    markdown, images, _layout = pick_package_full(blob)
    return markdown, images


def pick_markdown(blob: bytes) -> str:
    """结果包 → 整卷 Markdown：优先 ``full.md``，没有就取第一个 .md。"""
    return pick_package(blob)[0]


def _stage(callback: Callable[[dict[str, Any]], None] | None,
           payload: dict[str, Any]) -> None:
    if callback is None:
        return
    try:
        callback(payload)
    except Exception:  # noqa: BLE001 - 阶段回调写不进去不该打断下载
        pass


def resolve_ipv4(host: str, port: int) -> list[tuple[str, int]]:
    """只解析 A 记录；没有 IPv4 地址就显性失败，不换 IPv6。"""
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ResultPackError(
            "结果包 host %s 没有 IPv4 地址（%s）" % (host, exc)) from exc
    rows = [(str(sockaddr[0]), int(sockaddr[1]))
            for family, _kind, _proto, _canon, sockaddr in infos
            if family == socket.AF_INET]
    if not rows:
        raise ResultPackError("结果包 host %s 没有 IPv4 地址" % host)
    return rows


def _open_ipv4(host: str, port: int, timeout: float) -> tuple[socket.socket, str]:
    """逐个 IPv4 地址建连；全失败才抛，异常原文带出。"""
    last: BaseException | None = None
    for ip, number in resolve_ipv4(host, port):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(max(0.5, timeout))
        try:
            sock.connect((ip, number))
            return sock, ip
        except OSError as exc:
            last = exc
            sock.close()
    raise OSError("结果包连接 %s:%s 失败（%s）" % (host, port, last))


class _Attempt:
    """一次尝试的现场：预算、计数、诊断与阶段心跳都挂在这里。"""

    def __init__(self, url: str, attempt: int, attempts: int, began: float,
                 clock: Callable[[], float],
                 on_stage: Callable[[dict[str, Any]], None] | None) -> None:
        parts = urllib.parse.urlsplit(str(url or ""))
        self.scheme = str(parts.scheme or "https").lower()
        self.host = str(parts.hostname or "")
        self.port = int(parts.port or (443 if self.scheme == "https" else 80))
        self.attempt = attempt
        self.attempts = attempts
        self.began = began
        self.clock = clock
        self.on_stage = on_stage
        self.received = 0
        self.total = 0
        self.remote_ip = ""
        self.sock: socket.socket | None = None
        self.connect_s = 0.0
        self.tls_s = 0.0
        self.last_error = ""

    @property
    def elapsed(self) -> int:
        return int(max(0.0, self.clock() - self.began))

    def emit(self, stage: str, state: str = "", reason: str = "") -> None:
        _stage(self.on_stage, {
            "stage": stage, "state": state, "attempt": self.attempt,
            "attempts": self.attempts, "elapsed": self.elapsed,
            "received": self.received, "total": self.total,
            "budget": int(RESULT_DOWNLOAD_BUDGET), "reason": str(reason)})

    def diagnostics(self) -> str:
        """一行的现场：哪一跳、连到哪个 IPv4、连接/TLS 多久、收了多少。"""
        return ("结果包 host=%s ip=%s 连接=%.1fs TLS=%.1fs Content-Length=%s"
                " 已收=%s 最后异常=%s" % (
                    self.host or "-", self.remote_ip or "-", self.connect_s,
                    self.tls_s,
                    size_text(self.total) if self.total else "未知",
                    size_text(self.received), self.last_error or "-"))


class _IPv4HTTPConnection(http.client.HTTPConnection):
    """只走 IPv4 的明文连接：域名只解析 A 记录，Host 仍写原域名。"""

    def __init__(self, host: str, port: int, timeout: float,
                 attempt: _Attempt) -> None:
        super().__init__(host, port, timeout=timeout)
        self._attempt = attempt

    def connect(self) -> None:  # noqa: D401 - 覆盖 http.client 的建连
        began = self._attempt.clock()
        sock, ip = _open_ipv4(self.host, self.port, float(self.timeout or NO_DATA_SECONDS))
        self._attempt.remote_ip = ip
        self._attempt.sock = sock
        self._attempt.connect_s = max(0.0, self._attempt.clock() - began)
        self.sock = sock


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    """只走 IPv4 的 TLS 连接：SNI 与 Host 都用原域名，证书照验。"""

    def __init__(self, host: str, port: int, timeout: float,
                 attempt: _Attempt) -> None:
        super().__init__(host, port, timeout=timeout)
        self._attempt = attempt

    def connect(self) -> None:  # noqa: D401 - 覆盖 http.client 的建连
        began = self._attempt.clock()
        sock, ip = _open_ipv4(self.host, self.port, float(self.timeout or NO_DATA_SECONDS))
        self._attempt.remote_ip = ip
        self._attempt.connect_s = max(0.0, self._attempt.clock() - began)
        tls_began = self._attempt.clock()
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        self._attempt.sock = self.sock
        self._attempt.tls_s = max(0.0, self._attempt.clock() - tls_began)


def _connection(attempt: _Attempt, timeout: float):
    builder = (_IPv4HTTPSConnection if attempt.scheme == "https"
               else _IPv4HTTPConnection)
    return builder(attempt.host, attempt.port, timeout, attempt)


def _length_of(response) -> int:
    """Content-Length 有就记下来（诊断用），乱七八糟的值当没给。"""
    try:
        return int(str(response.getheader("Content-Length") or "0").strip() or "0")
    except (TypeError, ValueError):
        return 0


def _target(url: str) -> str:
    """请求行只取 path+签名 query：签名一个字都不能动。"""
    parts = urllib.parse.urlsplit(url)
    return parts.path + ("?" + parts.query if parts.query else "")


def _set_timeout(sock: socket.socket | None, window: float) -> None:
    """给读窗口上闸：拿不到活 socket 也不拦，连接时已按同一口径设过超时。"""
    if sock is None:
        return
    try:
        sock.settimeout(max(0.5, window))
    except OSError:
        pass


def _read_body(attempt: _Attempt, response, deadline: float) -> bytes:
    """分块读正文：无新字节 20 秒自停、整段预算到点自停，边读边报心跳。"""
    received = 0
    chunks: list[bytes] = []
    last_beat = attempt.clock()
    while True:
        remaining = deadline - attempt.clock()
        if remaining <= 0:
            raise ResultPackTimeout(
                "总预算 %d 秒到点（已收 %s）" % (
                    int(RESULT_DOWNLOAD_BUDGET), size_text(received)))
        window = min(NO_DATA_SECONDS, remaining)
        _set_timeout(attempt.sock, window)
        try:
            chunk = response.read(CHUNK_BYTES)
        except TimeoutError as exc:
            raise ResultPackTimeout(
                "%.0f 秒没有新字节（已收 %s）" % (window, size_text(received))) from exc
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        received += len(chunk)
        attempt.received = received
        if received > MAX_ZIP_BYTES:
            raise ResultPackError(
                "结果包超过 %d MB 上限" % (MAX_ZIP_BYTES // (1024 * 1024)))
        now = attempt.clock()
        if now - last_beat >= HEARTBEAT_SECONDS:
            last_beat = now
            attempt.emit("download", "progress")


def _fetch(attempt: _Attempt, url: str, deadline: float) -> bytes:
    hops = 0
    while True:
        remaining = deadline - attempt.clock()
        if remaining <= 0:
            raise ResultPackTimeout(
                "总预算 %d 秒到点" % int(RESULT_DOWNLOAD_BUDGET))
        parts = urllib.parse.urlsplit(url)
        attempt.scheme = str(parts.scheme or "https").lower()
        attempt.host = str(parts.hostname or attempt.host)
        attempt.port = int(parts.port or (443 if attempt.scheme == "https" else 80))
        conn = _connection(attempt, min(NO_DATA_SECONDS, remaining))
        try:
            conn.request("GET", _target(url), headers={"Accept": "*/*"})
            response = conn.getresponse()
            if response.status in REDIRECT_STATUSES:
                location = str(response.getheader("Location") or "")
                response.read(CHUNK_BYTES)
                hops += 1
                if not location:
                    raise ResultPackError(
                        "结果包重定向没有给出 Location（HTTP %d）" % response.status)
                if hops > MAX_REDIRECTS:
                    raise ResultPackError("结果包重定向超过 %d 跳" % MAX_REDIRECTS)
                url = urllib.parse.urljoin(url, location)
                continue
            if not 200 <= response.status < 300:
                raise ResultPackError(
                    "结果包下载失败：HTTP %d %s" % (response.status, response.reason))
            attempt.total = _length_of(response)
            return _read_body(attempt, response, deadline)
        finally:
            conn.close()


def download_markdown(url: str, *, sleep: Callable[[float], None] = time.sleep,
                      clock: Callable[[], float] = time.monotonic,
                      on_stage: Callable[[dict[str, Any]], None] | None = None,
                      fetch: Callable[[_Attempt, str, float], bytes] | None = None
                      ) -> dict[str, Any]:
    """结果包 URL → Markdown；返回 ``{ok, markdown, images, layout, detail}``。

    整个阶段共享 180 秒总预算：到点无论第几次都立刻失败收口；失败原因保留
    "结果包下载/解压失败：…" 口径并附本次现场，绝不吞原始异常。
    ``fetch`` 只给用例塞假结果包（生产路一律不传，走 IPv4 直连）。
    """
    if not str(url or "").strip():
        return {"ok": False, "detail": "MinerU 没有返回结果包地址"}
    began = clock()
    deadline = began + RESULT_DOWNLOAD_BUDGET
    detail = "MinerU 没有返回结果包地址"
    for number in range(1, RESULT_DOWNLOAD_ATTEMPTS + 1):
        if deadline - clock() <= 0:
            break
        attempt = _Attempt(url, number, RESULT_DOWNLOAD_ATTEMPTS, began, clock,
                           on_stage)
        attempt.emit("download", "start")
        try:
            blob = (fetch or _fetch)(attempt, url, deadline)
            attempt.emit("unpack", "start")
            markdown, images, layout = pick_package_full(blob)
        except ResultPackTimeout as exc:
            attempt.last_error = type(exc).__name__
            detail = "MinerU 结果包下载超时：%s；%s" % (exc, attempt.diagnostics())
        except Exception as exc:  # noqa: BLE001 - 网络/解压异常都要留原文
            attempt.last_error = type(exc).__name__
            detail = "MinerU 结果包下载/解压失败：%s；%s" % (exc,
                                                           attempt.diagnostics())
        else:
            if not markdown.strip():
                return {"ok": False, "detail": "MinerU 结果包里没有 Markdown"}
            attempt.emit("done", "")
            return {"ok": True, "markdown": markdown[:MAX_MARKDOWN_CHARS],
                    "images": images, "layout": layout,
                    "detail": "MinerU 已识别"}
        if number >= RESULT_DOWNLOAD_ATTEMPTS:
            break
        delay = RESULT_RETRY_DELAYS[number - 1]
        if deadline - clock() <= delay:
            detail += "（总预算不足，不再重试）"
            break
        attempt.emit("download", "retry",
                     "%s；%d 秒后重试" % (detail, int(delay)))
        sleep(delay)
    return {"ok": False, "detail": detail}
