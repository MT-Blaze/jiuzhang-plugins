/**
 * src_card_tools.js —— 源码卡片首行右端的两个小按钮：【添加配图】【新增切题】。
 *
 * 每颗按钮只带 data-index 与 data-card-action，行为由各自的模块在源码栏上
 * 事件委托处理：点哪一题的按钮就只作用哪一题，绝不借用「当前题」。
 * 整块独立：删掉本文件、src_card_tools.css、index.html 的两行引用，
 * 以及 ui_columns.js 里一处 cardTools 调用即下架。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;

    function button(action, label, title, index) {
      var node = el("button", "ed-src-card-btn", label);
      node.type = "button";
      node.setAttribute("data-card-action", action);
      node.setAttribute("data-index", String(index));
      node.title = title;
      return node;
    }

    /** 卡片首行右端的一排小按钮；卡片索引写进按钮，滚动/重排都不丢。 */
    function render(index) {
      var tools = el("div", "ed-src-card-tools");
      tools.setAttribute("role", "group");
      tools.setAttribute("aria-label", "第 " + (Number(index) + 1) + " 题工具");
      tools.appendChild(button("illustration", "添加配图",
        "框选这道题的原图，插到题干、解析或选项里", index));
      tools.appendChild(button("split", "新增切题",
        "打开切题画板：新增题目、增删框、微调坐标，Enter 提交", index));
      return tools;
    }

    return { render: render };
  }

  global.JzoCardTools = { create: create };
})(window);
