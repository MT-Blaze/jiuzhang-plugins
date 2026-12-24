/**
 * 源码栏四块编辑回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_src_fields.js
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
  var rest = String(part).trim();
  if (!rest) return false;
  var tag = /^[A-Za-z][A-Za-z0-9-]*/.exec(rest);
  if (tag) {
    if (String(node.tagName || "").toUpperCase() !== tag[0].toUpperCase()) return false;
    rest = rest.slice(tag[0].length);
  }
  var re = /\.([A-Za-z0-9_-]+)|\[([A-Za-z0-9_-]+)(?:="([^"]*)")?\]/g;
  var match;
  var consumed = 0;
  while ((match = re.exec(rest)) !== null) {
    if (match.index !== consumed) return false;
    consumed = re.lastIndex;
    if (match[1]) { if (!hasClass(node, match[1])) return false; }
    else {
      var value = node.getAttribute ? node.getAttribute(match[2]) : null;
      if (match[3] !== undefined) { if (value !== match[3]) return false; }
      else if (value == null) return false;
    }
  }
  return consumed === rest.length;
}
function matchSelector(node, selector) {
  var parts = String(selector).trim().split(/\s+/);
  if (!matchPart(node, parts[parts.length - 1])) return false;
  var cur = node.parentNode;
  for (var i = parts.length - 2; i >= 0; i -= 1) {
    while (cur && !matchPart(cur, parts[i])) cur = cur.parentNode;
    if (!cur) return false;
    cur = cur.parentNode;
  }
  return true;
}
function makeEl(tag, className, text) {
  const node = {
    nodeType: 1, tagName: String(tag).toUpperCase(), className: className || "", attrs: {},
    childNodes: [], style: {}, listeners: {}, value: "", selectionStart: 0, selectionEnd: 0,
    hidden: false, scrollTop: 0, scrollLeft: 0, scrollHeight: 200, clientHeight: 600,
    clientWidth: 500, offsetTop: 0, offsetHeight: 100, _text: text == null ? "" : String(text),
    get children() { return this.childNodes.filter((child) => child.nodeType === 1); },
    get firstChild() { return this.childNodes[0] || null; },
    get disabled() { return this.attrs.disabled != null; },
    set disabled(value) { if (value) this.attrs.disabled = ""; else delete this.attrs.disabled; },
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
    dispatch(type, event) { (this.listeners[type] || []).slice().forEach((h) => h(event || { target: this })); },
    contains(candidate) { let cur = candidate; while (cur) { if (cur === this) return true; cur = cur.parentNode; } return false; },
    closest(selector) {
      let cur = this;
      while (cur && cur.nodeType === 1) { if (matchSelector(cur, selector)) return cur; cur = cur.parentNode; }
      return null;
    },
    querySelectorAll(selector) {
      const out = [];
      const walk = (cur) => {
        for (const child of cur.childNodes || []) {
          if (child.nodeType === 1) { if (matchSelector(child, selector)) out.push(child); walk(child); }
        }
      };
      walk(this); return out;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    focus() { global.document.activeElement = node; },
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
global.document = {
  body: documentBody, activeElement: documentBody,
  createElement: (tag) => makeEl(tag), createTextNode: makeText, addEventListener() {},
};

["core_exam_source.js", "core_ai_fields.js", "ui_src_solutions.js", "ui_src_fields.js", "ui_columns.js", "ui_illustration.js"]
  .forEach((file) => new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global));

const exam = global.JzoEditorExamSource.create({});
const fields = global.JzoEditorAiFields.create({ coreState: { DEV_NS: "dev", FIELD_MAX: 8000 } });

global.JzoColumnsScan = { create: () => ({ emptyColumnNote: () => null, renderScanGallery() {} }) };
global.JzoAnswerBlocks = { create: () => ({ append() { return {}; } }) };
global.JzoEditorQMeta = undefined;
global.JzoCardTools = {
  create: (deps) => ({
    render(index) {
      const box = deps.el("div", "ed-src-card-tools");
      const add = deps.el("button", "ed-src-card-btn", "添加配图");
      add.setAttribute("data-card-action", "illustration"); add.setAttribute("data-index", String(index));
      const split = deps.el("button", "ed-src-card-btn", "新增切题");
      split.setAttribute("data-card-action", "split"); split.setAttribute("data-index", String(index));
      box.appendChild(add); box.appendChild(split); return box;
    },
  }),
};

const CHOICE_SOURCE = [
  "\\begin{question}", "题干 $x$ \\paren", "\\begin{choices}",
  "  \\item 甲 ![](/static/uploads/a.png)", "  \\item 乙", "\\end{choices}", "\\end{question}",
  "% 老师备注", "\\begin{answer}", "B", "\\end{answer}",
  "\\begin{analysis}", "原解析", "\\end{analysis}", "",
].join("\n");

function makeHarness(source, options) {
  const opts = options || {};
  const state = {
    items: [{ source, question: opts.question || {}, parsed: null, dirty: false, key: "idx:0" }],
    active: 0, scanBatch: false, pageImages: [], mode: "edit",
  };
  const coreState = { OPTION_KEYS: opts.optionKeys || "ABCDEFGH", RENDER_DEBOUNCE_MS: 120, PLUGIN_ID: "org.jiuzhang.editor", state };
  const sourceBodyEl = makeEl("div", "ed-pane-body");
  const renderBodyEl = makeEl("div", "ed-pane-body");
  const root = makeEl("div");
  const colsEl = makeEl("div");
  const events = { toast: [], errors: [] };
  documentBody.childNodes.slice().forEach((c) => documentBody.removeChild(c));
  document.activeElement = documentBody;
  function appendBody(parent, text) { parent.appendChild(makeEl("p", "ed-line", text)); }
  const deps = {
    coreState, document: global.document, window: global,
    reanchorCrop() {}, appendBody, appendRich(parent, text) { appendBody(parent, text); },
    clampValue: (v, min, max) => Math.max(min, Math.min(max, v)),
    coreRich: {
      resetMathCount() {}, mathCount: () => 0, splitInlineSubitems: (text) => [text],
      appendImageRef() { return null; },
    },
    el: makeEl, displayStem: (text) => text,
    fieldLabel: (field) => (field === "solution" ? "解析" : field === "answer" ? "答案" : "题干"),
    fieldRanges: fields.fieldRanges, keyFromPatchId: fields.keyFromPatchId,
    openCrop() {}, parseExamSource: exam.parseExamSource, examSource: exam, publishSelection() {},
    publishSelectionSoon() {}, queueWorklistSave() {}, renderPool() {}, replaceField: fields.replaceField,
    safeAssetUri: () => "", imageUri: () => "", amberReasons: undefined, metaFor: opts.metaFor, imageTools: null,
    toast(message, type) { events.toast.push({ message, type }); },
    hostCall() {}, publish() {}, writeMeta() {}, modules: {},
    dom: {
      root, colsEl, dirtyEl: makeEl("div"), imageBodyEl: makeEl("div"), imageNameEl: makeEl("span"),
      metricsEl: makeEl("span"), progressEl: makeEl("span"), renderBodyEl, sourceBodyEl,
      document: global.document,
    },
  };
  const columns = global.JzoEditorColumns.create(deps);
  const item = state.items[0];
  const cell = columns.renderSourceCell(item, 0);
  sourceBodyEl.appendChild(cell);
  const renderHolder = makeEl("div", "ed-q-block");
  renderHolder.setAttribute("data-index", "0");
  renderBodyEl.appendChild(renderHolder);
  return { state, item, columns, sourceBodyEl, renderBodyEl, cell, events, deps };
}

function visibleSourceText(cell) {
  const chunks = [];
  const walk = (node) => {
    if (!node) return;
    if (node.nodeType === 3) { chunks.push(node.nodeValue); return; }
    if (node.tagName === "TEXTAREA") { chunks.push(String(node.value || "")); return; }
    (node.childNodes || []).forEach(walk);
  };
  walk(cell); return chunks.join("\n");
}
function fieldOf(cell, field, pos) {
  let selector = '[data-field="' + field + '"]';
  if (pos != null) selector += '[data-pos="' + pos + '"]';
  return cell.querySelector(selector);
}
function editField(node, value) { node.value = value; node.dispatch("input"); }
function assertAllLabels(cell) {
  const labels = cell.querySelectorAll(".ed-src-label").map((node) => node.textContent.trim());
  assert.deepStrictEqual(labels, ["题干", "选项", "答案", "解析"]);
}
function assertNoEnvTagsVisible(cell) {
  const visible = visibleSourceText(cell);
  assert.ok(!/\\begin\{|\\end\{/.test(visible), "visible env tag leaked: " + visible);
  const attrs = [];
  const walk = (node) => {
    if (!node || node.nodeType !== 1) return;
    Object.keys(node.attrs || {}).forEach((key) => attrs.push(node.attrs[key]));
    (node.childNodes || []).forEach(walk);
  };
  walk(cell);
  assert.ok(!attrs.some((value) => /\\begin\{|\\end\{/.test(String(value))), "attr env tag leaked");
}

function testChoiceBlocksAndSync() {
  const h = makeHarness(CHOICE_SOURCE);
  const cell = h.cell;
  assertAllLabels(cell);
  assertNoEnvTagsVisible(cell);
  assert.ok(cell.querySelector(".ed-src-card-tools"), "card tools kept");
  assert.deepStrictEqual(cell.querySelectorAll(".ed-src-option-key").map((n) => n.textContent), ["A.", "B."]);
  assert.strictEqual(fieldOf(cell, "stem").value, "题干 $x$ \\paren");
  assert.strictEqual(fieldOf(cell, "choice", 0).value, "甲 ![](/static/uploads/a.png)");
  assert.strictEqual(fieldOf(cell, "choice", 1).value, "乙");
  assert.strictEqual(fieldOf(cell, "answer").value, "B");
  assert.strictEqual(fieldOf(cell, "analysis").value, "原解析");

  editField(fieldOf(cell, "stem"), "新题干 \\paren");
  assert.ok(h.item.source.includes("\\begin{question}\n新题干 \\paren\n\\begin{choices}"));
  assert.ok(h.item.source.includes("\\item 甲 ![](/static/uploads/a.png)"));
  assert.ok(h.item.source.includes("% 老师备注"));
  assert.strictEqual(exam.parseExamSource(h.item.source).answer, "B");
  assertNoEnvTagsVisible(cell);

  editField(fieldOf(cell, "choice", 1), "新乙");
  let parsed = exam.parseExamSource(h.item.source);
  assert.deepStrictEqual(parsed.choices, ["甲 ![](/static/uploads/a.png)", "新乙"]);
  assert.strictEqual(parsed.answer, "B");
  assert.ok(h.item.source.includes("  \\item 甲 ![](/static/uploads/a.png)\n  \\item 新乙\n\\end{choices}"));

  editField(fieldOf(cell, "choice", 0), "");
  parsed = exam.parseExamSource(h.item.source);
  assert.deepStrictEqual(parsed.choices, ["", "新乙"]);
  assert.ok(h.item.source.includes("  \\item \n  \\item 新乙"));
  editField(fieldOf(cell, "choice", 0), "甲回来了");

  editField(fieldOf(cell, "answer"), "C");
  editField(fieldOf(cell, "analysis"), "新解析");
  parsed = exam.parseExamSource(h.item.source);
  assert.strictEqual(parsed.answer, "C");
  assert.strictEqual(parsed.analysis, "新解析");
  assert.ok(h.item.source.includes("\\end{answer}\n\\begin{analysis}"));
  assert.ok(h.item.source.includes("% 老师备注"));

  editField(fieldOf(cell, "answer"), "");
  editField(fieldOf(cell, "analysis"), "");
  assert.ok(h.item.source.includes("\\begin{answer}\n\n\\end{answer}"));
  assert.ok(h.item.source.includes("\\begin{analysis}\n\n\\end{analysis}"));
  assert.strictEqual(fieldOf(cell, "answer").value, "");
  assert.strictEqual(fieldOf(cell, "analysis").value, "");
  assertNoEnvTagsVisible(cell);

  editField(fieldOf(cell, "answer"), "A");
  editField(fieldOf(cell, "analysis"), "补充解析");
  parsed = exam.parseExamSource(h.item.source);
  assert.strictEqual(parsed.answer, "A");
  assert.strictEqual(parsed.analysis, "补充解析");
  assertNoEnvTagsVisible(cell);
}

function testEnvTagPasteRejectedAndOptionItem() {
  const h = makeHarness(CHOICE_SOURCE);
  const stem = fieldOf(h.cell, "stem");
  const before = h.item.source;
  editField(stem, "坏 \\begin{choices}\\end{choices}");
  assert.strictEqual(h.item.source, before);
  assert.strictEqual(stem.value, "题干 $x$ \\paren");
  assert.ok(h.events.toast.some((t) => t.type === "error" && t.message.indexOf("环境标签") >= 0));
  assert.strictEqual(exam.parseExamSource(h.item.source).errors.length, 0);

  const choice = fieldOf(h.cell, "choice", 0);
  const beforeChoice = h.item.source;
  editField(choice, "坏 \\item B");
  assert.strictEqual(h.item.source, beforeChoice);
  assert.strictEqual(choice.value, "甲 ![](/static/uploads/a.png)");
  assert.ok(h.events.toast.some((t) => t.message.indexOf("\\item") >= 0));

  editField(fieldOf(h.cell, "analysis"), "\\begin{aligned}x&=1\\end{aligned}");
  assert.ok(exam.parseExamSource(h.item.source).analysis.includes("\\begin{aligned}"));
}

function testRenderEditAndAiAndIllustrationSync() {
  const h = makeHarness(CHOICE_SOURCE);
  const cell = h.cell;
  h.item.source = h.item.source
    .replace("题干 $x$ \\paren", "渲染栏改过的题干")
    .replace("  \\item 乙", "  \\item 渲染栏改过的乙")
    .replace("\\begin{answer}\nB\n\\end{answer}", "\\begin{answer}\nD\n\\end{answer}")
    .replace("\\begin{analysis}\n原解析\n\\end{analysis}", "\\begin{analysis}\n渲染栏解析\n\\end{analysis}");
  h.columns.refreshSourceCell(0);
  assert.strictEqual(h.sourceBodyEl.children[0], cell);
  assert.strictEqual(fieldOf(cell, "stem").value, "渲染栏改过的题干");
  assert.strictEqual(fieldOf(cell, "choice", 1).value, "渲染栏改过的乙");
  assert.strictEqual(fieldOf(cell, "answer").value, "D");
  assert.strictEqual(fieldOf(cell, "analysis").value, "渲染栏解析");
  assertNoEnvTagsVisible(cell);

  const three = exam.buildExamSource({
    type: "single_choice", stem: "三选项题干 \\paren",
    options: [{ key: "A", content: "一" }, { key: "B", content: "二" }, { key: "C", content: "三" }],
    solution: "三选项解析", images: [], extensions: {},
  });
  h.item.source = three;
  h.columns.refreshSourceCell(0);
  assert.deepStrictEqual(cell.querySelectorAll(".ed-src-option-key").map((n) => n.textContent), ["A.", "B.", "C."]);
  assert.strictEqual(fieldOf(cell, "choice", 2).value, "三");
  assert.strictEqual(fieldOf(cell, "answer").value, "");
  assert.strictEqual(fieldOf(cell, "analysis").value, "三选项解析");
  assertNoEnvTagsVisible(cell);

  h.state.active = 0;
  const ok = h.columns.applyAiPatch({ field: "solution", value: "AI 给出的解析" });
  assert.strictEqual(ok, true);
  assert.strictEqual(exam.parseExamSource(h.item.source).analysis, "AI 给出的解析");
  assert.strictEqual(fieldOf(cell, "analysis").value, "AI 给出的解析");
  assert.strictEqual(fieldOf(cell, "stem").value, "三选项题干 \\paren");
  assertNoEnvTagsVisible(cell);

  const at = h.item.source.indexOf("AI 给出的解析") + 4;
  const illustration = global.JzoEditorIllustration.create({
    coreState: { state: h.state }, el: makeEl, document: global.document, window: global,
    hostCall() { return Promise.resolve({}); }, dock() {}, dockWarn() {},
    fieldRanges: fields.fieldRanges, growTextarea: h.columns.growTextarea,
    focusSourceAt: function () { return h.columns.focusSourceAt.apply(h.columns, arguments); },
    renderBodyEl: h.renderBodyEl, sourceBodyEl: h.sourceBodyEl,
    markDirty: function () { return h.columns.markDirty.apply(h.columns, arguments); },
    refreshRow: function () { return h.columns.refreshRow.apply(h.columns, arguments); },
    refreshSourceCell: function () { return h.columns.refreshSourceCell.apply(h.columns, arguments); },
    publishSelectionSoon() {}, queueWorklistSave() {}, originViewer: () => ({}),
  });
  const inserted = illustration.insertAtCaret({ index: 0, field: "analysis", start: at, end: at }, "/static/uploads/inserted.png");
  assert.strictEqual(inserted, true);
  assert.ok(h.item.source.includes("AI 给\n![](/static/uploads/inserted.png)\n出的解析"));
  assert.strictEqual(fieldOf(cell, "analysis").value, "AI 给\n![](/static/uploads/inserted.png)\n出的解析");
  assert.ok(h.item.source.includes("\\begin{question}\n三选项题干 \\paren\n\\begin{choices}"));
  assertNoEnvTagsVisible(cell);
  assert.strictEqual(global.document.activeElement, fieldOf(cell, "analysis"));
}

function testNonChoiceAndLegacySolution() {
  const legacy = [
    "\\begin{problem}", "旧题干", "\\end{problem}", "\\begin{solution}",
    "答案：C", "旧解析正文", "\\end{solution}", "",
  ].join("\n");
  const h = makeHarness(legacy);
  const cell = h.cell;
  assertAllLabels(cell);
  assertNoEnvTagsVisible(cell);
  assert.strictEqual(fieldOf(cell, "stem").value, "旧题干");
  assert.strictEqual(fieldOf(cell, "answer").value, "C");
  assert.strictEqual(fieldOf(cell, "analysis").value, "旧解析正文");
  const emptyChoice = fieldOf(cell, "choices");
  assert.ok(emptyChoice);
  assert.ok(emptyChoice.getAttribute("disabled") != null);
  assert.strictEqual(emptyChoice.value, "");
  assert.strictEqual(cell.querySelectorAll(".ed-src-option").length, 0);

  editField(fieldOf(cell, "answer"), "D");
  assert.ok(h.item.source.includes("\\begin{solution}\n答案：D\n旧解析正文\n\\end{solution}"));
  assert.strictEqual(exam.parseExamSource(h.item.source).answer, "D");

  editField(fieldOf(cell, "analysis"), "新解析正文");
  assert.ok(h.item.source.includes("\\begin{solution}\n答案：D\n新解析正文\n\\end{solution}"));
  const parsed = exam.parseExamSource(h.item.source);
  assert.strictEqual(parsed.answer, "D");
  assert.strictEqual(parsed.analysis, "新解析正文");
  assert.strictEqual(parsed.errors.length, 0);

  const empty = [
    "\\begin{problem}", "空块题干", "\\end{problem}",
    "\\begin{answer}", "", "\\end{answer}", "\\begin{analysis}", "", "\\end{analysis}", "",
  ].join("\n");
  const h2 = makeHarness(empty);
  assertAllLabels(h2.cell);
  assert.strictEqual(fieldOf(h2.cell, "answer").value, "");
  assert.strictEqual(fieldOf(h2.cell, "analysis").value, "");
  assert.strictEqual(fieldOf(h2.cell, "answer").tagName, "TEXTAREA");
  assert.strictEqual(fieldOf(h2.cell, "analysis").tagName, "TEXTAREA");
  editField(fieldOf(h2.cell, "answer"), "新答案");
  editField(fieldOf(h2.cell, "answer"), "");
  assert.ok(h2.item.source.includes("\\begin{answer}\n\n\\end{answer}"));
  assertNoEnvTagsVisible(h2.cell);
}

function testFormulaFocusMapping() {
  const h = makeHarness(CHOICE_SOURCE);
  const cell = h.cell;
  const src = h.item.source;
  const bAt = src.indexOf("乙", src.indexOf("\\item 乙"));
  assert.strictEqual(h.columns.focusSourceAt(0, { field: "choice", pos: 1, start: bAt, end: bAt + 1 }), true);
  const optB = fieldOf(cell, "choice", 1);
  assert.strictEqual(global.document.activeElement, optB);
  assert.deepStrictEqual([optB.selectionStart, optB.selectionEnd], [0, 1]);
  const ansAt = src.indexOf("\nB\n") + 1;
  assert.strictEqual(h.columns.focusSourceAt(0, { field: "answer", start: ansAt, end: ansAt + 1 }), true);
  const answer = fieldOf(cell, "answer");
  assert.strictEqual(global.document.activeElement, answer);
  assert.deepStrictEqual([answer.selectionStart, answer.selectionEnd], [0, 1]);
  const anaAt = src.indexOf("原解析");
  assert.strictEqual(h.columns.focusSourceAt(0, { field: "analysis", start: anaAt, end: anaAt + 2 }), true);
  const analysis = fieldOf(cell, "analysis");
  assert.strictEqual(global.document.activeElement, analysis);
  assert.deepStrictEqual([analysis.selectionStart, analysis.selectionEnd], [0, 2]);
  const stemAt = src.indexOf("题干");
  assert.strictEqual(h.columns.focusSourceAt(0, { field: "stem", start: stemAt, end: stemAt + 2 }), true);
  assert.strictEqual(global.document.activeElement, fieldOf(cell, "stem"));
  assert.deepStrictEqual([fieldOf(cell, "stem").selectionStart, fieldOf(cell, "stem").selectionEnd], [0, 2]);
}

function testEmptyFieldsCollapseToSingleLineAndOptionsFollowType() {
  const empty = [
    "\\begin{problem}", "", "\\end{problem}",
    "\\begin{answer}", "", "\\end{answer}", "\\begin{analysis}", "", "\\end{analysis}", "",
  ].join("\n");
  let currentType = "solution";
  const h = makeHarness(empty, {
    metaFor: () => ({ type: currentType }),
  });
  const cell = h.cell;
  ["stem", "answer", "analysis"].forEach((field) => {
    const area = fieldOf(cell, field);
    assert.strictEqual(area.value, "", field + " 空值");
    assert.strictEqual(area.getAttribute("data-empty-h"), "24", field + " 空行单行高度标记");
    assert.strictEqual(area.getAttribute("data-empty"), "true", field + " 空值标记");
    area.scrollHeight = 18;
    h.columns.growTextarea(area);
    assert.strictEqual(area.style.height, "24px", field + " 为空时折叠到一行高度");
  });
  const stem = fieldOf(cell, "stem");
  stem.scrollHeight = 20;
  editField(stem, "非空题干");
  assert.ok(stem.getAttribute("data-empty") == null, "输入后摘掉空值标记");
  assert.strictEqual(stem.style.height, "24px", "非空题干单行按一行高度");
  const answer = fieldOf(cell, "answer");
  answer.scrollHeight = 20;
  editField(answer, "A");
  assert.strictEqual(answer.style.height, "24px", "非空答案单行按一行高度");

  // 题型联动「选项」行：只有单选/多选显示，其余整块 hidden。
  const choiceSource = CHOICE_SOURCE;
  const h2 = makeHarness(choiceSource, { metaFor: () => ({ type: currentType }) });
  const choicesBlock = h2.cell.querySelector('[data-src-block="choices"]');
  assert(choicesBlock, "选项块存在");
  assert.strictEqual(choicesBlock.hidden, true, "解答题隐藏选项块");
  currentType = "single_choice";
  h2.columns.refreshRow(0);
  assert.strictEqual(choicesBlock.hidden, false, "单选显示选项块");
  assert.strictEqual(fieldOf(h2.cell, "choice", 0).value, "甲 ![](/static/uploads/a.png)");
  currentType = "multiple_choice";
  h2.columns.refreshRow(0);
  assert.strictEqual(choicesBlock.hidden, false, "多选显示选项块");
  currentType = "fill_blank";
  h2.columns.markMetaDirty(0);
  assert.strictEqual(choicesBlock.hidden, true, "填空题隐藏选项块");
  currentType = "proof";
  h2.columns.refreshRow(0);
  assert.strictEqual(choicesBlock.hidden, true, "证明题隐藏选项块");

  const css = fs.readFileSync(path.join(DIST, "layout_canvas.css"), "utf8");
  assert(/\.ed-src-block\[hidden\]\s*\{\s*display\s*:\s*none/.test(css),
    "hidden 选项块真的不占布局");
  assert(/\.ed-src-fields\s+\.ed-src-area\[data-empty="true"\]\s*\{\s*min-height\s*:\s*24px/.test(css),
    "空字段 CSS 最小高度折叠到一行");
  const fieldsBlock = /\.ed-src-fields\s*\{([^}]*)\}/.exec(css);
  assert(fieldsBlock && /border-top\s*:\s*1px\s+dashed\s+rgba\(29,\s*28,\s*25,\s*0\.2\)/.test(fieldsBlock[1]),
    "四块编辑层顶部淡虚线分隔");
  const blockBlock = /\.ed-src-block\s*\{([^}]*)\}/.exec(css);
  assert(blockBlock && /border-bottom\s*:\s*1px\s+dashed\s+rgba\(29,\s*28,\s*25,\s*0\.2\)/.test(blockBlock[1]),
    "题干/选项/答案/解析之间是淡虚线分隔（非实线）");
  const labelBlock = /\.ed-src-label\s*\{([^}]*)\}/.exec(css);
  assert(labelBlock && /background\s*:\s*transparent/.test(labelBlock[1])
    && /border\s*:\s*0/.test(labelBlock[1])
    && /border-right\s*:\s*1px\s+dashed/.test(labelBlock[1]),
    "标签无框无底色，只用右侧淡虚线与正文隔开");
  const areaBlock = /\.ed-src-fields\s+\.ed-src-area\s*\{([^}]*)\}/.exec(css);
  assert(areaBlock && /background\s*:\s*transparent/.test(areaBlock[1])
    && /border\s*:\s*0/.test(areaBlock[1])
    && /border-radius\s*:\s*0/.test(areaBlock[1]),
    "正文编辑区是无边框文本，不再像文本框");
  const keyBlock = /\.ed-src-option-key\s*\{([^}]*)\}/.exec(css);
  assert(keyBlock && /background\s*:\s*transparent/.test(keyBlock[1])
    && /border\s*:\s*0/.test(keyBlock[1]), "选项字母无框无底色");
}

async function testSourceCaretInsertSync() {
  function makeIllustration(h) {
    return global.JzoEditorIllustration.create({
      coreState: { state: h.state }, el: makeEl, document: global.document, window: global,
      hostCall(method) {
        if (method === "asset.upload") return Promise.resolve({ uri: "/static/uploads/src.png" });
        return Promise.resolve({});
      },
      dock() {}, dockWarn() {},
      fieldRanges: fields.fieldRanges, growTextarea: h.columns.growTextarea,
      focusSourceAt: function () { return h.columns.focusSourceAt.apply(h.columns, arguments); },
      renderBodyEl: h.renderBodyEl, sourceBodyEl: h.sourceBodyEl,
      markDirty: function () { return h.columns.markDirty.apply(h.columns, arguments); },
      refreshRow: function () { return h.columns.refreshRow.apply(h.columns, arguments); },
      refreshSourceCell: function () { return h.columns.refreshSourceCell.apply(h.columns, arguments); },
      publishSelectionSoon() {}, queueWorklistSave() {}, originViewer: () => ({}),
    });
  }
  // 解析块光标 → insertFromCrop 缺 caret 时按源码偏移插入，srcFields.sync 同步四块。
  {
    const h = makeHarness(CHOICE_SOURCE);
    const illustration = makeIllustration(h);
    const area = fieldOf(h.cell, "analysis");
    area.selectionStart = 1;
    area.selectionEnd = 1;
    for (const handler of (h.sourceBodyEl.listeners.click || [])) {
      handler({ type: "click", target: area });
    }
    const caret = illustration.sourceCaret();
    assert(caret && caret.field === "analysis", "源码解析块光标记录成功");
    assert.strictEqual(caret.start, h.item.source.indexOf("原解析") + 1);
    const ok = await illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,SRC" }, { index: 0 });
    assert.strictEqual(ok, true);
    assert.ok(h.item.source.includes("原\n![](/static/uploads/src.png)\n解析"),
      "按源码光标插入分析正文");
    assert.strictEqual(fieldOf(h.cell, "analysis").value, "原\n![](/static/uploads/src.png)\n解析",
      "分析块 textarea 经 srcFields.sync 同步刷新");
    assert.ok(h.item.source.includes("\\begin{choice"), "其它块不被破坏");
    assert.strictEqual(h.item.source.indexOf("\\begin{analysis}") >= 0, true);
  }
  // 答案块光标与解析区分开；插入后答案块同步刷新。
  {
    const h = makeHarness(CHOICE_SOURCE);
    const illustration = makeIllustration(h);
    const area = fieldOf(h.cell, "answer");
    assert.strictEqual(area.value, "B");
    area.selectionStart = 1;
    area.selectionEnd = 1;
    for (const handler of (h.sourceBodyEl.listeners.click || [])) {
      handler({ type: "click", target: area });
    }
    assert.strictEqual(illustration.sourceCaret().field, "answer");
    const ok = await illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,ANS" }, { index: 0 });
    assert.strictEqual(ok, true);
    assert.ok(h.item.source.includes("\\begin{answer}\nB\n![](/static/uploads/src.png)"),
      "答案块按光标插入");
    assert.strictEqual(fieldOf(h.cell, "answer").value, "B\n![](/static/uploads/src.png)",
      "答案块 textarea 同步刷新");
    assert.strictEqual(fieldOf(h.cell, "analysis").value, "原解析", "解析块未受影响");
  }
}

testChoiceBlocksAndSync();
testEnvTagPasteRejectedAndOptionItem();
testRenderEditAndAiAndIllustrationSync();
testNonChoiceAndLegacySolution();
testFormulaFocusMapping();
testEmptyFieldsCollapseToSingleLineAndOptionsFollowType();
function testOptionKeysArrayCompatibility() {
  // core_state.OPTION_KEYS 实际是数组 "ABCDEFGH".split("")；选项键渲染不能调用数组的 charAt。
  const h = makeHarness(CHOICE_SOURCE, {
    optionKeys: "ABCDEFGH".split(""),
    metaFor: () => ({ type: "single_choice" }),
  });
  assert.deepStrictEqual(
    h.cell.querySelectorAll(".ed-src-option-key").map((n) => n.textContent),
    ["A.", "B."],
    "optionKeys 传数组时也能正常渲染 A./B. 选项键，不抛 charAt is not a function");
  assert.strictEqual(fieldOf(h.cell, "choice", 1).value, "乙");
}

testOptionKeysArrayCompatibility();

function buttonByText(root, text) {
  const buttons = root.querySelectorAll("button").filter((node) => node.textContent.trim() === text);
  return buttons[0] || null;
}

function testMultiSolutionsEditing() {
  const multi = exam.buildExamSource({
    type: "solution",
    stem: "多解题干",
    answer: { kind: "text", content: "x=1", final: "x=1" },
    solution: "主解正文",
    solutions: [
      { title: "解法一", content: "主解正文", is_primary: true },
      { title: "解法二", content: "次解正文", is_primary: false },
    ],
  });
  const h = makeHarness(multi);
  const cell = h.cell;
  assert.ok(cell.querySelector(".ed-src-solution-add"), "提供添加解法按钮");
  assert.strictEqual(cell.querySelectorAll(".ed-src-solution").length, 1, "已有一条附加解析");
  assert.strictEqual(fieldOf(cell, "analysis").value, "主解正文", "主解仍在主 textarea");
  assert.strictEqual(cell.querySelector('[data-field="solution_title"][data-pos="0"]').value, "解法一");
  assert.strictEqual(cell.querySelector('[data-field="solution_title"][data-pos="1"]').value, "解法二");

  // 改附加解析正文：只更新第二条 analysis 环境。
  const extraArea = cell.querySelector('.ed-src-solution[data-pos="1"] [data-field="analysis"]');
  editField(extraArea, "改写后的次解");
  let parsed = exam.parseExamSource(h.item.source);
  assert.strictEqual(parsed.solutions.length, 2);
  assert.strictEqual(parsed.solutions[1].content, "改写后的次解");
  assert.strictEqual(parsed.analysis, "主解正文");

  // 设为主解：第二条连同标题换到第一位，其余解法保留。
  const promote = buttonByText(cell.querySelector('.ed-src-solution[data-pos="1"]'), "设为主解");
  promote.dispatch("click");
  parsed = exam.parseExamSource(h.item.source);
  assert.deepStrictEqual(parsed.solutions.map((item) => item.title), ["解法二", "解法一"]);
  assert.strictEqual(parsed.analysis, "改写后的次解");
  assert.strictEqual(parsed.solutions[0].is_primary, true);

  // 添加第三条：出现新空行，不丢既有两条。
  buttonByText(cell, "添加解法").dispatch("click");
  parsed = exam.parseExamSource(h.item.source);
  assert.strictEqual(parsed.solutions.length, 3);
  assert.strictEqual(parsed.solutions[0].content, "改写后的次解");

  // 删除第三条：回到两条。
  const remove = buttonByText(cell.querySelector('.ed-src-solution[data-pos="2"]'), "删除");
  remove.dispatch("click");
  parsed = exam.parseExamSource(h.item.source);
  assert.strictEqual(parsed.solutions.length, 2);

  // 单解时界面行为保持原样：只有一个解析 textarea，额外按钮不改变标签集合。
  const single = makeHarness(CHOICE_SOURCE);
  assertAllLabels(single.cell);
  assert.strictEqual(single.cell.querySelectorAll(".ed-src-solution").length, 0);
  assert.strictEqual(single.cell.querySelector('[data-field="solution_title"]'), null);
  assert.strictEqual(fieldOf(single.cell, "analysis").value, "原解析");
  buttonByText(single.cell, "添加解法").dispatch("click");
  assert.strictEqual(exam.parseExamSource(single.item.source).solutions.length, 2,
    "单解点添加后变成两条解析");
}

testMultiSolutionsEditing();

testSourceCaretInsertSync().then(function () {
  console.log("ok - 源码栏隐藏环境标签、四块编辑双向同步、多解增删/排序/设主解、空块/非选择/旧 solution 与公式定位、空字段单行高与题型联动选项显隐");
}, function (error) {
  console.error(error);
  process.exit(1);
});
