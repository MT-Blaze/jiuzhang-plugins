"""录题工作台前端基准：首屏加载 / 批次打开 / 筛选交互（真实 Chromium）。

- 静态口径：index.html 引用的脚本 / 样式文件数、字节数、首屏 vs 非首屏分类；
- 真机口径：Playwright 起本地 HTTP 服务，把 editor dist 装进 iframe，父页面模拟宿主
  postMessage 协议应答（pending.batch_list / pending.list / draft.load 等），
  量「iframe 加载 → 批次列表渲染完成」「点开批次 → 三栏渲染完成」「筛选切换」；
- 不联网、不碰真实 data/；合成 30 个批次 × 每批 20 题。

用法：
  python tools/bench/editor_frontend_bench.py --runs 3 --json out.json
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import mimetypes
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import editor_bench_util as util  # noqa: E402

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}


def _question(pid: str, number: int) -> dict[str, Any]:
    stem = ("第 %d 题：已知集合 $A=\\{x|x^2-3x+2<0\\}$，集合 "
            "$B=\\{x|\\log_2 x>0\\}$，则 $A\\cap B=$（　　）。" % number)
    return {
        "schema_version": "3.2",
        "id": pid,
        "type": "single_choice",
        "stem_key": "s_" + pid,
        "prompt": "",
        "ordinal": 1,
        "stem": stem,
        "difficulty": "L2",
        "options": [{"key": key, "content": "$%d$" % index}
                    for index, key in enumerate("ABCD", start=1)],
        "answer": {"kind": "choice", "choice_keys": ["A"], "final": "A"},
        "solution": "由交集定义可得 $A\\cap B=(1,2)$，故选 A。",
        "source": {"question_no": str(number), "paper_title": "合成样卷"},
        "meta": {"created_at": "2026-12-24T10:00:00+08:00",
                 "updated_at": "2026-12-24T10:00:00+08:00", "revision": 1,
                 "status": "draft"},
    }


def synthetic_payloads(batch_count: int = 30, per_batch: int = 20) -> dict[str, Any]:
    batches = []
    listings: dict[str, dict[str, Any]] = {}
    for index in range(1, batch_count + 1):
        batch_id = "B-%03d" % index
        # 最新的 27 批待审、最早的 3 批已审完：列表默认新的在前，首行可点；筛选能减行。
        pending_count = 0 if index <= 3 else per_batch
        batches.append({
            "batch_id": batch_id,
            "label": "2026-12-24 第%d批" % index,
            "source_name": "2026年秋季学期高一年级期中考试数学试卷_%d.pdf" % index,
            "created_at": "2026-12-24T10:%02d:00+08:00" % (index % 60),
            "updated_at": "2026-12-24T10:%02d:30+08:00" % (index % 60),
            "parse_started_at": "2026-12-24T10:%02d:00+08:00" % (index % 60),
            "total": per_batch,
            "pending_count": pending_count,
            "approved_count": per_batch - pending_count,
            "done": True,
            "page_only": False,
            "scan_batch": False,
            "page_count": 3,
            "queued": False,
            "route": {"done": True, "phase": "done", "channel": "text",
                      "note": "文本层直取"},
            "meta": {"subject": "数学", "grade": "高一",
                     "exam_type": "期中", "year": 2026},
        })
        items = []
        for q_index in range(1, per_batch + 1):
            pid = "p_%03d%03d" % (index, q_index)
            items.append({
                "id": pid, "batch_id": batch_id, "page_no": 1,
                "origin": "ingest", "assets": [],
                "question": _question(pid, q_index),
            })
        listings[batch_id] = {
            "items": items,
            "page_images": [{"name": "pimg_bench.png",
                             "uri": "/static/pending/pimg_bench.png", "page": 1}],
            "scan_batch": False, "page_only": False,
            "route": {"done": True, "phase": "done", "channel": "text",
                      "note": "文本层直取"},
        }
    return {"batches": batches, "listings": listings}


def static_metrics() -> dict[str, Any]:
    index = util.EDITOR_DIST / "index.html"
    html = index.read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)="([^"]+)"', html)
    js = [ref for ref in refs if ref.endswith(".js") and not ref.startswith("/static/")]
    css = [ref for ref in refs if ref.endswith(".css")]
    host_js = [ref for ref in refs if ref.endswith(".js") and ref.startswith("/static/")]
    dist_js = [p for p in util.EDITOR_DIST.rglob("*.js")]
    dist_css = [p for p in util.EDITOR_DIST.rglob("*.css")]

    def size_of(names: list[str]) -> int:
        total = 0
        for name in names:
            path = util.EDITOR_DIST / name.lstrip("./")
            if path.is_file():
                total += path.stat().st_size
        return total

    return {
        "index_html_bytes": len(html.encode("utf-8")),
        "script_tags": len(js) + len(host_js),
        "own_script_tags": len(js),
        "host_script_tags": len(host_js),
        "style_tags": len(css),
        "own_js_files_on_disk": len(dist_js),
        "own_css_files_on_disk": len(dist_css),
        "own_js_bytes_on_disk": sum(p.stat().st_size for p in dist_js),
        "own_css_bytes_on_disk": sum(p.stat().st_size for p in dist_css),
        "own_script_bytes_in_html": size_of(js),
        "own_css_bytes_in_html": size_of(css),
        "own_total_bytes_first_screen": (size_of(js) + size_of(css)
                                         + len(html.encode("utf-8"))),
        "norm_console_extra": {
            "js": ["norm/client.js", "norm/dialog.js", "norm/norm_dict.js",
                   "norm/norm_inbox.js"],
            "css": ["norm/dialog.css", "norm/norm.css"],
        },
        "references": refs,
    }


class _Handler(BaseHTTPRequestHandler):
    payload: dict[str, Any] = {}
    page_png: bytes = b""
    request_log: list[tuple[str, int]] = []

    def log_message(self, *args: Any) -> None:  # 静默访问日志
        return

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/harness.html":
            self._send_html(_harness_html(self.payload))
            return
        if path == "/static/pending/pimg_bench.png":
            self._send_bytes(self.page_png, "image/png")
            return
        if path.startswith("/plugin/"):
            rel = path[len("/plugin/"):]
            target = (util.EDITOR_DIST / rel).resolve()
            if not str(target).startswith(str(util.EDITOR_DIST.resolve())):
                self.send_error(403)
                return
            mime = MIME.get(target.suffix) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            self._send_file(target, mime)
            return
        if path.startswith("/static/"):
            if path == "/static/pending/pimg_bench.png":
                self._send_bytes(self.page_png, "image/png")
                return
            target = (util.OPERATOR_ROOT / path.lstrip("/")).resolve()
            static_root = (util.OPERATOR_ROOT / "static").resolve()
            if not str(target).startswith(str(static_root)):
                self.send_error(403)
                return
            mime = MIME.get(target.suffix) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            self._send_file(target, mime)
            return
        self.send_error(404)

    def _send_file(self, target: Path, mime: str) -> None:
        if not target.is_file():
            self.send_error(404)
            return
        data = target.read_bytes()
        self.request_log.append((self.path, len(data)))
        self._send_bytes(data, mime, cache="public, max-age=3600")

    def _send_bytes(self, data: bytes, mime: str, cache: str = "no-store") -> None:
        if not data:
            data = b""
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, html: str) -> None:
        data = html.encode("utf-8")
        self.request_log.append((self.path, len(data)))
        self._send_bytes(data, "text/html; charset=utf-8")


def _harness_html(payload: dict[str, Any]) -> str:
    data_json = json.dumps(payload, ensure_ascii=False)
    template = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>editor-bench-harness</title>
<style>html,body{margin:0;height:100%}iframe{width:1280px;height:900px;border:0}</style>
</head><body>
<iframe id="frame" src="/plugin/index.html"></iframe>
<script>
(function () {
  "use strict";
  var BATCHES = (__DATA__).batches;
  var LISTINGS = (__DATA__).listings;
  var frame = document.getElementById("frame");
  var marks = window.__marks = {};
  var navStart = performance.now();
  var resourceLog = [];
  var requestCount = 0;
  function now() { return performance.now(); }
  window.__requestLog = [];

  function reply(id, result, ok) {
    frame.contentWindow.postMessage({
      protocol: "jzo-plugin/1", id: id, kind: "response",
      ok: ok !== false, result: ok === false ? undefined : (result || {}),
      error: ok === false ? { code: "BENCH", message: "bench" } : undefined
    }, "*");
  }
  function handle(method, payload) {
    window.__requestLog.push(method);
    requestCount += 1;
    if (method === "pending.batch_list") return { batches: BATCHES };
    if (method === "pending.list") return LISTINGS[payload && payload.batch_id] || { items: [], page_images: [] };
    if (method === "draft.load") return { value: null };
    if (method === "draft.save") return { saved: true };
    if (method === "pending.batch_duplicates") return { groups: [], drop_ids: [], recompute: [] };
    if (method === "models.registry_status") return { entries: [], seats: {}, catalog: [] };
    if (method === "meta.region_picks") return { picks: [] };
    if (method === "meta.schools") return { items: [] };
    if (method === "bank.engine_knowledge") return { items: [] };
    if (method === "bank.engine_meta") return { modules: [], difficulties: [] };
    if (method === "ui.params.set") {
      // 宿主收到参数设置后会广播 ui.params.changed 回来；辅助栏【返回列表】靠这一跳。
      var values = (payload && payload.params) || {};
      var sender = (payload && payload.plugin_id) || "org.jiuzhang.editor";
      var revisions = (payload && payload.snapshot) || {};
      setTimeout(function () {
        frame.contentWindow.postMessage({
          protocol: "jzo-plugin/1", kind: "notification",
          event: "ui.params.changed",
          payload: { values: values, pluginId: sender, revisions: revisions }
        }, "*");
      }, 0);
      return {};
    }
    return {};
  }
  window.addEventListener("message", function (event) {
    var msg = event.data;
    if (!msg || typeof msg !== "object") return;
    if (msg.kind === "request") {
      reply(msg.id, handle(msg.method || "", msg.payload || {}), true);
      return;
    }
    if (msg.kind === "response" && msg.id === "activate") {
      marks.activateResponse = now();
    }
  });
  function activate() {
    marks.activateSent = now();
    frame.contentWindow.postMessage({
      protocol: "jzo-plugin/1", id: "activate", kind: "request",
      method: "plugin.activate", payload: { slot: "stage.center" }
    }, "*");
  }
  frame.addEventListener("load", function () {
    marks.loaded = now();
    activate();
  });
  function waitFor(fn, timeoutMs) {
    var start = now();
    var limit = timeoutMs || 15000;
    return new Promise(function (resolve, reject) {
      function tick() {
        var value = null;
        try { value = fn(); } catch (error) { value = null; }
        if (value) { resolve({ ms: now() - start, value: value }); return; }
        if (now() - start > limit) { reject(new Error("timeout")); return; }
        setTimeout(tick, 5);
      }
      tick();
    });
  }
  window.benchFirstScreen = function () {
    var doc = frame.contentDocument;
    var start = now();
    return waitFor(function () {
      var rows = doc.querySelectorAll("#edBatchList > .ed-batch-row");
      return rows.length >= 5 ? rows.length : 0;
    }, 20000).then(function (res) {
      return { ms: res.ms, rows: res.value,
               startupMs: now() - (marks.loaded || start),
               navToRowsMs: now() - navStart,
               iframeLoadedMs: (marks.loaded || 0) - navStart,
               requests: requestCount };
    });
  };
  window.benchOpenFirstBatch = function () {
    var doc = frame.contentDocument;
    var button = doc.querySelector("#edBatchList .ed-batch-open:not([disabled])")
      || doc.querySelector("#edBatchList .ed-batch-open");
    if (!button) throw new Error("no batch open button");
    var start = now();
    button.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: frame.contentWindow }));
    return waitFor(function () {
      var root = doc.getElementById("edRoot");
      if (!root || root.getAttribute("data-mode") !== "review") return 0;
      var source = doc.getElementById("edSourceBody");
      var render = doc.getElementById("edRenderBody");
      var sourceText = source ? (source.textContent || "").trim().length : 0;
      var renderText = render ? (render.textContent || "").trim().length : 0;
      return (sourceText > 20 && renderText > 20) ? (sourceText + renderText) : 0;
    }, 20000).then(function (res) {
      return { ms: res.ms, chars: res.value, requests: window.__requestLog.slice() };
    });
  };
  window.benchFilterToggle = function () {
    var doc = frame.contentDocument;
    // 辅助栏在宿主另一帧；真实宿主在它发 ui.params.set 后广播 ui.params.changed。
    // 这里直接广播同一事件，量画布回列表 + 点筛选的耗时。
    frame.contentWindow.postMessage({
      protocol: "jzo-plugin/1", kind: "notification",
      event: "ui.params.changed",
      payload: { values: { view: "list" }, pluginId: "org.jiuzhang.editor", revisions: {} }
    }, "*");
    return waitFor(function () {
      var root = doc.getElementById("edRoot");
      return root && root.getAttribute("data-mode") === "list";
    }, 10000).then(function () {
      var filter = doc.querySelector(".ed-batch-only-pending");
      if (!filter) throw new Error("no filter button");
      var before = doc.querySelectorAll("#edBatchList > .ed-batch-row").length;
      var start = now();
      filter.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: frame.contentWindow }));
      return waitFor(function () {
        var rows = doc.querySelectorAll("#edBatchList > .ed-batch-row");
        return rows.length > 0 && rows.length < before ? rows.length : 0;
      }, 10000).then(function (res) {
        return { ms: res.ms, rows: res.value, before: before };
      });
    });
  };
  window.benchCollectResources = function () {
    var win = frame.contentWindow;
    try {
      var entries = win.performance.getEntriesByType("resource");
      return entries.map(function (entry) {
        return { name: entry.name.split("/").slice(-1)[0], type: entry.initiatorType,
                 size: entry.transferSize || entry.decodedBodySize || 0,
                 duration: entry.duration };
      });
    } catch (error) { return []; }
  };
})();
</script>
</body></html>"""
    return template.replace("__DATA__", data_json)


