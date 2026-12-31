/**
 * src_card_tools.js —— 源码卡片首行的题号与操作按钮。
 *
 * 题号在左，与渲染栏题头「第 N 题」胶囊同源（ui_q_meta.js 的 questionLabel）；
 * 右侧按钮按功能排序：添加配图 → 新增切题 → AI识题 → 截图解析 → AI解析。
 *   · 前两颗是「从原卷取材」：插配图、切新题；
 *   · 后三颗是「本题 AI」：识题覆盖题干/选项 → 截图解析回填答案解析 → AI解析只补答案解析。
 * 每颗按钮只带 data-index 与 data-card-action，行为由各自的模块在源码栏上
 * 事件委托处理：点哪一题的按钮就只作用哪一题，绝不借用「当前题」。
 * AI 三钮沿用 .ed-q-meta-ai + data-mode，点击由 ui_ai_copilot.js 在源码栏委托接管
 * （AI识题/截图解析进原卷浮窗框选，AI解析直接补答案与解析）。
 * 整块独立：删掉本文件、src_card_tools.css、index.html 的两行引用，
 * 以及 ui_columns.js 里一处 cardTools 调用即下架。
 */
(function (global) { "use strict"; function create(deps) { var el = deps.el;
    // 没接 AI 入口（精简/旧测试接线）就不画三颗 AI 钮，保持可整块下架。
var showAi = deps.showAi !== false; function button(action, label, title, index, extraClass) { var node = el("button", extraClass ? "ed-src-card-btn " + extraClass : "ed-src-card-btn", label); node.type = "button"; node.setAttribute("data-card-action", action); node.setAttribute("data-index", String(index)); node.title = title; return node; } function aiButton(action, mode, label, title, index, questionLabel) { var node = button(action, label, title, index, "ed-q-meta-ai"); node.setAttribute("data-mode", mode); node.setAttribute("aria-label", label + " · " + questionLabel); return node; }
    /** 卡片首行：题号在左、按钮在右；索引写进按钮，滚动/重排都不丢。 */
function render(index, questionLabel) { var number = Number(index) || 0; var shown = questionLabel || ("第 " + (number + 1) + " 题"); var tools = el("div", "ed-src-card-tools"); tools.setAttribute("role", "group"); tools.setAttribute("aria-label", shown + " 工具"); var lead = el("div", "ed-src-card-lead"); var no = el("span", "ed-src-card-no", shown); no.setAttribute("data-index", String(number)); lead.appendChild(no);
    // 【查找和替换】紧挨题号（用户圈的位置）；只有接上查找替换模块时才画，保持可整块下架。
if (typeof deps.onFind === "function") { var find = el("button", "ed-src-card-find", "查找和替换"); find.type = "button"; find.setAttribute("data-card-action", "find_replace"); find.setAttribute("data-index", String(number)); find.setAttribute("aria-label", "查找和替换 · " + shown); find.title = "在当前批次全部题的源码里查找和替换"; find.addEventListener("click", function (event) { if (event && event.preventDefault) event.preventDefault(); if (event && event.stopPropagation) event.stopPropagation(); deps.onFind(number, find); }); lead.appendChild(find); } tools.appendChild(lead); var group = el("div", "ed-src-card-btns"); group.setAttribute("role", "group"); group.setAttribute("aria-label", shown + " 操作"); group.appendChild(button("illustration", "添加配图", "框选这道题的原图，插到题干、解析或选项里", number)); group.appendChild(button("split", "新增切题", "在原卷浮窗框选一块：可送 AI 识别新建，也可手动新建空题位自己输代码", number)); if (showAi) { group.appendChild(aiButton("ai_ocr", "ai_ocr", "AI识题", "在原卷浮窗框选整道题，AI 识别后覆盖题干与选项，答案与解析原样保留", number, shown)); group.appendChild(aiButton("solution_ocr", "solution_ocr", "截图解析", "在原卷浮窗框选解析区域，回填答案与解析并标脏", number, shown)); group.appendChild(aiButton("solve", "solve", "AI解析", "只补答案与解析，题干与选项原样保留；完成后静默存入待审池", number, shown)); } tools.appendChild(group); return tools; } return { render: render }; } global.JzoCardTools = { create: create }; })(window);
