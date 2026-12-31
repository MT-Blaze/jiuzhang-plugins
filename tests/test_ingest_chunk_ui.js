/**
 * 无上限入站：插件收集筐分块提交、分块轮询与结果聚合回归（Node 直跑）。
 *
 *   node tests/test_ingest_chunk_ui.js
 *
 * 钉住：
 *   1. ingestEntries 把 45 份文件按 20 份一批顺序提交，聚合 batch_ids/saved_ids/warnings/skipped；
 *   2. basketGo 逐块读文件、逐块提交（不一次性把 45 份都读成 data_url），进度显示已提交 x/总数；
 *   3. 被文件级查重挡下的 skipped 仍留在收集筐并打标；
 *   4. 进度轮询在 ≤40 个批次时带 ids；>40 时改走一次无 ids 汇总（活动批次 + done_ids），不再分 15 次请求。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const EDITOR = path.join(ROOT, "src/org.jiuzhang.editor/dist");

global.window = global;
if (typeof global.addEventListener !== "function") global.addEventListener = () => {};

function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.nodeValue;
  return (node.childNodes || []).map(textOf).join("");
}

function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    title: "",
    value: "",
    disabled: false,
    hidden: false,
    _listeners: {},
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    removeAttribute(key) { delete this.attrs[key]; },
    addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); },
    focus() {},
    select() {},
    contains(target) {
      let cur = target;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    },
    closest(selector) {
      const wanted = String(selector).split(",").map((part) => part.trim());
      let cur = this;
      while (cur && cur.nodeType === 1) {
        const classes = String(cur.className || "").split(/\s+/);
        const hit = wanted.some((sel) => sel.charAt(0) === "."
          && classes.indexOf(sel.slice(1)) >= 0);
        if (hit) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
  };
  let textContent = text == null ? "" : String(text);
  Object.defineProperty(node, "textContent", {
    get() { return this.childNodes.length ? textOf(this) : textContent; },
    set(value) { textContent = String(value); this.childNodes.length = 0; },
  });
  return node;
}

global.document = {
  createElement: (tag) => makeEl(tag),
  createElementNS: (ns, tag) => makeEl(tag),
  createTextNode: (value) => ({
    nodeType: 3, nodeValue: String(value), textContent: String(value), childNodes: [],
  }),
  getElementById: () => null,
};

// Node 没有 FileReader：按 file._text 直接产出 data URL。
global.FileReader = function FakeFileReader() {
  this.result = "";
  this.onload = null;
  this.onerror = null;
  this.readAsDataURL = (file) => {
    this.result = "data:text/plain;base64,"
      + Buffer.from(String((file && file._text) || ""), "utf8").toString("base64");
    if (this.onload) this.onload();
  };
};

// 轮询模块替身：记录 watchRoute 收到的批次号。
let watchedIds = [];
global.JzoEditorIntakeRoute = {
  create() {
    return {
      ROUTE_STALL_MS: 1800000,
      watchRoute(ids) { watchedIds = ids.slice(); },
    };
  },
};

new Function("window", fs.readFileSync(path.join(EDITOR, "ui_intake.js"), "utf8"))(global);
new Function("window", fs.readFileSync(path.join(EDITOR, "ui_intake_dup.js"), "utf8"))(global);

function makeDom() {
  const dom = {
    basketEl: makeEl("div"),
    basketEmptyEl: makeEl("div"),
    basketFileEl: makeEl("input"),
    basketFootEl: makeEl("div"),
    basketGoEl: makeEl("button"),
    basketListEl: makeEl("ul"),
    root: makeEl("div"),
  };
  dom.basketGoEl.textContent = "";
  return dom;
}

function makeHarness(hostCallImpl) {
  const state = {
    basket: [], slot: "stage.center", mode: "list",
    parseWorkers: 2, ingestLayoutEngine: "auto", ingestRecognizeEngine: "auto",
  };
  const logs = { dock: [], warn: [], hostCalls: [], refresh: 0 };
  const dom = makeDom();
  const intake = global.JzoEditorIntake.create({
    coreState: { state },
    cropOpen: () => false,
    dock: (text) => logs.dock.push(String(text)),
    dockWarn: (text) => logs.warn.push(String(text)),
    el: makeEl,
    errorDetail: (error) => (error && error.message) || "",
    hostCall: (method, payload, timeoutMs) => {
      logs.hostCalls.push({
        method, payload, timeoutMs,
        progressText: dom.basketGoEl.textContent,
      });
      return hostCallImpl(method, payload, timeoutMs, logs, dom, state);
    },
    modelGate: () => true,
    panelSay: (text) => logs.dock.push(String(text)),
    publish() {},
    refreshBatches() { logs.refresh += 1; },
    surfaceReport: null,
    dom,
    batchIcon: global.JzoEditorBatchView ? global.JzoEditorBatchView.icon : null,
  });
  return { state, dom, logs, intake };
}

function entry(i, name) {
  return {
    name: name || ("卷" + i + ".md"),
    data_url: "data:text/plain;base64," + Buffer.from("file-" + i).toString("base64"),
    file_mtime: 1700000000000,
    meta: {},
  };
}

function makeFileEntry(i, name) {
  const label = name || ("卷" + i + ".md");
  return {
    id: "b" + i,
    name: label,
    type: "text/markdown",
    size: 32,
    file: { name: label, size: 32, type: "text/markdown", lastModified: 1700000000000, _text: "file-" + i },
    bitmap: null,
    thumb: null,
  };
}

function batchReply(files, startId) {
  let next = startId;
  const batch_ids = [];
  const saved_ids = [];
  const skipped = [];
  const warnings = [];
  files.forEach((file) => {
    if (/^dup/.test(file.name)) {
      skipped.push({ name: file.name, batch_id: "B-000", pending_count: 1,
        approved_count: 0, done: false });
      warnings.push(file.name + "：已导入过（批次 B-000）");
      return;
    }
    const id = "B-" + String(next++).padStart(3, "0");
    batch_ids.push(id);
    saved_ids.push("p_" + id);
  });
  return { batch_id: batch_ids[0] || "", batch_ids, saved_ids, warnings, skipped,
    parsing: batch_ids.length > 0, layout_engine: "auto", recognize_engine: "auto",
    parse_workers: 2, parse_workers_effective: 2 };
}

async function testIngestEntriesChunking() {
  const progress = [];
  let counter = 101;
  const h2 = makeHarness((method, payload, timeoutMs) => {
    assert.strictEqual(method, "ingest.files");
    const reply = batchReply(payload.files, counter);
    counter += payload.files.length + 5;
    assert.strictEqual(timeoutMs, h2.intake.INGEST_TIMEOUT_MS);
    return Promise.resolve(reply);
  });
  const files = [];
  for (let i = 1; i <= 45; i += 1) files.push(entry(i, i === 25 ? "dup-25.md" : null));
  const result = await h2.intake.ingestEntries(files, "auto", "auto", {
    onProgress: (done, total) => progress.push([done, total]),
  });
  const sizes = h2.logs.hostCalls.map((call) => call.payload.files.length);
  assert.deepStrictEqual(sizes, [20, 20, 5], "按 20 份一批顺序提交");
  assert.deepStrictEqual(progress, [[20, 45], [40, 45], [45, 45]]);
  assert.strictEqual(result.batch_ids.length, 44);
  assert.strictEqual(result.saved_ids.length, 44);
  assert.strictEqual(result.skipped.length, 1);
  assert.strictEqual(result.skipped[0].name, "dup-25.md");
  assert.strictEqual(result.warnings.length, 1);
  assert.strictEqual(result.parsing, true);
  assert(h2.logs.dock.some((text) => /已收下 45 份/.test(text)));
  assert(h2.logs.warn.some((text) => /dup-25/.test(text)));
  console.log("  ingestEntries chunk/aggregate OK");
}

async function testBasketGoLazyChunked() {
  watchedIds = [];
  let next = 201;
  const h2 = makeHarness((method, payload) => {
    assert.strictEqual(method, "ingest.files");
    const reply = batchReply(payload.files, next);
    next += payload.files.length + 5;
    return Promise.resolve(reply);
  });
  for (let i = 1; i <= 45; i += 1) {
    h2.state.basket.push(makeFileEntry(i, i === 3 ? "dup-3.md" : null));
  }
  h2.intake.renderBasket();
  assert.strictEqual(h2.state.basket.length, 45);
  const result = await h2.intake.basketGo();
  const calls = h2.logs.hostCalls.filter((call) => call.method === "ingest.files");
  const sizes = calls.map((call) => call.payload.files.length);
  assert.deepStrictEqual(sizes, [20, 20, 5], "逐块读、逐块提交");
  assert.strictEqual(result.batch_ids.length, 44);
  assert.strictEqual(result.skipped.length, 1);
  // 进度：第 2 批开始前按钮已显示 20/45，第 3 批前显示 40/45。
  assert(calls[1].progressText.indexOf("已提交 20/45") >= 0, calls[1].progressText);
  assert(calls[2].progressText.indexOf("已提交 40/45") >= 0, calls[2].progressText);
  assert(h2.dom.basketGoEl.getAttribute("aria-label").indexOf("45 / 45") >= 0);
  // 文件级查重挡下的仍是收集筐里唯一保留的一行，其余已清掉。
  assert.strictEqual(h2.state.basket.length, 1);
  assert.strictEqual(h2.state.basket[0].name, "dup-3.md");
  assert.strictEqual(h2.state.basket[0].duplicateBatch, "B-000");
  assert.strictEqual(watchedIds.length, 44, "聚合后的全部批次号都交给进度轮询");
  assert(h2.logs.refresh >= 1, "完成后照旧刷新批次列表");
  assert(h2.logs.dock.some((text) => /已收下 45 份/.test(text)));
  console.log("  basketGo chunked/keepSkipped/progress OK");
}

function testRoutePollChunking() {
  const src = fs.readFileSync(path.join(EDITOR, "ui_intake_route.js"), "utf8");
  new Function("window", src)(global);
  const ids = [];
  for (let i = 1; i <= 85; i += 1) ids.push("B-" + String(i).padStart(3, "0"));
  const calls = [];
  let refresh = 0;
  const moduleApi = global.JzoEditorIntakeRoute.create({
    applyWorkersStatus() {},
    dock() {},
    dockWarn() {},
    errorDetail: () => "",
    hostCall(method, payload) {
      assert.strictEqual(method, "pending.batch_progress");
      if (payload.ids !== undefined) {
        assert(payload.ids.length <= 40, "单次请求不超过宿主 40 项上限");
        calls.push(payload.ids.length);
        return Promise.resolve({
          batches: payload.ids.map((id) => ({
            batch_id: id, pending_count: 1, total: 1,
            route: { done: true, progress: [{ seq: 1, text: "完成" }] },
          })),
          parse_workers: { requested: 2, effective: 2, auto_limited: false },
        });
      }
      calls.push("summary");
      return Promise.resolve({
        batches: [],
        done_ids: ids.slice(),
        parse_workers: { requested: 2, effective: 2, auto_limited: false },
      });
    },
    refreshBatches() { refresh += 1; },
    surfaceReport() {},
  });
  return new Promise((resolve, reject) => {
    try {
      moduleApi.watchRoute(ids);
      setTimeout(() => {
        try {
          assert.deepStrictEqual(calls, ["summary"], ">40 批改用一次无 ids 汇总");
          assert(refresh >= 1, "收口后刷新批次列表");
          assert.strictEqual(moduleApi.routeWatch.ids.length, 0, "全部 done 后收摊");
          console.log("  routePoll summary OK");
          resolve();
        } catch (error) { reject(error); }
      }, 80);
    } catch (error) { reject(error); }
  });
}

(async () => {
  await testIngestEntriesChunking();
  await testBasketGoLazyChunked();
  await testRoutePollChunking();
  console.log("test_ingest_chunk_ui.js OK");
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
