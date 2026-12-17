/**
 * 公式环境安全降级回归（Node 直跑，最小 DOM 替身，不依赖浏览器 / MathJax 二进制）。
 *
 *   node tests/test_editor_latex_env.js
 *
 * 钉住的是「悬挂 \right」这一类清洗残渣：源数据里 `\left\{…\end{aligned}\right`
 * 后面直接跟闭合 $ 或中文标点，缺右定界符，MathJax 报错、render 回空串，
 * core_rich.js 的 mathNode 就把原始 $...$ 外露出来。修法是渲染前把悬挂的
 * `\right` 补成 `\right.`（合法的空右定界符）——只动显示，不回写源码。
 *
 * 同时钉住不许误伤：`\right.` 不二次改、`\rightarrow` / `\rightleftarrows` /
 * `\right)` / `\right\}` 一次都不碰；合法右定界符的公式照原样送渲染。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");

global.window = global;

// ---------- 最小 DOM 替身（够 appendRich 用） ----------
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
    parentNode: null,
    textContent: text == null ? "" : String(text),
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    setAttribute(key, value) {
      this.attrs[key] = String(value);
    },
    // 线上 span.innerHTML = svg 串；替身只剥标签留文字，方便断言「没有外露 $...$」。
    set innerHTML(html) {
      this._html = String(html);
      this.textContent = String(html).replace(/<[^>]*>/g, "");
    },
    get innerHTML() {
      return this._html || "";
    },
  };
  node.classList = {
    contains(name) {
      return String(node.className || "").split(/\s+/).indexOf(name) >= 0;
    },
    add(name) {
      if (!this.contains(name)) node.className = (node.className ? node.className + " " : "") + name;
    },
  };
  return node;
}

global.document = {
  createElement: (tag) => makeEl(tag),
  createTextNode: makeText,
};

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function walk(node, out) {
  (node.childNodes || []).forEach((child) => {
    if (child.nodeType !== 1) return;
    out.push(child);
    walk(child, out);
  });
  return out;
}

function mathSpans(host) {
  return walk(host, []).filter((node) => hasClass(node, "ed-math") || hasClass(node, "ed-math-block"));
}

function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.nodeValue;
  let text = String(node.textContent || "");
  (node.childNodes || []).forEach((child) => { text += textOf(child); });
  return text;
}

// ---------- 假 JzoMath ----------
// 「悬挂 \right」判定与修复规则各自独立：\right 后面是 . / 字母 / \ / ) / ] / } 都算合法，
// 其余（结束、空白、&、中英文标点）一律当缺陷 —— 与宿主 MathJax 报错回 "" 同一行为。
const HANGING_RIGHT = /\\right(?!\.)(?![A-Za-z\\)\]])/;
const calls = [];

// 假 render 自己先自证：连悬挂 \right 都认不出，这套回归就是空转。
assert.strictEqual(HANGING_RIGHT.test(String.raw`\left\{ x \right`), true,
  "假 JzoMath 必须把悬挂 \\right 判成渲染失败");
assert.strictEqual(HANGING_RIGHT.test(String.raw`\left\{ x \right.`), false,
  "补过定界符的 \\right. 必须判成可渲染");
assert.strictEqual(HANGING_RIGHT.test(String.raw`a \rightarrow b`), false);
assert.strictEqual(HANGING_RIGHT.test(String.raw`\left( x \right)`), false);

global.JzoMath = {
  render(tex, display) {
    calls.push({ tex: tex, display: display });
    if (HANGING_RIGHT.test(tex)) return "";
    return "<mjx>" + tex + "</mjx>";
  },
};

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_rich.js"), "utf8"))(global);
const rich = global.JzoEditorRich.create({});

function lastCall() {
  assert(calls.length, "JzoMath.render 一次都没被调用");
  return calls[calls.length - 1];
}

function renderText(text) {
  const host = makeEl("div");
  rich.appendRich(host, text);
  return host;
}

// ---------- Q21 真实片段（由 .tmp-q21.json 只读抄录，逐字一致） ----------
// 原样：`…\end{aligned}\right$。 ，即方程…`
const Q21_ALIGNED = String.raw`（2）由题意结合函数 $f(x)$ 的单调性得 $\left\{\begin{aligned}\mathrm{e}^{a}&=3a,\\ \mathrm{e}^{b}&=3b\end{aligned}\right$。 ，即方程 $\mathrm{e}^{x}=3x$ 有两个不等实根.`;
// 原样：`…\end{array} \right$。 ，转…`
const Q21_ARRAY = String.raw`根据函数 $g(x) = \dfrac{4x}{x^2 + 1}$ 在 $[0,1]$ 上为单调递增得到 $\left\{ \begin{array}{l} g(a) = ka, \\ g(b) = kb \end{array} \right$。 ，转化为方程 $\dfrac{4x}{x^2 + 1} = kx$ 在 $[0,1]$ 上有两个不等实根进而转化为 $kx^2 + k - 4 = 0$ 在 $(0,1]$ 至少有一个实根。`;

// 1. aligned 环境：补出 \right. 后真的渲染，不再把 $...$ 原文摆出来。
let host = renderText(Q21_ALIGNED);
let spans = mathSpans(host);
assert.strictEqual(spans.length, 3, "Q21（2）片段应切出 3 个行内公式");
let aligned = spans.filter((node) => node.innerHTML.indexOf("aligned") >= 0);
assert.strictEqual(aligned.length, 1, "aligned 公式必须渲染成功（不是回退）");
assert(/^<mjx>/.test(aligned[0].innerHTML), "aligned 公式必须走 JzoMath.render 的产物");
assert(aligned[0].innerHTML.indexOf(String.raw`\right.`) >= 0, "送渲染的 tex 必须已经补成 \\right.");
const alignedCall = calls.filter((one) => one.tex.indexOf("aligned") >= 0)[0];
assert(alignedCall, "aligned 公式必须调用过 JzoMath.render");
assert.strictEqual(alignedCall.display, false, "行内公式不许按显示公式渲染");
assert(/\\end\{aligned\}\\right\.$/.test(alignedCall.tex),
  "悬挂 \\right 必须补成 \\right. 后送渲染，实际收到：" + alignedCall.tex);
assert(alignedCall.tex.indexOf(String.raw`\left\{`) >= 0, "左定界符一字不动");
spans.forEach((node) => {
  assert(!/^\$/.test(node.textContent),
    "公式不许回退成原始 $...$ 外露：" + node.textContent);
});
assert(textOf(host).indexOf("$\\left") < 0, "整段渲染结果里不许留 $\\left 原文");

// 2. array 环境（同一类残渣）：同样补成 \right. 并渲染。
host = renderText(Q21_ARRAY);
spans = mathSpans(host);
assert.strictEqual(spans.length, 7, "Q21（3）片段应切出 7 个行内公式");
const arraySpan = spans.filter((node) => node.innerHTML.indexOf("array") >= 0)[0];
assert(arraySpan, "array 公式必须渲染成功（不是回退）");
assert(/^<mjx>/.test(arraySpan.innerHTML), "array 公式必须走 JzoMath.render 的产物");
const arrayCall = calls.filter((one) => one.tex.indexOf("array") >= 0)[0];
assert(arrayCall, "array 公式必须调用过 JzoMath.render");
assert(/\\end\{array\}\s*\\right\.$/.test(arrayCall.tex),
  "array 公式的悬挂 \\right 必须补成 \\right.，实际收到：" + arrayCall.tex);
spans.forEach((node) => {
  assert(!/^\$/.test(node.textContent), "公式不许回退成原始 $...$ 外露：" + node.textContent);
});

// 3. 嵌套分数 / 嵌套 \left...\right.：合法写法一字不动，绝不出现 \right.. 。
let node = rich.mathNode(String.raw`\dfrac{a}{\dfrac{1}{2}}`, false);
assert.strictEqual(lastCall().tex, String.raw`\dfrac{a}{\dfrac{1}{2}}`);
assert(/^<mjx>/.test(node.innerHTML));

node = rich.mathNode(String.raw`\left(\dfrac{1}{\dfrac{2}{3}}\right.`, false);
assert.strictEqual(lastCall().tex, String.raw`\left(\dfrac{1}{\dfrac{2}{3}}\right.`,
  "合法的 \\right. 不许二次改");
assert(lastCall().tex.indexOf(String.raw`\right..`) < 0, "不许把 \\right. 改坏成 \\right..");

// 4. 双美元 $$...$$ 禁止作为块公式独行：折成行内 $...$，同样补 \right.。
host = renderText(String.raw`$$\left\{ \begin{array}{l} g(a) = ka, \\ g(b) = kb \end{array} \right$$`);
spans = mathSpans(host);
assert.strictEqual(spans.length, 1, "双美元公式只切出一块");
assert(hasClass(spans[0], "ed-math"), "双美元公式必须收敛为行内 .ed-math");
assert(!hasClass(spans[0], "ed-math-block"), "双美元公式不许再挂 .ed-math-block 独行");
assert(/^<mjx>/.test(spans[0].innerHTML), "公式必须渲染成功");
const displayCall = lastCall();
assert.strictEqual(displayCall.display, false, "收敛后的公式按行内渲染");
assert(/\\right\.$/.test(displayCall.tex), "公式的悬挂 \\right 也要补：" + displayCall.tex);

// 5. 合法右定界符与命令一律不碰。
const UNTOUCHED = [
  String.raw`a \rightarrow b`,
  String.raw`a \rightleftarrows b`,
  String.raw`\left( \frac{1}{2} \right)`,
  String.raw`\left\{ x \right\}`,
  String.raw`\left| x \right|`,
  String.raw`\left( x \right.`,
];
UNTOUCHED.forEach((tex) => {
  rich.mathNode(tex, false);
  assert.strictEqual(lastCall().tex, tex, "合法写法被误改：" + tex + " → " + lastCall().tex);
});
assert.strictEqual(rich.repairTex(String.raw`\left( a \right]`), String.raw`\left( a \right]`,
  "\\right] 是合法定界符，不许改");
assert.strictEqual(rich.repairTex(String.raw`\rightarrow \rightleftarrows`),
  String.raw`\rightarrow \rightleftarrows`, "带 right 的命令名不许改");

// 6. 悬挂 \right 的各种收尾（结束、换行、&、中英文标点）都补成 \right.。
const HANGING = [
  String.raw`\left\{ x \right`,
  String.raw`\left\{ x \right \\ y`,
  String.raw`\left\{ x \right & y`,
  String.raw`\left\{ x \right。`,
  String.raw`\left\{ x \right，`,
  String.raw`\left\{ x \right、`,
  String.raw`\left\{ x \right；`,
  String.raw`\left\{ x \right：`,
  String.raw`\left\{ x \right！`,
  String.raw`\left\{ x \right？`,
  String.raw`\left\{ x \right,`,
  String.raw`\left\{ x \right.`,
];
HANGING.forEach((tex) => {
  const fixed = rich.repairTex(tex);
  const tail = tex.replace(/\\right.*$/, "");
  if (tex === String.raw`\left\{ x \right.`) {
    assert.strictEqual(fixed, tex, "已经合法的 \\right. 不许改");
    return;
  }
  assert(fixed.indexOf(tail + String.raw`\right.`) === 0, "悬挂 \\right 未补： " + tex + " → " + fixed);
  assert(fixed.indexOf(String.raw`\right..`) < 0, "不许补成 \\right.. ：" + fixed);
  assert.strictEqual(fixed.length, tex.length + 1, "只多一个定界符字符：" + fixed);
});
assert.strictEqual(rich.repairTex(String.raw`\left\{ x \right 。`), String.raw`\left\{ x \right. 。`,
  "隔空白的悬挂 \\right 也要补");

// 6b. 集合建构式失配（B-009 Q19 真实片段）：OCR 把内层集合竖线写成 \left|，
// 它跟 \right\} 配对、外层 \left\{ 落单，末尾还挂着一个多余 \right。
// 整体不平衡时把这种 \left| 降回普通 |，摘掉孤立的空 \right.，整条公式才能渲染。
const Q19_MISMATCH = String.raw`B = \left\{x\left|\dfrac{-2}{x^2 - ax - 2a^2} \lt 0\right\} = \left\{x\left|(x - 2a)(x + a) \gt 0\right\}, \text{由于}\left(\complement_{\mathbf{R}}A\right)\cap B = \varnothing , \text{则} B\subseteq A,\right`;
const q19Fixed = rich.repairTex(Q19_MISMATCH);
assert.strictEqual(q19Fixed,
  String.raw`B = \left\{x|\dfrac{-2}{x^2 - ax - 2a^2} \lt 0\right\} = \left\{x|(x - 2a)(x + a) \gt 0\right\}, \text{由于}\left(\complement_{\mathbf{R}}A\right)\cap B = \varnothing , \text{则} B\subseteq A,`,
  "集合竖线 \\left| 失配要降回 |，孤立 \\right 要摘掉：" + q19Fixed);
calls.length = 0;
node = rich.mathNode(Q19_MISMATCH, false);
assert.strictEqual(lastCall().tex, q19Fixed,
  "送进 JzoMath 的必须是修好的 tex");
assert(/^<mjx>/.test(node.innerHTML), "修好的公式不许再回退源码");
assert.strictEqual(rich.repairTex(String.raw`\left\{ x`), String.raw`\left\{ x\right.`,
  "落单的左定界符末尾补空右定界符");
assert.strictEqual(rich.repairTex(String.raw`\left\{x\left|a\right\}`), String.raw`\left\{x|a\right\}`,
  "单段 \left\{…\left|…\right\} 也要平衡");

// 7. 修完仍渲染不了：退回原始源码（带悬挂 \\right），便于一眼看出是数据问题。
const brokenTex = String.raw`\left\{ \begin{aligned}a&=1\end{aligned}\right`;
const alwaysFail = global.JzoMath;
global.JzoMath = { render: () => "" };
try {
  node = rich.mathNode(brokenTex, false);
} finally {
  global.JzoMath = alwaysFail;
}
assert(hasClass(node, "ed-math"));
assert.strictEqual(node.innerHTML, "", "渲染失败不许有产物");
assert.strictEqual(node.textContent, "$" + brokenTex + "$",
  "渲染失败必须回退原始源码（不是修过的 tex）");

// 8. 缓存按修好的 tex 建键：同一条残渣公式第二次不再重复送渲染，且仍渲染成功。
calls.length = 0;
const onceA = rich.mathNode(String.raw`\left\{ x \right`, false);
const onceB = rich.mathNode(String.raw`\left\{ x \right`, false);
assert.strictEqual(calls.length, 1, "同一 tex 第二次必须命中缓存，不再调 render");
assert(/^<mjx>/.test(onceA.innerHTML) && /^<mjx>/.test(onceB.innerHTML), "缓存命中也要有产物");

// 9. 双美元 $$…$$ 一律收敛为行内公式，不拆成块公式 + 碎片行；
//    跨行 / 连续双美元块同样收成行内，且相邻块不再各占一行。
const inlineDisplayHost = makeEl("div");
rich.appendBody(inlineDisplayHost,
  "所以 $$-1 \\lt m \\lt \\dfrac{1}{2}$$ 或 $$-3 \\lt m \\lt 0$$，完。");
const inlineDisplayLines = inlineDisplayHost.childNodes
  .filter((child) => child.nodeType === 1 && child.tagName === "P");
assert.strictEqual(inlineDisplayLines.length, 1, "夹在句子里的 $$ 不许拆成多行");
assert.strictEqual(mathSpans(inlineDisplayLines[0]).filter((x) => hasClass(x, "ed-math")).length, 2,
  "两个行内公式都应渲染为 .ed-math");
assert.strictEqual(mathSpans(inlineDisplayLines[0]).filter((x) => hasClass(x, "ed-math-block")).length, 0,
  "行内的 $$ 不许按块公式渲染");
const blockDisplayHost = makeEl("div");
rich.appendBody(blockDisplayHost, "$$\nx^{2} = 1\n$$\n$$\ny = 2\n$$");
const blockLines = blockDisplayHost.childNodes
  .filter((child) => child.nodeType === 1 && child.tagName === "P");
assert.strictEqual(blockLines.length, 1, "跨行连续的 $$ 块应接成同一行，不再各自独行");
assert.strictEqual(mathSpans(blockDisplayHost).filter((x) => hasClass(x, "ed-math")).length, 2,
  "跨行双美元块应收敛成行内公式");
assert.strictEqual(mathSpans(blockDisplayHost).filter((x) => hasClass(x, "ed-math-block")).length, 0,
  "双美元公式不许再按 .ed-math-block 渲染");

console.log("ok - 悬挂 \\right 渲染前补 \\right.；aligned/array/$$ 不再外露；双美元块收敛为行内；合法定界符与 \\rightarrow 零误伤");
