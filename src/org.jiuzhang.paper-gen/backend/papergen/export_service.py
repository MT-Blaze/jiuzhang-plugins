"""导出编排：学生版 / 解析版 / 答案原位版 / 集中答案版 / 答题卡 / TeX 包 / PDF / Word / 打包。

参考 JudgePeach/math-question-bank 的 paper_export_api.py 与 paper_helper.py
（AGPL-3.0-only，已修改）：保留多个导出口的产物组织（tex+images zip、合并 PDF 包）；
编译缓存、并发闸与失败诊断由本插件 ``latex_compile`` 承担。
"""

from __future__ import annotations

import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any

from . import answer_sheet, latex_compile, runtime
from . import latex_content as content
from . import latex_gen, normalize, word_export


class ExportError(ValueError):
    def __init__(self, message: str, *, diagnostic: str = "", log: str = "") -> None:
        super().__init__(message)
        self.diagnostic = diagnostic
        self.log = log


def safe_filename(title: str, suffix: str) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", str(title or "试卷")).strip(" ._")[:60]
    cleaned = cleaned or "试卷"
    return f"{cleaned}{suffix}"


def _collector() -> content.FigureCollector:
    return content.FigureCollector(runtime.uploads_dir())


def prepare_export(payload: Any) -> dict[str, Any]:
    try:
        normalized = normalize.normalize_paper_payload(payload)
    except ValueError as exc:
        raise ExportError(str(exc)) from exc
    uploads = runtime.uploads_dir()
    if not uploads.exists():
        uploads.mkdir(parents=True, exist_ok=True)
    return normalized


def build_sources(payload: dict[str, Any], *, with_sheet: bool | None = None) -> dict[str, Any]:
    collector = _collector()
    config = payload["config"]
    student_tex = latex_gen.build_document(payload, mode="student", collector=collector)
    answers_tex = latex_gen.build_document(payload, mode="answers", collector=collector)
    sheet_enabled = config["components"]["answer_sheet"]["enabled"]
    if with_sheet is not None:
        sheet_enabled = with_sheet
    sheet_tex = answer_sheet.build_answer_sheet(payload, collector=collector) if sheet_enabled else ""
    return {
        "student": student_tex,
        "answers": answers_tex,
        "sheet": sheet_tex,
        "collector": collector,
        "images": collector.paths(),
    }


def compile_preview(payload: dict[str, Any], target: str = "student") -> dict[str, Any]:
    payload = prepare_export(payload)
    collector = _collector()
    if target == "sheet":
        tex = answer_sheet.build_answer_sheet(payload, collector=collector)
    elif target == "answers":
        tex = latex_gen.build_document(payload, mode="answers", collector=collector)
    elif target in ("explain", "inplace", "student"):
        tex = latex_gen.build_document(payload, mode=target, collector=collector)
    else:
        raise ExportError("未知预览目标：" + str(target)[:20])
    result = latex_compile.compile_tex(tex, collector.paths())
    if not result["ok"]:
        raise ExportError(result.get("error") or "LaTeX 编译失败",
                          diagnostic=result.get("error") or "", log=result.get("log") or "")
    from . import preview_store

    published = preview_store.publish(result["pdf"], target)
    return {
        **published,
        "target": target,
        "warnings": result.get("warnings") or [],
        "cached": bool(result.get("cached")),
        "image_count": len(collector.paths()),
    }


