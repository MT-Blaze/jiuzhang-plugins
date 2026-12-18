/**
 * 原卷浮窗回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_origin_viewer.js
 *
 * 钉住：
 *  1) 进入批次默认显示：全屏透明无边画布（无矩形浮板/黑条/标题/拖高把手）；
 *  2) 缩放/平移全局共用一份记忆（跨批次保持位置与缩放）；隐藏不销毁状态，再显示恢复原状；
 *  3) 默认浏览：手形平移无边界（可拖出屏幕再拖回），Ctrl+滚轮以整个蒙版中心缩放（20%–600%）；
 *  4) 工具条只有三颗入口：新增切题 / AI识题 / 截图解析；无当前题时仅新增切题可用；
 *  5) 只有入口按钮才进入框选模式；拖框、双击/确认执行动作并退出，Esc 取消；
 *     像素坐标按页图缩放换算；滚过页底自然进入下一页；借宿主 stage.portal 覆盖工作台/辅助栏。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
global.window = global;
global.addEventListener = function () {};
global.innerWidth = 1200;
global.innerHeight = 800;

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
}

function makeText(value) {
  return {
    nodeType: 3,
    nodeValue: String(value),
    textContent: String(value),
    childNodes: [],
    parentNode: null,
  };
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
    hidden: false,
    disabled: false,
    value: "",
    src: "",
    alt: "",
    title: "",
    tabIndex: 0,
    scrollTop: 0,
    scrollLeft: 0,
    _text: text == null ? "" : String(text),
    get textContent() {
      if (this.childNodes.length) return this.childNodes.map((child) => child.textContent || "").join("");
      return this._text;
    },
    set textContent(value) {
      this._text = String(value == null ? "" : value);
      this.childNodes.forEach((child) => { child.parentNode = null; });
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
    replaceChild(next, old) {
      const at = this.childNodes.indexOf(old);
      if (at >= 0) {
        this.childNodes[at] = next;
        next.parentNode = this;
        old.parentNode = null;
      }
      return old;
    },
    insertBefore(child, before) {
      const at = before ? this.childNodes.indexOf(before) : -1;
      if (at >= 0) {
        this.childNodes.splice(at, 0, child);
        child.parentNode = this;
      } else {
        this.appendChild(child);
      }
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
    removeEventListener(type, handler) {
      const list = this.listeners[type];
      if (!list) return;
      const at = list.indexOf(handler);
      if (at >= 0) list.splice(at, 1);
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
      const parts = String(selector).trim().split(",");
      let cursor = this;
      while (cursor && cursor.nodeType === 1) {
        for (const raw of parts) {
          const one = raw.trim();
          const classes = one.split(".").filter(Boolean);
          if (classes.length && classes[0] !== "button" && classes[0] !== "input"
              && classes[0] !== "select" && classes[0] !== "textarea") {
            continue;
          }
          if (one.charAt(0) === "." && classes.every((name) => hasClass(cursor, name))) return cursor;
          if (classes.length && cursor.tagName === classes[0].toUpperCase()) return cursor;
        }
        cursor = cursor.parentNode;
      }
      return null;
    },
    focus() { global.document.activeElement = node; },
    setPointerCapture() {},
    releasePointerCapture() {},
    getBoundingClientRect() {
      if (hasClass(this, "ed-pane-source")) {
        return { left: 20, top: 30, width: 500, height: 800, right: 520, bottom: 830 };
      }
      if (hasClass(this, "ed-origin-board") || hasClass(this, "ed-origin-viewport")) {
        const width = Number(global.innerWidth) || 1200;
        const height = Number(global.innerHeight) || 800;
        return { left: 0, top: 0, width, height, right: width, bottom: height };
      }
      if (hasClass(this, "ed-origin-page")) {
        const width = parseFloat(this.style.width) || 1184;
        const height = parseFloat(this.style.height) || 1658;
        const index = Number(this.getAttribute("data-page-index")) || 0;
        return { left: 8, top: index * height, width, height, right: 8 + width, bottom: index * height + height };
      }
      if (hasClass(this, "ed-origin-pages")) {
        let maxW = 0, totalH = 0;
        const pages = findAll(this, (n) => hasClass(n, "ed-origin-page"));
        pages.forEach((p) => {
          maxW = Math.max(maxW, parseFloat(p.style.width) || 1184);
          totalH += parseFloat(p.style.height) || 1658;
        });
        const m = /translate3d\(([-\d.]+)px,\s*([-\d.]+)px/.exec(String(this.style.transform || ""));
        const left = m ? parseFloat(m[1]) : 8, top = m ? parseFloat(m[2]) : 0;
        return { left, top, width: maxW, height: totalH, right: left + maxW, bottom: top + totalH };
      }
      if (hasClass(this, "ed-origin-box-layer")) {
        const page = this.parentNode;
        if (page && page.getBoundingClientRect) {
          const rect = page.getBoundingClientRect();
          return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
        }
      }
      return { left: 0, top: 0, width: 800, height: 600, right: 800, bottom: 600 };
    },
  };
  node.classList = {
    contains(name) { return hasClass(node, name); },
    add(name) { if (!hasClass(node, name)) node.className = (node.className ? node.className + " " : "") + name; },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/)
        .filter((part) => part && part !== name).join(" ");
    },
    toggle(name, force) {
      const on = force === undefined ? !hasClass(node, name) : Boolean(force);
      if (on) this.add(name); else this.remove(name);
      return on;
    },
  };
  if (tag === "img") {
    node.naturalWidth = 0;
    node.naturalHeight = 0;
  }
  return node;
}

const docListeners = {};
const winListeners = {};
const sourcePane = makeEl("section", "ed-pane-source");
const body = makeEl("body");
const documentElement = makeEl("html");
documentElement.style.setProperty = function (name, value) { this[name] = value; };
documentElement.style.removeProperty = function (name) { delete this[name]; };
global.document = {
  documentElement,
  head: makeEl("head"),
  body,
  activeElement: null,
  createElement: (tag) => makeEl(tag),
  getElementById(id) {
    if (id === "edPaneSource") return sourcePane;
    return null;
  },
  addEventListener(type, handler) { (docListeners[type] = docListeners[type] || []).push(handler); },
  removeEventListener(type, handler) {
    const list = docListeners[type];
    const at = list ? list.indexOf(handler) : -1;
    if (at >= 0) list.splice(at, 1);
  },
  contains(node) { return Boolean(node); },
};
const fakeWin = {
  innerWidth: 1200,
  innerHeight: 800,
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout() {},
  getComputedStyle() { return { lineHeight: "18px", columnGap: "28px" }; },
  addEventListener(type, handler) { (winListeners[type] = winListeners[type] || []).push(handler); },
  removeEventListener(type, handler) {
    const list = winListeners[type];
    const at = list ? list.indexOf(handler) : -1;
    if (at >= 0) list.splice(at, 1);
  },
};

function fire(target, type, extra) {
  const event = Object.assign({
    type, target, button: 0, clientX: 0, clientY: 0, deltaY: 0, deltaX: 0, deltaMode: 0,
    prevented: false, stopped: false,
    preventDefault() { this.prevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra || {});
  let node = target;
  while (node) {
    const list = (node.listeners && node.listeners[type]) || [];
    for (const handler of list.slice()) handler(event);
    if (event.stopped) break;
    node = node.parentNode;
  }
  return event;
}

function fireWin(type, target, extra) {
  const event = Object.assign({
    type, target, button: 0, clientX: 0, clientY: 0,
    prevented: false, stopped: false,
    preventDefault() { this.prevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra || {});
  for (const handler of (winListeners[type] || []).slice()) handler(event);
  return event;
}

function fireDoc(type, target, extra) {
  const event = Object.assign({
    type, target, prevented: false, stopped: false,
    preventDefault() { this.prevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra || {});
  for (const handler of (docListeners[type] || []).slice()) handler(event);
  return event;
}

function find(node, test) {
  if (!node) return null;
  if (test(node)) return node;
  for (const child of node.childNodes || []) {
    const hit = find(child, test);
    if (hit) return hit;
  }
  return null;
}

function findAll(node, test, out) {
  const list = out || [];
  if (!node) return list;
  if (test(node)) list.push(node);
  for (const child of node.childNodes || []) findAll(child, test, list);
  return list;
}

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/split_board_portal.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_origin_viewer_support.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_origin_viewer.js"), "utf8"))(global);

function makeState(overrides) {
  return Object.assign({
    mode: "review",
    batchId: "B-100",
    active: 0,
    items: [{ pendingId: "p_1", question: {}, source: "" }],
    pageImages: [
      { page: 1, uri: "/static/pending/p1.png", width: 1000, height: 1400 },
      { page: 2, uri: "/static/pending/p2.png", width: 1000, height: 1400 },
      { page: 3, uri: "/static/pending/p3.png", width: 1000, height: 1400 },
    ],
    ai: { busy: false },
  }, overrides || {});
}

function makeViewer(options) {
  const opts = options || {};
  const state = opts.state || makeState();
  const events = {
    confirm: [], open: [], host: [], dock: [], warn: [], toast: [], crops: [],
  };
  const viewer = global.JzoEditorOriginViewer.create({
    coreState: { state },
    el: makeEl,
    document: global.document,
    window: fakeWin,
    hostCall(method, payload) {
      events.host.push({ method, payload });
      if (typeof opts.hostCall === "function") return opts.hostCall(method, payload);
      if (method === "stage.portal") {
        const stage = { left: 100, top: 60, width: 980, height: 700 };
        const viewport = { width: 1200, height: 800 };
        if (payload && payload.on === false) return Promise.resolve({ on: false, stage });
        if (payload && payload.preflight === true) {
          return Promise.resolve({ on: true, preflight: true, stage, viewport });
        }
        return Promise.resolve({ on: true, stage, viewport });
      }
      return Promise.resolve({});
    },
    toast(message) { events.toast.push(message); },
    dock(message) { events.dock.push(message); },
    dockWarn(message) { events.warn.push(message); },
    safeAssetUri: (value) => String(value || ""),
    sourcePaneEl: sourcePane,
    cropApi: () => ({
      loadPageBitmap(uri) {
        events.crops.push({ uri, stage: "load" });
        return Promise.resolve({ width: 1000, height: 1400 });
      },
      cropRegionToDataUrl(bitmap, region) {
        events.crops.push({ uri: null, stage: "crop", region: Object.assign({}, region) });
        return { dataUrl: "data:image/png;base64,AAAA", width: region.w, height: region.h };
      },
    }),
    onConfirm(action, crop, meta, button) {
      events.confirm.push({ action, crop, meta, button });
      return Promise.resolve(true);
    },
    onOpenChange(open) { events.open.push(open); },
  });
  return { viewer, state, events };
}

async function main() {
  // 1. 进入批次默认显示：原卷弹窗蒙版（浮动画布窗口，带上下边界与调高把手）。
  {
    const { viewer, state, events } = makeViewer();
    assert.strictEqual(viewer.isVisible(), false, "未进批次前不显示");
    viewer.enterBatch("B-100", state.pageImages);
    assert.strictEqual(viewer.isOpen(), true, "进入审核默认显示原卷浮窗");
    assert.deepStrictEqual(events.open, [true], "进入批次通知辅助栏【原卷】按钮激活");
    const root = viewer.root();
    assert(root && !root.hidden, "浮窗根节点可见");
    assert(hasClass(root, "ed-origin-viewer") && hasClass(root, "ed-origin-mask"),
      "根节点是全屏透明遮罩层（只接住蒙版内交互）");
    const board = find(root, (n) => hasClass(n, "ed-origin-board"));
    assert(board, "画布根节点存在");
    assert.strictEqual(viewer.pages().length, 3, "连续展示全部页图");
    assert.strictEqual(findAll(root, (n) => hasClass(n, "ed-origin-page")).length, 3);

    const tools = findAll(root, (n) => hasClass(n, "ed-origin-tool"));
    assert.deepStrictEqual(tools.map((n) => n.textContent), ["新增切题", "AI识题", "截图解析"],
      "工具条只放三颗入口按钮");
    assert(find(root, (n) => hasClass(n, "ed-origin-title")) === null, "「原卷」标题已移除");
    assert(find(root, (n) => hasClass(n, "ed-origin-close")) === null,
      "不再有关闭按钮（只切换显示/隐藏）");
    const hideBtn = find(root, (n) => hasClass(n, "ed-origin-min"));
    assert(hideBtn, "最小化按钮保留");
    assert(find(root, (n) => hasClass(n, "ed-origin-status")), "状态文字保留（无黑条）");
    const handles = findAll(root, (n) => hasClass(n, "ed-origin-resize"));
    assert.strictEqual(handles.length, 2, "上/下边界各一个可拖调高的把手");
    assert(find(root, (n) => n.getAttribute && n.getAttribute("data-resize") === "top"));
    assert(find(root, (n) => n.getAttribute && n.getAttribute("data-resize") === "bottom"));

    // 工具条浮在整卷纸带外接框顶部：在 pagesEl 内，跟纸带一起平移/缩放。
    const pagesEl = find(root, (n) => hasClass(n, "ed-origin-pages"));
    const head = find(root, (n) => hasClass(n, "ed-origin-head"));
    assert(head && head.parentNode === pagesEl, "表头按钮条挂在整卷纸带容器内，随纸带外接角移动");
    const headKids = head.childNodes.filter((n) => n.nodeType === 1);
    assert.strictEqual(headKids[0] && hasClass(headKids[0], "ed-origin-tools"), true,
      "左上角是三个入口按钮");
    assert.strictEqual(headKids[headKids.length - 1] === hideBtn, true, "右上角是最小化按钮");

    // portal 开通前的兜底帧：默认 820 宽浮窗居中。
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    assert.strictEqual(viewport.style.left, "190px");
    assert.strictEqual(viewport.style.width, "820px");
    const page = viewer.pages()[0];
    assert.strictEqual(page.displayWidth, 804, "默认 zoom=1 按蒙版窗口宽度 fit（820-16）");
    assert.strictEqual(pagesEl.style.transform, "translate3d(8px,0px,0)",
      "纸带在蒙版窗口内居中（基偏移 8px）");
    await flush();
    // 拿到舞台矩形（100,60,980×700）后：蒙版窗口 820×664，舞台内水平居中、上下各留 18px。
    assert.strictEqual(viewport.style.left, "180px");
    assert.strictEqual(viewport.style.top, "78px");
    assert.strictEqual(viewport.style.width, "820px");
    assert.strictEqual(viewport.style.height, "664px");
    const gripTop = find(root, (n) => n.getAttribute && n.getAttribute("data-resize") === "top");
    const gripBottom = find(root, (n) => n.getAttribute && n.getAttribute("data-resize") === "bottom");
    assert.strictEqual(gripTop.style.top, "78px");
    assert.strictEqual(gripBottom.style.top, "732px", "下边界把手贴窗口底边（78+664-10）");
  }

  // 1b. 顶层 portal 用 full:false：只露原舞台 + 原卷弹窗蒙版矩形，插件栏/辅助栏照常可见。
  {
    const portalCalls = [];
    const { viewer, state } = makeViewer({
      hostCall(method, payload) {
        if (method === "stage.portal") {
          portalCalls.push(Object.assign({}, payload));
          const stage = { left: 100, top: 60, width: 980, height: 700 };
          const viewport = { width: 1200, height: 800 };
          if (payload && payload.on === false) return Promise.resolve({ on: false, stage });
          if (payload && payload.preflight === true) {
            return Promise.resolve({ on: true, preflight: true, stage, viewport });
          }
          return Promise.resolve({ on: true, stage, viewport });
        }
        return Promise.resolve({});
      },
    });
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    assert(portalCalls.some((call) => call.on === true && call.preflight === true),
      "显示时先向宿主 preflight 取舞台矩形");
    const activeCalls = portalCalls.filter((call) => call.on === true && call.preflight !== true);
    assert(activeCalls.length > 0, "激活 portal");
    assert(activeCalls.every((call) => call.full === false),
      "只申请 full:false（宿主 clip-path 只露舞台+弹窗蒙版，插件栏/辅助栏不被 iframe 盖掉）");
    const boardCall = activeCalls[activeCalls.length - 1];
    assert(boardCall.board && boardCall.board.left === 180 && boardCall.board.top === 78
      && boardCall.board.width === 820 && boardCall.board.height === 664,
      "上报的浮层矩形＝原卷弹窗蒙版 820×664（不是整个画布栏/视口）");
    assert(document.documentElement.classList.contains("ed-sb-portal"),
      "沿用 html.ed-sb-portal 顶层 portal 钉位");
    assert(!document.documentElement.classList.contains("ed-origin-portal"),
      "不再挂全局 ed-origin-portal 覆盖 .ed-root 钉位");
    const hideBtn = find(viewer.root(), (n) => hasClass(n, "ed-origin-min"));
    fire(hideBtn, "click");
    await flush();
    assert(portalCalls.some((call) => call.on === false), "隐藏时归还 portal");
  }

  // 1c. 小手挪动的是整块弹窗蒙版：上边界/下边界一起跟着走；可拖出舞台再拖回来。
  {
    const { viewer, state, events } = makeViewer();
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    const root = viewer.root();
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    const pagesEl = find(root, (n) => hasClass(n, "ed-origin-pages"));
    const beforeTransform = pagesEl.style.transform;
    assert.strictEqual(viewport.style.left, "180px");
    assert.strictEqual(viewport.style.top, "78px");

    // 用小手向右下大幅挪动：上下边界随窗口一起走，内容本身不滚。
    fire(viewport, "pointerdown", { clientX: 200, clientY: 200 });
    fireWin("pointermove", viewport, { clientX: 1400, clientY: 1000 });
    fireWin("pointerup", viewport, { clientX: 1400, clientY: 1000 });
    assert.strictEqual(viewport.style.left, "1140px", "弹窗蒙版可拖到右侧屏幕边缘（保留 60px 可见）");
    assert.strictEqual(viewport.style.top, "760px", "弹窗蒙版可拖到下侧屏幕边缘（保留 40px 可见）");
    assert.strictEqual(pagesEl.style.transform, beforeTransform, "挪动蒙版时页带相对窗口不动");
    const gripBottom = find(root, (n) => n.getAttribute && n.getAttribute("data-resize") === "bottom");
    assert.strictEqual(gripBottom.style.top, (760 + 664 - 10) + "px", "下边界把手跟着窗口走");
    assert.deepStrictEqual(viewer.scroll(), { left: 0, top: 0 }, "小手挪动不滚动纸带");
    const portalUpdate = events.host.filter((h) => h.method === "stage.portal"
      && h.payload && h.payload.board && h.payload.board.left === 1140).pop();
    assert(portalUpdate && portalUpdate.payload.board.top === 760,
      "宿主 portal 轮廓跟着弹窗蒙版新位置同步");

    // 原路拖回来。
    fire(viewport, "pointerdown", { clientX: 500, clientY: 400 });
    fireWin("pointermove", viewport, { clientX: 300, clientY: 300 });
    fireWin("pointerup", viewport, { clientX: 300, clientY: 300 });
    assert.strictEqual(viewport.style.left, "940px");
    assert.strictEqual(viewport.style.top, "660px");

    // 拖到左上屏幕外：仍留少量可见，能再拖回来（不会重置位置）。
    fire(viewport, "pointerdown", { clientX: 300, clientY: 300 });
    fireWin("pointermove", viewport, { clientX: -1700, clientY: -1700 });
    fireWin("pointerup", viewport, { clientX: -1700, clientY: -1700 });
    assert.strictEqual(viewport.style.left, "-752px", "左侧夹在保留 60px 可见的位置");
    assert.strictEqual(viewport.style.top, "0px", "上侧夹在屏幕顶边");
    fire(viewport, "pointerdown", { clientX: 100, clientY: 100 });
    fireWin("pointermove", viewport, { clientX: 300, clientY: 250 });
    fireWin("pointerup", viewport, { clientX: 300, clientY: 250 });
    assert.strictEqual(viewport.style.left, "-552px", "拖出屏幕外还能拖回来");
    assert.strictEqual(viewport.style.top, "150px");

    // 鼠标在代码栏/渲染栏上滚轮：不经过原卷蒙版，蒙版滚动位置不变。
    const beforeColumnWheel = viewer.scroll();
    const column = makeEl("div", "ed-line");
    fire(column, "wheel", { deltaY: 500, clientX: 400, clientY: 400 });
    assert.deepStrictEqual(viewer.scroll(), beforeColumnWheel,
      "滚轮落在渲染栏/代码栏时不会滚动原卷蒙版");
  }

  // 1c2. 上/下边界把手调整蒙版高度：上边界改 top+height，下边界只改 height。
  {
    const { viewer, state } = makeViewer();
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    const root = viewer.root();
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    const topHandle = find(root, (n) => n.getAttribute && n.getAttribute("data-resize") === "top");
    const bottomHandle = find(root, (n) => n.getAttribute && n.getAttribute("data-resize") === "bottom");
    assert.strictEqual(viewport.style.top, "78px");
    assert.strictEqual(viewport.style.height, "664px");
    // 拖上边界往上 40px：top 减 40、height 加 40，底边不动。
    fire(topHandle, "pointerdown", { clientY: 78 });
    assert(hasClass(root, "is-resizing-height"));
    fireWin("pointermove", topHandle, { clientY: 38 });
    fireWin("pointerup", topHandle, { clientY: 38 });
    assert(!hasClass(root, "is-resizing-height"));
    assert.strictEqual(viewport.style.top, "38px");
    assert.strictEqual(viewport.style.height, "704px");
    assert.strictEqual(bottomHandle.style.top, (38 + 704 - 10) + "px", "底边保持不动");
    // 拖下边界往下 60px：只增高度，top 不变。
    fire(bottomHandle, "pointerdown", { clientY: 732 });
    fireWin("pointermove", bottomHandle, { clientY: 792 });
    fireWin("pointerup", bottomHandle, { clientY: 792 });
    assert.strictEqual(viewport.style.top, "38px", "拖下边界不改 top");
    assert.strictEqual(viewport.style.height, "762px", "拖下边界只增高度（限制在视口内）");
    assert.strictEqual(viewer.getRecord().frameHeight, 762, "记住调整后的蒙版高度");
    // 最小高度保护。
    fire(topHandle, "pointerdown", { clientY: 38 });
    fireWin("pointermove", topHandle, { clientY: 1000 });
    fireWin("pointerup", topHandle, { clientY: 1000 });
    assert.strictEqual(viewport.style.height, "180px", "最小高度 180px");
  }

  // 1d. 缩放：20%–600%，以整个弹窗蒙版中心为缩放中心（与鼠标位置无关）。
  {
    const { viewer, state } = makeViewer();
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    const root = viewer.root();
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    // 先用滚轮把纸带滚到非零位置，便于验证中心不动点。
    fire(viewport, "wheel", { deltaY: 200, clientX: 100, clientY: 200 });
    const beforeScroll = viewer.scroll();
    const beforeZoom = viewer.zoom();
    const frame = { width: 820, height: 664 };
    const beforeBaseLeft = (frame.width - viewer.pages()[0].displayWidth) / 2;
    const beforeBaseTop = 0;
    const px = frame.width / 2;
    const py = frame.height / 2;
    const contentX = beforeScroll.left + px - beforeBaseLeft;
    const contentY = beforeScroll.top + py - beforeBaseTop;

    // 鼠标点在左上角 (50,60)：缩放中心仍是整个弹窗蒙版中心 (410,332)。
    fire(viewport, "wheel", { ctrlKey: true, deltaY: -120, clientX: 50, clientY: 60 });
    const afterZoom = viewer.zoom();
    assert(afterZoom > beforeZoom, "Ctrl+滚轮向上放大");
    const ratio = afterZoom / beforeZoom;
    const afterBaseLeft = (frame.width - viewer.pages()[0].displayWidth) / 2;
    const afterScroll = viewer.scroll();
    assert(Math.abs(afterScroll.left - (contentX * ratio + afterBaseLeft - px)) <= 1,
      "缩放以蒙版窗口中心为不动点（横向）");
    assert(Math.abs(afterScroll.top - (contentY * ratio + 0 - py)) <= 1,
      "缩放以蒙版窗口中心为不动点（纵向）");

    // 换一个鼠标位置：相同缩放序列的结果一致（证明不吃鼠标位置）。
    const second = makeViewer();
    second.viewer.enterBatch("B-100", second.state.pageImages);
    await flush();
    const vp2 = find(second.viewer.root(), (n) => hasClass(n, "ed-origin-viewport"));
    fire(vp2, "wheel", { deltaY: 200, clientX: 100, clientY: 200 });
    fire(vp2, "wheel", { ctrlKey: true, deltaY: -120, clientX: 1100, clientY: 700 });
    assert(Math.abs(second.viewer.zoom() - afterZoom) < 1e-9, "缩放因子与滚轮事件一致");
    assert(Math.abs(second.viewer.scroll().left - afterScroll.left) <= 1
      && Math.abs(second.viewer.scroll().top - afterScroll.top) <= 1,
      "缩放结果与鼠标坐标无关（中心固定为蒙版中心）");

    // 下限 20%、上限 600%。
    for (let i = 0; i < 60; i += 1) fire(viewport, "wheel", { ctrlKey: true, deltaY: 120 });
    assert.strictEqual(viewer.zoom(), 0.2, "缩放下限 20%");
    for (let i = 0; i < 100; i += 1) fire(viewport, "wheel", { ctrlKey: true, deltaY: -120 });
    assert.strictEqual(viewer.zoom(), 6, "缩放上限 600%");
    assert(viewer.pages()[0].displayWidth > frame.width * 5, "6 倍时页宽远超蒙版窗口");
    const zoomedHead = find(root, (n) => hasClass(n, "ed-origin-head"));
    const zoomedPages = find(root, (n) => hasClass(n, "ed-origin-pages"));
    assert(zoomedHead && zoomedHead.parentNode === zoomedPages, "表头仍在纸带容器内跟随外接角");
  }

  // 2. 隐藏/显示不销毁状态：保留滚动/缩放/蒙版位置与高度，隐藏时退出框选。
  {
    const { viewer, state, events } = makeViewer();
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    const root = viewer.root();
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    viewer.setZoom(2);
    fire(viewport, "wheel", { deltaY: 150, deltaX: 100, clientX: 100, clientY: 200 });
    // 小手把蒙版挪到新位置。
    fire(viewport, "pointerdown", { clientX: 200, clientY: 200 });
    fireWin("pointermove", viewport, { clientX: 140, clientY: 150 });
    fireWin("pointerup", viewport, { clientX: 140, clientY: 150 });
    const before = viewer.scroll();
    assert(before.top === 150, "隐藏前纸带已滚动");
    const beforeFrame = { left: viewport.style.left, top: viewport.style.top,
      width: viewport.style.width, height: viewport.style.height };

    viewer.enterBoxMode("split", { index: 0 });
    assert.strictEqual(viewer.boxMode(), "split");
    const hideBtn = find(root, (n) => hasClass(n, "ed-origin-min"));
    fire(hideBtn, "click");
    assert.strictEqual(viewer.isVisible(), false, "点最小化/隐藏后浮窗不可见");
    assert.strictEqual(root.hidden, true);
    assert.strictEqual(viewer.boxMode(), "", "隐藏时退出框选模式");
    assert.strictEqual(viewer.pages().length, 3, "隐藏不销毁页图状态");
    assert.deepStrictEqual(events.open, [true, false], "隐藏与按钮状态同步");

    viewer.setOpen(true);
    await flush();
    assert.strictEqual(viewer.isVisible(), true, "再显示恢复");
    assert.strictEqual(viewer.zoom(), 2, "恢复隐藏前缩放");
    assert.deepStrictEqual(viewer.scroll(), before, "恢复隐藏前纸带滚动");
    assert.strictEqual(viewport.style.left, beforeFrame.left, "恢复隐藏前蒙版位置");
    assert.strictEqual(viewport.style.top, beforeFrame.top);
    assert.strictEqual(viewport.style.height, beforeFrame.height);
    assert.deepStrictEqual(events.open, [true, false, true], "重新显示与按钮状态同步");
  }

  // 3. 缩放/平移/蒙版位置全局共用：切到其他批次保持不变（不按批次各记各的）。
  {
    const { viewer, state } = makeViewer();
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    const root = viewer.root();
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    const pagesEl = find(root, (n) => hasClass(n, "ed-origin-pages"));
    assert(pagesEl && /translate3d\(/.test(String(pagesEl.style.transform || "")),
      "内容用内部 transform 平移，不依赖浏览器原生滚动条");
    fire(viewport, "wheel", { deltaY: 300, clientX: 100, clientY: 200 });
    assert.strictEqual(viewer.scroll().top, 300, "滚轮纵向平移");
    fire(viewport, "wheel", { deltaY: 600, clientX: 100, clientY: 200 });
    assert.strictEqual(viewer.scroll().top, 900, "继续滚过页底不截断，进入后续页");
    assert.strictEqual(viewer.getRecord().scrollTop, 900, "记住滚动位置");

    fire(viewport, "wheel", { ctrlKey: true, deltaY: -120, clientX: 100, clientY: 300 });
    assert(viewer.zoom() > 1, "Ctrl+滚轮向上放大");
    assert.strictEqual(viewer.getRecord().zoom, viewer.zoom(), "记住缩放");
    const afterZoomScroll = viewer.scroll();

    fire(viewport, "pointerdown", { clientX: 200, clientY: 200 });
    assert(hasClass(root, "is-panning"), "按下拖动时切小手抓取态 is-panning");
    fireWin("pointermove", viewport, { clientX: 140, clientY: 150 });
    fireWin("pointerup", viewport, { clientX: 140, clientY: 150 });
    assert(!hasClass(root, "is-panning"), "松手恢复 grab 小手");
    const afterPanFrame = { left: viewport.style.left, top: viewport.style.top };
    assert.strictEqual(afterPanFrame.left, "120px", "小手挪动蒙版改变窗口位置（180-60）");
    assert.strictEqual(afterPanFrame.top, "28px", "小手挪动蒙版改变窗口位置（78-50）");
    assert.strictEqual(viewer.getRecord().frameLeft, 120, "记住蒙版位置");
    assert.strictEqual(viewer.getRecord().frameTop, 28, "记住蒙版位置");
    assert.deepStrictEqual(viewer.scroll(), afterZoomScroll, "小手挪蒙版不改纸带滚动");

    // 换批次：缩放/蒙版位置沿用同一份全局记忆，不清零；新批次纸带更短时滚动偏移钳在可见范围内（不露空底）。
    const sharedZoom = viewer.zoom();
    state.batchId = "B-200";
    state.pageImages = [{ page: 1, uri: "/static/pending/x1.png", width: 800, height: 1200 }];
    viewer.enterBatch("B-200", state.pageImages);
    await flush();
    assert.strictEqual(viewer.isOpen(), true, "新批次仍显示");
    assert.strictEqual(viewer.zoom(), sharedZoom, "换批次保持缩放不变（全局共用）");
    const shortPage = viewer.pages()[0];
    const shortFrameH = parseFloat(viewport.style.height);
    const shortMaxTop = Math.max(0, shortPage.displayHeight - shortFrameH);
    const afterSwitchScroll = viewer.scroll();
    assert.strictEqual(afterSwitchScroll.top, shortMaxTop,
      "新批次页更短时纵向偏移钳到末页底，纸带仍铺满窗口");
    assert.strictEqual(afterSwitchScroll.left, afterZoomScroll.left, "横向偏移仍在纸带范围内时保持不变");
    assert.deepStrictEqual({ left: viewport.style.left, top: viewport.style.top }, afterPanFrame,
      "换批次保持蒙版位置不变（全局共用）");

    // 回原批：缩放/蒙版位置仍在原地，纸带滚动沿用同一份全局记忆（在短批被钳后的值）。
    state.batchId = "B-100";
    state.pageImages = [
      { page: 1, uri: "/static/pending/p1.png", width: 1000, height: 1400 },
      { page: 2, uri: "/static/pending/p2.png", width: 1000, height: 1400 },
      { page: 3, uri: "/static/pending/p3.png", width: 1000, height: 1400 },
    ];
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    assert.strictEqual(viewer.zoom(), sharedZoom, "回原批次缩放不变");
    assert.strictEqual(viewer.scroll().top, afterSwitchScroll.top, "回原批次沿用同一份全局滚动记忆");
    assert.strictEqual(viewport.style.left, afterPanFrame.left, "回原批次蒙版位置不变");
  }

  // 4. 入口按钮：无当前题时仅新增切题进入框选，其余提示先选题。
  {
    const { viewer, state, events } = makeViewer({
      state: makeState({ items: [] }),
    });
    viewer.enterBatch("B-100", state.pageImages);
    const root = viewer.root();
    const aiBtn = find(root, (n) => n.getAttribute && n.getAttribute("data-origin-action") === "ai_ocr");
    const solBtn = find(root, (n) => n.getAttribute && n.getAttribute("data-origin-action") === "solution_ocr");
    const splitBtn = find(root, (n) => n.getAttribute && n.getAttribute("data-origin-action") === "split");
    fire(aiBtn, "click");
    assert.strictEqual(viewer.boxMode(), "", "无当前题时 AI识题 不进框选");
    assert(events.toast.some((m) => m.indexOf("选一道题") >= 0), "提示先选题");
    fire(solBtn, "click");
    assert.strictEqual(viewer.boxMode(), "", "无当前题时 截图解析 不进框选");
    fire(splitBtn, "click");
    assert.strictEqual(viewer.boxMode(), "split", "无当前题时新增切题可用");
    assert.strictEqual(splitBtn.getAttribute("aria-pressed"), "true", "入口按钮显示激活");
  }

  // 5. 框选模式：拖框、坐标换算、双击/确认执行动作并退出；Esc 取消；默认不画框。
  {
    const { viewer, state, events } = makeViewer();
    viewer.enterBatch("B-100", state.pageImages);
    const root = viewer.root();
    // 默认浏览模式下拖动页图不画框。
    const layer = findAll(root, (n) => hasClass(n, "ed-origin-box-layer"))[0];
    fire(layer, "pointerdown", { clientX: 20, clientY: 60 });
    fireWin("pointermove", layer, { clientX: 120, clientY: 160 });
    fireWin("pointerup", layer, { clientX: 120, clientY: 160 });
    assert.strictEqual(viewer.getSelection(), null, "默认浏览模式拖动不画框");

    const aiBtn = find(root, (n) => n.getAttribute && n.getAttribute("data-origin-action") === "ai_ocr");
    fire(aiBtn, "click");
    assert.strictEqual(viewer.boxMode(), "ai_ocr", "点入口进入框选模式");
    assert.strictEqual(events.confirm.length, 0, "仅进入框选，尚未执行动作");

    // 第 1 页显示尺寸：1000×1400 按视口 fit（可用宽度 324 → scale 0.324）→ 324×454 左右。
    const page = viewer.pages()[0];
    const rect = page.pageEl.getBoundingClientRect();
    assert.strictEqual(rect.width, page.displayWidth);
    assert.strictEqual(rect.height, page.displayHeight);

    // 拖框：页内 (32.4, 45.4) → (162, 227) 约半页。
    fire(layer, "pointerdown", { clientX: rect.left + 32.4, clientY: rect.top + 45.4 });
    fireWin("pointermove", layer, { clientX: rect.left + 162, clientY: rect.top + 227 });
    fireWin("pointerup", layer, { clientX: rect.left + 162, clientY: rect.top + 227 });
    const sel = viewer.getSelection();
    assert(sel && sel.pageIndex === 0, "选区落在第 1 页");
    assert(Math.abs(sel.w - 129.6) < 0.6 && Math.abs(sel.h - 181.6) < 0.6, "拖框尺寸按显示坐标记录");
    const boxOk = find(root, (n) => hasClass(n, "ed-origin-box-ok"));
    assert(boxOk && !find(root, (n) => hasClass(n, "ed-origin-boxbar")).hidden, "拖框后出现确认条");

    // 双击确认：按页图像素换算 region 并回调，随后退出框选。
    fire(layer, "dblclick", { clientX: rect.left + 80, clientY: rect.top + 120 });
    await flush();
    assert.strictEqual(events.confirm.length, 1, "双击确认只执行一次动作");
    const call = events.confirm[0];
    assert.strictEqual(call.action, "ai_ocr");
    assert.strictEqual(call.meta.index, 0, "作用于当前选中题");
    assert.strictEqual(call.crop.pageNo, 1);
    assert.strictEqual(call.crop.dataUrl, "data:image/png;base64,AAAA");
    // region = 显示坐标 / display * 1000,1400
    const expectedX = Math.round(32.4 / rect.width * 1000);
    const expectedY = Math.round(45.4 / rect.height * 1400);
    assert(Math.abs(call.crop.region.x - expectedX) <= 1, "x 换算到原页像素");
    assert(Math.abs(call.crop.region.y - expectedY) <= 1, "y 换算到原页像素");
    assert(call.crop.region.w > 100 && call.crop.region.h > 150, "宽高按原页比例换算");
    assert.strictEqual(viewer.boxMode(), "", "确认后退出框选模式");
    assert.strictEqual(viewer.getSelection(), null);

    // Esc 取消框选模式（不关浮窗）；再按一次 Esc 才收起浮窗（浏览模式）。
    fire(aiBtn, "click");
    assert.strictEqual(viewer.boxMode(), "ai_ocr");
    fireDoc("keydown", root, { key: "Escape" });
    assert.strictEqual(viewer.boxMode(), "", "Esc 退出框选模式");
    assert.strictEqual(viewer.isOpen(), true, "Esc 只取消框选，不关浮窗");

    // 鼠标不在蒙版上方（落在代码栏/渲染栏）时，Esc 不最小化蒙版。
    const column = makeEl("div", "ed-line");
    fireDoc("pointermove", column, { clientX: 400, clientY: 400 });
    fireDoc("keydown", root, { key: "Escape" });
    assert.strictEqual(viewer.isOpen(), true, "鼠标在两栏时 Esc 不收起原卷蒙版");
    // 鼠标悬在原卷蒙版（纸页）上时，Esc 直接收起浮窗。
    const pageEl = viewer.pages()[0].pageEl;
    fireDoc("pointermove", pageEl, { clientX: 400, clientY: 400 });
    fireDoc("keydown", root, { key: "Escape" });
    assert.strictEqual(viewer.isOpen(), false, "鼠标在蒙版上方时浏览模式 Esc 直接收起浮窗");
    assert.strictEqual(root.hidden, true, "收起后根节点隐藏");
  }

  // 6. 滚轮连续滚页：页高之和大于蒙版窗口，滚到末页底停住，不把纸带滚出窗口露空底。
  {
    const { viewer, state } = makeViewer();
    viewer.enterBatch("B-100", state.pageImages);
    const root = viewer.root();
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    const pagesEl = find(root, (n) => hasClass(n, "ed-origin-pages"));
    const pages = viewer.pages();
    const totalHeight = pages.reduce((sum, page) => sum + page.displayHeight, 0);
    const frameH = parseFloat(viewport.style.height);
    assert(totalHeight > frameH + 120, "多页纵向连续排列且高于蒙版窗口");
    fire(viewport, "wheel", { deltaY: totalHeight + 120, clientX: 100, clientY: 200 });
    assert.strictEqual(viewer.scroll().top, totalHeight - frameH,
      "滚过末页底停在末页底，纸带仍铺满蒙版窗口（不露空底）");
    assert.strictEqual(viewer.scroll().top < totalHeight, true, "偏移不会超过纸带总高");
    const m = /translate3d\(([-\d.]+)px,\s*([-\d.]+)px/.exec(String(pagesEl.style.transform || ""));
    assert(m && parseFloat(m[2]) + totalHeight >= frameH,
      "末页底与蒙版窗口下边界对齐，原卷仍可见");
    assert.strictEqual(viewer.pages()[2].pageNo, 3, "第三页仍排在最后");
  }

  // 6b. 旧版共用记忆里遗留的负/超大滚动偏移恢复时被钳回纸带范围，原卷不会只剩空框呼吸灯。
  {
    const staleRecord = { __shared__: { zoom: 1.12, scrollLeft: -1200, scrollTop: -800, page: 1 } };
    const hostCall = (method, payload) => {
      if (method === "draft.load") return Promise.resolve({ value: staleRecord });
      if (method === "stage.portal") {
        const stage = { left: 100, top: 60, width: 980, height: 700 };
        const viewport = { width: 1200, height: 800 };
        if (payload && payload.on === false) return Promise.resolve({ on: false, stage });
        if (payload && payload.preflight === true) {
          return Promise.resolve({ on: true, preflight: true, stage, viewport });
        }
        return Promise.resolve({ on: true, stage, viewport });
      }
      return Promise.resolve({});
    };
    const { viewer, state } = makeViewer({ hostCall });
    viewer.onModeChange("review");
    await flush();
    viewer.enterBatch("B-100", state.pageImages);
    await flush();
    const root = viewer.root();
    const viewport = find(root, (n) => hasClass(n, "ed-origin-viewport"));
    const pagesEl = find(root, (n) => hasClass(n, "ed-origin-pages"));
    const frameW = parseFloat(viewport.style.width);
    const frameH = parseFloat(viewport.style.height);
    const pages = viewer.pages();
    const maxW = Math.max(...pages.map((page) => page.displayWidth));
    const totalH = pages.reduce((sum, page) => sum + page.displayHeight, 0);
    const m = /translate3d\(([-\d.]+)px,\s*([-\d.]+)px/.exec(String(pagesEl.style.transform || ""));
    assert(m, "纸带以 transform 平移");
    const x = parseFloat(m[1]);
    const y = parseFloat(m[2]);
    assert(x <= 0 && x + maxW >= frameW,
      "恢复旧记录的负 scrollLeft 后纸带横向仍铺满蒙版窗口");
    assert(y <= 0 && y + totalH >= frameH,
      "恢复旧记录的负 scrollTop 后纸带纵向仍铺满蒙版窗口");
    assert(viewer.scroll().top >= 0, "纵向偏移不允许为负（纸带不被推到窗口下方）");
    assert(viewer.scroll().left >= -Math.abs(frameW - maxW) / 2 - 1
      && viewer.scroll().left <= Math.abs(frameW - maxW) / 2 + 1,
    "横向偏移被钳在纸带与窗口宽度差范围内");
    // 在窗口内继续滚轮/缩放也不会把纸带推出窗口。
    fire(viewport, "wheel", { deltaY: 999999, deltaX: -999999, clientX: 100, clientY: 200 });
    assert(viewer.scroll().top === Math.max(0, totalH - frameH), "超大滚动被钳在末页底");
    assert(viewer.scroll().left <= Math.abs(frameW - maxW) / 2 + 1, "超大横移被钳在纸边");
  }

  // 7. 样式与接线：全屏透明无边画布 + 按钮半透明背景 + 无黑条/无把手/无标题。
  {
    const css = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/origin_viewer.css"), "utf8");
    const viewerBlock = /\.ed-origin-viewer\s*\{([^}]*)\}/.exec(css);
    assert(viewerBlock, "存在原卷画布样式");
    assert(/position\s*:\s*fixed/.test(viewerBlock[1]) && /inset\s*:\s*0/.test(viewerBlock[1]),
      "画布铺满整个视口");
    assert(/background\s*:\s*transparent/.test(viewerBlock[1]),
      "画布透明，不铺 #e9e2d6 全屏底色");
    assert(!/background\s*:\s*#e9e2d6/.test(viewerBlock[1]), "不再全屏 opaque");
    assert(/pointer-events\s*:\s*none/.test(viewerBlock[1]),
      "根画布不吃指针：只有原卷蒙版（纸页）区域接手势，其余透传给底下的代码栏/渲染栏");
    assert(/z-index\s*:\s*(9\d{3}|[1-9]\d{4,})/.test(viewerBlock[1]), "层级高于辅助栏（≥9000）");
    assert(/\.ed-origin-viewport::after\s*\{[^}]*pointer-events\s*:\s*none[^}]*--lamp,\s*#6b8ca6[^}]*animation\s*:\s*ed-origin-breath/s.test(css),
      "原卷蒙版可视窗口四外周青黛呼吸灯（不吃指针，面积小不拖卡）");
    assert(/\.ed-origin-viewport\s*\{[^}]*overflow\s*:\s*hidden/s.test(css), "蒙版窗口上下裁剪，不全显示所有页");
    assert(/@keyframes\s+ed-origin-breath\s*\{[\s\S]*0%,\s*100%\s*\{[^}]*opacity\s*:\s*0\.3[\s\S]*50%\s*\{[^}]*opacity\s*:\s*1/.test(css),
      "呼吸灯周期动画 30%→100%→30% 循环");

    const boardBlock = /\.ed-origin-viewer\s+\.ed-origin-board\s*\{([^}]*)\}/.exec(css);
    assert(boardBlock, "存在画布容器样式");
    assert(/position\s*:\s*absolute/.test(boardBlock[1]) && /inset\s*:\s*0/.test(boardBlock[1]),
      "容器铺满整个视口（无矩形浮板尺寸/位置约束）");
    assert(/border\s*:\s*0/.test(boardBlock[1]), "无外框描边");
    assert(!/border\s*:\s*2px/.test(boardBlock[1]), "不再有青黛描边");
    assert(/border-radius\s*:\s*0/.test(boardBlock[1]), "无圆角");
    assert(/box-shadow\s*:\s*none/.test(boardBlock[1]), "无外框阴影");
    assert(/background\s*:\s*transparent/.test(boardBlock[1]), "容器背景透明（纸面由页图铺白）");
    assert(/overflow\s*:\s*visible/.test(boardBlock[1]), "不裁剪内容（原卷可拖出任意方向）");
    assert(/pointer-events\s*:\s*none/.test(boardBlock[1]), "容器不吃指针，空白处透传");

    const headBlock = /\.ed-origin-head\s*\{([^}]*)\}/.exec(css);
    assert(headBlock, "存在表头工具条样式");
    assert(/position\s*:\s*absolute/.test(headBlock[1]) && /top\s*:\s*0/.test(headBlock[1])
      && /left\s*:\s*0/.test(headBlock[1]) && /width\s*:\s*100%/.test(headBlock[1]),
      "表头浮在整卷纸带外接框顶部（由两张角贴住左上/右上）");
    assert(/background\s*:\s*transparent/.test(headBlock[1]),
      "表头不再有黑色整条底栏");
    assert(!/background\s*:\s*rgba\(24,\s*28,\s*34/.test(headBlock[1])
      && !/cursor\s*:\s*grab/.test(headBlock[1]), "去掉了黑色底条与拖板手势");
    assert(/pointer-events\s*:\s*none/.test(headBlock[1]),
      "表头容器不吃指针，空白处仍可手形拖动纸带");

    const toolBlock = /\.ed-origin-tool\s*\{([^}]*)\}/.exec(css);
    assert(toolBlock, "存在入口按钮样式");
    assert(/background\s*:\s*rgba\([^)]*0\.\d+\s*\)/.test(toolBlock[1]),
      "入口按钮各自带半透明背景（不是整条黑色）");
    assert(/pointer-events\s*:\s*auto/.test(toolBlock[1]) && /color\s*:\s*#1d1c19/.test(toolBlock[1]),
      "按钮可点击、深色文字在浅色半透明底上清晰");
    const minBlock = /\.ed-origin-min\s*\{([^}]*)\}/.exec(css);
    assert(minBlock && /background\s*:\s*rgba\([^)]*0\.\d+\s*\)/.test(minBlock[1]),
      "最小化按钮自带半透明背景");
    const statusBlock = /\.ed-origin-status\s*\{([^}]*)\}/.exec(css);
    assert(statusBlock && /color\s*:\s*#1d1c19/.test(statusBlock[1])
      && !/background\s*:\s*rgba\(24/.test(statusBlock[1]),
      "状态文字保留但无黑色底条");
    assert(!/\.ed-origin-title\s*\{/.test(css), "已移除「原卷」标题样式");
    assert(/\.ed-origin-resize\s*\{[^}]*cursor\s*:\s*ns-resize/s.test(css)
      && /\.ed-origin-resize::after\s*\{[^}]*content/s.test(css)
      && /\.ed-origin-resize-top::after\s*\{[^}]*top/.test(css)
      && /\.ed-origin-resize-bottom::after\s*\{[^}]*bottom/.test(css),
      "上/下边界把手可拖动调高（ns-resize 光标 + 居中短握条）");
    assert(/\.ed-origin-viewer\.is-resizing-height\s+\.ed-origin-resize::after/.test(css),
      "拖动边界调高时握条高亮");

    assert(!/\.ed-origin-portal/.test(css), "不再用全局 ed-origin-portal 覆盖宿主 .ed-root 钉位");
    assert(/\.ed-origin-tool\.is-on/.test(css), "入口按钮激活态仍可辨识");

    const viewportBlock = /\.ed-origin-viewport\s*\{([^}]*)\}/.exec(css);
    assert(viewportBlock && /overflow\s*:\s*hidden/.test(viewportBlock[1])
      && /pointer-events\s*:\s*none/.test(viewportBlock[1])
      && !/cursor\s*:\s*grab/.test(viewportBlock[1])
      && /scrollbar-width\s*:\s*none/.test(viewportBlock[1]), "无原生滚动条；视口层不吃指针、无全屏小手");
    const pageBlock = /(?:^|\n)\.ed-origin-page\s*\{([^}]*)\}/.exec(css);
    assert(pageBlock && /pointer-events\s*:\s*auto/.test(pageBlock[1])
      && /cursor\s*:\s*grab/.test(pageBlock[1]), "只有原卷纸页（蒙版）上方才出现小手 grab");
    assert(/\.ed-origin-viewer\.is-panning\s+\.ed-origin-page\s*\{[^}]*cursor\s*:\s*grabbing/.test(css),
      "按住平移时纸页上切 grabbing 小手");
    assert(/\.ed-origin-viewer\[data-box-mode="true"\]\s+\.ed-origin-page\s*\{[^}]*cursor\s*:\s*default/.test(css),
      "框选模式纸页恢复常规光标（框选层 crosshair）");
    assert(/\.ed-origin-viewport::-webkit-scrollbar\s*\{[^}]*width\s*:\s*0/.test(css),
      "WebKit 滚动条也隐藏");
    const portalJs = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/split_board_portal.js"), "utf8");
    assert(/html\.ed-sb-portal\s+\.ed-root\s*\{/.test(css)
      && portalJs.indexOf("--ed-sb-stage-left") >= 0
      && portalJs.indexOf("min-width:") >= 0, "同套 html.ed-sb-portal / 舞台 CSS 变量与媒体查询钉位");
    assert(pageBlock[1].indexOf("border: 0") >= 0, "原卷页无边框卡片边");

    const index = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/index.html"), "utf8");
    assert(index.indexOf('src="ui_origin_viewer_support.js"') >= 0
      && index.indexOf('src="ui_origin_viewer_support.js"') < index.indexOf('src="ui_origin_viewer.js"'),
    "index 先加载原卷底层模块再加载浮窗");
    const supportJs = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_origin_viewer_support.js"), "utf8");
    const viewerJs = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_origin_viewer.js"), "utf8");
    assert(supportJs.indexOf("JzoEditorOriginBoard") >= 0
      && supportJs.indexOf("JzoEditorSplitBoardPortal") >= 0,
    "原卷画布复用旧切题画板的顶层 portal 通道");
    assert(/full:\s*false/.test(supportJs) && !/full:\s*true/.test(supportJs)
      && /portal\.update\(portalRect\(\),\s*false,\s*immediate\)/.test(supportJs)
      && supportJs.indexOf("boardRect") >= 0,
      "宿主 portal 保持 full:false：只露舞台+纸带矩形，插件栏/辅助栏可见");
    assert(supportJs.indexOf("ed-origin-portal") < 0, "不再挂全局 ed-origin-portal 类");
    assert(/boardPad:\s*0/.test(supportJs), "原卷 portal 外扩量为 0：裁切严格贴纸带，不侵占插件栏/辅助栏");
    assert(viewerJs.indexOf("boardApi.openPortal") >= 0
      && viewerJs.indexOf("boardApi.applyZoom") >= 0
      && viewerJs.indexOf("stripRect") >= 0
      && viewerJs.indexOf("syncPortalRect") >= 0, "原卷浮窗用纸带外接框同步宿主 portal 裁切/命中范围");
    assert(viewerJs.indexOf("overMask") >= 0 && viewerJs.indexOf("onHoverMove") >= 0,
      "只有鼠标悬在蒙版上方时才允许 Esc 最小化");
    assert(viewerJs.indexOf("onResizeDown") >= 0 && viewerJs.indexOf("frameResize") >= 0
      && viewerJs.indexOf("frameLeft") >= 0 && viewerJs.indexOf("frameHeight") >= 0,
      "弹窗蒙版可拖上/下边界调高度，位置/高度进入全局记忆");
    assert(/"translate3d\("/.test(viewerJs), "平移/滚动由内部 transform 自己驱动");
    assert(viewerJs.indexOf("SHARED_RECORD_KEY") >= 0, "缩放/平移状态全批次共用一份记忆");
    assert(viewerJs.indexOf("ed-origin-title") < 0, "浮窗不再渲染「原卷」标题（没用，已去掉）");
    assert(/\.ed-origin-mask/.test(viewerJs) || supportJs.indexOf("ed-origin-mask") >= 0,
      "根节点是透明画布层");
    const protocolJs = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/core_protocol.js"), "utf8");
    assert(protocolJs.indexOf("notifyPortalOff") >= 0, "宿主收回 portal 时同步收起原卷浮层");
  }

  // 8. 旧切题画板与原卷浮板共用 portal 时，一方关闭不会把另一方的顶层 portal 关掉。
  {
    const calls = [];
    const host = { stage: { left: 100, top: 60, width: 980, height: 700 }, viewport: { width: 1200, height: 800 } };
    const hostCall = (method, payload) => {
      calls.push({ method, payload });
      if (method !== "stage.portal") return Promise.resolve({});
      if (payload && payload.on === false) return Promise.resolve({ on: false, stage: host.stage });
      if (payload && payload.preflight === true) {
        return Promise.resolve({ on: true, preflight: true, stage: host.stage, viewport: host.viewport });
      }
      return Promise.resolve({ on: true, stage: host.stage, viewport: host.viewport });
    };
    const a = global.JzoEditorSplitBoardPortal.create({ hostCall: hostCall, root: null, group: "split" });
    const b = global.JzoEditorSplitBoardPortal.create({ hostCall: hostCall, root: null, group: "origin" });
    await a.open({ left: 100, top: 100, width: 400, height: 300 });
    await b.open({ left: 190, top: 18, width: 820, height: 664 });
    await a.close();
    assert(!calls.some((c) => c.payload && c.payload.on === false),
      "共用 portal 时先关掉一方不能归还宿主 portal");
    assert(document.documentElement.classList.contains("ed-sb-portal"),
      "另一方仍开着时 html 钉位类名保持");
    await b.close();
    assert(calls.some((c) => c.payload && c.payload.on === false),
      "最后一个浮层关闭时才归还 portal");
    global.JzoEditorSplitBoardPortal.resetAll();
  }

  console.log("ok - 原卷画布：全屏透明无边画布 / 纸带角悬浮按钮 / 无界拖动 / 蒙版中心缩放 / 全局记忆 / 框选");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
