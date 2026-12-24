/**
 * ui_blueprint.js —— 「AI 选题」与「分组配题」两个顶部配置面板。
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
    var aiPanel = doc.getElementById("pgAiPanel");
    var blueprintPanel = doc.getElementById("pgBlueprintPanel");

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

    function renderAiPanel() {
      if (!aiPanel) return;
      var ai = state.ai;
      var modelNote = state.pandoc && state.pandoc.available === false ? "" : "";
      aiPanel.innerHTML = `
        <header class="pg-popover-head">
          <h2>AI 选题</h2>
          <div class="pg-popover-actions"><button type="button" class="pg-icon-btn" data-popover-close aria-label="关闭 AI 选题">×</button></div>
        </header>
        <p class="pg-help">在当前筛选范围内，让模型从候选题中挑选并加入题篮；复用「录题工作台 → AI 配置中心」的账号与任务模型，不额外配置密钥。AI 不可用时会明确提示，不影响手动选题。</p>
        <label class="pg-field pg-field-wide"><span>选题要求</span>
          <textarea class="pg-input pg-textarea" id="pgAiPrompt" maxlength="1000" placeholder="例如：函数专题，兼顾基础、迁移与综合应用，选择题 6 道、解答题 2 道">${esc(ai.prompt)}</textarea></label>
        <div class="pg-inline-row">
          <label class="pg-field"><span>新增题量</span>
            <input class="pg-input" id="pgAiLimit" type="number" min="1" max="30" step="1" value="${esc(ai.limit)}"></label>
          <button type="button" class="pg-btn pg-btn-primary" id="pgAiRun" ${ai.busy ? "disabled aria-busy=\"true\"" : ""}>${ai.busy ? "正在选题…" : "开始选题"}</button>
        </div>
        ${ai.error ? '<p class="pg-alert pg-alert-warn" role="alert">' + esc(ai.error) + "</p>" : ""}
        ${ai.analysis ? '<div class="pg-ai-result"><div class="pg-ai-result-head"><strong>选题依据</strong><button type="button" class="pg-link-btn" id="pgAiClear">收起</button></div><pre>' + esc(ai.analysis) + "</pre></div>" : ""}
        ${modelNote}`;
    }

    function chapterOptions(textbookId) {
      var chapters = state.catalog.chapters || [];
      var list = textbookId ? chapters.filter(function (item) {
        return String(item.textbook_id) === String(textbookId);
      }) : [];
      var byParent = {};
      list.forEach(function (item) {
        var key = item.parent_id == null ? 0 : item.parent_id;
        if (!byParent[key]) byParent[key] = [];
        byParent[key].push(item);
      });
      var out = [];
      function walk(parentId, depth) {
        (byParent[parentId] || []).forEach(function (item) {
          out.push({ value: item.id, label: (depth ? "　└ " : "") + item.name });
          if (depth < 2) walk(item.id, depth + 1);
        });
      }
      walk(0, 0);
      return out;
    }

    function pointOptions(chapterId) {
      var points = state.catalog.knowledge || [];
      if (!chapterId) return points.map(function (p) { return { value: p.code || p.name, label: p.name }; });
      var links = (state.catalog.chapter_knowledge || []).filter(function (row) {
        return String(row.chapter_id) === String(chapterId);
      });
      if (!links.length) return points.map(function (p) { return { value: p.code || p.name, label: p.name }; });
      var byId = {};
      points.forEach(function (p) { byId[p.id] = p; });
      return links.map(function (row) {
        var p = byId[row.point_id];
        return p ? { value: p.code || p.name, label: p.name } : null;
      }).filter(Boolean);
    }

    function renderBlueprintPanel() {
      if (!blueprintPanel) return;
      var bp = state.blueprint;
      var books = (state.catalog.textbooks || []).map(function (item) {
        return {
          value: item.id,
          label: (item.stage ? "[" + item.stage + "] " : "") + (item.version_name ? item.version_name + " · " : "") + item.name
        };
      });
      var types = (state.catalog.types && state.catalog.types.length) ? state.catalog.types : [
        { value: "single_choice", label: "单选题" }, { value: "multiple_choice", label: "多选题" },
        { value: "fill_blank", label: "填空题" }, { value: "solution", label: "解答题" }, { value: "proof", label: "证明题" }
      ];
      var diffs = (state.catalog.difficulties && state.catalog.difficulties.length) ? state.catalog.difficulties : [
        { value: "L1", label: "L1" }, { value: "L2", label: "L2" }, { value: "L3", label: "L3" },
        { value: "L4", label: "L4" }, { value: "L5", label: "L5" }
      ];
      var rowsHtml = "";
      (bp.rows || []).forEach(function (row, index) {
        rowsHtml += `<div class="pg-bp-row" data-bp-row="${index}">
          <div class="pg-bp-row-head"><strong>第 ${index + 1} 组</strong>
            <button type="button" class="pg-icon-btn" data-bp-remove="${index}" aria-label="删除第 ${index + 1} 组">×</button></div>
          <div class="pg-bp-fields">
            <label><span>册次</span><select class="pg-select" data-bp-field="textbook" data-bp-index="${index}">${optionList(books, row.textbook, "不限册次")}</select></label>
            <label><span>章节 / 小节</span><select class="pg-select" data-bp-field="chapter" data-bp-index="${index}">${optionList(chapterOptions(row.textbook), row.chapter, row.textbook ? "不限章节" : "先选册次")}</select></label>
            <label><span>知识点</span><select class="pg-select" data-bp-field="topic" data-bp-index="${index}">${optionList(pointOptions(row.chapter), row.topic, "不限知识点")}</select></label>
            <label><span>题型</span><select class="pg-select" data-bp-field="type" data-bp-index="${index}">${optionList(types, row.type, "不限题型")}</select></label>
            <label><span>难度</span><select class="pg-select" data-bp-field="difficulty" data-bp-index="${index}">${optionList(diffs, row.difficulty, "不限难度")}</select></label>
            <label><span>题量</span><input class="pg-input" type="number" min="1" max="30" step="1" data-bp-field="count" data-bp-index="${index}" value="${esc(row.count)}"></label>
          </div>
        </div>`;
      });
      var total = (bp.rows || []).reduce(function (sum, row) { return sum + (Number(row.count) || 0); }, 0);
      var reportHtml = "";
      if (bp.result) {
        reportHtml = '<div class="pg-bp-result"><strong>配题结果：共选出 ' + bp.result.totalSelected + " / " + bp.result.totalRequested + " 题</strong>"
          + '<table class="pg-mini-table"><thead><tr><th>组</th><th>请求</th><th>选出</th><th>缺额</th><th>候选</th></tr></thead><tbody>'
          + bp.result.rows.map(function (row) {
            return "<tr><td>第 " + row.index + " 组</td><td>" + row.requested + "</td><td>" + row.selected
              + "</td><td>" + row.shortfall + "</td><td>" + row.candidate_count + "</td></tr>";
          }).join("") + "</tbody></table></div>";
      }
      blueprintPanel.innerHTML = `
        <header class="pg-popover-head">
          <h2>分组配题</h2>
          <div class="pg-popover-actions"><button type="button" class="pg-icon-btn" data-popover-close aria-label="关闭分组配题">×</button></div>
        </header>
        <p class="pg-help">最多 10 组，每组 1–30 题，合计不超过 30 题。按组从题库规则检索，组间去重、按比例分配，不消耗 AI；同一道题只计入一组。</p>
        <div class="pg-bp-rows">${rowsHtml || '<p class="pg-help">还没有分组。点击下方「添加一组」开始。</p>'}</div>
        <div class="pg-inline-row">
          <button type="button" class="pg-btn" id="pgBpAdd" ${(bp.rows || []).length >= S.MAX_GROUPS ? "disabled" : ""}>+ 添加一组</button>
          <span class="pg-bp-total">合计：${total} / ${S.MAX_TOTAL_COUNT} 题</span>
          <button type="button" class="pg-btn pg-btn-primary" id="pgBpRun" ${bp.busy || !(bp.rows || []).length ? "disabled" : ""}>${bp.busy ? "正在配题…" : "开始分组配题"}</button>
        </div>
        ${bp.error ? '<p class="pg-alert pg-alert-warn" role="alert">' + esc(bp.error) + "</p>" : ""}
        ${reportHtml}`;
    }

    function render() {
      if (aiPanel) {
        aiPanel.hidden = state.ui.popover !== "ai";
        if (state.ui.popover === "ai") renderAiPanel();
      }
      if (blueprintPanel) {
        blueprintPanel.hidden = state.ui.popover !== "blueprint";
        if (state.ui.popover === "blueprint") renderBlueprintPanel();
      }
    }

    function bind() {
      if (aiPanel) {
        aiPanel.addEventListener("input", function (event) {
          var target = event.target;
          if (!target) return;
          if (target.id === "pgAiPrompt") state.ai.prompt = target.value.slice(0, 1000);
          if (target.id === "pgAiLimit") state.ai.limit = Math.max(1, Math.min(30, Math.round(Number(target.value) || 10)));
        });
        aiPanel.addEventListener("click", function (event) {
          var target = event.target;
          if (!target) return;
          if (target.closest("[data-popover-close]")) { ctx.closePopover(); return; }
          if (target.closest("#pgAiClear")) { store.clearAiAnalysis(); return; }
          if (target.closest("#pgAiRun")) store.runAiSelect();
        });
      }
      if (blueprintPanel) {
        blueprintPanel.addEventListener("change", function (event) {
          var target = event.target;
          if (!target) return;
          if (target.closest("[data-popover-close]")) { ctx.closePopover(); return; }
          var field = target.getAttribute("data-bp-field");
          var index = target.getAttribute("data-bp-index");
          if (field != null && index != null) {
            store.updateBlueprintRow(Number(index), field, target.value);
            renderBlueprintPanel();
          }
        });
        blueprintPanel.addEventListener("click", function (event) {
          var target = event.target;
          if (!target) return;
          if (target.closest("[data-popover-close]")) { ctx.closePopover(); return; }
          var remove = target.closest("[data-bp-remove]");
          if (remove) { store.removeBlueprintRow(Number(remove.getAttribute("data-bp-remove"))); return; }
          if (target.closest("#pgBpAdd")) { store.addBlueprintRow(); return; }
          if (target.closest("#pgBpRun")) store.runBlueprint();
        });
      }
    }

    return { render: render, bind: bind };
  }

  global.JzoPaperBlueprintUi = { create: create };
})(window);
