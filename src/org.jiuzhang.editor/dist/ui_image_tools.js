/**
 * ui_image_tools.js —— 渲染栏配图的浮动工具条（2026-12-13）。
 *
 * 单击题干/选项/解析里的行内配图，在题块内浮出四颗按钮：上排「放大」「缩小」，
 * 下排「加入黑名单」「删除」。删除只把这张图从**当前位置**摘掉，加入黑名单先把
 * 图交给底座按 sha256 记账，成功后再删。顶部的整题裁图（figure.ed-q-image）不是
 * 正文配图：它不挂这条工具条，改由原卷浮窗框选重切。
 *
 * 约束：
 * - 缩放只改显示上限（行内图 150px），不动源文件；
 * - 所有动作都 stopPropagation，点图/点按钮不触发别处的编辑行为；
 * - AI 忙时整条工具条不出现，避免与识别回填抢同一份文档；
 * - 独立模块，可整块下架：index.html 去掉本文件 + ui_columns 里 decorate 一处即可。
 */
(function (global) {
  "use strict";

  var STEP = 1.25;
  var MIN_SCALE = 0.5;
  var MAX_SCALE = 3;
  var INLINE_BASE = 150;
  var FIGURE_BASE = 690;

  // 与 ui_batch_view 同一套 24 网格、1.8 描边；废纸篓直接借现成那枚。
  var PATHS = {
    "zoom-in": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4.2-4.2M8 11h6M11 8v6",
    "zoom-out": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4.2-4.2M8 11h6",
    // 圆圈 + 斜杠：一眼看出「这张图不要」。
    blacklist: "M12 4.5a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15zM7 17 17 7",
    trash: "M4 7h16M9.5 4.5h5V7h-5z"
      + "M6.5 7l.9 12.1A1.9 1.9 0 0 0 9.3 21h5.4a1.9 1.9 0 0 0 1.9-1.9L17.5 7M10 11v6M14 11v6",
    // 裁切框：两条直角边交叉，表示从原卷上重新框一块。
    recrop: "M6 2v14a2 2 0 0 0 2 2h14M2 6h14a2 2 0 0 1 2 2v14",
    move: "M4 12h15M13 6l6 6-6 6"
  };
  var GLYPHS = { "zoom-in": "＋", "zoom-out": "－", blacklist: "⊘", trash: "删", recrop: "切", move: "→" };
  var OPTION_LETTERS = "ABCDEFGH";
  // 答案目标：question_contract 的 IMAGE_ROLES 只有 stem/option/solution，没有 answer。
  // 用 solution（合法、无 option_key）落 images.role，答案正文里的图仍由 item.source 的 answer 环境渲染。
  var ANSWER_IMAGE_ROLE = "solution";

  // 两颗红按钮都要二次确认：删除只摘本题，拉黑还要落库。文案分开写，
  // 老师一眼能看出自己点的是哪一件事，不会被「拉黑必删除」吓错。
  var CONFIRM_COPY = {
    blacklist: {
      title: "加入黑名单并删除这张图？",
      text: "加入黑名单会同时从本题删除这张图，并写入黑名单；"
        + "以后识别/入库会按内容指纹（sha256 + 感知哈希）自动拦截这张图及其相似变体。",
      ok: "确认拉黑"
    },
    delete: {
      title: "删除这张配图？",
      text: "仅从本题删除这张图片，不加入黑名单。",
      ok: "删除"
    }
  };

  var SVG_NS = "http://www.w3.org/2000/svg";

  function create(deps) {
    var el = deps.el;
    var state = deps.coreState && deps.coreState.state;
    var hostCall = deps.hostCall;
    var toast = deps.toast || function () {};
    var refreshRow = deps.refreshRow || function () {};
    var refreshSourceCell = deps.refreshSourceCell || function () {};
    var markDirty = deps.markDirty || function () {};
    var publishSelectionSoon = deps.publishSelectionSoon || function () {};
    var queueWorklistSave = deps.queueWorklistSave || function () {};
    var recropImage = deps.recropImage || null;
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var batchIcon = deps.icon || global.JzoEditorBatchView && global.JzoEditorBatchView.icon;
    var renderBodyEl = deps.renderBodyEl;
    var current = null;
    var activeConfirm = null;
    var moveMenu = null;

    // ---------- 小工具 ----------
    function hasClass(node, name) {
      return Boolean(node && node.nodeType === 1 && node.classList
        && node.classList.contains(name));
    }

    function iconNode(kind) {
      if (kind === "trash" && typeof batchIcon === "function") {
        try { return batchIcon("trash"); } catch (error) { /* 测试替身没 SVG 时走下面的降级 */ }
      }
      if (doc.createElementNS) {
        var svg = doc.createElementNS(SVG_NS, "svg");
        svg.setAttribute("class", "ed-img-icon");
        svg.setAttribute("aria-hidden", "true");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("width", "18");
        svg.setAttribute("height", "18");
        svg.setAttribute("fill", "none");
        svg.setAttribute("stroke", "currentColor");
        svg.setAttribute("stroke-width", "1.8");
        svg.setAttribute("stroke-linecap", "round");
        svg.setAttribute("stroke-linejoin", "round");
        var path = doc.createElementNS(SVG_NS, "path");
        path.setAttribute("d", PATHS[kind] || "");
        svg.appendChild(path);
        return svg;
      }
      var glyph = el("span", "ed-img-glyph", GLYPHS[kind] || "");
      glyph.setAttribute("aria-hidden", "true");
      return glyph;
    }

    function button(action, label, kind) {
      var node = el("button", "ed-img-tool");
      node.setAttribute("type", "button");
      node.setAttribute("data-action", action);
      node.setAttribute("title", label);
      node.setAttribute("aria-label", label);
      node.appendChild(iconNode(kind || action));
      return node;
    }

    function setOff(node, off) {
      if (!node) return;
      if (off) {
        node.setAttribute("disabled", "disabled");
        if (node.classList) node.classList.add("is-off");
      } else {
        node.removeAttribute("disabled");
        if (node.classList) node.classList.remove("is-off");
      }
    }

    // ---------- 二次确认（复用 panel_dialog.css 的 ep-modal 样式） ----------
    function closeConfirm(confirmed) {
      var dialog = activeConfirm;
      if (!dialog) return;
      activeConfirm = null;
      if (dialog.node && dialog.node.parentNode) {
        dialog.node.parentNode.removeChild(dialog.node);
      }
      var back = dialog.previousFocus;
      if (back && typeof back.focus === "function") {
        try { back.focus(); } catch (error) { /* 触发按钮可能已随工具条收起 */ }
      }
      if (confirmed && typeof dialog.onConfirm === "function") dialog.onConfirm();
    }

    function openConfirm(kind, trigger, onConfirm) {
      var copy = CONFIRM_COPY[kind];
      var host = doc && doc.body;
      if (!copy || !host || !host.appendChild) return;
      if (activeConfirm) closeConfirm(false);

      var node = el("div", "ep-modal ed-q-img-confirm");
      node.setAttribute("role", "dialog");
      node.setAttribute("aria-modal", "true");
      node.setAttribute("aria-labelledby", "edQImgConfirmTitle");
      node.setAttribute("aria-describedby", "edQImgConfirmText");
      var card = el("div", "ep-modal-card");
      var title = el("h3", "ep-modal-title");
      title.id = "edQImgConfirmTitle";
      title.textContent = copy.title;
      var text = el("p", "ep-modal-text");
      text.id = "edQImgConfirmText";
      text.textContent = copy.text;
      var actions = el("div", "ep-actions");
      var cancel = el("button", "ep-btn");
      cancel.setAttribute("type", "button");
      cancel.setAttribute("data-action", "cancel");
      cancel.textContent = "取消";
      var ok = el("button", "ep-btn ep-btn-danger");
      ok.setAttribute("type", "button");
      ok.setAttribute("data-action", "confirm");
      ok.textContent = copy.ok;
      actions.appendChild(cancel);
      actions.appendChild(ok);
      card.appendChild(title);
      card.appendChild(text);
      card.appendChild(actions);
      node.appendChild(card);
      host.appendChild(node);

      activeConfirm = {
        kind: kind, node: node, cancel: cancel, ok: ok,
        previousFocus: (doc && doc.activeElement) || trigger || null,
        onConfirm: onConfirm, busy: false
      };
      // 默认焦点必须落在「取消」：老师回车/误触时不能直接执行危险动作。
      if (typeof cancel.focus === "function") cancel.focus();

      node.addEventListener("click", function (event) {
        if (event.target !== node) return;
        event.preventDefault();
        event.stopPropagation();
        closeConfirm(false);
      });
      cancel.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        closeConfirm(false);
      });
      ok.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        var dialog = activeConfirm;
        if (!dialog || dialog.busy) return;
        // 连点只认第一下：先封按钮，再摘弹窗执行。
        dialog.busy = true;
        setOff(cancel, true);
        setOff(ok, true);
        closeConfirm(true);
      });
    }

    function trapConfirmFocus(event) {
      var dialog = activeConfirm;
      if (!dialog) return;
      var first = dialog.cancel;
      var last = dialog.ok;
      var active = doc.activeElement;
      if (event.shiftKey && active === first) {
        event.preventDefault();
        if (typeof last.focus === "function") last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        if (typeof first.focus === "function") first.focus();
      }
    }

    function pos(node, key) {
      return node && node.getAttribute ? String(node.getAttribute(key) || "") : "";
    }

    function isBusy() {
      return Boolean(state && state.ai && state.ai.busy);
    }

    // ---------- 正文引用 ----------
    function escapeRe(text) {
      return String(text).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    /** 只删指向这张图的引用 token，正文其余字符一个不动。 */
    function stripRefs(text, targets) {
      var value = String(text == null ? "" : text);
      (targets || []).forEach(function (raw) {
        var target = String(raw || "").trim();
        if (!target) return;
        var escaped = escapeRe(target);
        value = value.replace(new RegExp("!\\[[^\\]]*\\]\\(\\s*" + escaped + "\\s*\\)", "g"), "");
        value = value.replace(new RegExp(escaped, "g"), "");
      });
      // 只收行内多余空格；行首缩进（换行后的空格）原样保留。
      return value.replace(/([^\s])[ \t]{2,}/g, "$1 ").replace(/[ \t]+\n/g, "\n");
    }

    function matchEnv(text, name) {
      var begin = "\\begin{" + name + "}";
      var end = "\\end{" + name + "}";
      var start = text.indexOf(begin);
      if (start < 0) return null;
      var bodyAt = start + begin.length;
      var stop = text.indexOf(end, bodyAt);
      if (stop < 0) return null;
      return { start: start, end: stop + end.length, body: text.slice(bodyAt, stop) };
    }

    function replaceEnv(text, found, name, body) {
      return text.slice(0, found.start) + "\\begin{" + name + "}" + body
        + "\\end{" + name + "}" + text.slice(found.end);
    }

    /** 按字段改源码：题面只动 choices 之前，选项只动第 N 个 \item，解析只动 analysis/solution 环境。 */
    function editSource(source, field, targets, optionIndex) {
      var text = String(source == null ? "" : source);
      var question = matchEnv(text, "question");
      var name = "question";
      if (!question) { question = matchEnv(text, "problem"); name = "problem"; }
      if (field === "analysis") {
        // 新格式是 \begin{analysis}；旧格式 \begin{solution} 兼容，两个都要同步删引用。
        var analysis = matchEnv(text, "analysis");
        if (analysis) {
          text = replaceEnv(text, analysis, "analysis", stripRefs(analysis.body, targets));
        }
        var solution = matchEnv(text, "solution");
        return solution ? replaceEnv(text, solution, "solution", stripRefs(solution.body, targets)) : text;
      }
      if (field === "answer") {
        // 新格式 \begin{answer} 只删答案环境；旧 \begin{solution} 只删「答案：」那一行。
        var answer = matchEnv(text, "answer");
        if (answer) {
          text = replaceEnv(text, answer, "answer", stripRefs(answer.body, targets));
        }
        var legacy = matchEnv(text, "solution");
        if (legacy) {
          var head = /^[ \t]*答案[ \t]*[:：][^\n]*/.exec(legacy.body);
          if (head) {
            var rest = legacy.body.slice(head[0].length);
            text = replaceEnv(text, legacy, "solution", stripRefs(head[0], targets) + rest);
          } else {
            // 旧解析没有答案行时，答案目标与解析同体：只删引用，不破坏解析正文的其它内容。
            text = replaceEnv(text, legacy, "solution", stripRefs(legacy.body, targets));
          }
        }
        return text;
      }
      if (!question) return text;
      var body = question.body;
      if (field === "option") {
        var choices = matchEnv(body, "choices");
        if (choices) {
          var parts = choices.body.split(/\\item\b/);
          var position = Number(optionIndex);
          if (position >= 0 && position + 1 < parts.length) {
            parts[position + 1] = stripRefs(parts[position + 1], targets);
            body = replaceEnv(body, choices, "choices", parts.join("\\item"));
          }
        }
      } else {
        var at = body.indexOf("\\begin{choices}");
        body = at >= 0
          ? stripRefs(body.slice(0, at), targets) + body.slice(at)
          : stripRefs(body, targets);
      }
      return replaceEnv(text, question, name, body);
    }

    /** 选项图片被识别挂到多个选项时：把所有 \item 里的同一张图引用一起摘掉。 */
    function stripAllOptionsSource(text, targets) {
      var found = matchEnv(text, "choices");
      if (!found) return text;
      var parts = found.body.split(/\\item\b/);
      for (var i = 1; i < parts.length; i += 1) parts[i] = stripRefs(parts[i], targets);
      return replaceEnv(text, found, "choices", parts.join("\\item"));
    }

    function optionAt(question, key) {
      var list = (question && question.options) || [];
      for (var i = 0; i < list.length; i += 1) {
        if (list[i] && String(list[i].key || "") === String(key)) {
          return { option: list[i], index: i };
        }
      }
      return null;
    }

    function questionImageMatches(image, uri, imageId) {
      if (!image || typeof image !== "object") return false;
      if (imageId && String(image.id || "") === imageId) return true;
      return Boolean(uri) && String(image.uri || "") === uri;
    }

    /** 删除一张图：源码引用、文档字段、选项 image_ids / 整题 images 各归各改。 */
    function removeTarget(target, message) {
      var item = target.item;
      var question = (item && item.question) || {};
      var uri = target.uri;
      var imageId = target.imageId;
      var targets = [uri, imageId ? "asset://" + imageId : ""];
      var optionIndex = -1;
      if (target.field === "figure") {
        if (Array.isArray(question.images)) {
          question.images = question.images.filter(function (image) {
            return !questionImageMatches(image, uri, imageId);
          });
        }
      } else if (target.field === "option") {
        var hit = optionAt(question, target.optionKey);
        if (hit) {
          optionIndex = hit.index;
          if (typeof hit.option.content === "string") {
            hit.option.content = stripRefs(hit.option.content, targets);
          }
          if (Array.isArray(hit.option.image_ids) && imageId) {
            hit.option.image_ids = hit.option.image_ids.filter(function (value) {
              return String(value) !== imageId;
            });
          }
        }
      } else if (target.field === "analysis") {
        if (typeof question.solution === "string") question.solution = stripRefs(question.solution, targets);
      } else if (target.field === "answer") {
        question.answer = stripAnswerRefsInDoc(question.answer, targets);
      } else {
        if (typeof question.stem === "string") question.stem = stripRefs(question.stem, targets);
      }
      if (item) {
        item.source = editSource(item.source, target.field, targets, optionIndex);
        item.question = question;
        item.parsed = null;
        item.dirty = true;
      }
      hide();
      markDirty();
      refreshSourceCell(target.index);
      refreshRow(target.index);
      toast(message || "已从本题删除这张配图");
    }

    // ---------- 选项键 / 源码字段区间（与 ui_src_fields.valueRange 同口径） ----------
    function envSpan(text, name, from) {
      var begin = "\\begin{" + name + "}", end = "\\end{" + name + "}";
      var start = text.indexOf(begin, Number(from) || 0);
      if (start < 0) return null;
      var bodyStart = start + begin.length, stop = text.indexOf(end, bodyStart);
      if (stop < 0) return null;
      return { start: start, bodyStart: bodyStart, bodyEnd: stop, end: stop + end.length };
    }
    function trimRange(text, start, end) {
      var from = start, to = end;
      while (from < to && /\s/.test(text.charAt(from))) from += 1;
      while (to > from && /\s/.test(text.charAt(to - 1))) to -= 1;
      return { start: from, end: to };
    }
    function envBodyRange(text, env) {
      var start = env.bodyStart, end = env.bodyEnd;
      if (text.slice(start, start + 2) === "\r\n") start += 2;
      else if (text.charAt(start) === "\n") start += 1;
      if (end - start >= 2 && text.slice(end - 2, end) === "\r\n") end -= 2;
      else if (end > start && text.charAt(end - 1) === "\n") end -= 1;
      return trimRange(text, start, end);
    }
    function stemHostOf(text) {
      var question = envSpan(text, "question"), problem = envSpan(text, "problem");
      if (!question) return problem;
      if (!problem) return question;
      return question.start <= problem.start ? question : problem;
    }
    function stemRangeOf(text, host) {
      var start = host.bodyStart, end = host.bodyEnd;
      var choices = envSpan(text, "choices", host.bodyStart);
      if (choices && choices.start < host.bodyEnd) end = choices.start;
      if (text.slice(start, start + 2) === "\r\n") start += 2;
      else if (text.charAt(start) === "\n") start += 1;
      return trimRange(text, start, end);
    }
    function answerRangeOf(text, env) {
      var range = envBodyRange(text, env);
      var head = /^答案[ \t]*[:：][ \t]*/.exec(text.slice(range.start, range.end));
      if (head) range = { start: range.start + head[0].length, end: range.end };
      return range;
    }
    function sourceChoiceRanges(text, env) {
      var body = text.slice(env.bodyStart, env.bodyEnd);
      var marks = [];
      var re = /\\item\b/g;
      var match;
      while ((match = re.exec(body)) !== null) {
        marks.push({ start: match.index, end: match.index + match[0].length });
      }
      var ranges = [];
      if (!marks.length) {
        var only = trimRange(text, env.bodyStart, env.bodyEnd);
        return only.start < only.end ? [only] : [];
      }
      var lead = trimRange(text, env.bodyStart, env.bodyStart + marks[0].start);
      if (lead.start < lead.end) ranges.push(lead);
      for (var index = 0; index < marks.length; index += 1) {
        var segStart = env.bodyStart + marks[index].end;
        var segEnd = env.bodyStart + (index + 1 < marks.length ? marks[index + 1].start : body.length);
        var segment = text.slice(segStart, segEnd);
        if (!segment.trim()) ranges.push({ start: segStart, end: segStart });
        else {
          var leadLen = /^\s*/.exec(segment)[0].length;
          var trailLen = /\s*$/.exec(segment)[0].length;
          ranges.push({ start: segStart + leadLen, end: segEnd - trailLen });
        }
      }
      return ranges;
    }
    function legacySolutionRanges(text, sol) {
      var s = sol.bodyStart;
      var e = sol.bodyEnd;
      if (text.slice(s, s + 2) === "\r\n") s += 2;
      else if (text.charAt(s) === "\n") s += 1;
      if (e - s >= 2 && text.slice(e - 2, e) === "\r\n") e -= 2;
      else if (e > s && text.charAt(e - 1) === "\n") e -= 1;
      var coreStart = s;
      var coreEnd = e;
      while (coreStart < coreEnd && /\s/.test(text.charAt(coreStart))) coreStart += 1;
      while (coreEnd > coreStart && /\s/.test(text.charAt(coreEnd - 1))) coreEnd -= 1;
      var core = text.slice(coreStart, coreEnd);
      var head = /^答案[ \t]*[:：][ \t]*/.exec(core);
      var info = {
        hasHead: Boolean(head),
        coreStart: coreStart,
        coreEnd: coreEnd,
        answerRange: { start: coreStart, end: coreStart },
        analysisRange: { start: coreStart, end: coreEnd }
      };
      if (!head) return info;
      var prefixEnd = coreStart + head[0].length;
      var nl = text.indexOf("\n", prefixEnd);
      var lineEnd = nl >= 0 && nl < coreEnd ? nl : coreEnd;
      info.answerRange = trimRange(text, prefixEnd, lineEnd);
      info.analysisRange = lineEnd < coreEnd
        ? trimRange(text, lineEnd + 1, coreEnd)
        : { start: coreEnd, end: coreEnd };
      return info;
    }
    function fieldSourceRange(text, field, optionIndex) {
      if (field === "option") {
        var host = stemHostOf(text);
        if (!host) return null;
        var choices = envSpan(text, "choices", host.bodyStart);
        if (!choices) return null;
        return sourceChoiceRanges(text, choices)[Number(optionIndex) || 0] || null;
      }
      if (field === "stem") {
        var stemHost = stemHostOf(text);
        return stemHost ? stemRangeOf(text, stemHost) : null;
      }
      if (field === "answer") {
        var answerEnv = envSpan(text, "answer");
        if (answerEnv) return answerRangeOf(text, answerEnv);
        var solution = envSpan(text, "solution");
        if (!solution) return null;
        return legacySolutionRanges(text, solution).answerRange;
      }
      if (field === "analysis") {
        var analysisEnv = envSpan(text, "analysis");
        if (analysisEnv) return envBodyRange(text, analysisEnv);
        var sol = envSpan(text, "solution");
        return sol ? legacySolutionRanges(text, sol).analysisRange : null;
      }
      return null;
    }
    function insertStandaloneImage(text, range, uri, blankLine) {
      if (!range) return text;
      var hasContent = range.end > range.start;
      var at = range.end;
      var prefix = hasContent ? (blankLine ? "\n\n" : "\n") : "";
      if (!hasContent && at > 0) {
        var prev = text.charAt(at - 1);
        if (prev && prev !== "\n" && prev !== "\r" && !/\s/.test(prev) && prev !== "{") prefix = " ";
      }
      var next = text.charAt(at);
      var suffix = next && next !== "\n" && next !== "\r" ? "\n" : "";
      return text.slice(0, at) + prefix + "![](" + uri + ")" + suffix + text.slice(at);
    }
    function appendFieldSource(text, field, optionIndex, uri) {
      var source = String(text == null ? "" : text);
      if (field === "stem") {
        var host = stemHostOf(source);
        if (!host) {
          var block = "\\begin{question}\n![](" + uri + ")\n\\end{question}\n";
          return source ? block + "\n" + source.replace(/^[ \t\r\n]+/, "") : block;
        }
        return insertStandaloneImage(source, stemRangeOf(source, host), uri, true);
      }
      if (field === "option") {
        return insertStandaloneImage(source, fieldSourceRange(source, "option", optionIndex), uri, false);
      }
      if (field === "analysis") {
        var analysisEnv = envSpan(source, "analysis");
        if (analysisEnv) {
          return insertStandaloneImage(source, envBodyRange(source, analysisEnv), uri, false);
        }
        var sol = envSpan(source, "solution");
        if (sol) {
          var legacy = legacySolutionRanges(source, sol);
          return insertStandaloneImage(source, legacy.analysisRange, uri, false);
        }
        var answerEnv = envSpan(source, "answer");
        if (answerEnv) {
          var blockText = "\n\\begin{analysis}\n![](" + uri + ")\n\\end{analysis}\n";
          return source.slice(0, answerEnv.end) + blockText + source.slice(answerEnv.end);
        }
        return source.replace(/\s+$/, "")
          + "\n\n\\begin{answer}\n\n\\end{answer}\n\\begin{analysis}\n![](" + uri + ")\n\\end{analysis}\n";
      }
      if (field === "answer") {
        var answer = envSpan(source, "answer");
        if (answer) {
          return insertStandaloneImage(source, answerRangeOf(source, answer), uri, false);
        }
        var solution = envSpan(source, "solution");
        if (solution) {
          var info = legacySolutionRanges(source, solution);
          if (info.hasHead) return insertStandaloneImage(source, info.answerRange, uri, false);
          return source.slice(0, info.coreStart) + "答案：![](" + uri + ")\n" + source.slice(info.coreStart);
        }
        var analysis = envSpan(source, "analysis");
        if (analysis) {
          var before = "\\begin{answer}\n![](" + uri + ")\n\\end{answer}\n\n";
          return source.slice(0, analysis.start) + before + source.slice(analysis.start);
        }
        return source.replace(/\s+$/, "")
          + "\n\n\\begin{answer}\n![](" + uri + ")\n\\end{answer}\n\\begin{analysis}\n\n\\end{analysis}\n";
      }
      return source;
    }
    function questionImageIdFor(question, uri, imageId) {
      if (imageId) return imageId;
      var images = question && Array.isArray(question.images) ? question.images : [];
      for (var i = 0; i < images.length; i += 1) {
        if (images[i] && uri && String(images[i].uri || "") === String(uri)) return String(images[i].id || "");
      }
      return "";
    }
    function appendImageLine(text, uri, blankLine) {
      var value = String(text == null ? "" : text).replace(/\s+$/, "");
      return value ? value + (blankLine ? "\n\n" : "\n") + "![](" + uri + ")" : "![](" + uri + ")";
    }
    function stripAnswerRefsInDoc(answer, targets) {
      if (typeof answer === "string") return stripRefs(answer, targets);
      if (!answer || typeof answer !== "object") return answer;
      var copy = Object.assign({}, answer);
      ["content", "final"].forEach(function (key) {
        if (typeof copy[key] === "string") copy[key] = stripRefs(copy[key], targets);
      });
      return copy;
    }
    function appendAnswerRefInDoc(answer, uri) {
      if (typeof answer === "string") return appendImageLine(answer, uri, false);
      if (!answer || typeof answer !== "object") return answer;
      var copy = Object.assign({}, answer);
      if (typeof copy.content === "string") copy.content = appendImageLine(copy.content, uri, false);
      else if (typeof copy.final === "string" && !Array.isArray(copy.choice_keys)) copy.final = appendImageLine(copy.final, uri, false);
      return copy;
    }
    /** 本题实际存在的选项键：按 item.source 的 choices / \item 解析，非选择题返回空。 */
    function choiceKeysOf(item) {
      var source = String(item && item.source != null ? item.source : "");
      var host = stemHostOf(source);
      var choices = host ? envSpan(source, "choices", host.bodyStart) : envSpan(source, "choices");
      if (!choices) return [];
      var body = source.slice(choices.bodyStart, choices.bodyEnd);
      var re = /\\item\b/g;
      var count = 0;
      while (re.exec(body) !== null) count += 1;
      if (!count) return [];
      var opts = item && item.question && Array.isArray(item.question.options)
        ? item.question.options : [];
      var keys = [];
      for (var i = 0; i < count && i < OPTION_LETTERS.length; i += 1) {
        var key = "";
        if (opts[i] && opts[i].key) key = String(opts[i].key).toUpperCase();
        if (!/^[A-H]$/.test(key)) key = OPTION_LETTERS.charAt(i);
        if (keys.indexOf(key) < 0) keys.push(key);
      }
      return keys;
    }
    function moveTargetsOf(item) {
      var list = [{ kind: "stem", optionKey: "", label: "题干" }];
      choiceKeysOf(item).forEach(function (key) {
        list.push({ kind: "option", optionKey: key, label: "选项 " + key });
      });
      list.push({ kind: "answer", optionKey: "", label: "答案" }, { kind: "analysis", optionKey: "", label: "解析" });
      return list;
    }
    function sameMoveTarget(info, dest) {
      if (!dest || info.field !== dest.kind) return false;
      if (dest.kind === "option") return String(info.optionKey || "") === String(dest.optionKey || "");
      return true;
    }
    function ensureOptionInQuestion(question, key) {
      var hit = optionAt(question, key);
      if (hit) return hit;
      if (!Array.isArray(question.options)) question.options = [];
      var option = { key: key, content: "" };
      question.options.push(option);
      return { option: option, index: question.options.length - 1 };
    }
    function syncMovedImages(question, uri, imageId, dest) {
      if (!Array.isArray(question.images)) return;
      var images = question.images;
      var matches = [];
      images.forEach(function (image, index) {
        if (questionImageMatches(image, uri, imageId)) matches.push(index);
      });
      if (!matches.length) return;
      var role = dest.kind === "stem" ? "stem"
        : (dest.kind === "option" ? "option"
          : (dest.kind === "analysis" ? "solution" : ANSWER_IMAGE_ROLE));
      var first = matches[0];
      var next = [];
      images.forEach(function (image, index) {
        if (index === first) {
          var updated = Object.assign({}, image, { role: role });
          if (dest.kind === "option") updated.option_key = String(dest.optionKey || "");
          else delete updated.option_key;
          next.push(updated);
        } else if (matches.indexOf(index) >= 0) {
          // 同一张图的重复条目合并，避免两处同时出现。
        } else {
          next.push(image);
        }
      });
      question.images = next;
    }
    /**
     * 单张配图【移到】：从当前位置（源码 + item.question + options/image_ids + images 条目）
     * 彻底摘掉，再以独立行追加到目标字段末尾；题干目标空一行，选项/答案/解析另起一行。
     */
    function moveTarget(info, dest) {
      var item = info && info.item;
      if (!item || !dest) return false;
      var uri = String(info.uri || "").trim();
      if (!uri) return false;
      var question = item.question || (item.question = {});
      var imageId = questionImageIdFor(question, uri, String(info.imageId || "").trim());
      var targets = [uri, imageId ? "asset://" + imageId : ""];
      var currentField = info.field === "option" ? "option"
        : (info.field === "analysis" ? "analysis"
          : (info.field === "answer" ? "answer" : (info.field === "stem" ? "stem" : "")));
      if (!currentField) return false;
      var currentOptionIndex = -1;
      // 1) 从当前位置彻底摘掉（源码 + 文档模型）
      if (currentField === "option") {
        var allOptions = Array.isArray(question.options) ? question.options : [];
        allOptions.forEach(function (option) {
          if (!option) return;
          if (typeof option.content === "string") option.content = stripRefs(option.content, targets);
          if (Array.isArray(option.image_ids) && imageId) {
            option.image_ids = option.image_ids.filter(function (value) {
              return String(value) !== imageId;
            });
          }
        });
        var currentHit = optionAt(question, info.optionKey);
        if (currentHit) currentOptionIndex = currentHit.index;
        else currentOptionIndex = OPTION_LETTERS.indexOf(String(info.optionKey || "").toUpperCase());
      } else if (currentField === "analysis") {
        if (typeof question.solution === "string") question.solution = stripRefs(question.solution, targets);
      } else if (currentField === "answer") {
        question.answer = stripAnswerRefsInDoc(question.answer, targets);
      } else {
        if (typeof question.stem === "string") question.stem = stripRefs(question.stem, targets);
      }
      // 2) 目标字段若残留同一张图先摘掉，保证只保留目标末尾这一份
      var destField = dest.kind === "option" ? "option" : dest.kind;
      if (dest.kind === "option") {
        var destHit = ensureOptionInQuestion(question, dest.optionKey);
        if (destHit && destHit.option) {
          if (typeof destHit.option.content === "string") {
            destHit.option.content = stripRefs(destHit.option.content, targets);
          }
          if (Array.isArray(destHit.option.image_ids) && imageId) {
            destHit.option.image_ids = destHit.option.image_ids.filter(function (value) {
              return String(value) !== imageId;
            });
          }
        }
      } else if (dest.kind === "analysis") {
        if (typeof question.solution === "string") question.solution = stripRefs(question.solution, targets);
      } else if (dest.kind === "answer") {
        question.answer = stripAnswerRefsInDoc(question.answer, targets);
      } else {
        if (typeof question.stem === "string") question.stem = stripRefs(question.stem, targets);
      }
      // 3) 源码：当前位置摘掉 → 目标位置若已有同图先摘掉 → 目标末尾独立行追加
      var source = String(item.source == null ? "" : item.source);
      source = editSource(source, currentField, targets, currentOptionIndex);
      if (currentField === "option") source = stripAllOptionsSource(source, targets);
      if (dest.kind === "option") {
        var destPos = OPTION_LETTERS.indexOf(String(dest.optionKey || "").toUpperCase());
        if (destPos < 0) destPos = 0;
        source = editSource(source, "option", targets, destPos);
        source = appendFieldSource(source, "option", destPos, uri);
      } else {
        source = editSource(source, destField, targets, -1);
        source = appendFieldSource(source, destField, -1, uri);
      }
      item.source = source;
      // 4) 文档模型：目标追加 + images role/option_key 同步
      if (dest.kind === "option") {
        var targetHit = ensureOptionInQuestion(question, dest.optionKey);
        if (targetHit && targetHit.option) {
          targetHit.option.content = appendImageLine(targetHit.option.content || "", uri, false);
          if (imageId) {
            var ids = Array.isArray(targetHit.option.image_ids) ? targetHit.option.image_ids.slice() : [];
            if (ids.indexOf(imageId) < 0) ids.push(imageId);
            targetHit.option.image_ids = ids.slice(0, 4);
          }
        }
      } else if (dest.kind === "analysis") {
        question.solution = appendImageLine(question.solution || "", uri, false);
      } else if (dest.kind === "answer") {
        question.answer = appendAnswerRefInDoc(question.answer, uri);
      } else {
        question.stem = appendImageLine(question.stem || "", uri, true);
      }
      syncMovedImages(question, uri, imageId, dest);
      item.question = question;
      item.parsed = null;
      item.dirty = true;
      hide();
      markDirty();
      refreshSourceCell(info.index);
      refreshRow(info.index);
      publishSelectionSoon();
      queueWorklistSave();
      toast("已把配图移到" + dest.label + "末尾");
      return true;
    }

    // ---------- 工具条 ----------
    function scaleOf(img) {
      var value = Number(pos(img, "data-img-scale"));
      return value >= MIN_SCALE && value <= MAX_SCALE ? value : 1;
    }

    function applyScale(img, scale) {
      var next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));
      img.setAttribute("data-img-scale", String(next));
      if (!img.style) return next;
      var parent = img.parentNode;
      if (parent && parent.tagName === "FIGURE" && hasClass(parent, "ed-q-image")) {
        // 整题图按宽度收，永远不超过栏宽；缩放只动上限。
        img.style.maxWidth = "min(100%, " + Math.round(FIGURE_BASE * next) + "px)";
      } else {
        img.style.maxHeight = Math.round(INLINE_BASE * next) + "px";
        img.style.width = "auto";
      }
      return next;
    }

    function fieldOf(img) {
      if (pos(img, "data-img-option")) {
        return { field: "option", optionKey: pos(img, "data-img-option") };
      }
      var node = img.parentNode;
      while (node && node.nodeType === 1) {
        // 旧整题裁图（figure.ed-q-image）不是正文配图：不挂配图工具条。
        if (node.tagName === "FIGURE" && hasClass(node, "ed-q-image")) {
          return { field: "" };
        }
        if (hasClass(node, "ed-q-analysis") || pos(node, "data-ed-field") === "analysis") {
          return { field: "analysis" };
        }
        if (hasClass(node, "ed-q-answer") || hasClass(node, "ed-q-answer-value")
            || pos(node, "data-ed-field") === "answer") {
          return { field: "answer" };
        }
        if (hasClass(node, "ed-q-stem") || pos(node, "data-ed-field") === "stem") {
          return { field: "stem" };
        }
        if (pos(node, "data-ed-field") === "choice") {
          var posIndex = Number(pos(node, "data-ed-pos"));
          var key = OPTION_LETTERS.charAt(isFinite(posIndex) && posIndex >= 0 ? posIndex : 0) || "A";
          return { field: "option", optionKey: key };
        }
        node = node.parentNode;
      }
      return { field: "" };
    }

    function closeMoveMenu() {
      if (moveMenu && moveMenu.parentNode) moveMenu.parentNode.removeChild(moveMenu);
      moveMenu = null;
    }

    function hide() {
      if (!current) return;
      closeMoveMenu();
      if (current.toolbar.parentNode) current.toolbar.parentNode.removeChild(current.toolbar);
      if (current.img.classList) current.img.classList.remove("ed-img-pick");
      current = null;
    }

    function place(toolbar, img, block) {
      if (!toolbar.style || !img.getBoundingClientRect || !block.getBoundingClientRect) return;
      var imageBox = img.getBoundingClientRect();
      var blockBox = block.getBoundingClientRect();
      toolbar.style.left = Math.max(4, imageBox.right - blockBox.left + 8) + "px";
      toolbar.style.top = Math.max(4, imageBox.top - blockBox.top) + "px";
    }

    function show(block, img, item, index) {
      hide();
      var target = fieldOf(img);
      if (!target.field) return;
      var uri = pos(img, "data-img-uri");
      var imageId = pos(img, "data-img-id");
      var toolbar = el("div", "ed-q-img-tools");
      toolbar.setAttribute("role", "toolbar");
      toolbar.setAttribute("data-img-tools", uri);
      toolbar.setAttribute("aria-label", "配图工具");

      var zoomIn = button("zoom-in", "放大", "zoom-in");
      var zoomOut = button("zoom-out", "缩小", "zoom-out");
      var blacklist = button("blacklist", "加入黑名单", "blacklist");
      var remove = button("delete", "删除", "trash");
      var move = button("move", "移到", "move");
      move.className += " is-wide";
      var moveLabel = el("span", "ed-img-tool-label", "移到");
      move.appendChild(moveLabel);
      var recrop = button("recrop", "重新切图", "recrop");
      recrop.className += " is-wide";
      var recropLabel = el("span", "ed-img-tool-label", "重新切图");
      recrop.appendChild(recropLabel);
      toolbar.appendChild(zoomIn);
      toolbar.appendChild(zoomOut);
      toolbar.appendChild(blacklist);
      toolbar.appendChild(remove);
      toolbar.appendChild(move);
      toolbar.appendChild(recrop);

      var info = {
        block: block, img: img, item: item, index: index,
        toolbar: toolbar, uri: uri, imageId: imageId,
        field: target.field, optionKey: target.optionKey || "", busy: false
      };

      function syncBounds() {
        var scale = scaleOf(img);
        setOff(zoomIn, scale >= MAX_SCALE);
        setOff(zoomOut, scale <= MIN_SCALE);
      }

      zoomIn.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy || scaleOf(img) >= MAX_SCALE) return;
        applyScale(img, scaleOf(img) * STEP);
        syncBounds();
      });
      zoomOut.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy || scaleOf(img) <= MIN_SCALE) return;
        applyScale(img, scaleOf(img) / STEP);
        syncBounds();
      });
      blacklist.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy) return;
        if (!uri) { toast("这张图没有托管地址，无法加入黑名单"); return; }
        openConfirm("blacklist", blacklist, function () {
          info.busy = true;
          [zoomIn, zoomOut, blacklist, remove, recrop].forEach(function (node) { setOff(node, true); });
          hostCall("asset.blacklist", { uri: uri }).then(function () {
            info.busy = false;
            removeTarget(info, "已加入黑名单，并从本题移除");
          }, function (error) {
            info.busy = false;
            syncBounds();
            setOff(blacklist, false);
            setOff(remove, false);
            setOff(recrop, false);
            toast("加入黑名单失败：" + ((error && error.message) || error));
          });
        });
      });
      remove.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy) return;
        openConfirm("delete", remove, function () {
          removeTarget(info, "已从本题删除这张配图");
        });
      });
      move.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy) return;
        if (moveMenu) { closeMoveMenu(); return; }
        var menu = el("div", "ed-img-move-menu");
        menu.setAttribute("role", "menu");
        menu.setAttribute("aria-label", "移到");
        moveTargetsOf(item).forEach(function (dest) {
          var option = el("button", "ed-img-move-item");
          option.type = "button";
          option.setAttribute("role", "menuitem");
          option.setAttribute("data-action", "move-to");
          option.setAttribute("data-move-kind", dest.kind);
          if (dest.optionKey) option.setAttribute("data-move-option", dest.optionKey);
          option.setAttribute("data-move-target",
            dest.optionKey ? "option:" + dest.optionKey : dest.kind);
          option.textContent = dest.label;
          if (sameMoveTarget(info, dest)) {
            option.setAttribute("data-current", "true");
            option.setAttribute("disabled", "disabled");
          }
          option.addEventListener("click", function (clickEvent) {
            clickEvent.preventDefault();
            clickEvent.stopPropagation();
            if (info.busy || sameMoveTarget(info, dest)) return;
            moveTarget(info, dest);
          });
          menu.appendChild(option);
        });
        toolbar.appendChild(menu);
        moveMenu = menu;
      });
      recrop.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy) return;
        if (typeof recropImage !== "function") {
          toast("重新切图通道没有接上");
          return;
        }
        var opened = recropImage(item, index, {
          field: info.field,
          optionKey: info.optionKey,
          uri: info.uri,
          imageId: info.imageId
        });
        if (opened === false) return;
        hide();
      });

      block.appendChild(toolbar);
      place(toolbar, img, block);
      if (img.classList) img.classList.add("ed-img-pick");
      syncBounds();
      current = info;
    }

    // ---------- 事件 ----------
    function onClick(block, item, index, event) {
      var target = event.target;
      if (!target || target.nodeType !== 1 || target.tagName !== "IMG") return;
      if (!pos(target, "data-img-uri")) return;
      if (target.closest && target.closest("figure.ed-q-image")) return;
      event.preventDefault();
      event.stopPropagation();
      if (isBusy()) { toast("AI 正在处理，稍后再操作配图"); return; }
      if (current && current.toolbar.parentNode === block
          && current.img === target) return;
      show(block, target, item, index);
    }

    var bound = false;
    function bindGlobal() {
      if (bound) return;
      bound = true;
      if (doc && doc.addEventListener) {
        doc.addEventListener("mousedown", function (event) {
          // 弹窗里的点击不许顺手收掉底下的工具条：确认失败还要原样留着。
          if (activeConfirm) return;
          if (!current) return;
          var target = event.target;
          var node = target;
          while (node && node.nodeType === 1) {
            if (node === current.toolbar) return;
            node = node.parentNode;
          }
          if (target !== current.img) hide();
        }, true);
        doc.addEventListener("keydown", function (event) {
          if (activeConfirm) {
            if (event.key === "Escape" || event.key === "Esc") {
              event.preventDefault();
              event.stopPropagation();
              closeConfirm(false);
              return;
            }
            if (event.key === "Tab") {
              trapConfirmFocus(event);
              return;
            }
          }
          if (current && (event.key === "Escape" || event.key === "Esc")) hide();
        }, true);
      }
      if (renderBodyEl && renderBodyEl.addEventListener) {
        renderBodyEl.addEventListener("scroll", hide, true);
      }
      if (win && win.addEventListener) win.addEventListener("resize", hide);
    }

    function decorate(block, item, index) {
      if (!block || !item) return block;
      bindGlobal();
      block.addEventListener("click", function (event) {
        onClick(block, item, index, event);
      });
      return block;
    }

    return {
      decorate: decorate,
      hide: hide,
      // 测试与后续排障用：当前选中态与缩放口径
      current: function () { return current; },
      applyScale: applyScale,
      stripRefs: stripRefs,
      scaleOf: scaleOf,
      fieldOf: fieldOf,
      choiceKeysOf: choiceKeysOf,
      moveTargetsOf: moveTargetsOf,
      moveTarget: moveTarget,
      ANSWER_IMAGE_ROLE: ANSWER_IMAGE_ROLE
    };
  }

  global.JzoEditorImageTools = { create: create };
})(window);
