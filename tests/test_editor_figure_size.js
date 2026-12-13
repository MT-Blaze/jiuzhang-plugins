/**
 * 渲染栏题图/选项图默认显示尺寸回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_figure_size.js
 *
 * 口径（2026-12-12 实测）：
 *   - 正文 14/15px 微软雅黑数字字高约 11px；
 *   - Q4 选项/解析图内坐标轴数字高 22px → 缩放 0.5；
 *     选项图 329×298 → 约 165×149，CSS 用 max-height:150px 兜住；
 *   - Q4 整题图内坐标轴数字高 33px → 11/33×2073≈690px，
 *     整题图 2073×1093 → 约 690×364，CSS 用 max-width:690px 兜住。
 *
 * 只钉显示尺寸，不动原图、不动数据；同时确认渲染器仍用这两个 class。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const EDITOR = path.join(ROOT, "src/org.jiuzhang.editor/dist");

const css = fs.readFileSync(path.join(EDITOR, "layout_canvas.css"), "utf8");

function block(selector) {
  const pattern = new RegExp(selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    + "\\s*\\{([^}]*)\\}", "m");
  const match = pattern.exec(css);
  assert(match, "缺少样式：" + selector);
  return match[1];
}

// 1. 整题图：外层框跟着图收，图片按 690px 上限等比缩放。
const figure = block(".ed-q-image");
assert(/width\s*:\s*fit-content/.test(figure), "整题图外框必须跟着图收，不拉整行");
assert(/max-width\s*:\s*100%/.test(figure), "整题图外框不许溢出栏宽");

const stemImg = block(".ed-q-image img");
assert(/width\s*:\s*auto/.test(stemImg), "整题图必须按原比例缩，不许 width:100% 拉变形");
assert(/max-width\s*:\s*min\(100%,\s*690px\)/.test(stemImg),
  "整题图默认宽度必须是 min(100%, 690px)");
assert(/height\s*:\s*auto/.test(stemImg), "整题图高度必须按比例走");

// 2. 选项/解析图：同一把尺子，150px 高度上限。
const inlineImg = block(".ed-inline-img");
assert(/max-height\s*:\s*150px/.test(inlineImg), "选项/解析图默认高度必须是 150px 上限");
assert(/width\s*:\s*auto/.test(inlineImg), "选项/解析图宽度必须按比例走");
assert(/max-width\s*:\s*100%/.test(inlineImg), "选项/解析图不许溢出容器");
assert(/height\s*:\s*auto/.test(inlineImg), "选项/解析图高度必须按比例走");

// 3. 尺寸算式自检：正文数字 11px，与图内数字的比例就是上面的两个上限。
const bodyDigit = 11;
const optionDigit = 22;
const optionHeight = 298;
const stemDigit = 33;
const stemWidth = 2073;
assert(Math.abs(optionHeight * bodyDigit / optionDigit - 149) < 1,
  "选项图按 11/22 缩放后高度应约 149px");
assert(Math.abs(stemWidth * bodyDigit / stemDigit - 691) < 2,
  "整题图按 11/33 缩放后宽度应约 691px");

// 4. 渲染器真的把这两个 class 挂到图上，CSS 才有落点。
const columns = fs.readFileSync(path.join(EDITOR, "ui_columns.js"), "utf8");
assert(/el\("figure",\s*"ed-q-image"\)/.test(columns),
  "整题图必须仍用 .ed-q-image 外框");
assert(/coreRich\.appendImageRef\(text,\s*optionUri/.test(columns),
  "选项图必须仍从 image_ids 找回后走 appendImageRef");
const rich = fs.readFileSync(path.join(EDITOR, "core_rich.js"), "utf8");
assert(/img\.className\s*=\s*"ed-inline-img"/.test(rich),
  "行内图必须仍挂 .ed-inline-img");

console.log("ok - 题图/选项图默认尺寸：整题图 ≤690px，行内图 ≤150px，按图内数字与正文数字同高折算");
