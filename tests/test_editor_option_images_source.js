/**
 * 编辑端源码栏选项图片地址回归（B-017 第 8 题四幅图选项）。
 *
 *   node tests/test_editor_option_images_source.js
 *
 * 要求：选项图挂在 image_ids 上时，源码栏 \item 后必须写出 ![](uri) 地址；
 * 老师保存回读后地址转回 image_ids，不重复渲染，也不把不认识的上传图从正文里吞掉。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");

global.window = global;
function load(relative) {
  new Function("window", fs.readFileSync(path.join(ROOT, relative), "utf8"))(global);
}

load("src/org.jiuzhang.editor/dist/core_exam_source.js");
load("src/org.jiuzhang.editor/dist/core_save.js");

const exam = global.JzoEditorExamSource.create({});
const coreState = {
  DIFFICULTY_VALUES: ["L2"],
  DRAFT_META_KEY: "d",
  OPTION_KEYS: ["A", "B", "C", "D"],
  STEM_MAX: 8000,
  POINT_LIMIT: 4,
  TYPE_VALUES: ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"],
  panel: {},
  state: {},
};
const coreSave = global.JzoEditorSave.create({
  coreState,
  defaultEntry: () => ({}),
  defaultsOf: () => ({}),
  dock: {},
  hostCall() {},
  keepExtensions: (value) => value,
  markDirty() {},
  panelSay() {},
  parseExamSource: exam.parseExamSource,
  pushReceipt() {},
  queueWorklistSave() {},
  dom: {},
});

const options = [
  { key: "A", content: "", image_ids: ["img_a"] },
  { key: "B", content: "", image_ids: ["img_b"] },
  { key: "C", content: "", image_ids: ["img_c"] },
  { key: "D", content: "", image_ids: ["img_d"] },
];
const images = [
  { id: "img_a", role: "option", option_key: "A", uri: "/static/pending/a.jpg" },
  { id: "img_b", role: "option", option_key: "B", uri: "/static/pending/b.jpg" },
  { id: "img_c", role: "option", option_key: "C", uri: "/static/pending/c.jpg" },
  { id: "img_d", role: "option", option_key: "D", uri: "/static/pending/d.jpg" },
];
const question = {
  type: "single_choice",
  stem: "下列图象可能是\\paren",
  options,
  images,
  extensions: {},
};

const source = exam.buildExamSource(question);
["a", "b", "c", "d"].forEach((name) => {
  assert.ok(source.includes("\\item ![](/static/pending/" + name + ".jpg)"),
    "源码选项应写出图片地址: " + name);
});

const parsed = exam.parseExamSource(source);
assert.strictEqual(parsed.choices.length, 4);
const item = { question, source, extensions: {} };
const rebuilt = coreSave.questionFromParsed(item, parsed, {});
assert.deepStrictEqual(rebuilt.options.map((option) => option.image_ids), [
  ["img_a"], ["img_b"], ["img_c"], ["img_d"],
]);
assert.ok(rebuilt.options.every((option) => option.content === ""),
  "地址转回 image_ids 后正文不能再保留一份 Markdown 图，避免重复渲染");

// 正文文字 + 选项图：文字留在 content，图仍转回 image_ids。
const mixed = {
  type: "single_choice",
  stem: "题干\\paren",
  options: [{ key: "A", content: "如图", image_ids: ["img_a"] }],
  images,
  extensions: {},
};
const mixedSource = exam.buildExamSource(mixed);
assert.ok(mixedSource.includes("\\item 如图\n![](/static/pending/a.jpg)"), mixedSource);
const mixedRebuilt = coreSave.questionFromParsed(
  { question: mixed, source: mixedSource, extensions: {} },
  exam.parseExamSource(mixedSource), {});
assert.strictEqual(mixedRebuilt.options[0].content, "如图");
assert.deepStrictEqual(mixedRebuilt.options[0].image_ids, ["img_a"]);

// 新添加配图写进选项正文的 Markdown 图没有 image 记录，保存时必须原样保留。
const addedSource = source.replace(
  "\\item ![](/static/pending/a.jpg)",
  "\\item ![](/static/uploads/new-a.png)");
const addedRebuilt = coreSave.questionFromParsed(
  { question, source: addedSource, extensions: {} },
  exam.parseExamSource(addedSource), {});
assert.ok(addedRebuilt.options[0].content.includes("![](/static/uploads/new-a.png)"));
assert.strictEqual(addedRebuilt.options[0].image_ids, undefined,
  "老师删掉原选项图地址后，不能再从旧 meta 复活已渲染的 image_ids");

// 同地址已经写在正文里时不重复拼接。
const noDupSource = exam.buildExamSource({
  type: "single_choice",
  stem: "题干\\paren",
  options: [{ key: "A", content: "![](/static/pending/a.jpg)", image_ids: ["img_a"] }],
  images,
  extensions: {},
});
assert.strictEqual((noDupSource.match(/\/static\/pending\/a\.jpg/g) || []).length, 1);

console.log("ok - 选项图片地址写入源码 \\item，保存回读转回 image_ids 且不重复渲染");
