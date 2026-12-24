/**
 * ui_src_fields.js —— 源码栏的四块编辑层（题干 / 选项 / 答案 / 解析）。
 *
 * 界面只显示四块正文，不显示 exam-zh 环境标签；底层 item.source 始终保留
 * 完整环境包裹。改某一块只替换该块对应源码区间，环境、图片、环境外内容都保留。
 * 依赖一律由 create(deps) 交进来。单文件不超过 1000 行。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var doc = deps.document || global.document;
    var parseExamSource = deps.parseExamSource;
    // core_state.OPTION_KEYS 是字母数组（"ABCDEFGH".split("")），也可能有调用方传字符串；
    // 统一归一成字符串，避免渲染选项时调用数组上没有的 charAt 把整批渲染打断。
    var rawOptionKeys = deps.optionKeys;
    var OPTION_KEYS = Array.isArray(rawOptionKeys)
      ? rawOptionKeys.join("")
      : (typeof rawOptionKeys === "string" && rawOptionKeys ? rawOptionKeys : "ABCDEFGH");
    function optionKeyAt(pos) {
      return OPTION_KEYS.charAt(pos) || String.fromCharCode(65 + pos);
    }
    // 空题干/答案/解析折叠成单行高度（无边框，一行字的高度 24px）。
    var SINGLE_LINE_MIN = 24;
    var CHOICE_TYPES = { single_choice: true, multiple_choice: true };
    var ENV_TAG_RE = /\\(?:begin|end)\s*\{(?:question|problem|choices|answer|analysis|solution)\}/;
    var ITEM_RE = /\\item\b/;

    var solutionsUI = (global.JzoEditorSrcSolutions && deps.examSource)
      ? global.JzoEditorSrcSolutions.create({
          document: doc, el: createEl, examSource: deps.examSource, toast: toast
        })
      : null;

    function solutionsHooks() {
      return {
        commit: function (item, index, nextSource) {
          if (typeof deps.commitField === "function") {
            deps.commitField(index, nextSource,
              { structure: true, field: "analysis", pos: 0, node: null });
          } else {
            item.source = nextSource;
            item.parsed = null;
            item.dirty = true;
          }
        },
        bind: bindField,
        makeArea: makeArea,
        growAll: function (content) {
          if (typeof deps.growTextarea !== "function" || !content.querySelectorAll) return;
          Array.prototype.forEach.call(content.querySelectorAll(".ed-src-area"),
            function (node) { deps.growTextarea(node); });
        }
      };
    }

    function createEl(tag, className) {
      if (typeof deps.el === "function") return deps.el(tag, className);
      var node = doc.createElement(tag);
      if (className) node.className = className;
      return node;
    }

    function attr(node, name, value) {
      if (!node) return;
      if (node.setAttribute) node.setAttribute(name, String(value));
      else node[name] = value;
    }

    function clamp(value, min, max) {
      return Math.max(min, Math.min(max, value));
    }

    function toast(message) {
      if (typeof deps.toast === "function") deps.toast(message, "error");
    }

    function envSpan(text, name, from) {
      var begin = "\\begin{" + name + "}";
      var end = "\\end{" + name + "}";
      var start = text.indexOf(begin, Number(from) || 0);
      if (start < 0) return null;
      var bodyStart = start + begin.length;
      var stop = text.indexOf(end, bodyStart);
      if (stop < 0) return null;
      return { start: start, bodyStart: bodyStart, bodyEnd: stop, end: stop + end.length };
    }

    function stemHost(text) {
      var question = envSpan(text, "question");
      var problem = envSpan(text, "problem");
      if (!question) return problem;
      if (!problem) return question;
      return question.start <= problem.start ? question : problem;
    }

    function trimRange(text, start, end) {
      var from = start;
      var to = end;
      while (from < to && /\s/.test(text.charAt(from))) from += 1;
      while (to > from && /\s/.test(text.charAt(to - 1))) to -= 1;
      return { start: from, end: to };
    }

    /** 环境正文去掉紧贴 begin/end 的换行后，再收掉外层空白。 */
    function envBodyRange(text, env) {
      var start = env.bodyStart;
      var end = env.bodyEnd;
      if (text.slice(start, start + 2) === "\r\n") start += 2;
      else if (text.charAt(start) === "\n") start += 1;
      if (end - start >= 2 && text.slice(end - 2, end) === "\r\n") end -= 2;
      else if (end > start && text.charAt(end - 1) === "\n") end -= 1;
      return trimRange(text, start, end);
    }

    /** 题干正文：question/problem 里 choices 之前的一段；环境换行保留在外层。 */
    function stemRange(text, host) {
      var start = host.bodyStart;
      var end = host.bodyEnd;
      var choices = envSpan(text, "choices", host.bodyStart);
      if (choices && choices.start < host.bodyEnd) end = choices.start;
      if (text.slice(start, start + 2) === "\r\n") start += 2;
      else if (text.charAt(start) === "\n") start += 1;
      return trimRange(text, start, end);
    }

    /**
     * answer 环境正文：若存量写成「答案：C」，界面只显示 C；返回正文区间时跳过前缀。
     */
    function answerEnvRange(text, env) {
      var range = envBodyRange(text, env);
      var body = text.slice(range.start, range.end);
      var head = /^答案[ \t]*[:：][ \t]*/.exec(body);
      if (head) range = { start: range.start + head[0].length, end: range.end };
      return range;
    }

    /** choices 里每个 \item 正文的绝对区间（与 splitChoices 同口径，含开头游离文本）。 */
    function itemRanges(text, env) {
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

    /** 旧 solution 环境：答案行与解析在源码里的精确区间（与 parseExamSource 同口径）。 */
    function legacyInfo(text, sol, parsed) {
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
        answerFound: false,
        analysisFound: false,
        answerRange: { start: coreStart, end: coreStart },
        analysisRange: { start: coreStart, end: coreEnd },
      };
      if (!head) {
        if (parsed.analysis) {
          var free = text.indexOf(parsed.analysis, coreStart);
          if (free >= 0 && free + parsed.analysis.length <= coreEnd) {
            info.analysisRange = { start: free, end: free + parsed.analysis.length };
            info.analysisFound = true;
            return info;
          }
        }
        info.analysisRange = { start: coreStart, end: coreEnd };
        info.analysisFound = coreStart < coreEnd;
        return info;
      }
      var prefixEnd = coreStart + head[0].length;
      info.answerRange = { start: prefixEnd, end: prefixEnd };
      var answerEnd = prefixEnd;
      if (parsed.answer) {
        var found = text.indexOf(parsed.answer, prefixEnd);
        if (found >= 0 && found < coreEnd && found + parsed.answer.length <= coreEnd) {
          info.answerRange = { start: found, end: found + parsed.answer.length };
          info.answerFound = true;
          answerEnd = found + parsed.answer.length;
        } else {
          var firstLine = String(parsed.answer).split("\n")[0];
          var at = firstLine ? text.indexOf(firstLine, prefixEnd) : -1;
          if (at >= 0 && at < coreEnd) {
            info.answerRange = { start: at, end: Math.min(coreEnd, at + firstLine.length) };
            info.answerFound = true;
            answerEnd = info.answerRange.end;
            if (parsed.analysis) {
              var next = text.indexOf(parsed.analysis, answerEnd);
              if (next >= 0 && next <= coreEnd) {
                var before = trimRange(text, answerEnd, next);
                info.answerRange.end = before.end;
                answerEnd = before.end;
              }
            } else if (String(parsed.answer).indexOf("\n") >= 0) {
              info.answerRange.end = coreEnd;
              answerEnd = coreEnd;
            }
          } else {
            var nl = text.indexOf("\n", prefixEnd);
            var lineEnd = nl >= 0 && nl < coreEnd ? nl : coreEnd;
            var lineRange = trimRange(text, prefixEnd, lineEnd);
            info.answerRange = lineRange;
            info.answerFound = lineRange.start < lineRange.end;
            answerEnd = lineRange.end;
          }
        }
      }
      if (!parsed.analysis) {
        info.analysisRange = { start: coreEnd, end: coreEnd };
        info.analysisFound = false;
        return info;
      }
      var foundA = text.indexOf(parsed.analysis, answerEnd);
      if (foundA >= 0 && foundA + parsed.analysis.length <= coreEnd) {
        info.analysisRange = { start: foundA, end: foundA + parsed.analysis.length };
        info.analysisFound = true;
        return info;
      }
      var nlAfter = text.indexOf("\n", answerEnd);
      var restStart = nlAfter >= 0 && nlAfter < coreEnd ? nlAfter + 1 : answerEnd;
      var rest = trimRange(text, restStart, coreEnd);
      info.analysisRange = rest;
      info.analysisFound = rest.start < rest.end;
      return info;
    }

    function spliceText(text, start, end, replacement) {
      return text.slice(0, start) + replacement + text.slice(end);
    }

    function canonicalEnv(name, value) {
      return "\\begin{" + name + "}\n" + (value ? value + "\n" : "\n") + "\\end{" + name + "}";
    }

    function appendTail(text, blocks) {
      var left = String(text || "").replace(/[ \t\r\n]+$/, "");
      var out = left + (left ? "\n" : "") + blocks.join("\n") + "\n";
      return out;
    }

    function insertBeforeEnv(text, env, block) {
      var left = text.slice(0, env.start).replace(/[ \t\r\n]+$/, "");
      var right = text.slice(env.start);
      return left + (left ? "\n" : "") + block + "\n" + right.replace(/^[ \t\r\n]+/, "");
    }

    function insertAfterEnv(text, env, block) {
      var left = text.slice(0, env.end).replace(/[ \t\r\n]+$/, "");
      var right = text.slice(env.end).replace(/^[ \t\r\n]+/, "");
      return left + "\n" + block + (right ? "\n" + right : "\n");
    }

    // ---------- 四块内容 → 完整源码（只改目标区间） ----------

    function editStem(source, value) {
      var host = stemHost(source);
      if (!host) {
        var block = canonicalEnv("question", value);
        if (!source.trim()) {
          return appendTail("", [block, canonicalEnv("answer", ""), canonicalEnv("analysis", "")]);
        }
        return block + "\n" + source.replace(/^[ \t\r\n]+/, "");
      }
      var range = stemRange(source, host);
      return spliceText(source, range.start, range.end, value);
    }

    function editChoice(source, pos, value) {
      var host = stemHost(source);
      if (!host) return { ok: false, message: "源码里找不到题干环境，选项未改动" };
      var choices = envSpan(source, "choices", host.bodyStart);
      if (!choices || choices.start >= host.bodyEnd) {
        return { ok: false, message: "源码里没有 choices 环境，选项未改动" };
      }
      var ranges = itemRanges(source, choices);
      if (pos >= 0 && pos < ranges.length) {
        var range = ranges[pos];
        return { ok: true, text: spliceText(source, range.start, range.end, value) };
      }
      if (!value) return { ok: true, text: source };
      if (!source.slice(choices.bodyStart, choices.bodyEnd).trim()) {
        return {
          ok: true,
          text: spliceText(source, choices.bodyStart, choices.bodyEnd,
            "\n  \\item " + value + "\n"),
        };
      }
      var end = choices.bodyEnd;
      while (end > choices.bodyStart && /\s/.test(source.charAt(end - 1))) end -= 1;
      return { ok: true, text: spliceText(source, end, end, "\n  \\item " + value) };
    }

    function editAnswer(source, value) {
      var answerEnv = envSpan(source, "answer");
      if (answerEnv) {
        if (!value) {
          return { ok: true, text: spliceText(source, answerEnv.bodyStart, answerEnv.bodyEnd, "\n\n") };
        }
        var range = answerEnvRange(source, answerEnv);
        return { ok: true, text: spliceText(source, range.start, range.end, value) };
      }
      var solution = envSpan(source, "solution");
      if (solution) {
        var parsed = parseExamSource(source);
        var info = legacyInfo(source, solution, parsed);
        if (info.hasHead) {
          return {
            ok: true,
            text: spliceText(source, info.answerRange.start, info.answerRange.end, value),
          };
        }
        if (!value) return { ok: true, text: source };
        return {
          ok: true,
          text: spliceText(source, info.coreStart, info.coreStart, "答案：" + value + "\n"),
        };
      }
      var analysisEnv = envSpan(source, "analysis");
      if (analysisEnv) {
        if (!value) return { ok: true, text: source };
        return { ok: true, text: insertBeforeEnv(source, analysisEnv, canonicalEnv("answer", value)) };
      }
      if (!value) return { ok: true, text: source };
      return {
        ok: true,
        text: appendTail(source, [canonicalEnv("answer", value), canonicalEnv("analysis", "")]),
      };
    }

    function insertLegacyAnalysis(source, solution, info, value) {
      if (info.analysisFound) {
        return { ok: true, text: spliceText(source, info.analysisRange.start, info.analysisRange.end, value) };
      }
      if (!value) return { ok: true, text: source };
      if (!info.hasHead) {
        return { ok: true, text: spliceText(source, info.analysisRange.start, info.analysisRange.end, value) };
      }
      var nl = source.indexOf("\n", info.answerRange.end);
      if (nl >= 0 && nl < solution.bodyEnd) {
        var pos = nl + 1;
        if (!source.slice(pos, solution.bodyEnd).trim()) {
          return { ok: true, text: spliceText(source, pos, solution.bodyEnd, value + "\n") };
        }
        return { ok: true, text: spliceText(source, pos, pos, value + "\n") };
      }
      return {
        ok: true,
        text: spliceText(source, info.answerRange.end, info.answerRange.end, "\n" + value),
      };
    }

    function editAnalysis(source, value) {
      var analysisEnv = envSpan(source, "analysis");
      if (analysisEnv) {
        if (!value) {
          return { ok: true, text: spliceText(source, analysisEnv.bodyStart, analysisEnv.bodyEnd, "\n\n") };
        }
        var range = envBodyRange(source, analysisEnv);
        return { ok: true, text: spliceText(source, range.start, range.end, value) };
      }
      var solution = envSpan(source, "solution");
      if (solution) {
        var parsed = parseExamSource(source);
        var info = legacyInfo(source, solution, parsed);
        return insertLegacyAnalysis(source, solution, info, value);
      }
      var answerEnv = envSpan(source, "answer");
      if (answerEnv) {
        if (!value) return { ok: true, text: source };
        return { ok: true, text: insertAfterEnv(source, answerEnv, canonicalEnv("analysis", value)) };
      }
      if (!value) return { ok: true, text: source };
      return {
        ok: true,
        text: appendTail(source, [canonicalEnv("answer", ""), canonicalEnv("analysis", value)]),
      };
    }

    function applyEdit(source, field, pos, rawValue) {
      var text = String(source == null ? "" : source);
      var value = String(rawValue == null ? "" : rawValue).replace(/\r\n/g, "\n").trim();
      if (ENV_TAG_RE.test(rawValue == null ? "" : rawValue)) {
        return { ok: false, message: "内容里不能写 \\begin{} / \\end{} 环境标签，已保留原内容" };
      }
      var key = String(field || "");
      if (key === "choice") {
        if (ITEM_RE.test(rawValue == null ? "" : rawValue)) {
          return { ok: false, message: "选项内容里不能写 \\item，已保留原内容" };
        }
        return editChoice(text, Number(pos) || 0, value);
      }
      if (key === "answer") return editAnswer(text, value);
      if (key === "solution_title") {
        if (!deps.examSource || typeof deps.examSource.replaceSolutionTitle !== "function") {
          return { ok: true, text: text };
        }
        return { ok: true, text: deps.examSource.replaceSolutionTitle(
          text, Number(pos) || 0, value) };
      }
      if (key === "analysis" || key === "solution") {
        var posNum = Number(pos) || 0;
        if (deps.examSource && typeof deps.examSource.analysisSpans === "function"
            && typeof deps.examSource.replaceAnalysis === "function") {
          var spans = deps.examSource.analysisSpans(text);
          if (posNum > 0 || spans.length > 1 || (spans[0] && spans[0].title)) {
            return { ok: true, text: deps.examSource.replaceAnalysis(text, posNum, value) };
          }
        }
        return editAnalysis(text, value);
      }
      return { ok: true, text: editStem(text, value) };
    }

    function readBlocks(source) {
      var parsed = parseExamSource(source);
      return {
        stem: parsed.stem || "",
        choices: Array.isArray(parsed.choices) ? parsed.choices : [],
        hasChoices: Boolean(parsed.hasChoices),
        answer: parsed.answer || "",
        analysis: parsed.analysis || "",
        analysisTitle: parsed.solution_title || "",
        solutions: Array.isArray(parsed.solutions) ? parsed.solutions : [],
      };
    }

    /** 目标字段在整段源码里的正文区间：渲染栏点击定位公式时用来算局部光标。 */
    function valueRange(source, field, pos) {
      var text = String(source == null ? "" : source);
      if (field === "choice") {
        var host = stemHost(text);
        if (!host) return null;
        var choices = envSpan(text, "choices", host.bodyStart);
        if (!choices) return null;
        return itemRanges(text, choices)[Number(pos) || 0] || null;
      }
      if (field === "stem") {
        var stem = stemHost(text);
        return stem ? stemRange(text, stem) : null;
      }
      if (field === "answer") {
        var answerEnv = envSpan(text, "answer");
        if (answerEnv) return answerEnvRange(text, answerEnv);
        var solution = envSpan(text, "solution");
        if (!solution) return null;
        return legacyInfo(text, solution, parseExamSource(text)).answerRange;
      }
      if (field === "analysis" || field === "solution") {
        var analysisEnv = envSpan(text, "analysis");
        if (analysisEnv) return envBodyRange(text, analysisEnv);
        var sol = envSpan(text, "solution");
        if (!sol) return null;
        var info = legacyInfo(text, sol, parseExamSource(text));
        return info.analysisFound ? info.analysisRange : null;
      }
      return null;
    }

    // ---------- DOM ----------

    function setValue(node, value) {
      if (!node) return;
      var next = String(value == null ? "" : value);
      node.__jzoSrcCurrent = next;
      if (node.value !== next) node.value = next;
    }

    function bindField(node, item, index, field, pos) {
      node.__jzoSrcCurrent = node.value;
      if (!node.addEventListener) return;
      node.addEventListener("input", function () {
        var previous = node.__jzoSrcCurrent;
        var outcome = applyEdit(item.source, field, pos, node.value);
        if (!outcome.ok) {
          node.value = previous;
          toast(outcome.message);
          if (typeof deps.refreshHighlight === "function") deps.refreshHighlight(node);
          return;
        }
        node.__jzoSrcCurrent = node.value;
        if (outcome.text !== item.source) {
          if (typeof deps.commitField === "function") {
            deps.commitField(index, outcome.text, { field: field, pos: pos, node: node });
          } else {
            item.source = outcome.text;
            item.parsed = null;
            item.dirty = true;
          }
        }
        var tag = String((node && node.tagName) || "").toUpperCase();
        if (tag === "TEXTAREA" && typeof deps.growTextarea === "function") {
          deps.growTextarea(node);
        } else if (typeof deps.refreshHighlight === "function") {
          deps.refreshHighlight(node);
        }
        markEmpty(node);
      });
    }

    function markEmpty(area) {
      if (!area || !area.getAttribute || area.getAttribute("data-empty-h") == null) return;
      if (String(area.value || "").trim() === "") attr(area, "data-empty", "true");
      else if (area.removeAttribute) area.removeAttribute("data-empty");
      else attr(area, "data-empty", "false");
    }

    function makeArea(index, field, value, pos, item) {
      var area = createEl("textarea", "ed-src-area ed-src-field-text");
      attr(area, "data-index", index);
      attr(area, "data-field", field);
      if (pos != null) attr(area, "data-pos", pos);
      attr(area, "spellcheck", "false");
      attr(area, "autocomplete", "off");
      attr(area, "rows", "1");
      area.value = String(value == null ? "" : value);
      return area;
    }

    /** 题型控制「选项」块显隐：只有单选/多选显示，其余整块收起。 */
    function typeForItem(item) {
      if (typeof deps.typeFor === "function") return String(deps.typeFor(item) || "");
      return "";
    }

    function applyChoicesVisibility(holder, item, index) {
      if (!holder || !holder.querySelector) return false;
      var block = holder.querySelector('[data-src-block="choices"]');
      if (!block) return false;
      var type = typeForItem(item);
      var visible = Boolean(CHOICE_TYPES[type]);
      var nextHidden = !visible;
      var changed = Boolean(block.hidden) !== nextHidden;
      block.hidden = nextHidden;
      attr(block, "data-type-visible", visible ? "true" : "false");
      return changed;
    }

    function fillChoices(content, blocks, item, index) {
      while (content.firstChild) content.removeChild(content.firstChild);
      if (!blocks.hasChoices) {
        attr(content, "data-choices", "no");
        var empty = makeArea(index, "choices", "", null, item);
        empty.className += " ed-src-options-empty";
        attr(empty, "disabled", "disabled");
        attr(empty, "placeholder", "暂无选项");
        attr(empty, "aria-label", "第 " + (index + 1) + " 题选项（暂无）");
        content.appendChild(empty);
        return;
      }
      attr(content, "data-choices", "yes");
      var values = blocks.choices.length ? blocks.choices : [""];
      values.forEach(function (value, pos) {
        var row = createEl("div", "ed-src-option");
        attr(row, "data-pos", pos);
        var key = createEl("span", "ed-src-option-key");
        key.textContent = optionKeyAt(pos) + ".";
        var area = makeArea(index, "choice", value, pos, item);
        attr(area, "data-min-h", "24");
        attr(area, "placeholder", "选项内容");
        attr(area, "aria-label", "第 " + (index + 1) + " 题选项 "
          + optionKeyAt(pos));
        bindField(area, item, index, "choice", pos);
        row.appendChild(key);
        row.appendChild(area);
        content.appendChild(row);
      });
    }

    function makeBlock(labelText, blockName) {
      var block = createEl("div", "ed-src-block");
      attr(block, "data-src-block", blockName);
      var label = createEl("span", "ed-src-label");
      label.textContent = labelText;
      var content = createEl("div", "ed-src-content");
      block.appendChild(label);
      block.appendChild(content);
      return { block: block, content: content };
    }

    function render(cell, item, index) {
      var old = cell.querySelector && cell.querySelector(".ed-src-fields");
      if (old && old.parentNode) old.parentNode.removeChild(old);
      var blocks = readBlocks(item.source);
      var holder = createEl("div", "ed-src-fields");
      attr(holder, "data-index", index);

      var stem = makeBlock("题干", "stem");
      var stemArea = makeArea(index, "stem", blocks.stem, null, item);
      attr(stemArea, "data-min-h", "24");
      attr(stemArea, "data-empty-h", String(SINGLE_LINE_MIN));
      markEmpty(stemArea);
      attr(stemArea, "placeholder", "题干为空");
      attr(stemArea, "aria-label", "第 " + (index + 1) + " 题题干");
      bindField(stemArea, item, index, "stem", null);
      stem.content.appendChild(stemArea);
      holder.appendChild(stem.block);

      var choices = makeBlock("选项", "choices");
      choices.content.className += " ed-src-options";
      attr(choices.content, "data-block", "choices");
      fillChoices(choices.content, blocks, item, index);
      holder.appendChild(choices.block);

      var answer = makeBlock("答案", "answer");
      var answerArea = makeArea(index, "answer", blocks.answer, null, item);
      attr(answerArea, "data-min-h", "24");
      attr(answerArea, "data-empty-h", String(SINGLE_LINE_MIN));
      markEmpty(answerArea);
      attr(answerArea, "placeholder", "（空）");
      attr(answerArea, "aria-label", "第 " + (index + 1) + " 题答案");
      bindField(answerArea, item, index, "answer", null);
      answer.content.appendChild(answerArea);
      holder.appendChild(answer.block);

      var analysis = makeBlock("解析", "analysis");
      var analysisArea = makeArea(index, "analysis", blocks.analysis, null, item);
      attr(analysisArea, "data-min-h", "24");
      attr(analysisArea, "data-empty-h", String(SINGLE_LINE_MIN));
      markEmpty(analysisArea);
      attr(analysisArea, "placeholder", "（空）");
      attr(analysisArea, "aria-label", "第 " + (index + 1) + " 题解析");
      bindField(analysisArea, item, index, "analysis", null);
      analysis.content.appendChild(analysisArea);
      if (solutionsUI) {
        solutionsUI.attach(analysis.content, item, index, blocks, solutionsHooks());
      }
      holder.appendChild(analysis.block);

      cell.appendChild(holder);
      applyChoicesVisibility(holder, item, index);
      return holder;
    }

    function optionRows(content) {
      if (!content) return [];
      if (content.querySelectorAll) {
        return Array.prototype.slice.call(content.querySelectorAll(".ed-src-option"));
      }
      return Array.prototype.filter.call(content.children || [], function (node) {
        return node && String(node.className || "").split(/\s+/).indexOf("ed-src-option") >= 0;
      });
    }

    function sync(cell, item, index) {
      var holder = cell && cell.querySelector ? cell.querySelector(".ed-src-fields") : null;
      if (!holder) return false;
      var blocks = readBlocks(item.source);
      var stemArea = holder.querySelector('[data-field="stem"]');
      var answerArea = holder.querySelector('[data-field="answer"]');
      var analysisArea = holder.querySelector('[data-field="analysis"]');
      var content = holder.querySelector('[data-block="choices"]');
      if (!stemArea || !answerArea || !analysisArea || !content) return false;
      setValue(stemArea, blocks.stem);
      setValue(answerArea, blocks.answer);
      setValue(analysisArea, blocks.analysis);
      if (!blocks.hasChoices) {
        if (content.getAttribute("data-choices") !== "no") fillChoices(content, blocks, item, index);
      } else {
        var need = blocks.choices.length ? blocks.choices.length : 1;
        var rows = optionRows(content);
        if (content.getAttribute("data-choices") !== "yes" || rows.length !== need) {
          fillChoices(content, blocks, item, index);
        } else {
          rows.forEach(function (row, pos) {
            var node = row.querySelector ? row.querySelector('[data-field="choice"]') : null;
            setValue(node, blocks.choices[pos] || "");
          });
        }
      }
      [stemArea, answerArea, analysisArea].forEach(markEmpty);
      if (solutionsUI && analysisArea.parentNode) {
        solutionsUI.sync(analysisArea.parentNode, item, index, blocks, solutionsHooks());
      }
      applyChoicesVisibility(holder, item, index);
      if (typeof deps.growTextarea === "function") {
        var areas = holder.querySelectorAll ? holder.querySelectorAll(".ed-src-area") : [];
        Array.prototype.forEach.call(areas, function (node) { deps.growTextarea(node); });
      }
      return true;
    }

    function applyType(cell, item, index) {
      var holder = cell && cell.querySelector ? cell.querySelector(".ed-src-fields") : null;
      if (!holder) return false;
      return applyChoicesVisibility(holder, item, index);
    }

    function findNode(holder, field, pos) {
      if (field === "choice") {
        return holder.querySelector('[data-field="choice"][data-pos="' + (Number(pos) || 0) + '"]');
      }
      if (field === "answer") return holder.querySelector('[data-field="answer"]');
      if (field === "analysis" || field === "solution") return holder.querySelector('[data-field="analysis"]');
      return holder.querySelector('[data-field="stem"]');
    }

    function writeBack(cell, item, index, field) {
      if (!sync(cell, item, index)) return null;
      var holder = cell.querySelector(".ed-src-fields");
      var key = field === "solution" || field === "analysis" ? "analysis"
        : (field === "answer" ? "answer" : (field === "choice" ? "choice" : "stem"));
      var node = findNode(holder, key, 0);
      if (!node) return null;
      var range = valueRange(item.source, key, 0);
      var end = range ? clamp(range.end - range.start, 0, node.value.length) : node.value.length;
      if (doc.activeElement === node) {
        try { node.setSelectionRange(end, end); } catch (error) { /* 选区尽力而为 */ }
      }
      return { node: node, start: end, end: end };
    }

    function focus(cell, item, index, info) {
      if (!cell || !cell.querySelector) return null;
      if (!cell.querySelector(".ed-src-fields")) return null;
      sync(cell, item, index);
      var holder = cell.querySelector(".ed-src-fields");
      var rawField = String((info && info.field) || "stem");
      var key = rawField === "choice" ? "choice"
        : (rawField === "answer" ? "answer"
          : (rawField === "analysis" || rawField === "solution" ? "analysis" : "stem"));
      var pos = key === "choice" ? (Number(info && info.pos) || 0) : 0;
      var node = findNode(holder, key, pos);
      if (!node || node.disabled) return null;
      var len = String(node.value || "").length;
      var range = valueRange(item.source, key, pos);
      var start = 0;
      var end = 0;
      var hasStart = info && info.start != null && isFinite(Number(info.start));
      if (hasStart) {
        var absStart = Number(info.start);
        var absEnd = info.end != null && isFinite(Number(info.end)) ? Number(info.end) : absStart;
        if (range) {
          start = absStart - range.start;
          end = absEnd - range.start;
        } else {
          start = absStart;
          end = absEnd;
        }
      } else if (info && info.token) {
        start = String(node.value).indexOf(String(info.token));
        if (start >= 0) end = start + String(info.token).length;
        else start = 0;
      }
      if (start < 0 || start > len) {
        if (info && info.token) {
          var local = String(node.value).indexOf(String(info.token));
          if (local >= 0) {
            start = local;
            end = local + String(info.token).length;
          } else {
            start = 0;
            end = 0;
          }
        } else {
          start = clamp(start, 0, len);
          end = start;
        }
      }
      start = clamp(start, 0, len);
      end = clamp(end, start, len);
      try {
        if (node.focus) node.focus();
        if (node.setSelectionRange) node.setSelectionRange(start, end);
      } catch (error) { /* 旧环境不支持选区时不阻塞聚焦 */ }
      return { node: node, start: start, end: end };
    }

    return {
      applyEdit: applyEdit,
      applyType: applyType,
      bindField: bindField,
      focus: focus,
      readBlocks: readBlocks,
      render: render,
      sync: sync,
      valueRange: valueRange,
      writeBack: writeBack,
    };
  }

  global.JzoEditorSrcFields = { create: create };
})(window);
