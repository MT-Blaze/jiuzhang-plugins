/**
 * 行内公式渲染间距回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_math_spacing.js
 *
 * 2026-12-19 口径：渲染行内公式时，不管源码里 $ 两侧有没有空格，
 * 公式与相邻的汉字/字母/数字之间统一留 0.3em；与标点（，。；：、！？括号等）
 * 紧贴不留；源码里公式两侧的空格在渲染副本里吃掉，绝不双倍留白；
 * 块级公式不挂左右间距。只动渲染副本，源码一字不回写。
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
  return {
    prev: at > 0 ? siblings[at - 1] : null,
    next: at >= 0 && at + 1 < siblings.length ? siblings[at + 1] : null,
  };
}

function makeText(value) {
  return {
    nodeType: 3,
    nodeValue: String(value),
    childNodes: [],
    parentNode: null,
    get textContent() { return this.nodeValue; },
    get previousSibling() { return siblingsOf(this).prev; },
    get nextSibling() { return siblingsOf(this).next; },
  };
}

function makeEl(tag) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    set innerHTML(html) { this._html = String(html); },
    get innerHTML() { return this._html || ""; },
    get previousSibling() { return siblingsOf(node).prev; },
    get nextSibling() { return siblingsOf(node).next; },
    get textContent() {
      return this.childNodes.map((child) => (
        child.nodeType === 3 ? child.nodeValue : String(child.textContent || "")
      )).join("");
    },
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
  };
  return node;
}

global.document = {
  createElement: (tag) => makeEl(tag),
  createTextNode: makeText,
};
global.JzoMath = {
  render(tex, display) { return "<mjx" + (display ? " display" : "") + ">" + tex + "</mjx>"; },
};

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_rich.js"), "utf8"))(global);
const rich = global.JzoEditorRich.create({});

function mathSpans(node, out) {
  const list = out || [];
  (node.childNodes || []).forEach((child) => {
    if (child.nodeType !== 1) return;
    const cls = String(child.className || "").split(/\s+/);
    if (cls.indexOf("ed-math") >= 0 || cls.indexOf("ed-math-block") >= 0) list.push(child);
    mathSpans(child, list);
  });
  return list;
}

function render(text) {
  const host = makeEl("div");
  rich.appendRich(host, text);
  return host;
}

function hasClass(node, name) { return node.classList.contains(name); }

// 1. 无空格贴汉字：两侧都挂间距，汉字不被吃掉。
{
  const host = render("因为$x$是偶函数");
  const spans = mathSpans(host);
  assert.strictEqual(spans.length, 1);
  assert(hasClass(spans[0], "ed-math-gap-l"), "公式前贴汉字要留左间距");
  assert(hasClass(spans[0], "ed-math-gap-r"), "公式后贴汉字要留右间距");
  assert.strictEqual(host.childNodes[0].nodeValue, "因为");
  assert.strictEqual(host.childNodes[2].nodeValue, "是偶函数");
}

// 2. 源码有空格 / 多个空格 / NBSP：渲染后与无空格完全一致，不留双倍空白。
{
  const spaced = render("因为  \u00a0$x$\u3000是偶函数");
  const tight = render("因为$x$是偶函数");
  const spans = mathSpans(spaced);
  assert.strictEqual(spans.length, 1);
  assert(hasClass(spans[0], "ed-math-gap-l") && hasClass(spans[0], "ed-math-gap-r"),
    "源码有空格时仍要挂同一套间距类");
  assert.strictEqual(spaced.childNodes[0].nodeValue, "因为", "公式左侧源码空格在渲染副本里去掉");
  assert.strictEqual(spaced.childNodes[2].nodeValue, "是偶函数", "公式右侧源码空格在渲染副本里去掉");
  assert.strictEqual(spaced.childNodes[0].nodeValue, tight.childNodes[0].nodeValue);
  assert.strictEqual(spaced.childNodes[2].nodeValue, tight.childNodes[2].nodeValue);
}

// 3. 标点不加间距：中文标点、括号、英文标点都与公式紧贴。
{
  for (const [text, left, right, expectL, expectR] of [
    ["$x$，", null, "，", false, false],
    ["（$x$）", "（", "）", false, false],
    ["所以$f(-x)=f(x)$，即", "所以", "，即", true, false],
    ["$x$。", null, "。", false, false],
    ["$x$、$y$", null, "、", false, false],
    ["$x$；", null, "；", false, false],
    ["$x$：", null, "：", false, false],
    ["$x$!", null, "!", false, false],
    ["$x$.", null, ".", false, false],
  ]) {
    const host = render(text);
    const spans = mathSpans(host);
    assert(spans.length >= 1, text);
    assert.strictEqual(hasClass(spans[0], "ed-math-gap-l"), expectL, text + " 左间距");
    assert.strictEqual(hasClass(spans[0], "ed-math-gap-r"), expectR, text + " 右间距");
    const before = spans[0].previousSibling;
    const after = spans[0].nextSibling;
    if (left) assert.strictEqual(before && before.nodeValue, left, text + " 左侧文字不变");
    if (right) assert.strictEqual(after && after.nodeValue, right, text + " 右侧标点不变");
  }
}

// 4. 字母/数字/希腊字母相邻也留间距；标点隔开后各自判定。
{
  const host = render("2$x$A");
  const spans = mathSpans(host);
  assert(hasClass(spans[0], "ed-math-gap-l"), "数字与公式相邻留左间距");
  assert(hasClass(spans[0], "ed-math-gap-r"), "英文字母与公式相邻留右间距");
  assert.strictEqual(host.childNodes[0].nodeValue, "2");
  assert.strictEqual(host.childNodes[2].nodeValue, "A");

  const paren = render("函数f($x$)的定义域");
  const pspans = mathSpans(paren);
  assert(!hasClass(pspans[0], "ed-math-gap-l"), "左括号与公式紧贴");
  assert(!hasClass(pspans[0], "ed-math-gap-r"), "右括号与公式紧贴");
}

// 5. 源码标点 + 空格：空格被吃掉，标点保持紧贴不挂间距。
{
  const host = render("所以$f(-x)=f(x)$ ，即");
  const spans = mathSpans(host);
  assert(hasClass(spans[0], "ed-math-gap-l"));
  assert(!hasClass(spans[0], "ed-math-gap-r"), "公式后是空格+逗号时标点紧贴，不补间距");
  assert.strictEqual(spans[0].nextSibling.nodeValue, "，即");
}

// 6. 行首/行尾公式不挂多余间距；块级公式不挂左右间距。
{
  const edge = render("$x$");
  assert(!hasClass(mathSpans(edge)[0], "ed-math-gap-l"));
  assert(!hasClass(mathSpans(edge)[0], "ed-math-gap-r"));
  const blockSpan = rich.mathNode("x=1", true, "$$x=1$$");
  assert(hasClass(blockSpan, "ed-math-block"), "块级公式仍是 .ed-math-block");
  assert(!hasClass(blockSpan, "ed-math-gap-l") && !hasClass(blockSpan, "ed-math-gap-r"),
    "块级公式不挂左右间距");
}

// 7. 样式口径：0.3em，两向各自独立。
{
  const css = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/layout_canvas.css"), "utf8");
  assert(/\.ed-math\.ed-math-gap-l\s*\{\s*margin-left:\s*0\.3em;\s*\}/.test(css),
    "左间距 0.3em");
  assert(/\.ed-math\.ed-math-gap-r\s*\{\s*margin-right:\s*0\.3em;\s*\}/.test(css),
    "右间距 0.3em");
}

console.log("ok - 行内公式渲染间距：文字/字母/数字两侧统一 0.3em，标点紧贴，源码空格不双倍，块级不挂");
