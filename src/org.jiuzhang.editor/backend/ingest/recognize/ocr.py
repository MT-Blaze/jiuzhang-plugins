"""图片型卷自动切题 T4：RapidOCR 行清单＋坐标 → 现有题号链（决策台账 D7）。

只做「页图 → OCR 行清单 → 交现有链切题」：朝向纠正、双栏、丢点题号修补
全是机械预处理，不猜题。认不出就如实交 ok=False，宿主退回版面引擎与框选。
坐标桥：OCR 像素系 y 向下 → 链的 y 向上像素系（page_width=像素宽，scale=1）；
旋转页切完再换回原页像素系，裁图映射才不错位。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from ..layout import python as text_layout
from ..render import pdf as pdf_render
from ..render import regions as chain
from ..render.common import PDF_RENDER_DPI
from .. import local_guard

logger = logging.getLogger(__name__)

_ENGINES: dict[str, Any] = {}
_FOOTER_SLASH = re.compile(r"第\s*(\d+)\s*页\s*[/／]\s*共\s*(\d+)\s*页")
# 「17 已知…」与「10已知…」都算丢点题号；数字后的文/字母才算，避开「3.16」。
_DOTLESS = re.compile(r"^(\d{1,2})\s*(?=[\u4e00-\u9fffA-Za-z(（])")


def _head_numbers(rows: list[dict[str, Any]]) -> list[int]:
    """行清单里的行首题号；只用于判断快档这一页有没有漏号。"""
    numbers: list[int] = []
    for row in rows:
        matched = chain._PDF_HEAD.match(str(row.get("text") or ""))
        if matched and not chain._PDF_INSTRUCTION.search(str(row.get("text") or "")):
            numbers.append(int(matched.group(1)))
    return numbers


def _has_gap(numbers: list[int]) -> bool:
    """同一页题号跳号（18 直接到 20）：中间那道多半被快档漏看了。"""
    return any(current > previous + 1
               for previous, current in zip(numbers, numbers[1:]))


def _engine(tier: str = "small") -> Any:
    # 共享实例：构造与推理都进同一把锁，避免两槽同时初始化/调用 RapidOCR。
    with local_guard.serialized("ocr"):
        if tier not in _ENGINES:
            from rapidocr import RapidOCR
            logging.getLogger("rapidocr").setLevel(logging.ERROR)
            if tier == "medium":
                from .. import ocr_setup
                if not ocr_setup.weights_ready():
                    raise RuntimeError("准档权重未安装，先在模型配置中心点【安装】")
                det, rec = ocr_setup.model_paths()
                # model_path 指入 engines/ocr/models/：包见本地路径就不走自带下载通道。
                # 钉版 rapidocr 的 model_type 只认 Enum，字符串会被 ParseParams 拒。
                from rapidocr.utils.typings import ModelType
                _ENGINES[tier] = RapidOCR(params={
                    "Det.model_type": ModelType.MEDIUM, "Rec.model_type": ModelType.MEDIUM,
                    "Det.model_path": str(det), "Rec.model_path": str(rec)})
            else:
                _ENGINES[tier] = RapidOCR()
        return _ENGINES[tier]


def reset(tier: str | None = None) -> None:
    """丢引擎缓存（卸载权重前调用，防会话占着文件）；不给档位＝全丢。"""
    with local_guard.serialized("ocr"):
        if tier is None:
            _ENGINES.clear()
        else:
            _ENGINES.pop(tier, None)


def _rows(engine: Any, arr: Any) -> list[dict[str, Any]]:
    import numpy as np
    # RapidOCR 实例内部流水线不可重入：一次 ``engine(arr)`` 整段串行。
    with local_guard.serialized("ocr"):
        res = engine(arr)
    boxes = res.boxes if res.boxes is not None else []
    txts = res.txts if res.txts is not None else []
    scores = res.scores if res.scores is not None else []
    rows = []
    for box, txt, score in zip(boxes, txts, scores):
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        rows.append({"text": str(txt), "score": float(score),
                     "x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys)})
    rows.sort(key=lambda r: (round(r["y0"] / 40), r["x0"]))
    return _dedupe(rows)


def _dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OCR 偶发同位重复框（19 与 22 叠在一处）会断链：重叠超八成留分高者。"""
    kept: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda r: -r["score"]):
        duplicate = False
        for other in kept:
            ix = max(0.0, min(row["x1"], other["x1"]) - max(row["x0"], other["x0"]))
            iy = max(0.0, min(row["y1"], other["y1"]) - max(row["y0"], other["y0"]))
            smaller = min((row["x1"] - row["x0"]) * (row["y1"] - row["y0"]),
                          (other["x1"] - other["x0"]) * (other["y1"] - other["y0"]))
            if smaller > 0 and ix * iy / smaller > 0.8:
                duplicate = True
                break
        if not duplicate:
            kept.append(row)
    kept.sort(key=lambda r: (round(r["y0"] / 40), r["x0"]))
    return kept


