/**
 * 待审核批次页「文件收集框」UI 回归（Node 直跑，带最小 DOM 替身，不依赖浏览器）。
 *
 *   node tests/test_editor_basket_ui.js
 *
 * 钉住 2026-12-13 用户口径：
 *   1. 文件名前不再出现 PDF 方块；后缀以文字跟在名字末尾；
 *   2. 删除符号复用批次列表同一只垃圾桶图标（.ed-batch-icon / data-icon="trash"），
 *      视觉只占两个字符宽，紧跟在文件名末尾（中间两个字符），命中区靠伪元素撑大；
 *   3. 右栏按筐里的文件名收缩：最窄 240px、最宽 50%（这 50% 相对整个主区
 *      .ed-batches-body，是主区一半）、上限挂在右栏容器 .ed-basket-col 上；
 *      收集筐 width:100% 填满右栏，自己不再挂 50%（否则相对右栏二次收窄成 240px 死宽）；
 *      文件名单行不换行，超出裁切窗口直接裁掉尾巴（无省略号、无横向滚动）；
 *   4. 单击文件名就地改名：Enter / 失焦提交、Esc 取消、空名不提交；
 *      点删除图标不触发改名，点文件名不弹选文件窗。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const EDITOR = path.join(ROOT, "src/org.jiuzhang.editor/dist");

global.window = global;
if (typeof global.addEventListener !== "function") global.addEventListener = () => {};

function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.nodeValue;
  return (node.childNodes || []).map(textOf).join("");
}

function fire(node, type, extra) {
  const event = Object.assign({
    type,
    target: node,
    preventDefault() {},
    stopPropagation() { event.stopped = true; },
  }, extra || {});
  const handlers = (node._listeners && node._listeners[type]) || [];
  handlers.forEach((fn) => fn(event));
  return event;
}

function makeEl(tag, className, text) {
  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    className: className || "",
    attrs: {},
    childNodes: [],
    parentNode: null,
    title: "",
    value: "",
    disabled: false,
    hidden: false,
    _listeners: {},
    _clicks: 0,
    appendChild(child) {
      this.childNodes.push(child);
      child.parentNode = this;
      return child;
    },
    setAttribute(key, value) {
      this.attrs[key] = String(value);
    },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
    },
    removeAttribute(key) {
      delete this.attrs[key];
    },
    addEventListener(type, fn) {
      (this._listeners[type] = this._listeners[type] || []).push(fn);
    },
    click() {
      this._clicks += 1;
      fire(this, "click");
    },
    focus() { this._focused = true; },
    select() { this._selected = true; },
    contains(target) {
      let cur = target;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    closest(selector) {
      const wanted = String(selector).split(",").map((part) => part.trim());
      let cur = this;
      while (cur && cur.nodeType === 1) {
        const classes = String(cur.className || "").split(/\s+/);
        const hit = wanted.some((sel) => sel.charAt(0) === "."
          && classes.indexOf(sel.slice(1)) >= 0);
        if (hit) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
  };
  let textContent = text == null ? "" : String(text);
  Object.defineProperty(node, "textContent", {
    get() {
      return this.childNodes.length ? textOf(this) : textContent;
    },
    set(value) {
      textContent = String(value);
      this.childNodes.length = 0;
    },
  });
  return node;
}

global.document = {
  createElement: (tag) => makeEl(tag),
  createElementNS: (ns, tag) => makeEl(tag),
  createTextNode: (value) => ({
    nodeType: 3,
    nodeValue: String(value),
    textContent: String(value),
    childNodes: [],
  }),
  getElementById: () => null,
};

new Function("window", fs.readFileSync(path.join(EDITOR, "ui_batch_view.js"), "utf8"))(global);
new Function("window", fs.readFileSync(path.join(EDITOR, "ui_basket_rename.js"), "utf8"))(global);
new Function("window", fs.readFileSync(path.join(EDITOR, "ui_intake_dup.js"), "utf8"))(global);
new Function("window", fs.readFileSync(path.join(EDITOR, "ui_intake.js"), "utf8"))(global);

const layoutCss = fs.readFileSync(path.join(EDITOR, "layout.css"), "utf8");
const indexHtml = fs.readFileSync(path.join(EDITOR, "index.html"), "utf8");
const pluginJs = fs.readFileSync(path.join(EDITOR, "plugin.js"), "utf8");
const uiDomJs = fs.readFileSync(path.join(EDITOR, "ui_dom.js"), "utf8");

function block(selector) {
  const pattern = new RegExp(selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    + "\\s*\\{([^}]*)\\}", "m");
  const match = pattern.exec(layoutCss);
  assert(match, "缺少样式：" + selector);
  return match[1];
}

function walk(node, visit) {
  visit(node);
  (node.childNodes || []).forEach((child) => walk(child, visit));
}

// ---------- 最小依赖：只喂给 ui_intake.create() ----------

function makeDom() {
  return {
    basketEl: makeEl("div"),
    basketEmptyEl: makeEl("div"),
    basketFileEl: makeEl("input"),
    basketFootEl: makeEl("div"),
    basketGoEl: makeEl("button"),
    basketListEl: makeEl("ul"),
    root: makeEl("div"),
  };
}

function makeIntake(state, dom) {
  return global.JzoEditorIntake.create({
    coreState: { state },
    cropOpen: () => false,
    dock() {},
    dockWarn() {},
    el: makeEl,
    errorDetail: () => "",
    hostCall: () => Promise.resolve({}),
    modelGate: () => true,
    panelSay() {},
    publish() {},
    refreshBatches() {},
    surfaceReport: null,
    dom,
    batchIcon: global.JzoEditorBatchView.icon,
  });
}

const state = { basket: [] };
const dom = makeDom();
const intake = makeIntake(state, dom);

function renderWithName(name, type) {
  state.basket = [{
    id: "b1",
    name,
    type: type || "application/pdf",
    size: 1,
    file: {},
    bitmap: null,
    thumb: null,
  }];
  intake.renderBasket();
  return dom.basketListEl.childNodes[0];
}

// 1. 长卷名：没有 PDF 方块；主体 + 后缀分开，拼起来就是原名。
const LONG_NAME = "河北衡水中学2022-2023学年高一上学期综合素质检测+答案.pdf";
let item = renderWithName(LONG_NAME);
let hasSquare = false;
walk(item, (node) => {
  if (node.className === "ed-basket-icon"
    || node.className === "ed-basket-icon-ext"
    || node.attrs && node.attrs["data-ext"]) hasSquare = true;
});
assert(!hasSquare, "文件名前不许再有 PDF 方块图标");

const kids = item.childNodes;
assert.strictEqual(kids.length, 2, "文档行应只有 文件名窗口 / 右侧控件组 两件");
const titleEl = kids[0];
const sideEl = kids[1];
assert.strictEqual(titleEl.className, "ed-basket-title");
assert.strictEqual(sideEl.className, "ed-basket-side", "删除钮收进右侧控件组，整组贴右对齐");
assert.strictEqual(sideEl.childNodes.length, 1, "普通文档行的控件组里只有删除钮");
const removeEl = sideEl.childNodes[0];
assert.strictEqual(removeEl.className, "ed-basket-x");
const nameEl = titleEl.childNodes[0];
const extEl = titleEl.childNodes[1];
assert.strictEqual(nameEl.className, "ed-basket-name");
assert.strictEqual(extEl.className, "ed-basket-ext");
assert.strictEqual(extEl.textContent, ".pdf", "后缀必须以文字形式显示");
assert.strictEqual(nameEl.textContent, LONG_NAME.slice(0, -4), "后缀只出现一次，不重复");
assert.strictEqual(nameEl.textContent + extEl.textContent, LONG_NAME);
assert.strictEqual(titleEl.title, LONG_NAME, "悬停仍看得到全名");

// 2. 删除钮：与批次列表同一只垃圾桶图标（同一路径、同一 class）。
assert.strictEqual(removeEl.getAttribute("data-icon"), "trash");
const refIcon = global.JzoEditorBatchView.icon("trash");
const refPath = refIcon.childNodes[0].getAttribute("d");
const basketSvg = removeEl.childNodes[0];
assert(basketSvg, "删除钮必须画上垃圾桶 SVG");
assert.strictEqual(basketSvg.getAttribute("class"), refIcon.getAttribute("class"),
  "收集筐删除图标必须复用批次列表的 .ed-batch-icon");
assert.strictEqual(basketSvg.childNodes[0].getAttribute("d"), refPath,
  "收集筐与批次列表必须是同一份图标路径，不许两套画法");
assert.strictEqual(removeEl.getAttribute("aria-label"), "移除 " + LONG_NAME);

// 删除钮在裁切窗口之后的右侧控件组里（DOM 顺序），自己不被裁。
assert.strictEqual(kids.indexOf(titleEl), 0);
assert.strictEqual(kids.indexOf(sideEl), 1);
assert(sideEl.contains(removeEl), "删除钮必须挂在右侧控件组内");
assert.strictEqual(sideEl.childNodes.indexOf(removeEl), sideEl.childNodes.length - 1,
  "删除钮排在右侧控件组最后，紧贴行右端");

const css = {
  body: block(".ed-batches-body"),
  batchCol: block(".ed-batch-col"),
  basketCol: block(".ed-basket-col"),
  basket: block(".ed-basket"),
  list: block(".ed-basket-list"),
  listScrollbar: block(".ed-basket-list::-webkit-scrollbar"),
  item: block(".ed-basket-item"),
  title: block(".ed-basket-title"),
  editing: block(".ed-basket-title.ed-basket-editing"),
  side: block(".ed-basket-side"),
  renameInput: block(".ed-basket-rename"),
  name: block(".ed-basket-name"),
  ext: block(".ed-basket-ext"),
  dup: block(".ed-basket-dup"),
  again: block(".ed-basket-again"),
  remove: block(".ed-basket-x"),
  hitArea: block(".ed-basket-x::after"),
};

// 两栏布局：左栏吃剩余宽度，右栏按内容收缩（50% 必须落在右栏容器上）。
assert(/display\s*:\s*flex/.test(css.body), "两栏容器必须是 flex（grid 定死份额，筐永远只有 240px）");
assert(!/display\s*:\s*grid/.test(css.body), "两栏容器不许再回到 grid");
assert(!/grid-template-columns/.test(css.body), "右栏份额不再由 grid-template-columns 定死");
assert(/flex\s*:\s*1 1 0/.test(css.batchCol), "左栏必须 flex:1 1 0 吃掉剩余宽度");
assert(/min-width\s*:\s*0/.test(css.batchCol), "左栏必须允许收缩，长批次名才不会撑破版面");
assert(/flex\s*:\s*0 0 auto/.test(css.basketCol), "右栏不参与拉伸，宽度由筐里的文件名决定");
assert(/width\s*:\s*max-content/.test(css.basketCol),
  "右栏按内容收缩：筐里的文件名多长右栏就多宽，不再钉死 1.618fr:1fr");
assert(/max-width\s*:\s*50%/.test(css.basketCol),
  "右栏最宽只到主区一半（50% 相对整个 .ed-batches-body）");
assert(/min-width\s*:\s*240px/.test(css.basketCol),
  "空筐 / 最短名时右栏收在 240px（原分栏拖动的最窄右栏）");

// 收集筐填满右栏：宽度/上限都不在筐上算（挂在筐上会相对右栏解析，被 240px 顶成死宽）。
assert(/width\s*:\s*100%/.test(css.basket), "收集筐必须填满右栏（宽度由右栏算好）");
assert(/min-width\s*:\s*0/.test(css.basket), "筐上不再需要自己的 240px 下限");
assert(/max-width\s*:\s*none/.test(css.basket), "筐上不再挂宽度上限");
assert(!/max-width\s*:\s*50%/.test(css.basket),
  "筐上不许再挂 max-width:50%：那是相对右栏解析，min-width 会胜出，筐恒为 240px");
assert(!/min-width\s*:\s*240px/.test(css.basket), "240px 下限归右栏容器，筐上不再重复");
assert(!/width\s*:\s*fit-content/.test(css.basket), "筐不再自己量 fit-content");
assert(/margin-left\s*:\s*auto/.test(css.basket), "收集框必须吸在右栏右侧，贴着辅助栏");
assert(/overflow-x\s*:\s*hidden/.test(css.list), "收集筐不许出现横向滚动");
assert(/overflow-y\s*:\s*auto/.test(css.list), "竖向滚动仍要可用（滚轮/触摸）");
assert(/scrollbar-width\s*:\s*none/.test(css.list), "收集筐隐藏竖向滚动条（Firefox）");
assert(/display\s*:\s*none/.test(css.listScrollbar), "收集筐隐藏竖向滚动条（Chromium/WebKit）");
assert(/width\s*:\s*0/.test(css.listScrollbar), "WebKit 滚动条宽度归零，不占横向宽度");
assert(/padding\s*:\s*0\s*;/.test(css.list), "原为滚动条预留的右内边距收回来，行更宽");
assert(/display\s*:\s*flex/.test(css.item), "文件行排成一行：缩略图 / 文件名窗口 / 右侧控件组");
assert(/padding\s*:\s*0/.test(css.item), "文件行不留左内边距：名字从虚线框内边距开始");
assert(/border\s*:\s*0/.test(css.item), "文件行外面不许再套矩形边框");
assert(/background\s*:\s*transparent/.test(css.item), "文件行外面不许再铺底色");
assert(!/border-radius/.test(css.item), "文件行不再画圆角内框");
assert(!/\.ed-basket-item\[data-dup="1"\]/.test(layoutCss), "查重行也不再套内层框");
assert(/overflow\s*:\s*hidden/.test(css.title), "文件名窗口超出部分必须直接裁掉");
assert(/white-space\s*:\s*nowrap/.test(css.title), "文件名窗口单行，不许换行");
assert(/text-overflow\s*:\s*clip/.test(css.title), "裁切用 clip，不许出现省略号");
assert(/min-width\s*:\s*0/.test(css.title), "窗口必须允许收缩，长名才不会撑破收集框");
assert(/flex\s*:\s*1 1 auto/.test(css.title), "文件名窗口吃掉中间余量，把右侧控件组顶到行尾");
assert(/overflow\s*:\s*visible/.test(css.editing), "改名时窗口不再裁切输入框");
assert(/width\s*:\s*100%/.test(css.renameInput), "改名输入框占满窗口");
assert(/white-space\s*:\s*nowrap/.test(css.name), "文件名单行显示，不许换行");
assert(!/overflow-wrap|white-space\s*:\s*normal/.test(css.name),
  "文件名不许再允许折行");
assert(/display\s*:\s*inline/.test(css.ext), "后缀跟名字同一段行内文本");
assert(/display\s*:\s*flex/.test(css.side), "右侧控件组横向排布");
assert(/align-items\s*:\s*center/.test(css.side), "标签 / 按钮 / 删除纵向居中");
assert(/margin-left\s*:\s*auto/.test(css.side), "右侧控件组整组贴右对齐");
assert(/justify-content\s*:\s*flex-end/.test(css.side), "组内控件靠右收齐");
assert(/flex-wrap\s*:\s*nowrap/.test(css.side), "组内控件不随便换行");
assert(/white-space\s*:\s*nowrap/.test(css.dup), "查重标签单行显示不折行");
assert(/overflow\s*:\s*hidden/.test(css.dup) && /text-overflow\s*:\s*ellipsis/.test(css.dup),
  "窄屏下查重标签可收缩裁切，不撑破行");
assert(/white-space\s*:\s*nowrap/.test(css.again), "【仍要导入】不换行");
assert(/width\s*:\s*2em/.test(css.remove), "删除符号视觉占两个字符宽");
assert(/margin-left\s*:\s*0/.test(css.remove), "删除钮间距交给控件组的 gap，不再自己拉 2em");
assert(/flex\s*:\s*none/.test(css.remove), "删除钮不参与收缩，名字再长也不被裁掉");
assert(!/position\s*:\s*absolute/.test(css.remove), "删除钮本体不许绝对定位压住文件名");
assert(/position\s*:\s*absolute/.test(css.hitArea) && /inset\s*:\s*-/.test(css.hitArea),
  "命中区必须由伪元素向外撑大，不占布局");

// 2b. 查重行：查重标签 / 【仍要导入】/ 删除 同处右侧控件组，顺序固定、整组贴右。
state.basket = [{
  id: "bdup", name: "重复卷.pdf", type: "application/pdf", size: 1,
  file: {}, bitmap: null, thumb: null,
  duplicateBatch: "B-318", duplicateDone: true, duplicateApproved: 2,
}];
intake.renderBasket();
item = dom.basketListEl.childNodes[0];
assert.strictEqual(item.childNodes.length, 2, "查重行仍是 文件名窗口 + 右侧控件组");
assert.strictEqual(item.childNodes[0].className, "ed-basket-title");
const dupSide = item.childNodes[1];
assert.strictEqual(dupSide.className, "ed-basket-side");
assert.deepStrictEqual(dupSide.childNodes.map((node) => node.className),
  ["ed-basket-dup", "ed-basket-again", "ed-basket-x"],
  "右侧控件组顺序：查重标签 → 【仍要导入】→ 删除");
assert.strictEqual(dupSide.childNodes[0].textContent, "已录过（B-318）");
assert.strictEqual(dupSide.childNodes[1].textContent, "仍要导入");
assert(dupSide.childNodes[1].getAttribute("aria-label").indexOf("B-318") >= 0,
  "仍要导入必须报出原批次号");
assert.strictEqual(dupSide.childNodes[2].getAttribute("data-icon"), "trash");

// 3. 没有后缀的名字：不凭空补后缀；多点名字只切最后一截。
item = renderWithName("粘贴的文件", "application/octet-stream");
assert.strictEqual(item.childNodes[0].className, "ed-basket-title");
assert.strictEqual(item.childNodes[0].childNodes[0].textContent, "粘贴的文件");
assert.strictEqual(item.childNodes[0].childNodes.length, 1, "无后缀时窗口里只有名字");
item = renderWithName("扫描件.终稿.PDF");
assert.strictEqual(item.childNodes[0].childNodes[0].textContent, "扫描件.终稿");
assert.strictEqual(item.childNodes[0].childNodes[1].textContent, ".PDF");

// 4. 手动拖宽已停用：无分隔条 DOM / 脚本 / CSS，无 col-resize。
assert(!/edBatchSplit|ui_batch_split\.js/.test(indexHtml), "index.html 不许再挂分栏分隔条");
assert(!/JzoEditorBatchSplit/.test(pluginJs), "plugin.js 不许再创建分栏拖动模块");
assert(!/batchSplitEl/.test(uiDomJs), "ui_dom 不许再取分隔条节点");
assert(!/\.ed-batch-split/.test(layoutCss), "layout.css 的分隔条样式必须移除");
assert(!/col-resize/.test(layoutCss), "batch 页不再出现 col-resize 拖宽光标");
assert(!/\.ed-basket-icon/.test(layoutCss), "PDF 方块图标的样式已移除");

// 5. 单击文件名就地改名：预填全名，Enter 提交。
item = renderWithName("原名.pdf");
let title = item.childNodes[0];
fire(title, "click");
let input = title.childNodes[0];
assert(input, "单击文件名必须出现输入框");
assert.strictEqual(input.className, "ed-basket-rename");
assert.strictEqual(input.value, "原名.pdf", "输入框预填当前完整文件名");
assert(/ed-basket-editing/.test(title.className), "改名时窗口进入编辑态");
input.value = "新名字.pdf";
const enterEvent = fire(input, "keydown", { key: "Enter" });
assert.strictEqual(enterEvent.stopped, true,
  "改名回车必须阻止冒泡，重绘移除输入框后不能误弹选文件窗");
assert.strictEqual(state.basket[0].name, "新名字.pdf", "Enter 必须提交改名");
assert.strictEqual(dom.basketListEl.childNodes[0].getAttribute("data-name"), "新名字.pdf");
assert.strictEqual(dom.basketListEl.childNodes[0].childNodes[0].title, "新名字.pdf");
if (typeof File === "function") {
  assert.strictEqual(state.basket[0].file.name, "新名字.pdf",
    "改名必须落到 File 上，上传才用新文件名");
}

// 6. Esc 取消：名字不动。
item = renderWithName("保留.pdf");
title = item.childNodes[0];
fire(title, "click");
input = title.childNodes[0];
input.value = "改坏了.pdf";
fire(input, "keydown", { key: "Escape" });
assert.strictEqual(state.basket[0].name, "保留.pdf", "Esc 必须放弃改名");
assert(!/ed-basket-editing/.test(dom.basketListEl.childNodes[0].childNodes[0].className),
  "Esc 后回到普通显示");

// 7. 失焦提交。
item = renderWithName("失焦旧名.pdf");
title = item.childNodes[0];
fire(title, "click");
input = title.childNodes[0];
input.value = "失焦新名.doc";
fire(input, "blur");
assert.strictEqual(state.basket[0].name, "失焦新名.doc", "失焦必须提交改名");

// 8. 空名不提交（只留空格也算空）。
item = renderWithName("不许清空.pdf");
title = item.childNodes[0];
fire(title, "click");
input = title.childNodes[0];
input.value = "   ";
fire(input, "keydown", { key: "Enter" });
assert.strictEqual(state.basket[0].name, "不许清空.pdf", "空名不得提交");

// 9. 点删除图标：只删除，不触发改名。
item = renderWithName("删除我.pdf");
fire(item.childNodes[1].childNodes[0], "click");
assert.strictEqual(state.basket.length, 0, "删除钮必须照旧移除文件");
assert.strictEqual(dom.basketListEl.childNodes.length, 0, "点删除图标不许出现改名输入框");

// 10. 点文件名不弹选文件窗（画布页才挂的「点框选文件」）。
const state2 = { basket: [], slot: "stage.center" };
const dom2 = makeDom();
const intake2 = makeIntake(state2, dom2);
intake2.wireIntake();
state2.basket = [{
  id: "b2", name: "点我改名.pdf", type: "application/pdf",
  size: 1, file: {}, bitmap: null, thumb: null,
}];
intake2.renderBasket();
const item2 = dom2.basketListEl.childNodes[0];
const title2 = item2.childNodes[0];
fire(dom2.basketEl, "click", { target: title2 });
assert.strictEqual(dom2.basketFileEl._clicks, 0, "点文件名不能弹选文件窗");
fire(dom2.basketEl, "keydown", { target: title2, key: "Enter" });
assert.strictEqual(dom2.basketFileEl._clicks, 0, "文件名上回车不弹选文件窗");
fire(dom2.basketEl, "click", { target: item2 });
assert.strictEqual(dom2.basketFileEl._clicks, 1, "点文件行空白处仍可弹选文件窗");

console.log("test_editor_basket_ui.js OK");
