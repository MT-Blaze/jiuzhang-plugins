/**
 * 渲染栏题块元数据浮层与正文层级回归（Node 直跑）。
 *
 *   node tests/test_editor_q_meta_layers.js
 *
 * 钉住：
 *  1) 知识点/模块标签浮层（.ed-q-meta-flow）半透明，折行溢出时压在正文下面；
 *  2) 题块正文（题干/选项/答案/解析等）position:relative + 更高 z-index，正文文字盖在标签上；
 *  3) 顶部 sticky 条不再用不透明底色挡字；标签/首行按钮仍可点击，编辑下拉临时抬高不被正文盖住。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const DIST = path.join(ROOT, "src/org.jiuzhang.editor/dist");
const css = fs.readFileSync(path.join(DIST, "layout_q_meta.css"), "utf8");

function block(selector) {
  const pattern = new RegExp(selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    + "\\s*\\{([^}]*)\\}", "m");
  const match = pattern.exec(css);
  assert(match, "缺少样式：" + selector);
  return match[1];
}

function zIndexOf(rule) {
  const match = /\bz-index\s*:\s*(-?\d+)/.exec(rule || "");
  return match ? Number(match[1]) : null;
}

// 1. 标签浮层：半透明（opacity / rgba 背景）+ 低层级。
const metaFlow = block(".ed-q-meta-flow");
const flowOpacity = /opacity\s*:\s*([\d.]+)/.exec(metaFlow);
assert(flowOpacity && Number(flowOpacity[1]) > 0 && Number(flowOpacity[1]) < 1,
  "知识点/模块标签浮层必须半透明（opacity 0<op<1）");
assert(/background\s*:\s*rgba\(/.test(metaFlow), "标签浮层用半透明背景");
const flowZ = zIndexOf(metaFlow);
assert(flowZ != null && flowZ >= 0 && flowZ < 5, "标签浮层层级降低（低于正文 z-index:5）");

// 2. 顶部 sticky 条：不透明底色改为半透明；首行按钮/标签仍可点。
const meta = block(".ed-q-meta");
assert(/position\s*:\s*sticky/.test(meta), "题头仍吸顶");
assert(/background\s*:\s*rgba\(/.test(meta), "顶部 sticky 条背景改为半透明，不再完全挡字");
assert(!/background\s*:\s*#f4f3ef\s*;/.test(meta), "sticky 条不再使用不透明纯色底");
const metaZ = zIndexOf(meta);
assert(metaZ != null && metaZ < 5, "整个标签层低于正文层级");

// 3. 题块正文：position:relative + z-index 高于标签层。
[
  ".ed-q-block > .ed-q-stem",
  ".ed-q-block > .ed-choices",
  ".ed-q-block > .ed-q-answer",
  ".ed-q-block > .ed-q-analysis",
].forEach((selector) => {
  const rule = block(selector);
  assert(/position\s*:\s*relative/.test(rule), selector + " 必须 position:relative");
  const z = zIndexOf(rule);
  assert(z != null && z > flowZ && z > metaZ,
    selector + " 层级必须高于标签浮层与题头");
  assert(!/pointer-events\s*:\s*none/.test(rule), selector + " 不许禁用点击/编辑");
});

// 4. 标签仍可点击编辑：没有把标签/按钮整体 pointer-events:none；编辑态临时抬高。
assert(!/\.ed-q-meta-flow\s*\{[^}]*pointer-events\s*:\s*none/.test(css),
  "标签浮层不能整体禁用指针事件");
assert(!/\.ed-q-meta-acts\s*\{[^}]*pointer-events\s*:\s*none/.test(css),
  "首行动作区仍可点击");
assert(!/\.ed-q-meta-left\s*\{[^}]*pointer-events\s*:\s*none/.test(css),
  "首行左侧字段仍可点击");
assert(/\.ed-q-meta:has\(\.ed-q-meta-editor\)\s*\{[^}]*z-index\s*:\s*20/.test(css),
  "编辑/下拉展开时临时抬高层级，候选菜单不被正文盖住");
assert(/\.ed-q-meta-flow:has\(\.ed-q-meta-editor\)\s*\{[^}]*opacity\s*:\s*1/.test(css),
  "编辑中的标签恢复不透明便于操作");

// 5. DOM 仍保留既有题头/标签结构：qMeta 渲染 .ed-q-meta-flow / 首行按钮，正文跟随其后。
const qMetaJs = fs.readFileSync(path.join(DIST, "ui_q_meta.js"), "utf8");
assert(qMetaJs.indexOf('"ed-q-meta-flow"') >= 0
  && qMetaJs.indexOf('"ed-q-meta-left"') >= 0
  && qMetaJs.indexOf('"ed-q-meta-acts"') >= 0,
"qMeta DOM 结构未变，CSS 层级可直接命中");
const columnsJs = fs.readFileSync(path.join(DIST, "ui_columns.js"), "utf8");
assert(columnsJs.indexOf('"ed-q-stem"') >= 0 && columnsJs.indexOf('"ed-choices"') >= 0,
  "正文题干/选项节点类名与层级选择器一致");
const answerJs = fs.readFileSync(path.join(DIST, "ui_answer_blocks.js"), "utf8");
assert(answerJs.indexOf('"ed-q-analysis"') >= 0 && answerJs.indexOf('"ed-q-answer"') >= 0,
  "答案解析节点类名与层级选择器一致");

console.log("ok - 标签浮层半透明在正文底下，题干/选项/答案解析盖在最上层且仍可点可编辑");
