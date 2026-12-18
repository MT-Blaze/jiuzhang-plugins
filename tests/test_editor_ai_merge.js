/**
 * 录题工作台「AI 识题 / AI 解析」按块写回的回归用例（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_ai_merge.js
 *
 * 复现 B-001 第 4 题：识题后答案与解析被空 solution 壳覆盖。
 * 口径：识题只动题干+选项，解析只动答案+解析，另一边逐字保留。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");

global.window = global;
function load(relative) {
  const file = path.join(ROOT, relative);
  new Function("window", fs.readFileSync(file, "utf8"))(global);
}

load("src/org.jiuzhang.editor/dist/core_exam_source.js");
load("src/org.jiuzhang.editor/dist/ui_ai_copilot.js");

const exam = global.JzoEditorExamSource.create({});

function makeItem(source, question) {
  return {
    source: source,
    question: question || {},
    parsed: null,
    dirty: false,
    aiSource: null,
  };
}

function apply(item, result, task) {
  const copilot = global.JzoEditorAiCopilot.create({
    coreState: { state: { items: [item] } },
    markDirty: function () {},
    refreshRow: function () {},
    writeBackSourceText: function () {},
    mergeStemSource: exam.mergeStemSource,
    mergeSolutionSource: exam.mergeSolutionSource,
  });
  return copilot.applyResult(0, result, task);
}

const QUESTION = String.raw`\begin{question}
函数 $f(x)=x^2-2x$ 在 $[-3,3]$ 上的大致图象为\paren
\begin{choices}
  \item 图 A
  \item 图 B
  \item 图 C
  \item 图 D
\end{choices}
\end{question}`;

const SOLUTION = String.raw`\begin{solution}
答案：C
由图象可知，函数图象经过 $(0,0)$ 与 $(2,0)$；
配图：\includegraphics[width=2cm]{/static/pending/pic-4.png}
\end{solution}`;

const OLD_SOURCE = QUESTION + "\n\n" + SOLUTION + "\n";

const OCR_SOURCE = String.raw`\begin{question}
函数 $f(x)=x^2-2x$ 在 $[-3,3]$ 上的大致图象为\paren
\begin{choices}
  \item 图 A
  \item 图 B
  \item 图 C
  \item 图 D
\end{choices}
\end{question}

\begin{solution}
答案：
\end{solution}
`;

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
  console.log("ok " + passed + " - " + name);
}

// ---------------------------------------------------------------- 复现原问题

check("AI 识题：答案解析逐字保留，题干/选项更新", function () {
  const item = makeItem(OLD_SOURCE, {
    extensions: { "org.jiuzhang.editor": { answer_from: "solution" } },
  });
  const ok = apply(item, {
    source: OCR_SOURCE,
    // 就算模型在图上读到答案、标了 original，识题也不许改旧答案的来源说法。
    question: { extensions: { "org.jiuzhang.editor": { answer_from: "original" } } },
  }, "ocr");
  assert.strictEqual(ok, true);
  assert.ok(item.source.indexOf(SOLUTION) >= 0, "旧 solution 必须逐字保留");
  assert.strictEqual(item.source.indexOf("\\begin{solution}"), item.source.lastIndexOf("\\begin{solution}"),
    "不许出现第二个 solution 壳");
  const parsed = exam.parseExamSource(item.source);
  assert.strictEqual(parsed.answer, "C");
  assert.ok(parsed.analysis.indexOf("includegraphics") >= 0, "解析里的图片引用必须保留");
  assert.ok(parsed.stem.indexOf("大致图象") >= 0);
  assert.strictEqual(item.question.extensions["org.jiuzhang.editor"].answer_from, "solution",
    "识题不碰答案来源标记");
  assert.strictEqual(item.aiSource, item.source);
});

check("AI 识题：题干/选项之外的自定义内容逐字保留", function () {
  const prefix = "% 老师备注：第 4 题先别入库\n";
  const suffix = "\n% 批次尾巴：保留\n";
  const item = makeItem(prefix + OLD_SOURCE + suffix, {});
  assert.strictEqual(apply(item, { source: OCR_SOURCE }, "ocr"), true);
  assert.ok(item.source.startsWith(prefix), "题干前的自定义内容被覆盖");
  assert.ok(item.source.endsWith(suffix), "解析后的自定义内容被覆盖");
  assert.ok(item.source.indexOf(SOLUTION) >= 0);
});

check("AI 识题：原题没有解析时不许造空 solution 壳", function () {
  const old = QUESTION + "\n\n% 保留在末尾\n";
  const item = makeItem(old, {});
  assert.strictEqual(apply(item, { source: OCR_SOURCE }, "ocr"), true);
  assert.strictEqual(item.source.indexOf("\\begin{solution}"), -1, "不许新增空 solution");
  assert.ok(item.source.endsWith("% 保留在末尾\n"));
});

check("AI 识题：problem 题换成选择题时旧解析仍在", function () {
  const old = String.raw`\begin{problem}
已知函数 $g(x)=x+1$，求 $g(2)$。
\end{problem}

\begin{solution}
答案：3
直接代入。
\end{solution}
`;
  const item = makeItem(old, {});
  assert.strictEqual(apply(item, { source: OCR_SOURCE }, "ocr"), true);
  assert.ok(item.source.indexOf("直接代入。") >= 0, "旧解析被覆盖");
  assert.ok(item.source.indexOf("\\begin{question}") >= 0);
  assert.strictEqual(exam.parseExamSource(item.source).type, "single_choice");
});

check("AI 识题：坏数据里 solution 嵌在 question 内也不丢", function () {
  const old = String.raw`\begin{question}
旧题干
\begin{solution}
答案：B
嵌套解析
\end{solution}
\end{question}
`;
  const item = makeItem(old, {});
  assert.strictEqual(apply(item, { source: OCR_SOURCE }, "ocr"), true);
  assert.ok(item.source.indexOf("嵌套解析") >= 0, "嵌套的旧解析被覆盖");
  assert.strictEqual(exam.parseExamSource(item.source).answer, "B");
});

// ---------------------------------------------------------------- AI 解析对称口径

check("AI 解析：题干与选项逐字保留，只换答案/解析", function () {
  const oldPrefix = QUESTION + "\n";
  const solveSource = String.raw`\begin{question}
函数 $f(x)=x^2-2x$ 在 $[-3,3]$ 上的大致图象为\paren
\begin{choices}
  \item 图 A
  \item 图 B
  \item 图 C
  \item 图 D
\end{choices}
\end{question}

\begin{solution}
答案：D
因为 $f(0)=0$，排除 A、B，故选 D。
\end{solution}
`;
  const item = makeItem(OLD_SOURCE, {});
  assert.strictEqual(apply(item, {
    source: solveSource,
    question: { extensions: { "org.jiuzhang.editor": { answer_from: "ai_solved" } } },
  }, "solve"), true);
  assert.strictEqual(item.source.slice(0, oldPrefix.length), oldPrefix,
    "题干与选项必须逐字保留（不同环境之间不留空行）");
  assert.ok(item.source.indexOf("pic-4.png") < 0, "旧解析应被解析结果替换");
  const parsed = exam.parseExamSource(item.source);
  assert.strictEqual(parsed.answer, "D");
  assert.ok(parsed.analysis.indexOf("排除 A、B") >= 0);
  assert.strictEqual(item.question.extensions["org.jiuzhang.editor"].answer_from, "ai_solved",
    "解析出的答案要挂 ai_solved");
});

check("AI 解析：原题没有 solution 时补一段，题干不动", function () {
  const old = QUESTION + "\n\n% 末尾备注\n";
  const solveSource = String.raw`\begin{problem}
会被忽略的新题干
\end{problem}

\begin{solution}
答案：C
补充的解析。
\end{solution}
`;
  const item = makeItem(old, {});
  assert.strictEqual(apply(item, { source: solveSource, question: {} }, "solve"), true);
  assert.ok(item.source.startsWith(QUESTION), "题干必须原样保留");
  assert.ok(item.source.indexOf("会被忽略的新题干") < 0, "解析不许带进新题干");
  assert.ok(item.source.indexOf("% 末尾备注") >= 0, "解析前的自定义内容要保留");
  const parsed = exam.parseExamSource(item.source);
  assert.strictEqual(parsed.answer, "C");
  assert.ok(parsed.analysis.indexOf("补充的解析") >= 0);
});

console.log("\n" + passed + " 个用例全部通过");
