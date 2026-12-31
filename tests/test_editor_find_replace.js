/**
 * 源码栏「查找和替换」回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_find_replace.js
 *
 * 钉住：
 *  1) 每张源码卡片首行、题号旁有【查找和替换】按钮，且不挤占原有五颗操作钮的排序契约；
 *  2) 字面匹配：\left、$、$1 都按普通文本处理，不误当正则、不做 $1 反代换；
 *  3) 全部替换跨题写回 item.source（复用 ui_src_fields 的区间替换），标 dirty、
 *     同步源码栏 DOM、提示「已替换 N 处」，无命中提示「未找到」；
 *  4) 区分大小写默认开启，取消后不区分；
 *  5) 查找下一个定位/选中命中、替换当前逐处推进、ESC 关闭并恢复触发按钮焦点；
 *  6) 替换前先提交编辑框里尚未走 input 事件的最新 DOM 值；多解法标题与正文都覆盖。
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
  const rest = String(part).trim();
  if (!rest) return false;
  const tag = /^[A-Za-z][A-Za-z0-9-]*/.exec(rest);
  let tail = rest;
  if (tag) {
    if (String(node.tagName || "").toUpperCase() !== tag[0].toUpperCase()) return false;
    tail = rest.slice(tag[0].length);
  }
  const re = /\.([A-Za-z0-9_-]+)|\[([A-Za-z0-9_-]+)(?:="([^"]*)")?\]/g;
  let match;
  let consumed = 0;
  while ((match = re.exec(tail)) !== null) {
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
  return consumed === tail.length;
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
    hidden: false, disabled: false, checked: false, scrollTop: 0, scrollLeft: 0,
    scrollHeight: 200, clientHeight: 600, clientWidth: 500, offsetTop: 0, offsetHeight: 100,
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
      this.childNodes.push(child); child.parentNode = this; return child;
    },
    removeChild(child) {
      const at = this.childNodes.indexOf(child);
      if (at >= 0) this.childNodes.splice(at, 1);
      child.parentNode = null; return child;
    },
    replaceChild(next, old) {
      const at = this.childNodes.indexOf(old);
      if (at >= 0) { this.childNodes[at] = next; next.parentNode = this; old.parentNode = null; }
      return old;
    },
    insertBefore(child, reference) {
      if (child.parentNode && child.parentNode.removeChild) child.parentNode.removeChild(child);
      const at = reference ? this.childNodes.indexOf(reference) : -1;
      if (at >= 0) this.childNodes.splice(at, 0, child); else this.childNodes.push(child);
      child.parentNode = this; return child;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) { return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null; },
    removeAttribute(key) { delete this.attrs[key]; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    dispatch(type, event) {
      (this.listeners[type] || []).slice().forEach((handler) => handler(event || { target: this }));
    },
    contains(candidate) { let cur = candidate; while (cur) { if (cur === this) return true; cur = cur.parentNode; } return false; },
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
      walk(this); return out;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    focus() { global.document.activeElement = this; },
    select() {},
    setSelectionRange(start, end) {
      this.selectionStart = Number(start) || 0;
      this.selectionEnd = Number(end == null ? start : end) || 0;
    },
    getBoundingClientRect() { return { left: 0, top: 0, right: 500, bottom: 200, width: 500, height: 200 }; },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) { if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name; },
    remove(name) { node.className = String(node.className || "").split(/\s+/).filter((p) => p && p !== name).join(" "); },
    toggle(name, force) {
      const on = force === undefined ? !hasClass(node, name) : Boolean(force);
      if (on) this.add(name); else this.remove(name); return on;
    },
  };
  return node;
}

const documentBody = makeEl("body");
const documentListeners = {};
global.document = {
  body: documentBody,
  activeElement: documentBody,
  createElement: (tag) => makeEl(tag),
  createTextNode: (value) => makeText(value),
  getElementById() { return null; },
  addEventListener(type, handler) { (documentListeners[type] = documentListeners[type] || []).push(handler); },
  removeEventListener() {},
  querySelector() { return null; },
  querySelectorAll() { return []; },
};

