"""MinerU 结果包原件绑定校验：``_origin.pdf`` 与我们上传的原始 PDF 逐页比对。

参考 JudgePeach/math-question-bank（AGPL-3.0-only，已修改）：
``mathbank/pdf_mineru_source.py`` 的 ``_member(archive, "_origin.pdf", …)``
与 ``_same_pixels`` 思路——不直接信任云端结果包，先用结果包里的原件副本
证明它确实来自我们上传的原卷。本实现不用 PyMuPDF(fitz)，改用现有
``render/pdf`` 子进程（pypdfium2）出 72 dpi 灰度网格指纹，在 Python 里算
带容忍度的像素差。

容忍口径（写清并测试）：
- 每页渲染 72 dpi 灰度，缩到固定 48 列（高度按页宽比、封顶 96 行）；
- 页面宽高像素差 ≤ 2 且网格尺寸一致才算同版式；
- 单页逐像素差 ``|a-b|`` 的均值 ≤ ``MAX_MEAN_DIFF``（8/255 ≈ 3.1%），
  且差值 > ``PIXEL_DELTA``（32）的像素占比 ≤ ``MAX_DIFF_RATIO``（6%）；
- 页数不一致、任一页超阈值 → 结果包不可信（``ok=False``）；
- 结果包没有 ``_origin.pdf`` → 记 warning 降级跳过（``ok=True``），不拖垮正常任务；
- 只比对前 ``MAX_ORIGIN_PAGES``（80）页，页数仍按全量对齐。

失败/缺失都是诊断：调用方在整卷路径显性失败记账，绝不静默拼进题目。
"""

from __future__ import annotations

from typing import Any

from ..render import pdf as page_pdf

MAX_ORIGIN_PAGES = 80
MAX_MEAN_DIFF = 8.0
MAX_DIFF_RATIO = 0.06
PIXEL_DELTA = 32
WIDTH_TOLERANCE = 2


class OriginMismatch(Exception):
    """结果包原件与上传原卷对不上（页数/像素）；整卷路径必须显性失败。"""


def compare_fingerprints(source: dict[str, Any], origin: dict[str, Any],
                         *, max_pages: int = MAX_ORIGIN_PAGES) -> dict[str, Any]:
    """两份页指纹 → 比对结论（纯数据，不碰网络/磁盘）。"""
    source_pages = [row for row in source.get("pages") or [] if isinstance(row, dict)]
    origin_pages = [row for row in origin.get("pages") or [] if isinstance(row, dict)]
    total_source = int(source.get("total_pages") or len(source_pages))
    total_origin = int(origin.get("total_pages") or len(origin_pages))
    if total_source != total_origin:
        return {
            "ok": False, "status": "page_count_mismatch",
            "pages_compared": 0, "max_pages": int(max_pages),
            "source_pages": total_source, "origin_pages": total_origin,
            "mean_diff": None, "diff_ratio": None,
            "reason": "原件页数不一致（上传 %d 页 / 结果包 %d 页）"
                      % (total_source, total_origin),
        }
    limit = min(len(source_pages), len(origin_pages), max(1, int(max_pages)))
    if limit <= 0 or total_source <= 0:
        return {
            "ok": False, "status": "empty", "pages_compared": 0,
            "max_pages": int(max_pages), "source_pages": total_source,
            "origin_pages": total_origin, "mean_diff": None, "diff_ratio": None,
            "reason": "没有可比对的原卷页面",
        }
    worst_mean = 0.0
    worst_ratio = 0.0
    worst_page = 0
    failing: list[int] = []
    for position in range(limit):
        left, right = source_pages[position], origin_pages[position]
        page_no = int(left.get("page") or position + 1)
        if (abs(int(left.get("width") or 0) - int(right.get("width") or 0))
                > WIDTH_TOLERANCE
                or abs(int(left.get("height") or 0) - int(right.get("height") or 0))
                > WIDTH_TOLERANCE):
            failing.append(page_no)
            worst_mean = 255.0
            worst_ratio = 1.0
            worst_page = worst_page or page_no
            continue
        a = bytes(left.get("values") or b"")
        b = bytes(right.get("values") or b"")
        if (not a or len(a) != len(b)
                or int(left.get("grid_w") or 0) != int(right.get("grid_w") or 0)
                or int(left.get("grid_h") or 0) != int(right.get("grid_h") or 0)):
            failing.append(page_no)
            worst_mean = 255.0
            worst_ratio = 1.0
            worst_page = worst_page or page_no
            continue
        total_diff = 0
        changed = 0
        for value_a, value_b in zip(a, b):
            delta = abs(value_a - value_b)
            total_diff += delta
            if delta > PIXEL_DELTA:
                changed += 1
        mean_diff = total_diff / float(len(a))
        ratio = changed / float(len(a))
        if mean_diff > worst_mean or (mean_diff == worst_mean and ratio > worst_ratio):
            worst_mean = mean_diff
            worst_ratio = ratio
            worst_page = page_no
        if mean_diff > MAX_MEAN_DIFF or ratio > MAX_DIFF_RATIO:
            failing.append(page_no)
    ok = not failing
    if ok:
        reason = ""
        status = "matched"
    else:
        status = "mismatch"
        reason = ("原件像素比对未通过：第 %s 页不一致（最大灰度均差 %.1f，超阈像素占比 %.1f%%）"
                  % ("、".join(str(no) for no in failing[:8]),
                     worst_mean, worst_ratio * 100.0))
    return {
        "ok": ok, "status": status, "pages_compared": limit,
        "max_pages": int(max_pages), "source_pages": total_source,
        "origin_pages": total_origin, "failing_pages": failing[:20],
        "worst_page": worst_page, "mean_diff": round(worst_mean, 3),
        "diff_ratio": round(worst_ratio, 4), "thresholds": {
            "max_mean_diff": MAX_MEAN_DIFF, "max_diff_ratio": MAX_DIFF_RATIO,
            "pixel_delta": PIXEL_DELTA, "dpi": 72,
            "width_tolerance": WIDTH_TOLERANCE},
        "reason": reason,
    }


