/**
 * ui_find_replace.js —— 源码栏「查找和替换」（当前审核批次全部题目的源码字段）。
 *
 * 数据流：
 *  1. 每道题的源码仍以完整的 item.source（exam-zh 环境包裹）为唯一事实来源；
 *     这里只读 ui_src_fields.readBlocks(item.source) 拆出的可编辑字段：
 *     题干 / 每个选项 / 答案 / 解析（多解法时含每条解析的标题与正文）。
 *  2. 查找按字面纯文本处理，非正则、非 `$1` 反代换；可切换大小写敏感（默认敏感）。
 *  3. 替换沿用 ui_src_fields.applyEdit 的同一套区间替换与校验（环境标签、\item
 *     等仍会被拒），写回 item.source 后标 dirty，再复用 ui_columns 的单题刷新 /
 *     整批重渲染入口，保存、批量保存与自动暂存链路不需要另开分支。
 *  4. 替换前先扫描源码栏现有编辑框 DOM：若某格的值与 item.source 的最新解析值
 *     不一致（例如未走 input 事件的手工改动），先按同一套 applyEdit 提交，确保
 *     替换读到的总是最新源码。
 *
 * 面板挂在源码栏 #edSourceBody 之前，走正常文档流，不覆盖卡片与按钮；Esc / × 收起。
 */
