/**
 * 解析侧答案多行回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_answer_parse.js
 *
 * 钉住三件事：
 *   1. 「答案：（1）… 空行 （2）…」这种多行答案要完整留在 answer，第二小问不漏进解析；
 *   2. 单行答案、无答案、解析正文本身以（1）开头都不能回归；
 *   3. buildExamSource → parseExamSource / sourceToPatch / questionFromParsed 回环不变。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");

global.window = global;
function load(relative) {
  new Function("window", fs.readFileSync(path.join(ROOT, relative), "utf8"))(global);
}

load("src/org.jiuzhang.editor/dist/core_exam_source.js");
load("src/org.jiuzhang.editor/dist/core_save.js");

global.JzoEditorDocMerge = { rememberSaved() {} };
const exam = global.JzoEditorExamSource.create({});
const coreSave = global.JzoEditorSave.create({
  coreState: {
    DIFFICULTY_VALUES: ["L2"],
    DRAFT_META_KEY: "d",
    OPTION_KEYS: ["A", "B", "C", "D"],
    STEM_MAX: 8000,
    POINT_LIMIT: 4,
    TYPE_VALUES: ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"],
    panel: {},
    state: {},
  },
  defaultEntry: () => ({}),
  defaultsOf: () => ({}),
  dock: {},
  hostCall() {},
  keepExtensions: (value) => value || {},
  markDirty() {},
  panelSay() {},
  parseExamSource: exam.parseExamSource,
  pushReceipt() {},
  queueWorklistSave() {},
  dom: {},
});

function sourceOf(solutionBody, env) {
  const name = env || "problem";
  return "\\begin{" + name + "}\n题干\n\\end{" + name + "}\n\n"
    + "\\begin{solution}\n" + solutionBody + "\n\\end{solution}\n";
}

function parsedOf(solutionBody, env) {
  return exam.parseExamSource(sourceOf(solutionBody, env));
}

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
  console.log("ok " + passed + " - " + name);
}

// ---------------------------------------------------------------- 多行答案

check("多行答案：小问换行完整留在答案，第二小问不进解析", function () {
  const parsed = parsedOf(String.raw`答案：（1） $A=[-6,3]$ ， $B=(2a,a+1)$ ;

(2) $[-3,1)$
（1）由根式、对数的性质求函数定义域，确定集合；

(2) 根据包含关系列不等式求参数范围.`);
  assert.strictEqual(parsed.answer,
    '（1） $A=[-6,3]$ ， $B=(2a,a+1)$ ;\n\n(2) $[-3,1)$');
  assert.strictEqual(parsed.analysis,
    "（1）由根式、对数的性质求函数定义域，确定集合；\n\n(2) 根据包含关系列不等式求参数范围.");
});

check("多行答案：三个小问与行内 (3) 都保留", function () {
  const parsed = parsedOf(String.raw`答案：(1) 1;

(2) 2

(3) 3
（1）根据定义计算。`);
  assert.strictEqual(parsed.answer, "(1) 1;\n\n(2) 2\n\n(3) 3");
  assert.strictEqual(parsed.analysis, "（1）根据定义计算。");
});

check("多行答案：全角小问标记同样识别", function () {
  const parsed = parsedOf(String.raw`答案：（1）存在， $\left[\frac{1}{2},2\right]$

（2）证明见解析 （3）2或3
（1）直接由“理想区间”的定义判断即可.`);
  assert.strictEqual(parsed.answer,
    "（1）存在， $\\left[\\frac{1}{2},2\\right]$\n\n（2）证明见解析 （3）2或3");
  assert.strictEqual(parsed.analysis, "（1）直接由“理想区间”的定义判断即可.");
});

check("多行答案：第二小问是长 LaTeX 公式仍留在答案（B-009 第 17 题回归）", function () {
  const parsed = parsedOf(String.raw`答案：(1) $A \cup B = \{x \mid x \geqslant 2\}$

(2) $\complement_{\mathrm{A}}B = \left\{x\mid 2\leqslant x\leqslant 3\text{或} x\geqslant 5\right\}$
【分析】(1) 根据并集合的运算可得；
(2) 由补集的运算可得.`);
  assert.strictEqual(parsed.answer,
    "(1) $A \\cup B = \\{x \\mid x \\geqslant 2\\}$\n\n"
    + "(2) $\\complement_{\\mathrm{A}}B = \\left\\{x\\mid 2\\leqslant x\\leqslant 3\\text{或} x\\geqslant 5\\right\\}$");
  assert.strictEqual(parsed.analysis,
    "【分析】(1) 根据并集合的运算可得；\n(2) 由补集的运算可得.");
});

// ---------------------------------------------------------------- 不回归

check("单行答案：答案与解析各归各位", function () {
  const parsed = parsedOf("答案：C\n由图象可知，函数图象经过 (0,0) 与 (2,0)。");
  assert.strictEqual(parsed.answer, "C");
  assert.strictEqual(parsed.analysis, "由图象可知，函数图象经过 (0,0) 与 (2,0)。");
});

check("无答案：答案留空，解析不丢", function () {
  const parsed = parsedOf("答案：\n解析正文第一行。");
  assert.strictEqual(parsed.answer, "");
  assert.strictEqual(parsed.analysis, "解析正文第一行。");
});

check("解析正文以（1）开头：单行答案后面空行也不吞进答案", function () {
  const parsed = parsedOf("答案：C\n\n（1）由题意可知，先求导。");
  assert.strictEqual(parsed.answer, "C");
  assert.strictEqual(parsed.analysis, "（1）由题意可知，先求导。");
});

check("解析正文以（1）开头：多行答案之后仍从解析首行开始", function () {
  const parsed = parsedOf("答案：（1）A\n\n（2）B\n（1）由题意，先求导。");
  assert.strictEqual(parsed.answer, "（1）A\n\n（2）B");
  assert.strictEqual(parsed.analysis, "（1）由题意，先求导。");
});

// ---------------------------------------------------------------- 保存回环

check("保存回环：buildExamSource → parseExamSource 不变", function () {
  const answer = "（1） $A=[-6,3]$\n\n（2） $[-3,1)$";
  const solution = "（1）由根式性质求定义域；\n\n（2）根据包含关系列不等式。";
  const doc = {
    type: "solution",
    stem: "已知集合，求参数范围。",
    answer: { kind: "text", content: answer, final: answer },
    solution: solution,
  };
  const source = exam.buildExamSource(doc);
  const parsed = exam.parseExamSource(source);
  assert.strictEqual(parsed.answer, answer);
  assert.strictEqual(parsed.analysis, solution);

  const patch = exam.sourceToPatch(source, doc);
  assert.strictEqual(patch.ok, true);
  assert.strictEqual(patch.patch.answer.content, answer);
  assert.strictEqual(patch.patch.answer.final, answer);
  assert.strictEqual(patch.patch.solution, solution);

  const rebuilt = exam.buildExamSource(Object.assign({}, doc, {
    answer: patch.patch.answer,
    solution: patch.patch.solution,
  }));
  assert.strictEqual(exam.parseExamSource(rebuilt).answer, answer,
    "源码重组两轮后答案不许被截断");
});

check("保存链路：questionFromParsed 保留多行答案与解析", function () {
  const parsed = parsedOf("答案：（1）A\n\n（2）B\n（1）由题意，先求导。");
  const doc = coreSave.questionFromParsed({ question: {} }, parsed, {
    type: "solution",
    difficulty: "L2",
  });
  assert.strictEqual(doc.answer.content, "（1）A\n\n（2）B");
  assert.strictEqual(doc.answer.final, "（1）A\n\n（2）B");
  assert.strictEqual(doc.solution, "（1）由题意，先求导。");
});

check("多解保存回环：buildExamSource → parse → sourceToPatch / questionFromParsed", function () {
  const doc = {
    type: "solution",
    stem: "已知 $x^2-2x+1=0$。",
    answer: { kind: "text", content: "$x=1$", final: "$x=1$" },
    solution: "配方法得 $(x-1)^2=0$。",
    solutions: [
      { title: "解法一", content: "配方法得 $(x-1)^2=0$。", is_primary: true },
      { title: "解法二", content: "因式分解得 $(x-1)^2=0$。", is_primary: false },
    ],
  };
  const source = exam.buildExamSource(doc);
  const parsed = exam.parseExamSource(source);
  assert.strictEqual(parsed.solutions.length, 2);
  assert.deepStrictEqual(parsed.solutions.map((item) => item.title), ["解法一", "解法二"]);

  const patch = exam.sourceToPatch(source, doc);
  assert.strictEqual(patch.ok, true);
  assert.strictEqual(patch.patch.solution, doc.solutions[0].content);
  assert.strictEqual(patch.patch.solutions.length, 2);
  assert.deepStrictEqual(patch.patch.solutions.map((item) => item.title), ["解法一", "解法二"]);

  const built = coreSave.questionFromParsed({ question: {} }, parsed, {
    type: "solution", difficulty: "L2",
  });
  assert.strictEqual(built.solution, doc.solutions[0].content);
  assert.strictEqual(built.solutions.length, 2);
  assert.deepStrictEqual(built.solutions.map((item) => item.title), ["解法一", "解法二"]);
  assert.strictEqual(built.solutions[0].is_primary, true);
  assert.strictEqual(built.solutions[1].is_primary, false);

  // 单解不写 solutions 键：旧输出逐字不变。
  const singleParsed = exam.parseExamSource(exam.buildExamSource({
    type: "solution", stem: "题干", solution: "单解",
  }));
  const singleBuilt = coreSave.questionFromParsed({ question: {} }, singleParsed, {
    type: "solution", difficulty: "L2",
  });
  assert.strictEqual(singleBuilt.solution, "单解");
  assert.strictEqual(Object.prototype.hasOwnProperty.call(singleBuilt, "solutions"), false);
  const singlePatch = exam.sourceToPatch(
    exam.buildExamSource({ type: "solution", stem: "题干", solution: "单解" }), {});
  assert.strictEqual(Object.prototype.hasOwnProperty.call(singlePatch.patch, "solutions"), false);
});

console.log("\n" + passed + " 个用例全部通过");
