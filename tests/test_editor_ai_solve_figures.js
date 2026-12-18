/**
 * 编辑端「AI 解析 → 静默存池」的解析配图接线回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_ai_solve_figures.js
 *
 * 钉住四件事：
 *   1. AI 解析把题图一起送模型（有图才允许在解析里复用看得见的图）；
 *   2. result.figure_assets 随 pending.save_draft 交给后端；
 *   3. 写回只换答案/解析，题干、选项及其 image_ids 原样保留；
 *   4. 存池回执的 saved_assets 把解析里的 asset:// 换成真实 pending 地址。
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
load("src/org.jiuzhang.editor/dist/ui_ai_copilot.js");

global.JzoEditorDocMerge = { rememberSaved() {} };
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

const OLD_SOURCE = String.raw`\begin{question}
旧题干
\begin{choices}
\item 1
\item 
\end{choices}
\end{question}

\begin{solution}
答案：A
旧解析
\end{solution}`;

const SOLVE_SOURCE = String.raw`\begin{question}
旧题干
\begin{choices}
\item 1
\item 
\end{choices}
\end{question}

\begin{solution}
答案：B
如图![](asset://img_fig_9_s1)，故选 B。
\end{solution}`;

const item = {
  source: OLD_SOURCE,
  question: {
    type: "single_choice",
    stem: "旧题干",
    options: [
      { key: "A", content: "1" },
      { key: "B", content: "", image_ids: ["img_opt"] },
    ],
    images: [
      { id: "img_base", role: "stem", uri: "/static/pending/base.png" },
      { id: "img_opt", role: "option", option_key: "B", uri: "/static/pending/opt.png" },
      { id: "img_fig_old", role: "solution", uri: "/static/pending/old_sol.png" },
    ],
    solution: "旧解析",
    extensions: { "org.jiuzhang.editor": { answer_from: "solution" } },
  },
  parsed: null,
  dirty: false,
  aiSource: null,
  batchId: "B-1",
};
const state = { items: [item], active: 0 };

let recognizePayload = null;
let captured = null;

function hostCall(name, payload) {
  if (name === "ai.recognize") {
    recognizePayload = payload;
    return Promise.resolve({
      ok: true,
      source: SOLVE_SOURCE,
      question: {
        type: "single_choice",
        stem: "旧题干",
        options: [{ key: "A", content: "1" }, { key: "B", content: "" }],
        answer: "B",
        solution: "如图![](asset://img_fig_9_s1)，故选 B。",
        images: [{ id: "img_fig_9_s1", role: "solution", uri: "" }],
        extensions: { "org.jiuzhang.editor": { answer_from: "ai_solved" } },
      },
      figure_assets: [{ id: "img_fig_9_s1", data_url: "data:image/png;base64,CCC" }],
    });
  }
  if (name === "pending.save_draft") {
    captured = payload;
    return Promise.resolve({
      saved_ids: ["p1"],
      saved_assets: [{
        assets: [{ id: "img_fig_9_s1", uri: "/static/pending/s1.png" }],
      }],
    });
  }
  throw new Error("unexpected host call: " + name);
}

function documentFor(current) {
  return {
    doc: coreSave.questionFromParsed(current, exam.parseExamSource(current.source), {
      type: "single_choice", difficulty: "L2",
    }),
    problems: [],
  };
}

const copilot = global.JzoEditorAiCopilot.create({
  coreState: { state },
  dom: {},
  el: () => ({}),
  hostCall,
  dock() {},
  dockWarn() {},
  errorDetail: (error) => String(error),
  toast() {},
  publish() {},
  openModal() {},
  closeModal() {},
  openView() {},
  closeView() {},
  itemImage: () => ({ uri: "/static/pending/base.png" }),
  parsedOf: (current) => exam.parseExamSource(current.source),
  documentFor,
  metaFor: () => ({ type: "single_choice", difficulty: "L2" }),
  markDirty() {},
  refreshRow() {},
  writeBackSourceText() {},
  mergeStemSource: exam.mergeStemSource,
  mergeSolutionSource: exam.mergeSolutionSource,
});

copilot.runSingle(0, null, false, "solve");
setTimeout(() => {
  try {
    assert.deepStrictEqual(recognizePayload.images, ["/static/pending/base.png"]);
    assert.deepStrictEqual(captured.questions[0].assets.map((asset) => asset.id),
      ["img_fig_9_s1"]);
    const expectedHeader = OLD_SOURCE.slice(0, OLD_SOURCE.indexOf("\\begin{solution}"))
      .replace(/\n+$/, "\n");
    assert.strictEqual(
      item.source.slice(0, item.source.indexOf("\\begin{solution}")),
      expectedHeader,
      "题干与选项必须逐字保留（环境之间不留空行）");
    assert(item.source.includes("答案：B"));
    assert(item.source.includes("/static/pending/s1.png"));
    assert(!item.source.includes("asset://"));
    const parsed = exam.parseExamSource(item.source);
    assert.deepStrictEqual(parsed.choices, ["1", ""]);
    assert.deepStrictEqual(item.question.options[1].image_ids, ["img_opt"]);
    const byId = {};
    item.question.images.forEach((image) => { byId[image.id] = image; });
    assert(!byId.img_fig_old, "被换掉的旧解析图必须清掉");
    assert.strictEqual(byId.img_opt.uri, "/static/pending/opt.png");
    assert.strictEqual(byId.img_base.uri, "/static/pending/base.png");
    assert.strictEqual(byId.img_fig_9_s1.uri, "/static/pending/s1.png");
    assert(captured.questions[0].question.solution.includes("/static/pending/s1.png"));
    assert(!captured.questions[0].question.solution.includes("asset://"));
    assert(!captured.questions[0].question.images.some((image) => image.id === "img_fig_old"));
    assert.deepStrictEqual(item.figureAssets, []);
    console.log("ok - AI 解析只换答案/解析：题干选项图不动，解析图随存池落盘");
  } catch (error) {
    console.error(error);
    process.exit(1);
  }
}, 100);
