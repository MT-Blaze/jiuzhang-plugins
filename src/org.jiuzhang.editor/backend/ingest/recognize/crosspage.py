"""T8 跨页题接线：续段归属 → 两段原图裁切 → D15 纵向拼接（只接单栏页）。

判定与拼图全在 ``render.cross``，这里只做编排：续段用合成页条目走同一条
``crop_pdf_regions`` 裁图口径（300 dpi 直裁原 PDF），拼好的图替换主题图，
两段原图作为附加资产随题留存，坐标写进题块 ``cross_page`` 供追溯。
双栏页的「末块」不等于阅读顺序末题，跨页判定不适用，登记欠账不硬拼。
"""

from __future__ import annotations

import base64
from typing import Any

from ..render import cross
from ..render import service as page_render
from ..render.common import PDF_CROP_DPI, PDF_RENDER_DPI

_PAD_PX = 4


def _asset(asset_id: str, png: bytes) -> dict[str, Any]:
    return {"id": asset_id,
            "data_url": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}


def _segment(name: str, number: int, page_no: int, page_width: int,
             region: dict[str, Any], crop: dict[str, Any]) -> cross.Segment:
    """裁图是 300 dpi、坐标框是 200 dpi 页像素：按裁图实际尺寸换算回框。"""
    scale_x = crop["width"] / float(region["w"])
    scale_y = crop["height"] / float(region["h"])
    left = round(float(region["x"]) * scale_x)
    top = round(float(region["y"]) * scale_y)
    box = (left, top, left + crop["width"], top + crop["height"])
    return cross.Segment(document=name, question_no=number, page_no=page_no,
                         dpi=PDF_CROP_DPI, page_width=page_width, box=box,
                         png=crop["png"])


def _pad_same_width(first: dict[str, Any], second: dict[str, Any]
                    ) -> tuple[dict[str, Any], dict[str, Any]]:
    """两段裁图差 1–2px 时补白对齐：D15 ③ 要求宽度严格一致。"""
    one = cross._decode_png(first["png"])
    two = cross._decode_png(second["png"])
    width = max(one.width, two.width)
    out = []
    for crop, image in ((first, one), (second, two)):
        if image.width == width:
            out.append(crop)
            continue
        pad = b"\xff" * ((width - image.width) * 3)
        rows = [row + pad for row in image.rows]
        out.append(dict(crop, png=cross._encode_png(width, image.height, rows),
                        width=width))
    return out[0], out[1]


def _column_rects(view: cross.PageView, cont: cross.ColumnContinuation
                  ) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """左栏末题与右栏续段各一个裁切框；两框同宽才能按 D15 ③ 纵拼。"""
    region = cont.region
    top_x = max(0.0, float(region["x"]) - _PAD_PX)
    bottom_x = max(0.0, float(cont.left or 0.0) - _PAD_PX)
    width = max(float(region["w"]), float(cont.right or 0.0)
                - float(cont.left or 0.0)) + 2 * _PAD_PX
    width = min(width, float(view.width) - max(top_x, bottom_x))
    if width <= 0 or cont.bottom <= cont.top:
        return None
    top = dict(region, x=top_x, w=width)
    bottom = {"no": cont.question_no, "x": bottom_x, "y": cont.top,
              "w": width, "h": cont.bottom - cont.top}
    return top, bottom


