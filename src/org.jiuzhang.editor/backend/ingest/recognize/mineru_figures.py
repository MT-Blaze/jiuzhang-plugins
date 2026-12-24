"""MinerU 整卷配图：优先从上传的原 PDF 按版面 bbox 裁剪，结果包原图只作回退。

参考 JudgePeach/math-question-bank（AGPL-3.0-only，已修改）：
``mathbank/pdf_mineru_source.py`` 的 ``_page_candidate`` 思路——图位只信
「上传原卷 + 已验证版面坐标」，不直接把云端裁好的图片当权威；本实现按九章
算子既有 ``render/pdf`` 子进程裁图能力落地，不引 PyMuPDF。

流程：
1. 版面清单（content_list/middle.json）的图片记录按 (页, 上→下, 左→右) 排序，
   与 ``[插图待补: 图N]`` 占位一一对应，能对上且有路径时改写成 Markdown 图片引用；
2. 题干/选项/解析里的图片引用 → 按版面 bbox 用 ``render.pdf.crop_pdf_boxes``
   从上传原 PDF 裁出 PNG，替换结果包原图；bbox 缺失/越界/裁剪失败时回退原图并记
   ``fallback`` 次数；
3. 每条诊断（cropped/fallback/invalid_bbox/failed/placeholders）写进
   ``route["mineru_figure_crops"]``，占位清单写进 ``route["mineru_figure_slots"]``。
"""

from __future__ import annotations

import re
from typing import Any

from ..render import pdf as page_pdf
from . import whole_anchor

PLACEHOLDER_RE = re.compile(r"\[插图待补\s*[:：]\s*图\s*(\d+)\s*\]")
_IMAGE_REF_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)")
_HTML_IMAGE_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_SKIP_PREFIXES = ("/static/", "asset://", "data:", "http://", "https://")
MAX_CROP_DPIS = 200
DEFAULT_CROP_DPI = 150


def _ref_text(target: Any) -> str:
    return str(target or "").strip()


def _is_relative_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith(_SKIP_PREFIXES)


def solution_refs(text: Any) -> list[str]:
    """解析正文里的相对图片引用（已落盘 / asset / 外链不动）。"""
    body = str(text or "")
    if not body:
        return []
    found = [match.group(1) for match in _IMAGE_REF_RE.finditer(body)]
    found.extend(match.group(1) for match in _HTML_IMAGE_RE.finditer(body))
    return [ref for ref in dict.fromkeys(_ref_text(item) for item in found)
            if _is_relative_ref(ref)]


def sorted_records(layout: Any) -> list[dict[str, Any]]:
    """版面清单 → 稳定顺序的图片记录（按页、上→下、左→右）。"""
    rows: list[dict[str, Any]] = []
    for record in layout if isinstance(layout, list) else []:
        if not isinstance(record, dict):
            continue
        bbox = record.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        try:
            page_idx = int(record.get("page_idx") or 0)
            numbers = [float(value) for value in bbox]
        except (TypeError, ValueError):
            continue
        path = str(record.get("path") or record.get("img_path") or "").strip()
        rows.append({"path": path, "page_idx": page_idx, "bbox": numbers,
                     "raw": record})
    rows.sort(key=lambda item: (item["page_idx"], round(item["bbox"][1], 4),
                                round(item["bbox"][0], 4), item["path"]))
    return rows


def figure_slots(layout: Any) -> list[dict[str, Any]]:
    """版面记录 → ``[{slot:"图1", page:1, page_idx:0, bbox:[…], path:…}]``。"""
    slots: list[dict[str, Any]] = []
    for number, record in enumerate(sorted_records(layout), start=1):
        slots.append({"slot": "图%d" % number, "page": int(record["page_idx"]) + 1,
                      "page_idx": int(record["page_idx"]),
                      "bbox": list(record["bbox"]), "path": record["path"]})
    return slots


def substitute_placeholders(markdown: str, layout: Any,
                            stats: dict[str, Any] | None = None) -> str:
    """``[插图待补: 图N]`` → ``![](版面图片路径)``；对不上编号的原样保留并记数。"""
    text = str(markdown or "")
    if PLACEHOLDER_RE.search(text) is None:
        return text
    records = sorted_records(layout)
    stats = stats if isinstance(stats, dict) else {}

    def replace(match: re.Match[str]) -> str:
        number = int(match.group(1))
        if 1 <= number <= len(records) and records[number - 1]["path"]:
            stats["placeholders_resolved"] = int(stats.get("placeholders_resolved") or 0) + 1
            return "![](%s)" % records[number - 1]["path"]
        stats["placeholders_unmatched"] = int(stats.get("placeholders_unmatched") or 0) + 1
        return match.group(0)

    return PLACEHOLDER_RE.sub(replace, text)


