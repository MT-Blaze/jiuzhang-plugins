"""PDFium 子进程入口：只干一件事，把结果写成 JSON，崩了就让进程死。

由 `pdf_isolation.run_pdf_job` 以 `python pdf_worker.py <包名> <backend目录> <job.json>`
启动。这里刻意**不 import 插件包的 __init__**（那会把整条 API 路由都拉起来）：
只装配一个同名的空包，按正常 import 规则加载 `ingest.render.pdf_jobs`，
子进程启动快，崩溃面也小。
"""

from __future__ import annotations

import importlib
import json
import sys
import types
from pathlib import Path
from typing import Any


def _install_package(name: str, root: str) -> None:
    """按动态包名装配空包：后端在运行时叫 jzo_plugin_backend_<id>，不能写死。"""
    package = types.ModuleType(name)
    package.__path__ = [root]
    package.__package__ = name
    package.__file__ = str(Path(root) / "__init__.py")
    sys.modules[name] = package


def _marker(path: str):
    """把「现在在哪一页、哪一步」写进进度文件：崩了主进程好报页码。"""
    target = Path(path)

    def mark(page: int, phase: str) -> None:
        try:
            target.write_text(json.dumps({"page": int(page), "phase": str(phase)}),
                              encoding="utf-8")
        except OSError:
            pass

    return mark


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        sys.stderr.write("用法：pdf_worker.py <包名> <backend目录> <job.json>\n")
        return 2
    package_name, backend_root, job_path = argv[1], argv[2], argv[3]
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    data = Path(job["data"]).read_bytes()
    out_dir = Path(job["out_dir"])
    progress = _marker(str(job.get("progress") or ""))
    _install_package(package_name, backend_root)
    jobs = importlib.import_module(package_name + ".ingest.render.pdf_jobs")
    operation = str(job.get("op") or "")
    if operation == "pages":
        payload = jobs.render_pages_raw(data, out_dir, progress)
    elif operation == "text_health":
        payload = jobs.text_health_raw(data)
    elif operation == "page_lines":
        payload = jobs.page_lines_raw(data)
    elif operation == "crop":
        payload = jobs.crop_regions_raw(data, list(job.get("page_images") or []),
                                        out_dir, int(job.get("dpi") or 300), progress)
    elif operation == "crop_boxes":
        payload = jobs.crop_boxes_raw(data, list(job.get("boxes") or []),
                                      out_dir, int(job.get("dpi") or 150), progress)
    elif operation == "page_fingerprints":
        payload = jobs.page_fingerprints_raw(data, list(job.get("pages") or []) or None,
                                             int(job.get("max_pages") or 80), progress)
    elif operation == "page_pngs":
        payload = jobs.page_pngs_raw(data, list(job.get("pages") or []), out_dir,
                                     int(job.get("dpi") or 200), progress)
    elif operation == "normalize_ocr":
        payload = jobs.normalize_for_ocr_raw(data, out_dir,
                                             int(job.get("dpi") or 200), progress)
    elif operation == "page_count":
        payload = jobs.page_count_raw(data)
    elif operation == "page_digest":
        payload = jobs.page_digest_raw(data, int(job.get("page") or 0), progress)
    elif operation == "split":
        payload = jobs.split_pdf_raw(data, out_dir,
                                     int(job.get("max_pages") or 200),
                                     int(job.get("max_bytes") or 200 * 1024 * 1024))
    else:
        sys.stderr.write("不认识的 PDF 子进程任务：" + operation + "\n")
        return 2
    Path(job["result"]).write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))