def skipped(status: str, reason: str, *, warning: str = "") -> dict[str, Any]:
    return {"ok": True, "status": status, "pages_compared": 0,
            "max_pages": MAX_ORIGIN_PAGES, "mean_diff": None,
            "diff_ratio": None, "reason": reason, "warning": warning or reason}


def validate_outcome_origin(outcome: Any, source_pdf: bytes, *,
                            max_pages: int = MAX_ORIGIN_PAGES) -> dict[str, Any]:
    """结果包 ↔ 上传原卷：返回可落 route 的 ``mineru_bundle_validation`` 结论。"""
    data = outcome if isinstance(outcome, dict) else {}
    source = bytes(source_pdf or b"")
    if not source.startswith(b"%PDF"):
        return skipped("skipped", "源文件不是 PDF，不做原件绑定比对")
    if not data.get("ok"):
        return skipped("skipped", "结果包未成功下载，跳过原件绑定比对")
    origin_status = str(data.get("origin_status") or "")
    origin_bytes = data.get("origin_pdf")
    origin_error = str(data.get("origin_error") or "")
    if origin_status == "invalid" or origin_error:
        return {
            "ok": False, "status": "invalid",
            "pages_compared": 0, "max_pages": int(max_pages),
            "mean_diff": None, "diff_ratio": None,
            "reason": "结果包原件副本无效：" + (origin_error or "格式不符合要求"),
        }
    if not origin_bytes:
        return skipped("missing",
                       "结果包未含 _origin.pdf，已降级跳过原件绑定比对",
                       warning="MinerU 结果包没有 _origin.pdf，原件绑定比对已跳过")
    if getattr(page_pdf, "_pdfium", None) is None:
        return skipped("unavailable",
                       "PDF 渲染器不可用，已跳过原件绑定比对",
                       warning="PDF 渲染器不可用，MinerU 原件绑定比对已跳过")
    try:
        source_fp, source_warnings = page_pdf.pdf_page_fingerprints(
            source, max_pages=int(max_pages))
        origin_fp, origin_warnings = page_pdf.pdf_page_fingerprints(
            bytes(origin_bytes), max_pages=int(max_pages))
    except Exception as exc:  # noqa: BLE001 - 渲染崩溃按不可信处理，绝不静默放行
        return {
            "ok": False, "status": "error", "pages_compared": 0,
            "max_pages": int(max_pages), "mean_diff": None, "diff_ratio": None,
            "reason": "原件绑定比对失败：%s" % str(exc)[:200],
        }
    if not origin_fp.get("pages") or not source_fp.get("pages"):
        detail = "；".join([*source_warnings, *origin_warnings])[:300]
        return {
            "ok": False, "status": "error", "pages_compared": 0,
            "max_pages": int(max_pages), "mean_diff": None, "diff_ratio": None,
            "reason": "无法渲染原卷页面做原件绑定比对" + (("：" + detail) if detail else ""),
        }
    result = compare_fingerprints(source_fp, origin_fp, max_pages=max_pages)
    warnings = [text for text in [*source_warnings, *origin_warnings] if str(text)]
    if warnings:
        result["warnings"] = warnings[:8]
    return result