def _zip_bytes(entries: list[tuple[str, bytes | Path]]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in entries:
            if isinstance(value, Path):
                archive.write(value, arcname=name)
            else:
                archive.writestr(name, value)
    return buffer.getvalue()


def export_tex_zip(payload: dict[str, Any], *, with_sheet: bool | None = None) -> dict[str, Any]:
    payload = prepare_export(payload)
    sources = build_sources(payload, with_sheet=with_sheet)
    entries: list[tuple[str, bytes | Path]] = [
        ("试卷正文.tex", sources["student"].encode("utf-8")),
        ("参考答案与解析.tex", sources["answers"].encode("utf-8")),
    ]
    if sources["sheet"]:
        entries.append(("答题卡.tex", sources["sheet"].encode("utf-8")))
    entries.append(("README.txt", (
        "本包由九章算子「组卷排版」导出。\n"
        "编译：xelatex 试卷正文.tex（连续编译两遍以解析总页数）；解析版与答题卡同理。\n"
        "配图位于 images/ 目录，请保持相对位置不变。\n"
    ).encode("utf-8")))
    for path in sources["images"]:
        entries.append((f"images/{path.name}", path))
    return {
        "ok": True,
        "filename": safe_filename(payload["title"], "_TeX源码包.zip"),
        "content_type": "application/zip",
        "data": _zip_bytes(entries),
        "notice": "",
        "warnings": [],
    }


def _compile_or_raise(tex: str, images: list[Path], label: str) -> dict[str, Any]:
    result = latex_compile.compile_tex(tex, images)
    if not result["ok"]:
        raise ExportError(f"{label} 编译失败：{result.get('error') or '未知错误'}",
                          diagnostic=result.get("error") or "", log=result.get("log") or "")
    return result


def export_pdf(payload: dict[str, Any], target: str) -> dict[str, Any]:
    payload = prepare_export(payload)
    collector = _collector()
    if target in ("sheet", "sheet_pdf"):
        tex = answer_sheet.build_answer_sheet(payload, collector=collector)
        label, suffix = "答题卡", "_答题卡.pdf"
    else:
        mode = {"student_pdf": "student", "explain_pdf": "explain",
                "inplace_pdf": "inplace", "answers_pdf": "answers",
                "pdf": "student"}.get(target, "student")
        tex = latex_gen.build_document(payload, mode=mode, collector=collector)
        labels = {"student": ("学生版", "_学生版.pdf"), "explain": ("解析版", "_解析版.pdf"),
                  "inplace": ("答案原位版", "_答案原位版.pdf"),
                  "answers": ("集中答案版", "_集中答案版.pdf")}
        label, suffix = labels[mode]
    result = _compile_or_raise(tex, collector.paths(), label)
    return {
        "ok": True,
        "filename": safe_filename(payload["title"], suffix),
        "content_type": "application/pdf",
        "data": result["pdf"],
        "notice": "",
        "warnings": result.get("warnings") or [],
    }


def export_word(payload: dict[str, Any], *, include_answers: bool = False) -> dict[str, Any]:
    payload = prepare_export(payload)
    result = word_export.build_word_document(payload, include_answers=include_answers)
    suffix = "_解析版.docx" if include_answers else "_学生版.docx"
    return {
        "ok": True,
        "filename": safe_filename(payload["title"], suffix),
        "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "data": result["docx"],
        "notice": result.get("notice") or "",
        "warnings": [],
        "engine": result.get("engine") or "",
    }


def export_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    payload = prepare_export(payload)
    sources = build_sources(payload)
    images = sources["images"]
    entries: list[tuple[str, bytes | Path]] = [
        ("试卷正文.tex", sources["student"].encode("utf-8")),
        ("参考答案与解析.tex", sources["answers"].encode("utf-8")),
    ]
    if sources["sheet"]:
        entries.append(("答题卡.tex", sources["sheet"].encode("utf-8")))
    entries.append(("README.txt", (
        "本包由九章算子「组卷排版」一键打包：含 LaTeX 源码、配图与已编译 PDF。\n"
        "如需重新编译，请用 xelatex 连续编译两遍。\n"
    ).encode("utf-8")))
    jobs: list[tuple[str, str, str]] = [
        ("试卷正文", sources["student"], "试卷正文.pdf"),
        ("参考答案与解析", sources["answers"], "参考答案与解析.pdf"),
    ]
    if sources["sheet"]:
        jobs.append(("答题卡", sources["sheet"], "答题卡.pdf"))
    if len(jobs) == 1:
        compiled = [_compile_or_raise(jobs[0][1], images, jobs[0][0])]
    else:
        # 三份卷面各自在独立临时目录编译；并行把 XeLaTeX 等待时间摊平。
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(_compile_or_raise, tex, images, label)
                       for label, tex, _name in jobs]
            compiled = [future.result() for future in futures]
    warnings: list[str] = []
    for (_label, _tex, filename), result in zip(jobs, compiled):
        entries.append((filename, result["pdf"]))
        warnings.extend(result.get("warnings") or [])
    warnings = list(dict.fromkeys(warnings))
    word_result = word_export.build_word_document(payload, include_answers=False)
    entries.append(("学生版.docx", word_result["docx"]))
    entries.append(("解析版.docx", word_export.build_word_document(
        payload, include_answers=True)["docx"]))
    for path in images:
        entries.append((f"images/{path.name}", path))
    notice = word_result.get("notice") or ""
    return {
        "ok": True,
        "filename": safe_filename(payload["title"], "_全套归档.zip"),
        "content_type": "application/zip",
        "data": _zip_bytes(entries),
        "notice": notice,
        "warnings": list(dict.fromkeys(warnings)),
    }


def export_target(payload: Any, target: Any) -> dict[str, Any]:
    name = str(target or "").strip()
    if name in ("student_pdf", "explain_pdf", "inplace_pdf", "answers_pdf", "sheet_pdf", "pdf"):
        return export_pdf(payload, name)
    if name == "tex":
        return export_tex_zip(payload)
    if name == "word":
        return export_word(payload, include_answers=False)
    if name == "word_answers":
        return export_word(payload, include_answers=True)
    if name == "bundle":
        return export_bundle(payload)
    raise ExportError("未知导出项：" + name[:30])


__all__ = [
    "ExportError",
    "build_sources",
    "compile_preview",
    "export_target",
    "safe_filename",
]
