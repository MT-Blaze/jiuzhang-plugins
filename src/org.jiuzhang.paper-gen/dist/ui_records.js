/**
 * ui_records.js —— 组卷插件内二级页面「试卷记录」：搜索、类型筛选、排序、载入、删除、直接导出。
 */
(function (global) {
  "use strict";

  function create(ctx) {
    var store = ctx.store;
    var state = store.state;
    var R = global.JzoPaperRender;
    var doc = global.document;
    var page = doc.getElementById("pgRecords");
    var esc = R.escapeHtml;
    var built = false;

    var TYPE_LABELS = { exam_19: "高考试卷（19题）", exam: "常规试卷", quiz: "小测", practice: "练习题" };

    function buildSkeleton() {
      if (!page || built) return;
      built = true;
      page.innerHTML = `
        <header class="pg-records-head">
          <div>
            <h2>试卷记录</h2>
            <p class="pg-help">按标题查找试卷，继续编辑或直接导出；删除记录不会影响题库题目。</p>
          </div>
          <div class="pg-records-head-actions">
            <button type="button" class="pg-btn" data-records-action="back">返回组卷工作台</button>
            <button type="button" class="pg-btn" data-records-action="refresh">刷新记录</button>
          </div>
        </header>
        <div class="pg-records-overview">
          <span class="pg-records-count">已保存 <strong id="pgRecordsTotal">0</strong> 份</span>
          <span class="pg-help">记录保存在当前工作区；载入后可继续调整题序、分值、留白与模板参数。</span>
        </div>
        <div class="pg-records-filters">
          <input id="pgRecordsSearch" class="pg-input" type="search" placeholder="输入试卷标题或备注搜索" aria-label="搜索试卷记录">
          <select id="pgRecordsType" class="pg-select" aria-label="按类型筛选">
            <option value="">全部类型</option>
            <option value="exam_19">高考试卷（19题）</option>
            <option value="exam">常规试卷</option>
            <option value="quiz">小测</option>
            <option value="practice">练习题</option>
          </select>
          <select id="pgRecordsSort" class="pg-select" aria-label="排序方式">
            <option value="newest">最近保存</option>
            <option value="oldest">最早保存</option>
            <option value="title">按标题</option>
          </select>
          <span id="pgRecordsResultCount" class="pg-help" role="status"></span>
        </div>
        <div id="pgRecordsList" class="pg-records-list"></div>`;
      page.addEventListener("click", function (event) {
        var target = event.target;
        if (!target) return;
        var action = target.closest("[data-records-action]");
        if (action) {
          var name = action.getAttribute("data-records-action");
          if (name === "back") ctx.showWorkspace();
          else if (name === "refresh") store.loadRecords();
          return;
        }
        var card = target.closest("[data-record-id]");
        if (!card) return;
        var id = card.getAttribute("data-record-id");
        var loadBtn = target.closest("[data-record-load]");
        if (loadBtn) { store.openRecord(id); return; }
        var delBtn = target.closest("[data-record-delete]");
        if (delBtn) {
          ctx.modal.open({
            title: "删除试卷记录",
            message: "确定删除这份试卷记录吗？只删除记录本身，不会改动题库题目，也不可恢复。",
            confirmText: "删除记录",
            danger: true,
            input: false,
            onConfirm: function () { store.deleteRecord(id); }
          });
          return;
        }
        var exportBtn = target.closest("[data-record-export]");
        if (exportBtn) store.exportRecord(id, exportBtn.getAttribute("data-record-export"));
      });
      page.addEventListener("input", function (event) {
        if (event.target && event.target.id === "pgRecordsSearch") {
          state.records.search = event.target.value.slice(0, 100);
          renderList();
        }
      });
      page.addEventListener("change", function (event) {
        if (!event.target) return;
        if (event.target.id === "pgRecordsType") {
          state.records.type = event.target.value;
          renderList();
        } else if (event.target.id === "pgRecordsSort") {
          state.records.sort = event.target.value;
          renderList();
        }
      });
    }

    function filteredItems() {
      var rows = (state.records.items || []).slice();
      var search = String(state.records.search || "").trim().toLowerCase();
      if (search) {
        rows = rows.filter(function (row) {
          return String(row.title || "").toLowerCase().indexOf(search) >= 0
            || String(row.subtitle || "").toLowerCase().indexOf(search) >= 0;
        });
      }
      if (state.records.type) {
        rows = rows.filter(function (row) { return row.paper_type === state.records.type; });
      }
      if (state.records.sort === "oldest") {
        rows.sort(function (a, b) { return String(a.updated_at).localeCompare(String(b.updated_at)); });
      } else if (state.records.sort === "title") {
        rows.sort(function (a, b) { return String(a.title).localeCompare(String(b.title), "zh-CN"); });
      } else {
        rows.sort(function (a, b) { return String(b.updated_at).localeCompare(String(a.updated_at)); });
      }
      return rows;
    }

    function renderList() {
      var listEl = doc.getElementById("pgRecordsList");
      if (!listEl) return;
      var totalEl = doc.getElementById("pgRecordsTotal");
      if (totalEl) totalEl.textContent = String((state.records.items || []).length);
      var resultEl = doc.getElementById("pgRecordsResultCount");
      var rows = filteredItems();
      if (resultEl) resultEl.textContent = "筛选结果 " + rows.length + " 份";
      if (state.records.loading) {
        listEl.innerHTML = '<div class="pg-empty" role="status">正在读取试卷记录…</div>';
        return;
      }
      if (state.records.error) {
        listEl.innerHTML = '<div class="pg-alert pg-alert-warn" role="alert">' + esc(state.records.error)
          + ' <button type="button" class="pg-btn pg-btn-mini" data-records-action="refresh">重试</button></div>';
        return;
      }
      if (!rows.length) {
        listEl.innerHTML = '<div class="pg-empty">' + ((state.records.items || []).length ? "没有匹配的试卷记录。" : "还没有保存过试卷。回到工作台点击【保存试卷】即可留下记录。") + "</div>";
        return;
      }
      var busy = state.ui.exporting;
      listEl.innerHTML = rows.map(function (row) {
        var typeLabel = TYPE_LABELS[row.paper_type] || row.paper_type || "试卷";
        return `<article class="pg-record-card" data-record-id="${esc(row.id)}">
          <div class="pg-record-main">
            <h3>${esc(row.title || "未命名试卷")}</h3>
            ${row.subtitle ? '<p class="pg-record-sub">' + esc(row.subtitle) + "</p>" : ""}
            <div class="pg-record-meta">
              <span class="pg-tag pg-tag-type">${esc(typeLabel)}</span>
              <span>${esc(row.question_count || 0)} 题</span>
              <span>满分 ${esc(row.total_score || 0)} 分</span>
              <span>保存于 ${esc(String(row.updated_at || "").replace("T", " ").slice(0, 16))}</span>
              ${state.currentRecordId === row.id ? '<span class="pg-tag pg-tag-current">当前编辑</span>' : ""}
            </div>
          </div>
          <div class="pg-record-actions">
            <button type="button" class="pg-btn pg-btn-primary pg-btn-mini" data-record-load>载入继续编</button>
            <button type="button" class="pg-btn pg-btn-mini" data-record-export="student_pdf" ${busy ? "disabled" : ""}>导出学生版 PDF</button>
            <button type="button" class="pg-btn pg-btn-mini" data-record-export="explain_pdf" ${busy ? "disabled" : ""}>导出解析版 PDF</button>
            <button type="button" class="pg-btn pg-btn-mini pg-btn-danger-ghost" data-record-delete>删除</button>
          </div>
        </article>`;
      }).join("");
    }

    function render() {
      if (!page) return;
      page.hidden = !state.ui.recordsOpen;
      if (!state.ui.recordsOpen) return;
      buildSkeleton();
      var searchEl = doc.getElementById("pgRecordsSearch");
      if (searchEl && doc.activeElement !== searchEl) searchEl.value = state.records.search || "";
      var typeEl = doc.getElementById("pgRecordsType");
      if (typeEl) typeEl.value = state.records.type || "";
      var sortEl = doc.getElementById("pgRecordsSort");
      if (sortEl) sortEl.value = state.records.sort || "newest";
      renderList();
    }

    function bind() {
      if (!page) return;
      if (!state.ui.recordsOpen && !built) render();
    }

    return { render: render, bind: bind };
  }

  global.JzoPaperRecordsUi = { create: create };
})(window);
