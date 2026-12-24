/**
 * 组卷排版插件（org.jiuzhang.paper-gen）装配入口。
 *
 * 同一入口页在两种宿主槽位运行：
 * - stage.center：完整智能组卷工作台（顶部筛选/信息/AI/分组 + 左题目资源 + 右卷面工作区）；
 * - sidebar.right：辅助栏（模板管理、组件勾选、全参数、输出默认），经 paper.config_changed 与画布同步。
 *
 * 模块加载次序：core_defaults → core_host → core_render → core_selection → core_store →
 * ui_modal → ui_filter → ui_blueprint → ui_stream → ui_sheet → ui_records → ui_aux → plugin.js。
 */
(function (global) {
  "use strict";

  var PLUGIN_ID = "org.jiuzhang.paper-gen";
  var PROTOCOL = "jzo-plugin/1";
  var doc = global.document;
  var appEl = doc.getElementById("pgApp");
  var auxEl = doc.getElementById("auxRoot");
  var bootEl = doc.getElementById("pgBoot");
  var toastEl = doc.getElementById("pgToast");
  var topRecordsBtn = doc.getElementById("pgRecordsToggle");
  var topWorkspaceBtn = doc.getElementById("pgWorkspaceToggle");
  var leftCol = doc.getElementById("pgLeftCol");
  var rightCol = doc.getElementById("pgRight");
  var resizerEl = doc.getElementById("pgResizer");
  var mainEl = doc.getElementById("pgMain");
  var recordsPage = doc.getElementById("pgRecords");
  var toastTimer = 0;
  var slot = "stage.center";
  var bound = false;
  var ui = {};

  function toast(text) {
    if (!toastEl) return;
    toastEl.textContent = String(text == null ? "" : text);
    toastEl.setAttribute("data-show", "true");
    toastEl.hidden = false;
    global.clearTimeout(toastTimer);
    toastTimer = global.setTimeout(function () {
      toastEl.setAttribute("data-show", "false");
      toastEl.hidden = true;
    }, 2600);
  }

  var host = global.JzoPaperHost.create({});
  function dock(text, level, detail) {
    host.dock(text, level, detail);
  }

  var store = global.JzoPaperStore.create({
    host: host,
    dock: dock,
    toast: toast,
    rerender: function (parts) { renderAll(parts); }
  });
  var modal = global.JzoPaperModal.create({ root: doc });
  var ctx = {
    store: store, host: host, modal: modal, toast: toast, dock: dock,
    rerender: renderAll,
    closePopover: function () { closePopover(); },
    showRecords: function () { showRecords(); },
    showWorkspace: function () { showWorkspace(); }
  };

  function closePopover() {
    if (!store.state.ui.popover) return;
    store.state.ui.popover = "";
    renderAll("all");
  }

  function showRecords() {
    store.state.ui.recordsOpen = true;
    store.state.ui.popover = "";
    renderAll("all");
    store.loadRecords();
  }

  function showWorkspace() {
    store.state.ui.recordsOpen = false;
    renderAll("all");
  }

  function renderAll(parts) {
    if (slot === "sidebar.right") {
      if (ui.aux) ui.aux.render();
      return;
    }
    if (!appEl) return;
    appEl.hidden = false;
    var showRec = Boolean(store.state.ui.recordsOpen);
    var targets = (!parts || parts === "all") ? ["filter", "blueprint", "stream", "sheet", "records"]
      : (Array.isArray(parts) ? parts : [parts]);
    function wants(name) { return targets.indexOf(name) >= 0 || targets.indexOf("all") >= 0; }
    if (wants("records") || parts === "all") {
      if (mainEl) mainEl.hidden = showRec;
      var popovers = doc.getElementById("pgPopovers");
      if (popovers) popovers.hidden = showRec || !store.state.ui.popover;
      if (topRecordsBtn) topRecordsBtn.hidden = showRec;
      if (topWorkspaceBtn) topWorkspaceBtn.hidden = !showRec;
    }
    if (wants("filter")) { if (ui.filter) ui.filter.render(); }
    if (wants("blueprint") || wants("ai")) { if (ui.blueprint) ui.blueprint.render(); }
    if (wants("records")) { if (ui.records) ui.records.render(); }
    if (!showRec) {
      if (wants("stream")) { if (ui.stream) ui.stream.render(); }
      if (wants("sheet") || wants("export")) { if (ui.sheet) ui.sheet.render(); }
    }
  }

  function updateSplit(ratio) {
    var value = Math.max(32, Math.min(62, Number(ratio) || 45));
    store.state.ui.splitRatio = Math.round(value * 10) / 10;
    if (leftCol) leftCol.style.width = store.state.ui.splitRatio + "%";
    if (resizerEl) resizerEl.setAttribute("aria-valuenow", String(Math.round(store.state.ui.splitRatio)));
  }

  function bindResizer() {
    if (!resizerEl || !mainEl) return;
    var dragging = false;
    function ratioFromEvent(event) {
      var rect = mainEl.getBoundingClientRect();
      if (!rect.width) return 45;
      return Math.max(32, Math.min(62, ((event.clientX - rect.left) / rect.width) * 100));
    }
    resizerEl.addEventListener("pointerdown", function (event) {
      dragging = true;
      resizerEl.classList.add("is-dragging");
      try { resizerEl.setPointerCapture(event.pointerId); } catch (error) { /* 忽略 */ }
      event.preventDefault();
    });
    resizerEl.addEventListener("pointermove", function (event) {
      if (!dragging) return;
      updateSplit(ratioFromEvent(event));
    });
    function stop() {
      if (!dragging) return;
      dragging = false;
      resizerEl.classList.remove("is-dragging");
    }
    resizerEl.addEventListener("pointerup", stop);
    resizerEl.addEventListener("pointercancel", stop);
    resizerEl.addEventListener("keydown", function (event) {
      if (event.key === "ArrowLeft") { event.preventDefault(); updateSplit(store.state.ui.splitRatio - 2); }
      if (event.key === "ArrowRight") { event.preventDefault(); updateSplit(store.state.ui.splitRatio + 2); }
    });
    updateSplit(store.state.ui.splitRatio);
  }

  function bindWorkspace() {
    if (bound) return;
    bound = true;
    if (ui.filter) ui.filter.bind();
    if (ui.blueprint) ui.blueprint.bind();
    if (ui.stream) ui.stream.bind();
    if (ui.sheet) ui.sheet.bind();
    if (ui.records) ui.records.bind();
    if (topRecordsBtn) topRecordsBtn.addEventListener("click", showRecords);
    if (topWorkspaceBtn) topWorkspaceBtn.addEventListener("click", showWorkspace);
    bindResizer();
    doc.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && store.state.ui.popover) closePopover();
    });
  }

  function bindAux() {
    if (bound) return;
    bound = true;
    if (ui.aux) ui.aux.bind();
    doc.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && doc.getElementById("pgModal").hidden) {
        /* 辅助栏没有弹层需要关闭 */
      }
    });
  }

  function registerHostHandlers() {
    host.onRequest("plugin.activate", function (payload) {
      slot = payload && payload.slot === "sidebar.right" ? "sidebar.right" : "stage.center";
      store.state.ui.slot = slot;
      if (bootEl) bootEl.hidden = true;
      if (slot === "sidebar.right") {
        doc.body.classList.add("pg-aux-mode");
        if (appEl) appEl.hidden = true;
        if (auxEl) auxEl.hidden = false;
        ui.aux = ui.aux || global.JzoPaperAux.create(ctx);
        bindAux();
        Promise.all([
          store.loadConfigFromServer(false),
          host.request("paper.pandoc_status", {}, 10000).then(function (info) {
            store.state.pandoc = info || { available: false, message: "" };
          }, function () { /* 可选 */ })
        ]).then(function () { renderAll("all"); });
      } else {
        doc.body.classList.remove("pg-aux-mode");
        if (auxEl) auxEl.hidden = true;
        if (appEl) appEl.hidden = false;
        ui.filter = ui.filter || global.JzoPaperFilter.create(ctx);
        ui.blueprint = ui.blueprint || global.JzoPaperBlueprintUi.create(ctx);
        ui.stream = ui.stream || global.JzoPaperStream.create(ctx);
        ui.sheet = ui.sheet || global.JzoPaperSheet.create(ctx);
        ui.records = ui.records || global.JzoPaperRecordsUi.create(ctx);
        bindWorkspace();
        renderAll("all");
        store.loadInitial();
      }
      return { ready: true, plugin_id: PLUGIN_ID, api_version: "1.0" };
    });

    host.onRequest("plugin.deactivate", function () {
      global.clearTimeout(toastTimer);
      return { ready: false };
    });

    host.onRequest("command.execute", function (payload) {
      var commandId = String((payload && payload.command_id) || "");
      var context = (payload && payload.context) || {};
      if (commandId === "org.jiuzhang.action.process.generate_paper") {
        if (context.title) store.state.config.title = String(context.title).slice(0, 48);
        if (context.answers === "显示") store.state.ui.outputMode = "explain";
        else if (context.answers === "隐藏") store.state.ui.outputMode = "student";
        return store.loadConfigFromServer(true).then(function () {
          return host.request("basket.list", { expand: true }, 20000).then(function (result) {
            store.state.cart = [];
            var items = (result && result.items) || [];
            store.state.cart = items.filter(function (entry) {
              return entry && entry.question_id && entry.question;
            }).map(function (entry) {
              var item = {
                question_id: entry.question_id, question: entry.question,
                score: global.JzoPaperDefaults.scoreFor(store.state.config, entry.question.type),
                solution_space_cm: null, solution_space_lines: null, content_override: null
              };
              return item;
            });
            renderAll("all");
            dock("已按当前题篮重排卷面：" + store.state.cart.length + " 题。", "info");
            return {
              questions: store.state.cart.length,
              pages: store.state.preview.pageCount || null,
              answers: store.state.ui.outputMode !== "student",
              density: "标准",
              title: store.state.config.title || "",
              template_id: store.state.activeTemplateId || ""
            };
          });
        });
      }
      if (commandId === "org.jiuzhang.action.output.export_paper") {
        return store.exportTarget("student_pdf").then(function (result) {
          return {
            questions: store.state.cart.length,
            pages: store.state.preview.pageCount || null,
            printed: Boolean(result),
            filename: result && result.filename || "",
            notice: result && result.notice || ""
          };
        });
      }
      return Promise.reject(new Error("未实现的命令：" + commandId));
    });

    host.onEvent("basket.changed", function (payload) { store.onBasketChanged(payload); });
    host.onEvent("question.updated", function (payload) { store.onQuestionUpdated(payload); });
    host.onEvent("system.question_updated", function (payload) { store.onQuestionUpdated(payload); });
    host.onEvent("paper.config_changed", function (payload) { store.onConfigChanged(payload); });
    host.onEvent("ui.params.changed", function (payload) { store.onUiParamsChanged(payload); });
  }

  // 预加载宿主协议与事件监听（激活前就绪，30 秒内必须能回 ready）。
  registerHostHandlers();
  if (bootEl) bootEl.hidden = false;
  dock("组卷排版已加载。", "system");
})(window);
