/**
 * 讲题台渲染回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_lecture_render.js
 *
 * 钉住：一题多解逐条渲染且主解在前带标题、无 solutions 回退单值 solution、
 * 答案/暂无解析占位、题干/选项/配图安全渲染（远程与非法地址不加载）、
 * 题干文本始终按纯文本落 DOM（尖括号不能变 HTML）。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.lecture/dist");

function makeEl(tag) {
  const node = {
    tagName: String(tag).toUpperCase(),
    children: [],
    className: "",
    textContent: "",
    innerHTML: "",
    attrs: {},
    style: {},
    parentNode: null,
    appendChild(child) {
      this.children.push(child);
      child.parentNode = this;
      return child;
    },
    replaceChild(next, previous) {
      const index = this.children.indexOf(previous);
      if (index >= 0) this.children[index] = next;
      next.parentNode = this;
      previous.parentNode = null;
      return previous;
    },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    getAttribute(key) { return this.attrs[key] === undefined ? null : this.attrs[key]; },
    addEventListener() {},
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
  createElement: makeEl,
  createTextNode: (text) => ({
    nodeValue: String(text), textContent: String(text), children: [], parentNode: null,
  }),
};
const mathCalls = [];
let mathAvailable = true;
global.JzoMath = {
  render(tex, display) {
    mathCalls.push({ tex, display: Boolean(display) });
    return mathAvailable ? '<svg data-tex="' + tex + '"></svg>' : "";
  },
};

for (const file of ["core_session.js", "ui_rich.js"]) {
  new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global);
}
const Core = global.JzoLectureCore;
const Rich = global.JzoLectureRich;

function textOf(node) {
  if (!node) return "";
  if (node.tagName === "#TEXT" || (!node.tagName && node.textContent)) return node.textContent;
  const own = node.tagName && node.textContent ? node.textContent : "";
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

// ---------- 1. 地址守卫 ----------
assert.strictEqual(Rich.safeUri("/static/uploads/a.png"), "/static/uploads/a.png");
assert.strictEqual(Rich.safeUri("/static/pending/b.png"), "/static/pending/b.png");
assert.strictEqual(Rich.safeUri("asset://img_abc"), "asset://img_abc");
["https://evil.example/a.png", "http://x/a.png", "data:image/png;base64,AA", "file:///C:/a.png",
  "javascript:alert(1)", "/static/uploads/../secret.png", "/static/uploads/a b.png", ""].forEach((uri) => {
  assert.strictEqual(Rich.safeUri(uri), "", "非法地址必须被拒绝：" + uri);
});

// ---------- 2. 题干、选项与配图 ----------
const stemQuestion = {
  type: "single_choice",
  stem: "已知 $x=1$，如图 ![题干图](/static/uploads/q1.png) <img src=x onerror=alert(1)>",
  options: [
    { key: "A", content: "选项甲 $\\dfrac{1}{2}$", image_ids: ["img_opt_a"] },
    { key: "B", content: "选项乙" },
  ],
  images: [
    { id: "img_1", role: "stem", uri: "/static/uploads/q1.png" },
    { id: "img_2", role: "stem", uri: "https://evil.example/x.png" },
    { id: "img_opt_a", role: "option", option_key: "A", uri: "/static/uploads/oa.png" },
  ],
};
const stemView = Rich.buildStemOptionsView(stemQuestion);
assert.strictEqual(byClass(stemView, "lc-option").length, 2);
const stemText = textOf(stemView);
assert.match(stemText, /选项甲/);
assert.match(stemText, /选项乙/);
assert.match(stemText, /<img src=x onerror=alert\(1\)>/, "尖括号必须按纯文本显示，不能变成元素");
const imgs = findAll(stemView, (node) => node.tagName === "IMG");
assert.deepStrictEqual(imgs.map((node) => node.src).sort(),
  ["/static/uploads/oa.png", "/static/uploads/q1.png"],
  "只加载安全托管图；题干已引用的图不重复渲染，远程图不加载");
assert.ok(imgs.every((node) => node.src.indexOf("/static/") === 0));
assert.match(textOf(stemView), /（配图 img_2）/);
assert.ok(mathCalls.some((call) => call.tex === "x=1" && !call.display));

// asset:// 只显示逻辑占位，不当作图片地址加载
const assetView = Rich.buildStemOptionsView({
  stem: "图见下",
  images: [{ id: "img_abc", role: "stem", uri: "asset://img_abc" }],
});
assert.strictEqual(findAll(assetView, (node) => node.tagName === "IMG").length, 0);
assert.match(textOf(assetView), /（配图 img_abc）/);

// ---------- 3. 一题多解渲染 ----------
const multiQuestion = {
  type: "solution",
  stem: "解方程",
  answer: { kind: "text", content: "$x=1$ 或 $x=2$" },
  solution: "求根公式：$x=1$ 或 $x=2$",
  solutions: [
    { title: "解法二", content: "因式分解：$(x-1)(x-2)=0$", is_primary: false },
    { title: "求根公式", content: "求根公式：$x=1$ 或 $x=2$", is_primary: true },
    { title: "", content: "配方法：$(x-3/2)^2=1/4$", is_primary: false },
  ],
};
const multiView = Rich.buildAnswerView(multiQuestion);
const cards = byClass(multiView, "lc-solution");
assert.strictEqual(cards.length, 3, "三条解析必须全部渲染");
assert.deepStrictEqual(byClass(multiView, "lc-solution-title").map(textOf),
  ["求根公式", "解法二", "解法 3"], "主解在前且每条带标题");
assert.strictEqual(byClass(multiView, "lc-badge-primary").length, 1);
assert.ok(cards[0].classList.contains("is-primary"));
assert.ok(!cards[1].classList.contains("is-primary"));
assert.match(textOf(cards[0]), /求根公式/);
assert.match(textOf(cards[1]), /因式分解/);
assert.match(textOf(cards[2]), /配方法/);
const answerText = textOf(byClass(multiView, "lc-answer-body")[0]);
assert.ok(answerText.length > 0);

// ---------- 4. 无 solutions 回退单值 solution ----------
const singleView = Rich.buildAnswerView({
  answer: { kind: "text", content: "3" },
  solution: "由题意得 $x=3$。",
});
const singleCards = byClass(singleView, "lc-solution");
assert.strictEqual(singleCards.length, 1, "没有 solutions 时退回单值 solution");
assert.strictEqual(textOf(byClass(singleView, "lc-solution-title")[0]), "解析");
assert.match(textOf(singleCards[0]), /由题意得/);
assert.match(textOf(byClass(singleView, "lc-answer-body")[0]), /3/);

// ---------- 5. 空答案/空解析占位 ----------
const emptyView = Rich.buildAnswerView({ type: "solution", stem: "无答案题" });
assert.match(textOf(emptyView), /（暂无答案）/);
assert.match(textOf(emptyView), /暂无解析/);
assert.strictEqual(byClass(emptyView, "lc-solution").length, 0);

// ---------- 6. 选择题答案与 MathJax 不可用时的源码降级 ----------
const choiceView = Rich.buildAnswerView({
  type: "single_choice",
  answer: { kind: "choice", choice_keys: ["A", "C"] },
  solution: "解析正文",
});
assert.match(textOf(byClass(choiceView, "lc-answer-body")[0]), /A、C/);

mathAvailable = false;
const fallback = Rich.buildStemOptionsView({ stem: "公式 $a+b$" });
assert.match(textOf(fallback), /\$a\+b\$/, "公式引擎不可用时退回源码文本");
mathAvailable = true;

// ---------- 7. 知识点项经命令契约可被讲题台接收 ----------
const cmd = Core.handleCommand("org.jiuzhang.action.view.start_lecture", {
  title: "知识点串讲",
  source: "pending",
  source_id: "pend_1",
  items: [
    { kind: "knowledge", point_id: "tp_kx00000001", title: "函数的单调性", example_ids: ["q_aaaaaaaa"], note: "" },
    { kind: "question", question_id: "q_aaaaaaaa", number: 2, section: "", score: 8, note: "" },
  ],
});
assert.strictEqual(cmd.ok, true);
assert.strictEqual(cmd.session.items[0].kind, "knowledge");
assert.deepStrictEqual(cmd.session.items[0].example_ids, ["q_aaaaaaaa"]);

console.log("ok - 讲题台渲染：多解/单解/空占位/配图守卫/知识点命令全部通过");