def _valid_box(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    import math

    if any(not math.isfinite(item) for item in numbers):
        return None
    if max(numbers) > 1.0:
        if max(numbers) > 1000.0:
            return None
        numbers = [item / 1000.0 for item in numbers]
    x0, y0, x1, y1 = numbers
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if x0 < 0 or y0 < 0 or x1 > 1 or y1 > 1 or x1 <= x0 or y1 <= y0:
        return None
    if (x1 - x0) * (y1 - y0) > 0.9:
        return None
    return [x0, y0, x1, y1]


class PDFCropSession:
    """一次整卷回填的 PDF 配图裁剪器：缓存、回退计数与诊断。"""

    def __init__(self, pdf_bytes: bytes, layout: Any, package: dict[str, bytes] | None = None,
                 *, dpi: int = DEFAULT_CROP_DPI) -> None:
        self.pdf = bytes(pdf_bytes or b"")
        self.layout = list(layout) if isinstance(layout, list) else []
        self.layout_index = whole_anchor._layout_index(self.layout)
        self.dpi = max(72, min(MAX_CROP_DPIS, int(dpi or DEFAULT_CROP_DPI)))
        self._cache: dict[tuple[int, tuple[float, ...]], bytes] = {}
        self._failed_keys: set[tuple[int, tuple[float, ...]]] = set()
        self._disabled = not self.pdf.startswith(b"%PDF-")
        self.diag: dict[str, Any] = {
            "source": "pdf" if not self._disabled else "package",
            "refs": 0, "cropped": 0, "fallback": 0, "invalid_bbox": 0,
            "failed": 0, "pdf_unavailable": self._disabled,
            "source_images": len(package) if isinstance(package, dict) else 0,
            "layout_records": len(self.layout),
            "placeholders_resolved": 0, "placeholders_unmatched": 0,
        }

    def _record(self, ref: str) -> dict[str, Any] | None:
        record = whole_anchor._layout_record(self.layout_index, ref)
        if not isinstance(record, dict):
            return None
        return record

    def apply(self, package: dict[str, bytes], refs: list[str]) -> dict[str, bytes]:
        """用 PDF 裁图替换 package 里的相对引用字节；失败保留原图并计数。"""
        out = package if isinstance(package, dict) else {}
        wanted: list[tuple[str, dict[str, Any], tuple[int, tuple[float, ...]]]] = []
        queue: list[dict[str, Any]] = []
        for ref in dict.fromkeys(_ref_text(item) for item in refs or [] if _ref_text(item)):
            if not _is_relative_ref(ref):
                continue
            self.diag["refs"] += 1
            record = self._record(ref)
            bbox = _valid_box(record.get("bbox")) if record else None
            if record is None or bbox is None or record.get("page_idx") is None:
                self.diag["fallback"] += 1
                self.diag["invalid_bbox"] += 1
                continue
            try:
                page_idx = int(record["page_idx"])
            except (TypeError, ValueError):
                self.diag["fallback"] += 1
                self.diag["invalid_bbox"] += 1
                continue
            key = (page_idx, tuple(bbox))
            wanted.append((ref, record, key))
            if key in self._cache or key in self._failed_keys or self._disabled:
                continue
            queue.append({"key": "c%d" % len(queue), "page": page_idx + 1,
                          "bbox": bbox, "_key": key})
        if queue:
            crops, warnings = page_pdf.crop_pdf_boxes(self.pdf, [
                {"key": item["key"], "page": item["page"], "bbox": item["bbox"]}
                for item in queue], dpi=self.dpi)
            if not crops and warnings:
                self._disabled = True
                self.diag["pdf_unavailable"] = True
                self.diag["warnings"] = list(warnings)[:6]
            for item in queue:
                data = crops.get(item["key"])
                if data:
                    self._cache[item["_key"]] = data
                else:
                    self._failed_keys.add(item["_key"])
                    self.diag["failed"] += 1
        for ref, record, key in wanted:
            data = self._cache.get(key)
            if not data:
                if key in self._failed_keys or self._disabled:
                    self.diag["fallback"] += 1
                continue
            out[ref] = data
            record_path = str(record.get("path") or "").strip()
            if record_path:
                out[record_path] = data
            self.diag["cropped"] += 1
        return out

    def diagnostics(self, package: dict[str, bytes] | None = None) -> dict[str, Any]:
        result = dict(self.diag)
        if isinstance(package, dict):
            result["source_images"] = len(package)
        return result
