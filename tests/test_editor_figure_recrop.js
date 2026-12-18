/**
 * 整题裁图【重新切题】下线回归 + 正文配图【重新切图】改走原卷浮窗。
 *
 *   node tests/test_editor_figure_recrop.js
 *
 * 自动切题彻底关闭后：
 *  1) 渲染栏不再显示整题对照图，旧的整题裁图重切通道不再被调用；
 *  2) 正文内配图工具条的【重新切图】仍保留，但改为打开原卷浮窗框选，确认后原地替换
 *     该图片引用（同题、同位置、同一 id，不新增题/图）。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");
global.window = global;

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}
function makeText(value) {
  return { nodeType: 3, nodeValue: String(value), textContent: String(value), childNodes: [], parentNode: null };
}
function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    listeners: {},
    style: {},
    value: "",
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
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    removeAttribute(k) { delete this.attrs[k]; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    contains(candidate) {
      let cur = candidate;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    },
    closest(selector) {
      const parts = String(selector).trim().split(".");
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (parts[0] && cur.tagName === parts[0].toUpperCase()
            && parts.slice(1).every((name) => hasClass(cur, name))) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    focus() {},
    setSelectionRange() {},
    querySelector() { return null; },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) { if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name; },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/).filter((p) => p && p !== name).join(" ");
    },
  };
  return node;
}

global.document = {
  body: makeEl("body"),
  activeElement: null,
  createElement: (tag) => makeEl(tag),
  createTextNode: (text) => makeText(text),
  getElementById() { return null; },
  getSelection() { return { rangeCount: 0 }; },
  addEventListener() {},
  removeEventListener() {},
  contains() { return true; },
};
global.addEventListener = function () {};

new Function("window", fs.readFileSync(
  path.join(DIST, "core_exam_source.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(DIST, "core_ai_fields.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(DIST, "ui_illustration.js"), "utf8"))(global);

const fields = global.JzoEditorAiFields.create({ coreState: { DEV_NS: "dev", FIELD_MAX: 20000 } });
const OLD = "/static/uploads/old_fig.png";
const SOURCE = "\\begin{question}\n题干\n" + OLD + "\n\\end{question}\n\n\\begin{analysis}\n解析\n\\end{analysis}\n";

async function main() {
  const item = {
    source: SOURCE,
    question: {
      stem: "题干\n" + OLD,
      solution: "解析",
      images: [{ id: "img_fig_1", role: "stem", uri: OLD }],
    },
    parsed: null,
    dirty: false,
  };
  const state = { items: [item], active: 0, ai: { busy: false }, batchId: "B-1" };
  const boxCalls = [];
  const uploads = [];
  const viewer = {
    enterBoxMode(action, meta) { boxCalls.push({ action, meta }); return true; },
    boxMode() { return boxCalls.length ? boxCalls[boxCalls.length - 1].action : ""; },
    cancelBoxMode() {},
  };
  const illustration = global.JzoEditorIllustration.create({
    coreState: { state },
    el: makeEl,
    document: global.document,
    window: global,
    hostCall(method, payload) {
      if (method === "asset.upload") {
        uploads.push(payload);
        return Promise.resolve({ uri: "/static/uploads/new_fig.png" });
      }
      return Promise.resolve({});
    },
    dock() {},
    dockWarn() {},
    errorDetail: (e) => String((e && e.message) || e),
    fieldRanges: fields.fieldRanges,
    growTextarea() {},
    renderBodyEl: makeEl("div", "ed-pane-body"),
    sourceBodyEl: makeEl("div", "ed-pane-body"),
    markDirty() { item.dirty = true; },
    refreshRow() {},
    refreshSourceCell() {},
    publishSelectionSoon() {},
    queueWorklistSave() {},
    originViewer: () => viewer,
  });

  // 不要求光标：正文配图工具条点【重新切图】直接进入原卷浮窗 recrop 框选。
  const opened = illustration.openReplaceBoard(item, 0, {
    field: "stem", optionKey: "", uri: OLD, imageId: "img_fig_1",
  });
  assert.strictEqual(opened, true);
  assert.strictEqual(boxCalls.length, 1);
  assert.strictEqual(boxCalls[0].action, "recrop", "正文配图重新切图走原卷浮窗框选");
  assert.strictEqual(boxCalls[0].meta.replace.uri, OLD);
  assert.strictEqual(boxCalls[0].meta.replace.imageId, "img_fig_1");

  const ok = await illustration.replaceFromCrop({
    dataUrl: "data:image/png;base64,NEW",
  }, { replace: boxCalls[0].meta.replace });
  assert.strictEqual(ok, true);
  assert.strictEqual(uploads.length, 1);
  assert.strictEqual(item.source.indexOf(OLD), -1, "源码旧图地址被替换");
  assert(item.source.indexOf("/static/uploads/new_fig.png") >= 0);
  assert.strictEqual(item.question.stem.indexOf(OLD), -1);
  assert.strictEqual(item.question.images.length, 1, "不新增图片");
  assert.strictEqual(item.question.images[0].id, "img_fig_1", "保持同一图片 id/位置");
  assert.strictEqual(item.question.images[0].uri, "/static/uploads/new_fig.png");
  assert.strictEqual(state.items.length, 1, "不新增题");
  assert.strictEqual(item.dirty, true);

  // 静态检查：整题裁图入口不在渲染链路上。
  const columns = fs.readFileSync(path.join(DIST, "ui_columns.js"), "utf8");
  assert(columns.indexOf("ed-q-recrop-btn") < 0 && columns.indexOf("decorateFigure") < 0);
  assert(!/el\("figure",\s*"ed-q-image"\)/.test(columns), "整题对照图不再渲染");

  console.log("ok - 整题裁图重新切题入口已下线；正文配图重新切图走原卷浮窗原地替换");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
