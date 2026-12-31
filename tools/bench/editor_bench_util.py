"""录题工作台基准公共工具：引导插件后端、统计耗时、生成合成夹具。

只读/临时目录；不碰生产 data/、不联网。用法见 editor_ingest_bench.py。
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any, Callable

BENCH_DIR = Path(__file__).resolve().parent
PLUGINS_ROOT = BENCH_DIR.parents[1]
OPERATOR_ROOT = PLUGINS_ROOT.parent / "jiuzhang-operator"
EDITOR_ROOT = PLUGINS_ROOT / "src" / "org.jiuzhang.editor"
EDITOR_BACKEND = EDITOR_ROOT / "backend"
EDITOR_DIST = EDITOR_ROOT / "dist"

_TEMP_DATA: tempfile.TemporaryDirectory[str] | None = None


def bootstrap() -> None:
    """把插件后端按测试同款动态包名装上，并把数据目录指到临时目录。"""
    global _TEMP_DATA
    for path in (OPERATOR_ROOT,):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    if _TEMP_DATA is None:
        _TEMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-editor-bench-")
        os.environ["JZO_DATA_DIR"] = _TEMP_DATA.name
    if "jzo_editor_backend" not in sys.modules:
        pkg = types.ModuleType("jzo_editor_backend")
        pkg.__path__ = [str(EDITOR_BACKEND)]
        sys.modules["jzo_editor_backend"] = pkg


def backend(module: str) -> Any:
    import importlib

    bootstrap()
    return importlib.import_module("jzo_editor_backend." + module)


def temp_data_dir() -> Path:
    bootstrap()
    assert _TEMP_DATA is not None
    return Path(_TEMP_DATA.name)


def reset_temp_data() -> Path:
    """每个场景一份干净数据目录（避免上一场景的 pending.db/资产串进来）。"""
    global _TEMP_DATA
    if _TEMP_DATA is not None:
        try:
            _TEMP_DATA.cleanup()
        except Exception:  # noqa: BLE001
            pass
    _TEMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-editor-bench-")
    os.environ["JZO_DATA_DIR"] = _TEMP_DATA.name
    return Path(_TEMP_DATA.name)


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = (len(ordered) - 1) * p
    low = int(index)
    high = min(low + 1, len(ordered) - 1)
    frac = index - low
    return ordered[low] * (1 - frac) + ordered[high] * frac


def measure(fn: Callable[[], Any], *, repeat: int = 5, warmup: int = 1,
            label: str = "") -> dict[str, Any]:
    """同步测时：返回毫秒 P50/P95/均值与最后一次结果。"""
    for _ in range(max(0, warmup)):
        fn()
    samples: list[float] = []
    result: Any = None
    for _ in range(max(1, repeat)):
        start = time.perf_counter()
        result = fn()
        samples.append((time.perf_counter() - start) * 1000.0)
    return {
        "label": label,
        "n": len(samples),
        "p50_ms": round(pct(samples, 0.50), 3),
        "p95_ms": round(pct(samples, 0.95), 3),
        "mean_ms": round(statistics.fmean(samples), 3),
        "min_ms": round(min(samples), 3),
        "max_ms": round(max(samples), 3),
        "samples_ms": [round(v, 3) for v in samples],
        "result": result,
    }


def measure_async(fn: Callable[[], Any], *, repeat: int = 5, warmup: int = 1,
                  label: str = "") -> dict[str, Any]:
    async def runner() -> dict[str, Any]:
        for _ in range(max(0, warmup)):
            await fn()
        samples: list[float] = []
        result: Any = None
        for _ in range(max(1, repeat)):
            start = time.perf_counter()
            result = await fn()
            samples.append((time.perf_counter() - start) * 1000.0)
        return {
            "label": label,
            "n": len(samples),
            "p50_ms": round(pct(samples, 0.50), 3),
            "p95_ms": round(pct(samples, 0.95), 3),
            "mean_ms": round(statistics.fmean(samples), 3),
            "min_ms": round(min(samples), 3),
            "max_ms": round(max(samples), 3),
            "samples_ms": [round(v, 3) for v in samples],
            "result": result,
        }

    return asyncio.run(runner())


def emit(report: dict[str, Any]) -> None:
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))


# ------------------------------------------------------------------ 合成夹具


def synthetic_exam_text(count: int = 20) -> str:
    """合成数学卷文本：选择/多选/填空/解答混排，含公式、表格与答案区。"""
    lines: list[str] = [
        "2026 年秋季学期高一年级期中考试数学试卷",
        "注意事项：1. 本试卷满分 150 分；2. 考试时间 120 分钟。",
        "一、选择题：本题共 8 小题，每小题 5 分。",
    ]
    for no in range(1, min(count, 20) + 1):
        lines.append(
            "%d．已知集合 $A=\\{x|x^2-3x+2<0\\}$，集合 $B=\\{x|\\log_2 x>0\\}$，"
            "则 $A\\cap B=$（　　）" % no)
        lines.append("A．$(1,2)$　B．$(0,1)$　C．$(2,3)$　D．$\\varnothing$")
    lines.append("二、填空题：本题共 4 小题。")
    for no in range(21, min(count, 24) + 1):
        lines.append(
            "%d．已知向量 $\\vec{a}=(1,2)$，$\\vec{b}=(x,4)$，若 $\\vec{a}\\parallel\\vec{b}$，"
            "则 $x=$______．" % no)
    lines.append("三、解答题：本题共 3 小题。")
    for no in range(25, min(count, 27) + 1):
        lines.append(
            "%d．已知函数 $f(x)=x^2-2ax+3$，求函数在区间 $[0,2]$ 上的最小值，"
            "并证明其单调性。" % no)
        lines.append("（1）求 $f(1)$；（2）若 $f(x)\\ge 0$ 恒成立，求 $a$ 的取值范围。")
    return "\n".join(lines)


def synthetic_answer_text(count: int = 20) -> str:
    lines = ["参考答案与解析"]
    for no in range(1, min(count, 8) + 1):
        lines.append("%d．A" % no)
    for no in range(21, min(count, 24) + 1):
        lines.append("%d．2" % no)
    for no in range(25, min(count, 27) + 1):
        lines.append(
            "%d．解：（1）$f(1)=4-2a$；（2）由 $\\Delta=4a^2-12\\le 0$ 得 "
            "$-\\sqrt{3}\\le a\\le\\sqrt{3}$。" % no)
    return "\n".join(lines)


def synthetic_mineru_markdown(count: int = 20) -> str:
    """MinerU 风格整卷 Markdown：试卷版 + 答案解析版，含题头、公式与图片引用。"""
    paper = [
        "# 2026 年秋季学期高一年级期中考试",
        "## 数学",
        "## 一、选择题：本题共 8 小题",
    ]
    answer: list[str] = []
    for no in range(1, count + 1):
        if no <= 8:
            paper.append("")
            paper.append(
                "%d. 已知集合 $A=\\{x|x^2-3x+2<0\\}$，$B=\\{x|\\log_2 x>0\\}$，"
                "则 $A\\cap B=$（ ）" % no)
            paper.append("A. $(1,2)$ B. $(0,1)$ C. $(2,3)$ D. $\\varnothing$")
            answer.append("%d. 【答案】A" % no)
            answer.append("【解析】由 $x^2-3x+2<0$ 得 $1<x<2$，由 $\\log_2 x>0$ 得 $x>1$，"
                          "故交集为 $(1,2)$。")
        elif no <= 12:
            paper.append("")
            paper.append("%d. 已知 $\\vec{a}=(1,2)$，$\\vec{b}=(x,4)$，若 "
                         "$\\vec{a}\\parallel\\vec{b}$，则 $x=$ ______。" % no)
            answer.append("%d. 【答案】2" % no)
            answer.append("【解析】由 $\\vec{a}\\parallel\\vec{b}$ 得 $4-2x=0$，故 $x=2$。")
        else:
            paper.append("")
            paper.append(
                "%d. 已知函数 $f(x)=x^2-2ax+3$，求在 $[0,2]$ 上的最小值。" % no)
            answer.append("%d. 【答案】$4-4a$" % no)
            answer.append("【解析】对称轴 $x=a$，讨论 $a<0$、$0\\le a\\le 2$、$a>2$ 三种情形，"
                          "综合得最小值。")
            paper.append("![](images/fig_%d.jpg)" % no)
    return "\n\n".join(paper) + "\n\n# 参考答案与解析\n\n" + "\n\n".join(answer)


def synthetic_png_bytes(width: int = 900, height: int = 1200, *,
                        seed: int = 0, dark: bool = True) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    color = (30, 30, 30) if dark else (235, 235, 235)
    for row in range(40, height - 40, 32):
        draw.line([(60, row), (width - 60, row)], fill=color, width=2)
        for col in range(60, width - 80, 18):
            if (col // 18 + seed) % 7 == 0:
                draw.rectangle([col, row - 8, col + 8, row + 3], fill=color)
    if not dark:
        draw.rectangle([width // 3, height // 3, width * 2 // 3, height * 2 // 3],
                       outline=(230, 230, 230), width=3)
    import io

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def synthetic_text_pdf(pages: int = 3, lines_per_page: int = 30) -> bytes:
    """最小多页文本层 PDF（Helvetica ASCII 行），不依赖外部 PDF 库。"""
    page_objects: list[int] = []
    objects: list[bytes] = []
    # object 1 catalog, 2 pages; pages start at 3
    font_no = 3 + pages * 2
    for index in range(pages):
        page_no = 3 + index * 2
        content_no = page_no + 1
        page_objects.append(page_no)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Contents " + str(content_no).encode() + b" 0 R "
            b"/Resources << /Font << /F1 " + str(font_no).encode() + b" 0 R >> >> >>")
        chunks = []
        for line in range(lines_per_page):
            text = "Question %d Line %d: Solve the equation x + %d = %d and verify." % (
                index + 1, line + 1, line + 1, line + 2)
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            y = 790 - line * 24
            chunks.append("BT /F1 11 Tf 60 %d Td (%s) Tj ET" % (y, escaped))
        stream = "\n".join(chunks).encode("latin-1")
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
                       + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids = " ".join("%d 0 R" % no for no in page_objects)
    header = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, pages)).encode(),
    ]
    all_objects = header + objects
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(all_objects, 1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % number).encode() + body + b"\nendobj\n"
    xref = len(out)
    out += ("xref\n0 %d\n0000000000 65535 f \n" % (len(all_objects) + 1)).encode()
    for offset in offsets[1:]:
        out += ("%010d 00000 n \n" % offset).encode()
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(all_objects) + 1, xref)).encode()
    return bytes(out)


def synthetic_image_pdf(pages: int = 3) -> bytes:
    """图片型 PDF（无文本层）：用 Pillow 写多页扫描样张。"""
    import io

    from PIL import Image

    images = []
    for index in range(pages):
        image = Image.open(io.BytesIO(synthetic_png_bytes(600, 820, seed=index)))
        images.append(image.convert("RGB"))
    buffer = io.BytesIO()
    images[0].save(buffer, format="PDF", resolution=150.0, save_all=True,
                   append_images=images[1:])
    return buffer.getvalue()
