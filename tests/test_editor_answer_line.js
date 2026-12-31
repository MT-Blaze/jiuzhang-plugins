/**
 * 渲染栏「答案」整行回归（Node 直跑，带最小 DOM 替身，不依赖浏览器）。
 *
 *   node tests/test_editor_answer_line.js
 *
 * 钉住：答案标签与值同一行、中间一个空格、天蓝底只挂在文字行内节点上；
 * 空答案不画空块；解析块与来源角标不被这次改动弄坏。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");

global.window = global;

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

function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.nodeValue;
  let text = String(node.textContent || "");
  (node.childNodes || []).forEach((child) => { text += textOf(child); });
  return text;
}

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function brCount(node) {
  let count = 0;
  (node.childNodes || []).forEach((child) => {
    if (child.tagName === "BR") count += 1;
    count += brCount(child);
  });
  return count;
}

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_rich.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_answer_blocks.js"), "utf8"))(global);

// 走真实富文本渲染器：解析分行、.ed-subitem、公式占位都按线上口径。
const rich = global.JzoEditorRich.create({});
const blocks = global.JzoAnswerBlocks.create({
  el: makeEl,
  appendBody: rich.appendBody,
  appendRich: rich.appendRich,
  splitSubitems: rich.splitInlineSubitems,
});

// 1. 有答案：标签与值同一行，中间一个空格；蓝底只包这段文字。
const host = makeEl("div");
const made = blocks.append(host, { answer: "C", analysis: "" }, {});
assert.strictEqual(host.childNodes.length, 1);
const answer = host.childNodes[0];
assert.strictEqual(made.answer, answer);
assert(hasClass(answer, "ed-q-answer"));
assert(!hasClass(answer, "ed-q-answer-line"), "外层不能再挂通栏高亮");
assert.strictEqual(answer.attrs["data-ed-block"], "answer");
assert.strictEqual(textOf(answer), "答案： C");
assert(!textOf(answer).includes("\n"), "答案标签与值不许再分两行");

const line = answer.childNodes.filter((node) => hasClass(node, "ed-q-answer-line"))[0];
assert(line, "答案高亮必须收在独立行内节点上");
assert.strictEqual(line.parentNode, answer);
assert.strictEqual(textOf(line), "答案： C");
assert(line.childNodes.some((node) => node.nodeType === 3 && node.nodeValue === " "),
  "标签与值之间必须有一个空格");

const label = line.childNodes.filter((node) => hasClass(node, "ed-q-label"))[0];
const value = line.childNodes.filter((node) => hasClass(node, "ed-q-answer-value"))[0];
assert(label, "答案标签必须还在");
assert(value, "答案值必须挂在独立行内节点里");
assert.strictEqual(textOf(label), "答案：");
assert.strictEqual(textOf(value), "C");

// 2. 来源角标放在蓝底外面，不把高亮拉长到行尾。
const taggedHost = makeEl("div");
blocks.append(taggedHost, { answer: "C", analysis: "" },
  { "org.jiuzhang.editor": { answer_from: "ai_solved" } });
const tagged = taggedHost.childNodes[0];
const taggedLine = tagged.childNodes.filter((node) => hasClass(node, "ed-q-answer-line"))[0];
assert.strictEqual(textOf(tagged), "答案： C AI 推算");
assert.strictEqual(textOf(taggedLine), "答案： C", "角标不许包进天蓝底");
const tag = tagged.childNodes.filter((node) => hasClass(node, "ed-q-tag"))[0];
assert(tag, "来源角标不能丢");
assert.strictEqual(tag.parentNode, tagged);
assert.strictEqual(tag.attrs["data-from"], "ai_solved");

// 3. 空答案不画空壳；只有解析时只画解析块。
const emptyHost = makeEl("div");
const empty = blocks.append(emptyHost, { answer: "   ", analysis: "" }, {});
assert.strictEqual(empty.answer, null);
assert.strictEqual(empty.analysis, null);
assert.strictEqual(emptyHost.childNodes.length, 0);

const analysisHost = makeEl("div");
blocks.append(analysisHost, { answer: "", analysis: "推导过程" }, {});
assert.strictEqual(analysisHost.childNodes.length, 1);
const analysis = analysisHost.childNodes[0];
assert(hasClass(analysis, "ed-q-analysis"));
assert(!hasClass(analysis, "ed-q-answer-line"));
assert.strictEqual(analysis.childNodes.length, 2, "解析标签与正文必须是两个块");
const analysisLabel = analysis.childNodes[0];
const analysisBody = analysis.childNodes[1];
assert(hasClass(analysisLabel, "ed-q-label"));
assert(hasClass(analysisLabel, "ed-q-analysis-label"));
assert.strictEqual(textOf(analysisLabel), "解析");
assert(hasClass(analysisBody, "ed-line"));

// 空解析同样整块不画；只有答案时只画答案块。
const answerOnlyHost = makeEl("div");
const answerOnly = blocks.append(answerOnlyHost, { answer: "B", analysis: "" }, {});
assert(answerOnly.answer);
assert.strictEqual(answerOnly.analysis, null);

// 4. 答案里内联的小问标记各自另起一行（只动显示，不改源码）。
function answerOf(text) {
  const hostEl = makeEl("div");
  blocks.append(hostEl, { answer: text, analysis: "" }, {});
  const blockEl = hostEl.childNodes[0];
  const lineEl = blockEl.childNodes.filter((node) => hasClass(node, "ed-q-answer-line"))[0];
  const valueEl = lineEl.childNodes.filter((node) => hasClass(node, "ed-q-answer-value"))[0];
  return { block: blockEl, line: lineEl, value: valueEl };
}

let multi = answerOf("（1）f(x)=x；（2）g(x)=x+1。");
assert.strictEqual(brCount(multi.value), 1, "答案里两个全角小问必须换行");
assert.strictEqual(textOf(multi.line), "答案： （1）f(x)=x；（2）g(x)=x+1。",
  "标签仍在最前，高亮里文字一个不少");
const answerSegments = multi.value.childNodes
  .filter((node) => node.nodeType === 3).map((node) => node.nodeValue);
assert.strictEqual(answerSegments.length, 2);
assert(answerSegments[1].indexOf("（2）") === 0, "第二个小问从新一行开头");

// 现有 B-002 第 17 题原样：两个小问之间只有一个空格。
multi = answerOf("（1）f(x)={75x²-30x+225,0≤x≤2; 750x/(1+x)-30x,2<x≤6} "
  + "（2）当2024年产量为4千辆时，该企业利润最大，最大利润是480万元。");
assert.strictEqual(brCount(multi.value), 1, "答案字段空格分隔的小问也要换行");

// 半角变体。
multi = answerOf("(1) 甲; (2) 乙");
assert.strictEqual(brCount(multi.value), 1, "半角小问标记同样换行");

// 全角空格分隔（答案字段偶见）：同样换行。
multi = answerOf("（1）甲　（2）乙");
assert.strictEqual(brCount(multi.value), 1, "全角空格分隔的小问也要换行");

// 原文本已经换行的：只保留一个换行，不重复加空行。
multi = answerOf("（1）甲\n（2）乙");
assert.strictEqual(brCount(multi.value), 1, "已换行的小问不重复加空行");
assert.strictEqual(textOf(multi.value), "（1）甲（2）乙");

// 公式括号不拆：$(1)$、$\left(2\right)$、裸 \left(3\right) 都跳过。
multi = answerOf("$(1)$ 与 $\\left(2\\right)$ 以及 \\left(3\\right) 都不拆");
assert.strictEqual(brCount(multi.value), 0, "公式里的括号数字不许当小问");

// 「（1）式」是引用，不拆；行内非边界的括号也不拆。
multi = answerOf("条件成立。（1）式仍成立");
assert.strictEqual(brCount(multi.value), 0, "「（1）式」是引用，不拆");
multi = answerOf("已知（1）与（2）均为正数");
assert.strictEqual(brCount(multi.value), 0, "非句子边界的括号不拆");

// 函数调用括号（f(0)、f(1)）不是小问，前后都不是句子边界。
multi = answerOf("由 f(0)=0 得 f(1)=1");
assert.strictEqual(brCount(multi.value), 0, "函数调用括号不许当小问");

// 解析：内联小问也各自一行，并沿用 .ed-subitem 悬挂缩进。
function analysisOf(text) {
  const hostEl = makeEl("div");
  blocks.append(hostEl, { answer: "", analysis: text }, {});
  const blockEl = hostEl.childNodes[0];
  return {
    block: blockEl,
    lines: blockEl.childNodes.filter((node) => hasClass(node, "ed-line")),
  };
}

let ana = analysisOf("（1）由题意得 $x=1$；（2）当 $x=2$ 时成立。");
assert.strictEqual(ana.lines.length, 2, "解析里内联小问必须分成两行");
assert(hasClass(ana.lines[0], "ed-subitem") && hasClass(ana.lines[1], "ed-subitem"));
assert.strictEqual(textOf(ana.lines[0]), "（1）由题意得 $x=1$；");
assert.strictEqual(textOf(ana.lines[1]), "（2）当 $x=2$ 时成立。");

ana = analysisOf("（1）甲\n（2）乙");
assert.strictEqual(ana.lines.length, 2, "解析已分行的不重复加空行");

ana = analysisOf("（1）$(1)$ 成立；（2）$\\left(2\\right)$ 也成立");
assert.strictEqual(ana.lines.length, 2, "解析里的公式括号不拆、真正的小问照拆");

ana = analysisOf("由 $f(0)=0$ 得 $f(1)=1$，故 $f(2)=2$");
assert.strictEqual(ana.lines.length, 1, "解析里的函数调用括号不许当小问");

// 「答案：」后的小问也另起一行。
ana = analysisOf("故答案为：（1）2；（2）3");
assert.strictEqual(ana.lines.length, 3, "答案：后的小问必须另起一行");
assert.strictEqual(textOf(ana.lines[0]), "故答案为：");
assert.strictEqual(textOf(ana.lines[1]), "（1）2；");

// 5. CSS：蓝底贴文字（inline-block + fit-content），解析标签青黛、独占一行。
const css = fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/layout_canvas.css"), "utf8");
const lineRule = /\.ed-q-answer-line\s*\{([^}]*)\}/.exec(css);
assert(lineRule, "缺少 .ed-q-answer-line 样式");
assert(/display\s*:\s*inline-block/.test(lineRule[1]), "答案高亮必须是 inline-block");
assert(/width\s*:\s*fit-content/.test(lineRule[1]), "答案高亮宽度必须贴内容");
assert(/max-width\s*:\s*100%/.test(lineRule[1]), "长答案必须被容器宽度兜住");
assert(/background\s*:\s*#87CEEB/i.test(lineRule[1]), "答案文字区域必须有天蓝底");
assert(!/(^|;)\s*display\s*:\s*block\s*;/.test(lineRule[1]), "答案高亮不许再回通栏块");
// 外层 .ed-q-answer（与 .ed-q-analysis 合写的那条）只管间距与字色，绝不带底色；
// 底色一旦回到外层，就又变成整栏通栏。
const outerRule = /\.ed-q-answer,\s*\n?\.ed-q-analysis\s*\{([^}]*)\}/.exec(css);
assert(outerRule, "缺少答案/解析外层块样式");
assert(!/background/.test(outerRule[1]), "外层答案块不许有底色（会变通栏）");
const labelRule = /\.ed-q-answer-line\s+\.ed-q-label\s*\{([^}]*)\}/.exec(css);
assert(labelRule, "缺少蓝底上的标签字色覆盖");
assert(/color\s*:\s*var\(--ink\)/.test(labelRule[1]), "蓝底上的标签字色必须可读");

const analysisLabelRule = /\.ed-q-analysis-label\s*\{([^}]*)\}/.exec(css);
assert(analysisLabelRule, "缺少解析标签样式");
assert(/display\s*:\s*block/.test(analysisLabelRule[1]), "解析标签必须独占一行");
assert(/color\s*:\s*var\(--ink-dai\)/.test(analysisLabelRule[1]), "解析标签必须用青黛色");
const commonLabelRule = /\.ed-q-label\s*\{([^}]*)\}/.exec(css);
assert(commonLabelRule, "缺少答案/解析共用标签字形");
assert(/font-size\s*:\s*12px/.test(commonLabelRule[1]));
assert(/font-weight\s*:\s*700/.test(commonLabelRule[1]));
const layoutCss = fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/layout.css"), "utf8");
assert(/--ink-dai\s*:\s*#45465E/i.test(layoutCss), "青黛色必须收在 CSS 变量里");

// 6. 三栏渲染真的把富文本行内渲染器与小问切段器交给了答案块。
const columns = fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_columns.js"), "utf8");
assert(/JzoAnswerBlocks\.create\(\{[\s\S]*?appendRich:\s*appendRich/.test(columns),
  "ui_columns 必须把 appendRich 交给答案块");
assert(/splitSubitems:\s*coreRich\s*&&\s*coreRich\.splitInlineSubitems/.test(columns),
  "ui_columns 必须把 core_rich 的小问切段器交给答案块");

// 6. Q21 原样（.tmp-q21.json 的 answer 字段）：第一个小问自带公式，空行，
//    再是「（2）证明见解析 （3）2或3」——三个小问压成三行，共两个换行。
multi = answerOf("（1）存在， $\\left[\\frac{1}{2},2\\right],\\left[\\frac{1}{3},3\\right]$"
  + "\n\n（2）证明见解析 （3）2或3");
assert.strictEqual(brCount(multi.value), 2, "Q21 答案的三个小问必须各占一行");
assert(textOf(multi.value).indexOf("（1）") >= 0, "第一个小问不许丢");
assert(textOf(multi.value).indexOf("（3）2或3") >= 0, "第三个小问必须完整保留");

// 7. 回归（2026-12-29 现场卡死）：行尾就是小问标记（或标记后只剩空白）时不得死循环。
//    B-425 第 15 题答案行尾是 "；(3)"，第 18 题答案原样 "(1) ；(2)证明见详解；(3)"；
//    旧实现里 after 越过串尾后 charAt 返回空串，而 " \t\u3000".indexOf("") === 0，
//    while 永不退出，点开批次主线程直接占满。
multi = answerOf("(1) ；(2)证明见详解；(3)");
assert.strictEqual(brCount(multi.value), 2, "行尾小问标记 (3) 必须照常切行");
assert(textOf(multi.value).endsWith("(3)"), "行尾小问标记必须原样保留");
multi = answerOf("(1)甲；(2)  ");
assert.strictEqual(brCount(multi.value), 1, "(2) 后只剩空白也必须正常结束并切行");
assert(textOf(multi.value).endsWith("(2)"), "尾部空白裁掉后 (2) 不许丢");
multi = answerOf("(1)甲；");
assert.strictEqual(brCount(multi.value), 0, "只有开头小问、行尾是普通标点时不拆");
ana = analysisOf("由配方法得（1）甲；（2）");
assert.strictEqual(ana.lines.length, 2, "解析行尾小问标记 （2） 必须照常切行");
assert.strictEqual(textOf(ana.lines[1]).charAt(0), "（", "行尾小问从新行开头");

console.log("ok - 答案只高亮文字区；小问各自一行（公式/引用/行尾标记不拆）；解析标签青黛；空块不画");
