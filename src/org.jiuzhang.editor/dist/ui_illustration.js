/**
 * ui_illustration.js —— 源码卡片【添加配图】与正文配图【重新切图】的落点：
 *
 *   · 添加配图：必须先在渲染栏题干/选项/解析里点过光标；点卡片按钮后由原卷浮窗
 *     进入框选模式，确认裁图后上传资产并把 Markdown 图片引用插入到源码对应位置。
 *   · 重新切图：沿用同一原卷浮窗框选模式，确认后把旧图片引用原地替换成新图，
 *     保持位置/同题，不新增图片也不新增题目。
 *
 * 画板、坐标换算、页图浏览都在 ui_origin_viewer.js；本模块只认渲染栏光标、源码偏移
 * 与引用替换。
 */
(function (global) {
  "use strict";

  var MIN_SIDE = 6;
  var FIELD_KINDS = { stem: "stem", choice: "choice", analysis: "analysis" };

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
      var ranges = fieldRanges ? fieldRanges(item.source) : null;
      if (field === "stem") return ranges && ranges.stem ? ranges.stem : null;
      if (field === "analysis") return ranges && ranges.solution ? ranges.solution : null;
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

    /** 每题卡片右端的【添加配图】：只认渲染栏里已经点过的光标。 */
    function openBoardFor(index, anchor) {
      var at = Number(index);
      if (isNaN(at) || at < 0 || !state.items || !state.items[at]) return false;
      if (state.ai && state.ai.busy) {
        dockWarn("AI 正在处理，稍后再添加配图。");
        return false;
      }
      var info = usableRenderCaret(at);
      if (!info) {
        dockWarn("先在要插入配图的位置点一下（渲染栏的题干、选项或解析），再点【添加配图】。");
        return false;
      }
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

    /** 原卷浮窗确认框选：上传资产并插入到之前的渲染栏光标处。 */
    function insertFromCrop(crop, meta) {
      var info = meta && meta.caret ? meta.caret : null;
      if (!info || !state.items || !state.items[info.index]) {
        dockWarn("配图插入位置已失效，请重新在渲染栏点一下要插入的位置。");
        return Promise.resolve(false);
      }
      var item = state.items[info.index];
      var source = String(item.source == null ? "" : item.source);
      var safe = Object.assign({}, info, {
        start: clampValue(num(info.start, 0), 0, source.length),
        end: clampValue(num(info.end, info.start), 0, source.length)
      });
      return uploadAsset(crop).then(function (uri) {
        return insertAtCaret(safe, uri);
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
          rememberRenderCaret(event);
        });
      });
    }
    if (sourceBodyEl && sourceBodyEl.addEventListener) {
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
      renderCaret: function () { return renderCaret ? Object.assign({}, renderCaret) : null; },
      clearRenderCaret: function () { renderCaret = null; },
      sourceContext: function () { return "body"; },
      insertionTarget: function (info, item) {
        if (!info) return "stem";
        if (info.field === "choice") return "choice";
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