[
  "core_exam_source.js", "core_ai_fields.js", "core_rich.js", "ui_src_solutions.js",
  "ui_src_fields.js", "core_find_replace.js", "ui_find_replace.js", "src_card_tools.js", "ui_columns.js",
].forEach((file) => new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global));

const exam = global.JzoEditorExamSource.create({});
const fields = global.JzoEditorAiFields.create({ coreState: { DEV_NS: "dev", FIELD_MAX: 8000 } });

global.JzoColumnsScan = { create: () => ({ emptyColumnNote: () => null, renderScanGallery() {} }) };
global.JzoAnswerBlocks = { create: () => ({ append() { return {}; } }) };
global.JzoEditorQMeta = undefined;

const SOURCE_A = [
  "\\begin{question}",
  "甲 \\left( x \\right) $x$ \\left(",
  "\\begin{choices}",
  "  \\item \\left 甲 $x$",
  "  \\item 乙",
  "\\end{choices}",
  "\\end{question}",
  "\\begin{answer}",
  "A",
  "\\end{answer}",
  "\\begin{analysis}",
  "解析 \\left $x$",
  "\\end{analysis}",
  "",
].join("\n");

const SOURCE_B = [
  "\\begin{problem}",
  "乙 \\left( y \\right) $y$",
  "\\end{problem}",
  "\\begin{answer}",
  "B",
  "\\end{answer}",
  "\\begin{analysis}",
  "解析二 \\left",
  "\\end{analysis}",
  "",
].join("\n");

function fireClick(target) {
  const event = { type: "click", target, preventDefault() {}, stopPropagation() {} };
  let node = target;
  while (node) {
    const list = (node.listeners && node.listeners.click) || [];
    for (const handler of list.slice()) handler(event);
    node = node.parentNode;
  }
}

function buildHarness(sources, options) {
  const opts = options || {};
  const state = {
    items: sources.map((source, index) => ({
      key: "k" + index, source, question: {}, parsed: null, dirty: false, pendingId: "p" + index,
    })),
    active: 0, scanBatch: false, pageImages: [], mode: "review",
  };
  const sourceBodyEl = makeEl("div", "ed-pane-body");
  sourceBodyEl.setAttribute("id", "edSourceBody");
  const col = makeEl("section", "ed-col ed-col-source");
  col.appendChild(sourceBodyEl);
  const renderBodyEl = makeEl("div", "ed-pane-body");
  documentBody.appendChild(col);
  documentBody.appendChild(renderBodyEl);
  const root = makeEl("div");
  const colsEl = makeEl("div");
  const dirtyEl = makeEl("span");
  dirtyEl.setAttribute("data-dirty", "false");
  const events = { toast: [], saved: 0, published: 0 };
  const coreRich = global.JzoEditorRich.create({});
  const deps = {
    coreState: {
      state, OPTION_KEYS: "ABCDEFGH".split(""), RENDER_DEBOUNCE_MS: 120,
      PLUGIN_ID: "org.jiuzhang.editor",
    },
    document: global.document, window: global, el: makeEl,
    reanchorCrop() {}, appendBody: coreRich.appendBody, appendRich: coreRich.appendRich,
    clampValue: coreRich.clampValue, coreRich,
    displayStem: (text) => text,
    fieldLabel: () => "", fieldRanges: fields.fieldRanges, keyFromPatchId: fields.keyFromPatchId,
    openCrop() {}, parseExamSource: exam.parseExamSource, examSource: exam,
    publishSelection() {}, publishSelectionSoon() { events.published += 1; },
    queueWorklistSave() { events.saved += 1; }, renderPool() {}, replaceField: fields.replaceField,
    safeAssetUri: () => "", imageUri: () => "", amberReasons: undefined,
    metaFor: (item) => Object.assign({ type: opts.type || "single_choice", difficulty: "L3" }, opts.meta || {}),
    imageTools: null,
    toast(message, type) { events.toast.push({ message, type }); },
    hostCall() { return Promise.resolve({}); }, publish() {},
    writeMeta() { return Promise.resolve({}); }, modules: () => [], loadKnowledge: () => Promise.resolve([]),
    dom: {
      root: Object.assign(root, { hidden: false }), colsEl, dirtyEl,
      imageBodyEl: makeEl("div"), imageNameEl: makeEl("span"), metricsEl: makeEl("span"),
      progressEl: makeEl("span"), renderBodyEl, sourceBodyEl,
    },
  };
  const columns = global.JzoEditorColumns.create(deps);
  columns.renderAll();
  return { state, columns, sourceBodyEl, renderBodyEl, col, dirtyEl, events, metaFor: deps.metaFor };
}

