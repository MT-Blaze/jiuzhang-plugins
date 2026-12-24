"""PDFium 子进程隔离：渲染/抽取在独立进程里跑，崩了只死这一格。

PDFium 是原生库，遇到病态 PDF 会以访问违例/断点（如 `0x80000003`）直接
结束进程，Python 层既没有异常也没有堆栈。所以凡是会进 PDFium 的活（逐页
渲染、文本层体检、行坐标、按框裁图）一律交给 `pdf_worker` 子进程，主进程
只收结果；子进程非 0 退出、被信号打断或超时，都翻成 `PdfCrash` 交给调用方
记账号，绝不让服务端跟着陪葬。

崩溃现场尽量留全：退出码、stderr 尾段、崩在哪一页，以及（Windows 上）
Application 事件日志里的异常码/故障偏移。拿不到就写「未取到」，不编。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# 插件后端按动态包名装载（jzo_plugin_backend_<id>），子进程要按同一个名字
# 重新装配包：从本文件所在层级反推根包名与 backend 目录。
PACKAGE_NAME = __name__.rsplit(".", 3)[0]
BACKEND_ROOT = Path(__file__).resolve().parents[2]
WORKER_SCRIPT = Path(__file__).with_name("pdf_worker.py")

# 单次子进程的耐心上限：整本 200 页 200dpi 渲染 / 19 块 300dpi 裁图都够用；
# 超时按「崩溃」同款口径记账，绝不无限等。
JOB_TIMEOUTS = {"pages": 900, "text_health": 300, "page_lines": 300, "crop": 600,
                "crop_boxes": 300, "page_fingerprints": 300,
                "page_pngs": 900, "page_count": 120, "page_digest": 120,
                "split": 1200, "normalize_ocr": 900}

_OP_LABELS = {
    "pages": "渲染原卷页图",
    "text_health": "抽取 PDF 文本层",
    "page_lines": "读取 PDF 文字行",
    "crop": "从原卷裁题图",
    "crop_boxes": "按版面框从原卷裁图",
    "page_fingerprints": "比对原卷页面指纹",
    "page_pngs": "渲染 OCR 页图",
    "page_count": "读取原卷页数",
    "page_digest": "读取 PDF 文字层",
    "split": "拆分原卷 PDF",
    "normalize_ocr": "规范化原卷页面",
}

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_EVENT_QUERY = ("*[System[(EventID=1000) and "
                "TimeCreated[timediff(@SystemTime) <= 300000]]]")
_EVENT_LABELS = {
    "module": ("故障模块名称", "错误模块名称", "Faulting module name"),
    "exception_code": ("异常代码", "Exception code"),
    "fault_offset": ("故障偏移地址", "错误偏移量", "Fault offset"),
}


class PdfCrash(Exception):
    """PDFium 子进程没能交出结果：原生崩溃、被信号打断、超时或输出坏掉。"""

    def __init__(self, operation: str, returncode: int | None = None, *,
                 timed_out: bool = False, stderr: str = "", page_no: int = 0,
                 event: dict[str, str] | None = None,
                 message: str = "") -> None:
        self.operation = str(operation)
        self.returncode = returncode
        self.timed_out = bool(timed_out)
        self.stderr = str(stderr or "")
        self.page_no = int(page_no or 0)
        self.event = dict(event or {})
        super().__init__(message or self.note())

    @property
    def exit_text(self) -> str:
        if self.returncode is None:
            return "未取到退出码"
        code = int(self.returncode)
        if code < 0:
            return "被信号 %d 打断" % -code
        return "%d（0x%08X）" % (code, code & 0xFFFFFFFF)

    def note(self) -> str:
        """一行人话：进 route.failures 的 reason，界面直接看得懂。"""
        label = _OP_LABELS.get(self.operation, self.operation)
        if self.timed_out:
            why = "子进程超时"
        else:
            why = "子进程退出码 " + self.exit_text
        return "pdfium 崩了，这一页抽不出文字（%s，%s）" % (label, why)

    def detail(self) -> str:
        """完整现场：退出码、页号、stderr 尾段与事件日志异常码/偏移。"""
        where = ("第 %d 页" % self.page_no) if self.page_no else "整份文件"
        lines = [
            "PDFium 子进程崩溃：操作=%s；位置=%s；退出码=%s"
            % (_OP_LABELS.get(self.operation, self.operation), where,
               "超时" if self.timed_out else self.exit_text),
        ]
        if self.stderr:
            lines.append("stderr 尾段：" + self.stderr.strip()[-2000:])
        if self.event:
            parts = []
            if self.event.get("exception_code"):
                parts.append("异常代码=" + self.event["exception_code"])
            if self.event.get("fault_offset"):
                parts.append("故障偏移=" + self.event["fault_offset"])
            if self.event.get("module"):
                parts.append("故障模块=" + self.event["module"])
            if parts:
                lines.append("Windows 事件日志：" + "；".join(parts))
        else:
            lines.append("Windows 事件日志：未取到（仅凭子进程退出码记账）")
        lines.append("已把这一页/这份文件标记为 pdf_crash，其余文件继续处理。")
        return "\n".join(lines)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": "pdf_crash",
            "operation": self.operation,
            "returncode": self.returncode,
            "timed_out": self.timed_out,
            "page_no": self.page_no,
            "event": dict(self.event),
        }


class PdfJobResult:
    """子进程交回的结果与它的临时目录；PNG 按需逐个读，不整包进内存。"""

    def __init__(self, payload: dict[str, Any], folder: str) -> None:
        self.payload = payload
        self.folder = folder

    def blob(self, item: dict[str, Any], key: str = "png") -> bytes:
        name = str((item or {}).get(key) or "")
        if not name:
            raise PdfCrash("blob", message="子进程没交回图片文件名")
        return (Path(self.folder) / name).read_bytes()

    def close(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def __enter__(self) -> "PdfJobResult":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def _worker_env() -> dict[str, str]:
    """子进程沿用同一个解释器与模块搜索路径（jzo_plugin_sdk 也要找得到）。"""
    env = os.environ.copy()
    # sys.path 里的空串代表当前目录（jzo_plugin_sdk 就靠它找到），必须落成绝对路径。
    paths = [os.path.abspath(item) if item else os.getcwd() for item in sys.path]
    existing = env.get("PYTHONPATH", "")
    if existing:
        paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _execute(command: list[str], timeout: float) -> tuple[int, str]:
    """跑一次 worker：返回 (退出码, stderr 文本)；超时/起不来都翻成 PdfCrash。"""
    try:
        completed = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, env=_worker_env(), check=False,
            creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise PdfCrash("worker", timed_out=True,
                       stderr="子进程超过 %d 秒没有收口" % int(timeout))
    except OSError as error:
        raise PdfCrash("worker", stderr="子进程起不来：" + str(error))
    raw = completed.stderr or b""
    return int(completed.returncode), raw.decode("utf-8", "replace")


def _read_page(path: str) -> int:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return max(0, int(data.get("page") or 0))
    except (OSError, ValueError, TypeError):
        return 0


def _event_field(text: str, names: tuple[str, ...]) -> str:
    for name in names:
        hit = re.search(re.escape(name) + r"\s*[:：]\s*([^\r\n]+)", text)
        if hit:
            return hit.group(1).strip()[:120]
    return ""


def parse_event_text(text: str) -> dict[str, str]:
    """从一条 Application Error 的文本里取异常码/偏移/模块；取不到给空串。"""
    body = str(text or "")
    if "pdfium" not in body.lower():
        return {}
    found = {key: _event_field(body, names) for key, names in _EVENT_LABELS.items()}
    return {key: value for key, value in found.items() if value}


def windows_crash_event(attempts: int = 3, pause: float = 0.4) -> dict[str, str]:
    """在 Windows 事件日志里找最近 5 分钟的 Application Error 1000 记录。

    只在子进程已经崩了之后调用；事件写入可能晚一拍，所以最多试三次。
    非 Windows、没有 wevtutil、查询失败都安静返回空表——退出码仍是硬证据。
    """
    if os.name != "nt":
        return {}
    for attempt in range(max(1, attempts)):
        try:
            completed = subprocess.run(
                ["wevtutil", "qe", "Application", "/q:" + _EVENT_QUERY,
                 "/f:text", "/c:8"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
                check=False, creationflags=_NO_WINDOW)
            raw = completed.stdout or b""
        except (OSError, subprocess.SubprocessError):
            return {}
        # wevtutil 的输出编码跟系统区域走（中文 Windows 常是 GBK）：多试几种，
        # 有一种能读出「异常代码」就够用；都读不出只丢事件日志，退出码照记。
        try:
            from locale import getpreferredencoding

            encodings = ["utf-8", getpreferredencoding(False) or "mbcs", "mbcs"]
        except (ImportError, ValueError):
            encodings = ["utf-8", "mbcs"]
        parsed: dict[str, str] = {}
        for encoding in encodings:
            try:
                parsed = parse_event_text(raw.decode(encoding, "replace"))
            except LookupError:
                continue
            if parsed:
                return parsed
        if attempt + 1 < attempts:
            try:
                import time

                time.sleep(pause)
            except OSError:
                return {}
    return {}


def _crash_detail(operation: str, returncode: int | None, *, timed_out: bool,
                  stderr: str, page_no: int) -> PdfCrash:
    event = {}
    if not timed_out and (returncode or 0) != 0:
        event = windows_crash_event()
    crash = PdfCrash(operation, returncode, timed_out=timed_out,
                     stderr=stderr, page_no=page_no, event=event)
    logger.error("%s\n%s", crash.note(), crash.detail())
    return crash


def run_pdf_job(operation: str, data: bytes, *, page_images: Any = None,
                dpi: int | None = None, extra: dict[str, Any] | None = None,
                timeout: float | None = None) -> PdfJobResult:
    """把一次 PDFium 活交给子进程跑；结果拿在手里，临时目录由调用方关。

    extra 是给具体操作加的参数（页码、页码清单等），只往任务文件里加键；
    核心键（op/data/out_dir/progress/result）仍由本函数说了算，谁也覆盖不了。
    """
    limit = float(timeout or JOB_TIMEOUTS.get(operation, 600))
    folder = tempfile.mkdtemp(prefix="jz-pdf-job-")
    keep = False
    try:
        job_path = os.path.join(folder, "job.json")
        result_path = os.path.join(folder, "result.json")
        progress_path = os.path.join(folder, "progress.json")
        job: dict[str, Any] = dict(extra or {})
        job.update({
            "op": str(operation),
            "data": os.path.join(folder, "input.bin"),
            "out_dir": folder,
            "progress": progress_path,
            "result": result_path,
        })
        Path(job["data"]).write_bytes(data or b"")
        if page_images is not None:
            job["page_images"] = page_images
        if dpi is not None:
            job["dpi"] = int(dpi)
        Path(job_path).write_text(
            json.dumps(job, ensure_ascii=False), encoding="utf-8")
        command = [sys.executable, str(WORKER_SCRIPT), PACKAGE_NAME,
                   str(BACKEND_ROOT), job_path]
        try:
            returncode, stderr = _execute(command, limit)
        except PdfCrash as crash:
            # _execute 只认得「worker 起不来/超时」，具体是哪件活由这里补上。
            crash.operation = str(operation)
            logger.error("%s\n%s", crash.note(), crash.detail())
            raise
        if returncode != 0 or not os.path.isfile(result_path):
            raise _crash_detail(operation, returncode, timed_out=False,
                                stderr=stderr, page_no=_read_page(progress_path))
        try:
            payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise _crash_detail(operation, returncode, timed_out=False,
                                stderr="结果文件读不出来：%s；%s" % (error, stderr),
                                page_no=_read_page(progress_path))
        if not isinstance(payload, dict) or payload.get("error"):
            raise _crash_detail(operation, returncode, timed_out=False,
                                stderr="子进程交回失败：%s" % (payload or {}),
                                page_no=_read_page(progress_path))
        result = PdfJobResult(payload, folder)
        keep = True
        return result
    finally:
        if not keep:
            shutil.rmtree(folder, ignore_errors=True)


__all__ = ["PdfCrash", "PdfJobResult", "parse_event_text", "run_pdf_job",
           "windows_crash_event"]