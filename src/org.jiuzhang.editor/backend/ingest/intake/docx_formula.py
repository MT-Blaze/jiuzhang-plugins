"""Word 公式图：转 PNG、按题内顺序送选中识别座、精确回填 ``$latex$``。

只做两件事：图片转 PNG、占位回填；分派一律复用
``app.core.ingest.recognize.formula.dispatch``，云端/本地 VLM/MinerU 通道
不在这里重写。转不了、没座、识别失败都保留 ``[公式图:N]`` 并记警告，
绝不盲拼，也绝不静默换座。
"""

from __future__ import annotations

import asyncio
import io
import re
from typing import Any

from .text import MAX_IMAGE_BYTES

__all__ = ["EDITOR_NS", "fill_formula_images", "to_png"]

EDITOR_NS = "org.jiuzhang.editor"
AI_CONCURRENCY = 3
_MD_HEADING = re.compile(r"(?m)^\s*#{1,6}")
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK = re.compile(r"\[[^\]]+\]\([^)\s]+\)")
_URL = re.compile(r"https?://", re.IGNORECASE)
_DISPLAY_ENV = re.compile(
    r"\\(?:begin|end)\s*\{(?:equation|align|gather|multline|displaymath|eqnarray)\*?\}")
_MAX_FORMULA_CHARS = 500


def _formula_fragment(value: Any) -> tuple[str, str]:
    """识别结果 → 可回填的单行 LaTeX；不是公式片段就返回空＋人话原因。

    只接受裸公式或整段被 ``$...$`` 包住的公式。Markdown 标题/图片链接/网址、
    代码围栏、多行整页内容一律拒绝——宁可保留 ``[公式图:N]`` 显性报错，
    也不把整页 Markdown 塞进题干。
    """
    text = str(value or "").strip()
    if not text:
        return "", "识别结果为空"
    if "```" in text:
        return "", "识别结果带代码围栏，不是公式片段"
    if _MD_HEADING.search(text):
        return "", "识别结果带 Markdown 标题，不是公式片段"
    if _MD_IMAGE.search(text) or _MD_LINK.search(text) or _URL.search(text):
        return "", "识别结果带图片链接或网址，不是公式片段"
    if _DISPLAY_ENV.search(text):
        return "", "识别结果带整段公式环境，不是单条 $...$ 片段"
    if "\n" in text:
        return "", "识别结果不是单行公式片段"
    if len(text) > _MAX_FORMULA_CHARS:
        return "", "识别结果过长，不像单个公式片段"
    if text.startswith("$$") and text.endswith("$$") and len(text) >= 4:
        text = text[2:-2].strip()
    elif text.startswith("$") and text.endswith("$") and len(text) >= 2:
        text = text[1:-1].strip()
    if not text:
        return "", "识别结果为空"
    if "$" in text:
        return "", "识别结果内部还有美元定界符，无法安全回填"
    return text, ""


_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_EMF_MAGIC = b"\x01\x00\x00\x00"
_WMF_MAGIC = (b"\xd7\xcd\xc6\x9a", b"\x01\x00\x09\x00", b"\x02\x00\x09\x00")


def _image_kind(data: bytes) -> str:
    if data.startswith(_EMF_MAGIC) and b" EMF" in data[:64]:
        return "EMF"
    if data[:4] in _WMF_MAGIC:
        return "WMF"
    return "图片"


def to_png(data: bytes, dpi: float | None = None) -> tuple[bytes | None, str]:
    """图片字节 → PNG；PNG 原样返回，其余交给 Pillow，转不了交原因。

    WMF/EMF 是矢量：Pillow 默认按 72dpi 出糊图，这里默认按 600dpi 重绘；
    传 ``dpi`` 可显式覆盖（实测 600/900 清晰度由此取数）。
    """
    if data.startswith(_PNG_MAGIC):
        return data, ""
    try:
        from PIL import Image
    except Exception as exc:  # noqa: BLE001 - 缺 Pillow 也只能如实报
        return None, "Pillow 不可用：%s" % str(exc)[:160]
    kind = _image_kind(data)
    render_dpi = dpi if dpi is not None else (600.0 if kind in ("WMF", "EMF") else None)
    try:
        with Image.open(io.BytesIO(data)) as image:
            if render_dpi:
                image.load(dpi=render_dpi)
            else:
                image.load()
            converted = image.convert("RGB")
            out = io.BytesIO()
            converted.save(out, "PNG")
            return out.getvalue(), ""
    except Exception as exc:  # noqa: BLE001 - EMF/WMF 栅格化失败只影响这一张
        return None, str(exc)[:200] or "图片解不开"