function fieldOf(cell, field, pos) {
  let selector = '[data-field="' + field + '"]';
  if (pos != null) selector += '[data-pos="' + pos + '"]';
  return cell.querySelector(selector);
}
function openPanel(h) {
  const cell = h.sourceBodyEl.children[0];
  const button = cell.querySelector(".ed-src-card-find");
  assert(button, "源码卡片首行必须有【查找和替换】按钮");
  fireClick(button);
  const panel = h.col.querySelector(".ed-find-panel");
  assert(panel && panel.hidden === false, "点击按钮后查找替换面板打开");
  return { button, panel };
}
function setQuery(panel, value) {
  const input = panel.querySelector('[data-find="query"]');
  input.value = value;
  input.dispatch("input", { target: input });
}
function setReplacement(panel, value) {
  const input = panel.querySelector('[data-find="replace"]');
  input.value = value;
  input.dispatch("input", { target: input });
}
function clickAction(panel, action) {
  const button = panel.querySelector('[data-find-action="' + action + '"]');
  assert(button, "缺少按钮 " + action);
  button.dispatch("click", { target: button, preventDefault() {}, stopPropagation() {} });
}
function pressEscape() {
  const event = { key: "Escape", preventDefault() {}, stopPropagation() {} };
  (documentListeners.keydown || []).slice().forEach((handler) => handler(event));
}

function testLiteralHelpers() {
  const find = global.JzoEditorFindReplace.findMatches;
  const replace = global.JzoEditorFindReplace.replaceLiteral;
  assert.deepStrictEqual(find("\\left$1", "\\left", true), [{ start: 0, end: 5 }],
    "\\left 按字面匹配，不当转义或正则语义");
  assert.strictEqual(find("$x$", "$", true).length, 2, "美元符号按字面逐个匹配");
  const out = replace("\\left x \\left", "\\left", "$1\\le", true);
  assert.strictEqual(out.count, 2);
  assert.strictEqual(out.text, "$1\\le x $1\\le", "替换串里的 $1 与反斜杠原样落地");
  assert.strictEqual(replace("abc ABC", "abc", "X", true).count, 1, "默认区分大小写");
  assert.strictEqual(replace("abc ABC", "abc", "X", false).count, 2, "取消大小写敏感后两处都中");
  assert.strictEqual(replace("abc", "", "X", true).count, 0, "空查找串不替换");
}

function testCardFindButtonAndOrder() {
  const h = buildHarness([SOURCE_A]);
  const cell = h.sourceBodyEl.children[0];
  const lead = cell.querySelector(".ed-src-card-lead");
  assert(lead, "题号与查找按钮在同一左组");
  assert.strictEqual(lead.querySelector(".ed-src-card-no").textContent, "第 1 题");
  assert.strictEqual(lead.querySelector(".ed-src-card-find").textContent, "查找和替换");
  const btnTexts = cell.querySelectorAll(".ed-src-card-btn").map((b) => b.textContent);
  assert.deepStrictEqual(btnTexts, ["添加配图", "新增切题"],
    "原操作钮顺序与集合不变（查找按钮独立成类，不混入操作钮组）");
}

