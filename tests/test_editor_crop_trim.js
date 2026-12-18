/**
 * 整题裁图交互已停用回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_crop_trim.js
 *
 * 钉住：自动切题彻底关闭后，旧 ui_crop_trim 不再给整题图挂【重新切题】浮钮、
 * 不再进入八向原地裁边；index.html 不再加载 crop_trim；正文内配图的重新切图
 * 改走原卷浮窗框选（另见 test_editor_illustration_box.js）。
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

function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    listeners: {},
    textContent: text == null ? "" : String(text),
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    removeAttribute(k) { delete this.attrs[k]; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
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

function fire(target, type) {
  let node = target;
  const event = { type, target, prevented: false, stopped: false,
    preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; } };
  while (node) {
    for (const handler of ((node.listeners && node.listeners[type]) || []).slice()) handler(event);
    node = node.parentNode;
  }
  return event;
}

function walk(node, out) {
  const list = out || [];
  list.push(node);
  (node.childNodes || []).forEach((child) => walk(child, list));
  return list;
}

new Function("window", fs.readFileSync(path.join(DIST, "ui_crop_trim.js"), "utf8"))(global);

function main() {
  const tools = global.JzoEditorCropTrim.create({ el: makeEl });
  const figure = makeEl("figure", "ed-q-image");
  const img = makeEl("img");
  figure.appendChild(img);
  const item = { pendingId: "p_19" };

  assert.strictEqual(tools.decorateFigure(figure, img, item, 0), figure, "decorateFigure 仅原样返回");
  fire(img, "click");
  fire(img, "dblclick");
  const nodes = walk(figure);
  assert.strictEqual(nodes.some((n) => hasClass(n, "ed-q-recrop-btn")), false,
    "不再出现整题图右下角【重新切题】浮钮");
  assert.strictEqual(nodes.some((n) => hasClass(n, "ed-crop-trim")), false,
    "双击不再进入八向原地裁边");
  assert.strictEqual(img.getAttribute("data-crop-trim"), null);
  assert.strictEqual(tools.boardOpen(), false, "旧重新切题画板已停用");
  assert.strictEqual(tools.openBoard(), false, "openBoard 直接返回 false");
  assert.deepStrictEqual(tools.recropSources(), [], "不再提供重新切题页源");

  const index = fs.readFileSync(path.join(DIST, "index.html"), "utf8");
  assert(index.indexOf("crop_trim.css") < 0 && index.indexOf("ui_crop_trim.js") < 0,
    "index.html 不再加载旧整题裁图模块与样式");
  const columns = fs.readFileSync(path.join(DIST, "ui_columns.js"), "utf8");
  assert(columns.indexOf("cropTrim") < 0 && columns.indexOf("decorateFigure") < 0,
    "ui_columns 不再挂整题裁图交互");
  const plugin = fs.readFileSync(path.join(DIST, "plugin.js"), "utf8");
  assert(plugin.indexOf("JzoEditorCropTrim") < 0 && plugin.indexOf("cropTrim") < 0,
    "plugin.js 不再创建/接线旧整题裁图模块");

  console.log("ok - 旧整题裁图【重新切题】浮钮与八向裁边已停用，正文配图重新切图走原卷浮窗");
}

main();
