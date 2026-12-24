"""单题识别里的配图：模型标 bbox，本地从原图裁成 pending 资产。

模型只负责「指出图在哪、属于题干/选项/解析的哪一处」，绝不回传图片地址、
base64 或重新画的图。坐标是相对本次输入图片的千分比整数（0–1000，左上原点），
``image_index`` 指明以第几张输入图为基准；单图调用可省略，默认第 0 张。

裁图从 **原始分辨率** 的题图 data URL 进行，不经过缩略图。裁不出来、bbox
缺失或越界时只把占位符换成一句人话说明并记 warning，绝不伪造一张空图。
"""

from __future__ import annotations

import base64
import io
import re
from typing import Any

from . import figure_frame

FIGURE_ROLES = ("stem", "option", "solution")
MAX_FIGURES = 16
MAX_IMAGE_BYTES = 8 * 1024 * 1024
_FIGURE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*fig\s*:\s*([A-Za-z0-9_-]+)\s*\}\}", re.I)
_OPTION_KEY_RE = re.compile(r"^[A-H]$")


def _text(value: Any, limit: int = 200) -> str:
    return str(value or "").strip()[:limit]


def _figure_id(value: Any) -> str:
    """F1 / f1 统一成大写键；不合规给空串，由调用方记 warning。"""
    text = _text(value, 32).upper()
    return text if _FIGURE_ID_RE.match(text) else ""


