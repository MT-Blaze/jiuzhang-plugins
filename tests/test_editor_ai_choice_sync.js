/**
 * 编辑端 AI 识题：题型/选项同步与保存回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_ai_choice_sync.js
 *
 * 复现 B-001 第 3 题：占位题默认 solution，AI 识题返回 single_choice 与四幅
 * 纯图选项，但旧 meta 的 solution 覆盖了识别出的题型，options 也没同步下来。
 * 钉住：
 *   1. applyResult/ocr 把识别结果的 type 与 options 同步到当前题；
 *   2. 旧 meta.type=solution 不再覆盖源码已识别出的 single_choice；
 *   3. 保存合并后落 single_choice、4 个选项，选项 image_ids 对应保留。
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
load("src/org.jiuzhang.editor/dist/core_doc_merge.js");
load("src/org.jiuzhang.editor/dist/core_save.js");
load("src/org.jiuzhang.editor/dist/ui_ai_copilot.js");

const exam = global.JzoEditorExamSource.create({});
const coreState = {
  DIFFICULTY_VALUES: ["L2"],
  DRAFT_META_KEY: "d",
  OPTION_KEYS: ["A", "B", "C", "D"],
  STEM_MAX: 8000,
  POINT_LIMIT: 4,
  TYPE_VALUES: ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"],
  panel: {},
  state: {},
};
const coreSave = global.JzoEditorSave.create({
  coreState,
  defaultEntry: () => ({}),
  defaultsOf: () => ({}),
  dock: {},
  hostCall() {},
  keepExtensions: (value) => value,
  markDirty() {},
  panelSay() {},
  parseExamSource: exam.parseExamSource,
  pushReceipt() {},
  queueWorklistSave() {},
  dom: {},
});

const OLD_SOURCE = String.raw`\begin{problem}
占位题干
\end{problem}`;

const OCR_SOURCE = String.raw`\begin{question}
设 $abc>0$，二次函数 $f(x)=ax^{2}+bx+c$ 的图象可能是\paren
\begin{choices}
\item 
\item 
\item 
\item 
\end{choices}
\end{question}

\begin{solution}
答案：D
\end{solution}
`;

const item = {
  source: OLD_SOURCE,
  question: {
    type: "solution",
    stem: "占位题干",
    options: [{ key: "A", content: "旧选项" }],
    images: [],
    extensions: {},
  },
  parsed: null,
  dirty: false,
  aiSource: null,
  batchId: "B-001",
};
const state = { items: [item], active: 0 };

const recognized = {
  type: "single_choice",
  stem: "设 $abc>0$，二次函数 $f(x)=ax^{2}+bx+c$ 的图象可能是\\paren",
  options: [
    { key: "A", content: "", image_ids: ["img_fig_1_a"] },
    { key: "B", content: "", image_ids: ["img_fig_2_b"] },
    { key: "C", content: "", image_ids: ["img_fig_3_c"] },
    { key: "D", content: "", image_ids: ["img_fig_4_d"] },
  ],
  images: [
    { id: "img_fig_1_a", role: "option", option_key: "A", uri: "" },
    { id: "img_fig_2_b", role: "option", option_key: "B", uri: "" },
    { id: "img_fig_3_c", role: "option", option_key: "C", uri: "" },
    { id: "img_fig_4_d", role: "option", option_key: "D", uri: "" },
  ],
};

const copilot = global.JzoEditorAiCopilot.create({
  coreState: { state },
  dom: {},
  el: () => ({}),
  markDirty() {},
  refreshRow() {},
  writeBackSourceText() {},
  mergeStemSource: exam.mergeStemSource,
  mergeSolutionSource: exam.mergeSolutionSource,
});

const ok = copilot.applyResult(0, {
  source: OCR_SOURCE,
  question: recognized,
}, "ocr");
assert.strictEqual(ok, true);
assert.strictEqual(item.question.type, "single_choice",
  "识别出的题型必须同步到当前题");
assert.strictEqual(item.question.options.length, 4,
  "识别出的四个选项必须同步到当前题");
assert.deepStrictEqual(item.question.options.map((option) => option.key),
  ["A", "B", "C", "D"]);
assert.deepStrictEqual(item.question.options.map((option) => option.image_ids[0]),
  ["img_fig_1_a", "img_fig_2_b", "img_fig_3_c", "img_fig_4_d"]);
assert.ok(item.question.options.every((option) => option.content === ""),
  "纯图选项的新内容不能被旧选项盖住");

const parsed = exam.parseExamSource(item.source);
assert.strictEqual(parsed.type, "single_choice");
assert.deepStrictEqual(parsed.choices, ["", "", "", ""]);

// 旧 meta 仍是占位题的 solution：不能把源码识别出的 single_choice 盖回去。
const rebuilt = coreSave.questionFromParsed(item, parsed, { type: "solution" });
assert.strictEqual(rebuilt.type, "single_choice");
assert.strictEqual(rebuilt.options.length, 4);
assert.deepStrictEqual(rebuilt.options.map((option) => option.image_ids[0]),
  ["img_fig_1_a", "img_fig_2_b", "img_fig_3_c", "img_fig_4_d"]);

const merged = global.JzoEditorDocMerge.mergeDoc({
  type: "solution",
  stem: "占位题干",
  options: [{ key: "A", content: "旧选项" }],
  extensions: {},
}, rebuilt);
assert.strictEqual(merged.type, "single_choice");
assert.strictEqual(merged.options.length, 4);
assert.deepStrictEqual(merged.options.map((option) => option.image_ids[0]),
  ["img_fig_1_a", "img_fig_2_b", "img_fig_3_c", "img_fig_4_d"]);

console.log("ok - AI 识题同步题型与四选项；旧 meta solution 不再覆盖 single_choice，保存合并保留选项图");
