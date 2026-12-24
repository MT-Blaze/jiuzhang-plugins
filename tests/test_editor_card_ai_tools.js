/**
 * 源码卡片题号 + 操作按钮（AI 三钮搬家）回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_card_ai_tools.js
 *
 * 钉住：
 *  1) 源码卡片首行：左侧题号「第 N 题」，右侧按钮按功能排序
 *     （添加配图 → 新增切题 → AI识题 → 截图解析 → AI解析）；
 *  2) 题头动作条（.ed-q-meta-acts）只留 保存 / 删除，不再出现重复 AI 入口；
 *  3) 真正点击卡片按钮：AI识题进入原卷框选 ai_ocr（旧 data-mode="ocr" 也收口为 ai_ocr），
 *     截图解析走 solution_ocr，AI解析直接发 ai.recognize(task=solve)；
 *  4) 源码卡片题号与渲染栏题头「题号」胶囊同源，元数据改动 / 新增删除重排后同步更新。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");
global.window = global;
global.addEventListener = function () {};
global.requestAnimationFrame = function (callback) { callback(0); return 1; };
global.cancelAnimationFrame = function () {};
global.getComputedStyle = function () {
  return { lineHeight: "18px", columnGap: "28px", paddingLeft: "0px", paddingRight: "0px", fontSize: "14px" };
};

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}
function makeText(value) {
  return { nodeType: 3, nodeValue: String(value), textContent: String(value), childNodes: [], parentNode: null };
}
function matchPart(node, part) {
  if (!node || node.nodeType !== 1) return false;
  let rest = String(part).trim();
  if (!rest) return false;
  const tag = /^[A-Za-z][A-Za-z0-9-]*/.exec(rest);
  if (tag) {
    if (String(node.tagName || "").toUpperCase() !== tag[0].toUpperCase()) return false;
    rest = rest.slice(tag[0].length);
  }
  const re = /\.([A-Za-z0-9_-]+)|\[([A-Za-z0-9_-]+)(?:="([^"]*)")?\]/g;
  let match;
  let consumed = 0;
  while ((match = re.exec(rest)) !== null) {
    if (match.index !== consumed) return false;
    consumed = re.lastIndex;
    if (match[1]) {
      if (!hasClass(node, match[1])) return false;
    } else {
      const value = node.getAttribute ? node.getAttribute(match[2]) : null;
      if (match[3] !== undefined) {
        if (value !== match[3]) return false;
      } else if (value == null) return false;
    }
  }
  return consumed === rest.length;
}
function matchSelector(node, selector) {
  const parts = String(selector).trim().split(/\s+/);
  if (!matchPart(node, parts[parts.length - 1])) return false;
  let cur = node.parentNode;
  for (let i = parts.length - 2; i >= 0; i -= 1) {
    while (cur && !matchPart(cur, parts[i])) cur = cur.parentNode;
    if (!cur) return false;
    cur = cur.parentNode;
  }
  return true;
}
function makeEl(tag, className, text) {
  const node = {
    nodeType: 1, tagName: String(tag).toUpperCase(), className: className || "", attrs: {},
    childNodes: [], style: { setProperty() {}, removeProperty() {} },
    listeners: {}, value: "", selectionStart: 0, selectionEnd: 0,
    hidden: false, disabled: false, scrollTop: 0, scrollLeft: 0, scrollHeight: 200, clientHeight: 600,
    clientWidth: 500, offsetTop: 0, offsetHeight: 100, _text: text == null ? "" : String(text),
    get children() { return this.childNodes.filter((child) => child.nodeType === 1); },
    get firstChild() { return this.childNodes[0] || null; },
    get textContent() {
      if (this.childNodes.length) return this.childNodes.map((c) => c.textContent || "").join("");
      return this._text;
    },
    set textContent(value) {
      this._text = String(value == null ? "" : value);
      this.childNodes.forEach((c) => { c.parentNode = null; });
      this.childNodes = [];
    },
    appendChild(child) {
      if (child.parentNode && child.parentNode.removeChild) child.parentNode.removeChild(child);
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      const at = this.childNodes.indexOf(child);
      if (at >= 0) this.childNodes.splice(at, 1);
      child.parentNode = null;
      return child;
    },
    replaceChild(next, old) {
      const at = this.childNodes.indexOf(old);
      if (at >= 0) {
        this.childNodes[at] = next;
        next.parentNode = this;
        old.parentNode = null;
      }
      return old;
    },
    insertBefore(child, reference) {
      if (child.parentNode && child.parentNode.removeChild) child.parentNode.removeChild(child);
      const at = reference ? this.childNodes.indexOf(reference) : -1;
      if (at >= 0) this.childNodes.splice(at, 0, child);
      else this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    removeAttribute(key) { delete this.attrs[key]; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    contains(candidate) {
      let cur = candidate;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    closest(selector) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchSelector(cur, selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    querySelectorAll(selector) {
      const out = [];
      const walk = (cur) => {
        for (const child of cur.childNodes || []) {
          if (child.nodeType === 1) {
            if (matchSelector(child, selector)) out.push(child);
            walk(child);
          }
        }
      };
      walk(this);
      return out;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    focus() { global.document.activeElement = this; },
    setSelectionRange(start, end) {
      this.selectionStart = Number(start) || 0;
      this.selectionEnd = Number(end == null ? start : end) || 0;
    },
    getBoundingClientRect() {
      return { left: 0, top: 0, right: 500, bottom: 200, width: 500, height: 200 };
    },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) { if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name; },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/).filter((p) => p && p !== name).join(" ");
    },
    toggle(name, force) {
      const on = force === undefined ? !hasClass(node, name) : Boolean(force);
      if (on) this.add(name);
      else this.remove(name);
      return on;
    },
  };
  return node;
}

const documentBody = makeEl("body");
global.document = {
  body: documentBody,
  activeElement: documentBody,
  createElement: (tag) => makeEl(tag),
  createTextNode: (value) => makeText(value),
  getElementById() { return null; },
  addEventListener() {},
  removeEventListener() {},
  querySelector() { return null; },
  querySelectorAll() { return []; },
  contains() { return true; },
};

function load(file) {
  new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global);
}
[
  "core_exam_source.js", "core_ai_fields.js", "core_rich.js", "ui_ai_copilot.js",
  "ui_answer_blocks.js", "ui_columns_scan.js", "ui_q_meta_chips.js", "ui_q_meta.js",
  "src_card_tools.js", "ui_src_fields.js", "ui_columns.js",
  "ui_origin_viewer_support.js", "ui_origin_actions.js",
].forEach(load);

const exam = global.JzoEditorExamSource.create({});
const fields = global.JzoEditorAiFields.create({ coreState: { DEV_NS: "dev", FIELD_MAX: 8000 } });

function fireClick(target) {
  const event = { type: "click", target, preventDefault() {}, stopPropagation() {} };
  let node = target;
  while (node) {
    const list = (node.listeners && node.listeners.click) || [];
    for (const handler of list.slice()) handler(event);
    node = node.parentNode;
  }
}
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

function testCardButtonsAndClick() {
  const sourceBodyEl = makeEl("div", "ed-pane-body");
  const renderBodyEl = makeEl("div", "ed-pane-body");
  documentBody.appendChild(sourceBodyEl);
  const tools = global.JzoCardTools.create({ el: makeEl, showAi: true });
  const row = tools.render(0, "第 9 题");
  sourceBodyEl.appendChild(row);

  assert.strictEqual(row.querySelector(".ed-src-card-no").textContent, "第 9 题",
    "源码卡片左侧显示题号（与渲染栏同源）");
  const buttons = row.querySelectorAll(".ed-src-card-btn");
  assert.deepStrictEqual(buttons.map((b) => b.textContent),
    ["添加配图", "新增切题", "AI识题", "截图解析", "AI解析"],
    "按钮按功能排序：取材两钮在前，AI 三钮按 识题→截图解析→解析");
  assert.deepStrictEqual(buttons.map((b) => b.getAttribute("data-card-action")),
    ["illustration", "split", "ai_ocr", "solution_ocr", "solve"]);
  const aiButtons = buttons.slice(2);
  assert.deepStrictEqual(aiButtons.map((b) => b.getAttribute("data-mode")),
    ["ai_ocr", "solution_ocr", "solve"]);
  aiButtons.forEach((b) => assert(hasClass(b, "ed-q-meta-ai"), "AI 钮沿用 ed-q-meta-ai 委托类"));
  aiButtons.forEach((b) => assert.strictEqual(b.getAttribute("data-index"), "0"));
  assert.strictEqual(global.JzoCardTools.create({ el: makeEl, showAi: false }).render(1)
    .querySelectorAll(".ed-src-card-btn").length, 2,
  "未接 AI 入口时只留 添加配图 / 新增切题");
  assert.strictEqual(global.JzoCardTools.create({ el: makeEl }).render(0).querySelector(".ed-src-card-no").textContent,
    "第 1 题", "没传题号文本时退回顺序号");

  const state = {
    items: [{
      key: "k0", source: "\\begin{problem}\n题干\n\\end{problem}\n", question: {},
      parsed: null, dirty: false, aiSource: null,
    }],
    active: 0, ai: { busy: false },
  };
  const calls = { box: [], host: [], toast: [], warn: [] };
  const copilot = global.JzoEditorAiCopilot.create({
    coreState: { state, TYPE_VALUES: ["single_choice", "solution"], POINT_LIMIT: 8 },
    dom: { sourceBodyEl, renderBodyEl, aiConfigModalEl: null },
    hostCall(method, payload) {
      calls.host.push({ method, payload });
      return Promise.resolve({ ok: false, detail: "stop here" });
    },
    bindSwitcher() {}, setSwitcher() {}, closeModal() {},
    dock() {}, dockWarn(message, detail) { calls.warn.push({ message, detail }); },
    errorDetail: (error) => String((error && error.detail) || (error && error.message) || ""),
    toast(message, tone) { calls.toast.push({ message, tone }); },
    publish() {},
    itemImage: () => null,
    parsedOf: () => ({ stem: "题干", choices: [], answer: "", analysis: "", type: "solution" }),
    metaFor: () => ({}),
    markDirty() {}, refreshRow() {}, refreshQMeta() {}, writeBackSourceText() {},
    mergeStemSource: exam.mergeStemSource, mergeSolutionSource: exam.mergeSolutionSource,
    writeMeta() { return Promise.resolve({}); },
    documentFor() { return { doc: {}, problems: [] }; },
    onBoxAction(index, action, button) {
      calls.box.push({ index, action, button });
      return true;
    },
  });
  copilot.wireCanvas();

  // 真正点按钮：AI识题 → 原卷框选 ai_ocr；ACTION_LABELS 认得它（旧 "ocr" 会被 enterBoxMode 拒掉）。
  fireClick(aiButtons[0]);
  assert.strictEqual(calls.box.length, 1);
  assert.strictEqual(calls.box[0].index, 0);
  assert.strictEqual(calls.box[0].action, "ai_ocr", "AI识题按钮把 ai_ocr 传给原卷框选");
  assert.strictEqual(calls.box[0].button, aiButtons[0]);
  const support = global.JzoEditorOriginViewerSupport;
  assert(support.ACTION_LABELS.ai_ocr, "原卷浮窗认 ai_ocr");
  assert(!support.ACTION_LABELS.ocr, "原卷浮窗不认裸 ocr（旧断链根源）");
  const actions = global.JzoEditorOriginActions.create({
    coreState: { state },
    viewer: { enterBoxMode: (action) => Boolean(support.ACTION_LABELS[action]) },
    toast: {}, dockWarn: {},
  });
  assert.strictEqual(actions.openBox(calls.box[0].action, { index: 0 }), true,
    "AI识题按钮经 openBox 能进入原卷框选");

  fireClick(aiButtons[1]);
  assert.strictEqual(calls.box.length, 2);
  assert.strictEqual(calls.box[1].action, "solution_ocr", "截图解析走 solution_ocr");

  // 旧按钮若还写 data-mode="ocr"，也要映射成 ai_ocr，不能再点了没反应。
  const legacy = makeEl("button", "ed-src-card-btn ed-q-meta-ai", "AI识题");
  legacy.setAttribute("data-mode", "ocr");
  legacy.setAttribute("data-index", "0");
  sourceBodyEl.appendChild(legacy);
  fireClick(legacy);
  assert.strictEqual(calls.box.length, 3);
  assert.strictEqual(calls.box[2].action, "ai_ocr", "旧 data-mode=ocr 映射成 ai_ocr");

  // AI解析：不发框选，直接发 ai.recognize(task=solve)。
  // 注意：上一步 legacy 按钮在 sourceBodyEl 上，点击 AI解析前先从源里移除旧的避免干扰。
  fireClick(aiButtons[2]);
  return flush().then(() => {
    assert(calls.host.some((call) => call.method === "ai.recognize"
      && call.payload && call.payload.task === "solve"), "AI解析直接请求 solve 任务");
    assert.strictEqual(calls.box.length, 3, "AI解析不进原卷框选");
  });
}

function buildColumns(metas) {
  const state = {
    items: [
      { key: "k_a", source: "\\begin{problem}\n甲题题干\n\\end{problem}\n\n\\begin{analysis}\n甲析\n\\end{analysis}\n", question: {}, parsed: null, dirty: false },
      { key: "k_b", source: "\\begin{problem}\n乙题题干\n\\end{problem}\n\n\\begin{analysis}\n乙析\n\\end{analysis}\n", question: {}, parsed: null, dirty: false },
      { key: "k_c", source: "\\begin{problem}\n丙题题干\n\\end{problem}\n\n\\begin{analysis}\n丙析\n\\end{analysis}\n", question: {}, parsed: null, dirty: false },
    ],
    active: 0, scanBatch: false, pageImages: [], mode: "edit",
  };
  const sourceBodyEl = makeEl("div", "ed-pane-body");
  const renderBodyEl = makeEl("div", "ed-pane-body");
  const root = makeEl("div");
  const events = { toast: [] };
  const deps = {
    coreState: {
      state, OPTION_KEYS: "ABCDEFGH".split(""), RENDER_DEBOUNCE_MS: 120,
      PLUGIN_ID: "org.jiuzhang.editor",
      TYPE_VALUES: ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"],
      TYPE_LABELS: { single_choice: "单选题", multiple_choice: "多选题", solution: "解答题" },
      DIFFICULTY_VALUES: ["L1", "L3"],
      DIFFICULTY_LABELS: { L1: "基础", L3: "中等" },
      POINT_LIMIT: 8, MODULE_FALLBACK: [],
    },
    document: global.document, window: global, el: makeEl,
    reanchorCrop() {}, appendBody: global.JzoEditorRich.create({}).appendBody,
    appendRich: global.JzoEditorRich.create({}).appendRich,
    clampValue: (v, min, max) => Math.max(min, Math.min(max, v)),
    coreRich: global.JzoEditorRich.create({}),
    displayStem: (text) => text,
    fieldLabel: () => "", fieldRanges: fields.fieldRanges, keyFromPatchId: fields.keyFromPatchId,
    openCrop() {}, parseExamSource: exam.parseExamSource,
    publishSelection() {}, publishSelectionSoon() {}, queueWorklistSave() {},
    renderPool() {}, replaceField: fields.replaceField,
    safeAssetUri: () => "", imageUri: () => "", amberReasons: undefined,
    metaFor: (item) => Object.assign({ type: "solution", difficulty: "L3" }, metas[item.key] || {}),
    imageTools: null, toast(message, type) { events.toast.push({ message, type }); },
    hostCall() { return Promise.resolve({}); }, publish() {},
    writeMeta(item, patch) {
      metas[item.key] = Object.assign({}, metas[item.key] || {}, patch);
      return Promise.resolve(metas[item.key]);
    },
    modules: () => [], loadKnowledge: () => Promise.resolve([]),
    onAiIdentify() {},
    dom: {
      root, colsEl: makeEl("div"), dirtyEl: makeEl("div"), imageBodyEl: makeEl("div"),
      imageNameEl: makeEl("span"), metricsEl: makeEl("span"), progressEl: makeEl("span"),
      renderBodyEl, sourceBodyEl,
    },
  };
  const columns = global.JzoEditorColumns.create(deps);
  return { state, sourceBodyEl, renderBodyEl, columns, metas };
}

function labelsOf(columns, state, sourceBodyEl) {
  columns.renderAll();
  assert.strictEqual(sourceBodyEl.children.length, state.items.length);
  return sourceBodyEl.children.map((cell) => cell.querySelector(".ed-src-card-no").textContent);
}
function renderNumberCells(renderBodyEl) {
  return renderBodyEl.children.map((block) => {
    const cell = block.querySelector('.ed-q-meta-cell[data-field="question_no"]');
    const button = cell && cell.querySelector(".ed-q-meta-v");
    return button ? button.textContent : "";
  });
}

function testNumberSync() {
  const metas = {
    k_a: { question_no: "7", type: "multiple_choice", module_code: "L4" },
    k_b: { question_no: "9", type: "multiple_choice", module_code: "L4" },
    k_c: { question_no: "", type: "solution" },
  };
  const h = buildColumns(metas);
  assert.deepStrictEqual(labelsOf(h.columns, h.state, h.sourceBodyEl),
    ["第 7 题", "第 9 题", "第 3 题"],
    "源码卡片题号跟渲染栏题号胶囊同源；胶囊空时退回顺序号");
  assert.deepStrictEqual(renderNumberCells(h.renderBodyEl), ["第 7 题", "第 9 题", "题号"],
    "渲染栏题头仍是原来的「第 N 题」/ 空占位");

  // 卡片首行按钮顺序与题头动作条：AI 入口只在源码卡片，题头只剩 保存 / 删除。
  const firstCell = h.sourceBodyEl.children[0];
  assert.deepStrictEqual(
    firstCell.querySelectorAll(".ed-src-card-btn").map((b) => b.textContent),
    ["添加配图", "新增切题", "AI识题", "截图解析", "AI解析"]);
  const firstBlock = h.renderBodyEl.children[0];
  assert.strictEqual(firstBlock.querySelector(".ed-q-meta-ai"), null,
    "渲染栏题头动作条不再有重复 AI 按钮");
  assert.deepStrictEqual(
    firstBlock.querySelectorAll(".ed-q-meta-act").map((b) => b.textContent),
    ["保存", "删除"], "题头动作条保留 保存 / 删除");

  // 元数据改写题号：refreshQMeta 同步两栏。
  metas.k_b.question_no = "12";
  h.columns.refreshQMeta(1, metas.k_b);
  assert.strictEqual(h.sourceBodyEl.children[1].querySelector(".ed-src-card-no").textContent,
    "第 12 题", "刷新元数据后源码卡片题号立即更新");
  assert.strictEqual(h.renderBodyEl.children[1]
    .querySelector('.ed-q-meta-cell[data-field="question_no"] .ed-q-meta-v').textContent,
  "第 12 题", "渲染栏题号胶囊同步更新");

  // markMetaDirty（题头就地改题号后回调）：源码卡片题号同步。
  metas.k_a.question_no = "8";
  h.columns.markMetaDirty(0);
  assert.strictEqual(h.sourceBodyEl.children[0].querySelector(".ed-src-card-no").textContent,
    "第 8 题", "题头改题号后源码卡片同步");

  // 重排 / 删除：带题号的跟题走，空题号的按新顺序重排。
  h.state.items.reverse();
  assert.deepStrictEqual(labelsOf(h.columns, h.state, h.sourceBodyEl),
    ["第 1 题", "第 12 题", "第 8 题"],
    "重排后题号跟着题目走，空题号按新顺序更新");
  assert.deepStrictEqual(renderNumberCells(h.renderBodyEl), ["题号", "第 12 题", "第 8 题"]);
  h.state.items.splice(1, 1);
  h.state.items.reverse();
  assert.deepStrictEqual(labelsOf(h.columns, h.state, h.sourceBodyEl),
    ["第 8 题", "第 2 题"],
    "删除并再次重排后顺序号同步更新");
}

testCardButtonsAndClick().then(() => {
  testNumberSync();
  console.log("ok - 源码卡片题号与操作按钮排序、AI 三钮搬家与 ai_ocr 点击链路、题号随元数据/重排同步");
}).catch((error) => {
  console.error(error);
  process.exit(1);
});
