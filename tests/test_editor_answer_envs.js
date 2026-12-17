/**
 * 答案 / 解析分环境回归（Node 直跑）。
 *
 *   node tests/test_editor_answer_envs.js
 *
 * 新格式：
 *   \begin{answer}...\end{answer}
 *   \begin{analysis}...\end{analysis}
 * 旧格式 \begin{solution}\n答案：…\n解析…\n\end{solution} 继续兼容读入。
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
load("src/org.jiuzhang.editor/dist/core_ai_fields.js");

const exam = global.JzoEditorExamSource.create({});
const fields = global.JzoEditorAiFields.create({
  coreState: { DEV_NS: "dev", FIELD_MAX: 8000 },
});

const question = {
  type: "single_choice",
  stem: "下列关于函数 $f(x)$ 的说法正确的是\\paren",
  options: [
    { key: "A", content: "$x=1$" },
    { key: "B", content: "$x=2$" },
  ],
  answer: { kind: "choice", choice_keys: ["A"], final: "A" },
  solution: "由 $f(1)=1$ 可知选 A。",
};

const source = exam.buildExamSource(question);
assert.ok(source.includes("\\begin{answer}\n$A$\n\\end{answer}"),
  "选择题答案字母必须用公式符号包裹");
assert.ok(source.includes("\\begin{analysis}\n由 $f(1)=1$ 可知选 A。\n\\end{analysis}"),
  "解析必须独立 analysis 环境");
assert.ok(!source.includes("\\begin{solution}"), "新源码不再使用 solution 混装环境");

const parsed = exam.parseExamSource(source);
assert.strictEqual(parsed.answer, "$A$");
assert.strictEqual(parsed.analysis, "由 $f(1)=1$ 可知选 A。");
assert.deepStrictEqual(parsed.errors, []);
assert.strictEqual(parsed.type, "single_choice");

// 旧格式继续兼容。
const legacy = String.raw`\begin{question}
题干\paren
\begin{choices}
  \item 1
  \item 2
\end{choices}
\end{question}

\begin{solution}
答案：B
旧解析正文
\end{solution}
`;
const legacyParsed = exam.parseExamSource(legacy);
assert.strictEqual(legacyParsed.answer, "B");
assert.strictEqual(legacyParsed.analysis, "旧解析正文");

// 分环境定位与逐段改写。
const ranges = fields.fieldRanges(source);
assert.ok(ranges.answer && ranges.solution, "answer/analysis 环境都要能定位");
const answerSrc = source.slice(ranges.answer.start, ranges.answer.end).trim();
assert.strictEqual(answerSrc, "$A$");
const analysisSrc = source.slice(ranges.solution.start, ranges.solution.end).trim();
assert.strictEqual(analysisSrc, "由 $f(1)=1$ 可知选 A。");

const changedAnswer = fields.replaceField(source, "answer", "B");
assert.strictEqual(changedAnswer.ok, true);
assert.strictEqual(exam.parseExamSource(changedAnswer.text).answer, "B");
assert.strictEqual(exam.parseExamSource(changedAnswer.text).analysis, "由 $f(1)=1$ 可知选 A。");
const changedAnalysis = fields.replaceField(changedAnswer.text, "solution", "新解析");
assert.strictEqual(changedAnalysis.ok, true);
assert.strictEqual(exam.parseExamSource(changedAnalysis.text).answer, "B");
assert.strictEqual(exam.parseExamSource(changedAnalysis.text).analysis, "新解析");

// AI 解析回填：旧 solution 壳整体替换成新的 answer + analysis 环境。
const merged = exam.mergeSolutionSource(legacy, source);
assert.ok(!merged.includes("\\begin{solution}"));
assert.ok(merged.includes("\\begin{answer}"));
assert.ok(merged.includes("\\begin{analysis}"));
assert.strictEqual(exam.parseExamSource(merged).answer, "$A$");
assert.strictEqual(exam.parseExamSource(merged).analysis, "由 $f(1)=1$ 可知选 A。");

// 缺环境时补出对应的新环境。
const stemOnly = String.raw`\begin{question}
题干\paren
\begin{choices}
  \item 1
  \item 2
\end{choices}
\end{question}`;
const added = fields.replaceField(stemOnly, "answer", "C");
assert.strictEqual(added.ok, true);
assert.ok(added.text.includes("\\begin{answer}\nC\n\\end{answer}"));
assert.ok(added.text.includes("\\begin{analysis}"));

// 选择题手绘空括号归一：源码统一落成 \paren，不再原样露出 (\quad)。
assert.strictEqual(
  exam.ensureChoiceBracket("则 $(C_{U} A) \\cap B = (\\quad)$", false),
  "则 $(C_{U} A) \\cap B = \\paren$",
  "手绘空括号必须归一成 \\paren");
assert.strictEqual(
  exam.ensureChoiceBracket("则 $(C_{U} A) \\cap B = (\\quad)$\\paren", false),
  "则 $(C_{U} A) \\cap B = \\paren$",
  "重复写出的作答位最多只留一个 \\paren");

console.log("ok - 答案/解析分环境：answer+analysis 读写、逐段编辑、旧 solution 兼容；手绘作答位归一 \\paren");
