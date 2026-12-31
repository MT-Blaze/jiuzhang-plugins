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

// ---------- 教材册次跟随全局设置（学段 / 学科 / 版本） ----------
const scopedCatalog = {
  textbooks: [
    { id: 9101, name: "人教A版·必修第一册", volume_name: "必修第一册", stage: "高中", subject_id: 2, version_id: 3, version_name: "人教A版", grade_name: "高一" },
    { id: 9102, name: "人教A版·必修第二册", volume_name: "必修第二册", stage: "高中", subject_id: 2, version_id: 3, version_name: "人教A版", grade_name: "高一" },
    { id: 9201, name: "人教B版·必修第一册", volume_name: "必修第一册", stage: "高中", subject_id: 2, version_id: 101, version_name: "人教B版", grade_name: "高一" },
    { id: 1308, name: "人教版七年级数学下册", volume_name: "七年级数学下册", stage: "初中", subject_id: 2, version_id: 4, version_name: "人教版", grade_name: "七年级" },
  ],
};
const globalScope = { stage: "高中", subject_id: "2", version_id: "3", subject_name: "数学", version_name: "人教A版" };
assert.strictEqual(S.scopeLabel(globalScope), "高中 · 数学 · 人教A版");
assert.deepStrictEqual(S.textbookOptions(scopedCatalog, globalScope), [
  { value: 9101, label: "必修第一册" },
  { value: 9102, label: "必修第二册" },
]);
const partialScope = { stage: "高中", subject_id: "2", version_id: "", subject_name: "数学", version_name: "" };
assert.deepStrictEqual(S.textbookOptions(scopedCatalog, partialScope).map((item) => item.label), [
  "人教A版 · 必修第一册", "人教A版 · 必修第二册", "人教B版 · 必修第一册",
]);
const unscoped = S.textbookOptions(scopedCatalog, {});
assert.strictEqual(unscoped.length, 4);
assert.strictEqual(unscoped[0].label, "[高中] 人教A版 · 人教A版·必修第一册");
const unmatched = S.textbookOptions(scopedCatalog, { stage: "中职", subject_id: "99", version_id: "999" });
assert.strictEqual(unmatched.length, 4, "全局范围在目录里没有匹配时回退全部册次，避免筛选面板空掉");

// ---------- 知识点三层树：章节池取祖先 + 三级联动 + 任一层级可选 ----------
const treeCatalog = {
  knowledge: [
    { id: 1, code: "m1", name: "函数", parent_id: null, subject_id: 2 },
    { id: 2, code: "m1s1", name: "函数概念", parent_id: 1, subject_id: 2 },
    { id: 3, code: "m1s1k1", name: "定义域", parent_id: 2, subject_id: 2 },
    { id: 4, code: "m1s1k2", name: "值域", parent_id: 2, subject_id: 2 },
    { id: 5, code: "m1s2", name: "函数性质", parent_id: 1, subject_id: 2 },
    { id: 6, code: "m1s2k1", name: "单调性", parent_id: 5, subject_id: 2 },
    { id: 7, code: "m2", name: "数列", parent_id: null, subject_id: 2 },
    { id: 8, code: "m2k1", name: "等差数列", parent_id: 7, subject_id: 2 },
  ],
  chapter_knowledge: [
    { chapter_id: 10, point_id: 3 },
    { chapter_id: 10, point_id: 4 },
    { chapter_id: 10, point_id: 6 },
  ],
};
const pool = S.chapterPointPool(treeCatalog, 10);
assert.deepStrictEqual(pool.map((item) => item.id), [1, 2, 3, 4, 5, 6], "章节下知识点保留关联叶子并补齐祖先");
assert.deepStrictEqual(S.chapterPointPool(treeCatalog, 99).map((item) => item.id), [1, 2, 3, 4, 5, 6, 7, 8], "无映射章节回退全部知识点");
assert.strictEqual(S.knowledgeValue({ id: 1, code: "m1", name: "函数" }), "m1");
assert.strictEqual(S.knowledgeValue({ id: 1, name: "函数" }), "函数");

const emptyCascade = S.knowledgeCascade(pool, "");
assert.deepStrictEqual(emptyCascade.level1.map((item) => item.id), [1], "一级只列根节点");
assert.strictEqual(emptyCascade.level2.length, 0);
assert.deepStrictEqual(emptyCascade.selected, ["", "", ""]);

const rootCascade = S.knowledgeCascade(pool, "m1");
assert.deepStrictEqual(rootCascade.selected, ["m1", "", ""]);
assert.deepStrictEqual(rootCascade.level2.map((item) => item.id), [2, 5], "只选一级时可继续展开二级");
assert.strictEqual(rootCascade.level3.length, 0);

const midCascade = S.knowledgeCascade(pool, "m1s1");
assert.deepStrictEqual(midCascade.selected, ["m1", "m1s1", ""]);
assert.deepStrictEqual(midCascade.level3.map((item) => item.id), [3, 4], "只选二级时可继续展开三级");

