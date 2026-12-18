/**
 * 渲染栏配图浮动工具条回归（Node 直跑，最小 DOM 替身）。
 *
 *   node tests/test_editor_image_tools.js
 *
 * 钉住：单击题干/选项/解析行内配图浮出四颗按钮；空白点击/Esc 收起；缩放有上下限
 * 且只改显示；删除按位置改引用（题面/选项/解析）；拉黑=调用宿主 asset.blacklist
 * 成功后删除；点按钮不触发别处行为；整题裁图（figure.ed-q-image）不挂工具条。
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
    focus() {
      global.document.activeElement = node;
      node.focused = true;
    },
    getBoundingClientRect() {
      if (this.tagName === "IMG") return { left: 20, right: 140, top: 30, bottom: 120 };
      return { left: 0, right: 600, top: 0, bottom: 400 };
    },
  };
  node.classList = {
    contains(name) { return String(node.className || "").split(/\s+/).indexOf(name) >= 0; },
    add(name) {
      if (!this.contains(name)) node.className = (node.className ? node.className + " " : "") + name;
    },
    remove(name) {
      node.className = String(node.className || "").split(/\s+/)
        .filter((part) => part && part !== name).join(" ");
    },
  };
  return node;
}

const documentListeners = {};
const documentBody = makeEl("body");
global.document = {
  body: documentBody,
  activeElement: null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (ns, tag) => makeEl(tag),
  createTextNode: makeText,
  addEventListener(type, handler) {
    (documentListeners[type] = documentListeners[type] || []).push(handler);
  },
};
global.addEventListener = function () {};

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

function fireDocument(type, target, extra) {
  const event = Object.assign({
    type, target,
    prevented: false, stopped: false,
    preventDefault() { this.prevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra || {});
  for (const handler of documentListeners[type] || []) handler(event);
  return event;
}

function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.nodeValue;
  let text = String(node.textContent || "");
  (node.childNodes || []).forEach((child) => { text += textOf(child); });
  return text;
}

function hasClass(node, name) {
  return Boolean(node && node.nodeType === 1
    && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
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

// 工具条四颗图标共用的同一套描边口径：24 网格、18px、只描边、1.8 线宽、圆头圆角。
const ICON_ATTRS = [
  ["viewBox", "0 0 24 24"],
  ["width", "18"],
  ["height", "18"],
  ["fill", "none"],
  ["stroke", "currentColor"],
  ["stroke-width", "1.8"],
  ["stroke-linecap", "round"],
  ["stroke-linejoin", "round"],
];

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/core_rich.js"), "utf8"))(global);
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_image_tools.js"), "utf8"))(global);

const rich = global.JzoEditorRich.create({});
const STEM_URI = "/static/pending/pimg_stem.png";
const OPTION_URI = "/static/pending/pimg_opt.png";
const ANALYSIS_URI = "/static/pending/pimg_sol.png";
const FIGURE_URI = "/static/pending/pimg_fig.png";

function makeItem() {
  const source = "\\begin{question}\n题干 ![](" + STEM_URI + ")\n"
    + "\\begin{choices}\n  \\item A ![](" + OPTION_URI + ")\n  \\item B\n\\end{choices}\n"
    + "\\end{question}\n\n\\begin{solution}\n解析 ![](" + ANALYSIS_URI + ")\n\\end{solution}\n";
  return {
    source,
    parsed: { type: "single_choice" },
    dirty: false,
    question: {
      stem: "题干 ![](" + STEM_URI + ")",
      options: [
        { key: "A", content: "A ![](" + OPTION_URI + ")", image_ids: ["img_opt"] },
        { key: "B", content: "B" },
      ],
      solution: "解析 ![](" + ANALYSIS_URI + ")",
      images: [
        { id: "img_stem", role: "stem", uri: STEM_URI },
        { id: "img_opt", role: "option", uri: OPTION_URI },
        { id: "img_sol", role: "solution", uri: ANALYSIS_URI },
        { id: "img_fig", role: "stem", uri: FIGURE_URI },
      ],
      extensions: {},
    },
  };
}

function makeBlock(item) {
  const block = makeEl("div", "ed-q-block");
  const figure = makeEl("figure", "ed-q-image");
  const figureImg = makeEl("img");
  figureImg.setAttribute("data-img-uri", FIGURE_URI);
  figureImg.setAttribute("data-img-id", "img_fig");
  figure.appendChild(figureImg);
  block.appendChild(figure);

  const stem = makeEl("div", "ed-q-stem");
  const stemLine = makeEl("p", "ed-line");
  const stemImg = rich.appendImageRef(stemLine, STEM_URI, "题干图", "");
  stem.appendChild(stemLine);
  block.appendChild(stem);

  const list = makeEl("ul", "ed-choices");
  const li = makeEl("li");
  const choiceText = makeEl("span", "ed-choice-text");
  const optionImg = rich.appendImageRef(choiceText, OPTION_URI, "选项 A 配图", "");
  optionImg.setAttribute("data-img-option", "A");
  optionImg.setAttribute("data-img-id", "img_opt");
  li.appendChild(choiceText);
  list.appendChild(li);
  block.appendChild(list);

  const analysis = makeEl("div", "ed-q-analysis");
  const analysisLine = makeEl("p", "ed-line");
  const analysisImg = rich.appendImageRef(analysisLine, ANALYSIS_URI, "解析图", "");
  analysis.appendChild(analysisLine);
  block.appendChild(analysis);

  return { block, figureImg, stemImg, optionImg, analysisImg };
}

function toolButtons(block) {
  const tools = find(block, (node) => hasClass(node, "ed-q-img-tools"));
  if (!tools) return null;
  return {
    tools,
    zoomIn: find(tools, (node) => node.getAttribute && node.getAttribute("data-action") === "zoom-in"),
    zoomOut: find(tools, (node) => node.getAttribute && node.getAttribute("data-action") === "zoom-out"),
    blacklist: find(tools, (node) => node.getAttribute && node.getAttribute("data-action") === "blacklist"),
    remove: find(tools, (node) => node.getAttribute && node.getAttribute("data-action") === "delete"),
    recrop: find(tools, (node) => node.getAttribute && node.getAttribute("data-action") === "recrop"),
  };
}

function confirmParts() {
  const dialog = find(global.document.body, (node) => hasClass(node, "ed-q-img-confirm"));
  if (!dialog) return null;
  return {
    dialog,
    title: find(dialog, (node) => hasClass(node, "ep-modal-title")),
    text: find(dialog, (node) => hasClass(node, "ep-modal-text")),
    cancel: find(dialog, (node) => node.getAttribute && node.getAttribute("data-action") === "cancel"),
    ok: find(dialog, (node) => node.getAttribute && node.getAttribute("data-action") === "confirm"),
  };
}

function makeTools(overrides) {
  const events = [];
  const tools = global.JzoEditorImageTools.create(Object.assign({
    el: makeEl,
    coreState: { state: { ai: { busy: false } } },
    hostCall(method, payload) {
      events.push({ method, payload });
      return Promise.resolve({ ok: true });
    },
    toast(message) { events.push({ toast: message }); },
    refreshRow(index) { events.push({ refresh: index }); },
    refreshSourceCell(index) { events.push({ refreshSource: index }); },
    markDirty() { events.push({ dirty: true }); },
    renderBodyEl: makeEl("div", "render-body"),
    document: global.document,
    window: global,
    icon: null,
  }, overrides || {}));
  return { tools, events };
}

async function flush() {
  await Promise.resolve();
  await Promise.resolve();
}

async function main() {
  // 1. 单击图片浮出四颗按钮；图片带路径标记；点图不冒泡到别处。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools } = makeTools();
    tools.decorate(dom.block, item, 0);
    assert.strictEqual(dom.stemImg.attrs["data-img-uri"], STEM_URI, "core_rich 必须给图片挂路径");
    assert.strictEqual(textOf(dom.block).includes("答案"), false);

    const event = fire(dom.stemImg, "click");
    assert(event.prevented && event.stopped, "点图必须拦掉默认与冒泡");
    const buttons = toolButtons(dom.block);
    assert(buttons, "单击图片必须浮出工具条");
    assert.strictEqual(confirmParts(), null, "单击图片只浮工具条，不许弹确认框");
    assert(buttons.zoomIn && buttons.zoomOut && buttons.blacklist && buttons.remove && buttons.recrop);
    assert.strictEqual(buttons.zoomIn.getAttribute("title"), "放大");
    assert.strictEqual(buttons.zoomOut.getAttribute("title"), "缩小");
    assert.strictEqual(buttons.blacklist.getAttribute("title"), "加入黑名单");
    assert.strictEqual(buttons.remove.getAttribute("title"), "删除");
    assert.strictEqual(buttons.recrop.getAttribute("title"), "重新切图");
    assert.strictEqual(textOf(buttons.recrop), "重新切图", "重新切图必须带可见文字标签");

    // 五颗按钮是同一套内联 SVG 图标：同网格、同尺寸、同线宽、同圆头端点。
    [buttons.zoomIn, buttons.zoomOut, buttons.blacklist, buttons.remove, buttons.recrop].forEach((each) => {
      const icon = find(each, (node) => node.tagName === "SVG");
      assert(icon, "每颗按钮都必须挂内联 SVG 图标");
      assert.strictEqual(icon.getAttribute("class"), "ed-img-icon", "图标必须带 ed-img-icon 类");
      ICON_ATTRS.forEach(([key, want]) => {
        assert.strictEqual(icon.getAttribute(key), want, "图标 " + key + " 必须是 " + want);
      });
      assert(find(icon, (node) => node.tagName === "PATH"), "图标里必须有 path");
    });

    // 黑名单图标改「圆圈 + 斜杠」（no-entry）：圆周段 + 斜线段，不再有旧相框。
    const blackIcon = find(buttons.blacklist, (node) => node.tagName === "SVG");
    const blackPath = find(blackIcon, (node) => node.tagName === "PATH");
    const blackD = String(blackPath.getAttribute("d") || "");
    assert(blackD.indexOf("a7.5 7.5") >= 0, "黑名单必须是圆圈：path 里要有圆周弧 a7.5 7.5");
    assert(blackD.indexOf("M7 17 17 7") >= 0, "黑名单必须有斜杠：path 里要有 M7 17 17 7");
    assert(blackD.indexOf("M4 5.5") < 0, "黑名单不能再是旧的矩形相框");
    assert(hasClass(dom.stemImg, "ed-img-pick"), "选中的图片要有描边标记");
    assert.strictEqual(dom.block.childNodes.indexOf(buttons.tools),
      dom.block.childNodes.length - 1, "工具条挂在题块里（绝对定位）");

    // 空白点击收起
    fireDocument("mousedown", makeEl("div", "elsewhere"));
    assert.strictEqual(toolButtons(dom.block), null, "点空白必须收起工具条");
    assert(!hasClass(dom.stemImg, "ed-img-pick"));

    // Esc 收起
    fire(dom.optionImg, "click");
    assert(toolButtons(dom.block), "再次单击应浮出工具条");
    fireDocument("keydown", makeEl("div"), { key: "Escape" });
    assert.strictEqual(toolButtons(dom.block), null, "Esc 必须收起工具条");
  }

  // 2. 缩放：只改显示上限；上下限 0.5–3，到界按钮置灰。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools } = makeTools();
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    let buttons = toolButtons(dom.block);

    for (let i = 0; i < 12; i += 1) fire(buttons.zoomIn, "click");
    assert.strictEqual(tools.scaleOf(dom.stemImg), 3, "放大上限 3 倍");
    assert.strictEqual(dom.stemImg.style.maxHeight, String(150 * 3) + "px");
    assert(buttons.zoomIn.getAttribute("disabled") === "disabled", "到上限后放大键置灰");

    for (let i = 0; i < 20; i += 1) fire(buttons.zoomOut, "click");
    assert.strictEqual(tools.scaleOf(dom.stemImg), 0.5, "缩小下限 0.5 倍");
    assert.strictEqual(dom.stemImg.style.maxHeight, String(150 * 0.5) + "px");
    assert(buttons.zoomOut.getAttribute("disabled") === "disabled", "到下限后缩小键置灰");
    assert.strictEqual(item.source.includes(STEM_URI), true, "缩放不许动源码");
    assert.strictEqual(item.question.stem.includes(STEM_URI), true, "缩放不许动文档");

    // 整题裁图不走配图工具条：点它不浮四颗按钮，也不改显示尺寸。
    fireDocument("mousedown", makeEl("div", "elsewhere"));
    fire(dom.figureImg, "click");
    assert.strictEqual(toolButtons(dom.block), null, "整题裁图不许浮配图工具条");
    assert(!dom.figureImg.style.maxWidth, "整题裁图不接受配图缩放");
  }

  // 3. 删除题面内联图：先确认；取消不动，确认后才只删题面引用。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools, events } = makeTools();
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    const buttons = toolButtons(dom.block);
    const event = fire(buttons.remove, "click");
    assert(event.stopped, "点按钮不许冒泡");

    let parts = confirmParts();
    assert(parts, "点删除必须先弹确认");
    assert.strictEqual(textOf(parts.title), "删除这张配图？");
    assert(textOf(parts.text).indexOf("仅从本题删除") >= 0
      && textOf(parts.text).indexOf("不加入黑名单") >= 0, "删除确认文案必须与拉黑区分");
    assert.strictEqual(textOf(parts.ok), "删除");
    assert.strictEqual(global.document.activeElement, parts.cancel, "默认焦点必须在取消");
    assert.strictEqual(item.source.includes(STEM_URI), true, "确认前只许弹窗，不许删图");
    assert.strictEqual(events.some((each) => each.refresh === 0 || each.dirty), false,
      "取消前不许刷新/标脏");

    fire(parts.cancel, "click");
    assert.strictEqual(confirmParts(), null, "取消后弹窗收起");
    assert.strictEqual(item.source.includes(STEM_URI), true, "取消后图必须原样保留");
    assert(toolButtons(dom.block), "取消后工具条保留");

    // Esc 同样只取消。
    fire(toolButtons(dom.block).remove, "click");
    fireDocument("keydown", global.document.activeElement, { key: "Escape" });
    assert.strictEqual(confirmParts(), null, "Esc 必须取消弹窗");
    assert.strictEqual(item.source.includes(STEM_URI), true, "Esc 取消后图必须原样保留");

    // 点遮罩同样只取消。
    fire(toolButtons(dom.block).remove, "click");
    parts = confirmParts();
    fire(parts.dialog, "click");
    assert.strictEqual(confirmParts(), null, "点遮罩必须取消弹窗");
    assert.strictEqual(item.source.includes(STEM_URI), true, "遮罩取消后图必须原样保留");

    // 确认后才真正删除；连点也只删一次。
    fire(toolButtons(dom.block).remove, "click");
    parts = confirmParts();
    fire(parts.ok, "click");
    fire(parts.ok, "click");
    assert.strictEqual(confirmParts(), null, "确认后弹窗收起");
    assert.strictEqual(events.filter((each) => each.refresh === 0).length, 1,
      "连点删除确认只许删一次");
    assert(events.some((each) => each.refreshSource === 0),
      "删除配图后必须同步刷新源码栏，源码栏不许留着旧地址");
    assert.strictEqual(item.source.includes(STEM_URI), false, "源码里的题面图必须删掉");
    assert.strictEqual(item.source.includes(OPTION_URI), true, "选项图不许误删");
    assert.strictEqual(item.source.includes(ANALYSIS_URI), true, "解析图不许误删");
    assert.strictEqual(item.question.stem.includes(STEM_URI), false);
    assert.strictEqual(item.question.solution.includes(ANALYSIS_URI), true);
    assert.strictEqual(item.parsed, null, "删除后必须让解析缓存失效");
    assert.strictEqual(item.dirty, true);
    assert(events.some((each) => each.refresh === 0), "必须刷新这一行");
    assert(events.some((each) => each.dirty), "必须标脏");
    assert.strictEqual(toolButtons(dom.block), null, "删除后工具条收起");
  }

  // 4. 删除选项图：选项 image_ids 与源码第 1 个 \item 同时清；纯图选项不误伤正文。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools } = makeTools();
    tools.decorate(dom.block, item, 0);
    fire(dom.optionImg, "click");
    fire(toolButtons(dom.block).remove, "click");
    fire(confirmParts().ok, "click");
    assert.deepStrictEqual(item.question.options[0].image_ids, [], "选项 image_ids 必须摘掉这张图");
    assert.strictEqual(item.question.options[0].content.includes(OPTION_URI), false);
    assert.strictEqual(item.question.options[0].content.includes("A"), true, "正文文字不能丢");
    assert.strictEqual(item.source.includes(OPTION_URI), false, "源码选项项里的图必须删掉");
    assert.strictEqual(item.source.includes(STEM_URI), true, "题面图不许误删");
    assert.strictEqual(item.question.options[1].content, "B", "别的选项不许动");
  }

  // 5. 删除解析图：只动 solution 环境。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools } = makeTools();
    tools.decorate(dom.block, item, 0);
    fire(dom.analysisImg, "click");
    fire(toolButtons(dom.block).remove, "click");
    fire(confirmParts().ok, "click");
    assert.strictEqual(item.question.solution.includes(ANALYSIS_URI), false);
    assert.strictEqual(item.source.includes(ANALYSIS_URI), false);
    assert.strictEqual(item.source.includes(STEM_URI), true, "题面图不许误删");
    assert.strictEqual(item.source.includes(OPTION_URI), true, "选项图不许误删");
    assert.strictEqual(item.source.includes("\\begin{solution}"), true, "环境骨架不能坏");
  }

  // 6. 整题裁图不归配图工具条管：点它不弹工具条、不弹确认、不改文档（裁边归 ui_crop_trim）。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools } = makeTools();
    tools.decorate(dom.block, item, 0);
    const before = item.source;
    const imagesBefore = item.question.images.length;
    fire(dom.figureImg, "click");
    assert.strictEqual(toolButtons(dom.block), null, "整题裁图不许出现配图工具条");
    assert.strictEqual(confirmParts(), null, "整题裁图不许弹删除/拉黑确认");
    assert.strictEqual(item.source, before, "源码不动");
    assert.strictEqual(item.question.images.length, imagesBefore, "文档图片清单不动");
  }

  // 7. 黑名单：先确认；取消不调接口；确认后才调宿主并删图。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools, events } = makeTools();
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    const buttons = toolButtons(dom.block);
    const event = fire(buttons.blacklist, "click");
    assert(event.stopped);

    let parts = confirmParts();
    assert(parts, "点拉黑必须先弹确认");
    assert.strictEqual(textOf(parts.title), "加入黑名单并删除这张图？");
    assert(textOf(parts.text).indexOf("同时从本题删除") >= 0
      && textOf(parts.text).indexOf("内容指纹") >= 0
      && textOf(parts.text).indexOf("sha256") >= 0
      && textOf(parts.text).indexOf("感知哈希") >= 0
      && textOf(parts.text).indexOf("自动拦截") >= 0, "拉黑确认必须讲清后果");
    assert(textOf(parts.text).includes(
      "以后识别/入库会按内容指纹（sha256 + 感知哈希）自动拦截这张图及其相似变体。"),
    "拉黑文案整句必须一字不动");
    assert.strictEqual(textOf(parts.ok), "确认拉黑");
    assert.strictEqual(global.document.activeElement, parts.cancel, "默认焦点必须在取消");

    fire(parts.cancel, "click");
    await flush();
    assert.strictEqual(confirmParts(), null);
    assert.strictEqual(events.filter((each) => each.method === "asset.blacklist").length, 0,
      "取消拉黑不许调宿主");
    assert.strictEqual(item.source.includes(STEM_URI), true, "取消拉黑不许删图");
    assert(toolButtons(dom.block), "取消后工具条保留");

    fire(toolButtons(dom.block).blacklist, "click");
    parts = confirmParts();
    fire(parts.ok, "click");
    await flush();
    const calls = events.filter((each) => each.method === "asset.blacklist");
    assert.strictEqual(calls.length, 1, "确认后只调一次 asset.blacklist");
    assert.deepStrictEqual(calls[0].payload, { uri: STEM_URI });
    assert.strictEqual(item.source.includes(STEM_URI), false, "拉黑成功后必须删除");
    assert(events.some((each) => each.refreshSource === 0),
      "拉黑后源码栏必须同步删掉图片地址");
    assert.strictEqual(item.question.stem.includes(STEM_URI), false);
    assert.strictEqual(toolButtons(dom.block), null);
  }

  // 8. 拉黑失败：图原样留着，工具条还在，提示失败。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools, events } = makeTools({
      hostCall() { return Promise.reject(new Error("宿主没开写权限")); },
    });
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    fire(toolButtons(dom.block).blacklist, "click");
    fire(confirmParts().ok, "click");
    await flush();
    assert.strictEqual(item.source.includes(STEM_URI), true, "拉黑失败不许删图");
    assert(toolButtons(dom.block), "失败后工具条保留，老师可改用删除");
    assert(events.some((each) => String(each.toast || "").indexOf("加入黑名单失败") === 0));
  }

  // 8b. 确认按钮连点只执行一次。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools, events } = makeTools();
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    fire(toolButtons(dom.block).blacklist, "click");
    const parts = confirmParts();
    fire(parts.ok, "click");
    fire(parts.ok, "click");
    await flush();
    assert.strictEqual(events.filter((each) => each.method === "asset.blacklist").length, 1,
      "连点确认只许调一次接口");
    assert.strictEqual(events.filter((each) => each.refresh === 0).length, 1,
      "连点确认只许删一次图");
  }

  // 9. AI 忙时不出工具条；点按钮不会重复浮层。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools } = makeTools({ coreState: { state: { ai: { busy: true } } } });
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    assert.strictEqual(toolButtons(dom.block), null, "AI 忙时点图不出工具条");
    assert.strictEqual(confirmParts(), null, "AI 忙时也不许弹确认框");
  }
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const { tools } = makeTools();
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    const first = toolButtons(dom.block);
    fire(first.zoomOut, "click");
    const second = toolButtons(dom.block);
    assert.strictEqual(first.tools, second.tools, "点按钮只操作当前浮层，不重建/不叠加");
    assert.strictEqual(dom.block.childNodes.filter((node) => hasClass(node, "ed-q-img-tools")).length, 1);
    assert.strictEqual(confirmParts(), null, "缩放按钮不许弹确认框");
  }

  // 9b. 【重新切图】：带上当前图的归属信息调重新切图画板，成功即收起工具条；通道缺失给出提示。
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const calls = [];
    const { tools } = makeTools({
      recropImage(targetItem, index, target) {
        calls.push({ same: targetItem === item, index, target });
        return true;
      },
    });
    tools.decorate(dom.block, item, 0);
    fire(dom.stemImg, "click");
    const buttons = toolButtons(dom.block);
    fire(buttons.recrop, "click");
    assert.strictEqual(calls.length, 1, "点重新切图必须调画板一次");
    assert(calls[0].same && calls[0].index === 0);
    assert.deepStrictEqual(calls[0].target, {
      field: "stem", optionKey: "", uri: STEM_URI, imageId: "",
    });
    assert.strictEqual(toolButtons(dom.block), null, "画板打开后工具条收起");

    fire(dom.analysisImg, "click");
    const second = toolButtons(dom.block);
    fire(second.recrop, "click");
    assert.strictEqual(calls[1].target.field, "analysis");
    assert.strictEqual(calls[1].target.uri, ANALYSIS_URI);
  }
  {
    const item = makeItem();
    const dom = makeBlock(item);
    const events = [];
    const { tools } = makeTools({
      recropImage() { return false; },
      toast(message) { events.push(message); },
    });
    tools.decorate(dom.block, item, 0);
    fire(dom.optionImg, "click");
    const buttons = toolButtons(dom.block);
    fire(buttons.recrop, "click");
    assert.strictEqual(events.length, 0, "重新切图不可用时不额外 toast");
    assert(toolButtons(dom.block), "画板没打开时保留工具条");
  }

  // 10. 旧数据把题干图误包成 `$![](path)$`：渲染层必须认成图片，不许原样露文字。
  {
    const line = makeEl("p", "ed-line");
    rich.appendRich(line, "则 $图$ 与 $![](" + STEM_URI + ")$");
    const img = find(line, (node) => node.tagName === "IMG");
    assert(img, "$![](path)$ 必须渲染成 <img>，不许按公式源码外露");
    assert.strictEqual(img.attrs["data-img-uri"], STEM_URI);
    const leaked = find(line, (node) =>
      node.nodeType === 3 && node.nodeValue.indexOf("![](") >= 0);
    assert.strictEqual(leaked, null, "图片 markdown 不许原样漏成文字");
  }

  // 11. 三栏确实把工具条交给了渲染：index.html 先装模块、ui_columns 调 decorate。
  const index = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/index.html"), "utf8");
  assert(index.indexOf("ui_image_tools.js") >= 0
    && index.indexOf("ui_image_tools.js") < index.indexOf("ui_columns.js"),
  "ui_image_tools 必须先于 ui_columns 加载");
  const columns = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_columns.js"), "utf8");
  assert(/imageTools\.decorate\(block, item, index\)/.test(columns));
  const css = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/layout_canvas.css"), "utf8");
  assert(/\.ed-q-img-tools\s*\{[^}]*position\s*:\s*absolute/.test(css), "工具条必须浮动");
  assert(/\.ed-img-pick[^{]*\{[^}]*outline/.test(css), "选中图片必须有描边");
  const toolRule = css.match(/\.ed-img-tool\s*\{[^}]*\}/);
  assert(toolRule, "必须有 .ed-img-tool 基础规则");
  assert(/color\s*:\s*#3a3a3a\s*(?:;|\})/i.test(toolRule[0]),
    "四颗按钮基础色必须是同一深灰 #3A3A3A");
  assert(/\.ed-img-tool\.is-wide\s*\{[^}]*grid-column\s*:\s*1\s*\/\s*-1/.test(css),
    "重新切图必须是整行宽按钮");
  const pluginJs = fs.readFileSync(path.join(ROOT, "src/org.jiuzhang.editor/dist/plugin.js"), "utf8");
  assert(pluginJs.indexOf("recropImage") >= 0 && pluginJs.indexOf("openReplaceBoard") >= 0,
    "plugin.js 必须把重新切图通道接到配图工具条");
  const illustrationJs = fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_illustration.js"), "utf8");
  assert(illustrationJs.indexOf("function openReplaceBoard(") >= 0
    && illustrationJs.indexOf("function replaceAsset(") >= 0,
  "重新切图必须复用配图画板并原地替换配图引用");
  const mathCss = css.match(/\.ed-math\s*\{[^}]*\}/);
  assert(mathCss && /text-indent\s*:\s*0\s*(?:;|\})/.test(mathCss[0]),
    "行内公式 inline-block 必须重置继承的 text-indent，避免缩进行内公式前出现空白");

  console.log("ok - 配图工具条：显示/收起；缩放 0.5–3；删除/拉黑二次确认（取消/Esc/遮罩/连点）；拉黑确认后记账再删；按钮不串行为");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