def _up_lines(rows: list[dict[str, Any]], height: int) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        text = _FOOTER_SLASH.sub(lambda m: "第%s页（共%s页）" % (m.group(1), m.group(2)),
                                 r["text"])
        out.append({"text": text, "left": r["x0"], "right": r["x1"],
                    "bottom": height - r["y1"], "top": height - r["y0"], "missing": 0})
    return out


def _repair_dotless(up: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int]]:
    """OCR 丢点号的题号（「17 已知…」）：前后邻号都在链上才补点，不猜。"""
    pos = {}
    for i, line in enumerate(up):
        matched = chain._PDF_HEAD.match(line["text"])
        if matched and not chain._PDF_INSTRUCTION.search(line["text"]):
            pos[int(matched.group(1))] = i
    out = [dict(line) for line in up]
    fixed = []
    for i, line in enumerate(up):
        if chain._PDF_HEAD.match(line["text"]):
            continue
        matched = _DOTLESS.match(line["text"])
        if not matched:
            continue
        number = int(matched.group(1))
        if pos.get(number - 1, 10 ** 9) < i < pos.get(number + 1, -1):
            out[i]["text"] = _DOTLESS.sub(lambda m: m.group(1) + ". ",
                                          line["text"], count=1)
            fixed.append(number)
    return out, fixed


def _heads(up: list[dict[str, Any]]) -> list[tuple[int, int]]:
    heads = []
    for i, line in enumerate(up):
        matched = chain._PDF_HEAD.match(line["text"])
        if matched and not chain._PDF_INSTRUCTION.search(line["text"]):
            heads.append((i, int(matched.group(1))))
    return heads


def _chain(up: list[dict[str, Any]], width: int, height: int,
           ink: bytearray, first_page: bool) -> tuple[list[dict[str, Any]], int, int]:
    """行清单 → (题块, 栏数, 链得分)；双栏复用文本层那套分栏几何。"""
    info = {"width_pt": float(width), "height_pt": float(height), "lines": up}
    entry = {"width": width, "height": height}
    # 旋转横页栏沟实测 42.5px（2% 阈 46.8 会漏），OCR 侧放宽到 1.5%；
    # 末栏只有一道题（如 22 题独占右栏）也认栏，min_heads 放 1；文本路默认不动。
    split = text_layout._column_split(info, 0.015, 1)
    if split is not None:
        regions = text_layout._column_regions(info, entry, split, increasing=True)
        if regions:
            score = 0
            for column in ([l for l in up if l["left"] < split],
                           [l for l in up if l["left"] >= split]):
                heads = [(int(chain._PDF_HEAD.match(l["text"]).group(1)), l)
                         for l in column
                         if chain._PDF_HEAD.match(l["text"])
                         and not chain._PDF_INSTRUCTION.search(l["text"])]
                heads.sort(key=lambda pair: pair[1]["top"], reverse=True)
                score += len(text_layout._increasing_heads(heads))
            return regions, 2, score
    regions = chain._question_regions(up, float(width), float(height), width, height,
                                      ink_rows=ink, first_page=first_page)
    return regions, 1, len(chain._longest_number_run(_heads(up)))


def _ink(arr: Any) -> bytearray:
    import numpy as np
    return bytearray((arr.min(axis=2) < 245).any(axis=1).astype(np.uint8))


