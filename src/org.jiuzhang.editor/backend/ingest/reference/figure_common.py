"""MinerU 插图归属修复的公共判据与常量。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/figure_repair.py`` 的公共常量与辅助（原文件过长，按九章单文件
500 行口径拆成 common / layout / geo / repair 四个可维护模块）。
改动范围：图片可识别性判据从仅认 ``mineru_*`` 扩展到也认整卷结果包的相对路径
（``images/...`` 等），以适配九章 MinerU 整卷回填先保留包内相对引用、再映射成
待审池资产的两段式流程；其余判据保持不变。
"""

from __future__ import annotations

import json
import re

IMG_ONLY_RE = re.compile(r"^\s*!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)\s*$")
IMG_ANY_RE = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)")
LABEL_RE = re.compile(r"^\s*(?:[-*]\s*)?([A-DＡ-Ｄ])\s*[.．、,，:：)）]\s*(.*)$")
ANSWER_HEADER_RE = re.compile(r"^\s*【(答案|解析|解答|评析)】.*$")
MINERU_ASSET_RE = re.compile(r"mineru_\d+_\d+\.(?:jpg|jpeg|png|gif|webp)\b", re.I)
PACKAGE_IMAGE_RE = re.compile(r"(?:^|/)images/[^/]+\.(?:jpg|jpeg|png|gif|webp)\b", re.I)
INLINE_LABEL_RE = re.compile(r"(?:^|(?<=\s))([A-D\uFF21-\uFF24])\s*[.．、,，:：)）]")
FIGURE_REF_RE = re.compile(
    r"如图|图中|图象|图像|图形|阴影部分|则图|图意|所示的图|示意图|读图|看图")
STANDARD_LABELS = "ABCD"
FIGURE_BLOCK_TYPES = frozenset({"image", "chart"})
NOISE_BLOCK_TYPES = frozenset({"header", "footer", "page_number"})
ANSWER_ZONE_RE = re.compile(
    r"^\s*【\s*(?:答案|解析|分析|详解|解答|评析|考点|点评|易错|总结)"
    r"|^\s*(?:故选|故选择)")
LABEL_BLOCK_RE = re.compile(r"^\s*(?:[-*]\s*)?([A-DＡ-Ｄ])\s*[.．、,，:：)）]\s*$")
LEAD_NO_RE = re.compile(r"^\s*[（(]?\d{1,3}[）)]?\s*[.．、,，:：]")
INLINE_OPTION_RE = re.compile(r"(?:^|(?<=\s))([A-DＡ-Ｄ])\s*[.．、,，:：)）]")
MAX_GRID_LABELS = len(STANDARD_LABELS)
FALLBACK_UNIT = 20.0
CHOICE_TYPES = {"single_choice", "multi_choice", "multiple_choice"}


def norm_label(ch):
    if ch in "ＡＢＣＤ":
        return "ABCD"["ＡＢＣＤ".index(ch)]
    return ch if ch in "ABCD" else ""


def line_kind(line):
    """把一行分类成 (kind, payload)：image / label / blank / text。"""
    if not line.strip():
        return "blank", None
    match = IMG_ONLY_RE.match(line)
    if match:
        return "image", match.group(1)
    match = LABEL_RE.match(line)
    if match:
        letter = norm_label(match.group(1))
        if letter:
            return "label", (letter, match.group(2).strip())
    return "text", None


def asset_name(url):
    return str(url or "").split("?")[0].split("#")[0].rsplit("/", 1)[-1]


def is_repairable_ref(url):
    name = asset_name(url)
    return bool(MINERU_ASSET_RE.search(name)) or bool(
        PACKAGE_IMAGE_RE.search(str(url or "").replace("\\", "/")))


def content_image_keys(content):
    return {asset_name(match.group(1)) for match in IMG_ANY_RE.finditer(content or "")}


def choice_labels(lines_kinds):
    """按出现顺序取标号字母；非严格递增（如「A、B 两点」式正文）返回 None。"""
    labels = [payload[0] for kind, payload in lines_kinds if kind == "label" and payload]
    if len(labels) < 2 or any(b <= a for a, b in zip(labels, labels[1:])):
        return None
    return labels


def image_paths_list(q):
    paths = q.get("image_paths")
    if isinstance(paths, str):
        try:
            paths = json.loads(paths or "[]")
        except ValueError:
            return []
    return paths if isinstance(paths, list) else []


def card_figure_urls(q):
    urls = {}
    for text in (q.get("content") or "", q.get("answer_markdown") or ""):
        for match in IMG_ANY_RE.finditer(text):
            url = match.group(1)
            if is_repairable_ref(url):
                urls.setdefault(asset_name(url), url)
    for path in image_paths_list(q):
        if isinstance(path, str) and is_repairable_ref(path):
            urls.setdefault(asset_name(path), path)
    return urls


def match_key(text):
    stripped = IMG_ANY_RE.sub("", text or "")
    stripped = LEAD_NO_RE.sub("", stripped, count=1)
    return re.sub(r"\s", "", stripped)


def center(bbox):
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def band(rects):
    return {
        "top": min(r[1] for r in rects),
        "bottom": max(r[3] for r in rects),
        "x0": min(r[0] for r in rects),
        "x1": max(r[2] for r in rects),
    }
