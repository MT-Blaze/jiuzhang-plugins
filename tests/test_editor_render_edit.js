/**
 * 渲染栏直接编辑文字回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_render_edit.js
 *
 * 钉住：
 *   1. 不再弹源码编辑框；渲染字段自身 contenteditable；
 *   2. 直接在渲染文字里删字/改字，input 事件同步把对应源码写回 item.source；
 *   3. 公式是原子节点（contenteditable=false）并带原始源码记号；
 *   4. 选项源码替换只动目标 \item，其余选项与排版原样保留；
 *   5. 失焦离开本题块后重渲染该题做归一。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
global.window = global;

function siblingsOf(node) {
  var siblings = node && node.parentNode && node.parentNode.childNodes;
  if (!siblings) return { prev: null, next: null };
  var at = siblings.indexOf(node);
  return { prev: at > 0 ? siblings[at - 1] : null,
    next: at >= 0 && at + 1 < siblings.length ? siblings[at + 1] : null };
}

function makeText(value) {
  return {
    nodeType: 3,
    nodeValue: String(value),
    textContent: String(value),
    childNodes: [],
    parentNode: null,
    get previousSibling() { return siblingsOf(this).prev; },
    get nextSibling() { return siblingsOf(this).next; },
  };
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
    textContent: text == null ? "" : String(text),
    appendChild(child) {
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
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    hasAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key);
    },
    removeAttribute(key) { delete this.attrs[key]; },
    addEventListener(type, handler) {
      (this.listeners[type] = this.listeners[type] || []).push(handler);
    },
    get previousSibling() { return siblingsOf(node).prev; },
    get nextSibling() { return siblingsOf(node).next; },
    focus() { global.document.activeElement = node; },
    getBoundingClientRect() {
      return { left: 40, right: 340, top: 100, bottom: 150, width: 300, height: 50 };
    },
  };
  node.classList = {
    contains(name) { return String(node.className || "").split(/\s+/).indexOf(name) >= 0; },
    add(name) {
      if (!this.contains(name)) node.className = (node.className ? node.className + " " : "") + name;
    },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/)
        .filter((part) => part && part !== name).join(" ");
    },
  };
  return node;
}

const documentBody = makeEl("body");
global.document = {
  body: documentBody,
  activeElement: documentBody,
  documentElement: { clientWidth: 1200, clientHeight: 800 },
  createElement: (tag) => makeEl(tag),
  createTextNode: makeText,
  addEventListener() {},
};
global.addEventListener = function () {};

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_exam_source.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_ai_fields.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_rich.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_render_edit.js"), "utf8"))(global);

const exam = global.JzoEditorExamSource.create({});
const fields = global.JzoEditorAiFields.create({
  coreState: { DEV_NS: "dev", FIELD_MAX: 8000 },
});

// ---------- 1. 公式节点带原始源码且不可直接改内部 SVG ----------
global.JzoMath = { render: () => "<svg></svg>" };
const rich = global.JzoEditorRich.create({});
const math = rich.mathNode("x+1", false, "$x+1$");
assert.strictEqual(math.getAttribute("data-ed-raw"), "$x+1$");
assert.strictEqual(math.getAttribute("contenteditable"), "false");

// ---------- 2. 选项源码替换 ----------
const SOURCE = String.raw`\begin{question}
题干 $x$ 文字
\begin{choices}
  \item $x+1$
  \item 选项 B
  \item 选项 C
\end{choices}
\end{question}

\begin{solution}
答案：A
由题意可得。
\end{solution}`;

const replaced = global.JzoEditorRenderEdit.replaceChoiceSource(SOURCE, 1, "$y-2$");
assert.strictEqual(replaced.ok, true);
assert.ok(replaced.text.includes("  \\item $x+1$\n  \\item $y-2$\n  \\item 选项 C\n"));
assert.ok(replaced.text.includes("题干 $x$ 文字"), "选项替换不能动题干");
const cleared = global.JzoEditorRenderEdit.replaceChoiceSource(replaced.text, 2, "");
assert.strictEqual(cleared.ok, true);
assert.deepStrictEqual(exam.parseExamSource(cleared.text).choices, ["$x+1$", "$y-2$", ""]);
assert.strictEqual(global.JzoEditorRenderEdit.replaceChoiceSource(SOURCE, 9, "x").ok, false);

// ---------- 3. 渲染文字直接 delete → 源码同步 ----------
const renderBodyEl = makeEl("div", "ed-pane-body");
const item = { source: SOURCE, parsed: null, dirty: false };
const applied = [];
const refreshCalls = [];
const focusCalls = [];

const block = makeEl("div", "ed-q-block");
block.setAttribute("data-index", "0");

// 题干：删除「文字」，保留公式原子节点。
const stem = makeEl("div", "ed-q-stem");
stem.setAttribute("contenteditable", "true");
stem.setAttribute("data-ed-field", "stem");
const line = makeEl("p", "ed-line");
const stemLead = makeText("题干 ");
const mathSpan = makeEl("span", "ed-math");
mathSpan.setAttribute("data-ed-raw", "$x$");
mathSpan.setAttribute("contenteditable", "false");
const stemTail = makeText(" 文字");
line.appendChild(stemLead);
line.appendChild(mathSpan);
line.appendChild(stemTail);
stem.appendChild(line);
block.appendChild(stem);

// 选项：B 选项删掉「 B」。
const ul = makeEl("ul", "ed-choices");
const liB = makeEl("li");
const choiceB = makeEl("span", "ed-choice-text");
choiceB.setAttribute("contenteditable", "true");
choiceB.setAttribute("data-ed-field", "choice");
choiceB.setAttribute("data-ed-pos", "1");
const choiceText = makeText("选项 B");
choiceB.appendChild(choiceText);
liB.appendChild(choiceB);
ul.appendChild(liB);
block.appendChild(ul);

// 解析：直接改正文，标签不可编辑也不写回源码。
const analysis = makeEl("div", "ed-q-analysis");
analysis.setAttribute("contenteditable", "true");
analysis.setAttribute("data-ed-field", "analysis");
const label = makeEl("p", "ed-q-label", "解析");
label.setAttribute("contenteditable", "false");
analysis.appendChild(label);
const analysisLine = makeEl("p", "ed-line");
const analysisText = makeText("由题意可得。");
analysisLine.appendChild(analysisText);
analysis.appendChild(analysisLine);
block.appendChild(analysis);

renderBodyEl.appendChild(block);

const editor = global.JzoEditorRenderEdit.create({
  el: makeEl,
  document: global.document,
  window: global,
  renderBodyEl,
  state: { items: [item] },
  getItem: (index) => (index === 0 ? item : null),
  parseExamSource: exam.parseExamSource,
  replaceField: fields.replaceField,
  fieldRanges: fields.fieldRanges,
  focusSourceAt(index, info) {
    focusCalls.push({ index, info });
    return true;
  },
  applySource(index, nextSource, options) {
    applied.push({ index, nextSource, options });
    item.source = nextSource;
    item.parsed = null;
  },
  refreshRow(index) { refreshCalls.push(index); },
  toast() {},
  optionKeys: ["A", "B", "C", "D"],
  isActive: () => true,
});
editor.bind();
assert.ok(renderBodyEl.listeners.input && renderBodyEl.listeners.input.length === 1);
assert.ok(renderBodyEl.listeners.click && renderBodyEl.listeners.click.length === 1,
  "点击公式需要定位源码栏，但不再弹源码编辑框");
assert.ok(!documentBody.childNodes.some((node) => node.className === "ed-inline-edit"));

function fireInput(target) {
  renderBodyEl.listeners.input[0]({ target });
}

// 删题干文字。
const stemTextBefore = stemLead.nodeValue;
assert.strictEqual(stemTextBefore, "题干 ");
// 模拟浏览器删除：去掉尾部“ 文字”。
stemTail.nodeValue = "";
fireInput(stemTail);
assert.strictEqual(applied.length, 1);
assert.strictEqual(applied[0].options.render, false, "输入时不能重渲染抢走焦点");
assert.strictEqual(exam.parseExamSource(item.source).stem, "题干 $x$");
assert.deepStrictEqual(exam.parseExamSource(item.source).choices, ["$x+1$", "选项 B", "选项 C"]);
assert.strictEqual(editor.serializeField(stem).trim(), "题干 $x$");

// 删选项文字。
choiceText.nodeValue = "选项";
fireInput(choiceText);
assert.strictEqual(applied.length, 2);
assert.strictEqual(exam.parseExamSource(item.source).choices[1], "选项");
assert.strictEqual(exam.parseExamSource(item.source).stem, "题干 $x$", "改选项不能动题干");

// 改解析文字：标签「解析」不能被序列化进源码。
analysisText.nodeValue = "由题意即可得。";
fireInput(analysisText);
assert.strictEqual(applied.length, 3);
const parsedAnalysis = exam.parseExamSource(item.source);
assert.strictEqual(parsedAnalysis.analysis, "由题意即可得。");
assert.ok(!parsedAnalysis.analysis.includes("解析"), "解析标签不能写进正文");

// 单击渲染栏公式：原地变成公式代码输入框；双击输入框则跳转源码栏定位（点普通文字不触发）。
assert.strictEqual(focusCalls.length, 0);
renderBodyEl.listeners.click[0]({
  target: stemLead,
  button: 0,
  preventDefault() {},
  stopPropagation() {},
});
assert.strictEqual(focusCalls.length, 0, "点普通文字不应把焦点抢到源码栏");
renderBodyEl.listeners.click[0]({
  target: mathSpan,
  button: 0, detail: 1,
  preventDefault() {},
  stopPropagation() {},
});
const clickEditor = line.childNodes[1];
assert.strictEqual(clickEditor.className, "ed-math-editor", "单击公式应原地进入公式代码编辑");
assert.strictEqual(clickEditor.value, "$x$");
assert.strictEqual(focusCalls.length, 0, "单击公式不跳源码栏，直接原地改");
renderBodyEl.listeners.dblclick[0]({
  target: clickEditor,
  button: 0,
  preventDefault() {},
  stopPropagation() {},
});
assert.strictEqual(focusCalls.length, 1, "双击公式应取消原地编辑并定位到左侧源码栏");
assert.strictEqual(focusCalls[0].index, 0);
assert.strictEqual(focusCalls[0].info.field, "stem");
assert.strictEqual(item.source.slice(focusCalls[0].info.start, focusCalls[0].info.end), "$x$");
assert.strictEqual(mathSpan.parentNode, line, "双击后原公式节点恢复原位");

// ---------- 4. 渲染栏公式：可选中复制、可 Backspace/Delete 整块删除 ----------
const selectionState = { range: null };
const docSelection = {
  get rangeCount() { return selectionState.range ? 1 : 0; },
  get isCollapsed() { return !selectionState.range || Boolean(selectionState.range.collapsed); },
  getRangeAt() { return selectionState.range; },
  removeAllRanges() { selectionState.range = null; },
  addRange(range) { selectionState.range = range; }
};
function fakeRange(startContainer, startOffset, endContainer, endOffset) {
  var endC = endContainer || startContainer;
  var endO = endOffset == null ? startOffset : endOffset;
  return {
    startContainer: startContainer, startOffset: startOffset,
    endContainer: endC, endOffset: endO,
    commonAncestorContainer: startContainer,
    collapsed: startContainer === endC && startOffset === endO,
    intersectsNode(node) { return node === mathSpan || node === line; },
    cloneRange() { return fakeRange(this.startContainer, this.startOffset,
      this.endContainer, this.endOffset); },
    cloneContents() { return { nodeType: 11, childNodes: [mathSpan] }; },
    setStartBefore() {}, setEndAfter() {},
    setStart(container, offset) {
      this.startContainer = container; this.startOffset = offset;
      this.endContainer = container; this.endOffset = offset;
      this.commonAncestorContainer = container;
    },
    collapse() { this.collapsed = true; },
    deleteContents() {}
  };
}
global.document.getSelection = () => docSelection;
global.document.createRange = () => fakeRange(stemLead, 0);

// 拖选含公式内容 → copy 事件复制成公式源码。
selectionState.range = fakeRange(stemLead, 0, stemTail, 0);
selectionState.range.intersectsNode = (node) => node === mathSpan;
const copied = [];
const copyEvent = {
  clipboardData: { setData(type, value) { copied.push([type, value]); } },
  preventDefault() {}
};
renderBodyEl.listeners.copy[0](copyEvent);
assert.deepStrictEqual(copied, [["text/plain", "$x$"]], "复制含公式的选区应产出公式源码");
assert.ok(renderBodyEl.listeners.keydown && renderBodyEl.listeners.keydown.length === 1,
  "渲染栏需要键盘删除公式的监听");

// Delete：光标在公式前，整块删公式并同步源码。
const appliedBefore = applied.length;
selectionState.range = fakeRange(stemLead, "题干 ".length);
const deleteEvent = { key: "Delete", preventDefault() { this.prevented = true; }, stopPropagation() {} };
renderBodyEl.listeners.keydown[0](deleteEvent);
assert.strictEqual(deleteEvent.prevented, true);
assert.strictEqual(mathSpan.parentNode, null, "公式节点必须整块移除");
assert.strictEqual(applied.length, appliedBefore + 1);
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干");

// Backspace：光标在公式后，整块删公式。
const math2 = makeEl("span", "ed-math");
math2.setAttribute("data-ed-raw", "$y$");
math2.setAttribute("contenteditable", "false");
line.childNodes.splice(1, 0, math2);
math2.parentNode = line;
item.source = item.source.replace("题干", "题干 $y$");
selectionState.range = fakeRange(stemTail, 0);
const backEvent = { key: "Backspace", preventDefault() { this.prevented = true; }, stopPropagation() {} };
renderBodyEl.listeners.keydown[0](backEvent);
assert.strictEqual(backEvent.prevented, true);
assert.strictEqual(math2.parentNode, null, "Backspace 必须整块删除紧邻公式");
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干");

// 拖选公式再按 Backspace：选区含原子公式时整段删掉并同步源码。
const math3 = makeEl("span", "ed-math");
math3.setAttribute("data-ed-raw", "$z$");
math3.setAttribute("contenteditable", "false");
line.appendChild(math3);
math3.parentNode = line;
item.source = item.source.replace("题干", "题干 $z$");
const multiRange = fakeRange(stemLead, 0, stemTail, 0);
multiRange.intersectsNode = (node) => node === math3;
multiRange.deleteContents = function () {
  if (math3.parentNode) line.removeChild(math3);
  this.collapsed = true;
};
selectionState.range = multiRange;
const multiEvent = { key: "Backspace", preventDefault() { this.prevented = true; }, stopPropagation() {} };
renderBodyEl.listeners.keydown[0](multiEvent);
assert.strictEqual(multiEvent.prevented, true);
assert.strictEqual(math3.parentNode, null, "选区删除必须覆盖完整公式节点");
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干");

// ---------- 5. 单击渲染栏公式：原地改公式代码，Enter 提交 / Esc 取消 ----------
const mathEdit = makeEl("span", "ed-math");
mathEdit.setAttribute("data-ed-raw", "$x+1$");
mathEdit.setAttribute("contenteditable", "false");
line.childNodes.splice(1, 0, mathEdit);
mathEdit.parentNode = line;
stemTail.nodeValue = "";
item.source = "\\begin{question}\n题干 $x+1$\n\\end{question}\n\n\\begin{answer}\n\n\\end{answer}\n\n\\begin{analysis}\n\n\\end{analysis}";
assert.ok(renderBodyEl.listeners.dblclick && renderBodyEl.listeners.dblclick.length === 1,
  "渲染栏需要双击公式跳源码栏的监听");
renderBodyEl.listeners.click[0]({
  target: mathEdit, button: 0, detail: 1, preventDefault() {}, stopPropagation() {}
});
const editorInput = line.childNodes[1];
assert.strictEqual(editorInput.className, "ed-math-editor", "公式原位变成可编辑的公式代码框");
assert.strictEqual(editorInput.value, "$x+1$");
assert.strictEqual(editorInput.getAttribute("data-math-editor"), "true");
assert.strictEqual(editorInput.parentNode, line);
// 输入事件不得把半截公式序列化回源码。
renderBodyEl.listeners.input[0]({ target: editorInput });
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干 $x+1$");
// 原地改公式代码时左侧源码栏实时同步（公式输入框的 input 监听）。
const refreshBeforeLive = refreshCalls.length;
const appliedBeforeLive = applied.length;
editorInput.value = "$x+2$";
editorInput.listeners.input[0]();
assert.strictEqual(editorInput.getAttribute("data-ed-token"), "$x+2$");
assert.strictEqual(applied.length, appliedBeforeLive + 1, "改公式代码要即时写回源码");
assert.strictEqual(applied[applied.length - 1].options.render, false, "实时同步不重渲染抢焦点");
assert.strictEqual(refreshCalls.length, refreshBeforeLive, "实时同步阶段不 refreshRow");
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干 $x+2$");
// Enter 提交：写回源码并重渲染。
editorInput.value = "$y-2$";
editorInput.listeners.input[0]();
const enterEvent = { key: "Enter", preventDefault() {}, stopPropagation() {} };
editorInput.listeners.keydown[0](enterEvent);
assert.strictEqual(editorInput.parentNode, null, "提交后输入框离开 DOM");
assert.strictEqual(mathEdit.parentNode, line, "原公式节点回位待重渲染");
assert.strictEqual(mathEdit.getAttribute("data-ed-raw"), "$y-2$");
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干 $y-2$");
// Esc 取消：恢复原公式节点，不改源码。
const mathEdit2 = makeEl("span", "ed-math");
mathEdit2.setAttribute("data-ed-raw", "$y-2$");
mathEdit2.setAttribute("contenteditable", "false");
line.replaceChild(mathEdit2, mathEdit);
renderBodyEl.listeners.click[0]({
  target: mathEdit2, button: 0, detail: 1, preventDefault() {}, stopPropagation() {}
});
const editorInput2 = line.childNodes[1];
editorInput2.value = "$z$";
editorInput2.listeners.input[0]();
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干 $z$", "Esc 前源码已实时同步");
editorInput2.listeners.keydown[0]({ key: "Escape", preventDefault() {}, stopPropagation() {} });
assert.strictEqual(editorInput2.parentNode, null);
assert.strictEqual(mathEdit2.parentNode, line);
assert.strictEqual(mathEdit2.getAttribute("data-ed-raw"), "$y-2$", "Esc 取消不能改公式源码");
assert.strictEqual(exam.parseExamSource(item.source).stem.trim(), "题干 $y-2$", "Esc 取消要把实时同步的源码一起还原");
line.removeChild(mathEdit2);

// 清理候选节点，恢复后续断言用的文本节点状态。
stemTail.nodeValue = "";

// 失焦离开本题块后触发 refreshRow 归一排版。
refreshCalls.length = 0;
renderBodyEl.listeners.focusout[0]({ target: analysisText });
setTimeout(() => {
  try {
    assert.deepStrictEqual(refreshCalls, [0]);
    // 序列化保留公式原子节点、不输出源码编辑框节点。
    assert.ok(!renderBodyEl.childNodes.some((n) => n.className === "ed-inline-edit"));
    console.log("ok - 渲染栏直接编辑文字：删字/改字实时同步源码，公式原子保留，失焦重渲染");
  } catch (error) {
    console.error(error);
    process.exit(1);
  }
}, 30);
