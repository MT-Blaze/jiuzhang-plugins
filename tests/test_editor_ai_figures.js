/**
 * 编辑端「AI 识题 → 静默存池」的配图接线回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_ai_figures.js
 *
 * 钉住四件事：
 *   1. result.figure_assets 必须随 pending.save_draft 一起交给后端；
 *   2. 选项 image_ids 必须从识别结果继承到当前题，源码重建不能抹掉；
 *   3. 存池回执的 saved_assets 要把正文里的 asset:// 换成真实 pending 地址；
 *   4. 换源后解析缓存必须失效：渲染栏拿到的是真实图片，不是 asset:// 占位。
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
  parseExamSource: () => ({}),
  pushReceipt() {},
  queueWorklistSave() {},
  dom: {},
});

const OLD_SOURCE = String.raw`\begin{question}
旧题
\end{question}`;
// Q2 实际形态：落池后题干图的真实地址就是 /static/pending/pimg_*.png。
const SAVED_F1_URI = "/static/pending/pimg_f123b8769227ad0d.png";
const NEW_SOURCE = String.raw`\begin{question}
见图![](asset://img_fig_1_f1)
\begin{choices}
\item 1
\item 
\end{choices}
\end{question}

\begin{solution}
答案：B
\end{solution}`;

const item = {
  source: OLD_SOURCE,
  question: {
    stem: "旧题",
    options: [
      { key: "A", content: "1" },
      { key: "B", content: "", image_ids: ["img_base_b"] },
    ],
    images: [{ id: "img_base", role: "stem", uri: "/static/pending/base.png" }],
  },
  parsed: null,
  dirty: false,
  aiSource: null,
  batchId: "B-1",
};
const state = { items: [item], active: 0 };

const recognized = {
  type: "single_choice",
  stem: "见图![](asset://img_fig_1_f1)",
  options: [
    { key: "A", content: "1" },
    { key: "B", content: "", image_ids: ["img_fig_2_f2"] },
  ],
  solution: "",
  images: [
    { id: "img_fig_1_f1", role: "stem", uri: "" },
    { id: "img_fig_2_f2", role: "option", option_key: "B", uri: "" },
  ],
};
const figureAssets = [
  { id: "img_fig_1_f1", data_url: "data:image/png;base64,AAA" },
  { id: "img_fig_2_f2", data_url: "data:image/png;base64,BBB" },
];
let captured = null;

function hostCall(name, payload) {
  if (name === "ai.recognize") {
    return Promise.resolve({
      ok: true, source: NEW_SOURCE, question: recognized, figure_assets: figureAssets,
    });
  }
  if (name === "pending.save_draft") {
    captured = payload;
    return Promise.resolve({
      saved_ids: ["p1"],
      saved_assets: [{
        assets: [
          { id: "img_fig_1_f1", uri: SAVED_F1_URI },
          { id: "img_fig_2_f2", uri: "/static/pending/f2.png" },
        ],
      }],
    });
  }
  throw new Error("unexpected host call: " + name);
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
  itemImage: () => ({ uri: "/static/pending/a.png" }),
  parsedOf: () => ({
    stem: "旧题", choices: ["1", ""], answer: "B", analysis: "", type: "single_choice",
  }),
  documentFor: () => ({
    doc: {
      stem: "见图![](asset://img_fig_1_f1)",
      options: [
        { key: "A", content: "1" },
        { key: "B", content: "", image_ids: ["img_fig_2_f2"] },
      ],
      images: [
        { id: "img_base", role: "stem", uri: "/static/pending/base.png" },
        { id: "img_fig_1_f1", role: "stem", uri: "" },
        { id: "img_fig_2_f2", role: "option", option_key: "B", uri: "" },
      ],
    },
    problems: [],
  }),
  metaFor: () => ({}),
  markDirty() {},
  // 按 ui_columns.parsedOf 的真实口径模拟：已有 item.parsed 就直接复用缓存，
  // 没有才从当前 item.source 重新解析一个带图片地址的 stem（缓存不失效就一直是旧值）。
  refreshRow(index) {
    const row = state.items[index];
    if (!row || row.parsed) return;
    const hit = /!\[\]\(([^)]+)\)/.exec(String(row.source || ""));
    row.parsed = { stem: hit ? "见图![](" + hit[1] + ")" : "" };
  },
  writeBackSourceText() {},
  mergeStemSource: exam.mergeStemSource,
  mergeSolutionSource: exam.mergeSolutionSource,
});

copilot.runSingle(0, null, false, "ocr");
setTimeout(() => {
  try {
    assert.deepStrictEqual(captured.questions[0].assets.map((asset) => asset.id),
      ["img_fig_1_f1", "img_fig_2_f2"]);
    assert(item.source.includes(SAVED_F1_URI));
    assert(!item.source.includes("asset://"));
    assert.deepStrictEqual(item.question.options[1].image_ids, ["img_fig_2_f2"]);
    assert.strictEqual(
      item.question.images.filter((image) => image.id === "img_fig_2_f2")[0].uri,
      "/static/pending/f2.png");
    assert.deepStrictEqual(item.figureAssets, []);
    const rebuilt = coreSave.questionFromParsed({
      question: {
        extensions: {},
        options: [
          { key: "A", content: "1" },
          { key: "B", content: "", image_ids: ["img_fig_2_f2"] },
        ],
      },
      savedId: "p1",
    }, {
      stem: "题干", choices: ["1", ""], answer: "B", analysis: "",
      type: "single_choice", errors: [],
    }, { type: "single_choice" });
    assert.deepStrictEqual(rebuilt.options[1].image_ids, ["img_fig_2_f2"]);
    // 渲染栏的证据：缓存必须按新源码重算，否则仍是识题时的 asset:// 占位。
    assert(item.parsed, "换源后没重新解析：item.parsed 仍是空的缓存");
    assert(item.parsed.stem.includes(SAVED_F1_URI),
      "渲染缓存没换成真实图片地址：" + item.parsed.stem);
    assert(!item.parsed.stem.includes("asset://"),
      "渲染缓存仍是占位：" + item.parsed.stem);
    console.log("ok - 编辑端 AI 识题配图随存池落盘，asset:// 回写为真实地址，"
      + "解析缓存失效后渲染出真图，源码重建保留选项图");
  } catch (error) {
    console.error(error);
    process.exit(1);
  }
}, 100);
