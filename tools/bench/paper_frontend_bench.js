/**
 * 组卷排版前端加载 / 交互 基准（Node 直跑，无需浏览器）。
 * 用法：node tools/bench/paper_frontend_bench.js [--dist <dir>] [--json <file>]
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
const DIST = path.resolve(opt("--dist", path.join(ROOT, "src/org.jiuzhang.paper-gen/dist")));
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

// ---------- 加载体积（按 index.html 实引资源） ----------
const html = fs.readFileSync(path.join(DIST, "index.html"), "utf8");
const scripts = [...html.matchAll(/<script[^>]*src="([^"]+)"/g)].map((m) => m[1])
  .filter((src) => !src.startsWith("/static/"));
const styles = [...html.matchAll(/<link[^>]*href="([^"]+)"/g)].map((m) => m[1])
  .filter((href) => !href.startsWith("/static/"));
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
  first_screen_scripts: assetStats(scripts.slice(0, 6)),
  non_first_screen_scripts: assetStats(scripts.slice(6)),
};

// ---------- 解析/执行 ----------
global.window = global;
global.JzoMath = {
  render: (tex, display) => `<svg data-tex="${tex.replace(/"/g, "&quot;")}" data-display="${display ? "1" : "0"}"></svg>`,
};
const coreFiles = ["core_defaults.js", "core_render.js", "core_selection.js"];
const parseSamples = [];
for (let i = 0; i < 15; i += 1) {
  const t0 = process.hrtime.bigint();
  for (const file of coreFiles) {
    new Function("window", fs.readFileSync(path.join(DIST, file), "utf8"))(global);
  }
  parseSamples.push(Number(process.hrtime.bigint() - t0) / 1e6);
}
const S = global.JzoPaperSelection;
const R = global.JzoPaperRender;

// ---------- 交互纯逻辑 ----------
const filterPayload = {
  textbook: "1101", chapter: "990001", topic: "kp_seq", type: "single_choice",
  difficulty: "L3", grade: "高一", keyword: "等比 通项",
  rules: [{ field: "stem", operator: "include", keyword: "数列" },
          { field: "all", operator: "exclude", keyword: "偏题" }],
};
const buildPayload = timeMany(() => S.buildBankPayload(filterPayload, 2, 20), 300);
const catalog = {
  textbooks: Array.from({ length: 300 }, (_, i) => ({ id: i + 1, name: `册${i}`, version_name: "人教A版" })),
  chapters: Array.from({ length: 3000 }, (_, i) => ({ id: i + 1, name: `章${i}` })),
  knowledge: Array.from({ length: 2000 }, (_, i) => ({ code: `kp_${i}`, name: `知识点${i}` })),
};
const filterSummary = timeMany(() => S.filterSummary({
  textbook: "1101", chapter: "990001", topic: "kp_seq", type: "single_choice",
  keyword: "等比", rules: [{ field: "stem", operator: "exclude", keyword: "偏题" }],
}, catalog), 300);
const groups = Array.from({ length: 6 }, (_, g) => Array.from({ length: 40 }, (_, i) => ({
  id: `q_${g}_${i}`, type: "solution", stem: `第 ${g} 组第 ${i} 题 ${"x".repeat(80)}`,
})));
const blueprint = timeMany(() => S.allocateBlueprint(
  Array.from({ length: 6 }, () => ({ count: 5 })), groups, [], []), 100);
const longStem = Array.from({ length: 80 }, (_, i) => `第 ${i} 步：$f(x)=x^${i % 9 + 1}$，求导后讨论单调性。`).join("\n");
const renderRich = timeMany(() => R.renderRich(longStem), 300);

const result = {
  dist: DIST,
  load,
  parse_core_ms: pct(parseSamples),
  interactions: {
    buildBankPayload_each: { ...buildPayload.timing, digest: digest(buildPayload.result) },
    filterSummary_each: { ...filterSummary.timing, digest: digest(filterSummary.result) },
    allocateBlueprint_each: { ...blueprint.timing, digest: digest({
      totalSelected: blueprint.result.totalSelected,
      selected: blueprint.result.selected.map((item) => item.id),
      reports: blueprint.result.reports,
    }) },
    renderRich_each: { ...renderRich.timing, digest: digest(renderRich.result) },
  },
};
if (JSON_OUT) fs.writeFileSync(JSON_OUT, JSON.stringify(result, null, 2));
console.log(JSON.stringify(result, null, 2));
