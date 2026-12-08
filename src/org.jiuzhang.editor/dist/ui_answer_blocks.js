/**
 * ui_answer_blocks.js —— 画布每道题底部的「答案 / 解析」两块（2026-12-08）。
 *
 * 数据侧 answer 与 solution 是两个独立字段，渲染侧就各自成块：
 * 有值才画，两个都空就什么都不画。标题只是小灰字标签，不加框、不上底色。
 * 依赖由 create(deps) 交进来（与 ui_columns 同一种写法），模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var appendBody = deps.appendBody;

    function blank(value) {
      return !String(value == null ? "" : value).trim();
    }

    /** 一块 = 小灰标题 + 正文；正文空白就整块不出现（空标题比没有标题更糟）。 */
    function appendBlock(parent, className, kind, label, text) {
      if (!parent || blank(text)) return null;
      var block = el("div", className);
      block.setAttribute("data-ed-block", kind);
      block.appendChild(el("p", "ed-q-label", label));
      appendBody(block, text);
      parent.appendChild(block);
      return block;
    }

    /** 答案与解析各画各的：只认字段本身有没有值，绝不按长短或换行猜谁是谁。 */
    function append(parent, parsed) {
      var source = parsed || {};
      return {
        answer: appendBlock(parent, "ed-q-answer", "answer", "答案", source.answer),
        analysis: appendBlock(parent, "ed-q-analysis", "analysis", "解析", source.analysis)
      };
    }

    return { append: append, appendBlock: appendBlock };
  }

  global.JzoAnswerBlocks = { create: create };
})(window);
