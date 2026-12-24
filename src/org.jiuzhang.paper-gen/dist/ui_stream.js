/**
 * ui_stream.js —— 左栏「题目资源」：全库分页题卡 / 已选题目（拖拽排序、分值、留白、改题文）。
 */
(function (global) {
  "use strict";

  function create(ctx) {
    var store = ctx.store;
    var state = store.state;
    var R = global.JzoPaperRender;
    var D = global.JzoPaperDefaults;
    var doc = global.document;
    var outer = doc.getElementById("pgLeft");
    var esc = R.escapeHtml;
    var dragState = null;

    function difficultyTag(diff) {
      var value = String(diff || "");
      var label = D.DIFFICULTY_NAMES[value] || value || "未标难度";
      return '<span class="pg-tag pg-tag-diff" data-diff="' + esc(value.charAt(0) || "L3") + '">' + esc(label) + "</span>";
    }

    function typeLabel(type) {
      return D.QUESTION_TYPE_NAMES[type] || "解答题";
    }

    function answerBlock(question) {
      if (!state.expandedAnswers[question.id]) return "";
      return '<div class="pg-card-answer" role="region" aria-label="答案与解析">'
        + R.answerHtml(question) + "</div>";
    }

    function bankCard(question) {
      var inCart = store.cartHas(question.id);
      var tags = R.questionTags(question);
      var source = R.sourceText(question);
      var moduleName = R.subjectModule(question);
      var expanded = Boolean(state.expandedAnswers[question.id]);
      return `<article class="pg-qcard${inCart ? " is-selected" : ""}" data-question-id="${esc(question.id)}">
        <header class="pg-qcard-head">
          <div class="pg-qcard-tags">
            <span class="pg-tag pg-tag-type">${esc(typeLabel(question.type))}</span>
            ${difficultyTag(question.difficulty)}
            ${moduleName ? '<span class="pg-tag">' + esc(moduleName) + "</span>" : ""}
            ${tags.map(function (tag) { return '<span class="pg-tag pg-tag-point">' + esc(tag) + "</span>"; }).join("")}
          </div>
          <div class="pg-qcard-actions">
            <button type="button" class="pg-btn pg-btn-mini" data-action="toggle-answer" aria-expanded="${expanded}">${expanded ? "收起答案" : "展开答案"}</button>
            ${inCart
              ? '<button type="button" class="pg-btn pg-btn-mini pg-btn-danger-ghost" data-action="remove">移除</button>'
              : '<button type="button" class="pg-btn pg-btn-mini pg-btn-primary" data-action="add">入篮</button>'}
          </div>
        </header>
        <div class="pg-qcard-stem">${R.summaryHtml(question)}</div>
        <div class="pg-qcard-meta">
          <span class="pg-qcard-id">${esc(question.id)}</span>
          ${source ? '<span class="pg-qcard-source" title="' + esc(source) + '">来源：' + esc(source) + "</span>" : ""}
        </div>
        ${answerBlock(question)}
      </article>`;
    }

    function spaceControl(item) {
      var cm = D.solutionSpaceFor(state.config, item);
      var lines = item.solution_space_lines;
      var custom = item.solution_space_cm != null || item.solution_space_lines != null;
      return '<div class="pg-space-control">'
        + '<span class="pg-space-label">留白</span>'
        + '<input type="number" class="pg-input pg-input-xs" min="0" max="30" step="0.5" data-field="space-cm" value="' + esc(lines != null ? (lines * D.SOLUTION_LINE_CM).toFixed(1) : Number(cm).toFixed(1)) + '" aria-label="本题留白厘米">'
        + '<span class="pg-unit">cm</span>'
        + '<input type="number" class="pg-input pg-input-xs" min="0" max="60" step="1" data-field="space-lines" value="' + esc(lines != null ? lines : "") + '" placeholder="行" aria-label="按行数留白，可空">'
        + '<span class="pg-unit">行</span>'
        + (custom ? '<button type="button" class="pg-link-btn" data-action="reset-space" title="恢复全卷默认留白">默认</button>' : "")
        + "</div>";
    }

    function selectedCard(entry) {
      var item = entry.item;
      var question = entry.question;
      var written = question.type === "solution" || question.type === "proof";
      var tags = R.questionTags(question);
      var expanded = Boolean(state.expandedAnswers[question.id]);
      return `<article class="pg-qcard pg-qcard-selected" draggable="true" data-question-id="${esc(question.id)}" data-qtype="${esc(question.type === "proof" ? "solution" : (question.type || "solution"))}">
        <header class="pg-qcard-head">
          <div class="pg-qcard-order">
            <span class="pg-drag-handle" title="按住拖拽排序" aria-hidden="true">⋮⋮</span>
            <strong>第 ${entry.number} 题</strong>
            <button type="button" class="pg-icon-btn" data-action="move-up" aria-label="上移本题" title="上移">↑</button>
            <button type="button" class="pg-icon-btn" data-action="move-down" aria-label="下移本题" title="下移">↓</button>
          </div>
          <div class="pg-qcard-actions">
            <button type="button" class="pg-btn pg-btn-mini" data-action="toggle-answer" aria-expanded="${expanded}">${expanded ? "收起答案" : "答案"}</button>
            <button type="button" class="pg-btn pg-btn-mini" data-action="edit-override">${item.content_override == null ? "改题文" : "改题文 · 已改"}</button>
            <button type="button" class="pg-btn pg-btn-mini pg-btn-danger-ghost" data-action="remove">移除</button>
          </div>
        </header>
        <div class="pg-qcard-tags">
          <span class="pg-tag pg-tag-type">${esc(typeLabel(question.type))}</span>
          ${difficultyTag(question.difficulty)}
          ${tags.map(function (tag) { return '<span class="pg-tag pg-tag-point">' + esc(tag) + "</span>"; }).join("")}
        </div>
        <div class="pg-qcard-stem">${item.content_override != null ? '<span class="pg-override-mark">本卷改文</span>' : ""}${R.summaryHtml(question, item.content_override)}</div>
        <div class="pg-qcard-controls">
          <label class="pg-score-control"><span>分值</span>
            <input type="number" class="pg-input pg-input-xs" min="0" max="100" step="1" data-field="score" value="${esc(item.score)}" aria-label="本题分值"><span>分</span></label>
          ${written ? spaceControl(item) : '<span class="pg-help-inline">客观题无留白</span>'}
        </div>
        ${answerBlock(question)}
      </article>`;
    }

    function pagination(tab, page, totalPages, total) {
      if (totalPages <= 1) return "";
      return `<nav class="pg-pager" aria-label="题目分页">
        <button type="button" class="pg-btn pg-btn-mini" data-page-action="prev" ${page <= 1 ? "disabled" : ""}>上一页</button>
        <span class="pg-pager-info">第 ${page} / ${totalPages} 页 · 共 ${total} 题</span>
        <button type="button" class="pg-btn pg-btn-mini" data-page-action="next" ${page >= totalPages ? "disabled" : ""}>下一页</button>
      </nav>`;
    }

    function renderAllTab() {
      var stream = state.stream;
      var html = '<div class="pg-stream-head"><div class="pg-tabs" role="tablist">'
        + '<button type="button" role="tab" class="pg-tab is-active" aria-selected="true" data-tab="all">全库题目'
        + (stream.total ? ' <span class="pg-badge">' + stream.total + "</span>" : "") + "</button>"
        + '<button type="button" role="tab" class="pg-tab" aria-selected="false" data-tab="selected">已选题目 <span class="pg-badge">' + state.cart.length + "</span></button>"
        + "</div></div>";
      if (stream.loading) {
        html += '<div class="pg-empty" role="status">正在加载题目…</div>';
        return html;
      }
      if (stream.error) {
        html += '<div class="pg-alert pg-alert-warn" role="alert"><span>' + esc(stream.error) + '</span>'
          + '<button type="button" class="pg-btn pg-btn-mini" data-page-action="retry">重新加载</button></div>';
        return html;
      }
      if (!stream.items.length) {
        html += '<div class="pg-empty">没有找到符合条件的题目。可放宽筛选条件或清空关键词。</div>';
        return html;
      }
      html += '<div class="pg-stream-list">' + stream.items.map(bankCard).join("") + "</div>";
      var totalPages = Math.max(1, Math.ceil((stream.total || 0) / stream.pageSize));
      html += pagination("all", stream.page, totalPages, stream.total || 0);
      return html;
    }

    function renderSelectedTab() {
      var html = '<div class="pg-stream-head"><div class="pg-tabs" role="tablist">'
        + '<button type="button" role="tab" class="pg-tab" aria-selected="false" data-tab="all">全库题目'
        + (state.stream.total ? ' <span class="pg-badge">' + state.stream.total + "</span>" : "") + "</button>"
        + '<button type="button" role="tab" class="pg-tab is-active" aria-selected="true" data-tab="selected">已选题目 <span class="pg-badge">' + state.cart.length + "</span></button>"
        + '</div><span class="pg-stream-hint">拖拽卡片调整同题型顺序；分值/留白修改即时同步卷面</span></div>';
      if (!state.cart.length) {
        html += '<div class="pg-empty">还没有选题。到「全库题目」点【入篮】，或在顶部用 AI 选题 / 分组配题批量加入。</div>';
        return html;
      }
      var sections = store.buildSections();
      var flat = [];
      sections.forEach(function (section) {
        section.items.forEach(function (entry, idx) {
          flat.push({ entry: entry, sectionTitle: idx === 0 ? section.header : "" });
        });
      });
      var pageSize = state.selectedPageSize;
      var totalPages = Math.max(1, Math.ceil(flat.length / pageSize));
      if (state.selectedPage > totalPages) state.selectedPage = totalPages;
      var start = (state.selectedPage - 1) * pageSize;
      var pageItems = flat.slice(start, start + pageSize);
      html += '<div class="pg-stream-list">';
      pageItems.forEach(function (row) {
        if (row.sectionTitle) {
          html += '<div class="pg-list-section-title"><span>' + esc(row.sectionTitle.split("\n")[0]) + "</span></div>";
        }
        html += selectedCard(row.entry);
      });
      html += "</div>" + pagination("selected", state.selectedPage, totalPages, flat.length);
      return html;
    }

    function render() {
      if (!outer) return;
      if (!state.ready && !state.config) {
        outer.innerHTML = '<div class="pg-empty" role="status">正在加载组卷工作台…</div>';
        return;
      }
      var tab = state.stream.tab === "selected" ? "selected" : "all";
      outer.innerHTML = tab === "selected" ? renderSelectedTab() : renderAllTab();
    }

    function openOverrideDialog(questionId) {
      var item = state.cart[store.cartIndex(questionId)];
      if (!item) return;
      var original = String(item.question.stem || "");
      ctx.modal.open({
        title: "改题文（仅本卷生效）",
        message: "只修改本试卷中的题文（content_override），不会改动题库原题；清空后确定可恢复原题文。",
        value: item.content_override != null ? item.content_override : original,
        multiline: true,
        placeholder: "支持 Markdown + LaTeX（$...$ / $$...$$）",
        confirmText: "保存本卷题文",
        wide: true,
        onConfirm: function (value) {
          var text = String(value || "");
          store.setOverride(questionId, text.trim() === original.trim() ? null : text);
        }
      });
    }

    function handleCardAction(action, card) {
      var questionId = card.getAttribute("data-question-id");
      if (!questionId) return;
      if (action === "toggle-answer") { store.toggleAnswer(questionId); return; }
      if (action === "add") {
        var fromBank = (state.stream.items || []).filter(function (q) { return q.id === questionId; })[0];
        if (fromBank) store.addQuestion(fromBank);
        return;
      }
      if (action === "remove") { store.removeQuestion(questionId); return; }
      if (action === "edit-override") { openOverrideDialog(questionId); return; }
      if (action === "reset-space") { store.resetQuestionSpace(questionId); return; }
      if (action === "move-up") { store.moveQuestionWithinType(questionId, "up"); return; }
      if (action === "move-down") { store.moveQuestionWithinType(questionId, "down"); }
    }

    function bind() {
      if (!outer) return;
      outer.addEventListener("click", function (event) {
        var target = event.target;
        if (!target) return;
        var tab = target.closest("[data-tab]");
        if (tab) {
          state.stream.tab = tab.getAttribute("data-tab");
          render();
          return;
        }
        var pageBtn = target.closest("[data-page-action]");
        if (pageBtn) {
          var action = pageBtn.getAttribute("data-page-action");
          if (action === "retry") { store.loadBankPage(state.stream.page || 1); return; }
          if (state.stream.tab === "selected") {
            if (action === "prev") state.selectedPage = Math.max(1, state.selectedPage - 1);
            if (action === "next") state.selectedPage += 1;
            render();
          } else {
            var totalPages = Math.max(1, Math.ceil((state.stream.total || 0) / state.stream.pageSize));
            var nextPage = state.stream.page + (action === "prev" ? -1 : 1);
            nextPage = Math.max(1, Math.min(totalPages, nextPage));
            store.loadBankPage(nextPage);
          }
          return;
        }
        var actionEl = target.closest("[data-action]");
        var card = target.closest("[data-question-id]");
        if (actionEl && card) handleCardAction(actionEl.getAttribute("data-action"), card);
      });
      outer.addEventListener("change", function (event) {
        var target = event.target;
        if (!target) return;
        var field = target.getAttribute("data-field");
        var card = target.closest("[data-question-id]");
        if (!field || !card) return;
        var questionId = card.getAttribute("data-question-id");
        if (field === "score") store.setScore(questionId, target.value);
        else if (field === "space-cm") store.setSpaceCm(questionId, target.value);
        else if (field === "space-lines") {
          if (target.value === "") store.resetQuestionSpace(questionId);
          else store.setSpaceLines(questionId, target.value);
        }
      });
      outer.addEventListener("dragstart", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-qcard-selected") : null;
        if (!card) return;
        dragState = { id: card.getAttribute("data-question-id"), qtype: card.getAttribute("data-qtype") };
        try {
          event.dataTransfer.effectAllowed = "move";
          event.dataTransfer.setData("text/plain", dragState.id);
        } catch (error) { /* 老浏览器 */ }
        card.classList.add("is-dragging");
      });
      outer.addEventListener("dragover", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-qcard-selected") : null;
        if (!card || !dragState) return;
        event.preventDefault();
        card.classList.add("is-drag-over");
      });
      outer.addEventListener("dragleave", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-qcard-selected") : null;
        if (card) card.classList.remove("is-drag-over");
      });
      outer.addEventListener("dragend", function () {
        dragState = null;
        outer.querySelectorAll(".is-dragging, .is-drag-over").forEach(function (node) {
          node.classList.remove("is-dragging", "is-drag-over");
        });
      });
      outer.addEventListener("drop", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-qcard-selected") : null;
        if (!card || !dragState) return;
        event.preventDefault();
        card.classList.remove("is-drag-over");
        var targetId = card.getAttribute("data-question-id");
        var targetType = card.getAttribute("data-qtype");
        if (!targetId || targetId === dragState.id) return;
        if (targetType !== dragState.qtype) {
          ctx.toast("跨题型顺序请用卷面大题头部的上移 / 下移调整");
          return;
        }
        var sourceItem = state.cart[store.cartIndex(dragState.id)];
        var targetItem = state.cart[store.cartIndex(targetId)];
        if (!sourceItem || !targetItem) return;
        var rect = card.getBoundingClientRect();
        var after = event.clientY > rect.top + rect.height / 2;
        store.reorderQuestion(dragState.id, targetId, after);
        dragState = null;
      });
    }

    return { render: render, bind: bind };
  }

  global.JzoPaperStream = { create: create };
})(window);
