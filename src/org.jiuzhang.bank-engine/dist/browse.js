/**
 * 题库速览（看板里的筛选 + 列表）：难度 L1–L5 / 模块 / 题源类型三枚下拉 + 关键词 + 分页。
 *
 * 为什么单独一文件：PLUGIN_SPEC §2.8.1 单文件 550 行红线，速览整块可单独下架——
 * 删掉本文件与 index.html 的引用即回退成纯看板，plugin_ui.js 的 buildBrowseNode 会自动跳过。
 *
 * 数据只走宿主开放通道 bank.list（只读）：模块 / 题源 / 难度都是 v18 口径，
 * 由宿主透传到 /api/bank/plugins/<id>/questions，后端单表/EXISTS 里筛。
 * 兼容旧库：后端无 stems 时回空列表（不报错）；usage_count 缺失显示「引用 —」
 * （不冒充 0）；module / volume_code / stem 缺了就不出对应标签。
 */
(function (global) {
  "use strict";

  var deps = null;
  var state = {
    keyword: "", difficulty: "", moduleId: "", sourceKind: "",
    page: 1, pageSize: 10, total: 0, items: [], seq: 0, loaded: false
  };
  var discoveredModules = [];   // 后端没给 modules 清单时，从结果里攒模块名兜底

  function el(tag, className, text) {
    return deps.el(tag, className, text);
  }

  function browseSelect(label, id) {
    var field = el("label", "db-filter");
    field.appendChild(el("span", "db-filter-label", label));
    var select = document.createElement("select");
    select.className = "db-filter-select";
    select.id = id;
    select.setAttribute("aria-label", label + "筛选");
    field.appendChild(select);
    return { field: field, select: select };
  }

  function fillSelect(select, rows, kept) {
    if (!select) return;
    select.textContent = "";
    rows.forEach(function (row) {
      var option = document.createElement("option");
      option.value = row.value;
      option.textContent = row.label;
      select.appendChild(option);
    });
    select.value = kept;
    if (select.value !== kept) select.value = rows.length ? rows[0].value : "";
  }

  function setStateText(text) {
    var node = document.getElementById("dbBrowseState");
    if (node) node.textContent = text || "";
  }

  function renderOptions() {
    var difficultyRows = [{ value: "", label: "全部难度" }].concat(deps.difficultyOptions());
    fillSelect(document.getElementById("dbBrowseDifficulty"), difficultyRows, state.difficulty);
    var sourceRows = [{ value: "", label: "全部题源" }].concat(
      (deps.sourceKinds || []).map(function (item) {
        return { value: item.code, label: item.label };
      })
    );
    fillSelect(document.getElementById("dbBrowseSource"), sourceRows, state.sourceKind);
    renderModuleOptions();
  }

  function renderModuleOptions() {
    var select = document.getElementById("dbBrowseModule");
    if (!select) return;
    var modules = deps.moduleList() || [];
    var rows = [{ value: "", label: modules.length ? "全部模块" : "全部模块（字典未就绪）" }];
    if (modules.length) {
      modules.forEach(function (item) {
        rows.push({ value: String(item.id), label: String(item.name || item.code) });
      });
    } else {
      discoveredModules.forEach(function (name) {
        rows.push({ value: "name:" + name, label: name });
      });
    }
    fillSelect(select, rows, state.moduleId);
  }

  function rememberModules(items) {
    if ((deps.moduleList() || []).length) return;
    var changed = false;
    items.forEach(function (item) {
      var name = deps.moduleText(item);
      if (!name || discoveredModules.indexOf(name) >= 0 || discoveredModules.length >= 20) return;
      discoveredModules.push(name);
      changed = true;
    });
    if (changed) renderModuleOptions();
  }

  function moduleNameOf(value) {
    var modules = deps.moduleList() || [];
    for (var i = 0; i < modules.length; i += 1) {
      var item = modules[i] || {};
      if (String(item.id) === String(value)) return String(item.name || item.code || "");
    }
    return "";
  }

  function queryPayload() {
    var payload = { page: state.page, page_size: state.pageSize };
    if (state.keyword) payload.q = state.keyword;
    if (state.difficulty) payload.difficulty = state.difficulty;
    if (state.moduleId) {
      if (state.moduleId.indexOf("name:") === 0) {
        payload.module = state.moduleId.slice(5);
      } else {
        var moduleId = Number(state.moduleId);
        if (isFinite(moduleId) && moduleId > 0) payload.module_id = moduleId;
        var moduleName = moduleNameOf(state.moduleId);
        if (moduleName) payload.module = moduleName;
      }
    }
    if (state.sourceKind) payload.source_kind = state.sourceKind;
    return payload;
  }

  function renderRows() {
    var list = document.getElementById("dbBrowseList");
    if (!list) return;
    list.textContent = "";
    if (!state.items.length) {
      list.appendChild(el("li", "db-empty", "没有符合条件的题目。"));
      return;
    }
    state.items.forEach(function (item) {
      if (!item || typeof item !== "object") return;
      var button = el("button", "db-recent-link db-browse-link");
      button.type = "button";
      var id = String(item.id || "");
      var stem = typeof item.stem === "string" && item.stem ? item.stem : (id || "（无题干）");
      button.appendChild(el("span", "db-recent-stem", stem));
      deps.renderTags(button, item);
      if (id) {
        button.addEventListener("click", function () {
          deps.notifyHost("system.open_editor", { question_id: id, from: "org.jiuzhang.bank-engine" });
          deps.dock("正在跳转到录题工作台，题目 " + id);
        });
        button.setAttribute("aria-label", "在录题工作台打开：" + stem);
      }
      var li = el("li", "db-browse-item");
      li.appendChild(button);
      list.appendChild(li);
    });
  }

  function renderPager() {
    var pager = document.getElementById("dbPager");
    if (!pager) return;
    var pages = Math.max(1, Math.ceil(state.total / state.pageSize));
    var prev = document.getElementById("dbBrowsePrev");
    var next = document.getElementById("dbBrowseNext");
    var info = document.getElementById("dbBrowsePage");
    pager.hidden = state.total <= state.pageSize;
    if (prev) prev.disabled = state.page <= 1;
    if (next) next.disabled = state.page >= pages;
    if (info) info.textContent = "第 " + state.page + " / " + pages + " 页";
    var count = document.getElementById("dbBrowseCount");
    if (count) count.textContent = "共 " + state.total + " 题";
  }

  function load() {
    var seqToken = ++state.seq;
    setStateText("正在检索…");
    return deps.call("bank.list", queryPayload()).then(function (result) {
      if (seqToken !== state.seq) return;
      result = result || {};
      state.items = Array.isArray(result.items) ? result.items : [];
      state.total = typeof result.total === "number" ? result.total : state.items.length;
      state.loaded = true;
      rememberModules(state.items);
      renderRows();
      renderPager();
      setStateText(state.items.length ? "" : "没有符合条件的题目。");
    }, function (error) {
      if (seqToken !== state.seq) return;
      state.loaded = true;
      setStateText("检索失败：" + ((error && error.message) || "未知原因")
        + "（看板其它区块不受影响）");
    });
  }

  function buildPanel() {
    var panel = el("section", "db-browse-panel");
    panel.id = "dbBrowse";
    var head = el("div", "db-panel-head");
    head.appendChild(el("h2", "db-panel-title", "题库速览"));
    var count = el("span", "db-browse-count", "");
    count.id = "dbBrowseCount";
    count.setAttribute("role", "status");
    head.appendChild(count);
    panel.appendChild(head);

    var form = el("form", "db-filters");
    form.id = "dbFilterForm";
    form.setAttribute("aria-label", "题库筛选");

    var keywordField = el("label", "db-filter");
    keywordField.appendChild(el("span", "db-filter-label", "关键词"));
    var keyword = document.createElement("input");
    keyword.type = "search";
    keyword.id = "dbBrowseKeyword";
    keyword.className = "db-filter-input";
    keyword.placeholder = "题干关键词";
    keyword.setAttribute("aria-label", "题干关键词");
    keywordField.appendChild(keyword);
    form.appendChild(keywordField);

    var difficultyField = browseSelect("难度", "dbBrowseDifficulty");
    form.appendChild(difficultyField.field);
    var moduleField = browseSelect("模块", "dbBrowseModule");
    form.appendChild(moduleField.field);
    var sourceField = browseSelect("题源", "dbBrowseSource");
    form.appendChild(sourceField.field);

    var submit = el("button", "db-btn db-btn-primary", "筛选");
    submit.type = "submit";
    submit.id = "dbBrowseSubmit";
    form.appendChild(submit);
    var reset = el("button", "db-btn", "重置");
    reset.type = "button";
    reset.id = "dbBrowseReset";
    form.appendChild(reset);
    panel.appendChild(form);

    var list = el("ul", "db-browse-list");
    list.id = "dbBrowseList";
    panel.appendChild(list);

    var stateNode = el("p", "db-browse-state", "");
    stateNode.id = "dbBrowseState";
    stateNode.setAttribute("role", "status");
    stateNode.setAttribute("aria-live", "polite");
    panel.appendChild(stateNode);

    var pager = el("div", "db-pager");
    pager.id = "dbPager";
    pager.hidden = true;
    var prev = el("button", "db-btn db-pager-btn", "上一页");
    prev.type = "button";
    prev.id = "dbBrowsePrev";
    var pageInfo = el("span", "db-pager-info", "");
    pageInfo.id = "dbBrowsePage";
    var next = el("button", "db-btn db-pager-btn", "下一页");
    next.type = "button";
    next.id = "dbBrowseNext";
    pager.appendChild(prev);
    pager.appendChild(pageInfo);
    pager.appendChild(next);
    panel.appendChild(pager);

    function readFilters() {
      state.keyword = keyword.value.trim();
      state.difficulty = difficultyField.select.value;
      state.moduleId = moduleField.select.value;
      state.sourceKind = sourceField.select.value;
      state.page = 1;
    }
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      readFilters();
      load();
    });
    reset.addEventListener("click", function () {
      keyword.value = "";
      state.keyword = "";
      state.difficulty = "";
      state.moduleId = "";
      state.sourceKind = "";
      state.page = 1;
      renderOptions();
      load();
    });
    prev.addEventListener("click", function () {
      if (state.page <= 1) return;
      state.page -= 1;
      load();
    });
    next.addEventListener("click", function () {
      var pages = Math.max(1, Math.ceil(state.total / state.pageSize));
      if (state.page >= pages) return;
      state.page += 1;
      load();
    });
    return panel;
  }

  function mount(depsLocal) {
    deps = depsLocal;
    var panel = buildPanel();
    renderOptions();
    load();
    return panel;
  }

  global.DbBrowse = {
    mount: mount,
    refresh: function () {
      if (deps && document.getElementById("dbBrowse")) load();
    },
    setDictionary: function () {
      if (deps && document.getElementById("dbBrowse")) renderOptions();
    }
  };
})(window);
