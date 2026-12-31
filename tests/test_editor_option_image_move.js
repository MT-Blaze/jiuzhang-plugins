/**
 * 选项图片源码剪贴后的渲染回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_option_image_move.js
 *
 * 用户场景：第 5 题原选项 D 下方的圆锥图片，在源码栏剪贴到了题干末尾；
 * 源码已变（题干有 ![](uri)、选项 D 为空），但 item.question 仍是保存前旧模型
 * （options[D].image_ids 还挂着这张图）。渲染栏必须只按当前源码画一次：
 * 图片只出现在题干末尾，原选项 D 下方绝不再重复出现；源码删掉图片后也不许从旧模型复活。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");
global.window = global;

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function makeText(value) {
  return {
    nodeType: 3,
    nodeValue: String(value),
    textContent: String(value),
    childNodes: [],
    parentNode: null,
  };
}

function matchSimple(node, selector) {
  const one = String(selector).trim().split(/\s+/)[0];
  if (one.indexOf(".") === 0) return hasClass(node, one.slice(1));
  return node.tagName === one.toUpperCase();
}

function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    style: {},
    listeners: {},
    value: "",
    hidden: false,
    scrollTop: 0,
    scrollLeft: 0,
    offsetTop: 0,
    offsetHeight: 100,
    scrollHeight: 100,
    clientHeight: 600,
    clientWidth: 500,
    offsetWidth: 500,
    _text: text == null ? "" : String(text),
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
    insertBefore(child, before) {
      const at = before ? this.childNodes.indexOf(before) : -1;
      if (at >= 0) {
        this.childNodes.splice(at, 0, child);
        child.parentNode = this;
      } else this.appendChild(child);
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
    contains(candidate) {
      let cur = candidate;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    },
    closest(selector) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchSimple(cur, selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    querySelectorAll(selector) {
      const out = [];
      const walk = (node) => {
        for (const child of node.childNodes || []) {
          if (child.nodeType === 1) {
            if (matchSimple(child, selector)) out.push(child);
            walk(child);
          }
        }
      };
      walk(this);
      return out;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    focus() { global.document.activeElement = this; },
    setSelectionRange() {},
    getBoundingClientRect() {
      return { left: 0, top: 0, width: 500, height: 100, right: 500, bottom: 100 };
    },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) { if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name; },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/)
        .filter((p) => p && p !== name).join(" ");
    },
    toggle(name, force) {
      const on = force === undefined ? !hasClass(node, name) : Boolean(force);
      if (on) this.add(name); else this.remove(name);
      return on;
    },
  };
  return node;
}

const sourceBodyEl = makeEl("div", "ed-pane-body");
const renderBodyEl = makeEl("div", "ed-pane-body");
const imageBodyEl = makeEl("div", "ed-pane-body");
global.document = {
  body: makeEl("body"),
  activeElement: null,
  createElement: (tag) => makeEl(tag),
  createTextNode: (text) => makeText(text),
  getElementById() { return null; },
  addEventListener() {},
  removeEventListener() {},
  contains() { return true; },
};
global.addEventListener = function () {};
global.requestAnimationFrame = function () { return 0; };
global.cancelAnimationFrame = function () {};
global.ResizeObserver = undefined;

function load(relative) {
  new Function("window", fs.readFileSync(path.join(DIST, relative), "utf8"))(global);
}

load("core_exam_source.js");
load("core_ai_fields.js");
load("core_rich.js");
load("ui_answer_blocks.js");
load("ui_columns_scan.js");
load("ui_columns.js");

const exam = global.JzoEditorExamSource.create({});
const rich = global.JzoEditorRich.create({});

const IMG = "/static/pending/pimg_29b254405dcc7c10.jpg";

function buildSource(question) {
  return exam.buildExamSource(question);
}

const initialQuestion = {
  type: "single_choice",
  stem: "如图，该几何体是\\paren",
  options: [
    { key: "A", content: "圆柱" },
    { key: "B", content: "球" },
    { key: "C", content: "正方体" },
    { key: "D", content: "", image_ids: ["img_cone"] },
  ],
  images: [{ id: "img_cone", role: "option", option_key: "D", uri: IMG }],
  extensions: {},
};

// 初始源码：选项 D 的 \item 后有图片地址（buildExamSource 写入）。
const sourceWithOptionImage = buildSource(initialQuestion);
assert(sourceWithOptionImage.includes("\\item ![](" + IMG + ")"),
  "初始源码选项 D 带图片地址");

const state = {
  items: [{
    source: sourceWithOptionImage,
    question: initialQuestion,
    parsed: null,
    dirty: false,
  }],
  active: 0,
  mode: "review",
  pageImages: [],
  scanBatch: false,
};

const columns = global.JzoEditorColumns.create({
  coreState: { state, OPTION_KEYS: "ABCDEFGH", RENDER_DEBOUNCE_MS: 120 },
  reanchorCrop() {},
  appendBody: rich.appendBody,
  appendRich: rich.appendRich,
  clampValue: (v, min, max) => Math.max(min, Math.min(max, v)),
  coreRich: rich,
  displayStem: exam.displayStem,
  el: makeEl,
  fieldLabel: () => "",
  fieldRanges: () => ({}),
  keyFromPatchId: () => "",
  openCrop() {},
  parseExamSource: exam.parseExamSource,
  publishSelection() {},
  publishSelectionSoon() {},
  queueWorklistSave() {},
  renderPool() {},
  replaceField: () => ({ ok: true, text: "" }),
  safeAssetUri: (v) => String(v || ""),
  imageUri: (img) => String((img && img.uri) || ""),
  metaFor: () => ({}),
  imageTools: null,
  toast() {},
  dom: {
    root: makeEl("div"),
    colsEl: makeEl("div"),
    dirtyEl: makeEl("span"),
    imageBodyEl,
    imageNameEl: makeEl("span"),
    metricsEl: makeEl("span"),
    progressEl: makeEl("span"),
    renderBodyEl,
    sourceBodyEl,
  },
});

function imagesFor(block, uri) {
  const out = [];
  const walk = (node) => {
    if (node.nodeType === 1 && node.tagName === "IMG" && String(node.src || "") === uri) out.push(node);
    (node.childNodes || []).forEach(walk);
  };
  walk(block);
  return out;
}

function inClass(node, className) {
  let cur = node;
  while (cur) {
    if (hasClass(cur, className)) return true;
    cur = cur.parentNode;
  }
  return false;
}

// 1. 正常状态：选项 D 的图片只画一次，带选项图工具元数据。
columns.renderAll();
{
  const block = renderBodyEl.children[0];
  const imgs = imagesFor(block, IMG);
  assert.strictEqual(imgs.length, 1, "正常状态选项 D 图片只渲染一次");
  assert(inClass(imgs[0], "ed-choices") && !inClass(imgs[0], "ed-q-stem"), "图片位于选项区");
  assert.strictEqual(imgs[0].getAttribute("data-img-option"), "D");
  assert.strictEqual(imgs[0].getAttribute("data-img-id"), "img_cone");
}

// 2. 老师把源码里的图片地址从选项 D 剪贴到题干末尾：item.source 已变，item.question 仍为旧模型。
{
  const movedQuestion = Object.assign({}, initialQuestion, {
    stem: initialQuestion.stem + " ![](" + IMG + ")",
    options: initialQuestion.options.map((option) => option.key === "D"
      ? { key: "D", content: "" }
      : option),
  });
  const movedSource = buildSource(movedQuestion);
  assert(!/\\item\s*!\[/.test(movedSource), "剪贴后的源码选项 D 已不含图片地址");
  assert(movedSource.includes(IMG), "剪贴后的源码题干末尾含图片地址");
  // 模拟源码栏输入：只更新 item.source / parsed，不先同步 item.question。
  columns.onSourceInput(0, movedSource);
  assert.deepStrictEqual(state.items[0].question.options[3].image_ids, ["img_cone"],
    "旧模型 item.question.options[3].image_ids 仍残留这张图（保存前不会同步）");
  const block = renderBodyEl.children[0];
  const all = imagesFor(block, IMG);
  assert.strictEqual(all.length, 1, "剪贴后整题只渲染一张图，不在题干与选项 D 重复出现");
  assert(inClass(all[0], "ed-q-stem"), "剪贴后的唯一图片渲染在题干末尾");
  assert(!inClass(all[0], "ed-choices"), "原选项 D 下方不再残留旧图");
}

// 3. 源码里把图片地址整个删掉（没贴到别处）：旧 image_ids 不许把图复活。
{
  const deletedQuestion = Object.assign({}, initialQuestion, {
    stem: initialQuestion.stem,
    options: initialQuestion.options.map((option) => option.key === "D"
      ? { key: "D", content: "" }
      : option),
  });
  const deletedSource = buildSource(deletedQuestion);
  columns.onSourceInput(0, deletedSource);
  const block = renderBodyEl.children[0];
  assert.strictEqual(imagesFor(block, IMG).length, 0,
    "源码删除图片地址后不许从旧 options[*].image_ids 复活");
}

// 4. 选项图地址仍在当前选项源码里：照常只画一次并保留选项工具元数据。
{
  columns.onSourceInput(0, sourceWithOptionImage);
  const block = renderBodyEl.children[0];
  const all = imagesFor(block, IMG);
  assert.strictEqual(all.length, 1, "还原源码后选项图只渲染一次");
  assert(inClass(all[0], "ed-choices"), "选项图仍在选项区");
  assert.strictEqual(all[0].getAttribute("data-img-option"), "D");
}

// 5. 源码里未知上传图的地址不吞：没有对应图片条目的 Markdown 图照常作为正文内嵌图渲染。
{
  const unknownUri = "/static/uploads/img_unknown_upload.png";
  const unknownSource = sourceWithOptionImage.replace(
    "\\item 圆柱", "\\item 圆柱 ![](" + unknownUri + ")");
  columns.onSourceInput(0, unknownSource);
  const block = renderBodyEl.children[0];
  const unknown = imagesFor(block, unknownUri);
  assert.strictEqual(unknown.length, 1, "不认识的源码图片地址仍按正文内嵌图渲染一次");
  assert(inClass(unknown[0], "ed-choices"), "未知上传图仍留在对应选项正文里");
}

// 6. 改判后的题：图片 role=stem、选项无 image_ids、题干末尾有 ![]() 块；
//    源码里图在 choices 之前，渲染栏图在题干区独占一行（.ed-figure-line），选项区无图。
{
  const convertedQuestion = {
    type: "single_choice",
    stem: "如图，求纪念碑高度\\paren\n\n![](/static/pending/opt_d.png)",
    options: [
      { key: "A", content: "18 米" },
      { key: "B", content: "19 米" },
      { key: "C", content: "20 米" },
      { key: "D", content: "21 米" },
    ],
    images: [{ id: "img_opt_4_d_0", role: "stem", uri: "/static/pending/opt_d.png" }],
    extensions: {},
  };
  const convertedSource = buildSource(convertedQuestion);
  assert(convertedSource.indexOf("/static/pending/opt_d.png")
    < convertedSource.indexOf("\\begin{choices}"),
    "题干图必须落在 choices 环境之前的题干环境内");
  columns.onSourceInput(0, convertedSource);
  const block = renderBodyEl.children[0];
  const imgs = imagesFor(block, "/static/pending/opt_d.png");
  assert.strictEqual(imgs.length, 1, "改判题图片只渲染一次");
  assert(inClass(imgs[0], "ed-q-stem") && !inClass(imgs[0], "ed-choices"),
    "改判后图片渲染在题干区，不在选项区");
  assert(hasClass(imgs[0].parentNode, "ed-figure-line"),
    "题干图片独占一行（.ed-figure-line）");
  assert.strictEqual(imgs[0].parentNode.childNodes.length, 1,
    "图片所在行不夹正文");
  const stemNode = block.querySelector(".ed-q-stem");
  assert(stemNode, "存在题干块");
  assert(stemNode.childNodes.indexOf(imgs[0].parentNode) >= 0,
    "图片行位于题干块内且在选项之前");
}

console.log("ok - 选项图片地址在题干/选项间剪贴后只渲染一次，不从旧 image_ids 复活");
