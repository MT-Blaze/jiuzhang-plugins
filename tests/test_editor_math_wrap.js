/**
 * 超长行内公式自动折行回归（Node 直跑，最小 DOM 替身，不依赖浏览器 / MathJax 二进制）。
 *
 *   node tests/test_editor_math_wrap.js
 *
 * 钉住：
 *   1. splitInlineMath 只在 TeX 顶层关系符/二元运算符/逗号处切段；
 *      分式、根式、上下标、括号组、\left…\right、环境、集合建构式内部一律不切；
 *   2. 只有「自然宽度 > 当前栏宽」的 .ed-math 才折成多段 .ed-math-seg，
 *      段间留零宽断点，段首补回关系符/运算符/逗号间距；外层 data-ed-raw 原样保留；
 *   3. 短公式保持单枚 SVG，不挂折行类、不拆段；
 *   4. 栏宽变宽后还原单枚 SVG；再变窄命中缓存，不重复送 MathJax；
 *   5. 顶层无安全断点的巨型结构兜底挂 .ed-math-oversize 等比缩放，不横向溢出；
 *   6. 样式表口径与渲染栏接线（calibrateChoices 后必 calibrateMath）。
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

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function walkElements(node, out) {
  const list = out || [];
  (node.childNodes || []).forEach((child) => {
    if (child.nodeType !== 1) return;
    list.push(child);
    walkElements(child, list);
  });
  return list;
}

function makeEl(tag, className) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    style: {},
    _html: "",
    _width: 0,
    _display: "",
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      const at = this.childNodes.indexOf(child);
      if (at >= 0) {
        this.childNodes.splice(at, 1);
        child.parentNode = null;
      }
      return child;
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
    set innerHTML(html) {
      this._html = String(html);
      this.childNodes.forEach((child) => { child.parentNode = null; });
      this.childNodes = [];
    },
    get innerHTML() { return this._html; },
    get firstChild() { return this.childNodes.length ? this.childNodes[0] : null; },
    get previousSibling() { return siblingsOf(node).prev; },
    get nextSibling() { return siblingsOf(node).next; },
    getBoundingClientRect() {
      const width = Number(this._width) || 0;
      return { left: 0, right: width, top: 0, bottom: 20, width, height: 20 };
    },
    querySelectorAll(selector) {
      const classes = String(selector || "").split(",")
        .map((part) => part.trim().replace(/^\./, "")).filter(Boolean);
      if (!classes.length) return [];
      return walkElements(this, []).filter((el) => classes.some((name) => hasClass(el, name)));
    },
    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) {
      if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name;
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
global.getComputedStyle = function (node) {
  const display = node && node._display
    ? node._display
    : (node && node.tagName === "SPAN" ? "inline" : "block");
  return {
    display,
    paddingLeft: "0px",
    paddingRight: "0px",
    borderLeftWidth: "0px",
    borderRightWidth: "0px",
  };
};

const calls = [];
global.JzoMath = {
  render(tex, display) {
    calls.push({ tex: tex, display: display });
    const escaped = String(tex).replace(/&/g, "&amp;").replace(/"/g, "&quot;");
    return '<mjx data-tex="' + escaped + '" data-display="' + (display ? "1" : "0") + '"></mjx>';
  },
};

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_rich.js"), "utf8"))(global);
const rich = global.JzoEditorRich.create({});

// ---------- 1. 切段规则 ----------
{
  const LONG = String.raw`\overrightarrow{QM} \cdot \overrightarrow{QN} = (x_1+3)(x_2+3)+y_1y_2 = (my_1+1)(my_2+1)+y_1y_2 = (m^2+1)y_1y_2+m(y_1+y_2)+1`;
  const parts = rich.splitInlineMath(LONG);
  assert.deepStrictEqual(parts, [
    String.raw`\overrightarrow{QM}`,
    String.raw`\cdot \overrightarrow{QN}`,
    String.raw`= (x_1+3)(x_2+3)`,
    String.raw`+y_1y_2`,
    String.raw`= (my_1+1)(my_2+1)`,
    String.raw`+y_1y_2`,
    String.raw`= (m^2+1)y_1y_2`,
    String.raw`+m(y_1+y_2)`,
    String.raw`+1`,
  ], "长公式应在顶层 =、\cdot、+ 处切段，括号/上下标内部不切");
  assert.strictEqual(parts.join("").replace(/\s+/g, ""),
    LONG.replace(/\s+/g, ""), "切段只能去空白，不能丢字符");

  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`\frac{a+b}{c-d} + \sqrt{x^2+y^2}`),
    [String.raw`\frac{a+b}{c-d}`, String.raw`+ \sqrt{x^2+y^2}`],
    "分式、根式内部不切，只切顶层 +");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`f(a,b)+c`),
    ["f(a,b)", "+c"], "圆括号参数内部不切");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`\left( a+b \right) + \left\{ x \mid x=1,2 \right\}`),
    [String.raw`\left( a+b \right)`, String.raw`+ \left\{ x \mid x=1,2 \right\}`],
    "\\left…\\right 内部不切，只在成对定界符之外切");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`\begin{aligned} a &= b+c \\ d &= e-f \end{aligned} + 1`),
    [String.raw`\begin{aligned} a &= b+c \\ d &= e-f \end{aligned}`, "+ 1"],
    "环境内部不切，只在 \\end 之后切");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`\{x \mid x>0, x\ne 1\} + [0,1]`),
    [String.raw`\{x \mid x>0, x\ne 1\}`, "+ [0,1]"],
    "集合建构式与区间括号内部不切");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`x=-1+2`),
    ["x", "=-1", "+2"],
    "等号后的负号是单元负号，不在负号前断行");
  assert.deepStrictEqual(
    rich.splitInlineMath("a,b,c"),
    ["a,", "b,", "c"],
    "顶层逗号断在逗号后，不把逗号甩到下一行行首");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`\dfrac{a}{\dfrac{1}{2}}`),
    [String.raw`\dfrac{a}{\dfrac{1}{2}}`],
    "没有顶层断点的公式原样单段");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`\left(\overrightarrow{AB}+\overrightarrow{AC}\right)`),
    [String.raw`\left(\overrightarrow{AB}+\overrightarrow{AC}\right)`],
    "整组 \\left…\\right 原样单段");
  assert.deepStrictEqual(
    rich.splitInlineMath(String.raw`a \rightarrow b + c`),
    ["a", String.raw`\rightarrow b`, "+ c"],
    "关系命令也只在顶层值之后切，关系符留在下一段行首");
}

// ---------- 2. 窄容器：放不下才折行，段首补间距 ----------
function makeBlock(width) {
  const line = makeEl("p", "ed-line");
  line._display = "block";
  line._width = width;
  const host = makeEl("div", "ed-pane-body");
  host.appendChild(line);
  return { host, line };
}

const LONG_TEX = String.raw`\overrightarrow{QM} \cdot \overrightarrow{QN} = (x_1+3)(x_2+3)+y_1y_2 = (m^2+1)y_1y_2`;
{
  calls.length = 0;
  const { host, line } = makeBlock(300);
  rich.appendRich(line, "所以 $" + LONG_TEX + "$ 是。");
  const span = walkElements(host, []).filter((el) => hasClass(el, "ed-math"))[0];
  assert(span, "appendRich 应渲染出 .ed-math");
  const rawAttr = span.getAttribute("data-ed-raw");
  const singleHtml = span.innerHTML;
  assert.strictEqual(rawAttr, "$" + LONG_TEX + "$", "data-ed-raw 必须是完整原始记号");
  assert.strictEqual(span.getAttribute("contenteditable"), "false");
  span._width = 900; // 自然宽度远大于栏宽 300

  const initialCalls = calls.length;
  const wrapped = rich.layoutMath(host);
  assert.strictEqual(wrapped, 1, "超宽公式应被折行");
  assert(hasClass(span, "ed-math-wrapped"), "外层保留 .ed-math 并挂 .ed-math-wrapped");
  assert(hasClass(span, "ed-math-gap-l") && hasClass(span, "ed-math-gap-r"),
    "公式与相邻中文的间距类不受折行影响");
  assert.strictEqual(span.getAttribute("data-ed-raw"), rawAttr, "折行不改 data-ed-raw");
  assert.strictEqual(span.getAttribute("contenteditable"), "false");

  const segs = span.childNodes.filter((child) => child.nodeType === 1);
  assert(segs.length >= 4, "长公式应折成多段，实际 " + segs.length);
  segs.forEach((seg) => {
    assert(hasClass(seg, "ed-math-seg"), "每段挂 .ed-math-seg");
    assert.strictEqual(seg.getAttribute("contenteditable"), "false");
    assert(/^<mjx /.test(seg.innerHTML), "每段由 JzoMath.render 产物填充");
  });
  for (let i = 0; i < span.childNodes.length; i += 1) {
    if (i % 2 === 1) {
      assert.strictEqual(span.childNodes[i].nodeType, 3);
      assert.strictEqual(span.childNodes[i].nodeValue, "\u200b",
        "段间必须是零宽断点，浏览器才能在段边界折行");
    }
  }
  const segCalls = calls.slice(initialCalls).map((one) => one.tex);
  assert.strictEqual(segCalls[0], String.raw`\overrightarrow{QM}`);
  assert.strictEqual(segCalls[1], String.raw`{} \cdot \overrightarrow{QN}`,
    "续段以二元运算符起头时补 {}，保住 TeX 二元间距");
  assert.strictEqual(segCalls[2], String.raw`{} = (x_1+3)(x_2+3)`,
    "续段以关系符起头时补 {}，保住关系符间距");
  assert(segCalls.every((tex) => calls.some((c) => c.tex === tex && c.display === false)));

  // 再次 layout 不应重复渲染（已在折行态，宽度仍不够）。
  const before = calls.length;
  assert.strictEqual(rich.layoutMath(host), 1);
  assert.strictEqual(calls.length, before, "已折行公式重复校准不得重复调 JzoMath.render");

  // 栏宽变宽：还原单枚 SVG，恢复原始 innerHTML。
  line._width = 1000;
  assert.strictEqual(rich.layoutMath(host), 0, "栏宽足够时应还原单枚 SVG");
  assert(!hasClass(span, "ed-math-wrapped"));
  assert.strictEqual(span.innerHTML, singleHtml, "还原后内容必须与初始单枚 SVG 一致");
  assert.strictEqual(calls.length, before, "还原不得重新渲染");

  // 再变窄：命中段缓存，不重复送 MathJax。
  line._width = 300;
  assert.strictEqual(rich.layoutMath(host), 1);
  assert.strictEqual(calls.length, before, "第二次折行必须命中缓存，不重复渲染");
  assert.strictEqual(span.getAttribute("data-ed-raw"), rawAttr, "反复折行/还原仍不改原始记号");
}

// 逗号断点：续段前补 \, 细间距，不把逗号甩到行首。
{
  calls.length = 0;
  const { host, line } = makeBlock(120);
  rich.appendRich(line, "$a,b,c$");
  const span = walkElements(host, []).filter((el) => hasClass(el, "ed-math"))[0];
  span._width = 600;
  assert.strictEqual(rich.layoutMath(host), 1);
  const segs = span.childNodes.filter((child) => child.nodeType === 1);
  assert.strictEqual(segs.length, 3);
  assert(segs[0].innerHTML.indexOf(String.raw`data-tex="a,"`) >= 0);
  assert(segs[1].innerHTML.indexOf(String.raw`data-tex="\, b,"`) >= 0, segs[1].innerHTML);
  assert(segs[2].innerHTML.indexOf(String.raw`data-tex="\, c"`) >= 0, segs[2].innerHTML);
}

// ---------- 3. 短公式原样不动 ----------
{
  calls.length = 0;
  const { host, line } = makeBlock(300);
  rich.appendRich(line, "已知 $x=1$ 与 $\\dfrac{a}{b}$。");
  const spans = walkElements(host, []).filter((el) => hasClass(el, "ed-math"));
  assert.strictEqual(spans.length, 2);
  spans.forEach((span) => {
    span._width = 120;
    const html = span.innerHTML;
    assert.strictEqual(rich.layoutMath(host), 0, "放得下的公式不折行");
    assert(!hasClass(span, "ed-math-wrapped"));
    assert(!hasClass(span, "ed-math-oversize"));
    assert.strictEqual(span.innerHTML, html);
    assert.strictEqual(span.childNodes.length, 0, "短公式不许被塞段节点");
  });
}

// ---------- 4. 顶层无安全断点的巨型结构：兜底等比缩放 ----------
{
  calls.length = 0;
  const { host, line } = makeBlock(300);
  const tex = String.raw`\dfrac{\dfrac{123456789}{987654321}}{\dfrac{abcdefghi}{jklmnopqr}}`;
  rich.appendRich(line, "$" + tex + "$");
  const span = walkElements(host, []).filter((el) => hasClass(el, "ed-math"))[0];
  span._width = 900;
  const html = span.innerHTML;
  const callCount = calls.length;
  assert.strictEqual(rich.layoutMath(host), 0, "切不开的巨型结构不计入折行数");
  assert(hasClass(span, "ed-math-oversize"), "无断点超宽公式挂 .ed-math-oversize 等比缩放");
  assert(!hasClass(span, "ed-math-wrapped"));
  assert.strictEqual(span.innerHTML, html, "兜底缩放不破坏原始 SVG 内容");
  assert.strictEqual(calls.length, callCount, "无断点公式不额外送渲染");

  line._width = 1200;
  assert.strictEqual(rich.layoutMath(host), 0);
  assert(!hasClass(span, "ed-math-oversize"), "栏宽足够后撤掉兜底缩放类");
  assert.strictEqual(span.innerHTML, html);
}

// ---------- 4b. 块级公式（\[...\] / .ed-math-block）同样折行，不横向滚动 ----------
{
  calls.length = 0;
  const { host, line } = makeBlock(300);
  const span = rich.mathNode(LONG_TEX, true, "\\[" + LONG_TEX + "\\]");
  assert(hasClass(span, "ed-math-block"), "块公式节点仍是 .ed-math-block");
  line.appendChild(span);
  span._width = 900;
  assert.strictEqual(rich.layoutMath(host), 1, "超宽块公式也要计入折行");
  assert(hasClass(span, "ed-math-block") && hasClass(span, "ed-math-wrapped"),
    "块公式折行保留 .ed-math-block 并挂 .ed-math-wrapped");
  assert.strictEqual(span.getAttribute("data-ed-raw"), "\\[" + LONG_TEX + "\\]");
  assert(span.childNodes.filter((c) => c.nodeType === 1 && hasClass(c, "ed-math-seg")).length >= 4);
  line._width = 1000;
  assert.strictEqual(rich.layoutMath(host), 0);
  assert(!hasClass(span, "ed-math-wrapped"));
  assert(/^<mjx /.test(span.innerHTML));
}

// ---------- 5. 答案行内嵌在 inline span 里：向上找最近的块/行内块量栏宽 ----------
{
  calls.length = 0;
  const host = makeEl("div", "ed-pane-body");
  const answerLine = makeEl("span", "ed-q-answer-line");
  answerLine._display = "inline-block";
  answerLine._width = 320;
  const value = makeEl("span", "ed-q-answer-val");
  value._display = "inline";
  const line = makeEl("span", "ed-line-inline");
  line._display = "inline";
  host.appendChild(answerLine);
  answerLine.appendChild(value);
  value.appendChild(line);
  rich.appendRich(line, "$a+b+c+d+e+f+g+h+i+j+k+l+m+n+o+p$");
  const span = walkElements(host, []).filter((el) => hasClass(el, "ed-math"))[0];
  span._width = 800;
  assert.strictEqual(rich.layoutMath(host), 1,
    "父级是 inline span 时应向上找到 .ed-q-answer-line 的行内块宽度");
  assert(hasClass(span, "ed-math-wrapped"));
}

// ---------- 6. 样式与渲染栏接线 ----------
{
  const css = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/layout_canvas.css"), "utf8");
  assert(/\.ed-math\.ed-math-wrapped\s*\{[^}]*display:\s*inline;[^}]*background:\s*transparent;/.test(css),
    "折行外层要退回 inline 且去掉整块黄底");
  assert(/\.ed-math\.ed-math-wrapped\s*>\s*\.ed-math-seg,[\s\S]*?\{[^}]*display:\s*inline-block;[^}]*max-width:\s*100%;[^}]*background:\s*#fff59d;/.test(css),
    "折行段必须 inline-block + max-width:100% + 黄底");
  assert(/\.ed-math-block\.ed-math-wrapped\s*\{[^}]*display:\s*block;[^}]*overflow:\s*visible;/.test(css),
    "块公式折行必须改成可换行的 block，而不是 overflow-x:auto 横向滚动");
  assert(/\.ed-math\.ed-math-oversize\s+svg,[\s\S]*?\{[^}]*height:\s*auto;/.test(css),
    "无断点超宽公式兜底等比缩放");

  const columns = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_columns.js"), "utf8");
  assert(columns.indexOf("function calibrateMath()") >= 0,
    "ui_columns 必须提供 calibrateMath");
  assert(/calibrateChoices\(\); calibrateMath\(\); var rowH = alignRows\(\);/.test(columns),
    "renderAll / refreshRow 必须在 alignRows 之前校准公式折行");
  assert(columns.indexOf("calibrateMath(); alignRows(); releaseScroll(scrolls)") >= 0,
    "拖宽 / 窗口 resize 后同一帧内重排选项、折行公式并重算行高");
}

console.log("ok - 超长行内公式折行：顶层切段、短公式不动、结构不拆、变宽还原、无断点兜底缩放");