(function (global) {
  "use strict";
  // 纯文本匹配与字段拆解在兄弟模块 core_find_replace.js（无 DOM、无状态）。
  var core = global.JzoFindReplaceCore;
  var findMatches = core.findMatches;
  var replaceLiteral = core.replaceLiteral;
  var fieldValueFromBlocks = core.fieldValueFromBlocks;
  function create(deps) {
    var doc = deps.document || global.document;
    var state = deps.state;
    var srcFields = deps.srcFields || null;
    var sourceBodyEl = deps.sourceBodyEl || null;
    var el = deps.el || null;
    var toast = typeof deps.toast === "function" ? deps.toast : function () {};
    var panel = null;
    var queryInput = null;
    var replaceInput = null;
    var caseInput = null;
    var statusEl = null;
    var cursor = null;
    var active = null;
    var replacedTotal = 0;
    var lastTrigger = null;
    function make(tag, className, text) {
      if (typeof el === "function") return el(tag, className, text);
      var node = doc.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = String(text);
      return node;
    }
    function currentQuery() { return queryInput ? String(queryInput.value || "") : ""; }
    function currentReplacement() {
      return replaceInput ? String(replaceInput.value == null ? "" : replaceInput.value) : "";
    }
    function currentCase() { return Boolean(caseInput && caseInput.checked); }
    function setStatus(message) { var text = message == null ? "" : String(message); if (statusEl) statusEl.textContent = text; if (panel) panel.setAttribute("data-status", text); }
    var readBlocks = srcFields && typeof srcFields.readBlocks === "function"
      ? function (source) { return srcFields.readBlocks(source); }
      : null;
    /** 拆出某一题可查找的字段（与源码栏四块编辑层同口径，按页面展示顺序）。 */
    function fieldsOf(item) { return core.fieldsOf(item, readBlocks); }
    function collectMatches(query, caseSensitive) { return core.collectMatches(state && state.items, query, caseSensitive, readBlocks); }
    function nextMatch(list, mark) { return core.nextMatch(list, mark); }
    function cellOf(index) { return sourceBodyEl && sourceBodyEl.children ? sourceBodyEl.children[index] || null : null; }
    function findFieldNode(index, field, pos) {
      var cell = cellOf(index);
      if (!cell || !cell.querySelectorAll) return null;
      if (field === "source") return cell.querySelector(".ed-src-area");
      if (field === "stem") return cell.querySelector('[data-field="stem"]');
      if (field === "choice") {
        return cell.querySelector('[data-field="choice"][data-pos="' + (Number(pos) || 0) + '"]');
      }
      if (field === "answer") return cell.querySelector('[data-field="answer"]');
      if (field === "solution_title") {
        return cell.querySelector('[data-field="solution_title"][data-pos="' + (Number(pos) || 0) + '"]');
      }
      if (field === "analysis") {
        if (Number(pos) > 0) {
          return cell.querySelector('[data-field="analysis"][data-pos="' + Number(pos) + '"]');
        }
        var all = cell.querySelectorAll('[data-field="analysis"]');
        for (var index2 = 0; index2 < all.length; index2 += 1) {
          if (all[index2].getAttribute("data-pos") == null) return all[index2];
        }
        return all.length ? all[0] : null;
      }
      return null;
    }
    /**
     * 替换前把编辑框里还没提交的最新值按正常 input 路径写回 item.source。
     * 浏览器里 bindField 每次 input 都会提交，这里主要兜住程序赋值 / 合成态等边角。
     */
    function flushLiveEdits() {
      var changed = [];
      if (!srcFields || !state || !Array.isArray(state.items) || !sourceBodyEl || !sourceBodyEl.children) {
        return changed;
      }
      for (var index = 0; index < state.items.length && index < sourceBodyEl.children.length; index += 1) {
        var item = state.items[index];
        var cell = sourceBodyEl.children[index];
        if (!item || !cell || !cell.querySelectorAll) continue;
        var nodes = cell.querySelectorAll("[data-field]");
        if (!nodes || !nodes.length) continue;
        var blocks = srcFields.readBlocks(String(item.source == null ? "" : item.source));
        var dirty = false;
        for (var k = 0; k < nodes.length; k += 1) {
          var node = nodes[k];
          if (!node || !node.getAttribute || node.disabled) continue;
          var field = node.getAttribute("data-field");
          if (!field || field === "choices" || field === "source") continue;
          var posAttr = node.getAttribute("data-pos");
          var pos = posAttr == null || posAttr === "" ? null : Number(posAttr);
          if (field === "solution_title" && pos == null) pos = 0;
          var current = fieldValueFromBlocks(blocks, field, pos);
          if (current == null) continue;
          if (String(node.value == null ? "" : node.value) === current) continue;
          var outcome = srcFields.applyEdit(item.source, field, pos, node.value);
          if (!outcome || !outcome.ok || outcome.text === item.source) continue;
          item.source = outcome.text;
          item.parsed = null;
          item.dirty = true;
          blocks = srcFields.readBlocks(item.source);
          dirty = true;
        }
        if (dirty) changed.push(index);
      }
      return changed;
    }
    function scrollFieldIntoView(node, localStart, value) {
      var pane = sourceBodyEl;
      var cell = node && node.closest ? node.closest(".ed-src-cell") : null;
      if (!pane || !cell) return;
      var before = String(value || "").slice(0, localStart);
      var lineIndex = before.split("\n").length - 1;
      var lineHeight = 18;
      try {
        var computed = global.getComputedStyle ? global.getComputedStyle(node) : null;
        var parsed = computed ? parseFloat(computed.lineHeight) : NaN;
        if (isFinite(parsed) && parsed > 0) lineHeight = parsed;
      } catch (error) {
        // 量不到行高用兜底值，不阻断定位。
      }
      var target = (cell.offsetTop || 0) + (node.offsetTop || 0)
        + lineIndex * lineHeight - (pane.clientHeight || 0) / 3;
      var max = Math.max(0, (pane.scrollHeight || 0) - (pane.clientHeight || 0));
      pane.scrollTop = Math.max(0, Math.min(target, max));
    }
    function reveal(match) {
      if (!match || !state || !state.items) return null;
      var item = state.items[match.itemIndex];
      if (!item) return null;
      var recs = fieldsOf(item);
      var rec = recs[match.seq];
      if (!rec) return null;
      var node = findFieldNode(match.itemIndex, rec.field, rec.pos);
      if (!node) return null;
      if (typeof deps.activateRow === "function") deps.activateRow(match.itemIndex);
      try {
        if (typeof node.focus === "function") node.focus();
      } catch (error) {
        // 聚焦失败不影响状态更新。
      }
      var len = String(node.value == null ? "" : node.value).length;
      var start = Math.max(0, Math.min(len, match.start));
      var end = Math.max(start, Math.min(len, match.end));
      try {
        if (typeof node.setSelectionRange === "function") node.setSelectionRange(start, end);
      } catch (error) {
        // 非文本输入框没有选区能力。
      }
      scrollFieldIntoView(node, start, rec.value);
      return node;
    }
    function refreshQueryStatus() {
      cursor = null;
      active = null;
      replacedTotal = 0;
      var query = currentQuery();
      if (!query) {
        setStatus("");
        return;
      }
      var list = collectMatches(query, currentCase());
      setStatus(list.length ? "共 " + list.length + " 处匹配" : "未找到");
    }
    /** 写回受影响题：少题走单题刷新，多题走整批 renderAll，避免逐题重排。 */
    function finishChanged(indices) {
      if (!indices || !indices.length) return;
      var unique = [];
      var seen = {};
      for (var i = 0; i < indices.length; i += 1) {
        var index = Number(indices[i]);
        if (isFinite(index) && !seen[index]) {
          seen[index] = true;
          unique.push(index);
        }
      }
      unique.sort(function (a, b) { return a - b; });
      var batch = unique.length > 3 && state && state.mode !== "compare"
        && typeof deps.renderAll === "function";
      if (batch) {
        deps.renderAll();
      } else {
        for (var p = 0; p < unique.length; p += 1) {
          if (typeof deps.refreshSourceCell === "function") deps.refreshSourceCell(unique[p]);
          if (typeof deps.refreshRow === "function") deps.refreshRow(unique[p]);
        }
      }
      if (typeof deps.markDirty === "function") deps.markDirty();
      if (typeof deps.queueWorklistSave === "function") deps.queueWorklistSave();
      if (typeof deps.publishSelectionSoon === "function") deps.publishSelectionSoon();
    }
    function findNext() {
      var query = currentQuery();
      if (!query) {
        setStatus("请输入查找内容");
        toast("请输入查找内容", "error");
        return false;
      }
      var flushed = flushLiveEdits();
      var caseSensitive = currentCase();
      var list = collectMatches(query, caseSensitive);
      if (flushed.length) finishChanged(flushed);
      if (!list.length) {
        active = null;
        cursor = null;
        setStatus("未找到");
        return false;
      }
      var target = nextMatch(list, cursor);
      if (!target) {
        active = null;
        setStatus("未找到");
        return false;
      }
      var position = list.indexOf(target);
      active = {
        itemIndex: target.itemIndex,
        seq: target.seq,
        field: target.field,
        pos: target.pos,
        start: target.start,
        end: target.end,
      };
      cursor = { itemIndex: target.itemIndex, seq: target.seq, offset: target.end };
      reveal(target);
      setStatus("第 " + (position + 1) + " / " + list.length + " 处匹配");
      return true;
    }
    function replaceCurrent() {
      var query = currentQuery();
      if (!query) {
        setStatus("请输入查找内容");
        toast("请输入查找内容", "error");
        return 0;
      }
      var flushed = flushLiveEdits();
      var caseSensitive = currentCase();
      var replacement = currentReplacement();
      var list = collectMatches(query, caseSensitive);
      if (!list.length) {
        active = null;
        cursor = null;
        if (flushed.length) finishChanged(flushed);
        setStatus("未找到");
        toast("未找到", "error");
        return 0;
      }
      var target = null;
      if (active) {
        for (var index = 0; index < list.length; index += 1) {
          var candidate = list[index];
          if (candidate.itemIndex === active.itemIndex && candidate.seq === active.seq
            && candidate.start === active.start) {
            target = candidate;
            break;
          }
        }
      }
      if (!target) target = nextMatch(list, cursor);
      if (!target) target = list[0];
      var item = state.items[target.itemIndex];
      var recs = fieldsOf(item);
      var rec = recs[target.seq];
      if (!rec) {
        setStatus("未找到");
        return 0;
      }
      var nextValue = rec.value.slice(0, target.start) + replacement + rec.value.slice(target.end);
      var changed = false;
      if (rec.field === "source") {
        if (nextValue !== item.source) {
          item.source = nextValue;
          item.parsed = null;
          item.dirty = true;
          changed = true;
        }
      } else {
        var outcome = srcFields.applyEdit(item.source, rec.field, rec.pos, nextValue);
        if (!outcome || !outcome.ok) {
          var message = outcome && outcome.message ? outcome.message : "替换失败";
          setStatus(message);
          toast(message, "error");
          return 0;
        }
        if (outcome.text !== item.source) {
          item.source = outcome.text;
          item.parsed = null;
          item.dirty = true;
          changed = true;
        }
      }
      if (!changed) {
        setStatus("未找到");
        return 0;
      }
      replacedTotal += 1;
      cursor = { itemIndex: target.itemIndex, seq: target.seq, offset: target.start + replacement.length };
      active = null;
      var affected = flushed.slice();
      if (affected.indexOf(target.itemIndex) < 0) affected.push(target.itemIndex);
      finishChanged(affected);
      var remaining = collectMatches(query, caseSensitive);
      var next = nextMatch(remaining, cursor);
      if (next) {
        active = {
          itemIndex: next.itemIndex,
          seq: next.seq,
          field: next.field,
          pos: next.pos,
          start: next.start,
          end: next.end,
        };
        cursor = { itemIndex: next.itemIndex, seq: next.seq, offset: next.end };
        reveal(next);
        setStatus("已替换 " + replacedTotal + " 处 · 还剩 " + remaining.length + " 处匹配");
      } else {
        active = null;
        cursor = null;
        setStatus("已替换 " + replacedTotal + " 处");
      }
      return 1;
    }
    function replaceAll() {
      var query = currentQuery();
      if (!query) {
        setStatus("请输入查找内容");
        toast("请输入查找内容", "error");
        return 0;
      }
      var flushed = flushLiveEdits();
      var caseSensitive = currentCase();
      var replacement = currentReplacement();
      var affected = {};
      for (var f = 0; f < flushed.length; f += 1) affected[flushed[f]] = true;
      var total = 0;
      var items = state && Array.isArray(state.items) ? state.items : [];
      for (var index = 0; index < items.length; index += 1) {
        var item = items[index];
        if (!item) continue;
        var recs = fieldsOf(item);
        var nextSource = String(item.source == null ? "" : item.source);
        var itemCount = 0;
        for (var seq = 0; seq < recs.length; seq += 1) {
          var rec = recs[seq];
          var result = replaceLiteral(rec.value, query, replacement, caseSensitive);
          if (!result.count) continue;
          if (rec.field === "source") {
            if (result.text !== nextSource) {
              nextSource = result.text;
              itemCount += result.count;
            }
            continue;
          }
          var outcome = srcFields.applyEdit(nextSource, rec.field, rec.pos, result.text);
          if (!outcome || !outcome.ok) {
            if (outcome && outcome.message) toast(outcome.message, "error");
            continue;
          }
          if (outcome.text !== nextSource) {
            nextSource = outcome.text;
            itemCount += result.count;
          }
        }
        if (itemCount > 0) {
          item.source = nextSource;
          item.parsed = null;
          item.dirty = true;
          affected[index] = true;
          total += itemCount;
        }
      }
      var indices = Object.keys(affected).map(Number)
        .filter(function (value) { return isFinite(value); })
        .sort(function (a, b) { return a - b; });
      cursor = null;
      active = null;
      if (indices.length) finishChanged(indices);
      if (total > 0) {
        replacedTotal += total;
        var remaining = collectMatches(query, caseSensitive).length;
        setStatus(remaining > 0
          ? "已替换 " + total + " 处 · 仍有 " + remaining + " 处匹配"
          : "已替换 " + total + " 处");
        toast("已替换 " + total + " 处", "ok");
        return total;
      }
      setStatus("未找到");
      toast("未找到", "error");
      return 0;
    }
    function actionButton(action, label, title) {
      var button = make("button", "ed-find-btn", label);
      button.type = "button";
      button.setAttribute("data-find-action", action);
      button.setAttribute("title", title || label);
      button.addEventListener("click", function () {
        if (action === "next") findNext();
        else if (action === "replace") replaceCurrent();
        else if (action === "replaceAll") replaceAll();
      });
      return button;
    }
    function fieldInput(role, label, placeholder) {
      var field = make("label", "ed-find-field");
      field.appendChild(make("span", "ed-find-label", label));
      var input = make("input", "ed-find-input");
      input.type = "text";
      input.setAttribute("data-find", role);
      input.setAttribute("aria-label", label);
      input.setAttribute("placeholder", placeholder);
      input.setAttribute("autocomplete", "off");
      input.setAttribute("spellcheck", "false");
      field.appendChild(input);
      return { field: field, input: input };
    }
    function ensurePanel() {
      if (panel) return panel;
      if (!sourceBodyEl || !sourceBodyEl.parentNode) return null;
      panel = make("section", "ed-find-panel");
      panel.setAttribute("role", "region");
      panel.setAttribute("aria-label", "查找和替换");
      panel.hidden = true;
      var row1 = make("div", "ed-find-row");
      var findField = fieldInput("query", "查找", "查找内容（按字面匹配）");
      queryInput = findField.input;
      row1.appendChild(findField.field);
      var replaceField = fieldInput("replace", "替换为", "替换为（留空即删除）");
      replaceInput = replaceField.input;
      row1.appendChild(replaceField.field);
      var closeButton = make("button", "ed-find-close", "×");
      closeButton.type = "button";
      closeButton.setAttribute("aria-label", "关闭查找和替换");
      closeButton.setAttribute("title", "关闭（Esc）");
      closeButton.addEventListener("click", function () { close(); });
      row1.appendChild(closeButton);
      panel.appendChild(row1);
      var row2 = make("div", "ed-find-row ed-find-actions");
      var caseLabel = make("label", "ed-find-case");
      caseInput = make("input", "ed-find-check");
      caseInput.type = "checkbox";
      caseInput.checked = true;
      caseInput.setAttribute("data-find", "case");
      caseLabel.appendChild(caseInput);
      caseLabel.appendChild(make("span", "", "区分大小写"));
      row2.appendChild(caseLabel);
      row2.appendChild(actionButton("next", "查找下一个", "定位下一处匹配（Enter）"));
      row2.appendChild(actionButton("replace", "替换", "替换当前命中（在替换框按 Enter）"));
      row2.appendChild(actionButton("replaceAll", "全部替换", "替换当前批次所有题源码里的全部匹配（替换框 Ctrl+Enter）"));
      statusEl = make("span", "ed-find-status", "");
      statusEl.setAttribute("role", "status");
      statusEl.setAttribute("aria-live", "polite");
      row2.appendChild(statusEl);
      panel.appendChild(row2);
      queryInput.addEventListener("input", function () { refreshQueryStatus(); });
      replaceInput.addEventListener("input", function () { replacedTotal = 0; });
      caseInput.addEventListener("change", function () { refreshQueryStatus(); });
      queryInput.addEventListener("keydown", function (event) {
        if (event && event.key === "Enter") {
          if (event.preventDefault) event.preventDefault();
          findNext();
        }
      });
      replaceInput.addEventListener("keydown", function (event) {
        if (event && event.key === "Enter") {
          if (event.preventDefault) event.preventDefault();
          if (event.ctrlKey || event.metaKey) replaceAll();
          else replaceCurrent();
        }
      });
      sourceBodyEl.parentNode.insertBefore(panel, sourceBodyEl);
      return panel;
    }
    function open(index, trigger) {
      var node = ensurePanel();
      if (!node) return;
      lastTrigger = trigger || (doc && doc.activeElement) || null;
      node.hidden = false;
      cursor = null;
      active = null;
      replacedTotal = 0;
      var query = currentQuery();
      if (query) {
        var list = collectMatches(query, currentCase());
        setStatus(list.length ? "共 " + list.length + " 处匹配" : "未找到");
      } else {
        setStatus("");
      }
      if (queryInput) {
        try {
          if (typeof queryInput.focus === "function") queryInput.focus();
          if (typeof queryInput.select === "function") queryInput.select();
        } catch (error) { /* 聚焦失败不影响面板打开 */ }
      }
    }
    function close() {
      if (!panel || panel.hidden) return;
      panel.hidden = true;
      cursor = null;
      active = null;
      var back = lastTrigger;
      lastTrigger = null;
      if (back && typeof back.focus === "function") {
        try { back.focus(); } catch (error) { /* 触发按钮可能已重绘 */ }
      }
    }
    if (doc && typeof doc.addEventListener === "function") {
      doc.addEventListener("keydown", function (event) {
        if (!panel || panel.hidden) return;
        if (event && event.key === "Escape") {
          if (event.preventDefault) event.preventDefault();
          if (event.stopPropagation) event.stopPropagation();
          close();
        }
      }, true);
    }
    return {
      open: open, close: close, isOpen: function () { return Boolean(panel && !panel.hidden); },
      findNext: findNext, replaceCurrent: replaceCurrent, replaceAll: replaceAll,
      panel: function () { return panel; },
    };
  }
  global.JzoEditorFindReplace = {
    create: create, findMatches: core.findMatches, replaceLiteral: core.replaceLiteral,
  };
})(window);
