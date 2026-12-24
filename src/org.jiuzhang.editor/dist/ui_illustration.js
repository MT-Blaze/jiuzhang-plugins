/**
 * ui_illustration.js —— 源码卡片【添加配图】与正文配图【重新切图】的落点：
 *
 *   · 添加配图：源码栏四块（题干/选项/答案/解析）最近点过光标就按该源码绝对偏移
 *     插入/替换；渲染栏操作或没点过光标则默认追加到题干末尾独立行。点卡片或顶部
 *     工具条后由原卷浮窗进入框选模式，确认裁图后上传资产并插入源码。
 *   · 重新切图：沿用同一原卷浮窗框选模式，确认后把旧图片引用原地替换成新图，
 *     保持位置/同题，不新增图片也不新增题目。
 *
 * 画板、坐标换算、页图浏览都在 ui_origin_viewer.js；本模块只认渲染栏光标、源码偏移
 * 与引用替换。
 */
(function (global) {
  "use strict";

  var MIN_SIDE = 6;
  var FIELD_KINDS = { stem: "stem", choice: "choice", answer: "answer", analysis: "analysis" };

  function create(deps) {
    var coreState = deps.coreState;
    var state = coreState && coreState.state ? coreState.state : {};
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var hostCall = deps.hostCall;
    var dock = deps.dock || function () {};
    var dockWarn = deps.dockWarn || dock;
    var errorDetail = deps.errorDetail || function (error) { return String((error && error.message) || error || ""); };
    var fieldRanges = deps.fieldRanges;
    var growTextarea = deps.growTextarea || function () {};
    var markDirty = deps.markDirty || function () {};
    var refreshRow = deps.refreshRow || function () {};
    var refreshSourceCell = deps.refreshSourceCell || function () {};
    var publishSelectionSoon = deps.publishSelectionSoon || function () {};
    var queueWorklistSave = deps.queueWorklistSave || function () {};
    var renderBodyEl = deps.renderBodyEl;
    var sourceBodyEl = deps.sourceBodyEl;
    var originViewer = deps.originViewer || function () { return null; };
    var renderCaret = null;
    var sourceCaret = null;
    var caretOrigin = "";
    var caretContext = "";
    var caretActive = null;
    var caretBatchId = null;

    function clampValue(value, min, max) {
      if (max < min) return min;
      return Math.min(max, Math.max(min, value));
    }

    function num(value, fallback) {
      var parsed = Number(value);
      return isFinite(parsed) ? parsed : fallback;
    }

    function originApi() {
      var value = originViewer;
      if (typeof value === "function") {
        try { return value(); } catch (error) { return null; }
      }
      return value || null;
    }

    function hasClass(node, name) {
      return Boolean(node && node.nodeType === 1
        && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
    }

    function attr(node, name) {
      return node && node.getAttribute ? node.getAttribute(name) : null;
    }

    // ---------- 源码块区间（与 ui_src_fields 的 valueRange 同口径） ----------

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

    function envBodyRange(text, env) {
      var start = env.bodyStart;
      var end = env.bodyEnd;
      if (text.slice(start, start + 2) === "\r\n") start += 2;
      else if (text.charAt(start) === "\n") start += 1;
      if (end - start >= 2 && text.slice(end - 2, end) === "\r\n") end -= 2;
      else if (end > start && text.charAt(end - 1) === "\n") end -= 1;
      return trimRange(text, start, end);
    }

    function stemRange(text, host) {
      var start = host.bodyStart;
      var end = host.bodyEnd;
      var choices = envSpan(text, "choices", host.bodyStart);
      if (choices && choices.start < host.bodyEnd) end = choices.start;
      if (text.slice(start, start + 2) === "\r\n") start += 2;
      else if (text.charAt(start) === "\n") start += 1;
      return trimRange(text, start, end);
    }

    function answerEnvRange(text, env) {
      var range = envBodyRange(text, env);
      var body = text.slice(range.start, range.end);
      var head = /^答案[ \t]*[:：][ \t]*/.exec(body);
      if (head) range = { start: range.start + head[0].length, end: range.end };
      return range;
    }

    /** choices 里每个 \item 正文的绝对区间（与 splitChoices 同口径，含开头游离文本）。 */
    function sourceItemRanges(text, env) {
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

    /** 旧 solution 环境：答案行与解析在源码里的精确区间（不依赖 parseExamSource）。 */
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
      var answerRange = trimRange(text, prefixEnd, lineEnd);
      info.answerRange = answerRange;
      if (lineEnd < coreEnd) {
        info.analysisRange = trimRange(text, lineEnd + 1, coreEnd);
      } else {
        info.analysisRange = { start: coreEnd, end: coreEnd };
      }
      return info;
    }

    /** 某个源码字段正文在整段 item.source 里的绝对区间。 */
    function fieldValueRange(source, field, pos) {
      var text = String(source == null ? "" : source);
      if (field === "choice") {
        var host = stemHost(text);
        if (!host) return null;
        var choices = envSpan(text, "choices", host.bodyStart);
        if (!choices) return null;
        return sourceItemRanges(text, choices)[Number(pos) || 0] || null;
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
        return legacySolutionRanges(text, solution).answerRange;
      }
      if (field === "analysis" || field === "solution") {
        var analysisEnv = envSpan(text, "analysis");
        if (analysisEnv) return envBodyRange(text, analysisEnv);
        var sol = envSpan(text, "solution");
        if (!sol) return null;
        return legacySolutionRanges(text, sol).analysisRange;
      }
      return null;
    }

    // ---------- 渲染栏光标 → 源码偏移 ----------

    function serializeFull(node) {
      if (!node) return "";
      if (node.nodeType === 3) {
        return String(node.nodeValue == null ? "" : node.nodeValue).replace(/\u00a0/g, " ");
      }
      if (node.nodeType !== 1) return "";
      var tag = String(node.tagName || "").toUpperCase();
      if (tag === "BR") return "\n";
      if (hasClass(node, "ed-q-label") || hasClass(node, "ed-q-tag") || hasClass(node, "ed-q-seq")) return "";
      if (hasClass(node, "ed-math") || hasClass(node, "ed-math-block")) {
        return attr(node, "data-ed-raw") || "";
      }
      if (hasClass(node, "ed-fillin") || hasClass(node, "ed-math-editor")) {
        return attr(node, "data-ed-raw") || attr(node, "data-ed-token") || "";
      }
      if (tag === "IMG") {
        var rawAttr = attr(node, "data-ed-raw");
        if (rawAttr != null) return rawAttr;
        var uri = attr(node, "data-img-uri") || "";
        return uri ? "![](" + uri + ")" : "";
      }
      if (hasClass(node, "ed-opt-img")) {
        var rawOpt = attr(node, "data-ed-raw");
        if (rawOpt != null) return rawOpt;
        return String(node.textContent || "");
      }
      if (tag === "TABLE") {
        var rawTable = attr(node, "data-ed-raw");
        if (rawTable != null) return rawTable;
        return serializeChildren(node);
      }
      if (tag === "STRONG") {
        var inner = serializeChildren(node);
        return inner ? "**" + inner + "**" : "";
      }
      var out = serializeChildren(node);
      if (tag === "P" || tag === "DIV" || hasClass(node, "ed-line")) {
        if (out && out.charAt(out.length - 1) !== "\n") out += "\n";
        else if (out === "\n") out = "";
      }
      return out;
    }

    function serializeChildren(node) {
      var out = "";
      var children = node && node.childNodes ? node.childNodes : [];
      for (var i = 0; i < children.length; i += 1) out += serializeFull(children[i]);
      return out;
    }

    /** 字段 DOM 中、位于 (container, offset) 之前的源码文本。 */
    function containsNode(node, target) {
      var cur = target;
      while (cur) {
        if (cur === node) return true;
        cur = cur.parentNode;
      }
      return false;
    }

    function serializeUntil(root, container, offset) {
      var out = "";
      var done = false;
      function walk(node) {
        if (done || !node) return;
        if (node === container) {
          if (node.nodeType === 3) {
            out += String(node.nodeValue == null ? "" : node.nodeValue)
              .slice(0, Math.max(0, Number(offset) || 0)).replace(/\u00a0/g, " ");
            done = true;
            return;
          }
          if (node.nodeType === 1) {
            var kids = node.childNodes || [];
            for (var i = 0; i < kids.length && i < (Number(offset) || 0); i += 1) {
              out += serializeFull(kids[i]);
            }
            done = true;
            return;
          }
        }
        if (node.nodeType !== 1) {
          out += serializeFull(node);
          return;
        }
        if (!containsNode(node, container)) {
          out += serializeFull(node);
          return;
        }
        var tag = String(node.tagName || "").toUpperCase();
        if (tag === "BR" || tag === "IMG" || tag === "TABLE"
            || hasClass(node, "ed-math") || hasClass(node, "ed-math-block")
            || hasClass(node, "ed-fillin") || hasClass(node, "ed-math-editor")
            || hasClass(node, "ed-opt-img") || hasClass(node, "ed-inline-img")) {
          out += serializeFull(node);
          done = true;
          return;
        }
        var children = node.childNodes || [];
        for (var j = 0; j < children.length && !done; j += 1) walk(children[j]);
      }
      walk(root);
      return out;
    }

    function closestField(node) {
      var cur = node && node.nodeType === 3 ? node.parentNode : node;
      while (cur && cur !== renderBodyEl) {
        if (cur.nodeType === 1 && attr(cur, "data-ed-field") != null) return cur;
        cur = cur.parentNode;
      }
      return null;
    }

    function closestBlock(node) {
      var cur = node;
      while (cur && cur !== renderBodyEl) {
        if (cur.nodeType === 1 && hasClass(cur, "ed-q-block")) return cur;
        cur = cur.parentNode;
      }
      return null;
    }

    function choiceItemRanges(source) {
      var text = String(source == null ? "" : source);
      var begin = text.indexOf("\\begin{choices}");
      if (begin < 0) return [];
      var bodyAt = begin + "\\begin{choices}".length;
      var stop = text.indexOf("\\end{choices}", bodyAt);
      if (stop < 0) return [];
      var body = text.slice(bodyAt, stop);
      var markers = [];
      var re = /\\item\b/g;
      var match;
      while ((match = re.exec(body)) !== null) {
        markers.push({ start: match.index, contentStart: match.index + match[0].length });
      }
      var lead = markers.length ? body.slice(0, markers[0].start) : body;
      if (lead.trim()) return [];
      return markers.map(function (marker, index) {
        return {
          start: bodyAt + marker.contentStart,
          end: bodyAt + (index + 1 < markers.length ? markers[index + 1].start : body.length)
        };
      });
    }

    function sourceRangeForField(item, field, pos) {
      if (!item) return null;
      var exact = fieldValueRange(item.source, field, pos);
      if (exact) return exact;
      var ranges = fieldRanges ? fieldRanges(item.source) : null;
      if (field === "stem") return ranges && ranges.stem ? ranges.stem : null;
      if (field === "analysis") return ranges && ranges.solution ? ranges.solution : null;
      if (field === "answer") return ranges && ranges.answer ? ranges.answer : null;
      if (field === "choice") {
        var list = choiceItemRanges(item.source);
        return list[Number(pos)] || null;
      }
      return null;
    }

    function contentBounds(source, range) {
      var text = String(source == null ? "" : source);
      var slice = text.slice(range.start, range.end);
      var lead = slice.length - slice.replace(/^\s+/, "").length;
      var trail = slice.replace(/\s+$/, "").length;
      return {
        start: range.start + lead,
        end: range.start + Math.max(lead, trail)
      };
    }

    function selectionOf() {
      if (!doc) return null;
      try {
        if (typeof doc.getSelection === "function") return doc.getSelection();
        if (win && typeof win.getSelection === "function") return win.getSelection();
      } catch (error) { /* 测试替身可能没有 selection */ }
      return null;
    }

    function rangeWithin(root, range) {
      if (!root || !range) return false;
      var start = range.startContainer;
      var end = range.endContainer || start;
      return Boolean(start && root.contains && root.contains(start)
        && root.contains(end));
    }

    function caretFieldOf(target) {
      var fieldRoot = null;
      var range = null;
      var selection = selectionOf();
      if (selection && selection.rangeCount) {
        var candidate = selection.getRangeAt(0);
        var candidateField = closestField(candidate.startContainer);
        if (candidateField && rangeWithin(candidateField, candidate)) {
          fieldRoot = candidateField;
          range = candidate;
        }
      }
      if (!fieldRoot) {
        fieldRoot = closestField(target);
        if (!fieldRoot) return null;
      }
      return { root: fieldRoot, range: range };
    }

    function computeCaret(info) {
      var fieldRoot = info.root;
      var range = info.range;
      var field = String(attr(fieldRoot, "data-ed-field") || "");
      if (!FIELD_KINDS[field]) return null;
      var block = closestBlock(fieldRoot);
      if (!block) return null;
      var index = num(attr(block, "data-index"), -1);
      var item = state.items && state.items[index];
      if (!item) return null;
      var pos = field === "choice" ? num(attr(fieldRoot, "data-ed-pos"), -1) : null;
      if (field === "choice" && pos < 0) return null;
      var source = String(item.source == null ? "" : item.source);
      var rangeInfo = sourceRangeForField(item, field, pos);
      if (!rangeInfo) return null;
      var bounds = contentBounds(source, rangeInfo);
      var startPrefix = range
        ? serializeUntil(fieldRoot, range.startContainer, range.startOffset)
        : serializeChildren(fieldRoot);
      var endPrefix = range
        ? serializeUntil(fieldRoot, range.endContainer || range.startContainer, range.endOffset == null ? range.startOffset : range.endOffset)
        : startPrefix;
      var start = bounds.start + String(startPrefix || "").length;
      var end = bounds.start + String(endPrefix || "").length;
      start = clampValue(start, bounds.start, bounds.end);
      end = clampValue(end, start, bounds.end);
      return { index: index, field: field, pos: pos, start: start, end: end };
    }

    function rememberRenderCaret(event) {
      if (!renderBodyEl) return renderCaret;
      var target = event && event.target ? event.target : (doc && doc.activeElement);
      var info = caretFieldOf(target);
      if (!info) return renderCaret;
      var computed = computeCaret(info);
      if (computed) renderCaret = computed;
      return renderCaret;
    }

    function usableRenderCaret(index) {
      var info = renderCaret;
      if (!info || !state.items || !state.items[info.index]) return null;
      if (index != null && Number(index) !== Number(info.index)) return null;
      var item = state.items[info.index];
      var source = String(item.source == null ? "" : item.source);
      var start = clampValue(num(info.start, 0), 0, source.length);
      var end = clampValue(num(info.end, start), start, source.length);
      return Object.assign({}, info, { start: start, end: end });
    }

    // ---------- 源码栏光标（四个代码块）与插入点解析 ----------

    function contextKeyOf() {
      var batch = state && state.batchId != null ? String(state.batchId) : "";
      var active = state && state.active != null ? String(state.active) : "";
      return batch + "|" + active;
    }

    function clearCaretsNow() {
      renderCaret = null;
      sourceCaret = null;
      caretOrigin = "";
      caretActive = null;
      caretBatchId = null;
    }

    function syncCaretContext() {
      var key = contextKeyOf();
      var batchNow = state && state.batchId != null ? String(state.batchId) : "";
      var activeNow = state && state.active != null ? Number(state.active) : null;
      if (caretContext && key !== caretContext) {
        var caretIndex = sourceCaret && sourceCaret.index != null ? Number(sourceCaret.index)
          : (renderCaret && renderCaret.index != null ? Number(renderCaret.index) : null);
        var batchChanged = caretBatchId != null && String(caretBatchId) !== batchNow;
        var activeChanged = caretActive != null && activeNow != null
          && Number(caretActive) !== activeNow;
        // 切批次一律清；切题时只有当新当前题不是光标所属题才清（点非当前题源码再激活不误清）。
        if (batchChanged || (activeChanged && (caretIndex == null || caretIndex !== activeNow))) {
          clearCaretsNow();
        }
      }
      caretContext = key;
    }

    function sourceIndexOf(area) {
      if (!area) return -1;
      var direct = attr(area, "data-index");
      if (direct != null && direct !== "") return num(direct, -1);
      var node = area.parentNode;
      while (node && node !== sourceBodyEl) {
        var value = attr(node, "data-index");
        if (value != null && value !== "") return num(value, -1);
        node = node.parentNode;
      }
      return -1;
    }

    function closestSourceArea(target) {
      var node = target;
      while (node && node !== sourceBodyEl) {
        if (node.nodeType === 1 && String(node.tagName || "").toUpperCase() === "TEXTAREA"
            && attr(node, "data-field") != null) return node;
        node = node.parentNode;
      }
      return null;
    }

    /** 源码栏最近点过的光标：textarea 的 selectionStart/End → item.source 绝对偏移。 */
    function rememberSourceCaret(event) {
      syncCaretContext();
      var area = closestSourceArea(event && event.target ? event.target : null);
      if (!area) return sourceCaret;
      var rawField = String(attr(area, "data-field") || "");
      if (!rawField) return sourceCaret;
      var index = sourceIndexOf(area);
      var item = state && state.items ? state.items[index] : null;
      if (!item) return sourceCaret;
      var source = String(item.source == null ? "" : item.source);
      var fieldKey = rawField === "source" ? "stem" : rawField;
      if (!FIELD_KINDS[fieldKey]) return sourceCaret;
      var pos = rawField === "choice" ? num(attr(area, "data-pos"), 0) : null;
      var rangeInfo = rawField === "source"
        ? { start: 0, end: source.length }
        : fieldValueRange(source, fieldKey, pos);
      if (!rangeInfo) return sourceCaret;
      var localMax = Math.max(0, rangeInfo.end - rangeInfo.start);
      var localStart = clampValue(num(area.selectionStart, 0), 0, localMax);
      var localEnd = clampValue(num(area.selectionEnd, localStart), localStart, localMax);
      sourceCaret = {
        index: index,
        field: fieldKey,
        pos: pos,
        start: rangeInfo.start + localStart,
        end: rangeInfo.start + localEnd,
        kind: rawField === "source" ? "source_raw" : "source",
        batchId: state.batchId == null ? "" : state.batchId,
        active: state.active == null ? null : state.active,
        snapshot: source
      };
      caretOrigin = "source";
      caretContext = contextKeyOf();
      caretActive = sourceCaret.active;
      caretBatchId = sourceCaret.batchId;
      return sourceCaret;
    }

    function defaultStemCaret(index, item) {
      var source = String(item && item.source != null ? item.source : "");
      var range = fieldValueRange(source, "stem", null);
      var at = range ? range.end : source.length;
      return {
        index: Number(index),
        field: "stem",
        pos: null,
        start: at,
        end: at,
        kind: "stem_end",
        batchId: state && state.batchId != null ? state.batchId : "",
        active: state && state.active != null ? state.active : null,
        snapshot: source
      };
    }

    function usableSourceCaret(index) {
      syncCaretContext();
      var info = sourceCaret;
      if (!info || !state.items || !state.items[info.index]) return null;
      if (index != null && Number(index) !== Number(info.index)) return null;
      if (info.batchId != null && String(info.batchId) !== (state.batchId == null ? "" : String(state.batchId))) return null;
      var activeNow = state.active != null ? Number(state.active) : null;
      if (info.active != null && activeNow != null && Number(info.active) !== activeNow
          && activeNow !== Number(info.index)) return null;
      var item = state.items[info.index];
      var source = String(item.source == null ? "" : item.source);
      if (info.snapshot != null && String(info.snapshot) !== source) return null;
      var start = clampValue(num(info.start, 0), 0, source.length);
      var end = clampValue(num(info.end, start), start, source.length);
      return Object.assign({}, info, { start: start, end: end });
    }

    /** 解析这道题的插入点：源码光标优先；渲染栏操作/没点过光标一律题干末尾。 */
    function resolveCaretFor(index) {
      syncCaretContext();
      var at = Number(index);
      var item = state && state.items && isFinite(at) ? state.items[at] : null;
      if (!item) return null;
      if (caretOrigin === "source") {
        var fromSource = usableSourceCaret(at);
        if (fromSource) return fromSource;
      }
      return defaultStemCaret(at, item);
    }

    // ---------- 源码插入 / 图片引用替换 ----------

    function imageSnippet(uri) {
      return "\n![](" + uri + ")\n";
    }

    function spliceValue(value, start, end, snippet) {
      var text = String(value == null ? "" : value);
      var from = clampValue(Number(start) || 0, 0, text.length);
      var to = clampValue(Number(end) || from, from, text.length);
      return {
        text: text.slice(0, from) + snippet + text.slice(to),
        at: from + snippet.length
      };
    }

    function sourceNode(index) {
      if (!sourceBodyEl || !sourceBodyEl.querySelector) return null;
      return sourceBodyEl.querySelector('.ed-src-area[data-index="' + index + '"]');
    }

    function insertAtCaret(info, uri) {
      var item = state.items && state.items[info.index];
      if (!item) {
        dockWarn("配图已存好，但第 " + (info.index + 1) + " 题已经不在画布上，没法插入。");
        return false;
      }
      var source = String(item.source == null ? "" : item.source);
      var next = spliceValue(source, info.start, info.end, imageSnippet(uri));
      item.source = next.text;
      item.parsed = null;
      item.dirty = true;
      var holder = sourceBodyEl && sourceBodyEl.children ? sourceBodyEl.children[info.index] : null;
      var usesFields = Boolean(holder && holder.querySelector && holder.querySelector(".ed-src-fields"));
      var area = usesFields ? null : sourceNode(info.index);
      if (area) {
        area.value = next.text;
        growTextarea(area);
        if (area.focus) {
          try {
            area.focus();
            if (area.setSelectionRange) area.setSelectionRange(next.at, next.at);
          } catch (error) { /* 光标尽力而为 */ }
        }
      }
      markDirty();
      refreshSourceCell(info.index);
      refreshRow(info.index);
      if (usesFields && typeof deps.focusSourceAt === "function") {
        deps.focusSourceAt(info.index, {
          field: info.field, pos: info.pos, start: next.at, end: next.at,
        });
      }
      publishSelectionSoon();
      queueWorklistSave();
      dock("配图已插入第 " + (info.index + 1) + " 题，还没保存。");
      return true;
    }

    function escapeRe(text) {
      return String(text).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    /** 把正文/源码里指向旧图的引用换成新图：Markdown 保留 alt，裸地址也一并换。 */
    function replaceRefText(text, oldUri, newUri) {
      var value = String(text == null ? "" : text);
      var oldTarget = String(oldUri || "").trim();
      if (!oldTarget || oldTarget === newUri) return value;
      var escaped = escapeRe(oldTarget);
      value = value.replace(new RegExp("!\\[([^\\]]*)\\]\\(\\s*" + escaped + "\\s*\\)", "g"),
        function (whole, alt) { return "![" + alt + "](" + newUri + ")"; });
      return value.replace(new RegExp(escaped, "g"), newUri);
    }

    /**
     * 行内配图「重新切图」：新图已上传，把本题里这张旧图的引用原地换掉——
     * 源码、题干/选项/解析字段、images 清单里的同一张图一起改，id 保持不变，
     * 不改变它在题干/解析/选项里的渲染身份。
     */
    function replaceAsset(info, newUri) {
      var item = state.items && state.items[info.index];
      if (!item) {
        dockWarn("新图已存好，但第 " + (info.index + 1) + " 题已经不在画布上，没法替换。");
        return false;
      }
      var oldUri = String(info.uri || "").trim();
      var oldId = String(info.imageId || "").trim();
      var question = item.question || (item.question = {});
      var images = Array.isArray(question.images) ? question.images : [];
      var matched = false;
      images.forEach(function (image) {
        if (!image || typeof image !== "object") return;
        var sameId = oldId && String(image.id || "") === oldId;
        var sameUri = oldUri && String(image.uri || "") === oldUri;
        if (!sameId && !sameUri) return;
        image.uri = newUri;
        matched = true;
      });
      if (typeof question.stem === "string") {
        question.stem = replaceRefText(question.stem, oldUri, newUri);
      }
      if (typeof question.solution === "string") {
        question.solution = replaceRefText(question.solution, oldUri, newUri);
      }
      (Array.isArray(question.options) ? question.options : []).forEach(function (option) {
        if (option && typeof option.content === "string") {
          option.content = replaceRefText(option.content, oldUri, newUri);
        }
      });
      if (typeof question.answer === "string") {
        question.answer = replaceRefText(question.answer, oldUri, newUri);
      } else if (question.answer && typeof question.answer === "object") {
        ["content", "final"].forEach(function (key) {
          if (typeof question.answer[key] === "string") {
            question.answer[key] = replaceRefText(question.answer[key], oldUri, newUri);
          }
        });
      }
      var nextSource = replaceRefText(item.source, oldUri, newUri);
      if (nextSource !== item.source) item.source = nextSource;
      item.parsed = null;
      item.dirty = true;
      markDirty();
      refreshSourceCell(info.index);
      refreshRow(info.index);
      publishSelectionSoon();
      queueWorklistSave();
      dock("第 " + (info.index + 1) + " 题配图已重新切图并替换"
        + (matched ? "" : "（源码引用已更新）") + "。");
      return true;
    }

    function uploadAsset(crop) {
      if (!crop || !crop.dataUrl) {
        return Promise.reject(new Error("框选图没有裁出像素"));
      }
      return Promise.resolve(hostCall("asset.upload", { data_url: crop.dataUrl })).then(function (result) {
        var uri = String((result && result.uri) || "");
        if (!uri) throw new Error("底座没有返回配图地址");
        return uri;
      });
    }

    // ---------- 原卷浮窗入口 ----------

    function enterBox(action, meta) {
      var viewer = originApi();
      if (!viewer || typeof viewer.enterBoxMode !== "function") {
        dockWarn("原卷浮窗没有接上，无法框选配图。");
        return false;
      }
      return viewer.enterBoxMode(action, meta);
    }

    function openBoard() {
      var at = state.items && state.items[state.active] ? state.active : 0;
      return openBoardFor(at, null);
    }

    /**
     * 每题卡片/顶部工具条的【添加配图】：
     * 源码栏最近点过光标 → 按源码绝对偏移插入；渲染栏操作或没点过光标 → 题干末尾独行。
     * 不再要求先在渲染栏点光标。
     */
    function openBoardFor(index, anchor) {
      var at = Number(index);
      if (isNaN(at) || at < 0 || !state.items || !state.items[at]) return false;
      if (state.ai && state.ai.busy) {
        dockWarn("AI 正在处理，稍后再添加配图。");
        return false;
      }
      var info = resolveCaretFor(at);
      if (!info) return false;
      return enterBox("illustration", { index: at, caret: info, anchor: anchor || null });
    }

    /** 行内配图工具条的【重新切图】：打开原卷浮窗框选，确认后原地替换这张配图。 */
    function openReplaceBoard(item, index, target, anchor) {
      var at = Number(index);
      if (isNaN(at) || at < 0 || !state.items || !state.items[at]) return false;
      if (state.ai && state.ai.busy) {
        dockWarn("AI 正在处理，稍后再重新切图。");
        return false;
      }
      var replace = {
        index: at,
        field: String((target && target.field) || "stem"),
        optionKey: String((target && target.optionKey) || ""),
        uri: String((target && target.uri) || ""),
        imageId: String((target && target.imageId) || "")
      };
      return enterBox("recrop", { index: at, replace: replace, anchor: anchor || null });
    }

    /** 原卷浮窗确认框选：上传资产并插入到源码光标处；没有光标默认题干末尾。 */
    function insertFromCrop(crop, meta) {
      syncCaretContext();
      var info = meta && meta.caret ? meta.caret : null;
      var rawIndex = info && info.index != null ? Number(info.index)
        : (meta && meta.index != null ? Number(meta.index)
          : (state && state.active != null ? Number(state.active) : NaN));
      if (!isFinite(rawIndex) || !state.items || !state.items[rawIndex]) {
        dockWarn("配图插入位置已失效，请重新点选要插入的题目。");
        return Promise.resolve(false);
      }
      var item = state.items[rawIndex];
      var source = String(item.source == null ? "" : item.source);
      var target = null;
      if (info && info.index != null && Number(info.index) === rawIndex) {
        if (info.batchId != null
            && String(info.batchId) !== (state.batchId == null ? "" : String(state.batchId))) {
          dockWarn("批次已切换，原配图光标已失效，请重新点击【添加配图】。");
          return Promise.resolve(false);
        }
        var stale = false;
        if (info.kind === "source") {
          var activeNow = state.active != null ? Number(state.active) : null;
          if (info.active != null && activeNow != null && Number(info.active) !== activeNow
              && activeNow !== Number(info.index)) stale = true;
          if (info.snapshot != null && String(info.snapshot) !== source) stale = true;
        } else if (info.kind === "stem_end") {
          if (info.snapshot != null && String(info.snapshot) !== source) {
            target = defaultStemCaret(rawIndex, item);
          }
        }
        if (!target && !stale) {
          target = Object.assign({}, info, {
            index: rawIndex,
            start: clampValue(num(info.start, 0), 0, source.length),
            end: clampValue(num(info.end, info.start), 0, source.length)
          });
        }
      }
      if (!target) target = resolveCaretFor(rawIndex);
      if (!target) {
        dockWarn("配图插入位置已失效，请重新点选要插入的题目。");
        return Promise.resolve(false);
      }
      return uploadAsset(crop).then(function (uri) {
        return insertAtCaret(target, uri);
      }).catch(function (error) {
        dockWarn("配图没插入：" + ((error && error.message) || "未知原因"), errorDetail(error));
        return false;
      });
    }

    /** 原卷浮窗确认框选：上传新图并原地替换旧配图引用。 */
    function replaceFromCrop(crop, meta) {
      var replace = meta && meta.replace ? meta.replace : null;
      if (!replace || !state.items || !state.items[replace.index]) {
        dockWarn("重新切图的目标题已经不在画布上。");
        return Promise.resolve(false);
      }
      return uploadAsset(crop).then(function (uri) {
        return replaceAsset(replace, uri);
      }).catch(function (error) {
        dockWarn("重新切图失败：" + ((error && error.message) || "未知原因"), errorDetail(error));
        return false;
      });
    }

    function closeBoard() {
      var viewer = originApi();
      if (viewer && typeof viewer.boxMode === "function"
          && (viewer.boxMode() === "illustration" || viewer.boxMode() === "recrop")) {
        viewer.cancelBoxMode("已取消配图框选。");
      }
    }

    // ---------- 事件 ----------

    if (renderBodyEl && renderBodyEl.addEventListener) {
      ["click", "mouseup", "keyup", "focusin", "input"].forEach(function (type) {
        renderBodyEl.addEventListener(type, function (event) {
          syncCaretContext();
          rememberRenderCaret(event);
          caretOrigin = "render";
          caretContext = contextKeyOf();
          caretActive = state && state.active != null ? state.active : null;
          caretBatchId = state && state.batchId != null ? state.batchId : "";
        });
      });
    }
    if (sourceBodyEl && sourceBodyEl.addEventListener) {
      ["click", "keyup", "mouseup", "focusin", "select", "input"].forEach(function (type) {
        sourceBodyEl.addEventListener(type, function (event) {
          rememberSourceCaret(event);
        });
      });
      sourceBodyEl.addEventListener("click", function (event) {
        var button = event.target && event.target.closest
          ? event.target.closest('[data-card-action="illustration"]') : null;
        if (!button || !sourceBodyEl.contains(button)) return;
        event.preventDefault();
        var card = button.closest(".ed-src-cell");
        var index = card ? Number(card.getAttribute("data-index"))
          : Number(button.getAttribute("data-index"));
        openBoardFor(index, card || button);
      });
    }

    return {
      openBoard: openBoard,
      openBoardFor: openBoardFor,
      openReplaceBoard: openReplaceBoard,
      closeBoard: closeBoard,
      isOpen: function () {
        var viewer = originApi();
        return Boolean(viewer && typeof viewer.boxMode === "function"
          && (viewer.boxMode() === "illustration" || viewer.boxMode() === "recrop"));
      },
      insertFromCrop: insertFromCrop,
      replaceFromCrop: replaceFromCrop,
      replaceAsset: replaceAsset,
      insertAtCaret: insertAtCaret,
      rememberRenderCaret: rememberRenderCaret,
      rememberSourceCaret: rememberSourceCaret,
      renderCaret: function () { return renderCaret ? Object.assign({}, renderCaret) : null; },
      sourceCaret: function () { return sourceCaret ? Object.assign({}, sourceCaret) : null; },
      caretOrigin: function () { return caretOrigin; },
      resolveCaretFor: resolveCaretFor,
      defaultStemCaret: defaultStemCaret,
      fieldValueRange: fieldValueRange,
      clearRenderCaret: function () {
        renderCaret = null;
        if (caretOrigin === "render") caretOrigin = "";
      },
      clearCaret: function () {
        clearCaretsNow();
        caretContext = "";
      },
      clearSourceCaret: function () {
        sourceCaret = null;
        if (caretOrigin === "source") caretOrigin = "";
      },
      sourceContext: function () { return "body"; },
      insertionTarget: function (info, item) {
        if (!info) return "stem";
        if (info.field === "choice") return "choice";
        if (info.field === "answer") return "answer";
        if (info.field === "analysis") return "solution";
        return "stem";
      },
      illustrationSources: function () { return []; },
      imageSnippet: imageSnippet,
      replaceRefText: replaceRefText,
      spliceValue: spliceValue,
      serializeUntil: serializeUntil,
      choiceItemRanges: choiceItemRanges,
      MIN_SIDE: MIN_SIDE
    };
  }

  global.JzoEditorIllustration = { create: create };
})(window);
