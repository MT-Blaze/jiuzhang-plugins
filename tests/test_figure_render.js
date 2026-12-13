/**
 * 云端 AI OCR 三类配图的组卷渲染回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_figure_render.js
 *
 * 钉住：题干/解析里的 Markdown 配图（含 /static/pending/）与选项 image_ids
 * 都能进题块；不是同源资源目录的地址一律不渲染。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");

function makeEl(tag) {
  return {
    tagName: String(tag).toUpperCase(),
    children: [],
    className: "",
    textContent: "",
    attrs: {},
    appendChild(node) {
      this.children.push(node);
      node.parentNode = this;
      return node;
    },
    insertBefore(node, ref) {
      const index = this.children.indexOf(ref);
      this.children.splice(index < 0 ? this.children.length : index, 0, node);
      node.parentNode = this;
      return node;
    },
    setAttribute(key, value) {
      this.attrs[key] = value;
    },
    classList: { add() {}, contains() { return false; } },
  };
}

global.window = global;
global.document = {
  createElement: makeEl,
  createTextNode: (text) => ({ nodeValue: String(text), textContent: String(text) }),
};
global.JzoMath = { render: () => "" };

new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.paper-gen/dist/ui_rich.js"), "utf8"))(global);

function imageSources(node) {
  const found = [];
  (function walk(current) {
    if (!current || typeof current !== "object") return;
    if (current.tagName === "IMG") found.push(current.src);
    (current.children || []).forEach(walk);
  })(node);
  return found;
}

const question = {
  id: "p_fig_1",
  stem: "如图![](/static/pending/stem.png)，求面积",
  options: [
    { key: "A", content: "1" },
    { key: "B", content: "", image_ids: ["img_option_b"] },
  ],
  answer: { kind: "choice", choice_keys: ["B"], final: "B" },
  solution: "由图![](/static/pending/solution.png)可知。",
  images: [{
    id: "img_option_b", role: "option", option_key: "B",
    uri: "/static/pending/option-b.png",
  }],
};

const block = global.JzoPaperRich.buildQuestionBlock(question);
assert.deepStrictEqual(imageSources(block).sort(), [
  "/static/pending/option-b.png",
  "/static/pending/solution.png",
  "/static/pending/stem.png",
]);

const unsafe = global.JzoPaperRich.buildQuestionBlock({
  id: "p_bad",
  stem: "![](images/evil.png)",
  options: [],
  solution: "",
});
assert.deepStrictEqual(imageSources(unsafe), []);

console.log("ok - 题干/选项/解析三类配图都能进题块，非白名单地址不渲染");