def _stitch_column(name: str, data: bytes, view: cross.PageView,
                   cont: cross.ColumnContinuation,
                   crops: dict[int, list[dict[str, Any]]],
                   extra: dict[tuple[int, int], list[dict[str, Any]]],
                   trace: dict[tuple[int, int], dict[str, Any]],
                   notes: list[str], on_crash: Any) -> None:
    """2-up/双栏页：左栏末题 + 右栏顶部续段，按跨页同一套口径纵拼。"""
    top_crop = None
    for crop in crops.get(view.page_no) or []:
        try:
            if int(crop["region"].get("no") or -1) != cont.question_no:
                continue
        except (TypeError, ValueError):
            continue
        if top_crop is None or (abs(float(crop["region"]["y"]) - float(cont.region["y"]))
                                < abs(float(top_crop["region"]["y"])
                                      - float(cont.region["y"]))):
            top_crop = crop
    if top_crop is None:
        return
    rects = _column_rects(view, cont)
    if rects is None:
        return
    union_top, union_bottom = rects
    made, _warn = page_render.crop_pdf_regions(data, [
        {"page": view.page_no, "width": view.width, "height": view.height,
         "regions": [union_top, union_bottom]},
    ], on_crash=on_crash)
    pair = made.get(view.page_no) or []
    if len(pair) < 2:
        notes.append(f"第 {view.page_no} 页题 {cont.question_no} 跨栏续段裁图失败，未拼接")
        return
    try:
        pair = list(_pad_same_width(pair[0], pair[1]))
    except (ValueError, KeyError) as error:
        notes.append(f"第 {view.page_no} 页题 {cont.question_no} 跨栏续段图不齐"
                     f"（{error}），未拼接")
        return
    try:
        stitched = cross.stitch_cross_page(
            _segment(name, cont.question_no, view.page_no, view.width,
                     union_top, pair[0]),
            _segment(name, cont.question_no, view.page_no, view.width,
                     union_bottom, pair[1]))
    except cross.CrossPageError as error:
        notes.append(f"第 {view.page_no} 页题 {cont.question_no} 跨栏拼接条件不满足"
                     f"（{error}），未拼接，可对着原卷页图核对")
        return
    key = (view.page_no, int(top_crop["index"]))
    extra[key] = [
        _asset("img_auto_%d_%d_seg1" % key, pair[0]["png"]),
        _asset("img_auto_%d_%d_seg2" % key, pair[1]["png"]),
    ]
    trace[key] = {"cross_column": {
        "page": view.page_no, "columns": [0, 1],
        "top_box": [union_top["x"], union_top["y"],
                    union_top["x"] + union_top["w"], union_top["y"] + union_top["h"]],
        "bottom_box": [union_bottom["x"], union_bottom["y"],
                       union_bottom["x"] + union_bottom["w"],
                       union_bottom["y"] + union_bottom["h"]],
        "seam_px": stitched.seam_px,
    }}
    top_crop["png"] = stitched.png
    top_crop["width"] = stitched.width
    top_crop["height"] = stitched.height
    tail = "\n".join(str(line.get("text") or "") for line in cont.lines)
    merged = (str(cont.region.get("text") or "") + "\n" + tail).strip()[:2000]
    cont.region["text"] = merged
    top_crop["region"]["text"] = merged


