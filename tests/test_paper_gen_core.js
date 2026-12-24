/**
 * 组卷排版核心纯逻辑回归（Node 直跑）：渲染安全、筛选条件、分组配题分配与 AI 选题解析。
 *
 *   node tests/test_paper_gen_core.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.paper-gen/dist");

global.window = global;
global.JzoMath = { render: (tex, display) => '<svg data-tex="' + tex.replace(/"/g, "&quot;") + '" data-display="' + (display ? "1" : "0") + '"></svg>' };
for (const file of ["core_defaults.js", "core_render.js", "core_selection.js"]) {
  new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global);
}
const R = global.JzoPaperRender;
const S = global.JzoPaperSelection;

// ---------- 渲染安全与答案 ----------
const rich = R.renderRich('已知 <script>alert(1)</script> 且 $x^2$ 成立');
assert.ok(rich.indexOf("<script>") < 0);
assert.ok(rich.indexOf("&lt;script&gt;") >= 0);
assert.ok(rich.indexOf("<svg") >= 0);
assert.ok(rich.indexOf("data-display=\"0\"") >= 0);

const blockRich = R.renderRich("$$\\frac{1}{2}$$");
assert.ok(blockRich.indexOf('data-display="1"') >= 0);
const imgOk = R.renderRich("![图](/static/uploads/a.png)");
assert.ok(imgOk.indexOf('<img class="pg-rich-img" src="/static/uploads/a.png"') >= 0);
const imgBlocked = R.renderRich("![x](https://evil.test/a.png)");
assert.ok(imgBlocked.indexOf("evil.test") < 0, "远程图片不得直接进入 img src");
assert.ok(imgBlocked.indexOf("[配图]") >= 0);
assert.ok(R.renderRich("\\paren 与 \\fillin").indexOf("（　）") >= 0);
assert.ok(R.renderRich("\\paren 与 \\fillin").indexOf("____") >= 0);

const solutionQ = {
  id: "q_00000001",
  type: "solution",
  stem: "求 $f(2)$。",
  answer: { kind: "text", content: "$4$" },
  solution: "旧版单解析",
  solutions: [
    { title: "代入法", content: "代入 $x=2$。", is_primary: false },
    { title: "定义法", content: "按定义计算。", is_primary: true },
  ],
  images: [{ id: "img_a", role: "stem", uri: "/static/uploads/a.png", alt: "图" }],
};
assert.deepStrictEqual(R.solutionEntries(solutionQ).map((item) => item.title), ["定义法", "代入法"]);
assert.strictEqual(R.answerText(solutionQ), "$4$");
const answerHtml = R.answerHtml(solutionQ);
assert.ok(answerHtml.indexOf("定义法") < answerHtml.indexOf("代入法"));
assert.ok(answerHtml.indexOf("答案") >= 0);
assert.ok(answerHtml.indexOf("按定义计算") >= 0);
const fallback = { id: "q_00000002", type: "solution", stem: "x", solution: "唯一解析" };
assert.strictEqual(R.solutionEntries(fallback).length, 1);
assert.ok(R.answerHtml(fallback).indexOf("唯一解析") >= 0);

const choiceQ = {
  id: "q_00000003", type: "single_choice", stem: "选一个 $1+1=$（ ）",
  options: [{ key: "A", content: "1" }, { key: "B", content: "2", image_ids: ["img_b"] }],
  answer: { kind: "choice", choice_keys: ["B"] },
  images: [{ id: "img_b", role: "option", option_key: "B", uri: "/static/uploads/b.png" }],
};
assert.strictEqual(R.choiceBlank(choiceQ.stem), "选一个 $1+1=$");
const optionsHtml = R.optionsHtml(choiceQ);
assert.ok(optionsHtml.indexOf("pg-option") >= 0);
assert.ok(optionsHtml.indexOf("/static/uploads/b.png") >= 0);
assert.strictEqual(R.answerText(choiceQ), "B");
const stemHtml = R.stemHtml(choiceQ, { appendChoiceBlank: true, blankText: "（ B ）" });
assert.ok(stemHtml.indexOf("（ B ）") >= 0);

assert.deepStrictEqual(R.questionTags({ taxonomy: { knowledge_names: { kp_a: "函数", kp_b: "导数" } } }), ["函数", "导数"]);
assert.strictEqual(R.sourceText({ source: { paper_title: "联考", year: 2026, question_no: 12 } }), "联考 · 2026 · 第 12 题");

// ---------- 筛选载荷与总结 ----------
const payload = S.buildBankPayload({
  textbook: "11", chapter: "22", topic: "kp_seq", type: "single_choice",
  difficulty: "L3", grade: "高一", keyword: "等比 通项",
  rules: [{ field: "stem", operator: "include", keyword: "数列" },
          { field: "all", operator: "exclude", keyword: "偏题" },
          { field: "bad", operator: "x", keyword: "" }],
}, 2, 20);
assert.strictEqual(payload.page, 2);
assert.strictEqual(payload.q, "等比 通项");
assert.deepStrictEqual(payload.rules, [
  { field: "stem", operator: "include", keyword: "数列" },
  { field: "all", operator: "exclude", keyword: "偏题" },
]);
const chips = S.filterSummary({
  textbook: "1101", chapter: "990001", topic: "kp_seq", type: "single_choice",
  keyword: "等比", rules: [{ field: "stem", operator: "exclude", keyword: "偏题" }],
}, {
  textbooks: [{ id: 1101, name: "必修一", version_name: "人教A版" }],
  chapters: [{ id: 990001, name: "第一章" }],
  knowledge: [{ code: "kp_seq", name: "等比数列" }],
});
assert.ok(chips.some((chip) => chip.label === "册次" && chip.value.indexOf("人教A版") >= 0));
assert.ok(chips.some((chip) => chip.label === "知识点" && chip.value === "等比数列"));
assert.ok(chips.some((chip) => chip.label === "不含题干" && chip.value === "偏题"));
assert.ok(chips.some((chip) => chip.label === "关键词"));

// ---------- 分组配题：最大满足 + 组间去重 + 缺额回报 ----------
function q(id, stem, extra) {
  return Object.assign({ id, type: "solution", stem }, extra || {});
}
const g1 = [q("q_00000001", "题一"), q("q_00000002", "题二"), q("q_00000003", "题三")];
const g2 = [q("q_00000003", "题三"), q("q_00000004", "题四")];
const outcome = S.allocateBlueprint([{ count: 2 }, { count: 2 }], [g1, g2], [], []);
assert.strictEqual(outcome.totalSelected, 4);
assert.strictEqual(outcome.totalRequested, 4);
assert.deepStrictEqual(outcome.reports.map((row) => row.selected), [2, 2]);
assert.strictEqual(new Set(outcome.selected.map((item) => item.id)).size, 4, "同一道题只能出现一次");
assert.deepStrictEqual(outcome.reports.map((row) => row.shortfall), [0, 0]);

const sparse = S.allocateBlueprint([{ count: 2 }, { count: 3 }], [g1, [q("q_00000003", "题三")]], [], []);
assert.strictEqual(sparse.totalSelected, 3);
assert.deepStrictEqual(sparse.reports.map((row) => row.selected), [2, 1]);
assert.deepStrictEqual(sparse.reports.map((row) => row.shortfall), [0, 2]);
assert.strictEqual(sparse.reports[0].allocated_to_other_groups, 1);

const excluded = S.allocateBlueprint([{ count: 2 }], [g1], ["q_00000002"], []);
assert.deepStrictEqual(excluded.selected.map((item) => item.id), ["q_00000001", "q_00000003"]);

const sameContent = [
  [q("q_00000001", "同一道题"), q("q_00000002", "同一道题")],
  [q("q_00000003", "同一道题")],
];
const dedup = S.allocateBlueprint([{ count: 2 }, { count: 1 }], sameContent, [], []);
assert.strictEqual(dedup.totalSelected, 1, "同题干内容去重后只取一题");

assert.throws(() => S.allocateBlueprint([{ count: 31 }], [g1], [], []), /1–30/);
assert.throws(() => S.allocateBlueprint([{ count: 20 }, { count: 20 }], [g1, g2], [], []), /不能超过 30/);
assert.throws(() => S.allocateBlueprint([], [g1], [], []), /至少一组/);

// ---------- AI 选题解析 ----------
const valid = ["q_00000001", "q_00000002", "q_00000003"];
const fenced = '```json\n{"selected_ids":["q_00000002","q_00000001","q_missing_99","q_00000002"],"reason":"覆盖基础与迁移"}\n```';
const parsed = S.parseAiSelection(fenced, valid);
assert.deepStrictEqual(parsed.ids, ["q_00000002", "q_00000001"]);
assert.deepStrictEqual(parsed.invalid, ["q_missing_99"]);
assert.strictEqual(parsed.reason, "覆盖基础与迁移");
const fallbackIds = S.parseAiSelection("我建议选 q_00000003 和 q_00000001，其余略。", valid);
assert.deepStrictEqual(fallbackIds.ids, ["q_00000003", "q_00000001"]);
const none = S.parseAiSelection("没有合适题目", valid);
assert.deepStrictEqual(none.ids, []);

const prompt = S.buildAiPrompt("函数专题，6 道选择题", [q("q_00000001", "函数单调性", { type: "single_choice", difficulty: "L3" })], 6);
assert.ok(prompt.system.indexOf("JSON") >= 0);
assert.ok(prompt.prompt.indexOf("需要选题数量】6") >= 0);
assert.ok(prompt.prompt.indexOf("q_00000001") >= 0);
assert.strictEqual(prompt.limit, 6);

console.log("test_paper_gen_core: OK");
