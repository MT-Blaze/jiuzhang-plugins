/**
 * ui_filter.js —— 顶部栏、筛选弹层、已选条件小标签与「试卷信息」弹层。
 */
(function (global) {
  "use strict";

  function create(ctx) {
    var store = ctx.store;
    var state = store.state;
    var R = global.JzoPaperRender;
    var S = global.JzoPaperSelection;
    var D = global.JzoPaperDefaults;
    var doc = global.document;
    var esc = R.escapeHtml;

    var searchInput = doc.getElementById("pgSearchInput");
    var chipsEl = doc.getElementById("pgChips");
    var filterPanel = doc.getElementById("pgFilterPanel");
    var metaPanel = doc.getElementById("pgMetaPanel");
    var popovers = doc.getElementById("pgPopovers");
    var keywordTimer = 0;

    function openPopover(name) {
      state.ui.popover = state.ui.popover === name ? "" : name;
      if (ctx.rerender) ctx.rerender("all"); else render();
    }

    function closePopover() {
      if (!state.ui.popover) return;
      state.ui.popover = "";
      if (ctx.rerender) ctx.rerender("all"); else render();
    }

    function chapterList(textbookId) {
      var chapters = state.catalog.chapters || [];
      var filtered = textbookId ? chapters.filter(function (item) {
        return String(item.textbook_id) === String(textbookId);
      }) : [];
      var byParent = {};
      filtered.forEach(function (item) {
        var key = item.parent_id == null ? 0 : item.parent_id;
        if (!byParent[key]) byParent[key] = [];
        byParent[key].push(item);
      });
      var out = [];
      function walk(parentId, depth) {
        (byParent[parentId] || []).forEach(function (item) {
          out.push({ id: item.id, label: (depth ? "　" : "") + (depth ? "└ " : "") + item.name });
          if (depth < 2) walk(item.id, depth + 1);
        });
      }
      walk(0, 0);
      return out;
    }

    function chapterPoints(chapterId) {
      var links = (state.catalog.chapter_knowledge || []).filter(function (row) {
        return String(row.chapter_id) === String(chapterId);
      });
      var points = state.catalog.knowledge || [];
      var byId = {};
      points.forEach(function (p) { byId[p.id] = p; });
      return links.map(function (row) {
        var p = byId[row.point_id];
        return p ? p : null;
      }).filter(Boolean);
    }

    function optionList(items, selected, placeholder) {
      var html = '<option value="">' + esc(placeholder || "全部") + "</option>";
      (items || []).forEach(function (item) {
        var value = item.value != null ? item.value : item.id;
        var label = item.label != null ? item.label : item.name;
        html += '<option value="' + esc(value) + '"' + (String(selected) === String(value) ? " selected" : "")
          + ">" + esc(label) + "</option>";
      });
      return html;
    }

    function renderChips() {
      if (!chipsEl) return;
      var chips = S.filterSummary(state.filters, state.catalog);
      if (!chips.length) {
        chipsEl.hidden = true;
        chipsEl.innerHTML = "";
        return;
      }
      chipsEl.hidden = false;
      var html = '<span class="pg-chips-label">已选条件</span>';
      chips.forEach(function (chip) {
        html += '<button type="button" class="pg-chip" data-chip-key="' + esc(chip.key) + '" title="点击移除">'
          + esc(chip.label) + "：" + esc(chip.value) + ' <span aria-hidden="true">×</span></button>';
      });
      html += '<button type="button" class="pg-chip pg-chip-clear" data-chip-key="__all">清除全部</button>';
      chipsEl.innerHTML = html;
    }

    function renderFilterPanel() {
      if (!filterPanel) return;
      var f = state.filters;
      var books = (state.catalog.textbooks || []).map(function (item) {
        var label = (item.stage ? "[" + item.stage + "] " : "")
          + (item.version_name ? item.version_name + " · " : "") + (item.name || item.volume_name || "");
        return { value: item.id, label: label };
      });
      var chapters = chapterList(f.textbook);
      var points = f.chapter ? chapterPoints(f.chapter) : [];
      var types = (state.catalog.types && state.catalog.types.length) ? state.catalog.types : [
        { value: "single_choice", label: "单选题" }, { value: "multiple_choice", label: "多选题" },
        { value: "fill_blank", label: "填空题" }, { value: "solution", label: "解答题" }, { value: "proof", label: "证明题" }
      ];
      var diffs = (state.catalog.difficulties && state.catalog.difficulties.length) ? state.catalog.difficulties : [
        { value: "L1", label: "L1 概念理解" }, { value: "L2", label: "L2 规范熟练" },
        { value: "L3", label: "L3 性质应用" }, { value: "L4", label: "L4 综合迁移" }, { value: "L5", label: "L5 融合创新" }
      ];
      var grades = (state.catalog.grades || []).map(function (item) { return { value: item.value, label: item.label }; });
      var modules = (state.catalog.modules || []).map(function (item) { return { value: item.name, label: item.name }; });
      var rulesHtml = "";
      (f.rules || []).forEach(function (rule, index) {
        var fields = S.RULE_FIELDS.map(function (field) {
          return '<option value="' + field.value + '"' + (rule.field === field.value ? " selected" : "") + ">" + esc(field.label) + "</option>";
        }).join("");
        rulesHtml += '<div class="pg-rule-row" data-rule-index="' + index + '">'
          + '<select class="pg-select" data-rule-field="' + index + '" aria-label="条件字段">' + fields + "</select>"
          + '<select class="pg-select" data-rule-op="' + index + '" aria-label="包含或不包含">'
          + '<option value="include"' + (rule.operator !== "exclude" ? " selected" : "") + ">包含</option>"
          + '<option value="exclude"' + (rule.operator === "exclude" ? " selected" : "") + ">不包含</option></select>"
          + '<input class="pg-input pg-rule-input" data-rule-keyword="' + index + '" type="text" maxlength="100" value="'
          + esc(rule.keyword) + '" placeholder="输入关键词后回车或失焦生效">'
          + '<button type="button" class="pg-icon-btn" data-rule-remove="' + index + '" aria-label="移除这条条件">×</button>'
          + "</div>";
      });
      var pointOptions = (state.catalog.knowledge || []).map(function (point) {
        return '<option value="' + esc(point.code || point.name) + '">' + esc(point.name) + "</option>";
      }).join("");
      filterPanel.innerHTML = `
        <header class="pg-popover-head">
          <h2>筛选试题</h2>
          <div class="pg-popover-actions">
            <button type="button" class="pg-link-btn" data-filter-action="clear">清除筛选</button>
            <button type="button" class="pg-icon-btn" data-popover-close aria-label="关闭筛选">×</button>
          </div>
        </header>
        <div class="pg-filter-grid">
          <label class="pg-field"><span>教材册次 / 学段</span>
            <select class="pg-select" data-filter="textbook">${optionList(books, f.textbook, "全部册次")}</select></label>
          <label class="pg-field"><span>章节</span>
            <select class="pg-select" data-filter="chapter" ${f.textbook ? "" : "disabled"}>${optionList(chapters, f.chapter, f.textbook ? "全部章节" : "先选教材册次")}</select></label>
          <label class="pg-field"><span>知识点（章节下）</span>
            <select class="pg-select" data-filter="topicChapter" ${f.chapter ? "" : "disabled"}>${optionList(points.map(function (p) {
              return { value: p.code || p.name, label: p.name };
            }), f.topic, f.chapter ? "全部知识点" : "先选章节")}</select></label>
          <label class="pg-field"><span>知识点选择器（全部考点）</span>
            <input class="pg-input" id="pgKnowledgePicker" list="pgKnowledgeOptions" data-filter-topic-picker
              value="${esc(f.topic)}" placeholder="输入名称或编码，任一关联命中即算">
            <datalist id="pgKnowledgeOptions">${pointOptions}</datalist></label>
          <label class="pg-field"><span>题型</span>
            <select class="pg-select" data-filter="type">${optionList(types, f.type, "全部题型")}</select></label>
          <label class="pg-field"><span>难度</span>
            <select class="pg-select" data-filter="difficulty">${optionList(diffs, f.difficulty, "全部难度")}</select></label>
          <label class="pg-field"><span>年级</span>
            <select class="pg-select" data-filter="grade">${optionList(grades, f.grade, "全部年级")}</select></label>
          <label class="pg-field"><span>模块</span>
            <select class="pg-select" data-filter="module">${optionList(modules, f.module, "全部模块")}</select></label>
        </div>
        <section class="pg-rules">
          <div class="pg-rules-head"><strong>多条关键词条件（最多 8 条）</strong>
            <button type="button" class="pg-btn pg-btn-mini" data-filter-action="add-rule">+ 添加条件</button></div>
          <div class="pg-rules-list">${rulesHtml || '<p class="pg-help">暂无关键词条件。可分别限定题干、答案、解析、来源、标签的包含或不包含。</p>'}</div>
        </section>`;
    }

    function renderMetaPanel() {
      if (!metaPanel) return;
      var c = state.config;
      var typeOptions = D.PAPER_TYPES.map(function (type) {
        var labels = { exam_19: "高考试卷（19题，含答题卡）", exam: "常规试卷", quiz: "小测", practice: "练习题" };
        return '<option value="' + type + '"' + (c.paper_type === type ? " selected" : "") + ">" + labels[type] + "</option>";
      }).join("");
      metaPanel.innerHTML = `
        <header class="pg-popover-head">
          <h2>试卷信息</h2>
          <div class="pg-popover-actions">
            <button type="button" class="pg-icon-btn" data-popover-close aria-label="关闭试卷信息">×</button>
          </div>
        </header>
        <div class="pg-filter-grid">
          <label class="pg-field pg-field-wide"><span>主标题</span>
            <input class="pg-input" id="pgMetaTitle" type="text" maxlength="120" data-meta="title" value="${esc(c.title)}" placeholder="例如：2026 年高中数学模拟考试"></label>
          <label class="pg-field pg-field-wide"><span>副标题 / 备注</span>
            <input class="pg-input" id="pgMetaSubtitle" type="text" maxlength="120" data-meta="subtitle" value="${esc(c.subtitle)}" placeholder="例如：第一单元 集合与函数"></label>
          <label class="pg-field"><span>试卷模板（版式）</span>
            <select class="pg-select" data-meta="paper_type">${typeOptions}</select></label>
          <label class="pg-field"><span>答案导出方式</span>
            <select class="pg-select" data-meta="answer_mode">
              <option value="with_questions"${c.answer.mode !== "answers_only" ? " selected" : ""}>题目＋答案</option>
              <option value="answers_only"${c.answer.mode === "answers_only" ? " selected" : ""}>单独答案</option>
            </select></label>
          <label class="pg-field"><span>集中答案附在学生版卷末</span>
            <label class="pg-check"><input type="checkbox" data-meta="append_answers"${c.answer.append_to_paper ? " checked" : ""}> 导出学生版时在卷末附「参考答案与解析」</label></label>
          <label class="pg-field"><span>默认输出看式</span>
            <select class="pg-select" data-meta="default_mode">
              <option value="student"${c.output.default_mode === "student" ? " selected" : ""}>学生版</option>
              <option value="explain"${c.output.default_mode === "explain" ? " selected" : ""}>解析版</option>
              <option value="inplace"${c.output.default_mode === "inplace" ? " selected" : ""}>答案原位版</option>
              <option value="answers"${c.output.default_mode === "answers" ? " selected" : ""}>集中答案版</option>
              <option value="sheet"${c.output.default_mode === "sheet" ? " selected" : ""}>答题卡</option>
            </select></label>
          <label class="pg-field"><span>解答题默认留白（cm）</span>
            <input class="pg-input" type="number" min="0" max="30" step="0.5" data-meta="solution_space_default" value="${esc(c.components.answer_area.solution_space_cm)}"></label>
          <label class="pg-field"><span>卷头选项</span>
            <label class="pg-check"><input type="checkbox" data-meta="show_secret"${c.components.cover.show_secret ? " checked" : ""}> 绝密★启用前</label>
            <label class="pg-check"><input type="checkbox" data-meta="show_notice"${c.components.notice.enabled ? " checked" : ""}> 注意事项</label></label>
        </div>
        <p class="pg-help">完整组件勾选、字体字号、页边距、页眉页脚、答题卡与模板管理在右侧辅助栏。DOM 卷面只近似呈现排版，字体与分页以成品预览为准。</p>`;
    }

    function render() {
      if (searchInput && doc.activeElement !== searchInput) searchInput.value = state.filters.keyword || "";
      var buttons = doc.querySelectorAll("[data-popover-toggle]");
      buttons.forEach(function (button) {
        var name = button.getAttribute("data-popover-toggle");
        var open = state.ui.popover === name;
        button.setAttribute("aria-expanded", open ? "true" : "false");
        button.classList.toggle("is-active", open);
      });
      if (popovers) popovers.hidden = !state.ui.popover;
      if (filterPanel) {
        filterPanel.hidden = state.ui.popover !== "filter";
        if (state.ui.popover === "filter") renderFilterPanel();
      }
      if (metaPanel) {
        metaPanel.hidden = state.ui.popover !== "meta";
        if (state.ui.popover === "meta") renderMetaPanel();
      }
      renderChips();
    }

    function handleFilterAction(action) {
      if (action === "clear") { store.clearFilters(); closePopover(); }
      else if (action === "add-rule") { store.addRule(); renderFilterPanel(); }
      else if (action === "add-block") { store.addRule(); renderFilterPanel(); }
    }

    function bind() {
      doc.querySelectorAll("[data-popover-toggle]").forEach(function (button) {
        button.addEventListener("click", function () {
          openPopover(button.getAttribute("data-popover-toggle"));
        });
      });
      doc.addEventListener("click", function (event) {
        if (!state.ui.popover) return;
        var target = event.target;
        if (!target) return;
        // 点击面板内按钮可能先触发重绘，把原目标从 DOM 摘掉；此时 composedPath 仍在，
        // 不能把「已摘除的节点」误判为点击了外部而关闭弹层。
        if (target.closest && !doc.body.contains(target)) return;
        if (target.closest && (target.closest("#pgPopovers") || target.closest("[data-popover-toggle]"))) return;
        closePopover();
      });
      if (searchInput) {
        searchInput.addEventListener("input", function () {
          window.clearTimeout(keywordTimer);
          keywordTimer = window.setTimeout(function () {
            store.setKeyword(searchInput.value);
            state.stream.page = 1;
            store.loadBankPage(1);
            renderChips();
          }, 320);
        });
        searchInput.addEventListener("keydown", function (event) {
          if (event.key !== "Enter" || event.isComposing) return;
          window.clearTimeout(keywordTimer);
          store.setKeyword(searchInput.value);
          store.loadBankPage(1);
          renderChips();
        });
      }
      if (chipsEl) {
        chipsEl.addEventListener("click", function (event) {
          var button = event.target.closest ? event.target.closest("[data-chip-key]") : null;
          if (!button) return;
          var key = button.getAttribute("data-chip-key");
          if (key === "__all") { store.clearFilters(); return; }
          if (key.indexOf("rule:") === 0) {
            store.removeRule(Number(key.slice(5)));
            return;
          }
          if (key === "keyword") { if (searchInput) searchInput.value = ""; }
          state.filters[key] = "";
          if (key === "textbook") { state.filters.chapter = ""; state.filters.topic = ""; }
          if (key === "chapter") state.filters.topic = "";
          state.stream.page = 1;
          store.loadBankPage(1);
          render();
        });
      }
      if (filterPanel) {
        filterPanel.addEventListener("change", function (event) {
          var target = event.target;
          if (!target) return;
          if (target.getAttribute("data-popover-close") != null) return;
          var key = target.getAttribute("data-filter");
          if (key === "topicChapter") {
            store.setFilter("topic", target.value, true);
            return;
          }
          if (key === "textbook" || key === "chapter" || key === "type" || key === "difficulty" || key === "grade" || key === "module") {
            store.setFilter(key, target.value, true);
            renderFilterPanel();
            return;
          }
          var topicPicker = target.getAttribute("data-filter-topic-picker");
          if (topicPicker != null) {
            store.setFilter("topic", target.value.trim(), true);
            return;
          }
          var ruleField = target.getAttribute("data-rule-field");
          if (ruleField != null) { store.setRule(Number(ruleField), { field: target.value }); return; }
          var ruleOp = target.getAttribute("data-rule-op");
          if (ruleOp != null) { store.setRule(Number(ruleOp), { operator: target.value }); return; }
        });
        filterPanel.addEventListener("keydown", function (event) {
          var target = event.target;
          if (!target || event.key !== "Enter" || event.isComposing) return;
          var topicPicker = target.getAttribute("data-filter-topic-picker");
          if (topicPicker != null) {
            event.preventDefault();
            store.setFilter("topic", target.value.trim(), true);
            return;
          }
          var ruleKeyword = target.getAttribute("data-rule-keyword");
          if (ruleKeyword != null) {
            event.preventDefault();
            store.setRule(Number(ruleKeyword), { keyword: target.value.trim() });
            renderFilterPanel();
          }
        });
        filterPanel.addEventListener("focusout", function (event) {
          var target = event.target;
          if (!target) return;
          var ruleKeyword = target.getAttribute("data-rule-keyword");
          if (ruleKeyword != null) {
            var index = Number(ruleKeyword);
            var row = state.filters.rules[index];
            if (row && row.keyword !== target.value.trim()) {
              store.setRule(index, { keyword: target.value.trim() });
            }
          }
        });
        filterPanel.addEventListener("click", function (event) {
          var target = event.target;
          if (!target) return;
          if (target.closest("[data-popover-close]")) { closePopover(); return; }
          var action = target.closest("[data-filter-action]");
          if (action) { handleFilterAction(action.getAttribute("data-filter-action")); return; }
          var removeRule = target.closest("[data-rule-remove]");
          if (removeRule) {
            store.removeRule(Number(removeRule.getAttribute("data-rule-remove")));
            renderFilterPanel();
          }
        });
      }
      if (metaPanel) {
        metaPanel.addEventListener("input", function (event) {
          var target = event.target;
          if (!target) return;
          var key = target.getAttribute("data-meta");
          if (key === "title" || key === "subtitle") {
            state.config[key] = target.value.slice(0, 120);
            store.queueConfigSave(450, state.ui.slot);
            if (ctx.rerender) ctx.rerender("sheet");
          }
        });
        metaPanel.addEventListener("change", function (event) {
          var target = event.target;
          if (!target) return;
          if (target.closest("[data-popover-close]")) { closePopover(); return; }
          var key = target.getAttribute("data-meta");
          if (!key) return;
          var c = state.config;
          if (key === "title" || key === "subtitle") { c[key] = target.value.slice(0, 120); }
          else if (key === "paper_type") { c.paper_type = target.value; }
          else if (key === "answer_mode") { c.answer.mode = target.value === "answers_only" ? "answers_only" : "with_questions"; }
          else if (key === "append_answers") { c.answer.append_to_paper = target.checked; }
          else if (key === "default_mode") { c.output.default_mode = target.value; state.ui.outputMode = target.value; }
          else if (key === "solution_space_default") { c.components.answer_area.solution_space_cm = D.clampNumber(target.value, 0, 30, 7, 1); }
          else if (key === "show_secret") { c.components.cover.show_secret = target.checked; }
          else if (key === "show_notice") { c.components.notice.enabled = target.checked; }
          store.touchConfig({ syncOutput: true, source: state.ui.slot });
          renderMetaPanel();
        });
        metaPanel.addEventListener("click", function (event) {
          if (event.target && event.target.closest("[data-popover-close]")) closePopover();
        });
      }
    }

    return { render: render, bind: bind, closePopover: closePopover };
  }

  global.JzoPaperFilter = { create: create };
})(window);
