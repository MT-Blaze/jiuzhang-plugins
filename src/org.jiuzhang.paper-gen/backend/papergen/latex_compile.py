"""XeLaTeX 编译：临时目录、-no-shell-escape、两遍、受限打开策略、LRU 缓存与诊断。

改编自 JudgePeach/math-question-bank 的 mathbank/paper_helper.py
``compile_tex_to_pdf``（AGPL-3.0-only，已修改）：保留两遍编译、受限 kpathsea
环境与失败诊断；输出只有数据类/字典与 bytes，不依赖底座内部模块。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from jzo_plugin_sdk.content import latex_diagnostics, latex_preflight

CACHE_MAX = 20
COMPILE_TIMEOUT_SECONDS = 120
PREVIEW_LOCK = threading.BoundedSemaphore(1)
EXPORT_LOCK = threading.BoundedSemaphore(1)
_CACHE_LOCK = threading.Lock()
_CACHE: OrderedDict[str, tuple[bytes | None, str, list[str]]] = OrderedDict()
# 同内容并发只编译一次：键 → 第一个编译者的完成事件。
_INFLIGHT: dict[str, threading.Event] = {}
_EXTRA_DIRS = (
    r"E:\texlive\2026\bin\windows",
    r"C:\texlive\2026\bin\windows",
    r"D:\texlive\2026\bin\windows",
)


def _tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for folder in _EXTRA_DIRS:
        candidate = Path(folder) / (name + (".exe" if os.name == "nt" else ""))
        if candidate.is_file():
            return str(candidate)
    return None


def find_xelatex() -> str | None:
    override = os.environ.get("JZO_XELATEX", "").strip()
    if override and Path(override).is_file():
        return override
    return _tool("xelatex")


def _environment(temp_dir: str, xelatex: str) -> dict[str, str]:
    env = os.environ.copy()
    env["openin_any"] = "p"
    env["openout_any"] = "p"
    env["TEXMFOUTPUT"] = os.path.abspath(temp_dir)
    # xdvipdfmx 在部分 Windows 环境会因系统 TEMP 目录/路径崩溃（driver return code），
    # 统一把子进程的临时目录指到本次编译的 ASCII 临时目录，输出与清理都可控。
    env["TEMP"] = os.path.abspath(temp_dir)
    env["TMP"] = os.path.abspath(temp_dir)
    bin_dir = str(Path(xelatex).parent)
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    return env


_FILE_LINE_ERROR = re.compile(r"^[^()\s]+:\d+:")


def _diagnostic(log_text: str) -> str:
    lines = str(log_text or "").splitlines()
    picked: list[str] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if (stripped.startswith("!") or _FILE_LINE_ERROR.match(stripped)
                or "Missing character:" in line
                or ("Error" in line and not line.startswith("("))
                or "driver return code" in line):
            picked.extend(lines[max(0, index - 2):index + 5])
    if picked:
        return "\n".join(dict.fromkeys(picked))[:6000]
    return log_text[-4000:]


def _missing_glyphs(log_text: str) -> list[str]:
    warnings: list[str] = []
    for line in str(log_text or "").splitlines():
        if "Missing character:" in line:
            warnings.append(line.strip()[:200])
    return list(dict.fromkeys(warnings))[:20]


def _cache_key(tex: str, images: list[Path]) -> str:
    digest = hashlib.sha256()
    digest.update(b"papergen-xelatex-v1||")
    digest.update(tex.encode("utf-8"))
    for path in sorted(images, key=lambda item: item.name):
        digest.update(b"||")
        digest.update(path.name.encode("utf-8"))
        try:
            stat = path.stat()
            digest.update(f":{stat.st_size}:{stat.st_mtime_ns}".encode("ascii"))
        except OSError:
            digest.update(b":missing")
    return digest.hexdigest()


def _cached_hit(key: str) -> dict[str, Any] | None:
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is None:
            return None
        _CACHE.move_to_end(key)
    pdf, log, warnings = hit
    return {"ok": True, "pdf": pdf, "log": log, "warnings": warnings, "cached": True}


def _compile_uncached(key: str, tex_content: str, images: list[Path],
                      xelatex: str, timeout: int,
                      preflight_notes: list[str] | None = None) -> dict[str, Any]:
    notes = list(preflight_notes or [])
    with tempfile.TemporaryDirectory(prefix="jzo-papergen-") as temp_dir:
        root = Path(temp_dir)
        images_dir = root / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        for path in images:
            try:
                shutil.copy2(path, images_dir / path.name)
            except OSError:
                return {
                    "ok": False, "pdf": None, "log": "", "warnings": notes, "cached": False,
                    "error": "配图复制失败：" + path.name,
                }
        (root / "paper.tex").write_text(tex_content, encoding="utf-8")
        cmd = [
            xelatex, "-no-shell-escape", "-interaction=nonstopmode",
            "-halt-on-error", "-file-line-error", "paper.tex",
        ]
        env = _environment(temp_dir, xelatex)
        outputs: list[str] = []
        try:
            first = subprocess.run(
                cmd, cwd=temp_dir, capture_output=True, text=True,
                timeout=timeout, env=env, encoding="utf-8", errors="replace",
            )
            outputs.append((first.stdout or "") + "\n" + (first.stderr or ""))
            if first.returncode != 0:
                log = "\n".join(outputs)
                return {
                    "ok": False, "pdf": None, "log": log, "warnings": notes,
                    "cached": False,
                    "error": "LaTeX 编译失败：" + _diagnostic(log),
                }
            second = subprocess.run(
                cmd, cwd=temp_dir, capture_output=True, text=True,
                timeout=timeout, env=env, encoding="utf-8", errors="replace",
            )
            outputs.append((second.stdout or "") + "\n" + (second.stderr or ""))
            log = "\n".join(outputs)
            pdf_path = root / "paper.pdf"
            if second.returncode != 0 or not pdf_path.is_file() or pdf_path.stat().st_size == 0:
                return {
                    "ok": False, "pdf": None, "log": log,
                    "warnings": notes + _missing_glyphs(log),
                    "cached": False,
                    "error": "LaTeX 第二遍编译失败：" + _diagnostic(log),
                }
            pdf = pdf_path.read_bytes()
            warnings = notes + _missing_glyphs(log)
            with _CACHE_LOCK:
                _CACHE[key] = (pdf, log, warnings)
                _CACHE.move_to_end(key)
                while len(_CACHE) > CACHE_MAX:
                    _CACHE.popitem(last=False)
            return {"ok": True, "pdf": pdf, "log": log, "warnings": warnings, "cached": False}
        except FileNotFoundError:
            return {
                "ok": False, "pdf": None, "log": "", "warnings": notes, "cached": False,
                "error": "无法启动 xelatex（文件不存在）",
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False, "pdf": None, "log": "\n".join(outputs), "warnings": notes,
                "cached": False,
                "error": f"LaTeX 编译超时（单次超过 {timeout} 秒）",
            }
        except Exception as exc:  # noqa: BLE001 - 编译异常必须转成人话返回
            return {
                "ok": False, "pdf": None, "log": "\n".join(outputs), "warnings": notes,
                "cached": False, "error": f"编译过程异常：{exc}",
            }




def compile_tex(tex_content: str, image_paths: list[Path] | None = None, *,
                timeout: int = COMPILE_TIMEOUT_SECONDS) -> dict[str, Any]:
    """返回 ``{ok, pdf, log, error, warnings, cached}``；失败时 ``pdf`` 为 None。

    内存 LRU 缓存命中直接返回；相同内容被多个线程同时请求时只编译一次，
    其余线程等首编完成后读缓存（失败则自行重试）。
    """
    images = [Path(item) for item in (image_paths or []) if Path(item).is_file()]
    xelatex = find_xelatex()
    if not xelatex:
        return {
            "ok": False, "pdf": None, "log": "", "warnings": [], "cached": False,
            "error": "未检测到 xelatex 编译器：请安装 TeX Live / MiKTeX 并确保 xelatex 在 PATH 或 "
                     "E:\\texlive\\2026\\bin\\windows 下。",
        }
    tex_content, preflight_notes = latex_preflight.repair_latex_before_compile(tex_content)
    key = _cache_key(tex_content, images)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            pdf, log, warnings = hit
            return {"ok": True, "pdf": pdf, "log": log, "warnings": warnings, "cached": True}
        event = _INFLIGHT.get(key)
        if event is None:
            event = threading.Event()
            _INFLIGHT[key] = event
            owner = True
        else:
            owner = False
    if not owner:
        event.wait(timeout=timeout * 2 + 10)
        cached = _cached_hit(key)
        if cached is not None:
            return cached
    try:
        result = _compile_uncached(
            key, tex_content, images, xelatex, timeout, preflight_notes)
        if not result.get("ok"):
            result["diagnostic"] = latex_diagnostics.build_local_latex_diagnostic(
                str(result.get("log") or result.get("error") or ""), tex_content)
        return result
    finally:
        if owner:
            with _CACHE_LOCK:
                _INFLIGHT.pop(key, None)
            event.set()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


__all__ = [
    "EXPORT_LOCK",
    "PREVIEW_LOCK",
    "clear_cache",
    "compile_tex",
    "find_xelatex",
]
