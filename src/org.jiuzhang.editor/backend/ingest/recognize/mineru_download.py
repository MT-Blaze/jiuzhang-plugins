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


def pick_markdown(blob: bytes) -> str:
    """结果包 → 整卷 Markdown：优先 ``full.md``，没有就取第一个 .md。"""
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".md")]
        if not names:
            return ""
        preferred = next(
            (name for name in names if name.rsplit("/", 1)[-1].lower() == "full.md"),
            names[0])
        return archive.read(preferred).decode("utf-8", errors="replace")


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
    """结果包 URL → Markdown；返回 ``{ok, markdown, detail}``，口径与旧版一致。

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
            markdown = pick_markdown(blob)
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
