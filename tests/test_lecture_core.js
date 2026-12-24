/**
 * 讲题台核心逻辑回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_lecture_core.js
 *
 * 钉住：讲题清单归一、命令处理（含 knowledge 项与封口键）、一题多解排序/单解回退、
 * 批注撤销重做与擦除、按 source+item 的持久化数据形状、最近会话与坏记录容错。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.lecture/dist");

global.window = global;
for (const file of ["core_session.js", "core_annotate.js"]) {
  new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global);
}
const Core = global.JzoLectureCore;
const Ann = global.JzoLectureAnnotate;

const COMMAND_ID = "org.jiuzhang.action.view.start_lecture";

// ---------- 1. 讲题清单归一 ----------
const session = Core.normalizeSession({
  title: " 期中讲评 ",
  source: "paper",
  source_id: "paper_2026_01",
  items: [
    { kind: "question", question_id: "q_abcdefgh", number: 1, section: "选择题", score: 5, note: "先看图像" },
    { kind: "knowledge", point_id: "tp_kx12345678", title: "二次函数", example_ids: ["q_abcdefgh", "q_abcdefgh", "q_bbbbbbbb"], note: "重点" },
  ],
});
assert.strictEqual(session.key, "paper:paper_2026_01");
assert.strictEqual(session.title, "期中讲评");
assert.strictEqual(session.items.length, 2);
assert.strictEqual(session.items[0].kind, "question");
assert.strictEqual(session.items[0].number, 1);
assert.strictEqual(session.items[0].score, 5);
assert.strictEqual(session.items[1].kind, "knowledge");
assert.deepStrictEqual(session.items[1].example_ids, ["q_abcdefgh", "q_bbbbbbbb"],
  "例题 id 去重且保序");

// 缺省值：number 补序号、score 补 0、note 补空
const defaults = Core.normalizeSession({
  items: [{ kind: "question", question_id: "q_12345678" }],
});
assert.strictEqual(defaults.source, "demo");
assert.strictEqual(defaults.title, "讲题");
assert.strictEqual(defaults.items[0].number, 1);
assert.strictEqual(defaults.items[0].score, 0);
assert.strictEqual(defaults.items[0].section, "");
assert.strictEqual(defaults.items[0].note, "");
assert.ok(defaults.key.startsWith("demo:adhoc-"));

// 拒绝未知键 / 坏 id / 空清单 / 非法 source
assert.throws(() => Core.normalizeSession({ items: [], source: "paper" }), /非空数组/);
assert.throws(() => Core.normalizeSession({ items: [{ kind: "question", question_id: "x_bad" }] }), /q_/);
assert.throws(() => Core.normalizeSession({ source: "evil", items: [{ kind: "question", question_id: "q_12345678" }] }), /source/);
assert.throws(() => Core.normalizeSession({ items: [{ kind: "question", question_id: "q_12345678", evil: 1 }] }), /未知字段/);
assert.throws(() => Core.normalizeSession({ title: "t", items: [{ kind: "knowledge", title: "" }] }), /title/);
assert.throws(() => Core.normalizeSession({ items: [{ kind: "question", question_id: "q_12345678", number: 0 }] }), /number/);
assert.throws(() => Core.normalizeSession({ items: [{ kind: "question", question_id: "q_12345678", score: -1 }] }), /score/);
assert.throws(() => Core.normalizeSession({ items: [{ kind: "knowledge", title: "k", example_ids: ["bad"] }] }), /example_ids/);

// ---------- 2. 命令处理 ----------
const context = {
  title: "试卷讲评",
  source: "handout",
  source_id: "h_001",
  items: [
    { kind: "question", question_id: "q_aaaaaaaa", number: 3, section: "解答题", score: 12, note: "" },
    { kind: "knowledge", point_id: "", title: "导数", example_ids: ["q_aaaaaaaa"], note: "" },
  ],
};
const handled = Core.handleCommand(COMMAND_ID, context);
assert.strictEqual(handled.ok, true);
assert.strictEqual(handled.session.key, "handout:h_001");
assert.deepStrictEqual(handled.result, {
  session_key: "handout:h_001", title: "试卷讲评", source: "handout", item_count: 2,
});

const unknown = Core.handleCommand("org.jiuzhang.action.view.nope", context);
assert.strictEqual(unknown.ok, false);
assert.strictEqual(unknown.code, "UNKNOWN_COMMAND");

const bad = Core.handleCommand(COMMAND_ID, { items: [{ kind: "question", question_id: "bad" }] });
assert.strictEqual(bad.ok, false);
assert.strictEqual(bad.code, "BAD_PARAMS");
assert.match(bad.message, /q_/);

// ---------- 3. 一题多解 ----------
const multi = {
  solution: "求根公式：x=1 或 x=2",
  solutions: [
    { title: "解法二", content: "因式分解：x=1 或 x=2", is_primary: false },
    { title: "求根公式", content: "求根公式：x=1 或 x=2", is_primary: true },
    { title: "", content: "配方法：x=1 或 x=2", is_primary: false },
  ],
};
const resolved = Core.buildSolutions(multi);
assert.strictEqual(resolved.length, 3);
assert.strictEqual(resolved[0].title, "求根公式", "主解必须排在最前");
assert.strictEqual(resolved[0].is_primary, true);
assert.deepStrictEqual(resolved.slice(1).map((item) => item.title), ["解法二", "解法 3"],
  "其余解法保持原顺序；缺标题的解法补位次标题");
assert.deepStrictEqual(resolved.map((item) => item.is_primary), [true, false, false]);

// 显式 is_primary 缺省时按 solution 内容匹配主解
const matched = Core.buildSolutions({
  solution: "第二解",
  solutions: [{ title: "甲", content: "第一解" }, { title: "乙", content: "第二解" }],
});
assert.strictEqual(matched[0].title, "乙");
assert.strictEqual(matched[0].is_primary, true);
assert.strictEqual(matched[1].title, "甲");

// 无 solutions：退回单值 solution；空 solutions 也回退
const single = Core.buildSolutions({ solution: "由题意得 $x=3$。" });
assert.deepStrictEqual(single, [{ title: "解析", content: "由题意得 $x=3$。", is_primary: true }]);
const emptyArray = Core.buildSolutions({ solution: "仅有旧解析", solutions: [] });
assert.deepStrictEqual(emptyArray, [{ title: "解析", content: "仅有旧解析", is_primary: true }]);
assert.deepStrictEqual(Core.buildSolutions({}), []);

// 答案口径
assert.strictEqual(Core.answerText({ answer: { kind: "choice", choice_keys: ["A", "C"] } }), "A、C");
assert.strictEqual(Core.answerText({ answer: { kind: "text", content: "x=3" } }), "x=3");
assert.strictEqual(Core.answerText({ answer: { kind: "expression", final: "x=3" } }), "x=3");
assert.strictEqual(Core.answerText({}), "");

// ---------- 4. 批注键与会话合并 ----------
const qItem = session.items[0];
const kItem = session.items[1];
assert.strictEqual(Core.itemKeyFor(qItem), "q:q_abcdefgh");
assert.strictEqual(Core.itemKeyFor(kItem), "k:tp_kx12345678");
assert.strictEqual(Core.annotationKey("paper", "p1", "q:q_abcdefgh"), "paper|p1|q:q_abcdefgh");

const merged = Core.mergeSessions(
  [{ key: "a", title: "旧" }, { key: "b", title: "保留" }],
  { key: "a", title: "新" },
  20
);
assert.deepStrictEqual(merged.map((item) => item.key), ["a", "b"]);
assert.strictEqual(merged[0].title, "新");

// ---------- 5. 批注状态机 ----------
const store = Ann.createStore();
const meta = { source: "paper", source_id: "p1", item_key: "q:q_abcdefgh" };
const key = Core.annotationKey(meta.source, meta.source_id, meta.item_key);
assert.strictEqual(Ann.addStroke(store, key, {
  color: "#1f6feb", width: 4, points: [[0.1, 0.2], [0.3, 0.35], [1.4, -0.2]],
}, meta), true);
let entry = Ann.get(store, key);
assert.strictEqual(entry.strokes.length, 1);
assert.deepStrictEqual(entry.strokes[0].points[2], [1, 0], "坐标钳制到 0–1");
assert.strictEqual(Ann.canUndo(store, key), true);
assert.strictEqual(Ann.canRedo(store, key), false);

assert.strictEqual(Ann.addStroke(store, key, { color: "#2f7d5b", width: 2, points: [[0.5, 0.5]] }, meta), true);
assert.strictEqual(Ann.get(store, key).strokes.length, 2);
assert.strictEqual(Ann.undo(store, key), true);
assert.strictEqual(Ann.get(store, key).strokes.length, 1);
assert.strictEqual(Ann.canRedo(store, key), true);
assert.strictEqual(Ann.redo(store, key), true);
assert.strictEqual(Ann.get(store, key).strokes.length, 2);
assert.strictEqual(Ann.undo(store, key), true);
assert.strictEqual(Ann.undo(store, key), true);
assert.strictEqual(Ann.get(store, key).strokes.length, 0);
assert.strictEqual(Ann.canUndo(store, key), false);

// 橡皮：命中点删除整笔，一次擦除只占一步撤销
Ann.addStroke(store, key, { color: "#1f6feb", width: 4, points: [[0.2, 0.2], [0.2, 0.6]] }, meta);
Ann.addStroke(store, key, { color: "#1f6feb", width: 4, points: [[0.8, 0.2], [0.8, 0.6]] }, meta);
const erased = Ann.eraseMany(store, key, [[0.2, 0.4], [0.21, 0.45]], 0.05, 0.05);
assert.strictEqual(erased, 1, "只擦掉靠近的那一笔");
assert.strictEqual(Ann.get(store, key).strokes.length, 1);
assert.strictEqual(Ann.undo(store, key), true);
assert.strictEqual(Ann.get(store, key).strokes.length, 2, "擦除可一步撤销");
assert.strictEqual(Ann.clear(store, key), true);
assert.strictEqual(Ann.get(store, key).strokes.length, 0);

// 每题批注独立
const otherKey = Core.annotationKey("paper", "p1", "q:q_zzzzzzzz");
Ann.addStroke(store, otherKey, { color: "#a63b2b", width: 3, points: [[0.1, 0.1]] },
  { source: "paper", source_id: "p1", item_key: "q:q_zzzzzzzz" });
assert.strictEqual(Ann.get(store, otherKey).strokes.length, 1);
assert.strictEqual(Ann.get(store, key).strokes.length, 0);

// 持久化数据形状：source/source_id/item_key/strokes 数组
const rows = Ann.toAnnotationList(store);
assert.strictEqual(rows.length, 1);
assert.deepStrictEqual(Object.keys(rows[0]).sort(), ["item_key", "key", "source", "source_id", "strokes"]);
assert.strictEqual(rows[0].key, otherKey);
assert.deepStrictEqual(rows[0].strokes[0], {
  color: "#a63b2b", width: 3, erase: false, points: [[0.1, 0.1]],
});

const reloadStore = Ann.createStore();
Ann.loadAnnotations(reloadStore, rows);
assert.strictEqual(Ann.get(reloadStore, otherKey).strokes.length, 1);
assert.strictEqual(Ann.canUndo(reloadStore, otherKey), false, "重载后历史栈必须为空");

// ---------- 6. 落盘文档整形 ----------
const savedDoc = Core.normalizeSavedDocument({
  version: 1,
  active_key: "paper:p1",
  sessions: [session, { key: "bad", title: "", source: "evil", items: [] }],
  annotations: [
    { source: "paper", source_id: "p1", item_key: "q:q_abcdefgh", strokes: rows[0].strokes },
    { source: "evil", source_id: "", item_key: "q:x", strokes: [] },
  ],
});
assert.strictEqual(savedDoc.active_key, "paper:p1");
assert.strictEqual(savedDoc.sessions.length, 1);
assert.strictEqual(savedDoc.sessions[0].key, session.key);
assert.strictEqual(savedDoc.annotations.length, 1);
assert.strictEqual(savedDoc.annotations[0].key, "paper|p1|q:q_abcdefgh");

const payload = Core.buildSavePayload(savedDoc.sessions, savedDoc.annotations, "paper:p1");
assert.deepStrictEqual(Object.keys(payload).sort(), ["active_key", "annotations", "sessions"]);
assert.strictEqual(payload.annotations.length, 1);
assert.strictEqual(payload.annotations[0].strokes.length, 1);

// 题目 ID 解析与摘要
assert.deepStrictEqual(Core.parseQuestionIds("1. q_aaaaaaaa, q_bbbbbbbb\nq_aaaaaaaa bad_1"),
  ["q_aaaaaaaa", "q_bbbbbbbb"]);
assert.match(Core.plainPreview("已知 $x^2=1$，则 ![](/static/uploads/a.png) $x=$\\fillin", 40), /已知/);
assert.ok(Core.plainPreview("长".repeat(120), 20).length <= 20);

console.log("ok - 讲题台核心：清单/命令/多解/批注/持久化形状全部通过");
