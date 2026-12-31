/**
 * 源码栏美元符号着色回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_src_highlight.js
 *
 * 钉住：
 *  1) 源码栏撤掉所有语法高亮：覆盖层只把每个 `$` 画成红色 span（.ed-src-dollar），
 *     其余全是纯文本节点，不再出现 .ed-src-math 等语法着色类名/规则；
 *  2) 覆盖层显示的文字与 textarea.value 完全一致，textarea 仍是唯一编辑面
 *     （输入、复制粘贴、撤销/选区走原生 textarea）；
 *  3) 输入更新、程序 refresh、重复 scan 幂等、输入法合成期间切换可见性；
 *  4) 覆盖层与 textarea 的字体/行高/内边距严格对齐，红 $ 不会错行；选中可读。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}
function makeText(value) {
  return { nodeType: 3, nodeValue: String(value), textContent: String(value), childNodes: [], parentNode: null };
}
function matchSelector(node, selector) {
  const parts = String(selector).trim().split(/\s+/);
  const last = parts[parts.length - 1];
  const simpleOk = (candidate, one) => {
    if (!candidate || candidate.nodeType !== 1) return false;
    if (one.charAt(0) === ".") return hasClass(candidate, one.slice(1));
    const attr = /^\[([A-Za-z0-9_-]+)(?:="([^"]*)")?\]$/.exec(one);
    if (attr) {
      const value = candidate.getAttribute(attr[1]);
      return attr[2] === undefined ? value != null : value === attr[2];
    }
    return String(candidate.tagName || "").toUpperCase() === one.toUpperCase();
  };
  if (!simpleOk(node, last)) return false;
  let cur = node.parentNode;
  for (let i = parts.length - 2; i >= 0; i -= 1) {
    while (cur && !simpleOk(cur, parts[i])) cur = cur.parentNode;
    if (!cur) return false;
    cur = cur.parentNode;
  }
  return true;
}
function makeEl(tag, className, text) {
  const node = {
    nodeType: 1, tagName: String(tag).toUpperCase(), className: className || "", attrs: {},
    childNodes: [], style: {}, listeners: {}, value: "", selectionStart: 0, selectionEnd: 0,
    hidden: false, scrollTop: 0, scrollLeft: 0, _text: text == null ? "" : String(text),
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
    dispatch(type, event) { (this.listeners[type] || []).slice().forEach((handler) => handler(event || { target: this })); },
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
          if (child.nodeType === 1) {
            if (matchSelector(child, selector)) out.push(child);
            walk(child);
          }
        }
      };
      walk(this); return out;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    matches(selector) { return matchSelector(this, selector); },
  };
  return node;
}

const documentBody = makeEl("body");
global.window = global;
global.document = {
  body: documentBody,
  readyState: "complete",
  createElement: (tag) => makeEl(tag),
  createTextNode: (value) => makeText(value),
  addEventListener() {},
  querySelectorAll() { return []; },
};

new Function("window", fs.readFileSync(path.join(DIST, "ui_src_highlight.js"), "utf8"))(global);

const ORIGINAL = "题干 $x$ 与 \\$5 和 $$y$$";
const container = makeEl("div", "ed-src-fields");
const area = makeEl("textarea", "ed-src-area ed-src-field-text");
area.value = ORIGINAL;
container.appendChild(area);
documentBody.appendChild(container);

global.JzoSrcHighlight.scan(container);

const wrap = area.parentNode;
assert(hasClass(wrap, "ed-src-wrap"), "textarea 包进 .ed-src-wrap");
assert(hasClass(wrap, "has-overlay"), "覆盖层就绪后才挂 has-overlay");
const pre = wrap.querySelector(".ed-src-highlight");
assert(pre, "生成覆盖层 pre");
assert.strictEqual(pre.getAttribute("aria-hidden"), "true");
assert.strictEqual(pre.textContent, ORIGINAL, "覆盖层文本与 textarea.value 完全一致");
const spanNodes = pre.querySelectorAll("span");
assert.strictEqual(spanNodes.length, 7, "每个 $ 一颗 span（含 \\$ 与 $$ 定界符）");
spanNodes.forEach((span) => {
  assert.strictEqual(span.className, "ed-src-dollar", "只允许美元符号着色类名");
  assert.strictEqual(span.textContent, "$", "span 内保持原字符 $");
});
assert.strictEqual(pre.querySelectorAll(".ed-src-math").length, 0, "不再有公式高亮 span");
assert.strictEqual(pre.querySelectorAll(".ed-src-math-block").length, 0, "不再有块公式高亮 span");
assert.strictEqual(area.value, ORIGINAL, "着色不改 textarea 原值");
assert.strictEqual(area.tagName, "TEXTAREA", "编辑面仍是原生 textarea");
assert.strictEqual(wrap.querySelectorAll(".ed-src-highlight").length, 1);
assert.strictEqual(wrap.querySelectorAll(".ed-src-area").length, 1);

// 输入更新覆盖层
area.value = "新 $a$ 文本";
area.dispatch("input");
assert.strictEqual(pre.textContent, "新 $a$ 文本", "input 后覆盖层同步");
assert.strictEqual(pre.querySelectorAll(".ed-src-dollar").length, 2);

// 程序 refresh 与滚动同步
area.value = "滚动 $z$";
area.scrollTop = 40;
area.scrollLeft = 4;
global.JzoSrcHighlight.refresh(area);
assert.strictEqual(pre.textContent, "滚动 $z$");
assert.strictEqual(pre.querySelectorAll(".ed-src-dollar").length, 2);
assert.strictEqual(pre.scrollTop, 40, "覆盖层滚动同步");
assert.strictEqual(pre.scrollLeft, 4);

// 重复 scan 幂等，不套两层 wrap
global.JzoSrcHighlight.scan(container);
assert.strictEqual(container.querySelectorAll(".ed-src-wrap").length, 1, "重复 scan 不重复包裹");
assert.strictEqual(container.querySelectorAll(".ed-src-highlight").length, 1);
assert.strictEqual(container.querySelectorAll(".ed-src-area").length, 1);

// 输入法合成期间临时隐藏覆盖层、恢复 textarea 文本可见
area.dispatch("compositionstart");
assert(hasClass(wrap, "is-composing"), "合成开始挂 is-composing");
area.dispatch("compositionend");
assert(!hasClass(wrap, "is-composing"), "合成结束摘掉 is-composing");

// 导出契约保留
assert.strictEqual(typeof global.JzoSrcHighlight.refresh, "function");
assert.strictEqual(typeof global.JzoSrcHighlight.scan, "function");

// 样式：只红 $，覆盖层与 textarea 逐项对齐，选中仍可读
const css = fs.readFileSync(path.join(DIST, "layout_canvas.css"), "utf8");
const rootCss = fs.readFileSync(path.join(DIST, "layout.css"), "utf8");
const highlightModule = fs.readFileSync(path.join(DIST, "ui_src_highlight.js"), "utf8");
const rule = (text, selector) => {
  const at = text.indexOf("\n" + selector);
  assert(at >= 0, "缺少样式规则 " + selector);
  const open = text.indexOf("{", at);
  const close = text.indexOf("}", open);
  return text.slice(open + 1, close);
};
const baseArea = rule(css, ".ed-src-area {");
const basePre = rule(css, ".ed-src-highlight {");
const fieldArea = rule(css, ".ed-src-fields .ed-src-area {");
const fieldPre = rule(css, ".ed-src-fields .ed-src-highlight {");
assert(/#d92d20/.test(rootCss) && /--ed-dollar\s*:/.test(rootCss), "主题变量定义醒目红 --ed-dollar");
assert(/\.ed-src-dollar\s*\{[^}]*color\s*:\s*var\(--ed-dollar/.test(css), "只有 .ed-src-dollar 用红色着色");
assert(!/\.ed-src-math\b/.test(css), "旧公式高亮样式已整块撤除");
assert(!/ed-src-math/.test(highlightModule), "高亮模块不再产出公式语法类名");
assert(/color\s*:\s*var\(--ink\)/.test(basePre) && !/color\s*:\s*transparent/.test(basePre),
  "覆盖层文字为正常墨色，不是透明");
assert(/\.ed-src-wrap\.has-overlay\s*>\s*\.ed-src-area\s*\{[^}]*color\s*:\s*transparent/.test(css),
  "textarea 文字透明，由覆盖层显示红 $ 与正文");
assert(/\.ed-src-wrap\.has-overlay\s*>\s*\.ed-src-area::selection\s*\{[^}]*background\s*:\s*rgba\(/.test(css),
  "选区用半透明底色，不盖住覆盖层文字");
assert(/\.ed-src-wrap\.is-composing\s*>\s*\.ed-src-area\s*\{[^}]*color\s*:\s*var\(--ink\)/.test(css)
  && /\.ed-src-wrap\.is-composing\s*>\s*\.ed-src-highlight\s*\{[^}]*visibility\s*:\s*hidden/.test(css),
  "输入法合成期间显示 textarea 文本、隐藏覆盖层");
assert(/::placeholder\s*\{[^}]*color\s*:\s*var\(--ink-soft\)/.test(css), "空字段占位提示仍可见");
const pick = (text, key) => {
  const match = new RegExp(key + "\\s*:\\s*([^;]+)").exec(text);
  return match ? match[1].trim() : "";
};
["font-family", "font-size", "line-height", "padding", "border", "white-space", "word-break", "tab-size"].forEach((key) => {
  const a = pick(baseArea, key).replace("var(--line)", "transparent");
  const b = pick(basePre, key);
  assert.strictEqual(b, a, "基础编辑区与覆盖层 " + key + " 必须一致（红 $ 不错位）");
});
["font-family", "font-size", "line-height", "padding", "border", "white-space", "word-break", "tab-size"].forEach((key) => {
  assert.strictEqual(pick(fieldPre, key), pick(fieldArea, key),
    "四块编辑层与覆盖层 " + key + " 必须一致（红 $ 不错行）");
});

console.log("ok - 源码栏纯文本 + 红色 $：无语法高亮类名、覆盖层同步/幂等/合成态、编辑面与样式对齐");
