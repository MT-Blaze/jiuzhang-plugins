/**
 * 渲染栏连续序号前缀 + 整题对照图下线 + 卡片视图清理 + 侧栏原卷开关回归。
 *
 *   node tests/test_editor_question_numbering.js
 *
 * 钉住：
 *  1) 渲染栏每道题正文首字前有 `1. ` / `2. ` … 连续序号；只做视觉前缀（data-seq + CSS 伪元素），
 *     不写进源码/保存数据；新增/删除/重排后自动重排；
 *  2) 整题对照图（figure.ed-q-image）不再渲染，老批次有整题图也不显示；正文内嵌配图照常显示；
 *  3) 卡片（boxed）视图功能整体下线：源码/卡片按钮、状态、渲染函数、样式均已清理；
 *  4) 辅助栏同一排保留返回列表/布局，新增【原卷】显隐开关并同步 aria-pressed。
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
  const parts = String(selector).trim().split(/\s+/);
  if (parts.length > 1) return false;
  const one = parts[0];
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
    getContext() { return {}; },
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
const answerBlocks = global.JzoAnswerBlocks.create({
  el: makeEl, appendBody: rich.appendBody, appendRich: rich.appendRich,
  splitSubitems: rich.splitInlineSubitems,
});

const SOURCES = [
  "\\begin{question}\n第一题题干 ![](/static/pending/inline.png)\n\\begin{choices}\n  \\item 甲\n  \\item 乙\n\\end{choices}\n\\end{question}\n\n\\begin{answer}\nA\n\\end{answer}\n\n\\begin{analysis}\n第一题解析\n\\end{analysis}\n",
  "\\begin{problem}\n第二题题干\n\\end{problem}\n\n\\begin{analysis}\n第二题解析\n\\end{analysis}\n",
  "\\begin{problem}\n第三题题干\n\\end{problem}\n\n\\begin{analysis}\n第三题解析\n\\end{analysis}\n",
];

const state = {
  items: SOURCES.map((source, index) => ({
    source,
    question: index === 0 ? {
      images: [
        { id: "img_whole", role: "stem", uri: "/static/pending/whole_question.png" },
      ],
    } : {},
    parsed: null,
    dirty: false,
  })),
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
  amberReasons: undefined,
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
// 真实 answerBlocks 由 deps 注入：ui_columns 内部用全局 JzoAnswerBlocks 创建，
// 这里覆盖其 create 以复用同一份真实实现（含 appendImageRef 等）。
// （上面已加载 ui_answer_blocks.js，ui_columns.create 时已取到真实模块。）

function flushRaf() {}

function assertNumbering(expected) {
  const blocks = renderBodyEl.children;
  assert.strictEqual(blocks.length, expected.length, "渲染题块数量");
  expected.forEach((seq, index) => {
    const block = blocks[index];
    assert.strictEqual(block.getAttribute("data-seq"), seq, "题块 data-seq 连续编号");
    const stem = block.querySelector(".ed-q-stem");
    assert(stem, "存在题干");
    assert.strictEqual(stem.getAttribute("data-seq"), seq, "题干带视觉序号前缀");
    const first = stem.childNodes[0];
    assert(first && first.getAttribute("data-seq") === seq, "序号挂在题干第一个字所在块上");
    const source = state.items[index].source;
    assert(source.indexOf(seq) < 0 || source.indexOf(seq + "\n") < 0, "序号不写进源码");
  });
}

function main() {
  columns.renderAll();
  assertNumbering(["1. ", "2. ", "3. "]);
  assert.notStrictEqual(state.items[0].source.indexOf("1. "), 0, "源码开头没有序号");
  assert.strictEqual(state.items[0].source, SOURCES[0], "渲染不改源码");

  const firstBlock = renderBodyEl.children[0];
  assert.strictEqual(firstBlock.querySelectorAll(".ed-q-image").length, 0,
    "整题对照图不再显示");
  assert.strictEqual(firstBlock.querySelectorAll("img").some((img) =>
    img.getAttribute("data-img-uri") === "/static/pending/whole_question.png"), false,
  "老批次整题图也不展示");
  const inline = firstBlock.querySelectorAll("img").find((img) =>
    img.getAttribute("data-img-uri") === "/static/pending/inline.png");
  assert(inline, "正文内嵌配图照常显示");

  // 删除第 2 题，再重排：序号自动重排。
  state.items.splice(1, 1);
  columns.renderAll();
  assertNumbering(["1. ", "2. "]);
  // 交换顺序（重排）。
  state.items.reverse();
  columns.renderAll();
  assertNumbering(["1. ", "2. "]);
  assert(renderBodyEl.children[0].querySelector(".ed-q-stem").textContent.indexOf("第三题题干") >= 0,
    "重排后第一题是原第三题");
  // 恢复数据供后续无影响。
  state.items[0].question.images = [{ id: "img_whole", role: "stem", uri: "/static/pending/whole_question.png" }];

  // 序号只走 CSS 伪元素：样式规则必须存在，且源码/复制文本不含序号。
  const viewerCss = fs.readFileSync(path.join(DIST, "origin_viewer.css"), "utf8");
  assert(/\.ed-q-stem\s*>\s*\[data-seq\]::before\s*\{[^}]*content\s*:\s*attr\(data-seq\)/.test(viewerCss),
    "序号用 CSS 伪元素画在题干首字前");
  assert(/white-space\s*:\s*pre/.test(viewerCss), "半角空格保留");

  // ---------- 卡片视图清理 + 退出入口清理 ----------
  const columnsJs = fs.readFileSync(path.join(DIST, "ui_columns.js"), "utf8");
  assert(!/renderBoxedCell|boxFieldCell|boxedBlockReason|boxesToQuestion|onBoxInput/.test(columnsJs),
    "卡片视图渲染/状态函数已删除");
  assert(!/ed-boxed|ed-box-area|ed-q-image/.test(columnsJs), "卡片与整题图节点已从渲染代码移除");
  const layoutCss = fs.readFileSync(path.join(DIST, "layout_canvas.css"), "utf8");
  assert(!/\.ed-boxed|\.ed-box-area|\.ed-box-textarea/.test(layoutCss), "卡片视图样式已删除");
  const cardCss = fs.readFileSync(path.join(DIST, "src_card_tools.css"), "utf8");
  assert(!/ed-boxed-head/.test(cardCss), "卡片样式清理");
  const stateJs = fs.readFileSync(path.join(DIST, "core_state.js"), "utf8");
  assert(!/FORMATS|format:\s*"latex"/.test(stateJs), "卡片/格式状态已删除");
  const formatJs = fs.readFileSync(path.join(DIST, "ui_format.js"), "utf8");
  assert(!/setFormat|chooseFormatFromPanel|epFmt/.test(formatJs), "源码/卡片切换逻辑已删除");
  assert(formatJs.indexOf("setOriginButton") >= 0 && formatJs.indexOf("toggleOriginFromPanel") >= 0,
    "ui_format 承载原卷显隐开关");
  assert(formatJs.indexOf("onOriginEscape") >= 0, "辅助栏帧按 Esc 也收起原卷浮窗");

  const html = fs.readFileSync(path.join(DIST, "index.html"), "utf8");
  assert(!/epFmtLatex|epFmtBoxed|id="epViewNote"/.test(html), "源码/卡片视图切换按钮已删除");
  assert(html.indexOf("epFmtLatex") < 0 && html.indexOf(">卡片<") < 0, "不再有卡片按钮");
  assert(html.indexOf('id="epBackList"') >= 0 && html.indexOf('id="epSwap"') >= 0
    && html.indexOf('id="epOrigin"') >= 0, "同一排保留 返回列表 / 布局 / 原卷");
  assert(html.indexOf("origin_viewer.css") >= 0
    && html.indexOf('src="ui_origin_viewer.js"') >= 0
    && html.indexOf('src="ui_ai_box.js"') >= 0
    && html.indexOf('src="ui_origin_actions.js"') >= 0,
  "index.html 接入原卷浮窗与框选动作模块");
  assert(html.indexOf('src="ui_origin_viewer_support.js"') >= 0
    && html.indexOf('src="ui_origin_viewer_support.js"') < html.indexOf('src="ui_origin_viewer.js"'),
  "原卷浮窗底层支持模块必须先于主模块加载");
  assert(html.indexOf("crop_trim.css") < 0 && html.indexOf("ui_crop_trim.js") < 0,
    "旧整题裁图模块不再加载");
  assert(html.indexOf("edOriginOpen") < 0, "不再有单独的顶部重开入口");

  // ---------- 侧栏【原卷】开关 ----------
  const panelListeners = {};
  const originBtn = makeEl("button", "", "原卷");
  originBtn.setAttribute("aria-pressed", "false");
  const paramsCalls = [];
  const busCalls = [];
  const uiFormat = global.JzoEditorFormat.create({
    coreState: {
      PLUGIN_ID: "org.jiuzhang.editor",
      state: { swap: false },
      panel: { swap: false, originOpen: false, selection: null, uiRevisions: {} },
    },
    alignRows() {},
    hostCall(method, payload) { paramsCalls.push({ method, payload }); return Promise.resolve({}); },
    publish(event, payload) { busCalls.push({ event, payload }); },
    publishSelection() {},
    queueLayoutSave() {},
    dom: {
      colsEl: makeEl("div"),
      panelSwapEl: makeEl("button"),
      panelOriginEl: originBtn,
      renderBodyEl,
      sourceBodyEl,
    },
  });
  // 直接加载 ui_format.js 验证；若前面未加载则按需加载。
  uiFormat.toggleOriginFromPanel();
  assert.strictEqual(originBtn.getAttribute("aria-pressed"), "true", "点原卷按钮进入激活态");
  assert.strictEqual(originBtn.getAttribute("title"), "隐藏原卷浮窗");
  assert.strictEqual(busCalls[0].event, "editor.batch_review", "显隐意图经宿主总线跨帧发给画布");
  assert.strictEqual(busCalls[0].payload.action, "origin_state");
  assert.strictEqual(busCalls[0].payload.from, "panel");
  assert.strictEqual(busCalls[0].payload.open, true);
  uiFormat.toggleOriginFromPanel();
  assert.strictEqual(originBtn.getAttribute("aria-pressed"), "false", "再点切到隐藏态");
  assert.strictEqual(originBtn.getAttribute("title"), "显示原卷浮窗");
  assert.strictEqual(busCalls[1].payload.open, false);
  uiFormat.setOriginButton(true);
  assert.strictEqual(originBtn.getAttribute("aria-pressed"), "true", "画布回投状态同步按钮");
  uiFormat.setOriginButton(false);
  assert.strictEqual(originBtn.getAttribute("aria-pressed"), "false");

  // plugin.toml 不再声明卡片格式控件。
  const manifest = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/plugin.toml"), "utf8");
  assert(!/key\s*=\s*"format"|value\s*=\s*"boxed"|卡片/.test(manifest),
    "plugin.toml 已移除卡片格式控件");

  // 题卡 AI 按钮：已搬到源码卡片工具栏（src_card_tools.js），并走框选入口。
  const toolsJs = fs.readFileSync(path.join(DIST, "src_card_tools.js"), "utf8");
  assert(toolsJs.indexOf("截图解析") >= 0 && toolsJs.indexOf("solution_ocr") >= 0,
    "源码卡片工具栏带截图解析按钮");
  assert(toolsJs.indexOf("AI识题") >= 0 && toolsJs.indexOf("AI解析") >= 0
    && toolsJs.indexOf('"ai_ocr"') >= 0 && toolsJs.indexOf('"solve"') >= 0,
  "源码卡片工具栏带 AI识题 / 截图解析 / AI解析 三钮");
  const qMetaJs = fs.readFileSync(path.join(DIST, "ui_q_meta.js"), "utf8");
  assert(qMetaJs.indexOf("ed-q-meta-ai") < 0 && qMetaJs.indexOf('"截图解析"') < 0
    && qMetaJs.indexOf("ed-q-meta-ais") < 0,
  "题头动作条不再重复放 AI 按钮，只留 保存 / 删除");
  const copilotJs = fs.readFileSync(path.join(DIST, "ui_ai_copilot.js"), "utf8");
  assert(/mode === "ai_ocr" \|\| mode === "solution_ocr"/.test(copilotJs)
    && copilotJs.indexOf("onBoxAction") >= 0
    && /raw === "ocr" \? "ai_ocr"/.test(copilotJs),
  "题卡 AI识题/截图解析先进入原卷浮窗框选，旧 ocr 统一映射成 ai_ocr");
  const protocolJs = fs.readFileSync(path.join(DIST, "core_protocol.js"), "utf8");
  assert(protocolJs.indexOf("origin_state") >= 0 && protocolJs.indexOf("applyOrigin") >= 0,
    "协议层双向同步原卷浮窗显隐状态");
  const pluginJs = fs.readFileSync(path.join(DIST, "plugin.js"), "utf8");
  assert(pluginJs.indexOf("JzoEditorOriginViewer") >= 0
    && pluginJs.indexOf("JzoEditorAiBox") >= 0
    && pluginJs.indexOf("JzoEditorOriginActions") >= 0, "plugin.js 装配原卷浮窗与框选动作");
  const domJs = fs.readFileSync(path.join(DIST, "ui_dom.js"), "utf8");
  assert(!/formatEl|panelFmt|epViewNote/.test(domJs), "ui_dom 不再取卡片/格式节点");
  const bootJs = fs.readFileSync(path.join(DIST, "ui_boot.js"), "utf8");
  assert(!/setFormatButtons|format/.test(bootJs), "ui_boot 不再初始化格式切换");
  const panelBootJs = fs.readFileSync(path.join(DIST, "ui_panel_boot.js"), "utf8");
  assert(!/chooseFormatFromPanel|epFmt|setFormatButtons/.test(panelBootJs),
    "辅助栏不再绑定源码/卡片切换按钮");
  assert(panelBootJs.indexOf("toggleOriginFromPanel") >= 0, "辅助栏绑定原卷显隐开关");

  console.log("ok - 渲染栏连续序号（仅视觉前缀）+ 整题图下线 + 卡片视图清理 + 原卷显隐开关");
}

load("ui_format.js");
main();