def run_browser(runs: int = 3, batch_count: int = 30, per_batch: int = 20) -> dict[str, Any]:
    import os
    import shutil
    import tempfile

    # Chromium 的临时目录要真实可写：本机 C:\Users\...\Temp 对子进程可能 EPERM，
    # 统一指到 Python 可写的临时目录（退出时清理），避免启动失败或写进仓库。
    pw_tmp = tempfile.mkdtemp(prefix="jzo-pw-bench-")
    previous_env = {key: os.environ.get(key) for key in ("TEMP", "TMP", "TMPDIR")}
    os.environ["TEMP"] = os.environ["TMP"] = os.environ["TMPDIR"] = pw_tmp
    server = None
    try:
        from playwright.sync_api import sync_playwright

        util.bootstrap()
        payload = synthetic_payloads(batch_count, per_batch)
        png = util.synthetic_png_bytes(400, 560, dark=True)
        _Handler.payload = payload
        _Handler.page_png = png
        _Handler.request_log = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        runs_out: list[dict[str, Any]] = []
        console_errors: list[str] = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            for run in range(max(1, runs)):
                page = browser.new_page(viewport={"width": 1360, "height": 960})
                page.on("pageerror", lambda error: console_errors.append(str(error)))
                t0 = time.perf_counter()
                page.goto("http://127.0.0.1:%d/harness.html" % port,
                          wait_until="load", timeout=30000)
                first = page.evaluate("window.benchFirstScreen()")
                open_ms = page.evaluate("window.benchOpenFirstBatch()")
                filter_ms = page.evaluate("window.benchFilterToggle()")
                resources = page.evaluate("window.benchCollectResources()")
                wall_ms = (time.perf_counter() - t0) * 1000.0
                runs_out.append({
                    "run": run + 1,
                    "first_screen": first,
                    "open_batch": open_ms,
                    "filter_toggle": filter_ms,
                    "wall_ms": round(wall_ms, 2),
                    "resource_count": len(resources),
                    "resource_bytes": sum(int(item.get("size") or 0)
                                          for item in resources),
                })
                page.close()
            browser.close()
        return {
            "runs": runs_out,
            "console_errors": console_errors[:10],
            "server_requests": len(_Handler.request_log),
            "server_bytes": sum(size for _path, size in _Handler.request_log),
            "synthetic": {"batches": batch_count, "questions_per_batch": per_batch,
                          "mode": "mock host + synthetic data (no network)"},
        }
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(pw_tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--batches", type=int, default=30)
    parser.add_argument("--per-batch", type=int, default=20)
    parser.add_argument("--static-only", action="store_true")
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    report: dict[str, Any] = {"static": static_metrics()}
    if not args.static_only:
        try:
            report["browser"] = run_browser(args.runs, args.batches, args.per_batch)
        except Exception as exc:  # noqa: BLE001
            import traceback

            report["browser_error"] = "%s: %s" % (type(exc).__name__, exc)
            report["browser_traceback"] = traceback.format_exc()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
