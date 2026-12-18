/**
 * 渲染栏正文配图显示尺寸回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_figure_size.js
 *
 * 自动切题已彻底关闭：整题对照图（figure.ed-q-image）不再渲染；正文内嵌配图
 * 继续按同一把尺子缩放（行内图 ≤150px）。本测试钉住行内图尺寸与整题图下线。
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

// 1. 正文内嵌图：150px 高度上限，等比缩放、不溢出容器。
const inlineImg = block(".ed-inline-img");
assert(/max-height\s*:\s*150px/.test(inlineImg), "选项/解析图默认高度必须是 150px 上限");
assert(/width\s*:\s*auto/.test(inlineImg), "选项/解析图宽度必须按比例走");
assert(/max-width\s*:\s*100%/.test(inlineImg), "选项/解析图不许溢出容器");
assert(/height\s*:\s*auto/.test(inlineImg), "选项/解析图高度必须按比例走");

// 2. 尺寸算式自检：正文数字 11px，选项图内数字 22px、高 298 → 约 149px。
const bodyDigit = 11;
const optionDigit = 22;
const optionHeight = 298;
assert(Math.abs(optionHeight * bodyDigit / optionDigit - 149) < 1,
  "选项图按 11/22 缩放后高度应约 149px");

// 3. 整题对照图不再渲染：ui_columns 里没有 figure.ed-q-image 产出。
const columns = fs.readFileSync(path.join(EDITOR, "ui_columns.js"), "utf8");
assert(!/el\("figure",\s*"ed-q-image"\)/.test(columns), "整题对照图必须不再渲染");
assert(!/cropTrim\.decorateFigure/.test(columns), "整题裁图重切入口必须不再挂载");
assert(/coreRich\.appendImageRef\(text,\s*optionUri/.test(columns),
  "选项图仍从 image_ids 找回后走 appendImageRef");
const rich = fs.readFileSync(path.join(EDITOR, "core_rich.js"), "utf8");
assert(/img\.className\s*=\s*"ed-inline-img"/.test(rich),
  "行内图必须仍挂 .ed-inline-img");

console.log("ok - 正文配图尺寸（行内图 ≤150px），整题对照图不再渲染");
