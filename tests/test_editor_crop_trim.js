/**
 * 渲染栏整题裁图原地裁边回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_crop_trim.js
 *
 * 钉住：整题裁图点一下浮出八向裁边框；拖边/角只往里收；松手后按新框重切
 * （updatePageRegion）并把新坐标写回页框（pending.set_pages）；Esc/点外面收起；
 * AI 忙时不出框；没有单页页框坐标的题不接裁边；模块已接进三栏。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
global.window = global;

function makeText(value) {
  return { nodeType: 3, nodeValue: String(value), textContent: String(value), childNodes: [] };
}

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function matchClass(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  const parts = String(selector).trim().split(".");
  if (parts[0] && node.tagName !== parts[0].toUpperCase()) return false;
  for (let i = 1; i < parts.length; i += 1) {
    if (!hasClass(node, parts[i])) return false;
  }
  return true;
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
    textContent: text == null ? "" : String(text),
    appendChild(child) {
      if (child.parentNode && child.parentNode.removeChild) {
        child.parentNode.removeChild(child);
      }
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
      let node = candidate;
      while (node) {
        if (node === this) return true;
        node = node.parentNode;
      }
      return false;
    },
    closest(selector) {
      let node = this;
      while (node && node.nodeType === 1) {
        if (matchClass(node, selector)) return node;
        node = node.parentNode;
      }
      return null;
    },
    getBoundingClientRect() {
      if (hasClass(this, "ed-crop-trim")) {
        return { left: 10, right: 210, top: 20, bottom: 420, width: 200, height: 400 };
      }
      if (this.tagName === "IMG") {
        return { left: 14, right: 214, top: 24, bottom: 424, width: 200, height: 400 };
      }
      return { left: 0, right: 600, top: 0, bottom: 500, width: 600, height: 500 };
    },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) {
      if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name;
    },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/)
        .filter((part) => part && part !== name).join(" ");
    },
  };
  return node;
}

function makeHost() {
  const documentListeners = {};
  const windowListeners = {};
  const doc = {
    body: makeEl("body"),
    activeElement: null,
    createElement: (tag) => makeEl(tag),
    addEventListener(type, handler) {
      (documentListeners[type] = documentListeners[type] || []).push(handler);
    },
  };
  const win = {
    addEventListener(type, handler) {
      (windowListeners[type] = windowListeners[type] || []).push(handler);
    },
  };
  return { doc, win, documentListeners, windowListeners };
}

function fire(target, type, extra) {
  const event = Object.assign({
    type,
    target,
    prevented: false,
    stopped: false,
    preventDefault() { this.prevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra || {});
  let node = target;
  while (node) {
    const list = (node.listeners && node.listeners[type]) || [];
    for (const handler of list) handler(event);
    if (event.stopped) break;
    node = node.parentNode;
  }
  return event;
}

function fireListeners(map, type, target, extra) {
  const event = Object.assign({
    type,
    target,
    prevented: false,
    stopped: false,
    preventDefault() { this.prevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra || {});
  for (const handler of map[type] || []) handler(event);
  return event;
}

function walk(node, visit) {
  visit(node);
  (node.childNodes || []).forEach((child) => walk(child, visit));
}

function find(node, test) {
  let found = null;
  walk(node, (each) => { if (!found && test(each)) found = each; });
  return found;
}

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_crop_trim.js"), "utf8"))(global);

function fixture(overrides) {
  const host = makeHost();
  const state = {
    batchId: "B-019",
    ai: { busy: false },
    pageImages: [{
      name: "p1.png", uri: "/static/pending/p1.png", page: 1,
      width: 1000, height: 1400,
      regions: [{
        no: 19, x: 100, y: 200, w: 800, h: 1000,
        label: "19.", text: "19.", pending_id: "p_19"
      }],
    }],
  };
  const events = [];
  const item = { pendingId: "p_19" };
  const figure = makeEl("figure", "ed-q-image");
  const img = makeEl("img");
  figure.appendChild(img);
  const tools = global.JzoEditorCropTrim.create(Object.assign({
    el: makeEl,
    coreState: { state },
    hostCall(method, payload) {
      events.push({ method, payload });
      if (method === "pending.set_pages") return Promise.resolve({ page_images: payload.page_images });
      return Promise.resolve({});
    },
    toast(message) { events.push({ toast: message }); },
    dockWarn(message) { events.push({ warn: message }); },
    document: host.doc,
    window: host.win,
    updatePageRegion(target, region, info) {
      events.push({ update: true, target, region, info });
      return Promise.resolve({});
    },
  }, overrides || {}));
  tools.decorateFigure(figure, img, item, 0);
  return { tools, state, item, figure, img, host, events };
}

async function main() {
  // 1. 点裁图浮出八向裁边框，不直接改任何东西；Esc 收起。
  {
    const { state, figure, img, host, events } = fixture();
    assert.strictEqual(img.getAttribute("data-crop-trim"), "1", "可裁的整题图要带裁边标记");
    assert(img.title.indexOf("调整切图范围") >= 0, "要有悬停提示");
    const click = fire(img, "click");
    assert(click.prevented && click.stopped, "点图要拦掉默认与冒泡");
    const overlay = find(figure, (node) => hasClass(node, "ed-crop-trim"));
    assert(overlay, "点一下裁图必须浮出裁边框");
    assert(hasClass(figure, "is-trimming"));
    const handles = [];
    walk(overlay, (node) => {
      if (hasClass(node, "ed-crop-trim-handle")) handles.push(node.getAttribute("data-handle"));
    });
    assert.deepStrictEqual(handles, ["nw", "n", "ne", "e", "se", "s", "sw", "w"],
      "八向手柄必须齐全");
    assert.strictEqual(events.filter((each) => each.update).length, 0, "浮框阶段不许重切");
    assert.strictEqual(state.pageImages[0].regions[0].h, 1000);

    // 点外面收起，不重切。
    fireListeners(host.documentListeners, "mousedown", makeEl("div", "elsewhere"));
    assert.strictEqual(find(figure, (node) => hasClass(node, "ed-crop-trim")), null,
      "点外面必须收起裁边框");
    assert.strictEqual(events.filter((each) => each.update).length, 0);

    // 再点开，Esc 收起。
    fire(img, "click");
    assert(find(figure, (node) => hasClass(node, "ed-crop-trim")));
    fireListeners(host.documentListeners, "keydown", makeEl("div"), { key: "Escape" });
    assert.strictEqual(find(figure, (node) => hasClass(node, "ed-crop-trim")), null,
      "Esc 必须收起裁边框");
  }

  // 2. 拖下边向上收 25%：只改高度，松手后重切并把新坐标写回页框。
  {
    const { state, figure, img, host, events } = fixture();
    fire(img, "click");
    const handle = find(figure, (node) =>
      hasClass(node, "ed-crop-trim-handle") && node.getAttribute("data-handle") === "s");
    fire(handle, "pointerdown", { clientX: 100, clientY: 420, button: 0 });
    fireListeners(host.windowListeners, "pointermove", makeEl("div"),
      { clientX: 100, clientY: 320 });
    const box = find(figure, (node) => hasClass(node, "ed-crop-trim-box"));
    assert.strictEqual(box.style.height, "75%", "拖动时裁边框实时缩小");
    fireListeners(host.windowListeners, "pointerup", makeEl("div"),
      { clientX: 100, clientY: 320 });
    await flush();
    const updates = events.filter((each) => each.update);
    assert.strictEqual(updates.length, 1, "松手只重切一次");
    assert.deepStrictEqual(updates[0].region, { x: 100, y: 200, w: 800, h: 750 },
      "下边上收 25% → h 1000→750，y/x 不动");
    assert.deepStrictEqual(updates[0].info, { page: 1 });
    const setPages = events.filter((each) => each.method === "pending.set_pages");
    assert.strictEqual(setPages.length, 1, "必须把新页框写回批次");
    assert.strictEqual(setPages[0].payload.batch_id, "B-019");
    const savedRegion = setPages[0].payload.page_images[0].regions[0];
    assert.strictEqual(savedRegion.h, 750, "写回的页框高度是 750");
    assert.strictEqual(savedRegion.w, 800);
    assert.strictEqual(savedRegion.pending_id, "p_19", "页框仍绑着同一道待审题");
    assert.strictEqual(state.pageImages[0].regions[0].h, 750, "本地页框同步更新");
    assert.strictEqual(find(figure, (node) => hasClass(node, "ed-crop-trim")), null,
      "提交完成后裁边框收起");
    assert(!hasClass(figure, "is-trimming"));
  }

  // 3. 拖左边向右收 10%：x 增大、w 缩小；拖上边/角同理。
  {
    const { figure, img, host, events } = fixture();
    fire(img, "click");
    const handle = find(figure, (node) =>
      hasClass(node, "ed-crop-trim-handle") && node.getAttribute("data-handle") === "w");
    fire(handle, "pointerdown", { clientX: 10, clientY: 200, button: 0 });
    fireListeners(host.windowListeners, "pointermove", makeEl("div"),
      { clientX: 30, clientY: 200 });
    fireListeners(host.windowListeners, "pointerup", makeEl("div"),
      { clientX: 30, clientY: 200 });
    await flush();
    const update = events.filter((each) => each.update)[0];
    assert.deepStrictEqual(update.region, { x: 180, y: 200, w: 720, h: 1000 },
      "左边右收 10% → x 100→180，w 800→720");
  }

  // 4. 拖右下角：宽高一起变。
  {
    const { figure, img, host, events } = fixture();
    fire(img, "click");
    const handle = find(figure, (node) =>
      hasClass(node, "ed-crop-trim-handle") && node.getAttribute("data-handle") === "nw");
    fire(handle, "pointerdown", { clientX: 10, clientY: 20, button: 0 });
    fireListeners(host.windowListeners, "pointermove", makeEl("div"),
      { clientX: 30, clientY: 60 });
    fireListeners(host.windowListeners, "pointerup", makeEl("div"),
      { clientX: 30, clientY: 60 });
    await flush();
    const update = events.filter((each) => each.update)[0];
    assert.deepStrictEqual(update.region, { x: 180, y: 300, w: 720, h: 900 },
      "左上角右移 10%、下移 10% → x+80 y+100 w-80 h-100");
  }

  // 5. 没有拖动就松手：不重切不改页框。
  {
    const { figure, img, host, events } = fixture();
    fire(img, "click");
    const handle = find(figure, (node) =>
      hasClass(node, "ed-crop-trim-handle") && node.getAttribute("data-handle") === "se");
    fire(handle, "pointerdown", { clientX: 200, clientY: 400, button: 0 });
    fireListeners(host.windowListeners, "pointerup", makeEl("div"),
      { clientX: 200, clientY: 400 });
    await flush();
    assert.strictEqual(events.filter((each) => each.update).length, 0);
    assert(find(figure, (node) => hasClass(node, "ed-crop-trim")), "没拖动时裁边框留在原地");
  }

  // 6. AI 忙时不出裁边框；单页页框找不到的题不接裁边。
  {
    const busy = fixture();
    busy.state.ai.busy = true;
    fire(busy.img, "click");
    assert.strictEqual(find(busy.figure, (node) => hasClass(node, "ed-crop-trim")), null);
    assert(busy.events.some((each) => String(each.toast || "").indexOf("AI 正在处理") === 0));
  }
  {
    const other = fixture();
    other.state.pageImages = [];
    const figure = makeEl("figure", "ed-q-image");
    const img = makeEl("img");
    figure.appendChild(img);
    other.tools.decorateFigure(figure, img, other.item, 0);
    assert.strictEqual(img.getAttribute("data-crop-trim"), null, "没有页框坐标就不接裁边");
    fire(img, "click");
    assert.strictEqual(find(figure, (node) => hasClass(node, "ed-crop-trim")), null);
  }

  // 7. 接线：index.html 先装模块与样式；ui_columns 调 decorateFigure；plugin.js 交 cropTrim。
  const index = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/index.html"), "utf8");
  assert(index.indexOf("crop_trim.css") >= 0, "index.html 要加载 crop_trim.css");
  assert(index.indexOf("ui_crop_trim.js") >= 0
    && index.indexOf("ui_crop_trim.js") < index.indexOf("ui_columns.js"),
  "ui_crop_trim.js 必须先于 ui_columns.js 加载");
  const columns = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_columns.js"), "utf8");
  assert(/cropTrim\.decorateFigure\(figure, picture, item, index\)/.test(columns));
  const plugin = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/plugin.js"), "utf8");
  assert(plugin.indexOf("JzoEditorCropTrim") >= 0 && /cropTrim:\s*cropTrim/.test(plugin));
  const css = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/crop_trim.css"), "utf8");
  assert(/\.ed-crop-trim\s*\{[^}]*position\s*:\s*absolute/.test(css), "裁边层必须盖在图内");

  console.log("ok - 整题裁图原地裁边：八向手柄、只往里收、重切并写回页框、Esc/点外收起");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
