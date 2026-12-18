/**
 * 代码栏逐键编辑时滚动位置稳定（Node 直跑，最小 DOM 替身，不依赖浏览器）。
 *
 *   node tests/test_editor_typing_scroll.js
 *
 * 钉住 2026-12-13 用户问题：在源码框里改字，刷新只重建当前题的渲染块＋重排行高，
 * 浏览器会把被钳短的 scrollTop 顺着 syncScroll 传到另两栏，表现为边打字边上下跳。
 * 现在 refreshRow 必须先记下三栏 scrollTop、期间关掉联动、排完再原地放回；
 * 手动滚动与渲染更新不受影响。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");

global.window = global;
global.addEventListener = function () {};

const rafQueue = [];
global.requestAnimationFrame = function (callback) {
  rafQueue.push(callback);
  return rafQueue.length;
};

function makeText(value) {
  return {
    nodeType: 3,
    nodeValue: String(value),
    textContent: String(value),
    childNodes: [],
  };
}

function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    children: [],
    style: {},
    listeners: {},
    textContent: text == null ? "" : String(text),
    parentNode: null,
    appendChild(child) {
      this.childNodes.push(child);
      if (child && child.nodeType === 1) this.children.push(child);
      child.parentNode = this;
      return child;
    },
    insertBefore(child, reference) {
      const at = this.childNodes.indexOf(reference);
      this.childNodes.splice(at < 0 ? this.childNodes.length : at, 0, child);
      if (child && child.nodeType === 1) {
        const atChild = this.children.indexOf(reference);
        this.children.splice(atChild < 0 ? this.children.length : atChild, 0, child);
      }
      child.parentNode = this;
      return child;
    },
    replaceChild(next, old) {
      const at = this.childNodes.indexOf(old);
      if (at >= 0) this.childNodes[at] = next;
      const atChild = this.children.indexOf(old);
      if (atChild >= 0) this.children[atChild] = next;
      old.parentNode = null;
      next.parentNode = this;
      return old;
    },
    removeChild(child) {
      const at = this.childNodes.indexOf(child);
      if (at >= 0) this.childNodes.splice(at, 1);
      const atChild = this.children.indexOf(child);
      if (atChild >= 0) this.children.splice(atChild, 1);
      child.parentNode = null;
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
    focus() { global.document.activeElement = node; },
    getBoundingClientRect() {
      return { left: 0, right: 600, top: 0, bottom: 200, width: 600, height: 200 };
    },
    querySelectorAll() { return []; },
    closest() { return null; },
  };
  node.classList = {
    contains(name) {
      return String(node.className || "").split(/\s+/).indexOf(name) >= 0;
    },
    add(name) {
      if (!this.contains(name)) node.className = (node.className ? node.className + " " : "") + name;
    },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/)
        .filter((part) => part && part !== name).join(" ");
    },
    toggle(name, on) {
      const has = this.contains(name);
      const want = on == null ? !has : Boolean(on);
      if (want && !has) this.add(name);
      if (!want && has) this.remove(name);
      return want;
    },
  };
  return node;
}

global.document = {
  activeElement: null,
  createElement: (tag) => makeEl(tag),
  createTextNode: makeText,
};

function makePane() {
  const pane = makeEl("div", "ed-pane-body");
  pane.clientHeight = 800;
  pane.clientWidth = 500;
  pane.scrollMax = 2000;
  Object.defineProperty(pane, "scrollHeight", {
    get() { return pane.scrollMax + pane.clientHeight; },
  });
  let top = 0;
  Object.defineProperty(pane, "scrollTop", {
    get() { return top; },
    set(value) {
      top = Math.max(0, Math.min(Number(value) || 0, pane.scrollMax));
    },
  });
  return pane;
}

global.JzoColumnsScan = {
  create: function () {
    return { emptyColumnNote: function () { return null; }, renderScanGallery: function () {} };
  },
};
global.JzoAnswerBlocks = {
  create: function () { return { append: function () { return {}; } }; },
};
global.JzoEditorQMeta = undefined;

const imageBodyEl = makePane();
const sourceBodyEl = makePane();
const renderBodyEl = makePane();
const root = makeEl("div");
const colsEl = makeEl("div");
colsEl.clientWidth = 1200;

const item = {
  source: "\\begin{problem}\\n题干\\n\\end{problem}",
  question: {},
  parsed: null,
  dirty: false,
};
const state = { items: [item], active: 0, scanBatch: false, pageImages: [], mode: "edit" };
const coreState = {
  OPTION_KEYS: "ABCDEFGH",
  RENDER_DEBOUNCE_MS: 120,
  PLUGIN_ID: "org.jiuzhang.editor",
  state: state,
};

const holder = makeEl("div", "ed-q-block");
holder.setAttribute("data-index", "0");
renderBodyEl.appendChild(holder);

const sourceCell = makeEl("div", "ed-src-cell");
const textarea = makeEl("textarea", "ed-src-area");
textarea.value = item.source;
textarea.scrollHeight = 600;
let textareaHeight = "auto";
Object.defineProperty(textarea.style, "height", {
  get() { return textareaHeight; },
  set(value) {
    textareaHeight = value;
    if (value === "auto") {
      // 模拟浏览器：文本框先被压回最小高度，整栏内容变短，scrollTop 被钳住。
      sourceBodyEl.scrollMax = 100;
      sourceBodyEl.scrollTop = sourceBodyEl.scrollTop;
    } else {
      sourceBodyEl.scrollMax = 2000;
    }
  },
});
sourceCell.appendChild(textarea);
sourceCell.querySelector = function (selector) {
  return String(selector).indexOf(".ed-src-area") >= 0 ? textarea : null;
};
sourceBodyEl.appendChild(sourceCell);
imageBodyEl.appendChild(makeEl("div", "ed-img-cell"));

sourceBodyEl.querySelectorAll = function (selector) {
  return String(selector).indexOf(".ed-src-area") >= 0 ? [textarea] : [];
};

const parsed = {
  type: "solution",
  env: "problem",
  errors: [],
  hasChoices: false,
  hasSolution: true,
  choices: [],
  stem: "题干",
  answer: "",
  analysis: "",
  stray: "",
  patch: null,
};

const deps = {
  coreState: coreState,
  reanchorCrop: function () {},
  appendBody: function (parent, text) { parent.appendChild(makeText(text)); },
  appendRich: function (parent, text) { parent.appendChild(makeText(text)); },
  buildExamSource: function () { return ""; },
  clampValue: function (value, min, max) { return Math.max(min, Math.min(max, value)); },
  coreRich: {
    splitInlineSubitems: function (text) { return [text]; },
    resetMathCount: function () {},
    mathCount: function () { return 0; },
  },
  el: makeEl,
  fieldLabel: function () { return ""; },
  fieldRanges: function () { return {}; },
  keyFromPatchId: function () { return ""; },
  openCrop: function () {},
  parseExamSource: function () { return parsed; },
  publishSelection: function () {},
  publishSelectionSoon: function () {},
  queueWorklistSave: function () {},
  renderPool: function () {},
  replaceField: function (value) { return value; },
  safeAssetUri: function () { return ""; },
  imageUri: function () { return ""; },
  amberReasons: undefined,
  metaFor: undefined,
  imageTools: null,
  toast: function () {},
  hostCall: function () {},
  publish: function () {},
  writeMeta: function () {},
  modules: {},
  onAiIdentify: function () {},
  dom: {
    root: root,
    colsEl: colsEl,
    dirtyEl: makeEl("div"),
    imageBodyEl: imageBodyEl,
    imageNameEl: makeEl("span"),
    metricsEl: makeEl("span"),
    progressEl: makeEl("span"),
    renderBodyEl: renderBodyEl,
    sourceBodyEl: sourceBodyEl,
  },
};

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_columns.js"), "utf8"))(global);

const columns = global.JzoEditorColumns.create(deps);

// 模拟老师已经往下滚到第 500px，然后在源码框里敲一个字。
imageBodyEl.scrollTop = 500;
sourceBodyEl.scrollTop = 500;
renderBodyEl.scrollTop = 500;

columns.onSourceInput(0, item.source + "x");

assert.strictEqual(item.dirty, true, "输入后本题必须标脏");
assert.strictEqual(state.items[0].source, item.source, "源码必须收进 state");
assert.notStrictEqual(renderBodyEl.children[0], holder, "渲染块必须按新源码重建");
assert.strictEqual(sourceBodyEl.scrollTop, 500,
  "代码栏滚动位置必须原地不动（不许被 growTextarea 的瞬时塌缩钳走）");
assert.strictEqual(renderBodyEl.scrollTop, 500, "渲染栏滚动位置必须原地不动");
assert.strictEqual(imageBodyEl.scrollTop, 500, "图片栏滚动位置必须原地不动");
assert.strictEqual(textarea.style.height, "600px", "文本框最终仍要长到内容高度");

// 刷新期间关掉联动：瞬态 scrollTop 不许顺着 syncScroll 传到别的栏。
sourceBodyEl.scrollTop = 50;
columns.syncScroll(sourceBodyEl);
assert.strictEqual(renderBodyEl.scrollTop, 500,
  "refreshRow 期间不许把瞬态滚动值同步到渲染栏");

// 下一帧解除守卫后，手动滚动照常联动。
rafQueue.splice(0).forEach(function (callback) { callback(); });
columns.syncScroll(sourceBodyEl);
assert.strictEqual(renderBodyEl.scrollTop, 50, "手动滚动必须恢复两栏联动");
assert.strictEqual(imageBodyEl.scrollTop, 500, "原图栏已下架，源码滚动不再带动它");

// ---------- 2026-12-18：题内配图晚到（load 事件 → alignSoon）也必须原地保住滚动 ----------
// 每敲一个字 refreshRow 都会重建渲染块，重建出来的 <img> 再次触发 load；alignSoon
// 里的 alignRows 若只重排不护滚动，最后一题贴底的 scrollTop 会被瞬态缩高钳走。
sourceBodyEl.scrollTop = 1900;
renderBodyEl.scrollTop = 1900;
(renderBodyEl.listeners.load || []).forEach(function (handler) {
  handler({ target: renderBodyEl });
});
assert.strictEqual(rafQueue.length, 1, "图片 load 必须合并到下一帧做一次重排");
rafQueue.splice(0).forEach(function (callback) { callback(); });
assert.strictEqual(sourceBodyEl.scrollTop, 1900,
  "配图 load 触发重排后源码栏滚动位置必须原地不动（不许被 growTextarea 的瞬时塌缩钳走）");
assert.strictEqual(renderBodyEl.scrollTop, 1900,
  "配图 load 触发重排后渲染栏滚动位置必须原地不动");
renderBodyEl.scrollTop = 80;
columns.syncScroll(renderBodyEl);
assert.strictEqual(sourceBodyEl.scrollTop, 1900,
  "配图重排后的瞬态滚动不许顺着 syncScroll 传到源码栏");
renderBodyEl.scrollTop = 1900;
rafQueue.splice(0).forEach(function (callback) { callback(); });
sourceBodyEl.scrollTop = 120;
columns.syncScroll(sourceBodyEl);
assert.strictEqual(renderBodyEl.scrollTop, 120, "配图重排收尾后手动滚动仍照常联动");

// ---------- 2026-12-18：渲染栏原地改字同步源码栏 / alignRows 直调也不许钳走滚动 ----------
// 渲染栏改字、回车增删行走 refreshSourceCell：源码格必须原地更新，不能整格换掉
// 丢掉对齐行高再把贴底 scrollTop 钳走。
item.source = item.source + "\\n第二行";
sourceBodyEl.scrollTop = 1900;
renderBodyEl.scrollTop = 1900;
columns.refreshSourceCell(0);
assert.strictEqual(sourceBodyEl.children[0], sourceCell,
  "渲染栏改字同步源码栏必须原地更新，不许换成没有行高对齐的新格");
assert.strictEqual(textarea.value, item.source, "源码框内容必须同步到最新源码");
assert.strictEqual(sourceBodyEl.scrollTop, 1900, "同步源码栏后源码栏滚动位置必须原地不动");
assert.strictEqual(renderBodyEl.scrollTop, 1900, "同步源码栏后渲染栏滚动位置必须原地不动");
rafQueue.splice(0).forEach(function (callback) { callback(); });

sourceBodyEl.scrollTop = 1900;
renderBodyEl.scrollTop = 1900;
columns.alignRows();
assert.strictEqual(sourceBodyEl.scrollTop, 1900,
  "alignRows 自身也必须护住滚动位置（清 minHeight 的瞬态缩高不许钳走 scrollTop）");
assert.strictEqual(renderBodyEl.scrollTop, 1900, "alignRows 不许钳走渲染栏滚动位置");
rafQueue.splice(0).forEach(function (callback) { callback(); });

console.log("ok - 代码栏逐键编辑、配图晚到、渲染栏改字与 alignRows 都不再顶动滚动条；刷新期间不联动；手动滚动照常");
