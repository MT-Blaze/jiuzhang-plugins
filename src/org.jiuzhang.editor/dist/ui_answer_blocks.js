/**
 * ui_answer_blocks.js —— 画布每道题底部的「答案 / 解析」两块（2026-12-08）。
 *
 * 数据侧 answer 与 solution 是两个独立字段，渲染侧就各自成块：
 * 有值才画，两个都空就什么都不画。标题只是小灰字标签，不加框、不上底色。
 * 答案块标题右边带一枚来源角标（2026-12-08 三档口径）：
 * `original` 是原卷印的、最可信，不添噪；`solution` 细字「解析抽」；
 * `ai_solved` 细字「AI 推算」，暖琥珀、不用红；无标记（历史数据）不画。
 * AI 推算的那一枚，鼠标悬停（或键盘聚焦）显示解析里的结论句，没有就什么都不显示。
 * 依赖由 create(deps) 交进来（与 ui_columns 同一种写法），模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var appendBody = deps.appendBody;

    // 插件自己的反向域名扩展键：来源标记只认这一格（与后端 answer_extract 同源）。
    var EDITOR_NS = "org.jiuzhang.editor";
    // 只给这两档画角标：原件最可信、默认不添噪；无标记＝未知，也不画。
    var TAGS = {
      solution: { text: "解析抽" },
      ai_solved: { text: "AI 推算" }
    };
    // 结论句是悬停补充，不是正文：字数收在一条中等长度句子里，超出截断。
    var HINT_MAX = 120;
    // 结论句的两把尺子：末尾「答案：…」优先，其次是解析里带结论词的句子。
    var ANSWER_LINE_RE = /答案[ \t]*[:：][ \t]*([^。；;\n]+)/g;
    var CONCLUSION_RE = /[^。；;\n]*(?:故选|应选|故填|故答案为|答案为|综上|所以|因此)[^。；;\n]*/g;
    var TRIM_CHARS = " \t\r\n，,、。；;：:";

    function blank(value) {
      return !String(value == null ? "" : value).trim();
    }

    /** 角标取值：只认两档已知来源，别的（含无标记、认不出的值）一律当未知。 */
    function answerFrom(extensions) {
      var own = extensions && typeof extensions === "object"
        ? extensions[EDITOR_NS] : null;
      var value = own && typeof own === "object"
        ? String(own.answer_from == null ? "" : own.answer_from).trim() : "";
      return Object.prototype.hasOwnProperty.call(TAGS, value) ? value : "";
    }

    /** 正则的最后一个命中：结论句有多句时保留最后一句（结论在末尾）。 */
    function lastHit(re, text) {
      var found = "";
      var match = null;
      re.lastIndex = 0;
      while ((match = re.exec(text)) !== null) {
        var value = String(match[1] == null ? match[0] : match[1]).trim();
        if (value) found = value;
        if (re.lastIndex === match.index) re.lastIndex += 1;
      }
      return found;
    }

    /** 解析里的结论句：抽不到、太长或空白就回空串——悬停内容宁缺毋滥。 */
    function conclusionOf(analysis) {
      var text = String(analysis == null ? "" : analysis).trim();
      if (!text) return "";
      var found = lastHit(ANSWER_LINE_RE, text) || lastHit(CONCLUSION_RE, text);
      found = String(found || "").replace(/\s+/g, " ").trim();
      while (found && TRIM_CHARS.indexOf(found.charAt(found.length - 1)) >= 0) {
        found = found.slice(0, -1);
      }
      if (!found) return "";
      return found.length > HINT_MAX ? found.slice(0, HINT_MAX) + "…" : found;
    }

    /** 一枚来源角标：细字、无边框；有结论句才可悬停/聚焦，没有就只是几个字。 */
    function badge(tag) {
      var span = el("span", "ed-q-tag", tag.text);
      span.setAttribute("data-from", tag.from);
      if (!tag.hint) return span;
      span.setAttribute("data-hint", tag.hint);
      span.setAttribute("tabindex", "0");
      span.setAttribute("aria-label", tag.text + "：" + tag.hint);
      return span;
    }

    /** 一块 = 小灰标题 + 正文；正文空白就整块不出现（空标题比没有标题更糟）。 */
    function appendBlock(parent, className, kind, label, text, tag) {
      if (!parent || blank(text)) return null;
      var block = el("div", className);
      block.setAttribute("data-ed-block", kind);
      var head = el("p", "ed-q-label", label);
      if (tag) head.appendChild(badge(tag));
      block.appendChild(head);
      appendBody(block, text);
      parent.appendChild(block);
      return block;
    }

    /** 答案与解析各画各的：只认字段本身有没有值，绝不按长短或换行猜谁是谁。 */
    function append(parent, parsed, extensions) {
      var source = parsed || {};
      var from = answerFrom(extensions);
      var tag = from ? {
        text: TAGS[from].text,
        from: from,
        // 只有 AI 推算要给「可核对」的抓手：结论句取自本题解析正文。
        hint: from === "ai_solved" ? conclusionOf(source.analysis) : ""
      } : null;
      return {
        answer: appendBlock(parent, "ed-q-answer", "answer", "答案", source.answer, tag),
        analysis: appendBlock(parent, "ed-q-analysis", "analysis", "解析", source.analysis)
      };
    }

    return {
      append: append,
      appendBlock: appendBlock,
      answerFrom: answerFrom,
      conclusionOf: conclusionOf
    };
  }

  global.JzoAnswerBlocks = { create: create };
})(window);
