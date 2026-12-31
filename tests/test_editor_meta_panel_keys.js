/**
 * 公共元数据面板键盘与类型矩阵回归（Node 直跑）：
 *   1) 候选框 Tab 落第一个真候选、Enter 跳过「新建」、↑↓ 高亮后 Enter 选高亮项；
 *   2) Escape 关闭、无匹配 Enter 不提交、空框点开全列表 Tab 不替老师选、锁定框不响应；
 *   3) 无学期类型（模拟考等）把「学年」与学期框一起隐藏并清空，切回有学期类型再恢复。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");

function makeClassList() {
  const set = new Set();
  return { add(n) { set.add(n); }, remove(n) { set.delete(n); }, contains(n) { return set.has(n); } };
}
function makeNode(tag) {
  const node = {
    tagName: String(tag).toUpperCase(), className: "", id: "", hidden: false,
    style: {}, attrs: {}, children: [], parentNode: null, listeners: {},
    _text: "",
    get textContent() { return this._text; },
    set textContent(value) { this._text = String(value == null ? "" : value); this.children = []; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] == null ? null : this.attrs[k]; },
    removeAttribute(k) { delete this.attrs[k]; },
    appendChild(child) { this.children.push(child); child.parentNode = this; return child; },
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
    removeEventListener() {},
    querySelectorAll() {
      return this.children.filter((c) => String(c.className).split(/\s+/).indexOf("ep-pick-item") >= 0);
    },
    contains(node) { return node === this || this.children.indexOf(node) >= 0; },
    getBoundingClientRect() { return { left: 10, top: 10, right: 210, bottom: 40, width: 200, height: 30 }; },
    scrollIntoView() {},
    classList: makeClassList(),
  };
  return node;
}
function makeInput() {
  const node = makeNode("input");
  node.value = "";
  node.disabled = false;
  node.focus = function () { document.activeElement = node; };
  node.classList.add("ep-pick");
  return node;
}

const document = {
  activeElement: null,
  body: { appendChild(node) { return node; } },
  createElement(tag) { return makeNode(tag); },
};
global.window = global;
global.document = document;
global.innerHeight = 800;
global.innerWidth = 1200;
global.addEventListener = function () {};
global.setTimeout = function () { return 1; };
global.clearTimeout = function () {};

new Function("window", fs.readFileSync(path.join(DIST, "ui_meta_combo.js"), "utf8"))(global);
const Combo = global.JzoEditorMetaCombo;

function fire(node, type, event) {
  (node.listeners[type] || []).slice().forEach((handler) => handler(event || {}));
}
function key(input, name) {
  const event = { key: name, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
  fire(input, "keydown", event);
  return event;
}
function makeCombo(options) {
  const input = makeInput();
  const picks = [];
  const combo = Combo.create(Object.assign({ input, onPick(item) { picks.push(item); } }, options || {}));
  return { input, combo, picks };
}

// 1. Tab 落第一个真候选（保持默认焦点切换）
{
  const { input, combo, picks } = makeCombo({});
  combo.setItems([{ id: 1, name: "高一" }, { id: 2, name: "高二" }, { id: 3, name: "高三" }]);
  input.value = "高";
  fire(input, "input");
  const first = combo.menu.children[0].children[0].textContent;
  const event = key(input, "Tab");
  assert.strictEqual(input.value, first, "Tab 应落第一个候选");
  assert.strictEqual(picks.length, 1);
  assert.strictEqual(event.defaultPrevented, false, "Tab 不阻止默认焦点切换");
}

// 2. Tab 已完整输入时保持精确项
{
  const { input, combo, picks } = makeCombo({});
  combo.setItems([{ id: 1, name: "高三" }, { id: 2, name: "高二" }]);
  input.value = "高三";
  fire(input, "input");
  key(input, "Tab");
  assert.strictEqual(input.value, "高三");
  assert.strictEqual(picks.length, 1);
  assert.strictEqual(picks[0].id, 1);
}

// 3. Enter 不替老师点「新建」；↑↓ 高亮到「新建」后 Enter 才落它
{
  const { input, combo, picks } = makeCombo({ allowCreate: true, strict: false, allowFreeText: true });
  combo.setItems([{ id: 1, name: "数学" }]);
  input.value = "物理";
  fire(input, "input");
  const event = key(input, "Enter");
  assert.strictEqual(event.defaultPrevented, true);
  assert.strictEqual(picks.length, 0, "「新建」那一行不能替老师拍板");
  assert.strictEqual(input.value, "物理");
  key(input, "ArrowDown");
  key(input, "Enter");
  assert.strictEqual(picks.length, 1);
  assert.strictEqual(picks[0].create, true);
}

// 4. ↑↓ 高亮后 Enter 选当前高亮项
{
  const { input, combo, picks } = makeCombo({});
  combo.setItems([{ id: 1, name: "测试一" }, { id: 2, name: "测试二" }]);
  input.value = "测试";
  fire(input, "input");
  const rows = combo.menu.querySelectorAll(".ep-pick-item");
  const second = rows[1].children[0].textContent;
  key(input, "ArrowDown");
  key(input, "Enter");
  assert.strictEqual(picks.length, 1);
  assert.strictEqual(picks[0].name, second);
  assert.strictEqual(input.value, second);
}

// 5. Escape 关闭；无匹配 Enter 只拦提交不落值
{
  const { input, combo, picks } = makeCombo({ strict: true });
  combo.setItems([{ id: 1, name: "数学" }]);
  input.value = "数";
  fire(input, "input");
  assert.strictEqual(key(input, "Escape").defaultPrevented, true);
  assert.strictEqual(picks.length, 0);
  assert.strictEqual(combo.menu.hidden, true);
  input.value = "物";
  fire(input, "input");
  assert.strictEqual(key(input, "Enter").defaultPrevented, true);
  assert.strictEqual(picks.length, 0);
  assert.strictEqual(input.value, "物");
}

// 6. 空框点开全列表 Tab 不替老师选；锁定框 Tab / Enter 不响应
{
  const open = makeCombo({ openOnClick: true, strict: true });
  open.combo.setItems([{ id: 1, name: "数学" }, { id: 2, name: "物理" }]);
  fire(open.input, "focus");
  const event = key(open.input, "Tab");
  assert.strictEqual(open.picks.length, 0);
  assert.strictEqual(event.defaultPrevented, false);
  const locked = makeCombo({});
  locked.combo.setItems([{ id: 1, name: "数学" }]);
  locked.combo.setLocked(true);
  key(locked.input, "Tab");
  key(locked.input, "Enter");
  assert.strictEqual(locked.picks.length, 0);
}

// 7. 无学期类型：学年与学期一起隐藏并清空；切回有学期类型恢复显示
{
  const sandbox = { window: {} };
  sandbox.window = sandbox;
  vm.runInNewContext(fs.readFileSync(path.join(DIST, "ui_meta_hist.js"), "utf8"), sandbox);
  const Hist = sandbox.JzoEditorMetaHist;
  function field() {
    return { hidden: false, value: "", attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener() {} };
  }
  const nodes = { month: field(), round: field(), semester: field(), semInput: field(), ayField: field(), ayInput: field() };
  const values = { exam_type: "模拟考", semester: "下学期", month: "6", year: "2023" };
  const fields = {
    getValue(name) { return values[name] || ""; },
    setValue(name, value) { values[name] = value; },
    normalizeExamType(value) { return String(value || "").trim(); },
  };
  const rules = Hist.fieldRules({
    panel: { batchMeta: {} },
    fields,
    dom: {
      panelMonthFieldEl: nodes.month, panelMockRoundFieldEl: nodes.round,
      panelSemesterFieldEl: nodes.semester, panelMetaSemesterEl: nodes.semInput,
      panelAcademicYearFieldEl: nodes.ayField, panelMetaAcademicYearEl: nodes.ayInput,
    },
  });
  nodes.ayInput.value = "2022-2023";
  rules.toggle();
  assert.strictEqual(nodes.semester.hidden, true, "模拟考隐藏学期框");
  assert.strictEqual(nodes.ayField.hidden, true, "模拟考隐藏学年框");
  assert.strictEqual(values.semester, "", "模拟考清空学期");
  assert.strictEqual(nodes.ayInput.value, "", "模拟考清空学年");
  assert.strictEqual(nodes.round.hidden, false, "模拟考显示轮次");
  values.exam_type = "月考";
  rules.toggle();
  assert.strictEqual(nodes.semester.hidden, false, "月考显示学期框");
  assert.strictEqual(nodes.ayField.hidden, false, "月考显示学年框");
  assert.strictEqual(nodes.month.hidden, false, "月考显示月份");
  assert.strictEqual(nodes.round.hidden, true, "月考隐藏轮次");
}

// 8. 静态接线：学年 label 有 id；公共元数据所有 combo 默认失焦落第一个
{
  const html = fs.readFileSync(path.join(DIST, "index.html"), "utf8");
  assert(html.indexOf('id="epAcademicYearField"') >= 0, "学年 label 要有 id 供显隐矩阵取用");
  const fields = fs.readFileSync(path.join(DIST, "ui_meta_fields.js"), "utf8");
  assert(fields.indexOf("autoPickFirstOnBlur: settings.autoPickFirstOnBlur !== false") >= 0,
    "公共元数据候选框默认开失焦落第一个（Tab 同路）");
  const dom = fs.readFileSync(path.join(DIST, "ui_dom.js"), "utf8");
  assert(dom.indexOf("panelAcademicYearFieldEl") >= 0, "ui_dom 要交出学年的 label 容器");
}

console.log("ok - 公共元数据候选框 Tab/Enter 与学年显隐回归");