async def fill_formula_images(
    text: str,
    graphics: list[Any],
    media_by_index: dict[int, bytes],
    entry: dict[str, Any] | None,
    entry_reason: str = "",
) -> tuple[str, list[str], dict[str, int]]:
    """按 graphic.index 顺序回填公式图；返回 (新正文, 警告, {ok, fail})。

    ``entry`` 为空表示本批没有就绪公式座：一张都不送，全部保留占位并给
    一条带原因的总警告。云端 AI 座最多 3 并发取结果，再按 graphic.index
    顺序替换；本地 VLM 仍串行单活。浮动图、OLE、超限、转换失败、识别失败
    都只动自己那一处占位。
    """
    warnings: list[str] = []
    placeholders = [graphic for graphic in graphics
                    if "[公式图:%d]" % graphic.index in text]
    if not placeholders:
        return text, warnings, {"ok": 0, "fail": 0}
    if entry is None:
        warnings.append(
            "Word 公式图：%s；%d 处保留占位，未送识别。" % (
                entry_reason or "没有可用的识别座", len(placeholders)))
        return text, warnings, {"ok": 0, "fail": len(placeholders)}

    from ..recognize import formula as formula_recognize

    seat_name = str(entry.get("name") or entry.get("id") or "选中座")
    steps = [str(step) for step in entry.get("plan_recognize") or []]
    concurrent_ai = bool(steps and steps[0] == "ai")
    work: dict[int, dict[str, Any]] = {}
    immediate: dict[int, tuple[str, str]] = {}
    vector_count = 0

    for graphic in sorted(placeholders, key=lambda item: item.index):
        if not graphic.inline:
            immediate[graphic.index] = (
                "第 %d 处是浮动图片，没有送识别，已保留占位。" % graphic.index,
                "第 %d 处浮动图片" % graphic.index)
            continue
        if not graphic.has_image:
            immediate[graphic.index] = ("", "第 %d 处不是图片" % graphic.index)
            continue
        data = media_by_index.get(graphic.index) or b""
        if not data:
            immediate[graphic.index] = (
                "第 %d 处图片字节缺失，已保留占位。" % graphic.index,
                "第 %d 处图片字节缺失" % graphic.index)
            continue
        if len(data) > MAX_IMAGE_BYTES:
            immediate[graphic.index] = (
                "第 %d 处图片超过 8 MiB，没送识别，已保留占位。" % graphic.index,
                "第 %d 处超过 8 MiB" % graphic.index)
            continue
        png, reason = to_png(data)
        if png is None:
            label = _image_kind(data)
            immediate[graphic.index] = (
                "第 %d 处 %s 转 PNG 失败：%s；已保留占位。" % (
                    graphic.index, label, reason),
                "第 %d 处%s转换失败" % (graphic.index, label))
            continue
        if len(png) > MAX_IMAGE_BYTES:
            immediate[graphic.index] = (
                "第 %d 处转出的 PNG 超过 8 MiB，没送识别，已保留占位。" % graphic.index,
                "第 %d 处转出的 PNG 超过 8 MiB" % graphic.index)
            continue
        if _image_kind(data) in ("WMF", "EMF"):
            vector_count += 1
        work[graphic.index] = {"graphic": graphic, "png": png}

    outcomes: dict[int, dict[str, Any]] = {}
    if concurrent_ai:
        gate = asyncio.Semaphore(AI_CONCURRENCY)

        async def one(index: int) -> tuple[int, dict[str, Any]]:
            async with gate:
                try:
                    return index, await formula_recognize.dispatch(
                        entry, work[index]["png"], {})
                except Exception as exc:  # noqa: BLE001 - 单张失败不拖垮整批
                    return index, {"ok": False,
                                   "detail": "云端 AI OCR 公式识别失败：%s" % str(exc)[:200]}

        for index, outcome in await asyncio.gather(
                *(one(index) for index in sorted(work))):
            outcomes[index] = outcome
    else:
        for index in sorted(work):
            outcomes[index] = await formula_recognize.dispatch(
                entry, work[index]["png"], {})

    ok = 0
    fail = 0
    failures: list[str] = []
    for graphic in sorted(placeholders, key=lambda item: item.index):
        placeholder = "[公式图:%d]" % graphic.index
        if graphic.index in immediate:
            warning, failure = immediate[graphic.index]
            fail += 1
            failures.append(failure)
            if warning:
                warnings.append(warning)
            continue
        outcome = outcomes.get(graphic.index) or {
            "ok": False, "detail": "识别通道没有返回结果"}
        if outcome.get("ok"):
            latex, reason = _formula_fragment(outcome.get("latex"))
        else:
            latex, reason = "", ""
        if not latex:
            fail += 1
            if outcome.get("ok"):
                detail = reason
                warnings.append("第 %d 处识别结果不可回填：%s；已保留占位。" % (
                    graphic.index, detail))
            else:
                detail = str(outcome.get("detail") or "识别结果为空")
                warnings.append("第 %d 处公式识别失败：%s；已保留占位。" % (
                    graphic.index, detail))
            failures.append("第 %d 处%s" % (graphic.index, detail))
            continue
        text = text.replace(placeholder, "$%s$" % latex, 1)
        ok += 1

    summary = "Word 公式图：%s，成功 %d 张，失败 %d 张" % (seat_name, ok, fail)
    if failures:
        summary += "（%s）" % "；".join(failures[:3])
    warnings.append(summary + "。")
    if vector_count:
        warnings.append(
            "Word 公式图：%d 张 WMF/EMF 按 600dpi 渲染；矢量字形粘连风险仍在，结果待抽检。"
            % vector_count)
    if ok:
        warnings.append("Word 公式图已回填 %d 张，均待抽检。" % ok)
    return text, warnings, {"ok": ok, "fail": fail}
