"""MinerU 插图坐标仲裁索引（content_list 块 + stage 映射 → figure_layout）。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/figure_repair.py::build_figure_layout`` 与 ``_page_geometry``。
改动范围：拆出独立模块；坐标归一化与页几何算法原样保留；映射表允许直接传
九章结果包的 ``{相对路径: 相对路径}``，由 ``asset_name`` 统一取 basename 对齐。
"""

from __future__ import annotations

from .figure_common import (FALLBACK_UNIT, FIGURE_BLOCK_TYPES, NOISE_BLOCK_TYPES,
                            asset_name)


def _norm_bbox(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in value)
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _norm_page(item):
    for key in ("page_idx", "page_no", "page"):
        value = item.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if value >= 0:
            return int(value)
    return None


def _page_geometry(blocks):
    """逐页坐标基准：行高中位数（容差按它折算）+ 正文列宽 + 双栏迹象。"""
    buckets = {}
    for block in blocks:
        if (block["bbox"] is None or block["page"] is None
                or block["type"] in NOISE_BLOCK_TYPES):
            continue
        buckets.setdefault(block["page"], []).append(block)
    geo = {}
    for page, items in buckets.items():
        texts = [item for item in items
                 if item["type"] not in FIGURE_BLOCK_TYPES and item["text"].strip()]
        pool = texts or items
        heights = sorted(block["bbox"][3] - block["bbox"][1] for block in pool)
        unit = heights[len(heights) // 2] or FALLBACK_UNIT
        x0 = min(block["bbox"][0] for block in pool)
        x1 = max(block["bbox"][2] for block in pool)
        mid = (x0 + x1) / 2.0
        left = sum(1 for block in texts if block["bbox"][2] <= mid)
        right = sum(1 for block in texts if block["bbox"][0] >= mid)
        geo[page] = {"unit": unit, "x0": x0, "x1": x1,
                     "two_col": left >= 4 and right >= 4}
    return geo


def build_figure_layout(content_blocks, staged_mapping):
    """把结构化清单 + 图片映射编译成坐标仲裁索引；无可用坐标返回 ``None``。"""
    if not isinstance(content_blocks, list) or not content_blocks:
        return None
    mapping = {}
    for key, url in (staged_mapping or {}).items():
        asset = asset_name(url)
        if asset:
            mapping[asset_name(key)] = asset
    blocks = []
    figures = {}
    for index, item in enumerate(content_blocks):
        if not isinstance(item, dict):
            continue
        btype = str(item.get("type") or "")
        bbox = _norm_bbox(item.get("bbox"))
        page = _norm_page(item)
        raw = str(item.get("img_path") or item.get("image_path") or "")
        asset = mapping.get(asset_name(raw), "") if raw else ""
        blocks.append({
            "seq": item["seq"] if isinstance(item.get("seq"), int) else index,
            "type": btype, "text": str(item.get("text") or ""),
            "page": page, "bbox": bbox, "asset": asset,
        })
        if btype in FIGURE_BLOCK_TYPES and bbox and asset and page is not None:
            previous = figures.get(asset)
            area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
            if previous is None or area > previous["area"]:
                figures[asset] = {"bbox": bbox, "page": page,
                                  "seq": blocks[-1]["seq"], "area": area}
    if not figures:
        return None
    return {"blocks": blocks, "figures": figures, "pages": _page_geometry(blocks)}


__all__ = ["build_figure_layout"]