function testReplaceAllAcrossItemsLiteral() {
  const h = buildHarness([SOURCE_A, SOURCE_B]);
  const { panel } = openPanel(h);
  const caseInput = panel.querySelector('[data-find="case"]');
  assert.strictEqual(caseInput.checked, true, "区分大小写默认开启");

  setQuery(panel, "\\left");
  const status = panel.querySelector(".ed-find-status");
  assert.strictEqual(status.textContent, "共 6 处匹配");
  setReplacement(panel, "$1\\le");
  clickAction(panel, "replaceAll");

  const a = h.state.items[0];
  const b = h.state.items[1];
  assert.strictEqual((a.source.match(/\$1\\le/g) || []).length, 4, "A 题 4 处字面替换");
  assert.strictEqual((b.source.match(/\$1\\le/g) || []).length, 2, "B 题 2 处字面替换");
  assert.ok(!a.source.includes("\\left") && !b.source.includes("\\left"), "原 \\left 全部消失");
  assert.ok(a.source.includes("\\right") && a.source.includes("$x$"), "非目标文本（\\right / $x$）原样保留");
  assert.ok(b.source.includes("$y$"));
  assert.strictEqual(a.dirty, true, "A 题标脏");
  assert.strictEqual(b.dirty, true, "B 题标脏");
  assert.ok(a.parsed && !String(a.parsed.stem).includes("\\left"),
    "A 题解析缓存已按新源码重算");
  assert.ok(b.parsed && !String(b.parsed.stem).includes("\\left"),
    "B 题解析缓存已按新源码重算");
  assert.strictEqual(h.dirtyEl.textContent, "有未保存改动");
  assert.strictEqual(h.dirtyEl.getAttribute("data-dirty"), "true");
  assert.strictEqual(status.textContent, "已替换 6 处");
  assert.ok(h.events.toast.some((t) => t.message === "已替换 6 处" && t.type === "ok"));
  assert.ok(h.events.saved > 0, "替换后走正常暂存队列");
  assert.ok(h.events.published > 0, "替换后同步选区");
  const cellA = h.sourceBodyEl.children[0];
  assert.ok(fieldOf(cellA, "stem").value.includes("$1\\le( x \\right) $x$ $1\\le("),
    "源码栏编辑框随替换刷新");
  assert.ok(fieldOf(cellA, "choice", 0).value.includes("$1\\le 甲 $x$"));
  assert.strictEqual(fieldOf(cellA, "answer").value, "A", "答案字段未被波及");

  // 再点全部替换：已无命中 → 「未找到」，源码不再变。
  const snapshot = [a.source, b.source];
  clickAction(panel, "replaceAll");
  assert.strictEqual(status.textContent, "未找到");
  assert.ok(h.events.toast.some((t) => t.message === "未找到"));
  assert.deepStrictEqual([a.source, b.source], snapshot, "无命中时不改源码");
}

function testCaseSensitivityToggle() {
  const src = [
    "\\begin{question}", "abc ABC", "\\end{question}",
    "\\begin{answer}", "A", "\\end{answer}",
    "\\begin{analysis}", "", "\\end{analysis}", "",
  ].join("\n");
  const h = buildHarness([src]);
  const { panel } = openPanel(h);
  setQuery(panel, "abc");
  setReplacement(panel, "X");
  clickAction(panel, "replaceAll");
  assert.strictEqual(h.state.items[0].source.includes("X ABC"), true, "默认只换精确大小写");
  assert.strictEqual(h.state.items[0].source.includes("X X"), false);

  const h2 = buildHarness([src]);
  const opened = openPanel(h2);
  setQuery(opened.panel, "abc");
  setReplacement(opened.panel, "X");
  const caseInput = opened.panel.querySelector('[data-find="case"]');
  caseInput.checked = false;
  caseInput.dispatch("change", { target: caseInput });
  assert.strictEqual(opened.panel.querySelector(".ed-find-status").textContent, "共 2 处匹配");
  clickAction(opened.panel, "replaceAll");
  assert.ok(h2.state.items[0].source.includes("X X"), "取消大小写敏感后两处都替换");
  assert.strictEqual(opened.panel.querySelector(".ed-find-status").textContent, "已替换 2 处");
}

