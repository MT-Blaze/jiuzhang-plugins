/**
 * 讲题台 · 首页 / 空状态（org.jiuzhang.lecture / ui_home.js）。
 *
 * 没有会话时给老师三条入口：题目 ID 清单、题库搜索选题、最近讲题会话。
 * 只负责界面与事件上报；联网式宿主调用一律由 plugin.js 经 Host API 发起，
 * 本模块不触碰窗口外面，也不发任何请求。
 */
(function (global) {
  "use strict";

  function create(ctx) {
    var container = ctx.container;
    var core = global.JzoLectureCore;
    var refs = {};
    var shellBuilt = false;
    var searchBusy = false;

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined && text !== null) node.textContent = String(text);
      return node;
    }

    function buildShell() {
      container.textContent = "";
      var wrap = el("div", "lc-home-wrap");

      var head = el("header", "lc-home-head");
      var mark = el("div", "lc-brand-mark", "讲");
      mark.setAttribute("aria-hidden", "true");
      var titles = el("div", "lc-home-titles");
      titles.appendChild(el("h1", "lc-home-title", "讲题台"));
      titles.appendChild(el("p", "lc-home-sub", "按讲题清单逐题讲解 · 公式本地渲染 · 手写批注按题保存"));
      head.appendChild(mark);
      head.appendChild(titles);
      wrap.appendChild(head);

      refs.storageNote = el("p", "lc-note", "当前未连接工作区存储（宿主可能需重启以加载新路由），会话与批注只保留在本页内存。");
      refs.storageNote.hidden = true;
      wrap.appendChild(refs.storageNote);

      var grid = el("div", "lc-home-grid");

      // 1) 题目 ID
      var idsCard = el("section", "lc-card lc-card-ids");
      idsCard.appendChild(el("h2", "lc-card-title", "按题目 ID 开始"));
      idsCard.appendChild(el("p", "lc-hint", "粘贴一个或多个 q_ 开头的题目 id，空格、逗号或换行分隔。"));
      refs.idsInput = document.createElement("textarea");
      refs.idsInput.id = "lcIdsInput";
      refs.idsInput.className = "lc-textarea";
      refs.idsInput.rows = 3;
      refs.idsInput.maxLength = 4000;
      refs.idsInput.placeholder = "q_xxxxxxxx  q_yyyyyyyy";
      refs.idsInput.setAttribute("aria-label", "题目 ID 列表");
      idsCard.appendChild(refs.idsInput);
      refs.idsBtn = el("button", "lc-btn lc-btn-primary", "载入题目");
      refs.idsBtn.type = "button";
      refs.idsBtn.addEventListener("click", function () {
        if (ctx.onLoadIds) ctx.onLoadIds(refs.idsInput.value);
      });
      idsCard.appendChild(refs.idsBtn);
      refs.idsError = el("p", "lc-error");
      refs.idsError.setAttribute("role", "alert");
      refs.idsError.hidden = true;
      idsCard.appendChild(refs.idsError);
      grid.appendChild(idsCard);

      // 2) 题库搜索
      var searchCard = el("section", "lc-card lc-card-search");
      searchCard.appendChild(el("h2", "lc-card-title", "从题库搜索选题"));
      // 沙箱 iframe 没有 allow-forms：搜索栏不用 <form>，按钮点击与 Enter 都直接调回调。
      var searchBar = el("div", "lc-search-form");
      var runSearch = function () {
        if (searchBusy) return;
        if (ctx.onSearch) ctx.onSearch(refs.searchInput.value);
      };
      refs.searchInput = document.createElement("input");
      refs.searchInput.id = "lcSearchInput";
      refs.searchInput.className = "lc-input";
      refs.searchInput.type = "search";
      refs.searchInput.maxLength = 100;
      refs.searchInput.placeholder = "关键词，如：二次函数";
      refs.searchInput.setAttribute("aria-label", "题库搜索关键词");
      refs.searchInput.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" || event.isComposing) return;
        event.preventDefault();
        runSearch();
      });
      refs.searchBtn = el("button", "lc-btn lc-btn-primary", "搜索");
      refs.searchBtn.type = "button";
      refs.searchBtn.addEventListener("click", runSearch);
      searchBar.appendChild(refs.searchInput);
      searchBar.appendChild(refs.searchBtn);
      searchCard.appendChild(searchBar);
      refs.searchHint = el("p", "lc-hint", "搜索当前活跃题库；结果可直接勾选，也可单题开讲。");
      searchCard.appendChild(refs.searchHint);
      refs.searchError = el("p", "lc-error");
      refs.searchError.setAttribute("role", "alert");
      refs.searchError.hidden = true;
      searchCard.appendChild(refs.searchError);
      refs.searchList = el("ul", "lc-result-list");
      refs.searchList.setAttribute("aria-label", "搜索结果");
      searchCard.appendChild(refs.searchList);
      refs.startSelected = el("button", "lc-btn", "开始讲所选题目（0）");
      refs.startSelected.type = "button";
      refs.startSelected.disabled = true;
      refs.startSelected.addEventListener("click", function () {
        if (ctx.onStartSelected) ctx.onStartSelected();
      });
      searchCard.appendChild(refs.startSelected);
      grid.appendChild(searchCard);

      // 3) 最近会话
      var recentCard = el("section", "lc-card lc-card-recent");
      recentCard.appendChild(el("h2", "lc-card-title", "最近讲题"));
      refs.recentList = el("ul", "lc-recent-list");
      refs.recentList.setAttribute("aria-label", "最近讲题会话");
      recentCard.appendChild(refs.recentList);
      refs.recentEmpty = el("p", "lc-empty", "还没有讲题记录；从左侧按题目开始，或从题库搜索选题。");
      recentCard.appendChild(refs.recentEmpty);
      grid.appendChild(recentCard);

      wrap.appendChild(grid);
      wrap.appendChild(el("p", "lc-home-foot",
        "讲题台 v0.1.0 · 题目与配图来自当前工作区题库 · 批注与最近会话按工作区保存"));
      container.appendChild(wrap);
      shellBuilt = true;
    }

    function renderSearchResults(vm) {
      refs.searchList.textContent = "";
      var results = Array.isArray(vm.searchResults) ? vm.searchResults : [];
      results.forEach(function (item) {
        if (!item || !item.id) return;
        var row = document.createElement("li");
        row.className = "lc-result";
        var label = document.createElement("label");
        label.className = "lc-result-main";
        var box = document.createElement("input");
        box.type = "checkbox";
        box.checked = Boolean(vm.selected && vm.selected[item.id]);
        box.setAttribute("aria-label", "选择题目 " + item.id);
        box.addEventListener("change", function () {
          if (ctx.onToggleSelect) ctx.onToggleSelect(item.id, box.checked);
        });
        var info = el("span", "lc-result-info");
        var title = el("span", "lc-result-title", item.id);
        var meta = el("span", "lc-result-meta", [
          core.typeLabel(item.type),
          core.difficultyLabel(item.difficulty)
        ].filter(Boolean).join(" · "));
        var preview = el("span", "lc-result-preview",
          core.plainPreview(item.stem || item.stem_preview || "", 90));
        info.appendChild(title);
        if (meta.textContent) info.appendChild(meta);
        if (preview.textContent) info.appendChild(preview);
        label.appendChild(box);
        label.appendChild(info);
        row.appendChild(label);
        var single = el("button", "lc-mini", "单独讲");
        single.type = "button";
        single.addEventListener("click", function () {
          if (ctx.onStartQuestion) ctx.onStartQuestion(item.id);
        });
        row.appendChild(single);
        refs.searchList.appendChild(row);
      });
    }

    function renderRecent(vm) {
      refs.recentList.textContent = "";
      var sessions = Array.isArray(vm.sessions) ? vm.sessions : [];
      refs.recentEmpty.hidden = sessions.length > 0;
      sessions.forEach(function (session) {
        if (!session || !session.key) return;
        var row = document.createElement("li");
        var button = el("button", "lc-recent-item");
        button.type = "button";
        var title = el("span", "lc-recent-title", session.title || "讲题");
        var meta = el("span", "lc-recent-meta", [
          core.sourceLabel(session.source),
          (session.items || []).length + " 项",
          core.formatTime(session.updated_at)
        ].filter(Boolean).join(" · "));
        button.appendChild(title);
        button.appendChild(meta);
        button.addEventListener("click", function () {
          if (ctx.onContinue) ctx.onContinue(session.key);
        });
        row.appendChild(button);
        refs.recentList.appendChild(row);
      });
    }

    function render(vm) {
      if (!shellBuilt) buildShell();
      var view = vm || {};
      refs.storageNote.hidden = view.storageAvailable !== false;
      refs.idsError.hidden = !view.idsError;
      refs.idsError.textContent = view.idsError || "";
      if (view.idsText !== undefined && document.activeElement !== refs.idsInput) {
        refs.idsInput.value = view.idsText;
      }
      if (view.searchQuery !== undefined && document.activeElement !== refs.searchInput) {
        refs.searchInput.value = view.searchQuery;
      }
      searchBusy = Boolean(view.searching);
      refs.searchBtn.disabled = searchBusy;
      refs.searchBtn.setAttribute("aria-busy", searchBusy ? "true" : "false");
      refs.searchBtn.textContent = searchBusy ? "搜索中…" : "搜索";
      refs.searchError.hidden = !view.searchError;
      refs.searchError.textContent = view.searchError || "";
      renderSearchResults(view);
      var selectedCount = view.selected ? Object.keys(view.selected).filter(function (id) {
        return view.selected[id];
      }).length : 0;
      refs.startSelected.disabled = selectedCount === 0;
      refs.startSelected.textContent = "开始讲所选题目（" + selectedCount + "）";
      if (view.searchTried && !searchBusy && !view.searchError
          && (!view.searchResults || !view.searchResults.length)) {
        refs.searchHint.textContent = "没有找到匹配题目，换个关键词试试，或直接粘贴题目 ID。";
      } else {
        refs.searchHint.textContent = "搜索当前活跃题库；结果可直接勾选，也可单题开讲。";
      }
      renderRecent(view);
    }

    return { render: render };
  }

  global.JzoLectureHome = { create: create };
})(window);
