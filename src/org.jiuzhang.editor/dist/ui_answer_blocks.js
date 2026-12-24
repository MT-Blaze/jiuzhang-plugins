/**
 * ui_answer_blocks.js —— 画布每道题底部的「答案 / 解析」两块（2026-12-08）。
 *
 * 数据侧 answer 与 solution 是两个独立字段，渲染侧就各自成块：
 * 有值才画，两个都空就什么都不画。答案只高亮「答案：」+ 值这段文字，蓝底
 * 宽度贴文字（不铺满整栏）；解析标题与答案标签同一套字形，青黛色、独占一行。
 * 空答案/空解析仍整块不画。
 * 答案块行尾带一枚来源角标（2026-12-08 三档口径）：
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
    // 答案解析都走富文本；答案要跟标签同一行，必须用 appendRich 往行内挂节点，
    // 不能用 appendBody（它会另起 .ed-line 块，正好把「答案：」和值拆成两行）。
    var appendRich = deps.appendRich || function (parent, text) {
      parent.appendChild(document.createTextNode(String(text == null ? "" : text)));
    };
    // 显示层的小问切段（core_rich 单源）：内联（1）（2）各自另起一行，不动存储源码。
    // 拿不到就退化为不切，保证旧环境照常显示。
    var splitSubitems = deps.splitSubitems || function (text) { return [text]; };

    /** 答案值按「小问标记」切成若干行：已有换行不丢，也不重复加空行。 */
    function answerLines(text) {
      var lines = [];
      String(text == null ? "" : text).split(/\r?\n/).forEach(function (raw) {
        var line = String(raw == null ? "" : raw).trim();
        if (!line) return;
        splitSubitems(line, true).forEach(function (segment) {
          var clean = String(segment == null ? "" : segment).trim();
          if (clean) lines.push(clean);
        });
      });
      return lines;
    }

    /** 解析正文：把小问标记之前补成换行，交给 appendBody 现有的分行/小问首行缩进口径。 */
    function analysisText(text) {
      var source = String(text == null ? "" : text);
      if (!source) return source;
      return splitSubitems(source, false).join("\n");
    }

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
    function appendBlock(parent, className, kind, label, text, tag, labelClass) {
      if (!parent || blank(text)) return null;
      var block = el("div", className);
      block.setAttribute("data-ed-block", kind);
      if (kind === "analysis") {
        block.setAttribute("contenteditable", "true");
        block.setAttribute("data-ed-field", "analysis");
        block.setAttribute("spellcheck", "false");
      }
      var head = el("p", labelClass ? "ed-q-label " + labelClass : "ed-q-label", label);
      if (kind === "analysis") head.setAttribute("contenteditable", "false");
      if (tag) head.appendChild(badge(tag));
      block.appendChild(head);
      appendBody(block, text);
      parent.appendChild(block);
      return block;
    }

    /**
     * 答案行：外层只做块级定位；蓝底只挂在里层 .ed-q-answer-line 上，
     * 它是 inline-block + fit-content，宽度从「答案：」到答案值为止，不铺满整栏。
     * 值仍走富文本（公式/图片不丢），但不用 appendBody 起块；空答案整块不画。
     * 来源角标放在蓝底外面，避免把高亮拉长到行尾。
     */
    function appendAnswer(parent, text, tag, allowEmpty) {
      if (!parent || (blank(text) && !allowEmpty)) return null;
      var block = el("div", "ed-q-answer");
      block.setAttribute("data-ed-block", "answer");
      var line = el("span", "ed-q-answer-line");
      line.appendChild(el("span", "ed-q-label", "答案："));
      line.appendChild(document.createTextNode(" "));
      var value = el("span", "ed-q-answer-value");
      value.setAttribute("contenteditable", "true");
      value.setAttribute("data-ed-field", "answer");
      value.setAttribute("spellcheck", "false");
      if (blank(text)) {
        value.setAttribute("data-placeholder", "点击填写答案");
        value.setAttribute("title", "点击直接填写答案");
      }
      // 小问各自一行：行间用 <br>，标签只在第一行行首，天蓝底仍包住整段文字。
      var lines = answerLines(text);
      if (!lines.length) lines = [String(text == null ? "" : text).trim()];
      lines.forEach(function (one, index) {
        if (index) value.appendChild(document.createElement("br"));
        appendRich(value, one);
      });
      line.appendChild(value);
      block.appendChild(line);
      if (tag) {
        block.appendChild(document.createTextNode(" "));
        block.appendChild(badge(tag));
      }
      parent.appendChild(block);
      return block;
    }

    var CN_NUMERALS = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十"];

    /** 多解题：主解之外的解析按标题（或「解析二/三」）各自成块，只显示不改。 */
    function appendExtraSolutions(parent, entries) {
      if (!Array.isArray(entries) || entries.length <= 1) return;
      entries.slice(1).forEach(function (entry, offset) {
        if (!entry || blank(entry.content)) return;
        var position = offset + 2;
        var title = String(entry.title == null ? "" : entry.title).trim()
          || ("解析" + (CN_NUMERALS[position] || position));
        appendBlock(parent, "ed-q-analysis ed-q-analysis-extra", "analysis_extra",
          title, analysisText(entry.content), null, "ed-q-analysis-label");
      });
    }

    /** 答案与解析各画各的：只认字段本身有没有值，绝不按长短或换行猜谁是谁。 */
    function append(parent, parsed, extensions) {
      var source = parsed || {};
      var type = String(source.type || "");
      // 解答 / 证明题答案允许空着；有解析时画一块可点击的空答案行，老师可直接在渲染栏填。
      var emptyAnswerAllowed = (type === "solution" || type === "proof")
        && !blank(source.analysis);
      var from = blank(source.answer) ? "" : answerFrom(extensions);
      var tag = from ? {
        text: TAGS[from].text,
        from: from,
        // 只有 AI 推算要给「可核对」的抓手：结论句取自本题解析正文。
        hint: from === "ai_solved" ? conclusionOf(source.analysis) : ""
      } : null;
      var entries = Array.isArray(source.solutions) ? source.solutions : [];
      var primaryTitle = (entries.length && entries[0] && String(entries[0].title || "").trim())
        || "解析";
      var primary = appendBlock(parent, "ed-q-analysis", "analysis", primaryTitle,
        analysisText(source.analysis), null, "ed-q-analysis-label");
      appendExtraSolutions(parent, entries);
      return {
        answer: appendAnswer(parent, source.answer, tag, emptyAnswerAllowed),
        analysis: primary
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