const leafCascade = S.knowledgeCascade(pool, "m1s1k2");
assert.deepStrictEqual(leafCascade.selected, ["m1", "m1s1", "m1s1k2"]);
assert.deepStrictEqual(S.knowledgeCascade(pool, "值域").selected, ["m1", "m1s1", "m1s1k2"], "名称也能定位层级");
assert.deepStrictEqual(S.knowledgeCascade(pool, "不存在").selected, ["", "", ""]);
assert.deepStrictEqual(S.knowledgeCascade([{ id: 9, code: "flat", name: "平铺", parent_id: null }], "").level1.map((item) => item.code), ["flat"], "平铺数据仍可在一级选择");

assert.strictEqual(S.knowledgeCascadeValue(rootCascade, 0, ""), "", "清空一级即清空知识点");
assert.strictEqual(S.knowledgeCascadeValue(rootCascade, 0, "m1s2"), "m1s2");
assert.strictEqual(S.knowledgeCascadeValue(midCascade, 1, ""), "m1", "清空二级回退到一级");
assert.strictEqual(S.knowledgeCascadeValue(midCascade, 1, "m1s2"), "m1s2");
assert.strictEqual(S.knowledgeCascadeValue(leafCascade, 2, ""), "m1s1", "清空三级回退到二级");
assert.strictEqual(S.knowledgeCascadeValue(leafCascade, 2, "m1s1k1"), "m1s1k1");
assert.strictEqual(S.knowledgeCascadeValue(rootCascade, 2, ""), "m1", "无二级时清空三级仍回退到一级");

// ---------- 年级跟随全局学段 + 全局范围册次芯片去重 ----------
const gradeCatalog = {
  grades: [
    { value: "一年级", label: "一年级", stage: "小学" },
    { value: "七年级", label: "七年级", stage: "初中" },
    { value: "高一", label: "高一", stage: "高中" },
    { value: "高二", label: "高二", stage: "高中" },
    { value: "高三", label: "高三", stage: "高中" },
  ],
};
assert.deepStrictEqual(S.gradeOptions(gradeCatalog, { stage: "高中" }).map((item) => item.value), ["高一", "高二", "高三"]);
assert.strictEqual(S.gradeOptions(gradeCatalog, {}).length, 5, "未设置学段时保留全部年级");
assert.strictEqual(S.gradeOptions({ grades: [{ value: "高一", label: "高一" }] }, { stage: "高中" }).length, 1, "旧目录无 stage 时回退全部");

const chipBookCatalog = {
  textbooks: [{ id: 9101, name: "人教A版·必修第一册", volume_name: "必修第一册", stage: "高中", subject_id: 2, version_id: 3, version_name: "人教A版" }],
};
const scopedBookChip = S.filterSummary({ textbook: "9101" }, chipBookCatalog, { stage: "高中", subject_id: "2", version_id: "3", subject_name: "数学", version_name: "人教A版" });
assert.strictEqual(scopedBookChip.filter((chip) => chip.key === "textbook")[0].value, "必修第一册");
const plainBookChip = S.filterSummary({ textbook: "9101" }, chipBookCatalog, {});
assert.ok(plainBookChip.filter((chip) => chip.key === "textbook")[0].value.indexOf("人教A版 · 人教A版") < 0, "未设置全局范围时也不重复版本前缀");
assert.strictEqual(S.buildBankPayload({ topic: "m1" }, 1, 20).topic, "m1", "父级知识点编码原样传给后端");

