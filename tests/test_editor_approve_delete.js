/**
 * 单题删除回归（Node 直跑）：
 *   1) 未入池的新草稿（空题位 / AI 新建未落池）确认后走 delete_local，从画布本地移除，
 *      不调 pending.delete；
 *   2) 已在待审池的题照旧走 pending.delete；
 *   3) 题库里的题（无 pendingId、有 savedId/question_id）仍拒绝在池子里删；
 *   4) 画布删除未入池草稿只按 index/key 双认，池内题一律不接。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");
global.window = global;
global.addEventListener = function () {};

function load(relative) {
  new Function("window", fs.readFileSync(path.join(ROOT, relative), "utf8"))(global);
}

function makeNode(id) {
  return {
    id: id || "",
    textContent: "",
    title: "",
    hidden: true,
    attrs: {},
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    removeAttribute(key) { delete this.attrs[key]; },
  };
}

const titleEl = makeNode("epDelTitle");
const textEl = makeNode("epDelText");
global.document = {
  getElementById(id) {
    if (id === "epDelTitle") return titleEl;
    if (id === "epDelText") return textEl;
    return null;
  },
};

load("src/org.jiuzhang.editor/dist/ui_approve.js");

const panel = { selection: null, meta: {}, saving: false };
const batchNoteEl = makeNode("batchNote");
const state = { slot: "sidebar.right", items: [] };
const events = {
  modalOpen: false,
  messages: [],
  notes: [],
  docks: [],
  warns: [],
  published: [],
  calls: [],
};
const uiApprove = global.JzoEditorApprove.create({
  coreState: { PLUGIN_ID: "org.jiuzhang.editor", panel: panel, state: state },
  dom: {
    batchNoteEl: batchNoteEl,
    delModalEl: { hidden: true },
    dupBoxEl: makeNode("dupBox"),
    dupWarnEl: makeNode("dupWarn"),
    panelApproveEl: makeNode("approve"),
    poolEl: makeNode("pool"),
  },
  closeModal() { events.modalOpen = false; },
  openModal() { events.modalOpen = true; },
  dock(message) { events.docks.push(String(message)); },
  dockWarn(message, detail) { events.warns.push({ message: String(message), detail: String(detail || "") }); },
  errorDetail: (error) => String((error && error.detail) || (error && error.message) || error || ""),
  explainHostError: (error) => String(error || ""),
  hostCall(method, payload) {
    events.calls.push({ method: method, payload: payload });
    return Promise.resolve({});
  },
  panelItem() {
    const sel = panel.selection;
    if (!sel) return null;
    return {
      key: String(sel.key || "idx:" + Number(sel.index || 0)),
      savedId: sel.saved_id || "",
      pendingId: sel.pending_id || "",
      batchId: sel.batch_id || "",
      status: "pending",
      source: String(sel.source || ""),
      question: {
        id: sel.question_id || "",
        images: [],
        extensions: {},
        source: null,
      },
    };
  },
  panelSay(message, tone, code) { events.messages.push({ message: String(message), tone: tone, code: code }); },
  parseExamSource: () => ({}),
  publish(event, payload) { events.published.push({ event: event, payload: payload }); },
  questionFromParsed: () => ({}),
  readForm: () => ({}),
  saveItem: () => Promise.resolve({}),
  syncSchoolLock() {},
  validateForSave: () => [],
});

function reset(sel) {
  panel.selection = sel;
  events.modalOpen = false;
  events.messages = [];
  events.notes = [];
  events.docks = [];
  events.warns = [];
  events.published = [];
  events.calls = [];
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

async function main() {
  // 1. 未入池的空草稿：确认后本地移除。
  reset({ index: 2, key: "p_blank", pending_id: "", saved_id: "", question_id: "", source: "" });
  uiApprove.onDeleteFromCanvas({ index: 2, key: "p_blank", pending_id: "" });
  assert.strictEqual(events.modalOpen, true, "空题位点删除应打开二次确认");
  assert.strictEqual(titleEl.textContent, "删除第 3 题？");
  assert(textEl.textContent.indexOf("还没存进待审池") >= 0, "未入池草稿用本地移除话术：" + textEl.textContent);
  assert.strictEqual(events.calls.length, 0, "点开确认框不直接调池子接口");
  assert.strictEqual(events.warns.length, 0, "空题位删除不应再被「池子删不了」拦住");
  uiApprove.onDeleteConfirm();
  assert.strictEqual(events.published.length, 1, "确认后回投画布本地删题");
  assert.strictEqual(events.published[0].event, "editor.batch_review");
  assert.strictEqual(events.published[0].payload.from, "panel");
  assert.strictEqual(events.published[0].payload.action, "delete_local");
  assert.strictEqual(events.published[0].payload.index, 2);
  assert.strictEqual(events.published[0].payload.key, "p_blank");
  assert.strictEqual(events.calls.length, 0, "绝不调 pending.delete");
  assert(events.messages.some((item) => item.message.indexOf("已从画布移除") >= 0));

  // 2. 已在待审池的题：仍走 pending.delete。
  reset({ index: 0, key: "p_1", pending_id: "p_12345678", saved_id: "", question_id: "p_12345678" });
  uiApprove.onDeleteFromCanvas({ index: 0, pending_id: "p_12345678" });
  assert.strictEqual(events.modalOpen, true);
  assert.strictEqual(titleEl.textContent, "删除第 1 题？");
  assert(textEl.textContent.indexOf("待审核池") >= 0);
  uiApprove.onDeleteConfirm();
  await flush();
  assert.strictEqual(events.published.length, 0, "池内题不走本地删题");
  assert.strictEqual(events.calls.length, 1);
  assert.strictEqual(events.calls[0].method, "pending.delete");
  assert.strictEqual(events.calls[0].payload.pending_id, "p_12345678");

  // 3. 题库里的题（无 pendingId）：仍拒绝。
  reset({ index: 1, key: "k_bank", pending_id: "", saved_id: "q_123456789012", question_id: "q_123456789012" });
  uiApprove.onDeleteFromCanvas({ index: 1, pending_id: "" });
  assert.strictEqual(events.modalOpen, false, "题库题不打开池子删除确认");
  assert.strictEqual(events.published.length, 0);
  assert.strictEqual(events.calls.length, 0);
  assert(events.messages.some((item) => item.message.indexOf("题库里的题请回题库删") >= 0));

  // 4. 画布本地删题：按 index+key 双认，池内题不接。用最小 columns 接线验证。
  global.JzoColumnsScan = {
    create: () => ({ emptyColumnNote: () => null, itemImage: () => null }),
  };
  global.JzoAnswerBlocks = {
    create: () => ({ append() {}, splitSubitems: (text) => [text] }),
  };
  global.JzoEditorQMeta = undefined;
  load("src/org.jiuzhang.editor/dist/ui_columns.js");
  const colState = {
    items: [
      { key: "k1", pendingId: "p_11111111", source: "", question: {} },
      { key: "k2", pendingId: "", source: "", question: {} },
      { key: "k3", pendingId: "", source: "", question: {} },
    ],
    active: 1,
    mode: "review",
    scanBatch: true,
  };
  const openCalls = [];
  const columns = global.JzoEditorColumns.create({
    coreState: { state: colState, OPTION_KEYS: "ABCDEFGH", RENDER_DEBOUNCE_MS: 120 },
    reanchorCrop() {},
    appendBody() {},
    appendRich() {},
    clampValue: (v, min, max) => Math.max(min, Math.min(max, v)),
    coreRich: { resetMathCount() {} },
    el: () => ({}),
    fieldLabel: () => "",
    fieldRanges: () => ({}),
    keyFromPatchId: () => "",
    openCrop() {},
    parseExamSource: () => ({ errors: [] }),
    publishSelection() {},
    publishSelectionSoon() {},
    queueWorklistSave() { openCalls.push("save"); },
    renderPool() {},
    replaceField: () => ({ ok: false }),
    safeAssetUri: (value) => String(value || ""),
    imageUri: () => "",
    metaFor: () => ({}),
    toast() {},
    dom: {
      root: { hidden: true },
      colsEl: null,
      dirtyEl: null,
      imageBodyEl: null,
      imageNameEl: null,
      metricsEl: null,
      progressEl: null,
      renderBodyEl: null,
      sourceBodyEl: null,
    },
  });
  assert.strictEqual(columns.removeLocalItem({ index: 0, key: "k1" }), false,
    "带 pendingId 的池内题不许走本地删题");
  assert.strictEqual(colState.items.length, 3);
  assert.strictEqual(columns.removeLocalItem({ index: 1, key: "nope" }), false,
    "key 对不上时不删错题");
  assert.strictEqual(columns.removeLocalItem({ index: 0, key: "k2" }), true,
    "index 漂移时按 key 找回正确草稿再删");
  assert.deepStrictEqual(colState.items.map((item) => item.key), ["k1", "k3"]);
  assert.strictEqual(colState.active, 1, "删掉当前题后停在原位（下一题顶上）");
  assert.deepStrictEqual(openCalls, ["save"], "删题后同步保存工作清单");

  // 5. 协议与组合根接线。
  const protocol = fs.readFileSync(path.join(DIST, "core_protocol.js"), "utf8");
  assert(protocol.indexOf('reviewPayload.action === "delete_local"') >= 0);
  assert(protocol.indexOf("onCanvasRemoveLocal(reviewPayload)") >= 0);
  const plugin = fs.readFileSync(path.join(DIST, "plugin.js"), "utf8");
  assert(plugin.indexOf("onCanvasRemoveLocal: uiColumns.removeLocalItem,") >= 0);
  assert(plugin.indexOf('publish("editor.batch_review"') < 0
    || plugin.indexOf("onSaveDraft: function (index)") >= 0);

  console.log("ok - 未入池空题位/草稿可本地删除，池内题与题库题删除口径不变");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
