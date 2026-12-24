/**
 * 编辑端 AI 元数据全链路回归（Node 直跑，不依赖浏览器、不联网）。
 *
 *   node tests/test_editor_ai_meta_writeback.js
 *
 * 钉住：
 *   1. 候选上下文只挑少量知识点、发给模型的候选不带 module_codes；
 *   2. AI 返回的题型/难度/模块/知识点同步进 item.question 与元数据草稿，
 *      静默存池的文档带着 L5 / module_code / knowledge_point_ids；
 *   3. 解析改判题型也同步到当前题；
 *   4. 待人工复核失败码区分「答案」与「题型」，提示文案不再混成一种。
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

load("src/org.jiuzhang.editor/dist/core_rules.js");
load("src/org.jiuzhang.editor/dist/core_exam_source.js");
load("src/org.jiuzhang.editor/dist/core_doc_merge.js");
load("src/org.jiuzhang.editor/dist/core_save.js");
load("src/org.jiuzhang.editor/dist/ui_ai_copilot_meta.js");
load("src/org.jiuzhang.editor/dist/ui_ai_copilot.js");

global.JzoEditorDocMerge.rememberSaved = global.JzoEditorDocMerge.rememberSaved || function () {};
const exam = global.JzoEditorExamSource.create({});
const meta = global.JzoEditorAiMeta;
let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
  console.log("ok " + passed + " - " + name);
}

// ---------------------------------------------------------------- 纯函数

check("候选只挑相关知识点且不把 module_codes 发给模型", function () {
  const rows = [
    { id: "kp_1", code: "kp_1", name: "函数单调性", module_codes: ["function_derivative"] },
    { id: "kp_2", code: "kp_2", name: "等比数列", module_codes: ["sequence"] }
  ];
  for (let i = 0; i < 20; i += 1) rows.push({ id: "kp_x" + i, name: "无关点" + i });
  const picked = meta.selectKnowledge("已知函数单调性判断大小", rows, 12);
  assert.strictEqual(picked[0].id, "kp_1");
  assert.ok(picked.length <= 12);
  const candidates = meta.modelCandidates(
    [{ code: "sequence", name: "数列" }],
    picked
  );
  assert.deepStrictEqual(candidates.modules, [{ code: "sequence", name: "数列" }]);
  assert.ok(candidates.knowledge_points.every((row) => !("module_codes" in row)));
});

check("AI 知识点候选只发末级点，不发一级章节/二级标签", function () {
  const rows = [
    { id: "math.M01", code: "math.M01", name: "集合与常用逻辑用语" },
    { id: "math.M01.S01", code: "math.M01.S01", name: "集合" },
    { id: "math.M01.S01.K02", code: "math.M01.S01.K02", name: "集合间的基本关系" },
    { id: "math.M01.S01.K03", code: "math.M01.S01.K03", name: "集合的基本运算" }
  ];
  const picked = meta.selectKnowledge("集合间的基本关系与集合的基本运算", rows, 10);
  assert.deepStrictEqual(picked.map((row) => row.code),
    ["math.M01.S01.K02", "math.M01.S01.K03"]);
});

check("元数据补丁只收合法字段并标 AI 来源", function () {
  const patch = meta.patchFromQuestion({
    type: "multiple_choice",
    difficulty: "l4",
    module_code: "sequence",
    knowledge_point_ids: ["kp_1", "kp_1", "kp_2", "kp_3", "kp_4", "kp_5"],
    knowledge_names: { kp_1: "单调性", kp_2: "数列" }
  }, 4);
  assert.strictEqual(patch.type, "multiple_choice");
  assert.strictEqual(patch.difficulty, "L4");
  assert.strictEqual(patch.module_source, "ai");
  assert.deepStrictEqual(patch.knowledge_point_ids, ["kp_1", "kp_2", "kp_3", "kp_4"]);
  assert.deepStrictEqual(patch.knowledge_names,
    { kp_1: "单调性", kp_2: "数列", kp_3: "kp_3", kp_4: "kp_4" });
  const ignored = meta.patchFromQuestion({
    type: "not_a_type", difficulty: "L9", module_code: "", knowledge_point_ids: []
  });
  assert.deepStrictEqual(ignored, {});
});

check("复核失败码提示区分答案与题型", function () {
  const answer = meta.reviewCopy(0, "解析", { code: "ANSWER_NEEDS_REVIEW" });
  assert.ok(answer.toast.includes("答案待人工复核"));
  assert.ok(answer.dock.includes("逐项复核不一致"));
  const type = meta.reviewCopy(1, "识别", { code: "TYPE_NEEDS_REVIEW" });
  assert.ok(type.toast.includes("题型待人工确认"));
  assert.ok(type.dock.includes("手动选择题型"));
});

// ---------------------------------------------------------------- 与 copilot/coreSave 接线

function buildCoreSave(stateRef) {
  const coreState = {
    DIFFICULTY_VALUES: ["L1", "L2", "L3", "L4", "L5"],
    DRAFT_META_KEY: "editor:v2:meta",
    OPTION_KEYS: ["A", "B", "C", "D"],
    STEM_MAX: 8000,
    POINT_LIMIT: 8,
    TYPE_VALUES: ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"],
    panel: { meta: {} },
    state: stateRef
  };
  return {
    coreState,
    coreSave: global.JzoEditorSave.create({
      coreState,
      defaultEntry: () => ({}),
      defaultsOf: () => ({}),
      dock: {},
      hostCall: (name) => {
        if (name === "draft.load") return Promise.resolve({ value: coreState.panel.meta });
        if (name === "draft.save") return Promise.resolve({ ok: true });
        return Promise.resolve({});
      },
      keepExtensions: (value) => value,
      markDirty() {},
      panelSay() {},
      parseExamSource: exam.parseExamSource,
      pushReceipt() {},
      queueWorklistSave() {},
      dom: {}
    })
  };
}

const OLD_SOURCE = String.raw`\begin{problem}
占位题干
\end{problem}`;

const NEW_SOURCE = String.raw`\begin{question}
下列结论正确的是\paren
\begin{choices}
\item 1
\item 2
\item 3
\item 4
\end{choices}
\end{question}

\begin{solution}
答案：A
解析
\end{solution}
`;

const NO_ANSWER_SOURCE = String.raw`\begin{question}
下列元素的全体可以组成集合的是\paren
\begin{choices}
\item 人口密度大的国家
\item 所有美丽的城市
\end{choices}
\end{question}

\begin{solution}
答案：
\end{solution}
`;

check("空答案/空解析可保存入库且合并时摘掉根 module_code", function () {
  const item = {
    key: "k9", source: NO_ANSWER_SOURCE,
    question: { type: "solution", stem: "占位", options: [], images: [], extensions: {} },
    parsed: null, dirty: false, aiSource: null
  };
  const built = buildCoreSave({ items: [item], active: 0 });
  const parsed = exam.parseExamSource(NO_ANSWER_SOURCE);
  const meta = { difficulty: "L3", module_code: "set_logic", knowledge_point_ids: [], knowledge_names: {} };
  const doc = global.JzoEditorDocMerge.mergeDoc(
    item.question, built.coreSave.questionFromParsed(item, parsed, meta));
  assert.strictEqual(doc.type, "single_choice");
  const problems = built.coreSave.validateForSave(doc, parsed, meta, { creating: false });
  assert.deepStrictEqual(problems, [], "答案与解析都空也允许保存入库");
  const merged = global.JzoEditorDocMerge.mergeDoc(
    { module_code: "sequence", extensions: {} }, doc);
  assert.strictEqual(merged.module_code, undefined, "根上不允许 module_code");
});

check("旧 AI 形状的非法根字段在写回与合并时都摘掉，题号搬回 source.question_no", function () {
  const built = buildCoreSave({ items: [], active: 0 });
  const parsed = exam.parseExamSource(NO_ANSWER_SOURCE);
  const rebuilt = built.coreSave.questionFromParsed(
    { key: "k10", source: NO_ANSWER_SOURCE,
      question: { extensions: {}, images: [] }, savedId: "", pendingId: "" },
    parsed, { difficulty: "L3", module_code: "set_logic" });
  const merged = global.JzoEditorDocMerge.mergeDoc({
    question_no: "12",
    module_code: "sequence",
    knowledge_point_ids: ["kp_1"],
    knowledge_names: { kp_1: "集合" },
    extensions: {}
  }, rebuilt);
  assert.strictEqual(merged.question_no, undefined, "根上不允许 question_no");
  assert.strictEqual(merged.module_code, undefined, "根上不允许 module_code");
  assert.strictEqual(merged.knowledge_point_ids, undefined, "根上不允许 knowledge_point_ids");
  assert.strictEqual(merged.knowledge_names, undefined, "根上不允许 knowledge_names");
  assert.strictEqual(merged.source.question_no, "12", "题号迁回 source.question_no");
  const keptRebuilt = built.coreSave.questionFromParsed(
    { key: "k10", source: NO_ANSWER_SOURCE,
      question: { extensions: {}, images: [] }, savedId: "", pendingId: "" },
    parsed, { difficulty: "L3", module_code: "set_logic", question_no: "7" });
  const kept = global.JzoEditorDocMerge.mergeDoc(
    { question_no: "99", source: { question_no: "7" } }, keptRebuilt);
  assert.strictEqual(kept.source.question_no, "7", "source 已有题号时不覆盖");
  assert.strictEqual(kept.question_no, undefined);

  const item = {
    question: {
      type: "solution",
      question_no: "12",
      module_code: "sequence",
      knowledge_point_ids: ["kp_1"],
      knowledge_names: { kp_1: "集合" },
      extensions: {}
    }
  };
  meta.writeBack(item, {
    type: "solution",
    difficulty: "L4",
    module_code: "sequence",
    knowledge_point_ids: ["kp_1"],
    knowledge_names: { kp_1: "集合" }
  }, null, 8, 0);
  assert.strictEqual(item.question.question_no, undefined);
  assert.strictEqual(item.question.module_code, undefined);
  assert.strictEqual(item.question.knowledge_point_ids, undefined);
  assert.strictEqual(item.question.knowledge_names, undefined);
  assert.strictEqual(item.question.source.question_no, "12");
  assert.strictEqual(item.question.extensions["org.jiuzhang.editor"].module_code, "sequence");
  assert.deepStrictEqual(item.question.taxonomy.knowledge_point_ids, ["kp_1"]);
});

function runOcrFlow() {
  const item = {
    key: "k1",
    source: OLD_SOURCE,
    question: { type: "solution", stem: "占位题干", options: [], images: [], extensions: {} },
    parsed: null,
    dirty: false,
    aiSource: null,
    batchId: "B-1"
  };
  const state = { items: [item], active: 0 };
  const built = buildCoreSave(state);
  const coreSave = built.coreSave;
  const coreState = built.coreState;
  let recognizePayload = null;
  let savedPayload = null;
  let refreshedMeta = null;
  let resolveSaved;
  const savedDone = new Promise((resolve) => { resolveSaved = resolve; });
  const points = [
    { id: "kp_2", code: "kp_2", name: "等比数列", module_codes: ["sequence"] },
    { id: "kp_1", code: "kp_1", name: "函数单调性", module_codes: ["function_derivative"] }
  ];
  function hostCall(name, payload) {
    if (name === "ai.recognize") {
      recognizePayload = payload;
      return Promise.resolve({
        ok: true,
        source: NEW_SOURCE,
        question: {
          type: "single_choice",
          stem: "下列结论正确的是\\paren",
          options: [
            { key: "A", content: "1" }, { key: "B", content: "2" },
            { key: "C", content: "3" }, { key: "D", content: "4" }
          ],
          answer: "A",
          solution: "解析",
          difficulty: "L5",
          module_code: "sequence",
          knowledge_point_ids: ["kp_2"],
          knowledge_names: { kp_2: "等比数列" },
          extensions: {}
        },
        figure_assets: []
      });
    }
    if (name === "pending.save_draft") {
      savedPayload = payload;
      resolveSaved(payload);
      return Promise.resolve({ saved_ids: ["p1"], saved_assets: [{ assets: [] }] });
    }
    if (name === "draft.load") {
      return Promise.resolve({ value: coreState.panel.meta });
    }
    if (name === "draft.save") return Promise.resolve({ ok: true });
    throw new Error("unexpected host call: " + name);
  }
  const copilot = global.JzoEditorAiCopilot.create({
    coreState,
    hostCall,
    dom: {},
    el: () => ({}),
    dock() {}, dockWarn() {}, errorDetail: (error) => String(error),
    toast() {}, publish() {},
    openModal() {}, closeModal() {}, openView() {}, closeView() {},
    itemImage: () => ({ uri: "/static/pending/a.png" }),
    parsedOf: (current) => exam.parseExamSource(current.source),
    documentFor: (current, currentMeta) => ({
      doc: global.JzoEditorDocMerge.mergeDoc(
        current.question,
        coreSave.questionFromParsed(
          current, exam.parseExamSource(current.source), currentMeta
        )
      ),
      problems: []
    }),
    metaFor: coreSave.metaFor,
    refreshQMeta(index, nextMeta) { refreshedMeta = { index, meta: nextMeta }; },
    writeMeta: (current, patch) => coreSave.applyMetaPatch(current, patch),
    loadKnowledgeCandidates: () => Promise.resolve(points),
    modules: () => [
      { code: "sequence", name: "数列" },
      { code: "function_derivative", name: "函数与导数" }
    ],
    markDirty() {}, refreshRow() {}, writeBackSourceText() {},
    mergeStemSource: exam.mergeStemSource,
    mergeSolutionSource: exam.mergeSolutionSource
  });
  copilot.runSingle(0, null, false, "ocr");
  return savedDone.then((payload) => {
    assert.ok(recognizePayload, "必须调用 ai.recognize");
    assert.strictEqual(recognizePayload.context.stem.length > 0, true);
    assert.ok(Array.isArray(recognizePayload.context.modules));
    assert.ok(recognizePayload.context.knowledge_points.length >= 1);
    assert.ok(recognizePayload.context.knowledge_points.every(
      (row) => !("module_codes" in row)));
    assert.strictEqual(recognizePayload.context.difficulty, undefined,
      "当前题没有合法难度时不要凭空塞难度");
    assert.strictEqual(item.question.type, "single_choice");
    assert.strictEqual(item.question.difficulty, "L5");
    assert.strictEqual(item.question.module_code, undefined,
      "根上不许写 module_code（3.1 契约拒收）");
    assert.strictEqual(
      item.question.extensions["org.jiuzhang.editor"].module_code, "sequence");
    assert.deepStrictEqual(item.question.taxonomy.knowledge_point_ids, ["kp_2"]);
    const stored = coreState.panel.meta.k1;
    assert.strictEqual(stored.type, "single_choice");
    assert.strictEqual(stored.difficulty, "L5");
    assert.strictEqual(stored.module_code, "sequence");
    assert.strictEqual(stored.module_source, "ai");
    assert.deepStrictEqual(stored.knowledge_point_ids, ["kp_2"]);
    assert.ok(refreshedMeta && refreshedMeta.index === 0);
    const doc = payload.questions[0].question;
    assert.strictEqual(doc.type, "single_choice");
    assert.strictEqual(doc.difficulty, "L5");
    assert.strictEqual(doc.module_code, undefined, "发往待审池的文档根上不能带 module_code");
    assert.strictEqual(doc.extensions["org.jiuzhang.editor"].module_code, "sequence");
    assert.deepStrictEqual(doc.taxonomy.knowledge_point_ids, ["kp_2"]);
    assert.deepStrictEqual(doc.taxonomy.knowledge_names, { kp_2: "等比数列" });
  });
}

function checkSolveTypeSync() {
  const item = {
    key: "k2",
    source: NEW_SOURCE,
    question: {
      type: "single_choice", stem: "下列结论正确的是\\paren",
      options: [
        { key: "A", content: "1" }, { key: "B", content: "2" },
        { key: "C", content: "3" }, { key: "D", content: "4" }
      ],
      images: [], extensions: {}
    },
    parsed: null, dirty: false, aiSource: null
  };
  const state = { items: [item], active: 0 };
  const built = buildCoreSave(state);
  const copilot = global.JzoEditorAiCopilot.create({
    coreState: built.coreState,
    dom: {}, el: () => ({}),
    markDirty() {}, refreshRow() {}, writeBackSourceText() {},
    parsedOf: (current) => exam.parseExamSource(current.source),
    metaFor: built.coreSave.metaFor,
    mergeStemSource: exam.mergeStemSource,
    mergeSolutionSource: exam.mergeSolutionSource
  });
  const solvedSource = NEW_SOURCE.replace("答案：A", "答案：BC");
  const ok = copilot.applyResult(0, {
    source: solvedSource,
    question: {
      type: "multiple_choice",
      stem: "下列结论正确的是\\paren",
      options: [
        { key: "A", content: "1" }, { key: "B", content: "2" },
        { key: "C", content: "3" }, { key: "D", content: "4" }
      ],
      answer: "BC", solution: "解析",
      difficulty: "L4", module_code: "sequence",
      knowledge_point_ids: ["kp_2"], knowledge_names: { kp_2: "等比数列" }
    }
  }, "solve");
  assert.strictEqual(ok, true);
  assert.strictEqual(item.question.type, "multiple_choice");
  assert.strictEqual(item.question.difficulty, "L4");
  assert.strictEqual(item.question.module_code, undefined);
  assert.strictEqual(
    item.question.extensions["org.jiuzhang.editor"].module_code, "sequence");
  assert.deepStrictEqual(item.question.taxonomy.knowledge_point_ids, ["kp_2"]);
  assert.ok(item.source.includes("答案：BC"));
}

function checkReviewErrorToast() {
  const item = {
    key: "k3", source: OLD_SOURCE, question: { type: "solution", extensions: {} },
    parsed: null, dirty: false, aiSource: null
  };
  const state = { items: [item], active: 0 };
  const toasts = [];
  const docks = [];
  const copilot = global.JzoEditorAiCopilot.create({
    coreState: { state, DIFFICULTY_VALUES: ["L1", "L2", "L3", "L4", "L5"] },
    dom: {}, el: () => ({}),
    hostCall(name) {
      if (name === "ai.recognize") {
        return Promise.resolve({
          ok: false, code: "ANSWER_NEEDS_REVIEW", needs_review: true,
          detail: "答案与逐项复核不一致"
        });
      }
      throw new Error("unexpected host call: " + name);
    },
    toast(message) { toasts.push(message); },
    dockWarn(message) { docks.push(message); },
    errorDetail: (error) => String(error),
    markDirty() {}, refreshRow() {}, writeBackSourceText() {},
    itemImage: () => ({ uri: "/static/pending/a.png" }),
    parsedOf: () => ({ stem: "占位题干", choices: [], answer: "", analysis: "", type: "solution" }),
    mergeStemSource: exam.mergeStemSource,
    mergeSolutionSource: exam.mergeSolutionSource
  });
  copilot.runSingle(0, null, false, "ocr");
  return new Promise((resolve) => setTimeout(resolve, 20)).then(() => {
    assert.ok(toasts.some((line) => line.includes("答案待人工复核")),
      "答案复核失败要明说答案待人工复核：" + JSON.stringify(toasts));
    assert.ok(docks.some((line) => line.includes("逐项复核不一致")));
  });
}

runOcrFlow().then(() => {
  passed += 1;
  console.log("ok " + passed + " - AI 识别元数据写回草稿并随静默存池落库");
  check("AI 解析改判题型也同步到当前题", checkSolveTypeSync);
  return checkReviewErrorToast();
}).then(() => {
  passed += 1;
  console.log("ok " + passed + " - AI 复核失败提示区分答案与题型");
  console.log(passed + " 个用例全部通过");
}).catch((error) => {
  console.error(error);
  process.exit(1);
});
