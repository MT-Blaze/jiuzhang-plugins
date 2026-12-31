/**
 * 渲染栏罗马数字小问题头 + 题干图片独立成行回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_roman_subitem.js
 *
 * 钉住：
 *  1) 行首 $(i)$ / $(ii)$ / $(\mathrm{I})$ / $(\mathrm{i})$ 等公式包裹罗马小问
 *     挂 .ed-subitem，和 (1) 同一缩进口径；普通公式 $(x+1)$ / $f(x)$ 不挂；
 *  2) 内联小问切分 splitInlineSubitems 识别句末/答案后的 $(\mathrm{I})$ /
 *     $(ii)$，公式内非整段小问不切、行尾不无限循环；
 *  3) displayStem 把题干里的所有图片（前/中/后，前后夹文字）都拆成独立行块：
 *     图片所在 p 挂 .ed-figure-line 且不与文字同段；选择题作答位仍在图前。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");
global.window = global;

function siblingsOf(node) {
  const siblings = node && node.parentNode && node.parentNode.childNodes;
  if (!siblings) return { prev: null, next: null };
  const at = siblings.indexOf(node);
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
    addEventListener() {},
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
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
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    get innerHTML() { return this._html || ""; },
    set innerHTML(html) { this._html = String(html); },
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
  createTextNode: (value) => makeText(value),
};
global.JzoMath = {
  render(tex, display) { return "<mjx" + (display ? " display" : "") + ">" + tex + "</mjx>"; },
};

new Function("window", fs.readFileSync(path.join(DIST, "core_rich.js"), "utf8"))(global);
new Function("window", fs.readFileSync(path.join(DIST, "core_exam_source.js"), "utf8"))(global);
const rich = global.JzoEditorRich.create({});
const exam = global.JzoEditorExamSource.create({});

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function renderBody(text) {
  const host = makeEl("div");
  rich.appendBody(host, text);
  return host;
}

function lines(host) {
  return host.childNodes.filter((node) => node.nodeType === 1);
}

// 1. 行首公式包裹罗马小问：识别并挂 .ed-subitem（小写斜体 / 大写正体 / 正体小写）。
{
  const host = renderBody([
    "$(i)$ 求 $a$",
    "$(ii)$ 求 $b$",
    "$(viii)$ 求 $c$",
    "$(x)$ 求 $d$",
    "$(\\mathrm{I})$ 求 $e$",
    "$(\\mathrm{II})$ 求 $f$",
    "$(\\mathrm{i})$ 求 $g$",
    "$(\\mathrm{ii})$ 求 $h$",
    "$ ( i ) $ 求 $k$",
  ].join("\n"));
  const rendered = lines(host);
  assert.strictEqual(rendered.length, 9);
  rendered.forEach((line, index) => {
    assert(hasClass(line, "ed-subitem"),
      "第 " + (index + 1) + " 行公式罗马小问应挂 .ed-subitem：" + line.textContent);
  });
}

// 2. 普通公式 / 数学变量不误挂 .ed-subitem。
{
  const host = renderBody([
    "已知 $(x+1)$ 的值",
    "$f(x)$ 的定义域",
    "$(\\mathrm{abc})$ 不是罗马",
    "由 $(i)$ 可得",
  ].join("\n"));
  lines(host).forEach((line) => {
    assert(!hasClass(line, "ed-subitem"), "不该挂 .ed-subitem：" + line.textContent);
  });
}

// 3. 内联小问切分：句末/答案后的公式罗马小问切开；行内引用不切。
{
  const parts = rich.splitInlineSubitems("（1）$a$；$(ii)$ $b$", false);
  assert.strictEqual(parts.length, 2, JSON.stringify(parts));
  assert(parts[1].indexOf("$(ii)$") === 0);

  const answerParts = rich.splitInlineSubitems("答案：$a$；$(\\mathrm{II})$ $b$", true);
  assert.strictEqual(answerParts.length, 2, JSON.stringify(answerParts));
  assert(answerParts[1].indexOf("$(\\mathrm{II})$") === 0);

  const reference = rich.splitInlineSubitems("已知$(ii)$成立", false);
  assert.strictEqual(reference.length, 1, "句中引用不切");

  const nested = rich.splitInlineSubitems("$x+(\\mathrm{I})$ 的值", false);
  assert.strictEqual(nested.length, 1, "大公式里的标签不切");

  // 行尾就是小问标记：不得死循环、不丢内容。
  const tail = rich.splitInlineSubitems("$(i)$", false);
  assert.deepStrictEqual(tail, ["$(i)$"]);
}

// 4. 题干图片全部独立成行：前后有文字也各占一块，不与文字同 p。
{
  const stem = exam.displayStem(
    "已知 ![](/static/pending/a.png) 与 ![](/static/pending/b.png) 求值",
    "solution");
  assert(stem.indexOf("已知\n\n![](/static/pending/a.png)\n\n与") === 0, stem);
  const host = renderBody(stem);
  const rendered = lines(host);
  assert.strictEqual(rendered.length, 5, JSON.stringify(rendered.map((x) => x.textContent)));
  const imgLines = rendered.filter((line) => line.childNodes.some((child) =>
    child.tagName === "IMG"));
  assert.strictEqual(imgLines.length, 2);
  imgLines.forEach((line) => {
    assert(hasClass(line, "ed-figure-line"), "图片行挂 .ed-figure-line");
    assert.strictEqual(line.textContent.trim(), "", "图片行不夹正文：" + line.textContent);
    assert.strictEqual(line.childNodes.length, 1, "图片行只含图片节点");
  });
  const textLines = rendered.filter((line) => !hasClass(line, "ed-figure-line"));
  assert.deepStrictEqual(textLines.map((line) => line.textContent.trim()),
    ["已知", "与", "求值"]);
}

// 4b. 展示口径同步剥题干最开头分值括号（存量源码未迁移时也不显示）；句中与不完整标记不动。
{
  assert.strictEqual(exam.displayStem("（17分）已知 $x$", "solution"), "已知 $x$");
  assert.strictEqual(exam.displayStem("(本小题满分 12 分)\n\n已知 $x$", "solution"), "已知 $x$");
  assert.strictEqual(exam.displayStem("已知（17分）$x$", "solution"), "已知（17分）$x$");
  assert.strictEqual(exam.displayStem("（17分值）已知", "solution"), "（17分值）已知");
  assert.strictEqual(exam.displayStem("（17分）", "solution"), "（17分）");
}

// 5. 选择题末尾图片：作答位 \paren 仍在图前，图片独立成行。
{
  const stem = exam.displayStem("如图，该几何体是\\paren\n\n![](/static/pending/cone.png)",
    "single_choice");
  assert(stem.indexOf("\\paren") < stem.indexOf("![]("), stem);
  const host = renderBody(stem);
  const rendered = lines(host);
  const imgLine = rendered.find((line) => hasClass(line, "ed-figure-line"));
  assert(imgLine, "末尾图片独立成行");
  assert.strictEqual(imgLine.childNodes.length, 1);
  assert(rendered[0].textContent.indexOf("\\paren") < 0);
  assert(rendered[0].childNodes.some((child) => hasClass(child, "ed-math")),
    "\\paren 走公式/作答位渲染在正文行");
}

console.log("ok - 罗马小问题头公式写法（$(i)$ / $(\\mathrm{I})$）缩进与题干图片独立成行");
