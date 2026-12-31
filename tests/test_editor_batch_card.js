/**
 * 待审核批次卡片扫描态文案回归（Node 直跑，最小 DOM 替身，不依赖浏览器）。
 *
 *   node tests/test_editor_batch_card.js
 *
 * 钉住 B-248 场景：PDF 扫描批次正在整卷自动识别（route.phase=parsing / done=false），
 * 此刻 pending/total 都还是 0，但卡片不得再显示早已废弃的「待框选」：
 *   1. 解析中扫描卷：显示「原卷 N 页 · 解析中」，沙漏标 running，行可点；
 *   2. 排队中扫描卷：显示「原卷 N 页 · 等待解析」；
 *   3. 解析结束仍无题（page_only 兜底）：显示「原卷 N 页 · 暂无题目」，不再说待框选；
 *   4. 正常批次：待审 N / M 照旧。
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
  if (node.childNodes && node.childNodes.length) return node.childNodes.map(textOf).join("");
  return node._storedText || "";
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
    style: {},
    _listeners: {},
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      const at = this.childNodes.indexOf(child);
      if (at >= 0) {
        this.childNodes.splice(at, 1);
        child.parentNode = null;
      }
      return child;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    addEventListener(type, fn) {
      (this._listeners[type] = this._listeners[type] || []).push(fn);
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    get firstChild() { return this.childNodes[0] || null; },
  };
  node._storedText = text == null ? "" : String(text);
  Object.defineProperty(node, "textContent", {
    get() { return textOf(this); },
    set(value) {
      this._storedText = String(value);
      this.childNodes.length = 0;
    },
  });
  return node;
}

global.document = {
  createElement: (tag) => makeEl(tag),
  createElementNS: (ns, tag) => makeEl(tag),
  createTextNode: (value) => ({
    nodeType: 3,
    nodeValue: String(value),
    textContent: String(value),
    childNodes: [],
  }),
};

new Function("window", fs.readFileSync(path.join(EDITOR, "ui_batch_view.js"), "utf8"))(global);
const BatchView = global.JzoEditorBatchView;
assert(BatchView && typeof BatchView.create === "function", "ui_batch_view.js 未导出 create");

function walk(node, visit) {
  visit(node);
  (node.childNodes || []).forEach((child) => walk(child, visit));
}

const batchListEl = makeEl("div", "ed-batch-list");
const batchesEl = makeEl("div", "ed-batches");
const batchesEmptyEl = makeEl("div");
const state = { batches: [] };
const view = BatchView.create({
  batchListEl: batchListEl,
  batchesEl: batchesEl,
  batchesEmptyEl: batchesEmptyEl,
  el: (tag, cls, text) => makeEl(tag, cls, text),
  hostCall: () => Promise.resolve({}),
  dock: () => {},
  dockWarn: () => {},
  errorDetail: () => null,
  refreshBatches: () => Promise.resolve([]),
  ledgerFor: (card, pending) => ({ pending: pending, pooled: 0, stored: 0, total: card.total || 0 }),
  ledgerText: (ledger) => "待审 " + ledger.pending,
  openBatch: () => Promise.resolve(null),
  renderDeleteBatchButton: () => {},
  renderBatchFailure: () => {},
  fillSweepExhausted: () => false,
  state: state,
});

function renderOne(card) {
  state.batches = [card];
  view.renderBatchList();
  const row = batchListEl.childNodes[0];
  assert(row, "卡片没渲染出来：" + card.batch_id);
  const recog = []; const labels = [];
  walk(row, (node) => {
    if (node.className && String(node.className).indexOf("ed-batch-recog") >= 0) recog.push(node);
    if (node.className && String(node.className).indexOf("ed-batch-label") >= 0) labels.push(node);
  });
  return { row: row, text: textOf(row).replace(/\s+/g, " ").trim(),
           recog: recog[0] || null, labels: labels.map((n) => textOf(n)) };
}

// 1. B-248：正在整卷自动识别
let out = renderOne({
  batch_id: "B-248",
  source_name: "2025届湖北省武汉市第二中学高三下学期模拟考试试卷",
  created_at: "2026-12-27T22:10:45+08:00",
  pending_count: 0, total: 0, page_count: 12, page_only: false,
  scan_batch: true, queued: false,
  route: { phase: "parsing", done: false, progress: [{ seq: 1, text: "开始解析" }] },
});
assert(out.text.includes("原卷 12 页 · 解析中"), "解析中扫描卷文案不对：" + out.text);
assert(!out.text.includes("待框选"), "解析中不该再出现待框选：" + out.text);
assert(!out.text.includes("待审 0 / 0"), "解析中不该显示 0/0：" + out.text);
assert.strictEqual(out.row.getAttribute("data-done"), "false", "解析中行必须可点");
assert.strictEqual(out.row.getAttribute("data-page-only"), "false");
assert(out.recog && out.recog.getAttribute("data-recog-state") === "running",
       "解析中应带运行中沙漏标");

// 2. 排队中扫描卷
out = renderOne({
  batch_id: "B-249", source_name: "排队卷.pdf",
  created_at: "2026-12-27T22:11:00+08:00",
  pending_count: 0, total: 0, page_count: 12, page_only: false,
  scan_batch: true, queued: true, route: {},
});
assert(out.text.includes("原卷 12 页 · 等待解析"), "排队扫描卷文案不对：" + out.text);
assert(!out.text.includes("待框选"));
assert.strictEqual(out.row.getAttribute("data-done"), "false");

// 3. 解析结束仍无题：兜底文案不再说待框选
out = renderOne({
  batch_id: "B-250", source_name: "纯原卷兜底.pdf",
  created_at: "2026-12-27T22:12:00+08:00",
  pending_count: 0, total: 0, page_count: 12, page_only: true,
  scan_batch: true, queued: false, route: { phase: "done", done: true },
});
assert(out.text.includes("原卷 12 页 · 暂无题目"), "纯原卷兜底文案不对：" + out.text);
assert(!out.text.includes("待框选"), "纯原卷兜底不该再说待框选：" + out.text);
assert.strictEqual(out.row.getAttribute("data-done"), "false", "无题兜底批次必须可点开");

// 4. 正常已建题批次
out = renderOne({
  batch_id: "B-251", source_name: "正常卷.pdf",
  created_at: "2026-12-27T22:13:00+08:00",
  pending_count: 19, total: 19, page_count: 12, page_only: false,
  scan_batch: true, queued: false, route: { phase: "done", done: true },
});
assert(out.text.includes("待审 19 / 19"), "正常批次文案不对：" + out.text);
assert(!out.text.includes("解析中") && !out.text.includes("暂无题目"));

console.log("test_editor_batch_card.js OK (4 scenarios)");
