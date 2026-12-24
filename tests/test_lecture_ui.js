/**
 * 讲题台界面装配回归（Node 直跑，假 DOM）。
 *
 *   node tests/test_lecture_ui.js
 *
 * 钉住：讲台骨架可渲染、进度/题号导航、展开收起答案解析、知识点占位与关联例题切换、
 * 首页搜索/选题/最近会话事件上报，以及批注工具条与 SVG 层初始化不抛错。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.lecture/dist");

function makeEl(tag, ns) {
  const listeners = {};
  const node = {
    tagName: String(tag).toUpperCase(),
    namespace: ns || null,
    children: [],
    className: "",
    textContent: "",
    innerHTML: "",
    attrs: {},
    style: {},
    hidden: false,
    disabled: false,
    value: "",
    id: "",
    type: "",
    rows: 1,
    maxLength: 0,
    placeholder: "",
    parentNode: null,
    _listeners: listeners,
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
      this.children.push(child);
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      const index = this.children.indexOf(child);
      if (index >= 0) this.children.splice(index, 1);
      child.parentNode = null;
      return child;
    },
    replaceChild(next, previous) {
      const index = this.children.indexOf(previous);
      if (index >= 0) this.children[index] = next;
      next.parentNode = this;
      previous.parentNode = null;
      return previous;
    },
    setAttribute(key, value) {
      this.attrs[key] = String(value);
      if (key === "class") this.className = String(value);
      if (key === "id") this.id = String(value);
    },
    getAttribute(key) { return this.attrs[key] === undefined ? null : this.attrs[key]; },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    dispatch(type, event) {
      const ev = event || { preventDefault() {}, stopPropagation() {}, button: 0, pointerId: 1 };
      (listeners[type] || []).forEach((fn) => fn(ev));
    },
    click() { this.dispatch("click"); },
    getBoundingClientRect() { return { left: 0, top: 0, width: 800, height: 400 }; },
    classList: {
      add(name) { if (!node.classList.contains(name)) node.className = (node.className + " " + name).trim(); },
      remove(name) { node.className = (" " + node.className + " ").replace(" " + name + " ", " ").trim(); },
      contains(name) { return (" " + node.className + " ").indexOf(" " + name + " ") >= 0; },
      toggle(name, force) {
        const on = force === undefined ? !node.classList.contains(name) : Boolean(force);
        if (on) node.classList.add(name); else node.classList.remove(name);
        return on;
      },
    },
  };
  return node;
}

global.window = global;
global.document = {
  activeElement: null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (ns, tag) => makeEl(tag, ns),
  createTextNode: (text) => ({
    tagName: "#TEXT", nodeValue: String(text), textContent: String(text),
    children: [], parentNode: null,
  }),
};
global.JzoMath = { render: (tex) => '<svg data-tex="' + tex + '"></svg>' };

for (const file of [
  "core_session.js", "core_annotate.js", "ui_rich.js", "ui_annotate.js",
  "ui_home.js", "ui_lecture.js",
]) {
  new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global);
}
const Core = global.JzoLectureCore;
const Ann = global.JzoLectureAnnotate;

function textOf(node) {
  if (!node) return "";
  if (node.tagName === "#TEXT") return node.textContent;
  const own = node.textContent || "";
  return [own].concat((node.children || []).map(textOf)).filter(Boolean).join(" ");
}

function findAll(node, predicate, out) {
  out = out || [];
  if (!node || typeof node !== "object") return out;
  if (predicate(node)) out.push(node);
  (node.children || []).forEach((child) => findAll(child, predicate, out));
  return out;
}

function byClass(root, name) {
  return findAll(root, (node) => (" " + (node.className || "") + " ").indexOf(" " + name + " ") >= 0);
}

function one(root, name) {
  const found = byClass(root, name);
  assert(found.length >= 1, "找不到节点 ." + name);
  return found[0];
}

function byId(root, id) {
  const found = findAll(root, (node) => node.id === id);
  assert(found.length >= 1, "找不到节点 #" + id);
  return found[0];
}

// ---------- 1. 讲授界面：题目 + 答案折叠 + 导航 ----------
const session = Core.normalizeSession({
  title: "期中讲评",
  source: "paper",
  source_id: "p_demo",
  items: [
    { kind: "question", question_id: "q_aaaaaaaa", number: 1, section: "选择题", score: 5, note: "先看图" },
    { kind: "knowledge", point_id: "tp_kx12345678", title: "二次函数", example_ids: ["q_bbbbbbbb"], note: "重点" },
    { kind: "knowledge", title: "空知识点", example_ids: [] },
  ],
});
const questionDoc = {
  id: "q_aaaaaaaa", type: "solution", stem: "求 $x^2=1$ 的解。",
  answer: { kind: "text", content: "$x=\\pm1$" },
  solutions: [
    { title: "因式分解", content: "$(x-1)(x+1)=0$", is_primary: true },
    { title: "公式法", content: "用求根公式", is_primary: false },
  ],
};
const events = [];
const store = Ann.createStore();
const container = makeEl("div");
const lecture = global.JzoLectureLecture.create({
  container,
  annotateStore: store,
  onHome: () => events.push("home"),
  onPrev: () => events.push("prev"),
  onNext: () => events.push("next"),
  onSelectIndex: (index) => events.push("select:" + index),
  onOpenExample: (id) => events.push("example:" + id),
  onBackToExample: () => events.push("back"),
  onRetryQuestion: (id) => events.push("retry:" + id),
  onAnnotationChange: () => events.push("annotate"),
});

lecture.render({
  session,
  activeIndex: 0,
  itemNote: "先看图",
  question: { status: "ok", questionId: "q_aaaaaaaa", doc: questionDoc },
  example: null,
});
assert.match(textOf(container), /期中讲评/);
assert.match(textOf(container), /第 1 \/ 3 项/);
assert.match(textOf(container), /求 .* 的解/);
assert.ok(findAll(container, (node) => (node.innerHTML || "").indexOf("x^2=1") >= 0).length > 0,
  "题干公式应交给 JzoMath 渲染");
assert.match(textOf(container), /先看图/);
const navItems = byClass(container, "lc-nav-item");
assert.strictEqual(navItems.length, 3);
navItems[1].click();
assert.deepStrictEqual(events.slice(-1), ["select:1"]);

// 答案默认收起；点按钮展开能看到全部解析；再点收起
const answerWrap = one(container, "lc-answer-wrap");
assert.strictEqual(answerWrap.hidden, true, "答案默认收起");
const toggle = one(container, "lc-toggle");
assert.strictEqual(toggle.textContent, "显示答案与解析");
assert.strictEqual(toggle.getAttribute("aria-expanded"), "false");
toggle.click();
assert.strictEqual(answerWrap.hidden, false);
assert.strictEqual(toggle.textContent, "收起答案与解析");
assert.strictEqual(toggle.getAttribute("aria-expanded"), "true");
const answerText = textOf(answerWrap);
assert.match(answerText, /因式分解/);
assert.match(answerText, /公式法/);
assert.strictEqual(byClass(answerWrap, "lc-solution").length, 2, "多条解析全部渲染");
toggle.click();
assert.strictEqual(answerWrap.hidden, true);

// SVG 工具条初始化：撤销/重做在无笔迹时禁用；画一笔后撤销可用
const undoBtn = byId(container, "lcUndo");
assert.strictEqual(undoBtn.disabled, true);
const boardKey = Core.annotationKey("paper", "p_demo", "q:q_aaaaaaaa");
Ann.addStroke(store, boardKey, { color: "#a63b2b", width: 4, points: [[0.1, 0.1], [0.2, 0.2]] },
  { source: "paper", source_id: "p_demo", item_key: "q:q_aaaaaaaa" });
lecture.refreshAnnotation();
assert.strictEqual(byId(container, "lcUndo").disabled, false);
assert.strictEqual(byId(container, "lcClear").disabled, false);
assert(byId(container, "lcSvg").children.length >= 1, "SVG 叠层应画出已存笔迹");
const pathsBefore = byId(container, "lcSvg").children.length;
byId(container, "lcUndo").click();
assert.strictEqual(Ann.get(store, boardKey).strokes.length, 0, "撤销按钮应回退一笔");
assert.strictEqual(byId(container, "lcSvg").children.length, pathsBefore - 1);
assert.strictEqual(byId(container, "lcUndo").disabled, true);
byId(container, "lcRedo").click();
assert.strictEqual(Ann.get(store, boardKey).strokes.length, 1, "重做按钮应恢复一笔");
byId(container, "lcClear").click();
assert.strictEqual(Ann.get(store, boardKey).strokes.length, 0, "清空按钮应清掉当前题笔迹");
assert.ok(events.indexOf("annotate") >= 0, "批注变动应通知装配层保存");
const eraserBtn = byId(container, "lcToolEraser");
eraserBtn.click();
assert.strictEqual(eraserBtn.getAttribute("aria-pressed"), "true");

// ---------- 2. 知识点：关联例题可切走，空知识点给占位 ----------
lecture.render({
  session, activeIndex: 1, itemNote: "重点",
  question: null, example: null,
});
assert.match(textOf(container), /二次函数/);
assert.match(textOf(container), /关联例题/);
assert.match(textOf(container), /q_bbbbbbbb/);
const exampleBtn = one(container, "lc-example-btn");
exampleBtn.click();
assert.deepStrictEqual(events.slice(-1), ["example:q_bbbbbbbb"]);

lecture.render({
  session, activeIndex: 2, itemNote: "",
  question: null, example: null,
});
assert.match(textOf(container), /空知识点/);
assert.match(textOf(container), /暂未关联例题/);

// 例题讲解视图：显示返回按钮与题目内容
lecture.render({
  session, activeIndex: 1, itemNote: "重点",
  question: null,
  example: {
    questionId: "q_bbbbbbbb",
    question: { status: "ok", questionId: "q_bbbbbbbb", doc: Object.assign({}, questionDoc, { id: "q_bbbbbbbb" }) },
  },
});
assert.match(textOf(container), /返回知识点/);
assert.match(textOf(container), /例题讲解/);
assert.match(textOf(container), /q_bbbbbbbb/);
const backBtn = byClass(container, "lc-mini").find((node) => /返回知识点/.test(textOf(node)));
assert(backBtn, "缺少返回知识点按钮");
backBtn.click();
assert.deepStrictEqual(events.slice(-1), ["back"]);

// ---------- 3. 首页：搜索、勾选、单独讲、最近会话 ----------
const homeEvents = [];
const homeContainer = makeEl("div");
const home = global.JzoLectureHome.create({
  container: homeContainer,
  onSearch: (query) => homeEvents.push("search:" + query),
  onLoadIds: (text) => homeEvents.push("ids:" + text),
  onContinue: (key) => homeEvents.push("continue:" + key),
  onToggleSelect: (id, checked) => homeEvents.push("toggle:" + id + ":" + checked),
  onStartSelected: () => homeEvents.push("startSelected"),
  onStartQuestion: (id) => homeEvents.push("question:" + id),
});
home.render({
  storageAvailable: true,
  idsText: "",
  idsError: "",
  searchQuery: "二次函数",
  searching: false,
  searchTried: true,
  searchError: "",
  searchResults: [
    { id: "q_aaaaaaaa", type: "solution", difficulty: "L2", stem: "求 $x=1$ 的解" },
    { id: "q_bbbbbbbb", type: "single_choice", difficulty: "L1", stem: "选择题干" },
  ],
  selected: { q_aaaaaaaa: true },
  sessions: [{
    key: "paper:p_demo", title: "期中讲评", source: "paper",
    source_id: "p_demo", updated_at: "2026-12-24T10:00:00.000Z",
    items: [{ kind: "question", question_id: "q_aaaaaaaa" }],
  }],
});
assert.match(textOf(homeContainer), /讲题台/);
assert.match(textOf(homeContainer), /q_aaaaaaaa/);
assert.match(textOf(homeContainer), /期中讲评/);
assert.match(textOf(homeContainer), /开始讲所选题目（1）/);

const searchInput = findAll(homeContainer, (node) => node.id === "lcSearchInput")[0];
searchInput.value = "导数";
searchInput.dispatch("keydown", { key: "Enter", preventDefault() {} });
assert.deepStrictEqual(homeEvents.slice(-1), ["search:导数"]);
searchInput.value = "函数";
findAll(homeContainer, (node) => node.tagName === "BUTTON" && /^搜索$/.test(textOf(node)))[0].click();
assert.deepStrictEqual(homeEvents.slice(-1), ["search:函数"]);

const singleBtn = byClass(homeContainer, "lc-mini")[0];
singleBtn.click();
assert.deepStrictEqual(homeEvents.slice(-1), ["question:q_aaaaaaaa"]);

const recentBtn = one(homeContainer, "lc-recent-item");
recentBtn.click();
assert.deepStrictEqual(homeEvents.slice(-1), ["continue:paper:p_demo"]);

const checkbox = findAll(homeContainer, (node) => node.tagName === "INPUT" && node.type === "checkbox")[0];
checkbox.checked = false;
checkbox.dispatch("change");
assert.deepStrictEqual(homeEvents.slice(-1), ["toggle:q_aaaaaaaa:false"]);

const idsInput = findAll(homeContainer, (node) => node.id === "lcIdsInput")[0];
idsInput.value = "q_aaaaaaaa";
const idsBtn = findAll(homeContainer, (node) => node.tagName === "BUTTON" && /载入题目/.test(textOf(node)))[0];
idsBtn.click();
assert.deepStrictEqual(homeEvents.slice(-1), ["ids:q_aaaaaaaa"]);

console.log("ok - 讲题台界面：讲台/知识点/例题/批注工具条/首页事件全部通过");
