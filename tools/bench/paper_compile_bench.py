"""组卷排版 XeLaTeX 编译 / 导出 / 预览 基准（真实 xelatex，外部等待单列）。

用法（插件仓根目录，用底座 .venv 解释器）：
    ../jiuzhang-operator/.venv/Scripts/python.exe tools/bench/paper_compile_bench.py
    ... --json out.json
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib
import json
import platform
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._bootstrap_paper import PAPER_ROOT, load_paper_backend, make_context  # noqa: E402

BACKEND = load_paper_backend()
PKG = BACKEND.__name__ + ".papergen"
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def pmod(name: str):
    return importlib.import_module(f"{PKG}.{name}")


def _question(qid: str, qtype: str, stem: str, **extra):
    document = {
        "schema_version": "3.2", "id": qid, "stem_key": "s_" + qid[2:],
        "prompt": "", "ordinal": 1, "type": qtype, "stem": stem,
        "difficulty": "L3", "meta": {"status": "published", "revision": 1},
    }
    document.update(extra)
    return document


def _payload(normalize, latex_content):
    questions = [
        {"question": _question(
            "q_00000001", "single_choice", "已知 $1+1=$，则结果为",
            options=[{"key": "A", "content": "1"}, {"key": "B", "content": "2"},
                     {"key": "C", "content": "3"}, {"key": "D", "content": "4"}],
            answer={"kind": "choice", "choice_keys": ["B"], "final": "B"},
            solution="因为 $1+1=2$，故选 B。"), "score": 5},
        {"question": _question(
            "q_00000002", "multiple_choice", "下列正确的是",
            options=[{"key": "A", "content": "$1>0$"}, {"key": "B", "content": "$2>0$"},
                     {"key": "C", "content": "$-1>0$"}, {"key": "D", "content": "$0>1$"}],
            answer={"kind": "choice", "choice_keys": ["A", "B"]},
            solution="A、B 显然成立。"), "score": 5},
        {"question": _question(
            "q_00000003", "fill_blank", "若 $x=2$，则 $2x=$\\fillin，且 $x^2=$\\fillin。",
            answer={"kind": "text", "content": "$4$；$4$"},
            solution="代入计算得 $4$ 与 $4$。"), "score": 5},
        {"question": _question(
            "q_00000004", "solution", "已知函数 $f(x)=x^2$，求 $f(2)$。",
            answer={"kind": "text", "content": "$4$"},
            solutions=[
                {"title": "代入法", "content": "直接代入 $x=2$ 得 $f(2)=4$。", "is_primary": False},
                {"title": "定义法", "content": "按函数定义计算得 $f(2)=2^2=4$。", "is_primary": True},
            ]), "score": 12},
        {"question": _question(
            "q_00000005", "proof", "证明：若 $a>b$，则 $a-b>0$。",
            answer={"kind": "proof", "content": "由实数序公理即得。"},
            solution="由定义 $a>b \\iff a-b>0$。"), "score": 12},
    ]
    config = normalize.normalize_config({"paper_type": "exam"}, fallback_type="exam")
    return {"title": "基准测试卷", "subtitle": "第一单元", "config": config,
            "questions": questions}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    normalize = pmod("normalize")
    latex_gen = pmod("latex_gen")
    latex_compile = pmod("latex_compile")
    preview_store = pmod("preview_store")
    export_service = pmod("export_service")
    runtime = pmod("runtime")

    tmp = tempfile.TemporaryDirectory(prefix="paper-bench-")
    data = Path(tmp.name)
    context = make_context("org.jiuzhang.paper-gen", PAPER_ROOT, data)
    runtime.configure(context)
    (data / "uploads").mkdir(parents=True, exist_ok=True)
    (data / "uploads" / "img_bench.png").write_bytes(TINY_PNG)

    payload = _payload(normalize, pmod("latex_content"))
    payload["questions"][3]["question"]["stem"] = (
        "已知函数 $f(x)=x^2$，求 $f(2)$。\n![图](/static/uploads/img_bench.png)")
    payload["questions"][3]["question"]["images"] = [
        {"id": "img_bench", "role": "stem", "uri": "/static/uploads/img_bench.png"}]
    prepared = export_service.prepare_export(payload)
    collector = export_service._collector()
    tex = latex_gen.build_document(prepared, mode="student", collector=collector)
    images = collector.paths()
    tex_digest = hashlib.sha256(tex.encode("utf-8")).hexdigest()[:16]

    real_run = subprocess.run
    counter = {"n": 0}
    count_lock = threading.Lock()

    def counting_run(*a, **kw):
        cmd = a[0] if a else kw.get("args")
        exe = str(cmd[0]).lower() if cmd else ""
        if exe.endswith("xelatex") or exe.endswith("xelatex.exe"):
            with count_lock:
                counter["n"] += 1
        return real_run(*a, **kw)

    results: dict[str, dict] = {}

    # 1) 冷编译
    latex_compile.clear_cache()
    subprocess.run = counting_run
    counter["n"] = 0
    t0 = time.perf_counter()
    cold = latex_compile.compile_tex(tex, images)
    cold_ms = (time.perf_counter() - t0) * 1000
    cold_calls = counter["n"]
    subprocess.run = real_run
    # 2) 热命中
    subprocess.run = counting_run
    counter["n"] = 0
    t0 = time.perf_counter()
    hot = latex_compile.compile_tex(tex, images)
    hot_ms = (time.perf_counter() - t0) * 1000
    hot_calls = counter["n"]
    subprocess.run = real_run
    results["compile_single"] = {
        "cold_ms": round(cold_ms, 2), "hot_ms": round(hot_ms, 2),
        "cold_xelatex_calls": cold_calls, "hot_xelatex_calls": hot_calls,
        "ok": bool(cold["ok"] and hot["ok"]), "cached_hot": bool(hot["cached"]),
        "pdf_bytes": len(cold["pdf"] or b""), "tex_digest": tex_digest,
    }

    # 3) 并发同内容编译（4 线程同时请求同一份 tex）
    latex_compile.clear_cache()
    subprocess.run = counting_run
    counter["n"] = 0
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        outs = list(pool.map(lambda _: latex_compile.compile_tex(tex, images), range(4)))
    conc_ms = (time.perf_counter() - t0) * 1000
    conc_calls = counter["n"]
    subprocess.run = real_run
    results["compile_concurrent_same"] = {
        "wall_ms": round(conc_ms, 2), "xelatex_calls": conc_calls,
        "all_ok": all(item["ok"] for item in outs),
        "all_cached_flags": [bool(item["cached"]) for item in outs],
    }

    # 4) 预览冷/热（含 pdfinfo + publish）
    latex_compile.clear_cache()
    preview_store.clear()
    t0 = time.perf_counter()
    prev_cold = export_service.compile_preview(payload, "student")
    preview_cold_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    prev_hot = export_service.compile_preview(payload, "student")
    preview_hot_ms = (time.perf_counter() - t0) * 1000
    results["preview_student"] = {
        "cold_ms": round(preview_cold_ms, 2), "hot_ms": round(preview_hot_ms, 2),
        "cold_cached": bool(prev_cold.get("cached")),
        "hot_cached": bool(prev_hot.get("cached")),
        "page_count": int(prev_cold.get("page_count") or 0),
    }

    # 5) 页面渲染冷/热
    pid = prev_cold["preview_id"]
    t0 = time.perf_counter()
    png1 = preview_store.render_page(pid, 1)
    render_cold = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    png2 = preview_store.render_page(pid, 1)
    render_hot = (time.perf_counter() - t0) * 1000
    results["preview_render_page"] = {
        "cold_ms": round(render_cold, 2), "hot_ms": round(render_hot, 2),
        "png_bytes": len(png1), "png_ok": png1.startswith(b"\x89PNG"),
        "same_bytes": png1 == png2,
    }

    # 6) 一键打包冷/热（3 个 PDF + 2 个 Word）
    latex_compile.clear_cache()
    subprocess.run = counting_run
    counter["n"] = 0
    t0 = time.perf_counter()
    bundle_cold = export_service.export_target(payload, "bundle")
    bundle_cold_ms = (time.perf_counter() - t0) * 1000
    bundle_cold_compile_calls = counter["n"]
    counter["n"] = 0
    t0 = time.perf_counter()
    bundle_hot = export_service.export_target(payload, "bundle")
    bundle_hot_ms = (time.perf_counter() - t0) * 1000
    bundle_hot_compile_calls = counter["n"]
    subprocess.run = real_run
    names = sorted(zipfile.ZipFile(BytesIO(bundle_cold["data"])).namelist())
    results["export_bundle"] = {
        "cold_ms": round(bundle_cold_ms, 2), "hot_ms": round(bundle_hot_ms, 2),
        "cold_xelatex_calls": bundle_cold_compile_calls,
        "hot_xelatex_calls": bundle_hot_compile_calls,
        "entries": names, "ok": names == sorted(
            zipfile.ZipFile(BytesIO(bundle_hot["data"])).namelist()),
    }

    output = {
        "host": platform.platform(),
        "xelatex": latex_compile.find_xelatex() or "",
        "payload_questions": len(payload["questions"]),
        "results": results,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(output, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    tmp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