function testFindNextReplaceOneAndEscape() {
  const src = [
    "\\begin{question}", "a1 a2", "\\end{question}",
    "\\begin{answer}", "A", "\\end{answer}",
    "\\begin{analysis}", "aa", "\\end{analysis}", "",
  ].join("\n");
  const h = buildHarness([src]);
  const { button, panel } = openPanel(h);
  setQuery(panel, "a");
  setReplacement(panel, "b");
  const status = panel.querySelector(".ed-find-status");
  assert.strictEqual(status.textContent, "共 4 处匹配");

  clickAction(panel, "next");
  assert.strictEqual(status.textContent, "第 1 / 4 处匹配");
  const cell = h.sourceBodyEl.children[0];
  const stem = fieldOf(cell, "stem");
  assert.strictEqual(global.document.activeElement, stem, "查找下一个聚焦到命中的编辑框");
  assert.deepStrictEqual([stem.selectionStart, stem.selectionEnd], [0, 1], "选中第一处命中");

  clickAction(panel, "replace");
  assert.ok(h.state.items[0].source.includes("b1 a2"), "替换当前第一处");
  assert.strictEqual(h.state.items[0].dirty, true);
  assert.strictEqual(status.textContent, "已替换 1 处 · 还剩 3 处匹配");
  assert.deepStrictEqual([stem.selectionStart, stem.selectionEnd], [3, 4],
    "替换后自动选中同字段下一处（a2 的 a）");

  clickAction(panel, "replace");
  assert.ok(h.state.items[0].source.includes("b1 b2"), "再替换当前第二处");
  assert.strictEqual(status.textContent, "已替换 2 处 · 还剩 2 处匹配");

  // 不在剩余匹配上继续点了：直接 ESC 收起面板并还焦触发按钮。
  pressEscape();
  assert.strictEqual(panel.hidden, true, "Esc 关闭面板");
  assert.strictEqual(global.document.activeElement, button, "关闭后焦点回到触发按钮");
}

function testFlushLatestDomValueBeforeReplace() {
  const src = [
    "\\begin{question}", "旧题干 \\left", "\\end{question}",
    "\\begin{answer}", "A", "\\end{answer}",
    "\\begin{analysis}", "", "\\end{analysis}", "",
  ].join("\n");
  const h = buildHarness([src]);
  const cell = h.sourceBodyEl.children[0];
  const stem = fieldOf(cell, "stem");
  // 模拟编辑框里已有最新值、但尚未通过 input 事件提交到 item.source。
  stem.value = "DOM 最新 \\left 值";
  assert.ok(h.state.items[0].source.includes("旧题干"), "替换前 item.source 仍是旧值");

  const { panel } = openPanel(h);
  setQuery(panel, "\\left");
  setReplacement(panel, "X");
  clickAction(panel, "replaceAll");
  assert.ok(h.state.items[0].source.includes("DOM 最新 X 值"), "先收下 DOM 最新值再替换");
  assert.ok(!h.state.items[0].source.includes("旧题干"), "旧值被 DOM 最新值覆盖");
  assert.strictEqual(panel.querySelector(".ed-find-status").textContent, "已替换 1 处");
}

function testMultiSolutionTitlesAndBodies() {
  const src = [
    "\\begin{question}", "多解题干", "\\end{question}",
    "\\begin{answer}", "A", "\\end{answer}",
    "\\begin{analysis}",
    "% jzo-solution-title: 解法一",
    "内容一 \\left x",
    "\\end{analysis}",
    "\\begin{analysis}",
    "% jzo-solution-title: 解法二",
    "内容二 \\left y",
    "\\end{analysis}",
    "",
  ].join("\n");
  const h = buildHarness([src]);
  const { panel } = openPanel(h);
  setQuery(panel, "\\left");
  setReplacement(panel, "\\to");
  assert.strictEqual(panel.querySelector(".ed-find-status").textContent, "共 2 处匹配");
  clickAction(panel, "replaceAll");
  const source = h.state.items[0].source;
  assert.ok(source.includes("内容一 \\to x") && source.includes("内容二 \\to y"), "多解正文都替换");
  assert.ok(source.includes("% jzo-solution-title: 解法一")
    && source.includes("% jzo-solution-title: 解法二"), "解法标题原样保留");
  assert.strictEqual(panel.querySelector(".ed-find-status").textContent, "已替换 2 处");
}

testLiteralHelpers();
testCardFindButtonAndOrder();
testReplaceAllAcrossItemsLiteral();
testCaseSensitivityToggle();
testFindNextReplaceOneAndEscape();
testFlushLatestDomValueBeforeReplace();
testMultiSolutionTitlesAndBodies();
console.log("ok - 源码栏查找和替换：按钮位置、字面替换跨题写回、dirty/计数、大小写、查找下一处/替换当前、ESC、DOM 最新值、多解法");
