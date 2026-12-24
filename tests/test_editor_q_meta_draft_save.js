/**
 * 题块【保存】分流回归（Node 直跑）：
 *   1) 还没入池的新草稿（空题位 / AI 新建未落池）点【保存】：先在画布这一帧
 *      走 onSaveDraft 存进待审池，不许冒充主库题发 approve_one；
 *   2) 已有 pendingId 的题照旧发 approve_one 走入库；
 *   3) 组合根把 onSaveDraft 接到画布静默存池（stashQuietly）。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");
global.window = global;
global.addEventListener = function () {};

function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    listeners: {},
    style: { setProperty() {} },
    _text: text == null ? "" : String(text),
    get textContent() {
      if (this.childNodes.length) return this.childNodes.map((c) => c.textContent || "").join("");
      return this._text;
    },
    set textContent(value) {
      this._text = String(value == null ? "" : value);
      this.childNodes.forEach((child) => { child.parentNode = null; });
      this.childNodes = [];
    },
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
    addEventListener(type, handler) {
      (this.listeners[type] = this.listeners[type] || []).push(handler);
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getBoundingClientRect() { return { width: 0, height: 0, left: 0, top: 0 }; },
    contains() { return false; },
  };
  return node;
}

global.document = {
  createElement: (tag) => makeEl(tag),
  getElementById() { return null; },
  addEventListener() {},
  removeEventListener() {},
  querySelectorAll() { return []; },
};
global.JzoEditorQMetaChips = {
  create: () => ({ paintKnowledge() {}, wireCell() {} }),
};

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_q_meta.js"), "utf8"))(global);

const published = [];
const saves = [];
const activated = [];
const state = {
  items: [
    {
      key: "k_draft", source: "", pendingId: "", savedId: null,
      batchId: "B-1", question: {},
    },
    {
      key: "k_pending", source: "", pendingId: "p_12345678", savedId: null,
      batchId: "B-1", question: {},
    },
  ],
  active: 0,
  batchId: "B-1",
};

const meta = {
  question_no: "", type: "solution", difficulty: "L3",
  module_code: "", knowledge_point_ids: [], knowledge_names: {},
};
const api = global.JzoEditorQMeta.create({
  coreState: {
    state: state,
    PLUGIN_ID: "org.jiuzhang.editor",
    TYPE_VALUES: ["single_choice", "solution"],
    TYPE_LABELS: { single_choice: "单选题", solution: "解答题" },
    DIFFICULTY_VALUES: ["L3"],
    DIFFICULTY_LABELS: { L3: "中等" },
    POINT_LIMIT: 8,
    MODULE_FALLBACK: [],
  },
  el: (tag, className, text) => makeEl(tag, className, text),
  metaFor: () => meta,
  writeMeta: () => Promise.resolve(meta),
  hostCall: () => Promise.resolve({}),
  onEdited() {},
  publish(event, payload) { published.push({ event: event, payload: payload }); },
  pluginId: "org.jiuzhang.editor",
  toast() {},
  activate(index) { activated.push(index); },
  onSaveDraft(index, override) { saves.push({ index: index, meta: override }); },
});

function findAction(root, act) {
  let found = null;
  (function walk(node) {
    if (found || !node || node.nodeType !== 1) return;
    if (node.getAttribute && node.getAttribute("data-act") === act) {
      found = node;
      return;
    }
    (node.childNodes || []).forEach(walk);
  })(root);
  return found;
}

function clickSave(index) {
  const wrap = api.render(state.items[index], index, {}, meta, state.items.length);
  const save = findAction(wrap, "approve");
  assert(save, "题块元数据表里能找到【保存】按钮");
  save.listeners.click[0]();
}

clickSave(0);
assert.deepStrictEqual(activated, [0], "点保存前先切当前题");
assert.strictEqual(saves.length, 1, "未入池草稿走 onSaveDraft 存待审池");
assert.strictEqual(saves[0].index, 0);
assert.deepStrictEqual(saves[0].meta, meta);
assert.strictEqual(published.length, 0, "未入池草稿不得发 approve_one 冒充主库题");

clickSave(1);
assert.strictEqual(saves.length, 1, "已有 pendingId 不再重复存草稿");
assert.strictEqual(published.length, 1);
assert.strictEqual(published[0].event, "editor.batch_review");
assert.strictEqual(published[0].payload.action, "approve_one");
assert.strictEqual(published[0].payload.pending_id, "p_12345678");
assert.strictEqual(published[0].payload.from, "canvas");

// 组合根接线：uiColumns 收 onSaveDraft → qMeta，plugin 接到画布 stashQuietly。
const columnsJs = fs.readFileSync(path.join(DIST, "ui_columns.js"), "utf8");
assert(columnsJs.indexOf("onSaveDraft: deps.onSaveDraft,") >= 0,
  "ui_columns 必须把 onSaveDraft 交给题块元数据表");
const pluginJs = fs.readFileSync(path.join(DIST, "plugin.js"), "utf8");
assert(pluginJs.indexOf("onSaveDraft: function (index) { return saveDraftItem(index); },") >= 0,
  "plugin.js 必须给画布接上草稿存池入口");
assert(pluginJs.indexOf("uiAiCopilot.stashQuietly(index)") >= 0,
  "草稿存池复用静默暂存（含 asset:// 回写与标脏同步）");

console.log("ok - 未入池草稿点保存先存待审池，已入池题照旧走入库");
