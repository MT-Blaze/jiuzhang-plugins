/**
 * 讲题台前端加载 / 交互 基准（Node 直跑，无需浏览器）。
 * 用法：node tools/bench/lecture_frontend_bench.js [--dist <dir>] [--json <file>]
 */
"use strict";

const fs = require("fs");
const path = require("path");
const zlib = require("zlib");
const crypto = require("crypto");

const args = process.argv.slice(2);
function opt(name, fallback) {
  const idx = args.indexOf(name);
  return idx >= 0 && args[idx + 1] ? args[idx + 1] : fallback;
}
const ROOT = path.resolve(__dirname, "..", "..");
const DIST = path.resolve(opt("--dist", path.join(ROOT, "src/org.jiuzhang.lecture/dist")));
const JSON_OUT = opt("--json", "");

function median(values) {
  const sorted = values.slice().sort((a, b) => a - b);
  return sorted[Math.floor((sorted.length - 1) / 2)];
}
function p95(values) {
  const sorted = values.slice().sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.ceil((sorted.length - 1) * 0.95))];
}
function pct(values) {
  return { p50_ms: +median(values).toFixed(3), p95_ms: +p95(values).toFixed(3), n: values.length };
}
function timeMany(fn, n) {
  const samples = [];
  let result;
  for (let i = 0; i < n; i += 1) {
    const t0 = process.hrtime.bigint();
    result = fn(i);
    samples.push(Number(process.hrtime.bigint() - t0) / 1e6);
  }
  return { timing: pct(samples), result };
}
function digest(value) {
  return crypto.createHash("sha256").update(JSON.stringify(value)).digest("hex").slice(0, 16);
}

const html = fs.readFileSync(path.join(DIST, "index.html"), "utf8");
const scripts = [...html.matchAll(/<script[^>]*src="([^"]+)"/g)].map((m) => m[1])
  .filter((src) => !src.startsWith("/static/"));
const styles = [...html.matchAll(/<link[^>]*href="([^"]+)"/g)].map((m) => m[1]);
function assetStats(list) {
  let raw = 0;
  let gz = 0;
  const files = [];
  for (const rel of list) {
    const file = path.join(DIST, rel);
    if (!fs.existsSync(file)) continue;
    const buf = fs.readFileSync(file);
    raw += buf.length;
    gz += zlib.gzipSync(buf, { level: 6 }).length;
    files.push({ file: rel, bytes: buf.length });
  }
  return { count: files.length, raw_bytes: raw, gzip_bytes: gz, files };
}
const load = {
  scripts: assetStats(scripts),
  styles: assetStats(styles),
  first_screen_scripts: assetStats(scripts.slice(0, 2)),
  non_first_screen_scripts: assetStats(scripts.slice(2)),
};

global.window = global;
global.JzoMath = { render: (tex, display) => `<svg data-tex="${tex}" data-display="${display ? "1" : "0"}"></svg>` };
const coreFiles = ["core_session.js", "core_annotate.js", "ui_rich.js"];
const parseSamples = [];
for (let i = 0; i < 15; i += 1) {
  const t0 = process.hrtime.bigint();
  for (const file of coreFiles) {
    new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global);
  }
  parseSamples.push(Number(process.hrtime.bigint() - t0) / 1e6);
}
const Core = global.JzoLectureCore;
const Ann = global.JzoLectureAnnotate;
const Rich = global.JzoLectureRich;

const items = [];
for (let i = 0; i < 200; i += 1) {
  if (i % 4 === 3) {
    items.push({ kind: "knowledge", point_id: `tp_kx${String(i).padStart(8, "0")}`,
                 title: `知识点 ${i}`, example_ids: [`q_a${String(i).padStart(7, "0")}`,
                 `q_b${String(i).padStart(7, "0")}`], note: "重点" });
  } else {
    items.push({ kind: "question", question_id: `q_${String(i).padStart(8, "0")}`,
                 number: i + 1, section: "选择题", score: 5, note: "先看图像" });
  }
}
const normalizeSession = timeMany(() => Core.normalizeSession({
  title: " 大型讲评课 ", source: "paper", source_id: "paper_2026_01", items,
}), 150);

const meta = { source: "paper", source_id: "paper_2026_01", item_key: "q:q_abcdefgh" };
const key = Core.annotationKey(meta.source, meta.source_id, meta.item_key);
const strokes = Array.from({ length: 60 }, (_, i) => ({
  color: "#2f7d5b", width: 2,
  points: Array.from({ length: 12 }, (_, j) => [0.1 + j * 0.05, 0.2 + i * 0.01]),
}));
const annotate = timeMany((round) => {
  const store = Ann.createStore();
  for (const stroke of strokes) Ann.addStroke(store, key, stroke, meta);
  const erased = Ann.eraseMany(store, key, [[0.2, 0.3], [0.3, 0.35]], 0.04, 0.04);
  Ann.undo(store, key);
  Ann.undo(store, key);
  Ann.redo(store, key);
  const entry = Ann.get(store, key);
  return { count: entry.strokes.length, erased, rows: Ann.toAnnotationList(store).length };
}, 30);

const multiQuestions = Array.from({ length: 120 }, (_, i) => ({
  id: `q_${String(i).padStart(8, "0")}`,
  stem: `已知函数 $f(x)=x^${i % 9 + 1}$，求导讨论单调性。`.repeat(6),
  solutions: [
    { title: "定义法", content: "按定义计算。".repeat(20), is_primary: true },
    { title: "代入法", content: "直接代入。".repeat(20), is_primary: false },
  ],
  answer: { kind: "text", content: "4" },
}));
const buildSolutions = timeMany(() => multiQuestions.map((q) => Core.buildSolutions(q)), 200);
const safeUri = timeMany((i) => Rich.safeUri(i % 2 ? "/static/uploads/a.png" : "https://bad.test/x.png"), 2000);

const result = {
  dist: DIST,
  load,
  parse_core_ms: pct(parseSamples),
  interactions: {
    normalizeSession_200items: { ...normalizeSession.timing,
      digest: digest({ items: normalizeSession.result.items.length, key: normalizeSession.result.key }) },
    annotate_60strokes: { ...annotate.timing, digest: digest(annotate.result) },
    buildSolutions_120q: { ...buildSolutions.timing,
      digest: digest(buildSolutions.result.map((rows) => rows.length)) },
    safeUri_each: { ...safeUri.timing, digest: digest(safeUri.result) },
  },
};
if (JSON_OUT) fs.writeFileSync(JSON_OUT, JSON.stringify(result, null, 2));
console.log(JSON.stringify(result, null, 2));
