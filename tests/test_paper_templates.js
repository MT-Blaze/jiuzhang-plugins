/**
 * 组卷配置与模板回归（Node 直跑，不依赖浏览器）。
 * 旧的「三预设 + DOM 排版内核」模板测试已随 v2.0.0 重写退役；本文件改守新工作台的
 * 四套内置模板、全参数规范化、我的模板校验与默认值口径。
 *
 *   node tests/test_paper_templates.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.paper-gen/dist");

global.window = global;
new Function("window", fs.readFileSync(path.join(DIST, "core_defaults.js"), "utf8"))(global);
const D = global.JzoPaperDefaults;

const presets = D.builtinPresets();
assert.strictEqual(presets.length, 4);
assert.deepStrictEqual(presets.map((item) => item.id), ["exam_19", "exam", "quiz", "practice"]);

const exam19 = D.applyPreset({ title: "我的卷", subtitle: "副标题" }, "exam_19");
assert.strictEqual(exam19.paper_type, "exam_19");
assert.strictEqual(exam19.title, "我的卷", "切换模板保留当前标题");
assert.strictEqual(exam19.subtitle, "副标题");
assert.strictEqual(exam19.components.cover.show_secret, true);
assert.strictEqual(exam19.components.notice.enabled, true);
assert.strictEqual(exam19.components.candidate.enabled, false);
assert.strictEqual(exam19.components.sections.number_mode, "gaokao19");
assert.strictEqual(exam19.components.answer_area.solution_space_cm, 0);
assert.strictEqual(exam19.components.answer_sheet.enabled, true);
assert.strictEqual(exam19.components.page_header.enabled, false);
assert.strictEqual(exam19.components.page_footer.text, "数学  第 {page} 页（共 {pages} 页）");

const regular = D.applyPreset({ title: "常规" }, "exam");
assert.strictEqual(regular.paper_type, "exam");
assert.strictEqual(regular.components.answer_area.solution_space_cm, 7);
assert.strictEqual(regular.components.answer_sheet.enabled, false);
assert.strictEqual(regular.components.sections.number_mode, "continuous");

const quiz = D.applyPreset({}, "quiz");
assert.strictEqual(quiz.components.cover.show_secret, false);
assert.strictEqual(quiz.components.notice.enabled, false);
assert.strictEqual(quiz.components.candidate.enabled, true);
assert.deepStrictEqual(quiz.components.candidate.fields, ["姓名", "班级"]);
assert.strictEqual(quiz.components.answer_area.solution_space_cm, 7);

const practice = D.applyPreset({}, "practice");
assert.strictEqual(practice.components.sections.enabled, false);
assert.strictEqual(practice.components.cover.show_exam_info, false);

// 默认值照搬参考项目
const config = D.normalizeConfig({ paper_type: "exam" }, "exam");
assert.strictEqual(config.page.margin_top, 2.54);
assert.strictEqual(config.page.margin_bottom, 2.54);
assert.strictEqual(config.page.margin_left, 2.54);
assert.strictEqual(config.page.margin_right, 2.54);
assert.deepStrictEqual(config.fonts, { latin: "times", math: "stix", cjk: "fandol" });
assert.strictEqual(config.typography.title_size, 18);
assert.strictEqual(config.typography.title_leading, 24);
assert.strictEqual(config.typography.subject_size, 14);
assert.strictEqual(config.typography.subject_leading, 19);
assert.strictEqual(config.typography.subtitle_size, 10.5);
assert.strictEqual(config.typography.section_size, 11);
assert.strictEqual(config.typography.section_leading, 16);
assert.strictEqual(config.typography.body_size, 10.5);
assert.strictEqual(config.typography.body_leading, 16.38);
assert.strictEqual(config.answer.mode, "with_questions");
assert.strictEqual(config.components.sections.labels.single_choice, "选择题");
assert.strictEqual(config.components.sections.labels.multiple_choice, "多选题");
assert.strictEqual(D.sectionLabel(config, "single_choice", true), "选择题");
assert.strictEqual(D.sectionLabel(config, "single_choice", false), "单选题");
assert.strictEqual(D.sectionLabel(config, "multiple_choice", true), "多选题");

// 非法值回落默认；数值夹紧；字段清洗
const messy = D.normalizeConfig({
  paper_type: "nope",
  page: { margin_top: 99, margin_left: -1 },
  fonts: { latin: "comic", math: "weird", cjk: "unknown" },
  typography: { title_size: 999, body_leading: 1 },
  components: {
    cover: { minutes: 9999, subject: "  " },
    notice: { items: [" 甲 ", "", "乙"] },
    candidate: { fields: "not-array" },
    answer_sheet: { enabled: "yes" },
  },
  scores: { single_choice: 999, solution: 999 },
}, "exam");
assert.strictEqual(messy.paper_type, "exam");
assert.strictEqual(messy.page.margin_top, 6);
assert.strictEqual(messy.page.margin_left, 0.8);
assert.strictEqual(messy.fonts.latin, "times");
assert.strictEqual(messy.fonts.math, "stix");
assert.strictEqual(messy.fonts.cjk, "fandol");
assert.strictEqual(messy.typography.title_size, 60);
assert.strictEqual(messy.typography.body_leading, 6);
assert.strictEqual(messy.components.cover.minutes, 600);
assert.strictEqual(messy.components.cover.subject, "数学");
assert.deepStrictEqual(messy.components.notice.items, ["甲", "乙"]);
assert.deepStrictEqual(messy.components.candidate.fields, ["姓名", "班级", "考号"]);
assert.strictEqual(messy.components.answer_sheet.enabled, false);
assert.strictEqual(messy.scores.single_choice, 100);

// 我的模板：id 形状、名称、config 归一
const tpl = D.normalizeTemplate({
  id: "tpl_demo",
  name: "  我的  小测 ",
  config: { paper_type: "quiz", components: { cover: { show_secret: true } } },
});
assert.strictEqual(tpl.id, "tpl_demo");
assert.strictEqual(tpl.name, "我的 小测");
assert.strictEqual(tpl.builtin, false);
assert.strictEqual(tpl.config.paper_type, "quiz");
assert.throws(() => D.normalizeTemplate({ id: "bad id!", name: "x", config: {} }), /模板 id/);

const doc = D.normalizeConfigDocument({
  active_template_id: "tpl_demo",
  templates: [tpl, { id: "tpl_demo", name: "重复", config: {} }],
  current: tpl.config,
  output: { default_view: "pdf", default_mode: "explain" },
});
assert.strictEqual(doc.templates.length, 1, "重复 id 只留第一套");
assert.strictEqual(doc.active_template_id, "tpl_demo");
assert.strictEqual(doc.output.default_view, "pdf");
assert.strictEqual(doc.current.paper_type, "quiz");

// 分值 / 留白助手
const scoreConfig = D.normalizeConfig({ paper_type: "exam", scores: { single_choice: 6, solution: 13 } }, "exam");
assert.strictEqual(D.scoreFor(scoreConfig, "single_choice"), 6);
assert.strictEqual(D.scoreFor(scoreConfig, "solution"), 13);
assert.strictEqual(D.scoreFor(scoreConfig, "proof"), 12);
assert.strictEqual(D.solutionSpaceFor(scoreConfig, { solution_space_lines: 5 }), 5 * D.SOLUTION_LINE_CM);
assert.strictEqual(D.solutionSpaceFor(scoreConfig, { solution_space_cm: 3.5 }), 3.5);
assert.strictEqual(D.solutionSpaceFor(scoreConfig, {}), 7);
assert.strictEqual(D.solutionSpaceFor(D.normalizeConfig({ paper_type: "exam_19" }, "exam_19"), {}), 0);

console.log("test_paper_templates: OK");
