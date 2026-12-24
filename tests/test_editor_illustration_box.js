/**
 * 【添加配图】/ 正文配图【重新切图】走原卷浮窗框选回归。
 *
 *   node tests/test_editor_illustration_box.js
 *
 * 钉住：
 *  1) 没点过光标 / 渲染栏点过光标 → 不再要求预点，默认把配图追加到题干末尾且独行；
 *  2) 源码栏四块（题干/选项/答案/解析，含旧 solution 格式）点过光标 → 按源码绝对偏移
 *     插入/替换；切换题目或批次后失效光标清掉；原卷框选确认后上传并同步源码/渲染、标脏；
 *  3) 正文配图【重新切图】不要求光标 → 浮窗进入 recrop 框选，确认后原地替换旧图引用，
 *     保持同题/同位置/同一图片 id，不新增题也不新增图。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
global.window = global;

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function makeText(value) {
  const node = {
    nodeType: 3,
    nodeValue: String(value),
    textContent: String(value),
    childNodes: [],
    parentNode: null,
  };
  return node;
}

function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    style: {},
    listeners: {},
    value: "",
    hidden: false,
    focused: false,
    _text: text == null ? "" : String(text),
    get textContent() {
      if (this.childNodes.length) return this.childNodes.map((c) => c.textContent || "").join("");
      return this._text;
    },
    set textContent(value) {
      this._text = String(value == null ? "" : value);
      this.childNodes.forEach((c) => { c.parentNode = null; });
      this.childNodes = [];
    },
    appendChild(child) {
      if (child.parentNode && child.parentNode.removeChild) child.parentNode.removeChild(child);
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      const at = this.childNodes.indexOf(child);
      if (at >= 0) this.childNodes.splice(at, 1);
      child.parentNode = null;
      return child;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    removeAttribute(key) { delete this.attrs[key]; },
    addEventListener(type, handler) {
      (this.listeners[type] = this.listeners[type] || []).push(handler);
    },
    contains(candidate) {
      let cursor = candidate;
      while (cursor) {
        if (cursor === this) return true;
        cursor = cursor.parentNode;
      }
      return false;
    },
    get children() { return this.childNodes.filter((child) => child.nodeType === 1); },
    closest(selector) {
      const parts = String(selector).trim().split(".");
      let cursor = this;
      while (cursor && cursor.nodeType === 1) {
        const classes = parts.filter(Boolean);
        let ok = classes.length > 0;
        for (const name of classes) if (!hasClass(cursor, name)) ok = false;
        if (ok && parts[0] && cursor.tagName === parts[0].toUpperCase()) return cursor;
        if (ok && parts[0] === "" ) return cursor;
        cursor = cursor.parentNode;
      }
      return null;
    },
    matches(selector) {
      const exact = /^\.([\w-]+)\[data-index="(\d+)"\]$/.exec(selector);
      if (exact) return hasClass(this, exact[1]) && this.getAttribute("data-index") === exact[2];
      const byClass = /^\.([\w-]+)$/.exec(selector);
      if (byClass) return hasClass(this, byClass[1]);
      return false;
    },
    querySelector(selector) {
      for (const child of this.childNodes) {
        if (child.nodeType !== 1) continue;
        if (child.matches && child.matches(selector)) return child;
        const hit = child.querySelector ? child.querySelector(selector) : null;
        if (hit) return hit;
      }
      return null;
    },
    focus() { global.document.activeElement = node; node.focused = true; },
    setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) { if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name; },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/)
        .filter((p) => p && p !== name).join(" ");
    },
  };
  return node;
}

let selectionRange = null;
const body = makeEl("body");
global.document = {
  body,
  activeElement: null,
  createElement: (tag) => makeEl(tag),
  createTextNode: (text) => makeText(text),
  getElementById() { return null; },
  getSelection() {
    return {
      rangeCount: selectionRange ? 1 : 0,
      getRangeAt() { return selectionRange; },
    };
  },
  addEventListener() {},
  removeEventListener() {},
  contains() { return true; },
};
global.addEventListener = function () {};

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_exam_source.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_ai_fields.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_illustration.js"), "utf8"))(global);

const fields = global.JzoEditorAiFields.create({
  coreState: { DEV_NS: "dev", FIELD_MAX: 20000 },
});
const examSource = global.JzoEditorExamSource.create({});

const SOURCE = [
  "\\begin{question}",
  "题干文字",
  "\\begin{choices}",
  "  \\item 选项甲",
  "  \\item 选项乙",
  "\\end{choices}",
  "\\end{question}",
  "",
  "\\begin{answer}",
  "A",
  "\\end{answer}",
  "",
  "\\begin{analysis}",
  "解析正文",
  "\\end{analysis}",
  "",
].join("\n");

function buildRender() {
  const renderBody = makeEl("div", "ed-pane-body");
  const block = makeEl("div", "ed-q-block");
  block.setAttribute("data-index", "0");
  const stem = makeEl("div", "ed-q-stem");
  stem.setAttribute("data-ed-field", "stem");
  const line = makeEl("p", "ed-line");
  const stemText = makeText("题干文字");
  line.appendChild(stemText);
  stem.appendChild(line);
  block.appendChild(stem);

  const list = makeEl("ul", "ed-choices");
  const li = makeEl("li");
  const choice = makeEl("span", "ed-choice-text");
  choice.setAttribute("data-ed-field", "choice");
  choice.setAttribute("data-ed-pos", "0");
  const choiceText = makeText("选项甲");
  choice.appendChild(choiceText);
  li.appendChild(choice);
  list.appendChild(li);
  block.appendChild(list);

  const analysis = makeEl("div", "ed-q-analysis");
  analysis.setAttribute("data-ed-field", "analysis");
  const label = makeEl("p", "ed-q-label", "解析");
  analysis.appendChild(label);
  const aline = makeEl("p", "ed-line");
  const analysisText = makeText("解析正文");
  aline.appendChild(analysisText);
  analysis.appendChild(aline);
  block.appendChild(analysis);

  renderBody.appendChild(block);
  return { renderBody, block, stem, stemText, choice, choiceText, analysis, analysisText };
}

function buildFixture(options) {
  const opts = options || {};
  const item = {
    source: SOURCE,
    question: {
      stem: "题干文字",
      options: [{ key: "A", content: "选项甲" }, { key: "B", content: "选项乙" }],
      solution: "解析正文",
      images: [
        { id: "img_old", role: "stem", uri: "/static/uploads/old.png" },
      ],
    },
    parsed: null,
    dirty: false,
  };
  const state = { items: [item], active: 0, ai: { busy: false }, batchId: "B-1" };
  const domBits = buildRender();
  const sourceBody = makeEl("div", "ed-pane-body");
  const area = makeEl("textarea", "ed-src-area");
  area.setAttribute("data-index", "0");
  area.setAttribute("data-field", "source");
  area.value = SOURCE;
  sourceBody.appendChild(area);

  const events = { uploads: [], refresh: [], refreshSource: [], dirty: 0, warn: [], dock: [], publish: 0, queue: 0 };
  const boxCalls = [];
  const viewer = {
    enterBoxMode(action, meta) { boxCalls.push({ action, meta }); return true; },
    boxMode() { return boxCalls.length ? boxCalls[boxCalls.length - 1].action : ""; },
    cancelBoxMode() { boxCalls.push({ action: "cancel" }); },
  };
  const illustration = global.JzoEditorIllustration.create({
    coreState: { state },
    el: makeEl,
    document: global.document,
    window: global,
    hostCall(method, payload) {
      if (method === "asset.upload") {
        events.uploads.push(payload);
        return Promise.resolve({ uri: "/static/uploads/new_" + events.uploads.length + ".png" });
      }
      return Promise.resolve({});
    },
    dock(message) { events.dock.push(message); },
    dockWarn(message) { events.warn.push(message); },
    errorDetail: (error) => String((error && error.message) || error),
    fieldRanges: fields.fieldRanges,
    growTextarea() {},
    renderBodyEl: domBits.renderBody,
    sourceBodyEl: sourceBody,
    markDirty() { events.dirty += 1; },
    refreshRow(index) { events.refresh.push(index); },
    refreshSourceCell(index) { events.refreshSource.push(index); },
    publishSelectionSoon() { events.publish += 1; },
    queueWorklistSave() { events.queue += 1; },
    originViewer: () => viewer,
  });
  return { illustration, state, item, domBits, sourceBody, area, events, boxCalls };
}

function clickRender(domBits, target, range) {
  selectionRange = range;
  const body = domBits.renderBody;
  for (const handler of (body.listeners.click || [])) {
    handler({ type: "click", target });
  }
}

/** 源码栏四块编辑层 fixture：`.ed-src-fields` 里 stem / choice(data-pos) / answer / analysis。 */
function buildFieldFixture(source, options) {
  const opts = options || {};
  const src = String(source == null ? SOURCE : source);
  const item = {
    source: src,
    question: opts.question || {
      stem: "题干文字",
      options: [{ key: "A", content: "选项甲" }, { key: "B", content: "选项乙" }],
      solution: "解析正文",
      images: [],
    },
    parsed: null,
    dirty: false,
  };
  const state = {
    items: [item],
    active: opts.active == null ? 0 : opts.active,
    ai: { busy: false },
    batchId: opts.batchId || "B-1",
  };
  const domBits = buildRender();
  const sourceBody = makeEl("div", "ed-pane-body");
  const cell = makeEl("div", "ed-src-cell");
  cell.setAttribute("data-index", "0");
  const holder = makeEl("div", "ed-src-fields");
  holder.setAttribute("data-index", "0");
  const parsed = examSource.parseExamSource(src);
  const areas = { choices: [] };
  function makeArea(field, pos, value) {
    const node = makeEl("textarea", "ed-src-area ed-src-field-text");
    node.setAttribute("data-index", "0");
    node.setAttribute("data-field", field);
    if (pos != null) node.setAttribute("data-pos", String(pos));
    node.value = value == null ? "" : String(value);
    node.selectionStart = 0;
    node.selectionEnd = 0;
    return node;
  }
  areas.stem = makeArea("stem", null, parsed.stem);
  holder.appendChild(areas.stem);
  (Array.isArray(parsed.choices) ? parsed.choices : []).forEach((value, pos) => {
    const node = makeArea("choice", pos, value);
    areas.choices.push(node);
    holder.appendChild(node);
  });
  areas.answer = makeArea("answer", null, parsed.answer);
  holder.appendChild(areas.answer);
  areas.analysis = makeArea("analysis", null, parsed.analysis);
  holder.appendChild(areas.analysis);
  cell.appendChild(holder);
  sourceBody.appendChild(cell);
  const events = {
    uploads: [], refresh: [], refreshSource: [], dirty: 0, warn: [], dock: [],
    publish: 0, queue: 0, focus: [],
  };
  const boxCalls = [];
  const viewer = {
    enterBoxMode(action, meta) { boxCalls.push({ action, meta }); return true; },
    boxMode() { return boxCalls.length ? boxCalls[boxCalls.length - 1].action : ""; },
    cancelBoxMode() { boxCalls.push({ action: "cancel" }); },
  };
  const illustration = global.JzoEditorIllustration.create({
    coreState: { state },
    el: makeEl,
    document: global.document,
    window: global,
    hostCall(method, payload) {
      if (method === "asset.upload") {
        events.uploads.push(payload);
        return Promise.resolve({ uri: "/static/uploads/new_" + events.uploads.length + ".png" });
      }
      return Promise.resolve({});
    },
    dock(message) { events.dock.push(message); },
    dockWarn(message) { events.warn.push(message); },
    errorDetail: (error) => String((error && error.message) || error),
    fieldRanges: fields.fieldRanges,
    growTextarea() {},
    renderBodyEl: domBits.renderBody,
    sourceBodyEl: sourceBody,
    markDirty() { events.dirty += 1; },
    refreshRow(index) { events.refresh.push(index); },
    refreshSourceCell(index) { events.refreshSource.push(index); },
    focusSourceAt(index, info) { events.focus.push({ index, info: Object.assign({}, info) }); },
    publishSelectionSoon() { events.publish += 1; },
    queueWorklistSave() { events.queue += 1; },
    originViewer: () => viewer,
  });
  return { illustration, state, item, domBits, sourceBody, cell, holder, areas, events, boxCalls };
}

