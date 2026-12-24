/**
 * 原卷浮窗框选后的 AI 动作回归：AI识题 / 截图解析 / 新增切题。
 *
 *   node tests/test_editor_ai_box.js
 *
 * 钉住：
 *  1) AI识题：框选图送 ai.recognize(task=ocr)，覆盖题干/选项，答案解析不动，元数据写回；
 *  2) 截图解析：框选图送 task=solution_ocr，覆盖解析，answer 非空也覆盖答案，标脏；
 *  3) 新增切题：框选图送 task=ocr(context={})，OCR 结果新建一题插在当前题后/空列表首题，
 *     答案与解析留空，不挂整题对照图，并保存回待审池；
 *  4) 失败给现有错误提示，不破坏原题。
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
load("src/org.jiuzhang.editor/dist/core_doc_merge.js");
load("src/org.jiuzhang.editor/dist/ui_ai_copilot_meta.js");
load("src/org.jiuzhang.editor/dist/ui_ai_copilot.js");
load("src/org.jiuzhang.editor/dist/ui_ai_box.js");

const exam = global.JzoEditorExamSource.create({});
const fields = global.JzoEditorAiFields.create({
  coreState: { DEV_NS: "dev", FIELD_MAX: 20000 },
});

const OLD_SOURCE = String.raw`\begin{question}
旧题干
\begin{choices}
  \item 旧 A
  \item 旧 B
  \item 旧 C
  \item 旧 D
\end{choices}
\end{question}

\begin{answer}
C
\end{answer}

\begin{analysis}
旧解析内容
\end{analysis}
`;

const OCR_SOURCE = String.raw`\begin{question}
新题干 $x+1$
\begin{choices}
  \item 新 A
  \item 新 B
  \item 新 C
  \item 新 D
\end{choices}
\end{question}

\begin{answer}
A
\end{answer}

\begin{analysis}
模型附带的解析不应覆盖旧解析
\end{analysis}
`;

function makeItem(source, overrides) {
  const parsed = exam.parseExamSource(source);
  const doc = {
    type: parsed.type || "single_choice",
    stem: parsed.stem,
    options: parsed.choices.map((content, i) => ({ key: "ABCD"[i], content })),
    solution: parsed.analysis,
    answer: { kind: "choice", choice_keys: (parsed.answer || "").split(""), final: parsed.answer || "" },
    extension: {},
    extensions: {},
  };
  return Object.assign({
    source,
    question: doc,
    parsed: null,
    dirty: false,
    pendingId: "",
    batchId: "B-1",
    key: "p_1",
    savedId: null,
    status: "pending",
    aiSource: null,
  }, overrides || {});
}

function build(options) {
  const opts = options || {};
  const state = { items: opts.items || [makeItem(OLD_SOURCE)], active: opts.active == null ? 0 : opts.active, batchId: opts.batchId == null ? "B-1" : opts.batchId, ai: { busy: false } };
  const events = {
    ai: [], stash: [], meta: [], refresh: [], writeBack: [], dirty: 0, toast: [], warn: [], dock: [],
    render: [], jump: [], publish: 0, queue: 0, done: [], focus: [],
  };
  const copilot = global.JzoEditorAiCopilot.create({
    coreState: { state, TYPE_VALUES: ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"], POINT_LIMIT: 8 },
    hostCall(method, payload, timeout) {
      if (method === "ai.recognize") {
        events.ai.push({ payload, timeout });
        return Promise.resolve(opts.aiReply ? opts.aiReply(payload) : { ok: false, detail: "no reply" });
      }
      if (method === "pending.save_draft") {
        events.stash.push(payload);
        return Promise.resolve(opts.saveReply
          ? opts.saveReply(payload)
          : { saved_ids: ["p_new"], batch_id: "B-1", saved_assets: [{ assets: [] }] });
      }
      return Promise.resolve({});
    },
    dock(message) { events.dock.push(message); },
    dockWarn(message, detail) { events.warn.push({ message, detail }); },
    errorDetail: (error) => String((error && error.detail) || (error && error.message) || error || ""),
    toast(message, tone) { events.toast.push({ message, tone }); },
    publish() {},
    itemImage: () => null,
    parsedOf: (item) => exam.parseExamSource(item.source),
    metaFor: () => ({}),
    markDirty() { events.dirty += 1; },
    refreshRow(index) { events.refresh.push(index); },
    refreshQMeta() {},
    writeBackSourceText(item, index, field) { events.writeBack.push({ index, field }); },
    mergeStemSource: exam.mergeStemSource,
    mergeSolutionSource: exam.mergeSolutionSource,
    writeMeta(item, patch) { events.meta.push({ item, patch }); return Promise.resolve(patch); },
    documentFor(item) {
      return { doc: item.question, parsed: exam.parseExamSource(item.source), problems: [] };
    },
  });
  const box = global.JzoEditorAiBox.create({
    coreState: { state, TYPE_VALUES: ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"] },
    hostCall(method, payload, timeout) {
      if (method === "ai.recognize") {
        events.ai.push({ payload, timeout });
        return Promise.resolve(opts.aiReply ? opts.aiReply(payload) : { ok: false, detail: "no reply" });
      }
      if (method === "pending.save_draft") {
        events.stash.push(payload);
        return Promise.resolve({ saved_ids: ["p_new"], batch_id: "B-1", saved_assets: [{ assets: [] }] });
      }
      return Promise.resolve({});
    },
    toast(message, tone) { events.toast.push({ message, tone }); },
    dock(message) { events.dock.push(message); },
    dockWarn(message, detail) { events.warn.push({ message, detail }); },
    errorDetail: (error) => String((error && error.detail) || (error && error.message) || error || ""),
    parseExamSource: exam.parseExamSource,
    buildExamSource: exam.buildExamSource,
    makeItem: fields.makeItem,
    replaceField: fields.replaceField,
    metaFor: () => ({}),
    markDirty() { events.dirty += 1; },
    refreshRow(index) { events.refresh.push(index); },
    refreshQMeta() {},
    writeBackSourceText(item, index, field) { events.writeBack.push({ index, field }); },
    renderAll() { events.render.push("all"); },
    jumpTo(index) { events.jump.push(index); },
    publishSelection() { events.publish += 1; },
    publishSelectionSoon() { events.publish += 1; },
    queueWorklistSave() { events.queue += 1; },
    callRecognize: copilot.callRecognize,
    applyResult: copilot.applyResult,
    applyAiMeta: copilot.applyAiMeta,
    stashQuietly: copilot.stashQuietly,
    focusStem(index) { events.focus.push(index); },
  });
  return { box, copilot, state, events };
}

function makeButton() {
  return {
    disabled: false,
    attrs: {},
    title: "",
    setAttribute(k, v) { this.attrs[k] = String(v); },
    removeAttribute(k) { delete this.attrs[k]; },
    getAttribute(k) { return this.attrs[k] == null ? null : this.attrs[k]; },
  };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

async function main() {
  // 1. AI识题：覆盖题干/选项，保留原答案与解析，写回元数据。
  {
    const { box, state, events } = build({
      aiReply: () => ({
        ok: true,
        source: OCR_SOURCE,
        question: {
          type: "single_choice",
          stem: "新题干 $x+1$",
          options: [{ key: "A", content: "新 A" }, { key: "B", content: "新 B" }, { key: "C", content: "新 C" }, { key: "D", content: "新 D" }],
          difficulty: "L4",
          module_code: "function_derivative",
          knowledge_point_ids: ["k_deriv"],
          knowledge_names: { k_deriv: "导数" },
          extensions: { "org.jiuzhang.editor": { answer_from: "original" } },
        },
      }),
    });
    const button = makeButton();
    const ok = await box.run("ai_ocr", { dataUrl: "data:image/png;base64,OCR" }, { index: 0 }, button);
    assert.strictEqual(ok, true);
    assert.strictEqual(events.ai.length, 1, "只调用一次 ai.recognize");
    assert.deepStrictEqual(events.ai[0].payload.images, ["data:image/png;base64,OCR"], "框选图作为识别图片");
    assert.strictEqual(events.ai[0].payload.task, "ocr");
    assert.strictEqual(events.ai[0].timeout, 135000, "AI 超时 135s");
    assert(events.ai[0].payload.context && events.ai[0].payload.context.stem.indexOf("旧题干") >= 0,
      "识题上下文带当前题内容");
    const item = state.items[0];
    assert(item.source.indexOf("新题干 $x+1$") >= 0, "题干被识别结果覆盖");
    assert(item.source.indexOf("新 A") >= 0 && item.source.indexOf("旧 A") < 0, "选项被识别结果覆盖");
    const parsed = exam.parseExamSource(item.source);
    assert.strictEqual(parsed.answer, "C", "答案不被 AI识题改动");
    assert(parsed.analysis.indexOf("旧解析内容") >= 0, "解析不被 AI识题改动");
    assert.strictEqual(item.question.type, "single_choice");
    assert.strictEqual(events.stash.length, 1, "AI识题沿用现有静默存回待审池");
    assert.strictEqual(item.pendingId, "p_new", "识题结果已入池");
    assert.strictEqual(item.dirty, false, "入池后清脏（源码与元数据已同步）");
    assert(events.refresh.includes(0) && events.writeBack.some((each) => each.index === 0), "同步源码与渲染");
    assert(events.meta.length === 1 && events.meta[0].patch.difficulty === "L4"
      && events.meta[0].patch.module_code === "function_derivative", "同步题型/难度/模块/知识点");
    assert.deepStrictEqual(events.meta[0].patch.knowledge_point_ids, ["k_deriv"]);
  }

  // 2. AI识题失败：原题不动，给出错误提示并标记按钮错误。
  {
    const { box, state, events } = build({
      aiReply: () => ({ ok: false, detail: "模型服务没有回声" }),
    });
    const button = makeButton();
    const ok = await box.run("ai_ocr", { dataUrl: "data:image/png;base64,OCR" }, { index: 0 }, button);
    assert.strictEqual(ok, false);
    assert.strictEqual(state.items[0].source, OLD_SOURCE, "失败不改源码");
    assert(events.toast.some((t) => String(t.message).indexOf("识题失败") >= 0), "失败 toast");
    assert(events.warn.some((w) => String(w.message).indexOf("模型服务没有回声") >= 0), "失败给出具体原因");
    assert.strictEqual(button.getAttribute("data-error"), "true");
    assert.strictEqual(button.disabled, false);
  }

  // 3. 截图解析：task=solution_ocr；覆盖解析与答案；标脏。
  {
    const { box, state, events } = build({
      aiReply: () => ({ ok: true, answer: "D", solution: "由题意可得新解析，故选 D。" }),
    });
    const button = makeButton();
    const ok = await box.run("solution_ocr", { dataUrl: "data:image/png;base64,SOL" }, { index: 0 }, button);
    assert.strictEqual(ok, true);
    assert.strictEqual(events.ai[0].payload.task, "solution_ocr", "截图解析走 solution_ocr 任务");
    assert.deepStrictEqual(events.ai[0].payload.images, ["data:image/png;base64,SOL"]);
    assert.strictEqual(events.ai[0].timeout, 135000);
    assert(events.ai[0].payload.context.stem.indexOf("旧题干") >= 0, "带上当前题上下文");
    const item = state.items[0];
    const parsed = exam.parseExamSource(item.source);
    assert.strictEqual(parsed.answer, "D", "答案被结果覆盖");
    assert.strictEqual(parsed.analysis, "由题意可得新解析，故选 D。", "解析被结果覆盖（覆盖而非只填空）");
    assert.strictEqual(item.dirty, true, "截图解析后保持标脏");
    assert(events.writeBack.some((each) => each.index === 0 && each.field === "solution"));
    assert(events.refresh.includes(0));
    assert.strictEqual(item.question.solution, "由题意可得新解析，故选 D。");
    assert.deepStrictEqual(item.question.answer.choice_keys, ["D"]);
  }

  // 3b. 截图解析返回 answer 为空：只覆盖解析，旧答案保留。
  {
    const { box, state } = build({
      aiReply: () => ({ ok: true, answer: "", solution: "只有新解析" }),
    });
    const ok = await box.run("solution_ocr", { dataUrl: "data:image/png;base64,SOL" }, { index: 0 }, makeButton());
    assert.strictEqual(ok, true);
    const parsed = exam.parseExamSource(state.items[0].source);
    assert.strictEqual(parsed.answer, "C", "answer 为空时不覆盖旧答案");
    assert.strictEqual(parsed.analysis, "只有新解析");
  }

  // 3c. 截图解析失败：不改题、错误提示。
  {
    const { box, state, events } = build({
      aiReply: () => ({ ok: false, detail: "解析模型未指派" }),
    });
    const button = makeButton();
    const ok = await box.run("solution_ocr", { dataUrl: "data:image/png;base64,SOL" }, { index: 0 }, button);
    assert.strictEqual(ok, false);
    assert.strictEqual(state.items[0].source, OLD_SOURCE);
    assert(events.warn.some((w) => w.message.indexOf("解析模型未指派") >= 0));
  }

  // 4. 新增切题：OCR 结果新建一道题，插在当前题后；答案/解析留空；不挂整题图；存回待审池。
  {
    const second = makeItem(OLD_SOURCE, { key: "p_2", pendingId: "p_2" });
    const { box, state, events } = build({
      items: [makeItem(OLD_SOURCE), second],
      active: 0,
      aiReply: () => ({
        ok: true,
        source: String.raw`\begin{question}
新切出的题干
\begin{choices}
  \item 甲
  \item 乙
\end{choices}
\end{question}

\begin{answer}
A
\end{answer}

\begin{analysis}
原卷自带解析
\end{analysis}
`,
        question: {
          type: "single_choice",
          stem: "新切出的题干",
          options: [{ key: "A", content: "甲" }, { key: "B", content: "乙" }],
          solution: "原卷自带解析",
          answer: { choice_keys: ["A"], final: "A" },
          difficulty: "L2",
          module_code: "set_logic",
          knowledge_point_ids: ["k_set"],
          knowledge_names: { k_set: "集合" },
        },
      }),
    });
    const ok = await box.run("split", { dataUrl: "data:image/png;base64,SPLIT" }, { index: 0 }, makeButton());
    await flush();
    assert.strictEqual(ok, true);
    assert.strictEqual(events.ai[0].payload.task, "ocr");
    assert.deepStrictEqual(events.ai[0].payload.context, {}, "新增切题 context 为空对象");
    assert.deepStrictEqual(events.ai[0].payload.images, ["data:image/png;base64,SPLIT"]);
    assert.strictEqual(events.ai[0].timeout, 135000);
    assert.strictEqual(state.items.length, 3, "新增一题");
    assert.strictEqual(state.active, 1, "新题插在当前题后面并成为当前题");
    const created = state.items[1];
    const parsed = exam.parseExamSource(created.source);
    assert(parsed.stem.indexOf("新切出的题干") === 0, "新题题干来自 OCR");
    assert.deepStrictEqual(parsed.choices, ["甲", "乙"]);
    assert.strictEqual(parsed.answer, "", "新题答案留空");
    assert.strictEqual(parsed.analysis, "", "新题解析留空");
    assert.strictEqual(created.question.type, "single_choice");
    assert.strictEqual(created.question.difficulty, "L2", "新题元数据来自 OCR");
    assert.strictEqual(created.question.taxonomy.knowledge_point_ids[0], "k_set");
    assert.strictEqual(created.dirty, false, "成功存回待审池后清脏（仍在 state.items 可编辑）");
    assert.strictEqual(created.question.images, undefined,
      "新题不挂框选整题图作为对照图");
    assert(events.render.includes("all") && events.jump.includes(1), "重建画布并跳到新题");
    assert(events.dirty >= 1 && events.publish >= 1 && events.queue >= 1);
    assert.strictEqual(events.stash.length, 1, "新题保存回待审池");
    assert(events.stash[0].questions[0].question.stem.indexOf("新切出的题干") === 0);
    assert.strictEqual(created.pendingId, "p_new", "保存成功后写回 pendingId");
  }

  // 4b. 空列表时新增切题成为第一题。
  {
    const { box, state } = build({
      items: [],
      active: 0,
      batchId: "",
      aiReply: () => ({
        ok: true,
        source: OCR_SOURCE,
        question: {
          type: "single_choice",
          stem: "新题干 $x+1$",
          options: [{ key: "A", content: "新 A" }, { key: "B", content: "新 B" }, { key: "C", content: "新 C" }, { key: "D", content: "新 D" }],
        },
      }),
    });
    const ok = await box.run("split", { dataUrl: "data:image/png;base64,SPLIT" }, { index: -1 }, makeButton());
    assert.strictEqual(ok, true);
    assert.strictEqual(state.items.length, 1);
    assert.strictEqual(state.active, 0, "空列表时成为第一题");
    const parsed = exam.parseExamSource(state.items[0].source);
    assert.strictEqual(parsed.answer, "");
    assert.strictEqual(parsed.analysis, "");
  }

  // 4c. 新增切题分流·手动新建（不送 AI）：只插一个空题位，不发 ai.recognize，不自动存池，聚焦源码栏。
  {
    const second = makeItem(OLD_SOURCE, { key: "p_2", pendingId: "p_2" });
    const { box, state, events } = build({
      items: [makeItem(OLD_SOURCE), second],
      active: 0,
    });
    const ok = await box.run("split_manual", {
      dataUrl: "data:image/png;base64,BLANK",
      pageNo: 2,
      pageUri: "/static/pending/p2.png",
    }, { index: 0 }, makeButton());
    assert.strictEqual(ok, true);
    assert.strictEqual(events.ai.length, 0, "手动新建不调用 AI");
    assert.strictEqual(events.stash.length, 0, "空题不自动存回待审池（等老师录入后再保存）");
    assert.strictEqual(state.items.length, 3, "新增一个空题位");
    assert.strictEqual(state.active, 1, "插在当前题后面并成为当前题");
    const created = state.items[1];
    assert.strictEqual(created.source, exam.buildExamSource(box.blankQuestionDoc()),
      "空题源码是标准骨架（题干/答案/解析全空）");
    const parsed = exam.parseExamSource(created.source);
    assert.strictEqual(parsed.stem, "", "题干留空");
    assert.strictEqual(parsed.answer, "", "答案留空");
    assert.strictEqual(parsed.analysis, "", "解析留空");
    assert.strictEqual(created.dirty, true, "保持标脏待老师录入");
    assert.strictEqual(created.pendingId, "", "尚无池子编号");
    assert.deepStrictEqual(created.pageImage, { uri: "/static/pending/p2.png", page: 2 },
      "记住框选来源页");
    assert.deepStrictEqual(events.focus, [1], "自动把光标送进源码栏手输代码");
    assert(events.render.includes("all") && events.jump.includes(1), "重建画布并跳到新题");
    assert(events.dirty >= 1 && events.publish >= 1 && events.queue >= 1);
    assert(events.toast.some((t) => String(t.message).indexOf("未送 AI") >= 0), "提示未送 AI");
    assert(events.dock.some((m) => String(m).indexOf("未送 AI") >= 0), "底部提示未送 AI");
  }

  // 4d. 空列表时手动新建成为第一题。
  {
    const { box, state, events } = build({ items: [], active: 0, batchId: "" });
    const ok = await box.run("split_manual", { dataUrl: "data:image/png;base64,BLANK", pageNo: 1 },
      { index: -1 }, makeButton());
    assert.strictEqual(ok, true);
    assert.strictEqual(events.ai.length, 0);
    assert.strictEqual(state.items.length, 1);
    assert.strictEqual(state.active, 0, "空列表时成为第一题");
    assert.deepStrictEqual(events.focus, [0]);
  }

  // 4e. 新增切题（AI 识别新建）带题干配图与旧 AI 根字段：
  //     发往待审池的文档不得携带契约 3.1 根上不允许的字段；存池回执把 asset:// 换真地址。
  {
    const { box, state, events } = build({
      items: [makeItem(OLD_SOURCE)],
      active: 0,
      aiReply: () => ({
        ok: true,
        question: {
          type: "fill_blank",
          stem: "如图![](asset://img_fig_1_f1)与![](asset://img_fig_2_f2)，求值。",
          options: [],
          answer: "",
          solution: "",
          question_no: "12",
          difficulty: "L3",
          module_code: "solid_geometry",
          knowledge_point_ids: ["kp_solid"],
          knowledge_names: { kp_solid: "立体几何" },
          images: [
            { id: "img_fig_1_f1", role: "stem", uri: "" },
            { id: "img_fig_2_f2", role: "stem", uri: "" },
          ],
        },
        figure_assets: [
          { id: "img_fig_1_f1", data_url: "data:image/png;base64,AAA" },
          { id: "img_fig_2_f2", data_url: "data:image/png;base64,BBB" },
        ],
      }),
      saveReply: () => ({
        saved_ids: ["p_ai"],
        batch_id: "B-1",
        saved_assets: [{
          assets: [
            { id: "img_fig_1_f1", uri: "/static/pending/pimg_f1.png" },
            { id: "img_fig_2_f2", uri: "/static/pending/pimg_f2.png" },
          ],
        }],
      }),
    });
    const ok = await box.run("split", { dataUrl: "data:image/png;base64,SPLIT" }, { index: 0 }, makeButton());
    await flush();
    assert.strictEqual(ok, true);
    assert.strictEqual(events.stash.length, 1, "新增切题自动存回待审池");
    const question = events.stash[0].questions[0].question;
    for (const key of ["question_no", "module_code", "knowledge_point_ids", "knowledge_names"]) {
      assert.strictEqual(Object.prototype.hasOwnProperty.call(question, key), false,
        "待审文档根上不得带 " + key);
    }
    assert.strictEqual(question.source.question_no, "12", "AI 认出的题号归 source.question_no");
    assert.strictEqual(question.extensions["org.jiuzhang.editor"].module_code, "solid_geometry");
    assert.deepStrictEqual(question.taxonomy.knowledge_point_ids, ["kp_solid"]);
    assert.deepStrictEqual(events.stash[0].questions[0].assets.map((asset) => asset.id),
      ["img_fig_1_f1", "img_fig_2_f2"], "配图字节随暂存一起交给底座");
    const created = state.items[1];
    assert.strictEqual(created.pendingId, "p_ai", "存池成功写回池子编号");
    assert(created.source.indexOf("/static/pending/pimg_f1.png") >= 0
      && created.source.indexOf("/static/pending/pimg_f2.png") >= 0,
    "正文 asset:// 已换成真实地址：" + created.source);
    assert.strictEqual(created.source.indexOf("asset://"), -1, "源码不再留 asset:// 占位");
    const byId = {};
    (created.question.images || []).forEach((image) => { byId[image.id] = image; });
    assert.strictEqual(byId.img_fig_1_f1.uri, "/static/pending/pimg_f1.png");
    assert.strictEqual(byId.img_fig_2_f2.uri, "/static/pending/pimg_f2.png");
    assert.deepStrictEqual(created.figureAssets, [], "落盘后清掉内存里的 data URL 资产");
    assert.strictEqual(created.dirty, false);
    assert(events.warn.length === 0, "不应出现存池失败："
      + events.warn.map((item) => item.message).join("；"));
  }

  // 4f. 新增切题带选项配图：选项正文补 asset:// 引用，存池回执后跟着换真实地址。
  {
    const { box, state, events } = build({
      items: [makeItem(OLD_SOURCE)],
      active: 0,
      aiReply: () => ({
        ok: true,
        question: {
          type: "single_choice",
          stem: "下列图形正确的是\\paren",
          options: [
            { key: "A", content: "圆" },
            { key: "B", content: "", image_ids: ["img_fig_2_f2"] },
          ],
          answer: "",
          solution: "",
          images: [
            { id: "img_fig_2_f2", role: "option", option_key: "B", uri: "" },
          ],
        },
        figure_assets: [
          { id: "img_fig_2_f2", data_url: "data:image/png;base64,BBB" },
        ],
      }),
      saveReply: () => ({
        saved_ids: ["p_opt"],
        batch_id: "B-1",
        saved_assets: [{
          assets: [{ id: "img_fig_2_f2", uri: "/static/pending/pimg_opt.png" }],
        }],
      }),
    });
    const ok = await box.run("split", { dataUrl: "data:image/png;base64,SPLIT" }, { index: 0 }, makeButton());
    await flush();
    assert.strictEqual(ok, true);
    const created = state.items[1];
    assert(created.source.indexOf("![](/static/pending/pimg_opt.png)") >= 0,
      "选项配图落盘后写回源码：" + created.source);
    assert.strictEqual(created.source.indexOf("asset://"), -1);
    assert(created.question.options[1].content.indexOf("/static/pending/pimg_opt.png") >= 0);
    assert.strictEqual(created.question.images[0].uri, "/static/pending/pimg_opt.png");
    assert.strictEqual(created.pendingId, "p_opt");
    assert.strictEqual(events.warn.length, 0, "不应出现存池失败");
  }

  console.log("ok - 原卷框选动作：AI识题覆盖题干选项 / 截图解析覆盖答案+解析 / 新增切题（AI 识别新建 + 手动新建空题位 + 配图落盘）");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
