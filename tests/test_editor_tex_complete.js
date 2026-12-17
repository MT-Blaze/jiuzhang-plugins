/**
 * 源码栏 LaTeX 自动补全回归（Node 直跑）。
 *
 *   node tests/test_editor_tex_complete.js
 *
 * 钉住：\al→\alpha、\be→\beta、\de→\delta；公式内 al/be/de 也能补；
 * 中文/拼音别名可检索（\阿尔法→\alpha）；普通英文文本不误弹。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
global.window = global;
new Function("window", fs.readFileSync(
  path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_tex_complete.js"), "utf8"))(global);

const tex = global.JzoEditorTexComplete;

function firstOf(value, caret, assumeMath) {
  return tex.listFor(value, caret, assumeMath).items[0];
}

assert.strictEqual(firstOf("\\al", 3).cmd, "\\alpha");
assert.strictEqual(firstOf("\\be", 3).cmd, "\\beta");
assert.strictEqual(firstOf("\\d", 2).cmd, "\\delta", "\\d 首项就是 \\delta");
assert.strictEqual(firstOf("\\de", 3).cmd, "\\delta");
assert.strictEqual(firstOf("\\德", 2).cmd, "\\delta", "中文名部分输入也能出候选");
assert.strictEqual(firstOf("\\阿尔", 3).cmd, "\\alpha");
assert.strictEqual(firstOf("\\贝", 2).cmd, "\\beta");
assert.strictEqual(firstOf("$al", 3).cmd, "\\alpha", "公式里不打反斜杠也能补");
assert.strictEqual(firstOf("$de", 3).cmd, "\\delta");
assert.strictEqual(tex.tokenAt("$x", 2), null, "单个字母变量不弹候选");
assert.strictEqual(tex.tokenAt("hello", 5), null, "普通英文单词不弹候选");
assert.strictEqual(tex.tokenAt("\\frac{}{}", 3) !== null, true);
const frac = tex.listFor("\\frac", 5).items[0];
assert.strictEqual(frac.insert, "\\frac{}{}");
assert.strictEqual(frac.caret, 6, "补全分数后光标落在分子括号内");

// 普通正文直接打反斜杠：补全接受后自动包一层 $...$；已在公式里就不重复加。
const outsideCtx = tex.tokenAt("\\d", 2);
const outside = tex.insertionFor("\\d", outsideCtx, firstOf("\\d", 2));
assert.strictEqual(outside.text, "$\\delta$");
assert.strictEqual(outside.caret, 8, "包好公式后光标停在闭合 $ 之后");
const insideCtx = tex.tokenAt("$\\d", 3);
const inside = tex.insertionFor("$\\d", insideCtx, firstOf("$\\d", 3));
assert.strictEqual(inside.text, "\\delta", "公式内不重复包 $");
const fracOutside = tex.insertionFor("\\frac", tex.tokenAt("\\frac", 5), frac);
assert.strictEqual(fracOutside.text, "$\\frac{}{}$");
assert.strictEqual(fracOutside.caret, 7, "模板光标仍在分子括号内");

// 渲染栏公式原地输入框（data-math-editor）：默认按已在公式内处理，不再重复包 $。
assert.strictEqual(firstOf("de", 2, true).cmd, "\\delta", "公式输入框里直接打部分字母也触发");
const mathCtx = tex.tokenAt("\\d", 2, true);
const mathInside = tex.insertionFor("\\d", mathCtx, firstOf("\\d", 2, true), true);
assert.strictEqual(mathInside.text, "\\delta");
assert.strictEqual(mathInside.wrapped, false, "公式输入框内补全不额外加 $");

// 使用顺序自适应：常用命令在相同前缀下排第一；次数优先、同次数按最近使用。
tex.resetUsage();
tex.recordUsage("\\delta");
tex.recordUsage("\\delta");
tex.recordUsage("\\delta");
tex.recordUsage("\\dfrac");
assert.strictEqual(firstOf("\\D", 2).cmd, "\\delta", "常用 \\delta 在 \\D 下排第一");
assert.strictEqual(tex.listFor("\\D", 2).items[1].cmd, "\\dfrac",
  "使用过的 \\dfrac 排在未使用候选前（次数 1 < 3）");
tex.resetUsage();
tex.recordUsage("\\div");
assert.strictEqual(firstOf("\\d", 2).cmd, "\\div", "用过的 \\div 顶到 \\d 第一项");
tex.resetUsage();
tex.applyStoredUsage({ version: 1, seq: 9, items: { "\\delta": { count: 8, last: 9 } } });
assert.strictEqual(firstOf("\\d", 2).cmd, "\\delta", "宿主草稿载入的使用次数同样生效");
tex.resetUsage();
assert.strictEqual(firstOf("\\d", 2).cmd, "\\delta", "重置后回落默认顺序");

console.log("ok - LaTeX 自动补全：\\al/\\be/\\de → \\alpha/\\beta/\\delta，中文拼音检索，公式内触发，普通文本不误弹");