function fireSource(sourceBody, target, type, extra) {
  const event = Object.assign({
    type, target,
    prevented: false,
    preventDefault() { this.prevented = true; },
  }, extra || {});
  for (const handler of (sourceBody.listeners[type] || [])) handler(event);
  return event;
}

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

async function main() {
  // 1. 没点过光标：不再报“先在渲染栏点一下”，默认追加到题干末尾且独行。
  {
    const f = buildFixture();
    selectionRange = null;
    assert.strictEqual(f.illustration.openBoardFor(0), true, "没点过光标也能进框选");
    assert.strictEqual(f.boxCalls.length, 1);
    assert.strictEqual(f.boxCalls[0].action, "illustration");
    const caret = f.boxCalls[0].meta.caret;
    assert.strictEqual(caret.kind, "stem_end", "默认插入点是题干末尾");
    assert.strictEqual(caret.field, "stem");
    assert.strictEqual(caret.start, f.item.source.indexOf("题干文字") + "题干文字".length);
    assert.strictEqual(caret.end, caret.start);
    assert(!f.events.warn.some((m) => m.indexOf("先在要插入配图的位置点一下") >= 0),
      "不再提示必须先点光标");
    const ok = await f.illustration.insertFromCrop({
      dataUrl: "data:image/png;base64,AAAA", width: 80, height: 60,
    }, { index: 0 });
    assert.strictEqual(ok, true, "meta.caret 缺失时 insertFromCrop 也默认题干末尾");
    assert(f.item.source.indexOf("题干文字\n![](/static/uploads/new_1.png)\n") >= 0,
      "图片独立行追加在题干末尾");
    assert(f.item.source.indexOf("\\begin{choices}") > f.item.source.indexOf("new_1.png"),
      "题干末尾仍在 choices 之前");
  }

  // 2. 渲染栏点过光标：按用户口径「渲染栏追加到题干的末尾」，不插在渲染光标中间。
  {
    const f = buildFixture();
    clickRender(f.domBits, f.domBits.stemText, {
      startContainer: f.domBits.stemText, startOffset: 2,
      endContainer: f.domBits.stemText, endOffset: 2,
    });
    const mapped = f.illustration.renderCaret();
    assert(mapped && mapped.field === "stem" && mapped.index === 0, "仍记录渲染栏光标映射");
    assert.strictEqual(f.item.source.slice(mapped.start, mapped.start + 2), "文字");
    assert.strictEqual(f.illustration.openBoardFor(0), true);
    assert.strictEqual(f.boxCalls.length, 1);
    assert.strictEqual(f.boxCalls[0].action, "illustration", "普通添加配图走 illustration 框选");
    const caret = f.boxCalls[0].meta.caret;
    assert.strictEqual(caret.field, "stem");
    assert.strictEqual(caret.kind, "stem_end", "渲染栏操作默认追加题干末尾");
    assert.strictEqual(caret.start, f.item.source.indexOf("题干文字") + 4);

    const ok = await f.illustration.insertFromCrop({
      dataUrl: "data:image/png;base64,AAAA", width: 120, height: 80,
    }, { caret });
    assert.strictEqual(ok, true);
    assert.strictEqual(f.events.uploads.length, 1, "框选图走现有 asset.upload 链路");
    assert.strictEqual(f.events.uploads[0].data_url, "data:image/png;base64,AAAA");
    assert(f.item.source.indexOf("题干文字\n![](/static/uploads/new_1.png)") >= 0,
      "图片独立行追加在题干末尾");
    assert.strictEqual(f.item.source.indexOf("题干\n![](/static/uploads/new_1.png)\n文字"), -1,
      "不再插在渲染光标对应的题干中间");
    assert.strictEqual(f.area.value, f.item.source, "源码栏同步更新");
    assert.strictEqual(f.item.dirty, true, "插入后标脏");
    assert(f.events.refresh.includes(0) && f.events.refreshSource.includes(0), "渲染与源码栏同步刷新");
    assert(f.events.publish >= 1 && f.events.queue >= 1, "发布选区并排队保存");
    assert.strictEqual(f.state.items.length, 1, "不新增题");
  }

  // 3. 渲染栏选项 / 解析点过光标：同样默认追加到题干末尾，而不是插到选项/解析里。
  {
    const f = buildFixture();
    clickRender(f.domBits, f.domBits.choiceText, {
      startContainer: f.domBits.choiceText, startOffset: 3,
      endContainer: f.domBits.choiceText, endOffset: 3,
    });
    assert(f.illustration.openBoardFor(0));
    const meta = f.boxCalls[0].meta;
    assert.strictEqual(meta.caret.field, "stem");
    assert.strictEqual(meta.caret.kind, "stem_end");
    await f.illustration.insertFromCrop({ dataUrl: "data:image/png;base64,AAAA" }, { caret: meta.caret });
    assert(f.item.source.indexOf("题干文字\n![](/static/uploads/new_1.png)") >= 0,
      "渲染栏选择/操作后默认追加题干末尾");
    assert(f.item.source.indexOf("  \\item 选项甲\n![](/static/uploads/new_1.png)") < 0,
      "不插进选项");

    const f2 = buildFixture();
    f2.domBits.analysisText.nodeValue = "解析第一行";
    f2.item.source = SOURCE.replace("解析正文", "解析第一行\n解析第二行");
    f2.area.value = f2.item.source;
    const line2 = makeEl("p", "ed-line");
    const line2Text = makeText("解析第二行");
    line2.appendChild(line2Text);
    f2.domBits.analysis.appendChild(line2);
    clickRender(f2.domBits, line2Text, {
      startContainer: line2Text, startOffset: 2,
      endContainer: line2Text, endOffset: 2,
    });
    assert(f2.illustration.openBoardFor(0));
    const meta2 = f2.boxCalls[0].meta;
    assert.strictEqual(meta2.caret.field, "stem");
    assert.strictEqual(meta2.caret.kind, "stem_end");
    await f2.illustration.insertFromCrop({ dataUrl: "data:image/png;base64,AAAA" }, { caret: meta2.caret });
    assert(f2.item.source.indexOf("题干文字\n![](/static/uploads/new_1.png)") >= 0,
      "渲染栏解析操作也默认题干末尾");
    assert(f2.item.source.indexOf("解析第一行\n解析\n![](/static/uploads/new_1.png)") < 0,
      "不再插进解析中间");
  }

  // 3b. 源码栏四块光标：textarea 光标 → item.source 绝对偏移；插入/替换后四块同步刷新。
  {
    // 题干：选中「文字」替换成配图（替换选区）。
    const f = buildFieldFixture();
    const stemBase = f.item.source.indexOf("题干文字");
    f.areas.stem.selectionStart = 2;
    f.areas.stem.selectionEnd = 4;
    f.areas.stem.value = "题干文字"; // textarea 值即该块正文
    fireSource(f.sourceBody, f.areas.stem, "click");
    let sc = f.illustration.sourceCaret();
    assert(sc && sc.kind === "source" && sc.field === "stem" && sc.index === 0,
      "源码题干块光标映射成 source 光标");
    assert.deepStrictEqual([sc.start, sc.end], [stemBase + 2, stemBase + 4],
      "题干选区换算成 item.source 绝对偏移");
    assert.strictEqual(f.item.source.slice(sc.start, sc.end), "文字");
    assert.strictEqual(f.illustration.openBoardFor(0), true);
    assert.strictEqual(f.boxCalls[0].meta.caret.kind, "source");
    assert.deepStrictEqual([f.boxCalls[0].meta.caret.start, f.boxCalls[0].meta.caret.end],
      [stemBase + 2, stemBase + 4]);
    const okStem = await f.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,STEM" }, { caret: f.boxCalls[0].meta.caret });
    assert.strictEqual(okStem, true);
    assert(f.item.source.indexOf("题干\n![](/static/uploads/new_1.png)\n") >= 0,
      "按源码光标替换选区插入图片");
    assert.strictEqual(f.item.source.indexOf("题干文字"), -1, "选区里的「文字」已被替换");
    assert.strictEqual(f.events.refreshSource.includes(0), true, "刷新源码栏四块");
    assert(f.events.focus.some((each) => each.info && each.info.field === "stem"),
      "插入后把光标定位到对应源码块");

    // 选项（data-pos=0）：keyup 记录光标。
    const fc = buildFieldFixture();
    const choiceBase = fc.item.source.indexOf("选项甲");
    fc.areas.choices[0].selectionStart = 2;
    fc.areas.choices[0].selectionEnd = 2;
    fireSource(fc.sourceBody, fc.areas.choices[0], "keyup");
    sc = fc.illustration.sourceCaret();
    assert(sc && sc.field === "choice" && sc.pos === 0, "选项块记住字段与 data-pos");
    assert.deepStrictEqual([sc.start, sc.end], [choiceBase + 2, choiceBase + 2]);
    assert.strictEqual(fc.illustration.openBoardFor(0), true);
    await fc.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,CHOICE" }, { caret: fc.boxCalls[0].meta.caret });
    assert(fc.item.source.indexOf("  \\item 选项\n![](/static/uploads/new_1.png)\n甲") >= 0,
      "选项块按光标偏移插入");
    assert(fc.events.focus.some((each) => each.info && each.info.field === "choice"
      && each.info.pos === 0), "选项块刷新后定位到对应选项");

    // 答案：select 记录光标到 answer 环境（不是 analysis）。
    const fa = buildFieldFixture();
    const answerBase = fa.item.source.indexOf("\nA\n") + 1;
    fa.areas.answer.selectionStart = 1;
    fa.areas.answer.selectionEnd = 1;
    fireSource(fa.sourceBody, fa.areas.answer, "select");
    sc = fa.illustration.sourceCaret();
    assert(sc && sc.field === "answer", "答案块光标字段是 answer");
    assert.deepStrictEqual([sc.start, sc.end], [answerBase + 1, answerBase + 1],
      "答案光标偏移落在 answer 环境内");
    assert(sc.start < fa.item.source.indexOf("\\end{answer}"), "没有错映射到后面的 analysis");
    assert.strictEqual(fa.illustration.openBoardFor(0), true);
    await fa.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,ANS" }, { caret: fa.boxCalls[0].meta.caret });
    assert(fa.item.source.indexOf("\nA\n![](/static/uploads/new_1.png)\n") >= 0,
      "答案块按光标偏移插入");
    assert.strictEqual(fa.item.source.indexOf("解析正文\n![]("), -1, "解析未被改动");

    // 解析：focusin 记录光标。
    const fr = buildFieldFixture();
    const analysisBase = fr.item.source.indexOf("解析正文");
    fr.areas.analysis.selectionStart = 2;
    fr.areas.analysis.selectionEnd = 2;
    fireSource(fr.sourceBody, fr.areas.analysis, "focusin");
    sc = fr.illustration.sourceCaret();
    assert(sc && sc.field === "analysis", "解析块光标字段是 analysis");
    assert.deepStrictEqual([sc.start, sc.end], [analysisBase + 2, analysisBase + 2]);
    assert.strictEqual(fr.illustration.openBoardFor(0), true);
    await fr.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,ANA" }, { caret: fr.boxCalls[0].meta.caret });
    assert(fr.item.source.indexOf("解析\n![](/static/uploads/new_1.png)\n正文") >= 0,
      "解析块按光标偏移插入");
    assert(fr.events.focus.some((each) => each.info && each.info.field === "analysis"));
  }

  // 3c. 旧 solution 格式：答案行与解析仍是两个独立块，光标分别映射到各自区间。
  {
    const LEGACY = [
      "\\begin{problem}",
      "旧题干",
      "\\end{problem}",
      "\\begin{solution}",
      "答案：C",
      "旧解析正文",
      "\\end{solution}",
      "",
    ].join("\n");
    const fa = buildFieldFixture(LEGACY);
    assert.strictEqual(fa.areas.answer.value, "C", "旧 solution 的答案块只显示 C");
    assert.strictEqual(fa.areas.analysis.value, "旧解析正文");
    const answerBase = LEGACY.indexOf("答案：C") + "答案：".length;
    fa.areas.answer.selectionStart = 1;
    fa.areas.answer.selectionEnd = 1;
    fireSource(fa.sourceBody, fa.areas.answer, "click");
    let sc = fa.illustration.sourceCaret();
    assert(sc && sc.field === "answer");
    assert.deepStrictEqual([sc.start, sc.end], [answerBase + 1, answerBase + 1],
      "旧 solution 答案光标映射到答案值之后");
    assert.strictEqual(fa.illustration.openBoardFor(0), true);
    await fa.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,LEGACYANS" }, { caret: fa.boxCalls[0].meta.caret });
    assert(fa.item.source.indexOf("答案：C\n![](/static/uploads/new_1.png)\n") >= 0,
      "旧 solution 答案行末尾插入");
    assert(fa.item.source.indexOf("旧解析正文") >= 0, "旧解析正文保留");

    const fr = buildFieldFixture(LEGACY);
    const analysisBase = LEGACY.indexOf("旧解析正文");
    fr.areas.analysis.selectionStart = 2;
    fr.areas.analysis.selectionEnd = 2;
    fireSource(fr.sourceBody, fr.areas.analysis, "input");
    sc = fr.illustration.sourceCaret();
    assert(sc && sc.field === "analysis");
    assert.deepStrictEqual([sc.start, sc.end], [analysisBase + 2, analysisBase + 2],
      "旧 solution 解析光标映射到解析正文区间");
    assert.strictEqual(fr.illustration.openBoardFor(0), true);
    await fr.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,LEGACYANA" }, { caret: fr.boxCalls[0].meta.caret });
    assert(fr.item.source.indexOf("旧解\n![](/static/uploads/new_1.png)\n析正文") >= 0,
      "旧 solution 解析正文按光标插入");
    assert(fr.item.source.indexOf("答案：C\n") >= 0, "答案行保持不变");
  }

  // 3d. 切换题目/换批次：失效的源码光标清掉；旧框选的 caret 不会插错题。
  {
    const f = buildFieldFixture();
    const stemBase = f.item.source.indexOf("题干文字");
    f.areas.stem.selectionStart = 2;
    f.areas.stem.selectionEnd = 2;
    fireSource(f.sourceBody, f.areas.stem, "click");
    assert.strictEqual(f.illustration.sourceCaret().start, stemBase + 2);
    // 切到另一题（active 变化）：光标失效，退回题干末尾。
    f.state.active = 1;
    assert.strictEqual(f.illustration.openBoardFor(0), true);
    assert.strictEqual(f.boxCalls[0].meta.caret.kind, "stem_end",
      "切换题目后原源码光标失效，默认题干末尾");
    assert.strictEqual(f.boxCalls[0].meta.caret.start, stemBase + 4);
    assert.strictEqual(f.illustration.sourceCaret(), null, "旧源码光标已清掉");
    await f.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,SWITCH" }, { caret: f.boxCalls[0].meta.caret });
    assert(f.item.source.indexOf("题干文字\n![](/static/uploads/new_1.png)") >= 0,
      "切换题目后按题干末尾插入");

    // 换批次：已打开的框选携带的旧 caret 作废，不往新批次题目里乱插。
    const f2 = buildFieldFixture();
    f2.areas.stem.selectionStart = 2;
    f2.areas.stem.selectionEnd = 2;
    fireSource(f2.sourceBody, f2.areas.stem, "click");
    f2.illustration.openBoardFor(0);
    const staleCaret = f2.boxCalls[0].meta.caret;
    assert.strictEqual(staleCaret.kind, "source");
    const before = f2.item.source;
    f2.state.batchId = "B-2";
    const inserted = await f2.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,STALE" }, { caret: staleCaret });
    assert.strictEqual(inserted, false, "换批次后旧框选不插入");
    assert.strictEqual(f2.item.source, before, "源码保持不变");
    assert(f2.events.warn.some((m) => m.indexOf("批次已切换") >= 0), "提示批次已切换");
    // 新批次重新点源码光标再插入，按新的光标位置走。
    f2.state.batchId = "B-2";
    f2.areas.stem.selectionStart = 2;
    f2.areas.stem.selectionEnd = 2;
    fireSource(f2.sourceBody, f2.areas.stem, "click");
    assert.strictEqual(f2.illustration.openBoardFor(0), true);
    assert.strictEqual(f2.boxCalls[f2.boxCalls.length - 1].meta.caret.kind, "source");
    await f2.illustration.insertFromCrop(
      { dataUrl: "data:image/png;base64,FRESH" }, { caret: f2.boxCalls[f2.boxCalls.length - 1].meta.caret });
    assert(f2.item.source.indexOf("题干\n![](/static/uploads/new_1.png)\n文字") >= 0,
      "新批次新光标正常运行");
  }

  // 4. 正文配图【重新切图】：不要求光标 → 浮窗进入 recrop → 确认后原地替换旧引用。
  {
    const f = buildFixture();
    f.item.source = SOURCE.replace("题干文字", "题干文字\n![](/static/uploads/old.png)");
    f.item.question.stem = "题干文字\n![](/static/uploads/old.png)";
    selectionRange = null;
    const opened = f.illustration.openReplaceBoard(f.item, 0, {
      field: "stem", optionKey: "", uri: "/static/uploads/old.png", imageId: "img_old",
    });
    assert.strictEqual(opened, true, "重新切图不要求光标即可打开框选");
    assert.strictEqual(f.boxCalls[0].action, "recrop");
    assert.strictEqual(f.boxCalls[0].meta.replace.uri, "/static/uploads/old.png");
    const ok = await f.illustration.replaceFromCrop({
      dataUrl: "data:image/png;base64,BBBB",
    }, { replace: f.boxCalls[0].meta.replace });
    assert.strictEqual(ok, true);
    assert.strictEqual(f.item.source.indexOf("/static/uploads/old.png"), -1, "旧图引用被替换");
    assert(f.item.source.indexOf("![](/static/uploads/new_1.png)") >= 0, "原位换成新图");
    assert.strictEqual(f.item.question.images.length, 1, "不新增图片条目");
    assert.strictEqual(f.item.question.images[0].id, "img_old", "保持同一图片 id/位置");
    assert.strictEqual(f.item.question.images[0].uri, "/static/uploads/new_1.png");
    assert.strictEqual(f.state.items.length, 1, "不新增题");
    assert.strictEqual(f.item.dirty, true, "替换后标脏");
  }

  console.log("ok - 添加配图（源码栏四块光标/渲染栏默认题干末尾 + 原卷浮窗框选）与正文配图重新切图");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