def _bbox(value: Any) -> tuple[int, int, int, int] | None:
    """四元千分比整数；缺项、非数字、越界、零面积一律 None。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        numbers = [int(round(float(item))) for item in value]
    except (TypeError, ValueError):
        return None
    x0, y0, x1, y1 = numbers
    if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
        return None
    return x0, y0, x1, y1


def _image_index(spec: dict[str, Any], count: int) -> tuple[int | None, str]:
    raw = spec.get("image_index")
    if raw is None:
        if count == 1:
            return 0, ""
        if count == 0:
            return None, "本次没有输入图可裁"
        return None, "输入了 %d 张图但 figures 没写 image_index，无法确定基准图" % count
    try:
        index = int(raw)
    except (TypeError, ValueError):
        return None, "image_index 不是整数"
    if not 0 <= index < count:
        return None, "image_index=%s 超出输入图范围（共 %d 张）" % (raw, count)
    return index, ""


def _decode_data_url(value: str) -> bytes:
    text = str(value or "").strip()
    if not text.startswith("data:image/") or "," not in text:
        raise ValueError("基准图不是 data URL")
    _head, payload = text.split(",", 1)
    raw = base64.b64decode(payload + "===")
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("基准图为空或超过 8 MiB")
    return raw


def _load_image(data_url: str):
    from PIL import Image

    raw = _decode_data_url(data_url)
    image = Image.open(io.BytesIO(raw))
    image.load()
    return image


def _gray_of(image):
    """转灰度并把透明底合成到白底，避免透明区被当成墨迹。"""
    from PIL import Image

    if image.mode in ("RGBA", "LA") or (
            image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        canvas.alpha_composite(rgba)
        return canvas.convert("L")
    return image.convert("L")


def _ink_threshold(gray) -> int:
    """按纸面主色自适应定墨迹阈值，扫描件底色偏灰也不会整页都算墨。"""
    histogram = gray.histogram()
    background = max(range(256), key=lambda value: histogram[value])
    return min(220, max(40, int(background * 0.82)))


_strip_has_ink = figure_frame.strip_has_ink


def _expand_touching_ink(gray, threshold: int, width: int, height: int,
                         left: int, top: int, right: int,
                         bottom: int) -> tuple[int, int, int, int]:
    """裁片四边只要还压着墨，就沿该方向扩到空白行/列为止。"""
    changed = True
    while changed:
        changed = False
        while top > 0 and _strip_has_ink(
                gray, (left, top, right, top + 1), threshold):
            top -= 1
            changed = True
        while bottom < height and _strip_has_ink(
                gray, (left, bottom - 1, right, bottom), threshold):
            bottom += 1
            changed = True
        while left > 0 and _strip_has_ink(
                gray, (left, top, left + 1, bottom), threshold):
            left -= 1
            changed = True
        while right < width and _strip_has_ink(
                gray, (right - 1, top, right, bottom), threshold):
            right += 1
            changed = True
    return left, top, right, bottom


def _crop_png(image, bbox: tuple[int, int, int, int]) -> tuple[bytes, int, int]:
    """千分比 bbox → 原图裁片 PNG 字节；裁完至少 1×1 像素。

    模型给的框常贴着坐标轴字母/坐标轴标签/选项字母，直接裁会切字。先在像素框
    四周向外留白（横向约 0.8%、纵向约 7.5%，最少 12/32px）并 clamp 到图内；
    若留白后的边仍触墨，就沿该方向一像素一像素外扩到空白行为止，绝不硬切字。
    遇到邻图之间的空白带会立刻停住，不会串进隔壁选项图。最后若裁片外侧隔着
    空白还有包围整个图的方框/黑框线（模型只框了框内图形），把四边扩到框线外。
    """
    width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError("基准图没有有效像素")
    x0, y0, x1, y1 = bbox
    base_left = min(width - 1, max(0, int(round(x0 * width / 1000.0))))
    base_right = min(width, max(base_left + 1, int(round(x1 * width / 1000.0))))
    base_top = min(height - 1, max(0, int(round(y0 * height / 1000.0))))
    base_bottom = min(height, max(base_top + 1, int(round(y1 * height / 1000.0))))
    pad_x = max(12, int(round(width * 0.008)))
    pad_y = max(32, int(round(height * 0.075)))
    left = max(0, base_left - pad_x)
    right = min(width, base_right + pad_x)
    top = max(0, base_top - pad_y)
    bottom = min(height, base_bottom + pad_y)
    gray = _gray_of(image)
    threshold = _ink_threshold(gray)
    left, top, right, bottom = _expand_touching_ink(
        gray, threshold, width, height, left, top, right, bottom)
    left, top, right, bottom = figure_frame.expand_to_frame(
        gray, threshold, width, height, left, top, right, bottom)
    # 扩到边框线外后再收一次口，保证新边缘不压墨。
    left, top, right, bottom = _expand_touching_ink(
        gray, threshold, width, height, left, top, right, bottom)
    # 四条边最后统一再外扩 OUTER_PAD 像素：避免图形下沿/框线贴着裁片边被吃掉。
    left, top, right, bottom = figure_frame.pad_outer(
        width, height, left, top, right, bottom)
    crop = image.crop((left, top, right, bottom))
    if crop.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        crop = crop.convert("RGB")
    buffer = io.BytesIO()
    crop.save(buffer, format="PNG")
    data = buffer.getvalue()
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ValueError("裁图超过 8 MiB")
    return data, right - left, bottom - top


def _note(spec: dict[str, Any], reason: str) -> str:
    fid = str(spec.get("id") or "?")
    detail = reason or "裁切失败"
    note = str(spec.get("note") or "").strip()
    if note:
        detail += "；模型说明：%s" % note[:120]
    return "（配图 %s 未落盘：%s）" % (fid, detail)


def _append_inline(document: dict[str, Any], key: str, markdown: str) -> None:
    body = str(document.get(key) or "").rstrip()
    document[key] = (body + "\n\n" + markdown).strip() if body else markdown


def apply(document: dict[str, Any], raw_figures: Any,
          source_images: list[str] | None,
          warnings: list[str],
          figure_assets: list[dict[str, Any]] | None = None,
          only_role: str | None = None) -> list[dict[str, Any]]:
    """把模型 figures 落到题目文档里，返回要交给 ``save_draft`` 的 assets。

    - 成功裁切的图：登记 ``role`` 图片条目（选项图带 ``option_key``），
      题干/解析的占位符换成 ``![](asset://img_...)``，选项图挂进
      ``options[*].image_ids``（最多 4 张）；
    - 坏图：占位符换成一句「未落盘」说明并记 warning，不生成资产、不伪造；
    - 孤儿图（模型标了却没引用）追加到对应字段末尾，同样记 warning；
    - ``only_role`` 非空时只接受该用途的图（AI 解析只认 solution），其余显性记 warning。
    """
    if figure_assets is None:
        figure_assets = []
    raw = raw_figures if isinstance(raw_figures, list) else []
    images = document.get("images")
    if not isinstance(images, list):
        images = []
    options = [option for option in document.get("options") or []
               if isinstance(option, dict)]
    option_by_key = {str(option.get("key") or "").strip().upper(): option
                     for option in options}
    source_images = [str(item) for item in (source_images or []) if str(item)]

    specs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw[:MAX_FIGURES]):
        if not isinstance(item, dict):
            warnings.append("figures 第 %d 项不是对象，已忽略" % (index + 1))
            continue
        fid = _figure_id(item.get("id"))
        if not fid:
            warnings.append("figures 第 %d 项缺少合法 id，已忽略" % (index + 1))
            continue
        if fid in seen:
            warnings.append("figures 里的 %s 重复，只认第一条" % fid)
            continue
        seen.add(fid)
        role = _text(item.get("role"), 16).lower()
        if role not in FIGURE_ROLES:
            warnings.append("配图 %s 的 role「%s」不合法，已忽略" % (fid, role or "空"))
            continue
        option_key = _text(item.get("option_key"), 1).upper()
        if only_role and role != only_role:
            warnings.append("配图 %s 的用途是 %s，这里只接受 %s 图，已忽略"
                            % (fid, role, only_role))
            specs.append({
                "id": fid, "role": role, "option_key": option_key,
                "bbox": None, "image_index": None, "note": "",
                "error": "只接受 %s 用途的配图" % only_role,
                "image_id": "", "asset": None,
            })
            continue
        if role == "option" and not _OPTION_KEY_RE.match(option_key):
            warnings.append("配图 %s 是选项图但没给合法 option_key，已忽略" % fid)
            continue
        specs.append({
            "id": fid, "role": role, "option_key": option_key,
            "bbox": _bbox(item.get("bbox")),
            "image_index": item.get("image_index"),
            "note": _text(item.get("note"), 200),
            "error": "", "image_id": "", "asset": None,
        })
    if len(raw) > MAX_FIGURES:
        warnings.append("figures 超过 %d 项，只处理前 %d 项" % (MAX_FIGURES, MAX_FIGURES))

    loaded: dict[int, Any] = {}
    for ordinal, spec in enumerate(specs, start=1):
        fid = spec["id"]
        if spec["error"]:
            continue
        index, reason = _image_index(spec, len(source_images))
        if reason:
            spec["error"] = reason
            continue
        if spec["bbox"] is None:
            spec["error"] = "bbox 缺失或不是合法的四元千分比坐标"
            continue
        if index not in loaded:
            try:
                loaded[index] = _load_image(source_images[index])
            except Exception as exc:  # noqa: BLE001 - 单图读不出只影响引用它的图
                loaded[index] = exc
        image = loaded[index]
        if isinstance(image, Exception):
            spec["error"] = "基准图读不出（%s）" % str(image)[:120]
            continue
        try:
            raw_png, _width, _height = _crop_png(image, spec["bbox"])
        except Exception as exc:  # noqa: BLE001 - 裁切失败显性记，不抛整题
            spec["error"] = "裁切失败（%s）" % str(exc)[:120]
            continue
        image_id = "img_fig_%d_%s" % (ordinal, fid.lower())
        spec["image_id"] = image_id
        spec["asset"] = {
            "id": image_id,
            "data_url": "data:image/png;base64," + base64.b64encode(raw_png).decode("ascii"),
        }
        entry: dict[str, Any] = {"id": image_id, "role": spec["role"], "uri": "",
                                 "alt": "配图 %s" % fid}
        if spec["role"] == "option":
            entry["option_key"] = spec["option_key"]
        images.append(entry)
        figure_assets.append(spec["asset"])

    if images:
        document["images"] = images

    by_figure = {spec["id"]: spec for spec in specs}
    referenced: set[str] = set()

    def _inline(match: re.Match[str], owner: str, label: str) -> str:
        fid = _figure_id(match.group(1))
        spec = by_figure.get(fid)
        if spec is None:
            warnings.append("%s 引用了未定义的配图 %s" % (label, match.group(0)))
            return "（配图 %s 未定义）" % (fid or match.group(1))
        if spec["role"] != owner:
            warnings.append("配图 %s 的用途是 %s，却出现在%s"
                            % (fid, spec["role"], label))
            referenced.add(fid)
            return _note(spec, "用途与引用位置不符")
        if spec["error"]:
            referenced.add(fid)
            warnings.append("配图 %s 未能落盘：%s" % (fid, spec["error"]))
            return _note(spec, spec["error"])
        if fid in referenced:
            warnings.append("配图 %s 被重复引用，只保留第一处" % fid)
            return ""
        referenced.add(fid)
        return "![](asset://%s)" % spec["image_id"]

    for key, owner, label in (("stem", "stem", "题干"), ("solution", "solution", "解析")):
        body = document.get(key)
        if isinstance(body, str) and _PLACEHOLDER_RE.search(body):
            document[key] = _PLACEHOLDER_RE.sub(
                lambda match, owner=owner, label=label: _inline(match, owner, label),
                body)

    for option in options:
        key = str(option.get("key") or "").strip().upper()
        content = str(option.get("content") or "")
        if _PLACEHOLDER_RE.search(content):
            def _option_repl(match: re.Match[str], key: str = key) -> str:
                fid = _figure_id(match.group(1))
                spec = by_figure.get(fid)
                if spec is None:
                    warnings.append("选项 %s 引用了未定义的配图 %s" % (key or "?", fid))
                    return ""
                if spec["role"] != "option" or spec["option_key"] != key:
                    warnings.append("配图 %s 不属于选项 %s，已从该选项移除" % (fid, key or "?"))
                    referenced.add(fid)
                    return ""
                if spec["error"]:
                    referenced.add(fid)
                    warnings.append("配图 %s 未能落盘：%s" % (fid, spec["error"]))
                    return _note(spec, spec["error"])
                if fid in referenced:
                    warnings.append("配图 %s 被重复引用，只保留第一处" % fid)
                    return ""
                referenced.add(fid)
                image_ids = list(option.get("image_ids") or [])
                if len(image_ids) >= 4:
                    warnings.append("选项 %s 的配图超过 4 张，%s 未挂上" % (key, fid))
                    return ""
                if spec["image_id"] not in image_ids:
                    image_ids.append(spec["image_id"])
                option["image_ids"] = image_ids
                return ""
            option["content"] = _PLACEHOLDER_RE.sub(_option_repl, content)

    # 模型标了却没在对应位置引用的图：不丢，追加到对应字段并如实记一笔。
    for spec in specs:
        fid = spec["id"]
        if fid in referenced:
            continue
        if spec["error"]:
            # 坏图从没被引用：在它该在的位置补一句说明，避免老师不知道模型标过图。
            note = _note(spec, spec["error"])
            if spec["role"] == "stem":
                _append_inline(document, "stem", note)
            elif spec["role"] == "solution":
                _append_inline(document, "solution", note)
            else:
                option = option_by_key.get(spec["option_key"])
                if option is not None and not str(option.get("content") or "").strip():
                    option["content"] = note
            warnings.append("配图 %s 未成功落盘：%s" % (fid, spec["error"]))
            continue
        if spec["role"] == "option":
            option = option_by_key.get(spec["option_key"])
            if option is None:
                warnings.append("配图 %s 指向不存在的选项 %s，已跳过" % (fid, spec["option_key"]))
                continue
            image_ids = list(option.get("image_ids") or [])
            if len(image_ids) >= 4:
                warnings.append("选项 %s 的配图超过 4 张，%s 未挂上" % (spec["option_key"], fid))
                continue
            if spec["image_id"] not in image_ids:
                image_ids.append(spec["image_id"])
            option["image_ids"] = image_ids
            warnings.append("配图 %s 没在选项 %s 正文里引用，已挂到该选项图列表末尾"
                            % (fid, spec["option_key"]))
        else:
            _append_inline(document, spec["role"], "![](asset://%s)" % spec["image_id"])
            warnings.append("配图 %s 没在%s正文里引用，已追加到末尾"
                            % (fid, "题干" if spec["role"] == "stem" else "解析"))
        referenced.add(fid)

    leftovers = sorted(set(by_figure) - referenced)
    if leftovers:
        warnings.append("以下配图未被采用：%s" % "、".join(leftovers))
    return figure_assets