def _analyze_rows(rows: list[dict[str, Any]], arr: Any,
                  first_page: bool) -> dict[str, Any]:
    """行清单 → 题块（不含再跑 OCR）。分块复检把多块结果合回来时也走这里。"""
    height, width = arr.shape[:2]
    up, _fixed = _repair_dotless(_up_lines(rows, height))
    regions, columns, score = _chain(up, width, height, _ink(arr), first_page)
    ratios = sorted((r["x1"] - r["x0"]) / max(1.0, r["y1"] - r["y0"]) for r in rows)
    median = ratios[len(ratios) // 2] if ratios else 99.0
    return {"rows": rows, "regions": regions, "columns": columns,
            "score": score, "median": median, "rot": 0}


def _analyze(engine: Any, arr: Any, first_page: bool) -> dict[str, Any]:
    return _analyze_rows(_rows(engine, arr), arr, first_page)


# 分块复检（2026-12-17，B-033 扫描卷实测）：整页 RapidOCR 在低清扫描页上会漏检
# 个别整行（第 2 页漏了第 10、13 题的行首），题号链出现缺号。把页图按横向窄条
# 切开再 OCR：短边变短后 det 前处理会把文字放大，漏掉的行就能认出来；相邻条
# 留足重叠，跨条的文字至少有一条完整包住，按框重叠去重后并回整页坐标。
_TILE_HEIGHT = 800
_TILE_OVERLAP = 120


def _rows_tiled(engine: Any, arr: Any, tile_height: int = _TILE_HEIGHT,
                overlap: int = _TILE_OVERLAP) -> list[dict[str, Any]]:
    height = int(arr.shape[0])
    if height <= tile_height:
        return _rows(engine, arr)
    rows: list[dict[str, Any]] = []
    top = 0
    while top < height:
        bottom = min(height, top + tile_height)
        for row in _rows(engine, arr[top:bottom]):
            shifted = dict(row)
            shifted["y0"] = row["y0"] + top
            shifted["y1"] = row["y1"] + top
            rows.append(shifted)
        if bottom >= height:
            break
        top += tile_height - overlap
    return _dedupe(rows)


def _gap_count(numbers: list[int]) -> int:
    return sum(1 for previous, current in zip(numbers, numbers[1:])
               if current > previous + 1)


def _heads_improved(new: list[int], old: list[int]) -> bool:
    """缺号变少、且不能比整页少认行首，才算分块复检有收益。"""
    if not new:
        return False
    if old and len(new) < len(old):
        return False
    return (_gap_count(new), -len(new)) < (_gap_count(old), -len(old))


def _tiled_merge(engine: Any, arr: Any, base_rows: list[dict[str, Any]],
                 first_page: bool) -> dict[str, Any] | None:
    """整页行清单＋分块行清单并集 → 重新切块；分块没认出任何行时返回 None。"""
    tile_rows = _rows_tiled(engine, arr)
    if not tile_rows:
        return None
    merged = _dedupe(list(base_rows) + tile_rows)
    return _analyze_rows(merged, arr, first_page)


def _orient(engine: Any, arr: Any, first_page: bool) -> dict[str, Any]:
    """竖框占多数 ⇒ 卷面躺倒：试 90° 两向，取栏感知链得分最高者。"""
    import numpy as np
    base = _analyze(engine, arr, first_page)
    if base["median"] >= 0.9:
        return base
    best = base
    for k in (1, 3):
        cand = _analyze(engine, np.ascontiguousarray(np.rot90(arr, k)), first_page)
        cand["rot"] = k
        if cand["score"] > best["score"]:
            best = cand
    return best


def _unrotate_box(box: tuple[float, float, float, float], k: int,
                  width: int, height: int) -> tuple[float, float, float, float]:
    """旋转页像素框 → 原页像素框（x0, y0, x1, y1）。"""
    x0, y0, x1, y1 = box
    if k == 1:
        return (width - 1 - y1, x0, width - 1 - y0, x1)
    return (y0, height - 1 - x1, y1, height - 1 - x0)


def _down_lines(rows: list[dict[str, Any]], rot: int,
                width: int, height: int) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        x0, y0, x1, y1 = _unrotate_box((r["x0"], r["y0"], r["x1"], r["y1"]),
                                       rot, width, height) if rot else (
                                           r["x0"], r["y0"], r["x1"], r["y1"])
        out.append({"text": r["text"], "left": x0, "top": y0,
                    "right": x1, "bottom": y1})
    return out


def detect(name: str, data: bytes,
           page_images: list[dict[str, Any]], tier: str = "small",
           on_crash: Any = None) -> dict[str, Any]:
    """整份图片卷 → 版面引擎同形状的题块 dict；另带 y 向下行清单供跨页判定。

    tier=small（快档，随底座自带）行为不变；tier=medium（准档，2.20.0 卡§6）
    走 engines/ocr/models/ 的 medium 权重，未安装显性 ok=False 不偷换快档。
    页图在子进程里按同一 dpi 重渲染（PDFium 崩了只死这一格），主进程只做
    OCR 与切题；崩了按空结果降级并记 pdf_crash，别的卷子照跑。
    """
    import cv2
    import numpy as np
    # tier=auto：自动档先跑快档，哪一页题号跳号就只把那一页交准档复检；
    # 显式选「RapidOCR·快」仍只跑快档，不偷换老师选中的档位。
    auto_tier = tier == "auto"
    base_tier = "small" if auto_tier else tier
    label = "ocr" if base_tier == "small" else "ocr_medium"
    say_name = "RapidOCR" if base_tier == "small" else "RapidOCR·准"
    empty = {"ok": False, "engine": label, "pages": {}, "columns": {},
             "lines_by_page": {}, "status": []}
    if pdf_render._pdfium is None:
        return dict(empty, detail="内置 PDF 渲染器（pypdfium2）没有装上，OCR 切题未执行")
    try:
        engine = _engine(base_tier)
    except Exception as error:  # noqa: BLE001 - 引擎缺装只该降级，不该拖垮整批
        return dict(empty, detail=f"{say_name} 没装上或起不来（{error}）")
    wanted: list[int] = []
    for entry in page_images or []:
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            continue
        if page_no > 0 and page_no not in wanted:
            wanted.append(page_no)
    _total, rendered, warnings = pdf_render.pdf_page_pngs(
        data, wanted, on_crash=on_crash)
    pages: dict[int, list[dict[str, Any]]] = {}
    columns: dict[int, int] = {}
    lines_by_page: dict[int, list[dict[str, Any]]] = {}
    status: list[dict[str, str]] = [
        {"text": str(text), "level": "warn"}
        for text in warnings if str(text).strip()]
    previous_max = 0
    answer_mode = False
    for entry in page_images or []:
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            continue
        if page_no not in rendered:
            continue
        png = rendered[page_no]["png"]
        arr = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            status.append({"text": f"第 {page_no} 页页图解码失败，OCR 跳过",
                           "level": "warn"})
            continue
        height, width = arr.shape[:2]
        result = _orient(engine, arr, page_no == 1)
        heads = _head_numbers(result["rows"])
        first_head = heads[0] if heads else 0
        # 答案/解析区从 1 重新编号：题号回跳不是漏号，别为它反复起准档。
        if (not answer_mode and previous_max >= 8 and 0 < first_head <= 3):
            answer_mode = True
        needs_retry = (
            auto_tier and not answer_mode
            and ((heads and _has_gap(heads))
                 or (not heads and bool(result["rows"])))
        )
        if needs_retry and result["rot"] == 0:
            # 先试快档分块复检（B-033 扫描卷：整页漏行的页分块后补齐，免起 90s 准档）。
            tiled = _tiled_merge(engine, arr, result["rows"], page_no == 1)
            tiled_heads = _head_numbers(tiled["rows"]) if tiled else []
            if tiled and _heads_improved(tiled_heads, heads):
                result = tiled
                heads = tiled_heads
                status.append({"text": "第 %d 页题号缺号，已用分块 OCR 复检补齐" % page_no,
                               "level": "info"})
                needs_retry = ((heads and _has_gap(heads))
                               or (not heads and bool(result["rows"])))
        if needs_retry:
            try:
                alt = _orient(_engine("medium"), arr, page_no == 1)
                alt_heads = _head_numbers(alt["rows"])
                if alt["score"] >= result["score"] and (
                        not alt_heads or not _has_gap(alt_heads)):
                    result = alt
                    heads = alt_heads
                    status.append({"text": "第 %d 页快档题号缺号，已用准档复检" % page_no,
                                   "level": "info"})
            except Exception as error:  # noqa: BLE001 - 准档没装/起不来只影响这一页
                status.append({"text": "第 %d 页题号缺号，准档复检没起来（%s），保留快档结果"
                               % (page_no, error), "level": "warn"})
        if heads:
            previous_max = max(previous_max, max(heads))
        rot = result["rot"]
        regions = result["regions"]
        if rot:
            for region in regions:
                x0, y0, x1, y1 = _unrotate_box(
                    (region["x"], region["y"],
                     region["x"] + region["w"], region["y"] + region["h"]),
                    rot, width, height)
                region["x"], region["y"] = round(x0, 1), round(y0, 1)
                region["w"], region["h"] = round(x1 - x0, 1), round(y1 - y0, 1)
        columns[page_no] = result["columns"]
        # 跨页判定也要看行级题号：OCR 一行常把上一题尾巴和下一题题号并在一起，
        # 先拆开再交给 cross，别让「未见题号」的假象把续页判丢。
        lines_by_page[page_no] = [
            line for line in chain._split_mixed_lines(
                _down_lines(result["rows"], rot, width, height))
            if not chain._is_furniture_line(line, float(height))]
        if regions:
            pages[page_no] = regions
        status.append({"text": "第 %d 页 OCR %d 行%s，切 %d 块"
                       % (page_no, len(result["rows"]),
                          f"（朝向纠正 {rot}）" if rot else "", len(regions)),
                       "level": "info"})
    ok = bool(pages)
    blocks = sum(len(value) for value in pages.values())
    if ok:
        detail = f"{say_name} 本地识别切出 {blocks} 个题块"
    elif not rendered and warnings:
        # 子进程崩了/原卷打不开：把真实成因交出去，别吞成「没探出题号链」。
        detail = str(warnings[0])
    else:
        detail = f"{say_name} 没探出题号链"
    return {"ok": ok, "engine": label, "pages": pages, "columns": columns,
            "lines_by_page": lines_by_page, "status": status, "detail": detail}