new Function("window", fs.readFileSync(path.join(DIST, "core_store.js"), "utf8"))(global);
const fakeHost = {
  request(method) {
    assert.strictEqual(method, "dict.globals_get");
    return Promise.resolve({
      current: { stage: "高中", subject_id: "2", version_id: "3" },
      subjects: [{ id: 2, name: "数学" }],
      versions: [{ id: 3, name: "人教A版" }, { id: 101, name: "人教B版" }],
    });
  },
};
const scopeStore = global.JzoPaperStore.create({
  host: fakeHost, dock() {}, toast() {}, rerender() {},
});
const fakeElements = {};
global.document = {
  activeElement: null,
  getElementById(id) {
    if (!fakeElements[id]) fakeElements[id] = { id, hidden: false, innerHTML: "", value: "", addEventListener() {} };
    return fakeElements[id];
  },
  querySelectorAll() { return []; },
  addEventListener() {},
  body: { contains() { return false; } },
};
new Function("window", fs.readFileSync(path.join(DIST, "ui_filter.js"), "utf8"))(global);
new Function("window", fs.readFileSync(path.join(DIST, "ui_blueprint.js"), "utf8"))(global);
scopeStore.loadGlobals().then(function (globals) {
  assert.deepStrictEqual(globals, {
    stage: "高中", subject_id: "2", version_id: "3", subject_name: "数学", version_name: "人教A版",
  });
  assert.strictEqual(S.scopeLabel(scopeStore.state.globals), "高中 · 数学 · 人教A版");
  scopeStore.state.catalog = Object.assign({}, scopedCatalog, {
    chapters: [{ id: 8101, name: "第一章 函数", code: "c1", textbook_id: 9101, parent_id: null }],
    chapter_knowledge: [{ chapter_id: 8101, point_id: 3 }, { chapter_id: 8101, point_id: 4 }, { chapter_id: 8101, point_id: 6 }],
    knowledge: treeCatalog.knowledge.slice(),
    grades: gradeCatalog.grades.slice(),
  });
  scopeStore.state.ui.popover = "filter";
  const ui = global.JzoPaperFilter.create({ store: scopeStore, rerender() {} });
  ui.render();
  const panelEl = global.document.getElementById("pgFilterPanel");
  const chipsEl = global.document.getElementById("pgChips");
  const html = panelEl.innerHTML;
  assert.ok(html.indexOf("教材册次（高中 · 数学 · 人教A版）") >= 0);
  assert.ok(html.indexOf('<option value="9101">必修第一册</option>') >= 0);
  assert.ok(html.indexOf('<option value="9102">必修第二册</option>') >= 0);
  assert.ok(html.indexOf("人教B版") < 0, "不在全局版本内的教材不得进入册次下拉");
  assert.ok(html.indexOf("七年级数学下册") < 0, "不在全局学段/学科内的教材不得进入册次下拉");
  assert.ok(html.indexOf(">高一<") >= 0 && html.indexOf(">高二<") >= 0 && html.indexOf(">高三<") >= 0, "高中全局学段显示高中年级");
  assert.ok(html.indexOf(">七年级<") < 0 && html.indexOf(">一年级<") < 0, "其他学段年级不得进入年级下拉");
  assert.ok(html.indexOf('data-filter-topic-level="0"') >= 0 && html.indexOf('data-filter-topic-level="1"') >= 0 && html.indexOf('data-filter-topic-level="2"') >= 0, "筛选面板知识点拆成三级联动");
  assert.ok(html.indexOf("先选章节") >= 0, "未选章节时知识点三级禁用");

  // 筛选面板：册次芯片去重 + 三级联动选中叶子
  scopeStore.state.filters.textbook = "9101";
  scopeStore.state.filters.chapter = "8101";
  scopeStore.state.filters.topic = "";
  ui.render();
  const chapterHtml = panelEl.innerHTML;
  const chapterKnowledgeHtml = chapterHtml.slice(chapterHtml.indexOf("pg-filter-knowledge"), chapterHtml.indexOf("知识点选择器"));
  assert.ok(chapterKnowledgeHtml.indexOf('<option value="m1">函数</option>') >= 0, "章节池补齐祖先并进入一级");
  assert.ok(chapterKnowledgeHtml.indexOf("数列") < 0, "章节未关联的知识点不进入该章节池");
  assert.ok(chipsEl.innerHTML.indexOf("册次：必修第一册") >= 0, "全局范围下芯片显示册次名");
  assert.ok(chipsEl.innerHTML.indexOf("人教A版 · 人教A版") < 0, "芯片不得重复版本前缀");
  scopeStore.state.filters.topic = "m1s1k2";
  ui.render();
  const leafHtml = panelEl.innerHTML;
  assert.ok(leafHtml.indexOf('<option value="m1" selected>函数</option>') >= 0);
  assert.ok(leafHtml.indexOf('<option value="m1s1" selected>函数概念</option>') >= 0);
  assert.ok(leafHtml.indexOf('<option value="m1s1k2" selected>值域</option>') >= 0);
  assert.ok(leafHtml.indexOf('data-filter-topic-level="1" aria-label="知识点二级">') >= 0, "选中一级后二级可选");

  // 全局未设置学段时保留全部年级
  scopeStore.state.globals = {};
  ui.render();
  assert.ok(panelEl.innerHTML.indexOf(">七年级<") >= 0, "未设置学段时年级保留全部");
  scopeStore.state.globals = globals;

  // 分组配题：每行知识点同样三级联动，支持只选到任一层级
  scopeStore.state.ui.popover = "blueprint";
  scopeStore.state.blueprint.rows = [
    { textbook: "9101", chapter: "8101", topic: "m1s1", type: "", difficulty: "", count: 5 },
    { textbook: "9101", chapter: "8101", topic: "", type: "", difficulty: "", count: 3 },
  ];
  const bpUi = global.JzoPaperBlueprintUi.create({ store: scopeStore, closePopover() {}, rerender() {} });
  bpUi.render();
  const bpHtml = global.document.getElementById("pgBlueprintPanel").innerHTML;
  assert.strictEqual((bpHtml.match(/data-bp-topic-level=/g) || []).length, 6, "两组各三级知识点下拉");
  assert.ok(bpHtml.indexOf('<option value="m1" selected>函数</option>') >= 0, "二级命中时一级自动回显");
  assert.ok(bpHtml.indexOf('<option value="m1s1" selected>函数概念</option>') >= 0, "只选到二级时允许不选三级");
  assert.ok(bpHtml.indexOf("数列") < 0, "分组配题章节池同样只保留章节关联树");
  assert.ok(bpHtml.indexOf("先选一级") >= 0, "未选一级时二级禁用");
  console.log("test_paper_gen_core: OK");
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
