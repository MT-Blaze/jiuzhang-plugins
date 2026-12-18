"""解析池负载自适应降档：只降运行时有效并发，不动用户保存的偏好。

有解析任务时才采样；CPU > 90% 或可用内存 < 10% 持续约 15 秒，就沿
``8 → 4 → 2 → 1`` 一次降一档，仍过载再继续降。**不自动升档**：负载回落
只清掉持续计时，有效档留到空闲或下一次【开始解析】由用户偏好重置。

采样优先用标准库：Windows 走 ``GetSystemTimes`` / ``GlobalMemoryStatusEx``
（ctypes，无新依赖），Linux 走 ``/proc/stat`` / ``/proc/meminfo``；其它平台
CPU 退回 ``os.getloadavg``，内存拿不到就不参与判断。采样失败一律按「不过载」
处理，绝不让监控把解析带崩。

提示两条路：降档写一条 ``[WARN]`` 日志；``status()`` 由批次列表接口带给前端，
前端据此把并发标签标成「并发·现X」并弹一次 toast。
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

from .parallel import DEFAULT_WORKERS, normalize_workers

logger = logging.getLogger(__name__)

CPU_HIGH_PERCENT = 90.0
MEM_LOW_PERCENT = 10.0
SUSTAIN_SECONDS = 15.0
DOWNGRADE_COOLDOWN_SECONDS = 15.0
SAMPLE_INTERVAL_SECONDS = 3.0
# 降档梯子：只降不合档。请求档一定是 1/2/4/8 之一。
LADDER = (8, 4, 2, 1)
# 空闲多少拍后收线程（每拍 3 秒）：给刚提交、还没拿到闸门的任务留出进场时间。
IDLE_EXIT_TICKS = 2


@dataclass(frozen=True)
class LoadSample:
    cpu_percent: float | None
    mem_available_percent: float | None


def _next_lower(limit: int) -> int | None:
    for step in LADDER:
        if step < limit:
            return step
    return None


class SystemLoadSampler:
    """系统负载采样器；首次 CPU 采样只建基线，返回 ``None``。"""

    def __init__(self) -> None:
        self._last_cpu: tuple[int, int, int] | None = None
        self._lock = threading.Lock()

    def sample(self) -> LoadSample:
        with self._lock:
            return LoadSample(cpu_percent=self._cpu_percent(),
                              mem_available_percent=self._mem_available_percent())

    # ---------- CPU ----------

    def _cpu_percent(self) -> float | None:
        if sys.platform == "win32":
            return self._windows_cpu()
        if os.path.exists("/proc/stat"):
            return self._proc_cpu()
        try:
            load = os.getloadavg()[0]
            cores = os.cpu_count() or 1
            return max(0.0, min(100.0, 100.0 * load / cores))
        except (AttributeError, OSError):
            return None

    def _windows_cpu(self) -> float | None:
        idle = _FileTime()
        kernel = _FileTime()
        user = _FileTime()
        try:
            ok = ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        except (AttributeError, OSError):
            return None
        if not ok:
            return None
        current = (_filetime_value(idle), _filetime_value(kernel),
                   _filetime_value(user))
        previous, self._last_cpu = self._last_cpu, current
        if previous is None:
            return None
        idle_delta = current[0] - previous[0]
        total_delta = (current[1] - previous[1]) + (current[2] - previous[2])
        if total_delta <= 0:
            return None
        busy = max(0, total_delta - idle_delta)
        return max(0.0, min(100.0, 100.0 * busy / total_delta))

    def _proc_cpu(self) -> float | None:
        try:
            with open("/proc/stat", "r", encoding="ascii", errors="replace") as handle:
                parts = handle.readline().split()
        except OSError:
            return None
        if not parts or parts[0] != "cpu":
            return None
        try:
            values = [int(value) for value in parts[1:9]]
        except ValueError:
            return None
        if len(values) < 4:
            return None
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values)
        current = (idle, total, 0)
        previous, self._last_cpu = self._last_cpu, current
        if previous is None:
            return None
        idle_delta = current[0] - previous[0]
        total_delta = current[1] - previous[1]
        if total_delta <= 0:
            return None
        return max(0.0, min(100.0, 100.0 * (total_delta - idle_delta) / total_delta))

    # ---------- 内存 ----------

    def _mem_available_percent(self) -> float | None:
        if sys.platform == "win32":
            return self._windows_mem()
        if os.path.exists("/proc/meminfo"):
            return self._proc_mem()
        return None

    def _windows_mem(self) -> float | None:
        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        try:
            ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        except (AttributeError, OSError):
            return None
        if not ok or status.ullTotalPhys <= 0:
            return None
        return max(0.0, min(100.0,
                             100.0 * status.ullAvailPhys / status.ullTotalPhys))

    def _proc_mem(self) -> float | None:
        total = available = 0
        try:
            with open("/proc/meminfo", "r", encoding="ascii", errors="replace") as handle:
                for line in handle:
                    key, _, rest = line.partition(":")
                    value = rest.strip().split()
                    if not value:
                        continue
                    if key == "MemTotal":
                        total = int(value[0])
                    elif key == "MemAvailable":
                        available = int(value[0])
        except (OSError, ValueError):
            return None
        if total <= 0:
            return None
        return max(0.0, min(100.0, 100.0 * available / total))


class AdaptiveLimit:
    """用户偏好（requested）与运行时有效档（effective）的两层状态机。"""

    def __init__(self, requested: int = DEFAULT_WORKERS, *,
                 cpu_high: float = CPU_HIGH_PERCENT,
                 mem_low: float = MEM_LOW_PERCENT,
                 sustain_seconds: float = SUSTAIN_SECONDS,
                 cooldown_seconds: float = DOWNGRADE_COOLDOWN_SECONDS) -> None:
        self._lock = threading.Lock()
        self._requested = normalize_workers(requested)
        self._effective = self._requested
        self._over_since: float | None = None
        self._last_downgrade: float | None = None
        self.cpu_high = float(cpu_high)
        self.mem_low = float(mem_low)
        self.sustain_seconds = max(0.0, float(sustain_seconds))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.last_sample: LoadSample | None = None

    @property
    def requested(self) -> int:
        with self._lock:
            return self._requested

    @property
    def effective(self) -> int:
        with self._lock:
            return self._effective

    def set_requested(self, value: Any) -> None:
        """用户新偏好：重置有效档与迟滞计时（手动调回立即生效）。"""
        with self._lock:
            self._requested = normalize_workers(value)
            self._effective = self._requested
            self._over_since = None
            self._last_downgrade = None

    def reset(self) -> None:
        """空闲收口：运行时限回用户偏好；不动 requested（不覆盖用户选择）。"""
        with self._lock:
            self._effective = self._requested
            self._over_since = None
            self._last_downgrade = None
            self.last_sample = None

    def is_overloaded(self, cpu: float | None, mem: float | None) -> bool:
        return ((cpu is not None and cpu > self.cpu_high)
                or (mem is not None and mem < self.mem_low))

    def observe(self, cpu: float | None, mem: float | None,
                now: float) -> int | None:
        """喂一次采样；真降档时返回新有效档，否则 ``None``。

        迟滞两道：过载必须连续持续 ``sustain_seconds``；两档之间至少隔
        ``cooldown_seconds``。负载回落只清持续计时，不升档。
        """
        with self._lock:
            self.last_sample = LoadSample(cpu, mem)
            if not self.is_overloaded(cpu, mem):
                self._over_since = None
                return None
            if self._over_since is None:
                self._over_since = float(now)
                return None
            if float(now) - self._over_since < self.sustain_seconds:
                return None
            if (self._last_downgrade is not None
                    and float(now) - self._last_downgrade < self.cooldown_seconds):
                return None
            lower = _next_lower(self._effective)
            if lower is None:
                return None
            self._effective = lower
            self._last_downgrade = float(now)
            # 下一档同样要再持续满一个窗口，避免一次过载连降到底。
            self._over_since = float(now)
            return lower

    def status(self) -> dict[str, Any]:
        with self._lock:
            limited = self._effective < self._requested
            note = ""
            if limited:
                note = ("系统负载过高，解析并发已临时降为 %d；偏好 %d 不变，"
                        "空闲后或下次开始解析恢复。" % (self._effective, self._requested))
            sample = self.last_sample
            return {
                "requested": self._requested,
                "effective": self._effective,
                "auto_limited": limited,
                "note": note,
                "cpu_percent": None if sample is None else sample.cpu_percent,
                "mem_available_percent": (None if sample is None
                                          else sample.mem_available_percent),
            }


class AdaptiveMonitor:
    """仅在解析池忙时采样的守护线程；空闲时不采样、不降档。

    线程随第一个任务懒启动，之后常驻（每拍只读一次 ``gate.busy()``，不碰
    系统负载）。空闲两拍后把运行时限回用户偏好，避免降档标签在无任务时
    一直挂着；下一次任务照常按偏好起算。
    """

    def __init__(self, gate: Any, controller: AdaptiveLimit, *,
                 sampler: Any = None,
                 interval: float = SAMPLE_INTERVAL_SECONDS,
                 idle_exit_ticks: int = IDLE_EXIT_TICKS,
                 clock: Any = time.monotonic) -> None:
        self.gate = gate
        self.controller = controller
        self.sampler = sampler or SystemLoadSampler()
        self.interval = max(0.1, float(interval))
        self.idle_exit_ticks = max(1, int(idle_exit_ticks))
        self.clock = clock
        self._idle_ticks = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()

    def ensure_running(self) -> None:
        """有新任务进池时调用；已在跑就复用，已退出就重启。"""
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._idle_ticks = 0
            self._thread = threading.Thread(
                target=self._loop, name="jzo-load-guard", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._thread_lock:
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.tick()
            if self._stop.wait(self.interval):
                return

    def tick(self, now: float | None = None) -> bool:
        """一次采样判断；返回是否发生了降档。测试可直接驱动，不依赖线程。"""
        guard_busy = getattr(self.gate, "guard_busy", None)
        active = bool(guard_busy()) if callable(guard_busy) else bool(self.gate.busy())
        if not active:
            if self._idle_ticks < self.idle_exit_ticks:
                self._idle_ticks += 1
                if self._idle_ticks >= self.idle_exit_ticks:
                    # 没有需要本机负载保护的任务（空闲或只有云端 MinerU 任务）：
                    # 不采样、不降档；运行时限回用户偏好。
                    self.controller.reset()
            return False
        self._idle_ticks = 0
        sample = self.sampler.sample()
        moment = self.clock() if now is None else float(now)
        lowered = self.controller.observe(
            sample.cpu_percent, sample.mem_available_percent, moment)
        if lowered is None:
            return False
        self.gate.set_limit(lowered)
        logger.warning(
            "[WARN] 系统负载过高（CPU %s，可用内存 %s），解析并发已临时降为 %d；"
            "偏好仍为 %d，空闲后或下次开始解析恢复。",
            _fmt_percent(sample.cpu_percent), _fmt_percent(sample.mem_available_percent),
            lowered, self.controller.requested)
        return True


def _fmt_percent(value: float | None) -> str:
    return "未知" if value is None else "%.0f%%" % float(value)


# 进程内单例：解析入口写入用户偏好，批次列表接口读取运行时状态。
WORKERS = AdaptiveLimit(DEFAULT_WORKERS)


# ---------- Windows 标准库结构 ----------

class _FileTime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_ulong),
                ("dwHighDateTime", ctypes.c_ulong)]


def _filetime_value(value: _FileTime) -> int:
    return (int(value.dwHighDateTime) << 32) | int(value.dwLowDateTime)


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


__all__ = ["AdaptiveLimit", "AdaptiveMonitor", "LoadSample",
           "SystemLoadSampler", "WORKERS"]