def stitch_cross_questions(name: str, data: bytes,
                           page_images: list[dict[str, Any]],
                           lines_by_page: dict[int, list[dict[str, Any]]],
                           columns: dict[int, int],
                           crops: dict[int, list[dict[str, Any]]],
                           on_crash: Any = None,
                           excluded_pages: set[int] | tuple[int, ...] = ()
                           ) -> tuple[dict[tuple[int, int], list[dict[str, Any]]],
                                      dict[tuple[int, int], dict[str, Any]], list[str]]:
    """返回 (附加原图资产, 题块追溯元数据, 失败说明)，键都是 (页码, 切图序号)。

    纵拼成功不在此记账：调用方按 trace 往过程账本播一条 ok，避免成功被当失败挂徽标。
    第二次裁图（续段两段原图）也在子进程里跑：崩了交 on_crash 记 pdf_crash，
    只跳过这一道跨页题，别的题照切。
    """
    extra: dict[tuple[int, int], list[dict[str, Any]]] = {}
    trace: dict[tuple[int, int], dict[str, Any]] = {}
    notes: list[str] = []
    views: dict[int, cross.PageView] = {}
    for entry in page_images or []:
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            continue
        views[page_no] = cross.PageView(
            document=name, page_no=page_no, dpi=PDF_RENDER_DPI,
            width=int(entry.get("width") or 0), height=int(entry.get("height") or 0),
            lines=tuple(lines_by_page.get(page_no)
                        or lines_by_page.get(str(page_no)) or ()),
            regions=tuple(entry.get("regions") or ()))
    for page_no in sorted(views):
        if not crops.get(page_no):
            continue
        # 2-up/双栏页：跨页判定不适用，但左栏末题可能续在右栏顶部（B-004 Q6
        # 选项落在右栏首题题号行之上），按同一套纵拼口径接回主题。
        if columns.get(page_no, columns.get(str(page_no), 1)) != 1:
            column = cross.column_continuation(views[page_no])
            if column is not None:
                _stitch_column(name, data, views[page_no], column, crops,
                               extra, trace, notes, on_crash)
            continue
        following = views.get(page_no + 1)
        if following is None:
            continue
        # 题号链门禁已判成答案/解析页的下一页不可能是续页：B-001 第 5 页
        # 第 22 题曾被拼到第 6 页答案区卷头，题干尾部混进「一、单项选择题」。
        if page_no + 1 in excluded_pages:
            continue
        # 版面清单的页码键既可能是 int 也可能是字符串，两种都要认；否则跨页
        # 判定永远拿到空行清单，Q4/Q21 这类续页永远拼不上（B-001 实测）。
        if columns.get(page_no + 1, columns.get(str(page_no + 1), 1)) != 1:
            continue
        cont = cross.select_continuation(views[page_no], following)
        if cont is None:
            # 页尾到沿、下一页页首又不像新题时，如实记「疑似跨页」；证据不够
            # 不硬拼，保留两段让老师看见并核对，绝不把下一页塞进上一题。
            evidence = cross.continuation_evidence(views[page_no], following)
            last = cross._last_region(views[page_no].regions)
            if evidence.get("suspected") and last is not None:
                notes.append("第 %d 页题 %s 疑似跨页，证据不足未合并，保留两段"
                             % (page_no, last.get("no")))
            continue
        top_crop = max(crops[page_no],
                       key=lambda c: float(c["region"]["y"]) + float(c["region"]["h"]))
        if int(top_crop["region"]["no"]) != cont.question_no:
            continue
        top_region = top_crop["region"]
        xs = [float(top_region["x"]), float(top_region["x"]) + float(top_region["w"])]
        if cont.lines:
            xs += [float(line["left"]) for line in cont.lines]
            xs += [float(line["right"]) for line in cont.lines]
        elif cont.left is not None and cont.right is not None:
            xs += [float(cont.left), float(cont.right)]
        left = max(0.0, min(xs) - _PAD_PX)
        right = min(float(views[page_no].width), max(xs) + _PAD_PX)
        union_top = dict(top_region, x=left, w=right - left)
        # 两段裁图宽度必须一致（D15 ③）：续段沿用同一 x/宽度，行清单只用来
        # 收窄/放宽本页的并集横向范围，不能把下一页裁成另一个宽度。
        union_bottom = {"no": cont.question_no, "x": left, "y": float(cont.top),
                        "w": right - left, "h": float(cont.bottom - cont.top)}
        made, _warn = page_render.crop_pdf_regions(data, [
            {"page": page_no, "width": views[page_no].width,
             "height": views[page_no].height, "regions": [union_top]},
            {"page": page_no + 1, "width": following.width,
             "height": following.height, "regions": [union_bottom]},
        ], on_crash=on_crash)
        top_seg_crop = (made.get(page_no) or [None])[0]
        bottom_seg_crop = (made.get(page_no + 1) or [None])[0]
        if top_seg_crop is None or bottom_seg_crop is None:
            notes.append(f"第 {page_no} 页题 {cont.question_no} 跨页续段裁图失败，未拼接")
            continue
        try:
            stitched = cross.stitch_cross_page(
                _segment(name, cont.question_no, page_no, views[page_no].width,
                         union_top, top_seg_crop),
                _segment(name, cont.question_no, page_no + 1, following.width,
                         union_bottom, bottom_seg_crop))
        except cross.CrossPageError as error:
            notes.append(f"第 {page_no} 页题 {cont.question_no} 跨页拼接条件不满足"
                         f"（{error}），未拼接，可对着原卷页图核对")
            continue
        key = (page_no, int(top_crop["index"]))
        extra[key] = [
            _asset("img_auto_%d_%d_seg1" % key, top_seg_crop["png"]),
            _asset("img_auto_%d_%d_seg2" % key, bottom_seg_crop["png"]),
        ]
        trace[key] = {"cross_page": {
            "pages": [page_no, page_no + 1],
            "top_box": [union_top["x"], union_top["y"],
                        union_top["x"] + union_top["w"], union_top["y"] + union_top["h"]],
            "bottom_box": [union_bottom["x"], union_bottom["y"],
                           union_bottom["x"] + union_bottom["w"],
                           union_bottom["y"] + union_bottom["h"]],
            "seam_px": stitched.seam_px, "stop_kind": cont.stop_kind,
        }}
        top_crop["png"] = stitched.png
        top_crop["width"] = stitched.width
        top_crop["height"] = stitched.height
        # 续段的行文字并进题块正文：选项在下一页时，题干不再只有一半。
        tail = "\n".join(str(line.get("text") or "") for line in
                         sorted(cont.lines, key=lambda l: float(l["top"]),
                                reverse=True))
        merged = (str(top_region.get("text") or "") + "\n" + tail).strip()[:2000]
        top_region["text"] = merged
        source = views[page_no].regions
        position = int(top_crop["index"])
        if position < len(source) and source[position] is not top_region:
            source[position]["text"] = merged
    return extra, trace, notes