/**
 * 【添加配图】/ 正文配图【重新切图】走原卷浮窗框选回归。
 *
 *   node tests/test_editor_illustration_box.js
 *
 * 钉住：
 *  1) 没在渲染栏题干/选项/解析点过光标 → 只提示“先在要插入配图的位置点一下”，不开框选；
 *  2) 有光标 → 原卷浮窗进入框选（illustration），确认裁图后上传资产并把 Markdown 图片
 *     插入到渲染栏光标对应的源码字段位置，源码/渲染同步、标脏；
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

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

async function main() {
  // 1. 没有渲染栏光标：提示先点一下，不开框选、不上传、不改源码。
  {
    const f = buildFixture();
    selectionRange = null;
    assert.strictEqual(f.illustration.openBoardFor(0), false, "没光标不进框选");
    assert.strictEqual(f.boxCalls.length, 0, "没光标不打开框选模式");
    assert(f.events.warn.some((m) => m.indexOf("先在要插入配图的位置点一下") >= 0),
      "提示先在要插入配图的位置点一下");
    assert.strictEqual(f.item.source, SOURCE, "源码不动");
  }

  // 2. 题干有光标 → 浮窗框选 → 上传 → 按光标位置插入 Markdown 图片引用。
  {
    const f = buildFixture();
    clickRender(f.domBits, f.domBits.stemText, {
      startContainer: f.domBits.stemText, startOffset: 2,
      endContainer: f.domBits.stemText, endOffset: 2,
    });
    const caret = f.illustration.renderCaret();
    assert(caret && caret.field === "stem" && caret.index === 0, "记住渲染栏题干光标");
    assert.strictEqual(f.item.source.slice(caret.start, caret.start + 2), "文字",
      "光标映射到「题干」之后的源码偏移");
    assert.strictEqual(f.illustration.openBoardFor(0), true);
    assert.strictEqual(f.boxCalls.length, 1);
    assert.strictEqual(f.boxCalls[0].action, "illustration", "普通添加配图走 illustration 框选");
    assert.strictEqual(f.boxCalls[0].meta.caret.start, caret.start);

    const ok = await f.illustration.insertFromCrop({
      dataUrl: "data:image/png;base64,AAAA", width: 120, height: 80,
    }, { caret: f.boxCalls[0].meta.caret });
    assert.strictEqual(ok, true);
    assert.strictEqual(f.events.uploads.length, 1, "框选图走现有 asset.upload 链路");
    assert.strictEqual(f.events.uploads[0].data_url, "data:image/png;base64,AAAA");
    assert(f.item.source.indexOf("题干\n![](/static/uploads/new_1.png)\n文字") >= 0,
      "图片引用插在题干光标对应的源码位置");
    assert.strictEqual(f.area.value, f.item.source, "源码栏同步更新");
    assert.strictEqual(f.item.dirty, true, "插入后标脏");
    assert(f.events.refresh.includes(0) && f.events.refreshSource.includes(0), "渲染与源码栏同步刷新");
    assert(f.events.publish >= 1 && f.events.queue >= 1, "发布选区并排队保存");
    assert.strictEqual(f.state.items.length, 1, "不新增题");
  }

  // 3. 选项 / 解析光标同样按位置插入（不区分字段）。
  {
    const f = buildFixture();
    clickRender(f.domBits, f.domBits.choiceText, {
      startContainer: f.domBits.choiceText, startOffset: 3,
      endContainer: f.domBits.choiceText, endOffset: 3,
    });
    assert(f.illustration.openBoardFor(0));
    const meta = f.boxCalls[0].meta;
    assert.strictEqual(meta.caret.field, "choice");
    await f.illustration.insertFromCrop({ dataUrl: "data:image/png;base64,AAAA" }, { caret: meta.caret });
    assert(f.item.source.indexOf("  \\item 选项甲\n![](/static/uploads/new_1.png)\n") >= 0,
      "选项光标处插入图片引用");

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
    assert.strictEqual(meta2.caret.field, "analysis");
    await f2.illustration.insertFromCrop({ dataUrl: "data:image/png;base64,AAAA" }, { caret: meta2.caret });
    assert(f2.item.source.indexOf("解析第一行\n解析\n![](/static/uploads/new_1.png)\n第二行") >= 0,
      "多行解析按行首偏移插入，不把标题带入偏移");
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

  console.log("ok - 添加配图（渲染栏光标 + 原卷浮窗框选）与正文配图重新切图");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
