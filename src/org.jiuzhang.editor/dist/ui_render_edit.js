/**
 * ui_render_edit.js —— 渲染栏直接编辑文字（2026-12-17）。
 *
 * 渲染栏里的题干 / 选项 / 答案 / 解析正文本身 contenteditable：
 *   · 直接在渲染结果里改字、删字，不再弹源码编辑框；
 *   · 公式、配图、表格、\fillin 是原子节点（contenteditable=false），可整块删掉；
 *   · 每次 input 把该字段的 DOM 反向序列化成源码，写回 item.source 并同步源码栏；
 *   · 失焦离开本题块后重渲染该题，把新输入的文字/公式归一成最新排版；
 *   · 源码栏仍是同一份事实来源，保存走原有保存链路。
 */
(function (global) {
  "use strict";

  /** 替换 \begin{choices} 内第 pos 个 \item 的内容，其余选项与空白逐字保留。 */
  function replaceChoiceSource(source, pos, value) {
    var text = String(source == null ? "" : source);
    var begin = text.indexOf("\\begin{choices}");
    var endTag = "\\end{choices}";
    if (begin < 0) return { ok: false, message: "源码里找不到 choices 环境" };
    var bodyAt = begin + "\\begin{choices}".length;
    var stop = text.indexOf(endTag, bodyAt);
    if (stop < 0) return { ok: false, message: "choices 环境没有闭合" };
    var body = text.slice(bodyAt, stop);
    var markers = [];
    var re = /\\item\b/g;
    var match;
    while ((match = re.exec(body)) !== null) markers.push(match.index);
    var lead = markers.length ? body.slice(0, markers[0]) : body;
    if (lead.trim()) return { ok: false, message: "choices 开头有游离内容，暂不原地改选项" };
    if (!(pos >= 0) || pos >= markers.length) {
      return { ok: false, message: "源码里找不到第 " + (Number(pos) + 1) + " 个选项" };
    }
    var start = markers[pos] + "\\item".length;
    var end = pos + 1 < markers.length ? markers[pos + 1] : body.length;
    var segment = body.slice(start, end);
    var parts = /^(\s*)([\s\S]*?)(\s*)$/.exec(segment) || ["", "", segment, ""];
    var leading = parts[1] || "";
    var trailing = parts[3] || "";
    var clean = String(value == null ? "" : value).trim();
    var replacement = leading + ((clean && !leading) ? " " : "") + clean + trailing;
    var nextBody = body.slice(0, start) + replacement + body.slice(end);
    return { ok: true, text: text.slice(0, bodyAt) + nextBody + text.slice(stop) };
  }

  function create(deps) {
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var renderBodyEl = deps.renderBodyEl;
    var state = deps.state || {};
    var getItem = deps.getItem || function (index) {
      return state.items && state.items[index];
    };
    var parseExamSource = deps.parseExamSource;
    var replaceField = deps.replaceField;
    var applySource = deps.applySource || function () {};
    var refreshRow = deps.refreshRow || function () {};
    var toast = deps.toast || function () {};
    var optionKeys = deps.optionKeys || ["A", "B", "C", "D"];
    var bound = false;
    var focusTimer = 0;
    var pointerDown = null;
    var pointerDragged = false;
    var clickTimer = 0;
    var formulaEdit = null;

    function classContains(node, name) {
      if (!node || node.nodeType !== 1) return false;
      if (node.classList && node.classList.contains) return node.classList.contains(name);
      return (" " + String(node.className || "") + " ").indexOf(" " + name + " ") >= 0;
    }

    function tagOf(node) {
      return node && node.tagName ? String(node.tagName).toUpperCase() : "";
    }

    function attrOf(node, name) {
      if (!node || !node.getAttribute) return null;
      return node.getAttribute(name);
    }

    function fieldRootOf(target) {
      var cur = target && target.nodeType === 3 ? target.parentNode : target;
      var root = null;
      while (cur && cur.nodeType === 1) {
        if (attrOf(cur, "data-ed-field") != null) { root = cur; break; }
        if (cur === renderBodyEl) break;
        cur = cur.parentNode;
      }
      if (!root) return null;
      var block = root;
      while (block && block.nodeType === 1 && !classContains(block, "ed-q-block")) {
        block = block.parentNode;
      }
      if (!block) return null;
      var index = Number(attrOf(block, "data-index"));
      if (isNaN(index) || index < 0) return null;
      var field = String(attrOf(root, "data-ed-field") || "");
      if (!field) return null;
      var spec = { field: field, index: index };
      if (field === "choice") {
        spec.pos = Number(attrOf(root, "data-ed-pos"));
        if (isNaN(spec.pos) || spec.pos < 0) return null;
      }
      return { root: root, spec: spec };
    }

    function isAtomic(node) {
      if (!node || node.nodeType !== 1) return false;
      var tag = tagOf(node);
      if (tag === "IMG" || tag === "TABLE") return true;
      return classContains(node, "ed-math") || classContains(node, "ed-math-block")
        || classContains(node, "ed-fillin") || classContains(node, "ed-inline-img")
        || classContains(node, "ed-opt-img");
    }

    function selectionOf() {
      if (!doc) return null;
      try {
        if (typeof doc.getSelection === "function") return doc.getSelection();
        if (win && typeof win.getSelection === "function") return win.getSelection();
      } catch (error) { /* 测试替身 / 老浏览器没有 selection */ }
      return null;
    }

    function rangeWithin(root, range) {
      if (!root || !range) return false;
      var start = range.startContainer;
      var end = range.endContainer;
      return Boolean(start && end && root.contains && root.contains(start)
        && root.contains(end));
    }

    function rangeIntersects(range, node) {
      if (!range || !node) return false;
      if (typeof range.intersectsNode === "function") {
        try { return range.intersectsNode(node); } catch (error) { /* 走下面兜底 */ }
      }
      if (typeof range.compareBoundaryPoints === "function" && doc.createRange) {
        try {
          var nodeRange = doc.createRange();
          nodeRange.selectNode(node);
          return range.compareBoundaryPoints(range.END_TO_START, nodeRange) > 0
            && range.compareBoundaryPoints(range.START_TO_END, nodeRange) < 0;
        } catch (error) { /* 退化为包含判断 */ }
      }
      return Boolean((range.startContainer && node.contains
        && node.contains(range.startContainer))
        || (range.endContainer && node.contains && node.contains(range.endContainer)));
    }

    function atomicsInRange(root, range) {
      var found = [];
      function visit(node) {
        if (!node || node.nodeType !== 1) return;
        if (isAtomic(node)) {
          if (rangeIntersects(range, node)) found.push(node);
          return;
        }
        var children = node.childNodes || [];
        for (var i = 0; i < children.length; i += 1) visit(children[i]);
      }
      visit(root);
      return found;
    }

    function expandRangeOverAtomics(range, atomics) {
      for (var i = 0; i < atomics.length; i += 1) {
        var node = atomics[i];
        if (!node || !node.contains) continue;
        if (node.contains(range.startContainer)) {
          try { range.setStartBefore(node); } catch (error) { /* 保持原起点 */ }
        }
        if (node.contains(range.endContainer)) {
          try { range.setEndAfter(node); } catch (error) { /* 保持原终点 */ }
        }
      }
      return range;
    }

    function deepestBackward(node) {
      var cur = node;
      while (cur && cur.nodeType === 1) {
        if (isAtomic(cur)) return cur;
        var last = cur.childNodes && cur.childNodes.length
          ? cur.childNodes[cur.childNodes.length - 1] : null;
        if (!last || last.nodeType === 3) return null;
        cur = last;
      }
      return null;
    }

    function deepestForward(node) {
      var cur = node;
      while (cur && cur.nodeType === 1) {
        if (isAtomic(cur)) return cur;
        var first = cur.childNodes && cur.childNodes.length ? cur.childNodes[0] : null;
        if (!first || first.nodeType === 3) return null;
        cur = first;
      }
      return null;
    }

    /** 折叠光标紧邻的原子节点：direction=-1 取光标前，+1 取光标后。 */
    function adjacentAtomic(root, range, direction) {
      if (!range || !range.collapsed) return null;
      var container = range.startContainer;
      var offset = range.startOffset;
      if (!container) return null;
      if (container.nodeType === 3) {
        if (direction < 0 && offset > 0) return null;
        if (direction > 0 && offset < String(container.nodeValue || "").length) return null;
        var cur = container;
        while (cur && cur !== root) {
          var sibling = direction < 0 ? cur.previousSibling : cur.nextSibling;
          if (sibling) {
            if (sibling.nodeType === 1) return direction < 0
              ? deepestBackward(sibling) : deepestForward(sibling);
            // 空文本节点继续往前/往后找
            cur = sibling;
            continue;
          }
          cur = cur.parentNode;
        }
        return null;
      }
      if (container.nodeType === 1) {
        var children = container.childNodes || [];
        if (direction < 0 && offset > 0) {
          var prev = children[offset - 1];
          if (!prev) return null;
          if (prev.nodeType === 1) return deepestBackward(prev);
          return null;
        }
        if (direction > 0 && offset < children.length) {
          var next = children[offset];
          if (!next) return null;
          if (next.nodeType === 1) return deepestForward(next);
          return null;
        }
        var climb = container;
        while (climb && climb !== root) {
          var sib = direction < 0 ? climb.previousSibling : climb.nextSibling;
          if (sib) {
            if (sib.nodeType === 1) return direction < 0
              ? deepestBackward(sib) : deepestForward(sib);
            climb = sib;
            continue;
          }
          climb = climb.parentNode;
        }
      }
      return null;
    }

    function setCaretAt(parent, offset) {
      var selection = selectionOf();
      if (!selection || !doc.createRange) return;
      try {
        var range = doc.createRange();
        range.setStart(parent, Math.max(0, Math.min(offset, parent.childNodes.length)));
        range.collapse(true);
        selection.removeAllRanges();
        selection.addRange(range);
      } catch (error) { /* 选区恢复失败不该打断删公式 */ }
    }

    function removeAtomicNode(node, field) {
      var parent = node && node.parentNode;
      if (!parent) return false;
      var at = Array.prototype.indexOf.call(parent.childNodes, node);
      parent.removeChild(node);
      setCaretAt(parent, at >= 0 ? at : 0);
      syncField(field);
      return true;
    }

    function serializeSelection(range, field) {
      var atomics = atomicsInRange(field.root, range);
      if (!atomics.length) return "";
      var copyRange = range.cloneRange();
      expandRangeOverAtomics(copyRange, atomics);
      var fragment = copyRange.cloneContents();
      return serializeChildren(fragment).replace(/\s+$/, "");
    }

    function serializeChildren(node) {
      var out = "";
      var nodes = node && node.childNodes ? node.childNodes : [];
      for (var i = 0; i < nodes.length; i += 1) out += serializeNode(nodes[i]);
      return out;
    }

    /** 渲染 DOM → 该字段的源码：公式/配图/表格取原始记号，文字节点原样搬回。 */
    function serializeNode(node) {
      if (!node) return "";
      if (node.nodeType === 3) {
        return String(node.nodeValue == null ? "" : node.nodeValue).replace(/\u00a0/g, " ");
      }
      if (node.nodeType !== 1) return "";
      var tag = tagOf(node);
      if (tag === "BR") return "\n";
      if (classContains(node, "ed-math-editor")) {
        return attrOf(node, "data-ed-token") || "";
      }
      if (classContains(node, "ed-q-label") || classContains(node, "ed-q-tag")) return "";
      if (tag === "IMG") {
        var uri = attrOf(node, "data-img-uri") || "";
        if (attrOf(node, "data-ed-raw") != null) return attrOf(node, "data-ed-raw");
        return uri ? "![](" + uri + ")" : "";
      }
      if (tag === "TABLE" || isAtomic(node)) {
        var raw = attrOf(node, "data-ed-raw");
        if (raw != null) return raw;
        if (classContains(node, "ed-inline-img")) {
          var imageUri = attrOf(node, "data-img-uri") || "";
          return imageUri ? "![](" + imageUri + ")" : "";
        }
        if (tag === "TABLE") return serializeChildren(node);
        return "";
      }
      if (tag === "STRONG") {
        var inner = serializeChildren(node);
        return inner ? "**" + inner + "**" : "";
      }
      var out = serializeChildren(node);
      if (tag === "P" || tag === "DIV" || classContains(node, "ed-line")) {
        if (out && out.charAt(out.length - 1) !== "\n") out += "\n";
        else if (out === "\n") out = "";
      }
      return out;
    }

    function serializeField(root) {
      return serializeChildren(root);
    }

    /** \begin{choices} 里每个 \item 正文在整段源码中的绝对区间。 */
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
          end: bodyAt + (index + 1 < markers.length ? markers[index + 1].start : body.length),
        };
      });
    }

    function sourceRangeForField(source, spec, rangeFn) {
      var text = String(source == null ? "" : source);
      if (spec.field === "choice") {
        var choices = choiceItemRanges(text);
        return choices[spec.pos] || null;
      }
      if (!rangeFn) return null;
      var ranges = rangeFn(text);
      var key = spec.field === "answer" ? "answer" : (spec.field === "analysis" ? "solution" : "stem");
      return ranges && ranges[key] ? ranges[key] : null;
    }

    function findOccurrence(text, token, occurrence) {
      if (!token) return -1;
      var from = 0;
      var found = -1;
      for (var i = 0; i <= occurrence; i += 1) {
        found = text.indexOf(token, from);
        if (found < 0) return -1;
        from = found + token.length;
      }
      return found;
    }

    function mathNodeOf(target) {
      var cur = target && target.nodeType === 3 ? target.parentNode : target;
      while (cur && cur.nodeType === 1) {
        if (classContains(cur, "ed-math") || classContains(cur, "ed-math-block")) return cur;
        if (cur === renderBodyEl) break;
        cur = cur.parentNode;
      }
      return null;
    }

    function mathOccurrence(root, clicked, token) {
      if (!root || !token) return 0;
      var count = 0;
      var found = -1;
      function visit(node) {
        if (found >= 0 || !node || node.nodeType !== 1) return;
        if (classContains(node, "ed-math") || classContains(node, "ed-math-block")) {
          if (attrOf(node, "data-ed-raw") === token) {
            if (node === clicked) { found = count; return; }
            count += 1;
          }
          return;
        }
        var children = node.childNodes || [];
        for (var i = 0; i < children.length; i += 1) visit(children[i]);
      }
      visit(root);
      return found >= 0 ? found : 0;
    }

    function insideTable(node) {
      var cur = node;
      while (cur && cur.nodeType === 1) {
        if (tagOf(cur) === "TABLE" || classContains(cur, "ed-table")) return true;
        if (cur === renderBodyEl) break;
        cur = cur.parentNode;
      }
      return false;
    }

    function focusFormulaSource(math, field, event) {
      var token = attrOf(math, "data-ed-raw") || "";
      if (!token) return;
      var item = getItem(field.spec.index);
      if (!item) return;
      var range = sourceRangeForField(item.source, field.spec, deps.fieldRanges);
      if (!range) return;
      var slice = String(item.source || "").slice(range.start, range.end);
      var occurrence = mathOccurrence(field.root, math, token);
      var at = findOccurrence(slice, token, occurrence);
      if (at < 0) at = slice.indexOf(token);
      if (at < 0) return;
      if (event) {
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
      }
      if (!deps.focusSourceAt) return;
      deps.focusSourceAt(field.spec.index, {
        field: field.spec.field,
        pos: field.spec.pos,
        token: token,
        start: range.start + at,
        end: range.start + at + token.length,
      });
    }

    /** 渲染栏原地改公式代码：公式节点原位换成输入框，支持自动补全；Enter 提交 / Esc 取消。 */
    function isMathEditorTarget(target) {
      var node = target;
      while (node && node.nodeType === 1) {
        if (classContains(node, "ed-math-editor")) return true;
        if (node === renderBodyEl) break;
        node = node.parentNode;
      }
      return false;
    }

    function formulaTokenFor(raw, inputValue) {
      var value = String(inputValue == null ? "" : inputValue).trim();
      if (!value) return "";
      var rawText = String(raw || "");
      if (rawText.charAt(0) === "$") {
        return value.charAt(0) === "$" ? value : "$" + value + "$";
      }
      if (/^\\paren/.test(value) || value.charAt(0) === "$"
          || /^\\[\[\]]/.test(value)) return value;
      return "$" + value + "$";
    }

    function closeFormulaEdit(commit) {
      var state = formulaEdit;
      if (!state) return;
      formulaEdit = null;
      var input = state.input;
      var math = state.math;
      if (!input || !input.parentNode) return;
      if (!commit) {
        input.parentNode.replaceChild(math, input);
        // 原地编辑期间左侧源码是实时同步的；Esc 取消要把源码一起还原。
        var item = getItem(state.field.spec.index);
        if (item && state.originalSource != null && item.source !== state.originalSource) {
          applySource(state.field.spec.index, state.originalSource, { render: false });
        }
        return;
      }
      var value = String(input.value || "").trim();
      if (!value) {
        input.parentNode.removeChild(input);
        syncField(state.field);
        refreshRow(state.field.spec.index);
        return;
      }
      var nextRaw = formulaTokenFor(state.raw, value);
      math.setAttribute("data-ed-raw", nextRaw);
      input.parentNode.replaceChild(math, input);
      syncField(state.field);
      refreshRow(state.field.spec.index);
    }

    function beginFormulaEdit(math, field) {
      if (!math || !field || !field.root || !math.parentNode) return;
      if (formulaEdit) closeFormulaEdit(true);
      if (clickTimer) { win.clearTimeout(clickTimer); clickTimer = 0; }
      var raw = attrOf(math, "data-ed-raw") || "";
      var multiline = classContains(math, "ed-math-block") || raw.indexOf("\n") >= 0;
      var input = doc.createElement(multiline ? "textarea" : "input");
      input.className = "ed-math-editor";
      input.setAttribute("data-math-editor", "true");
      input.setAttribute("contenteditable", "false");
      input.setAttribute("spellcheck", "false");
      input.setAttribute("autocomplete", "off");
      input.setAttribute("aria-label", "编辑公式代码");
      if (!multiline) input.type = "text";
      input.value = raw;
      input.setAttribute("data-ed-token", raw);
      function resize() {
        if (!input.style) return;
        var size = Math.max(6, Math.min(72, String(input.value || "").length + 2));
        input.style.width = size + "ch";
      }
      input.addEventListener("input", function () {
        resize();
        input.setAttribute("data-ed-token", formulaTokenFor(raw, input.value));
        syncField(field); // 右侧原地改公式代码时，左侧源码栏实时同步
      });
      input.addEventListener("keydown", function (event) {
        var key = String(event.key || "");
        if (key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          event.stopPropagation();
          closeFormulaEdit(true);
        } else if (key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          closeFormulaEdit(false);
        }
      });
      input.addEventListener("blur", function () {
        if (formulaEdit && formulaEdit.input === input) closeFormulaEdit(true);
      });
      math.parentNode.replaceChild(input, math);
      var activeItem = getItem(field.spec.index);
      formulaEdit = {
        math: math, input: input, field: field, raw: raw,
        originalSource: activeItem ? activeItem.source : null
      };
      resize();
      try {
        input.focus();
        if (input.select) input.select();
        else if (input.setSelectionRange) input.setSelectionRange(0, raw.length);
      } catch (error) { /* 聚焦失败不挡输入 */ }
    }

    /** 单击渲染公式：原地改成公式代码输入框（支持自动补全）；双击跳到源码栏定位。 */
    function onRenderClick(event) {
      if (deps.isActive && !deps.isActive()) return;
      if (event.button != null && event.button !== 0) return;
      if (pointerDragged || formulaEdit) return;
      var math = mathNodeOf(event.target);
      if (!math) return;
      var field = fieldRootOf(math);
      if (!field) return;
      var selection = selectionOf();
      if (selection && !selection.isCollapsed && selection.rangeCount
          && rangeWithin(field.root, selection.getRangeAt(0))) {
        return; // 老师在渲染栏拖选公式/文字，保留选区供复制或删除
      }
      if (event.detail != null && event.detail > 1) return;
      if (event.preventDefault) event.preventDefault();
      if (event.stopPropagation) event.stopPropagation();
      if (insideTable(math)) {
        // 表格整体是原子节点，表格内公式只能定位到源码栏改。
        focusFormulaSource(math, field, event);
        return;
      }
      beginFormulaEdit(math, field);
    }

    function onRenderDoubleClick(event) {
      if (deps.isActive && !deps.isActive()) return;
      if (event.button != null && event.button !== 0) return;
      if (event.preventDefault) event.preventDefault();
      if (event.stopPropagation) event.stopPropagation();
      // 第一次单击已经把公式换成了原地输入框：双击落在输入框上时取消编辑并定位源码栏。
      if (formulaEdit && (event.target === formulaEdit.input
          || isMathEditorTarget(event.target))) {
        var editingMath = formulaEdit.math;
        var editingField = formulaEdit.field;
        closeFormulaEdit(false);
        focusFormulaSource(editingMath, editingField, event);
        return;
      }
      var math = mathNodeOf(event.target);
      if (!math) return;
      var field = fieldRootOf(math);
      if (!field) return;
      focusFormulaSource(math, field, event);
    }

    function replaceSource(item, spec, value) {
      if (spec.field === "choice") return replaceChoiceSource(item.source, spec.pos, value);
      var key = spec.field === "analysis" ? "solution"
        : (spec.field === "answer" ? "answer" : "stem");
      if (!replaceField) return { ok: false, message: "缺少源码替换能力" };
      return replaceField(item.source, key, value);
    }

    function syncField(field) {
      var item = getItem(field.spec.index);
      if (!item) return;
      var value = serializeField(field.root);
      var outcome = replaceSource(item, field.spec, value);
      if (!outcome || !outcome.ok) {
        if (outcome && outcome.message && outcome.message !== field.lastError) {
          field.lastError = outcome.message;
          toast(outcome.message, "error");
        }
        return;
      }
      field.lastError = "";
      if (outcome.text === item.source) return;
      applySource(field.spec.index, outcome.text, { render: false });
    }

    function onInput(event) {
      if (deps.isActive && !deps.isActive()) return;
      if (isMathEditorTarget(event.target)) return; // 公式输入框自己提交，不逐字序列化
      var field = fieldRootOf(event.target);
      if (!field) return;
      syncField(field);
    }

    function onFocusOut(event) {
      if (deps.isActive && !deps.isActive()) return;
      if (formulaEdit || isMathEditorTarget(event.target)) return;
      var field = fieldRootOf(event.target);
      if (!field) return;
      var index = field.spec.index;
      if (focusTimer) win.clearTimeout(focusTimer);
      focusTimer = win.setTimeout(function () {
        focusTimer = 0;
        var block = renderBodyEl && renderBodyEl.children
          ? renderBodyEl.children[index] : null;
        var active = doc && doc.activeElement;
        if (block && active && block.contains && block.contains(active)) return;
        refreshRow(index);
      }, 0);
    }

    function onPointerDown(event) {
      if (event.button != null && event.button !== 0) return;
      pointerDown = { x: event.clientX || 0, y: event.clientY || 0 };
      pointerDragged = false;
    }

    function onPointerMove(event) {
      if (!pointerDown) return;
      var dx = Math.abs((event.clientX || 0) - pointerDown.x);
      var dy = Math.abs((event.clientY || 0) - pointerDown.y);
      if (dx > 4 || dy > 4) pointerDragged = true;
    }

    function onKeyDown(event) {
      if (deps.isActive && !deps.isActive()) return;
      if (formulaEdit || isMathEditorTarget(event.target)) return;
      var key = event.key;
      if (key !== "Backspace" && key !== "Delete") return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      var selection = selectionOf();
      if (!selection || !selection.rangeCount) return;
      var range = selection.getRangeAt(0);
      var field = fieldRootOf(range.commonAncestorContainer);
      if (!field) return;
      if (!rangeWithin(field.root, range)) field = fieldRootOf(range.startContainer);
      if (!field || !rangeWithin(field.root, range)) return;
      if (!range.collapsed) {
        var atomics = atomicsInRange(field.root, range);
        if (!atomics.length) return; // 纯文字删除交给浏览器，input 事件照常同步
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
        expandRangeOverAtomics(range, atomics);
        try { range.deleteContents(); } catch (error) { return; }
        try {
          range.collapse(true);
          selection.removeAllRanges();
          selection.addRange(range);
        } catch (error) { /* 选区收口失败不阻挡源码同步 */ }
        syncField(field);
        return;
      }
      var direction = key === "Backspace" ? -1 : 1;
      var atomic = adjacentAtomic(field.root, range, direction);
      if (!atomic) return;
      if (event.preventDefault) event.preventDefault();
      if (event.stopPropagation) event.stopPropagation();
      removeAtomicNode(atomic, field);
    }

    function onCopy(event) {
      if (deps.isActive && !deps.isActive()) return;
      if (isMathEditorTarget(event.target)) return;
      var selection = selectionOf();
      if (!selection || selection.isCollapsed || !selection.rangeCount) return;
      var range = selection.getRangeAt(0);
      var field = fieldRootOf(range.commonAncestorContainer);
      if (!field || !rangeWithin(field.root, range)) return;
      var text = serializeSelection(range, field);
      if (!text) return;
      if (event.clipboardData && event.clipboardData.setData) {
        event.clipboardData.setData("text/plain", text);
      }
      if (event.preventDefault) event.preventDefault();
    }

    function bind() {
      if (bound || !renderBodyEl || !renderBodyEl.addEventListener) return;
      bound = true;
      renderBodyEl.addEventListener("input", onInput);
      renderBodyEl.addEventListener("focusout", onFocusOut);
      renderBodyEl.addEventListener("click", onRenderClick);
      renderBodyEl.addEventListener("dblclick", onRenderDoubleClick);
      renderBodyEl.addEventListener("mousedown", onPointerDown);
      renderBodyEl.addEventListener("mousemove", onPointerMove);
      renderBodyEl.addEventListener("keydown", onKeyDown);
      renderBodyEl.addEventListener("copy", onCopy);
    }

    return {
      bind: bind,
      replaceChoiceSource: replaceChoiceSource,
      serializeField: serializeField,
      fieldRootOf: fieldRootOf,
      sourceRangeForField: sourceRangeForField,
      beginFormulaEdit: beginFormulaEdit,
      closeFormulaEdit: closeFormulaEdit,
      optionKeys: optionKeys,
      parseExamSource: parseExamSource
    };
  }

  global.JzoEditorRenderEdit = { create: create, replaceChoiceSource: replaceChoiceSource };
})(window);
