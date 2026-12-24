/**
 * core_render.js —— 题目契约 3.x → 安全 HTML（公式走宿主本地 MathJax）。
 *
 * 所有题目文本先转义再拼 DOM 字符串；公式渲染失败时退回源码文本，不抛错。
 * 不引 CDN、不碰宿主 DOM、不读环境变量。
 */
(function (global) {
  "use strict";

  var MATH_SPLIT = /(\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$[^$\n]*?\$)/;
  var IMAGE_MD = /!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+[^)]*)?\)/g;

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function safeImageUri(uri) {
    var raw = String(uri || "").trim();
    if (/^\/static\/uploads\/[^\s"'<>]+$/.test(raw)) return raw;
    if (/^uploads\/[^\s"'<>]+$/.test(raw)) return "/static/uploads/" + raw.slice(8);
    return "";
  }

  function renderMath(tex, display) {
    if (global.JzoMath && typeof global.JzoMath.render === "function") {
      try {
        var html = global.JzoMath.render(tex, display);
        if (html) return html;
      } catch (error) { /* 退回源码 */ }
    }
    return '<span class="pg-math-src">' + escapeHtml(tex) + "</span>";
  }

  function textWithInline(text) {
    var html = escapeHtml(text);
    html = html.replace(/!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+[^)]*)?\)/g, function (_, alt, uri) {
      var safe = safeImageUri(uri);
      if (!safe) return '<span class="pg-img-missing">[配图]</span>';
      return '<img class="pg-rich-img" src="' + escapeHtml(safe) + '" alt="' + escapeHtml(alt || "") + '">';
    });
    html = html.replace(/\\paren\*?(?:\s*\[[^\]]*\])?/g, "（　）");
    html = html.replace(/\\fillin\*?(?:\s*\[[^\]]*\])?/g, "____");
    html = html.replace(/\\textbf\{([^{}]*)\}/g, "<strong>$1</strong>");
    html = html.replace(/\\underline\{([^{}]*)\}/g, "<u>$1</u>");
    html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    html = html.replace(/\r\n|\r|\n/g, "<br>");
    return html;
  }

  /** Markdown + LaTeX 混排 → 安全 HTML（文字转义、公式 SVG）。 */
  function renderRich(text) {
    var source = String(text == null ? "" : text);
    if (!source) return "";
    var parts = source.split(MATH_SPLIT);
    var out = [];
    parts.forEach(function (part) {
      if (!part) return;
      if (MATH_SPLIT.test(part) && (part.charAt(0) === "$" || part.indexOf("\\(") === 0 || part.indexOf("\\[") === 0)) {
        var display = part.indexOf("$$") === 0 || part.indexOf("\\[") === 0;
        var body = part;
        if (part.indexOf("$$") === 0) body = part.slice(2, -2);
        else if (part.indexOf("\\(") === 0) body = part.slice(2, -2);
        else if (part.indexOf("\\[") === 0) body = part.slice(2, -2);
        else body = part.slice(1, -1);
        out.push(renderMath(body, display));
      } else {
        out.push(textWithInline(part));
      }
    });
    return out.join("");
  }

  function truncateSource(text, limit) {
    var raw = String(text == null ? "" : text);
    raw = raw.replace(IMAGE_MD, "[配图]");
    if (raw.length <= limit) return raw;
    return raw.slice(0, limit) + "…";
  }

  function stemSource(question, override) {
    var raw = override != null ? override : (question && question.stem) || "";
    return String(raw || "");
  }

  function summaryHtml(question, override) {
    return renderRich(truncateSource(stemSource(question, override), 220));
  }

  function choiceBlank(stem) {
    var text = String(stem || "").replace(/\\paren\*?(?:\s*\[[^\]]*\])?/g, "").trim();
    text = text.replace(/(?:\s*[（(]\s*(?:\\quad|\\qquad|\\hspace\{[^{}]*\}|[\s\u3000_])*\s*[)）])+\s*$/, "");
    return text;
  }

  function optionImages(question, key) {
    var images = question && Array.isArray(question.images) ? question.images : [];
    return images.filter(function (img) {
      return img && img.role === "option" && img.option_key === key;
    });
  }

  function imageHtml(image, small) {
    if (!image) return "";
    if (image.tikz_code) return '<span class="pg-img-tikz">[TikZ 图形]</span>';
    var uri = safeImageUri(image.uri);
    if (!uri) return '<span class="pg-img-missing">[配图]</span>';
    return '<img class="pg-rich-img' + (small ? " pg-rich-img-sm" : "") + '" src="' + escapeHtml(uri) + '" alt="' + escapeHtml(image.alt || "") + '">';
  }

  function extraStemImages(question) {
    var images = question && Array.isArray(question.images) ? question.images : [];
    var used = {};
    var stem = stemSource(question);
    images.forEach(function (img) {
      if (img && img.id && stem.indexOf("asset://" + img.id) >= 0) used[img.id] = true;
      if (img && img.uri && stem.indexOf(img.uri) >= 0) used[img.uri] = true;
    });
    return images.filter(function (img) {
      if (!img || img.role !== "stem") return false;
      if (img.id && used[img.id]) return false;
      if (img.uri && used[img.uri]) return false;
      return true;
    });
  }

  function optionsHtml(question) {
    var options = question && Array.isArray(question.options) ? question.options : [];
    if (!options.length) return "";
    var html = '<div class="pg-options">';
    options.forEach(function (option) {
      if (!option) return;
      var images = optionImages(question, option.key);
      var extra = images.map(function (img) { return imageHtml(img, true); }).join("");
      html += '<div class="pg-option"><span class="pg-option-key">' + escapeHtml(option.key) + ".</span>"
        + '<span class="pg-option-body">' + renderRich(option.content || "") + extra + "</span></div>";
    });
    html += "</div>";
    return html;
  }

  function stemHtml(question, options) {
    var opts = options || {};
    var source = stemSource(question, opts.override);
    var qType = question && question.type;
    if (opts.choiceBlank && (qType === "single_choice" || qType === "multiple_choice")) {
      source = choiceBlank(source);
    }
    var html = renderRich(source);
    if (opts.appendChoiceBlank && (qType === "single_choice" || qType === "multiple_choice")) {
      html += ' <span class="pg-choice-blank" data-choice-blank>' + escapeHtml(opts.blankText || "（　　）") + "</span>";
    }
    if (opts.appendFillin && qType === "fill_blank" && source.indexOf("\\fillin") < 0) {
      html += ' <span class="pg-fill-blank">____</span>';
    }
    var extras = extraStemImages(question);
    if (extras.length) {
      html += '<div class="pg-q-figures">' + extras.map(function (img) {
        return imageHtml(img, false);
      }).join("") + "</div>";
    }
    return html || '<span class="pg-empty-text">（空题干）</span>';
  }

  function choiceAnswerText(question) {
    var answer = question && question.answer || {};
    if (Array.isArray(answer.choice_keys) && answer.choice_keys.length) {
      return answer.choice_keys.join("");
    }
    return String(answer.final || "").trim();
  }

  function answerText(question) {
    var answer = question && question.answer || {};
    if (question && (question.type === "single_choice" || question.type === "multiple_choice")) {
      var choice = choiceAnswerText(question);
      if (choice) return choice;
    }
    return String(answer.content || answer.final || "").trim();
  }

  function solutionEntries(question) {
    var raw = question && question.solutions;
    var entries = [];
    if (Array.isArray(raw)) {
      raw.forEach(function (item) {
        if (item && String(item.content || "").trim()) {
          entries.push({
            title: String(item.title || "").trim() || "",
            content: String(item.content || "").trim(),
            is_primary: Boolean(item.is_primary)
          });
        }
      });
    }
    if (entries.length) {
      var primary = 0;
      entries.forEach(function (item, index) { if (item.is_primary) primary = index; });
      if (primary > 0) {
        entries = [entries[primary]].concat(entries.filter(function (_, index) { return index !== primary; }));
      }
      return entries;
    }
    var single = String(question && question.solution || "").trim();
    return single ? [{ title: "", content: single, is_primary: true }] : [];
  }

  function answerHtml(question, options) {
    var opts = options || {};
    var answer = answerText(question);
    var entries = solutionEntries(question);
    var html = "";
    if (answer) {
      html += '<div class="pg-answer-line"><span class="pg-answer-label">答案</span>'
        + '<span class="pg-answer-content">' + renderRich(answer) + "</span></div>";
    }
    if (entries.length) {
      html += '<div class="pg-solution-list">';
      entries.forEach(function (entry, index) {
        var title = entry.title;
        if (!title && entries.length > 1) title = "解法" + "一二三四五六七八".charAt(index);
        html += '<div class="pg-solution-item">';
        if (title) html += '<div class="pg-solution-title">' + escapeHtml(title) + "</div>";
        html += '<div class="pg-solution-content">' + renderRich(entry.content) + "</div></div>";
      });
      html += "</div>";
    }
    if (!html) html = '<div class="pg-answer-empty">本题暂无答案与解析。</div>';
    if (opts.inplace && answer && (question.type === "single_choice" || question.type === "multiple_choice")) {
      html = '<div class="pg-inplace-note">原位答案：' + escapeHtml(answer) + "</div>" + html;
    }
    return html;
  }

  function questionTags(question) {
    var taxonomy = question && question.taxonomy || {};
    var names = [];
    if (taxonomy.knowledge_names && typeof taxonomy.knowledge_names === "object") {
      Object.keys(taxonomy.knowledge_names).forEach(function (code) {
        var value = taxonomy.knowledge_names[code];
        if (value && names.indexOf(value) < 0) names.push(value);
      });
    }
    if (!names.length && Array.isArray(taxonomy.knowledge_point_ids)) {
      names = taxonomy.knowledge_point_ids.slice(0, 6);
    }
    return names.slice(0, 6);
  }

  function sourceText(question) {
    var source = question && question.source;
    if (source && typeof source === "object") {
      var parts = [];
      if (source.paper_title) parts.push(source.paper_title);
      if (source.year) parts.push(String(source.year));
      if (source.question_no) parts.push("第 " + source.question_no + " 题");
      return parts.join(" · ");
    }
    return typeof source === "string" ? source : "";
  }

  function subjectModule(question) {
    var ext = question && question.extensions || {};
    var engine = ext["org.jiuzhang.bank-engine"] || {};
    return String(engine.module_name || engine.module || "").trim();
  }

  global.JzoPaperRender = {
    answerHtml: answerHtml,
    answerText: answerText,
    choiceBlank: choiceBlank,
    escapeHtml: escapeHtml,
    optionsHtml: optionsHtml,
    questionTags: questionTags,
    renderRich: renderRich,
    safeImageUri: safeImageUri,
    solutionEntries: solutionEntries,
    sourceText: sourceText,
    stemHtml: stemHtml,
    subjectModule: subjectModule,
    summaryHtml: summaryHtml
  };
})(window);
