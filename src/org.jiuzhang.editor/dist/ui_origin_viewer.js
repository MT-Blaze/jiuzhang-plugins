/**
 * ui_origin_viewer.js —— 原卷浮窗：进入批次后始终挂载运行，只切显示/隐藏。
 * 旧切题画板形态：透明不吃指针的 mask + 顶层浮动 board（宿主 stage.portal 钉位），
 * 可拖标题移板、拖上下边调高，无原生滚动条；连续纵向纸带、手形平移、滚轮翻页、
 * Ctrl+滚轮以鼠标为中心缩放、框选裁图。几何/portal 在 ui_origin_viewer_support.js。
 */
(function (global) {
  "use strict";

  var DRAFT_KEY = "editor:v2:origin_viewer";
  var support = global.JzoEditorOriginViewerSupport || null;
  var portalHooks = [];
  var MIN_BOX = support ? support.MIN_BOX : 6;
  var MIN_ZOOM = support ? support.MIN_ZOOM : 0.2;
  var MAX_ZOOM = support ? support.MAX_ZOOM : 6;
  var DEFAULT_PAGE_W = support ? support.DEFAULT_PAGE_W : 1000;
  var DEFAULT_PAGE_H = support ? support.DEFAULT_PAGE_H : 1400;
  var ACTION_LABELS = support ? support.ACTION_LABELS : {};
  var ACTION_HINTS = support ? support.ACTION_HINTS : {};

  function create(deps) {
    if (!support) {
      throw new Error("原卷浮窗缺少底层模块：请先加载 ui_origin_viewer_support.js");
    }
    var state = deps.coreState && deps.coreState.state;
    var el = deps.el;
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var hostCall = deps.hostCall || function () { return Promise.resolve({}); };
    var toast = deps.toast || function () {};
    var dockWarn = deps.dockWarn || toast;
    var onConfirm = deps.onConfirm || function () { return Promise.resolve(false); };
    var onOpenChange = deps.onOpenChange || function () {};
    var safeAssetUri = deps.safeAssetUri || function (value) { return String(value == null ? "" : value); };
    var cropApi = deps.cropApi || null;

    var ui = {
      root: null,
      head: null,
      body: null,
      viewport: null,
      pagesEl: null,
      emptyEl: null,
      boxbar: null,
      boxhint: null,
      boxOk: null,
      boxManual: null,
      status: null,
      tools: {},
      visible: false,
      suspended: false,
      box: null,
      selections: [],
      boxDrag: null,
      confirming: false,
      pan: null,
      pages: [],
      records: {},
      recordsLoaded: false,
      currentBatchId: "",
      zoom: 1,
      fitScale: 1,
      scrollLeft: 0,
      scrollTop: 0,
      baseLeft: 0,
      baseTop: 0,
      geom: { left: 0, top: 0, width: 1200, height: 800 },
      frame: { left: 0, top: 0, width: 820, height: 640 },
      frameReady: false,
      frameTouched: false,
      frameStageKey: "",
      frameResize: null,
      overMask: false,
      persistTimer: 0,
      bound: false,
      skipPortalClose: false,
      portalOpen: false,
      listeners: []
    };
    var boardApi = global.JzoEditorOriginBoard ? global.JzoEditorOriginBoard.create({
      el: el, document: doc, window: win, hostCall: hostCall,
      rootEl: deps.root || (doc && doc.getElementById && doc.getElementById("edRoot")),
      isBusy: function () { return isBusy(); },
      boardRect: function () { return stripRect(); },
      onPersist: function () { saveRecordNow(); },
      onResize: function () { if (!ui.visible) return; syncGeometry(); layoutPages(false); }
    }) : null;
    if (!boardApi) throw new Error("原卷浮板缺少底层模块：请先加载 ui_origin_viewer_support.js");

    function clamp(value, min, max) {
      return support.clamp(value, min, max);
    }

    function num(value, fallback) {
      return support.num(value, fallback);
    }

    function round1(value) {
      return Math.round(value * 10) / 10;
    }

    function isBusy() {
      return Boolean(state && state.ai && state.ai.busy);
    }

    function currentBatchKey() {
      return String((state && state.batchId) || "") || "__default__";
    }

    function pageList() {
      return state && Array.isArray(state.pageImages) ? state.pageImages : [];
    }

    // 原卷画布的缩放/平移状态全批次共用一份（不按批次各记各的）；跨批次切换保持不动。
    var SHARED_RECORD_KEY = "__shared__";

    function recordOf(key) {
      if (!ui.records[SHARED_RECORD_KEY]) {
        ui.records[SHARED_RECORD_KEY] = {
          zoom: 1, scrollLeft: 0, scrollTop: 0, page: 1
        };
      }
      return ui.records[SHARED_RECORD_KEY];
    }

    function loadRecords() {
      if (ui.recordsLoaded) return;
      ui.recordsLoaded = true;
      if (typeof hostCall !== "function") return;
      try {
        Promise.resolve(hostCall("draft.load", { key: DRAFT_KEY })).then(function (result) {
          var value = result && result.value;
          if (!value || typeof value !== "object" || Array.isArray(value)) return;
          if (value[SHARED_RECORD_KEY] && typeof value[SHARED_RECORD_KEY] === "object") {
            ui.records[SHARED_RECORD_KEY] = Object.assign({}, value[SHARED_RECORD_KEY]);
            // 草稿异步回来时若浮窗已经显示，把记下的缩放/位置套上；越界滚动值由 applyPan 的
            // clampScroll 钳回纸带范围，不会让旧版遗留的负坐标把原卷推出蒙版窗口。
            if (ui.visible && ui.root && !ui.root.hidden) {
              ui.zoom = clamp(num(ui.records[SHARED_RECORD_KEY].zoom, 1), MIN_ZOOM, MAX_ZOOM);
              boardApi.applyZoom(ui.zoom);
              restoreScroll(ui.records[SHARED_RECORD_KEY]);
            }
          }
        }, function () { /* 读不到就按默认位置 */ });
      } catch (error) { /* 宿主通道没通不影响使用 */ }
    }

    function persistRecords() {
      if (typeof hostCall !== "function") return;
      var copy = {};
      Object.keys(ui.records).forEach(function (key) {
        copy[key] = Object.assign({}, ui.records[key]);
      });
      if (ui.persistTimer) win.clearTimeout(ui.persistTimer);
      ui.persistTimer = win.setTimeout(function () {
        ui.persistTimer = 0;
        try {
          Promise.resolve(hostCall("draft.save", { key: DRAFT_KEY, value: copy }))
            .catch(function () { /* 位置记不住不挡浏览 */ });
        } catch (error) { /* 忽略 */ }
      }, 120);
    }

    // ---------- 浮板几何与记忆 ----------

    function syncGeometry() {
      if (boardApi) ui.geom = boardApi.geometry();
    }

    /** 原卷蒙版可视窗口（上下有边界的矩形）在视口里的实时外接框，交给宿主 portal 裁切。 */
    function stripRect() {
      var frame = ui.frame || ui.geom || {};
      var width = Number(frame.width) || Number(win.innerWidth) || 1200;
      var height = Number(frame.height) || Number(win.innerHeight) || 800;
      return {
        left: Number(frame.left) || 0,
        top: Number(frame.top) || 0,
        width: width,
        height: height
      };
    }

    function syncPortalRect(immediate) {
      if (!ui.visible || !ui.portalOpen || !boardApi || typeof boardApi.updatePortal !== "function") return;
      try { Promise.resolve(boardApi.updatePortal(false, immediate === true)).catch(function () {}); }
      catch (error) { /* portal 更新失败不挡浏览 */ }
    }

    /**
     * 把滚动偏移钳在纸带实际范围内，保证蒙版窗口里始终有原卷：
     * - 横向：纸比窗口宽时可左右挪，但不许把纸边挪进窗口里露出空底；纸不宽于窗口时居中不偏移；
     * - 纵向：只允许在 [首页顶, 末页底] 之间滚动。
     * 旧版本的全屏无边画布会把任意负/超大 scrollLeft/scrollTop 写进共用记忆；恢复时若原样套用，
     * 纸带会被 translate 到窗口外，只剩呼吸灯空框（B-082 原卷消失回归的根因）。
     */
    function clampScroll() {
      var frame = ui.frame || {};
      var fw = Number(frame.width) || 0;
      var fh = Number(frame.height) || 0;
      var maxW = 0;
      var totalH = 0;
      ui.pages.forEach(function (page) {
        var w = Number(page.displayWidth) || 0;
        var h = Number(page.displayHeight) || 0;
        if (w > maxW) maxW = w;
        totalH += h;
      });
      var top = Number(ui.scrollTop) || 0;
      ui.scrollTop = clamp(top, 0, Math.max(0, totalH - fh));
      var left = Number(ui.scrollLeft) || 0;
      if (fw > 0 && maxW > fw) {
        var base = Math.round((fw - maxW) / 2);
        ui.scrollLeft = clamp(left, base, base + maxW - fw);
      } else {
        ui.scrollLeft = 0;
      }
    }

    function setViewportVar(name, value) {
      var style = ui.viewport && ui.viewport.style;
      if (!style) return;
      if (typeof style.setProperty === "function") style.setProperty(name, value);
      else style[name] = value;
    }

    function clearViewportVar(name) {
      var style = ui.viewport && ui.viewport.style;
      if (!style) return;
      if (typeof style.removeProperty === "function") style.removeProperty(name);
      else delete style[name];
    }

    /**
     * 呼吸灯左右边贴着纸张实际左右边缘（上下仍贴蒙版窗口的上下边界）：
     * 纸比窗口窄时灯收在纸两侧；放大到纸比窗口宽或横向拖动时，
     * 灯按纸的真实坐标走，超出窗口的部分由 viewport overflow:hidden 裁掉。
     */
    function syncLampSpan(stripLeft, stripWidth) {
      if (!ui.viewport) return;
      if (!(stripWidth > 0)) {
        clearViewportVar("--lamp-left");
        clearViewportVar("--lamp-width");
        return;
      }
      setViewportVar("--lamp-left", Math.round(stripLeft) + "px");
      setViewportVar("--lamp-width", Math.round(stripWidth) + "px");
    }

    function applyPan() {
      if (!ui.pagesEl || !ui.pagesEl.style) return;
      clampScroll();
      var x = Math.round(ui.baseLeft - ui.scrollLeft);
      var y = Math.round(ui.baseTop - ui.scrollTop);
      ui.pagesEl.style.transform = "translate3d(" + x + "px," + y + "px,0)";
      var stripWidth = 0;
      ui.pages.forEach(function (page) {
        var w = Number(page.displayWidth) || 0;
        if (w > stripWidth) stripWidth = w;
      });
      syncLampSpan(x, stripWidth);
    }

    function currentPageNo() {
      var top = Number(ui.scrollTop) || 0;
      if (!ui.pages.length) return 1;
      var found = ui.pages[0].pageNo;
      for (var i = 0; i < ui.pages.length; i += 1) {
        var page = ui.pages[i];
        var offset = page.pageEl ? Number(page.pageEl.offsetTop) || 0 : 0;
        if (offset <= top + 24) found = page.pageNo;
      }
      return found;
    }

    function rememberScroll() {
      rememberScrollFor(currentBatchKey());
      persistRecords();
    }

    function rememberScrollFor(key) {
      var rec = recordOf(key);
      rec.zoom = ui.zoom;
      rec.scrollLeft = Number(ui.scrollLeft) || 0;
      rec.scrollTop = Number(ui.scrollTop) || 0;
      rec.page = currentPageNo();
      if (ui.frameReady && ui.frame && ui.frameStageKey && ui.frameStageKey !== "viewport") {
        rec.frameLeft = Math.round(ui.frame.left);
        rec.frameTop = Math.round(ui.frame.top);
        rec.frameWidth = Math.round(ui.frame.width);
        rec.frameHeight = Math.round(ui.frame.height);
        rec.frameVersion = 3;
      }
    }

    function saveRecordFor(key) {
      rememberScrollFor(key);
      persistRecords();
    }

    function saveRecordNow() {
      saveRecordFor(currentBatchKey());
    }

    // ---------- DOM ----------

    function addListener(target, type, handler, options) {
      if (!target || !target.addEventListener) return;
      target.addEventListener(type, handler, options);
      ui.listeners.push({ target: target, type: type, handler: handler, options: options });
    }

    function makeButton(className, text, title, action) {
      var node = el("button", className, text);
      node.type = "button";
      if (title) node.title = title;
      if (action) node.setAttribute("data-origin-action", action);
      return node;
    }

    function buildRoot() {
      if (ui.root) return ui.root;
      var shell = boardApi.build();
      var root = shell.root;
      var board = shell.board;
      root.setAttribute("aria-label", "原卷浮窗");

      var body = el("div", "ed-origin-body");
      var viewport = el("div", "ed-origin-viewport");
      viewport.tabIndex = 0;
      var pagesEl = el("div", "ed-origin-pages");
      var empty = el("p", "ed-origin-empty", "这个批次没有原卷页图。");
      empty.hidden = true;

      // 工具条钉在蒙版可视窗口顶部：三颗入口贴左上角、最小化贴右上角，
      // 不随纸带平移/缩放/滚走而丢（无黑色整条底栏，各按钮自带半透明背景）。
      var head = el("header", "ed-origin-head");
      var tools = el("div", "ed-origin-tools");
      tools.setAttribute("role", "toolbar");
      tools.setAttribute("aria-label", "原卷操作");
      [
        ["split", "新增切题", "框选一块原卷内容，用 OCR 新建一道题"],
        ["ai_ocr", "AI识题", "框选整道题，AI 识别并覆盖题干与选项"],
        ["solution_ocr", "截图解析", "框选原卷解析区域，回填答案与解析"],
        ["illustration", "添加配图", "框选原卷区域作为配图，插入当前题"]
      ].forEach(function (spec) {
        var button = makeButton("ed-origin-tool", spec[1], spec[2], spec[0]);
        button.setAttribute("aria-pressed", "false");
        tools.appendChild(button);
        ui.tools[spec[0]] = button;
      });
      head.appendChild(tools);
      var status = el("span", "ed-origin-status", "");
      status.setAttribute("role", "status");
      status.setAttribute("aria-live", "polite");
      head.appendChild(status);
      var hideBtn = makeButton("ed-origin-min", "—", "隐藏原卷浮窗（最小化）");
      hideBtn.setAttribute("aria-label", "隐藏原卷浮窗（最小化）");
      head.appendChild(hideBtn);

      viewport.appendChild(pagesEl);
      viewport.appendChild(head);
      viewport.appendChild(empty);
      body.appendChild(viewport);

      var boxbar = el("div", "ed-origin-boxbar");
      boxbar.hidden = true;
      var boxhint = el("span", "ed-origin-boxhint", "");
      var boxOk = makeButton("ed-origin-box-ok", "确认框选", "确认当前框选");
      // 新增切题分流：不送 AI，只新增一个空题位，老师自己在源码栏手输代码。
      var boxManual = makeButton("ed-origin-box-manual", "手动新建",
        "不送 AI：只新增一个空题位，自己手输代码");
      boxManual.hidden = true;
      var boxCancel = makeButton("ed-origin-box-cancel", "取消", "取消框选");
      boxbar.appendChild(boxhint);
      boxbar.appendChild(boxOk);
      boxbar.appendChild(boxManual);
      boxbar.appendChild(boxCancel);

      var resizeTop = el("div", "ed-origin-resize ed-origin-resize-top");
      resizeTop.setAttribute("data-resize", "top");
      resizeTop.setAttribute("role", "separator");
      resizeTop.setAttribute("aria-orientation", "horizontal");
      resizeTop.setAttribute("aria-label", "拖动上边缘调整原卷蒙版高度");
      resizeTop.title = "拖动上边缘调整高度";
      var resizeBottom = el("div", "ed-origin-resize ed-origin-resize-bottom");
      resizeBottom.setAttribute("data-resize", "bottom");
      resizeBottom.setAttribute("role", "separator");
      resizeBottom.setAttribute("aria-orientation", "horizontal");
      resizeBottom.setAttribute("aria-label", "拖动下边缘调整原卷蒙版高度");
      resizeBottom.title = "拖动下边缘调整高度";
      board.appendChild(body);
      board.appendChild(resizeTop);
      board.appendChild(resizeBottom);
      // 底部确认条钉在蒙版可视窗口（viewport）底部居中，随窗口移动/缩放/调高一起可见。
      viewport.appendChild(boxbar);
      boardApi.bindHead(head);
      ui.resizeTop = resizeTop;
      ui.resizeBottom = resizeBottom;

      ui.root = root;
      ui.boardEl = board;
      ui.head = head;
      ui.body = body;
      ui.viewport = viewport;
      ui.pagesEl = pagesEl;
      ui.emptyEl = empty;
      ui.boxbar = boxbar;
      ui.boxhint = boxhint;
      ui.boxOk = boxOk;
      ui.boxManual = boxManual;
      ui.status = status;

      addListener(hideBtn, "click", function (event) {
        if (event && event.preventDefault) event.preventDefault();
        hide();
      });
      Object.keys(ui.tools).forEach(function (action) {
        addListener(ui.tools[action], "click", function (event) {
          if (event && event.preventDefault) event.preventDefault();
          if (event && event.stopPropagation) event.stopPropagation();
          clickEntry(action);
        });
      });
      addListener(boxOk, "click", function (event) {
        if (event && event.preventDefault) event.preventDefault();
        confirmSelection(false);
      });
      addListener(boxManual, "click", function (event) {
        if (event && event.preventDefault) event.preventDefault();
        confirmSelection(true);
      });
      addListener(boxCancel, "click", function (event) {
        if (event && event.preventDefault) event.preventDefault();
        cancelBoxMode("已取消框选。");
      });

      addListener(viewport, "pointerdown", onPanDown);
      addListener(viewport, "mousedown", onPanDown);
      addListener(viewport, "wheel", onWheel, { passive: false });
      addListener(resizeTop, "pointerdown", function (event) { onResizeDown("top", event); });
      addListener(resizeTop, "mousedown", function (event) { onResizeDown("top", event); });
      addListener(resizeBottom, "pointerdown", function (event) { onResizeDown("bottom", event); });
      addListener(resizeBottom, "mousedown", function (event) { onResizeDown("bottom", event); });
      return root;
    }

    function bindWindow() {
      if (ui.bound) return;
      ui.bound = true;
      boardApi.bind();
      addListener(win, "pointermove", onWindowMove, true);
      addListener(win, "mousemove", onWindowMove, true);
      addListener(win, "pointerup", onWindowUp, true);
      addListener(win, "mouseup", onWindowUp, true);
      addListener(win, "pointercancel", onWindowCancel, true);
      addListener(doc, "pointermove", onHoverMove, true);
      addListener(doc, "mousemove", onHoverMove, true);
      addListener(doc, "keydown", onKeyDown, true);
    }

    function isMaskNode(target) {
      var node = target;
      while (node && node.nodeType === 1) {
        if (node === ui.pagesEl || node === ui.head || node === ui.boxbar) return true;
        var classes = typeof node.className === "string" ? node.className : "";
        if (/(?:^|\s)(?:ed-origin-page|ed-origin-box-layer|ed-origin-head|ed-origin-tool|ed-origin-min|ed-origin-boxbar)(?:\s|$)/.test(classes)) {
          return true;
        }
        node = node.parentNode;
      }
      return false;
    }

    /** 只有鼠标真正悬在原卷蒙版（纸带/工具条/确认条）上方时才记 overMask。 */
    function onHoverMove(event) {
      if (!ui.visible) {
        ui.overMask = false;
        return;
      }
      ui.overMask = isMaskNode(event && event.target);
    }

    // ---------- 宿主顶层 portal：透明顶层 + 浮板可盖辅助栏/标签栏 ----------

    function openPortal() {
      if (ui.portalOpen) return;
      ui.portalOpen = true;
      Promise.resolve(boardApi.openPortal()).then(function (result) {
        if (!ui.visible) {
          ui.portalOpen = false;
          boardApi.closePortal();
          return;
        }
        syncGeometry();
        // portal 开通后才知道真实舞台矩形：按舞台宽度重排纸带（不再按整个 iframe 视口铺满）。
        layoutPages(false);
        syncPortalRect(true);
      }, function () { ui.portalOpen = false; });
    }

    function closePortal() {
      if (!ui.portalOpen || ui.skipPortalClose) { ui.portalOpen = false; return; }
      ui.portalOpen = false;
      boardApi.closePortal();
    }

    function updatePortalRect(immediate) {
      syncPortalRect(immediate !== false);
    }

    portalHooks.push(function onPortalOff() {
      ui.portalOpen = false;
      boardApi.resetPortal();
      if (!ui.visible) return;
      ui.skipPortalClose = true;
      saveRecordNow();
      ui.visible = false;
      ui.suspended = false;
      exitBoxMode();
      hideViewer();
      notifyOpen(false);
      ui.skipPortalClose = false;
    });

    // ---------- 页图渲染与布局（底层在 ui_origin_viewer_support.js） ----------

    function renderPages() {
      ui.pages = [];
      ui.selections = [];
      ui.boxDrag = null;
      ui.pages = support.renderPages({
        pages: pageList(),
        container: ui.pagesEl,
        emptyEl: ui.emptyEl,
        el: el,
        doc: doc,
        safeAssetUri: safeAssetUri,
        onBoxDown: onBoxDown,
        onBoxDblClick: function (event, page) {
          if (!ui.box || !ui.selections.length) return;
          var pt = support.stripPoint(page, event, ui.pages);
          if (!support.pointInsidePieces(ui.selections, pt)) return;
          if (event && event.preventDefault) event.preventDefault();
          if (event && event.stopPropagation) event.stopPropagation();
          confirmSelection();
        },
        onLoad: function () { layoutPages(true); }
      });
    }

    var FRAME_TOP_GAP = 18;
    var FRAME_BOTTOM_GAP = 18;
    var DEFAULT_FRAME_WIDTH = 820;
    var MIN_FRAME_WIDTH = 260;
    var MIN_FIT_FRAME_WIDTH = 300;
    var MIN_FRAME_HEIGHT = 180;

    function stageKeyOf(stage) {
      if (!stage || !(Number(stage.width) > 0) || !(Number(stage.height) > 0)) return "viewport";
      return [stage.left, stage.top, stage.width, stage.height].join(",");
    }

    /** zoom=1 时蒙版窗口的基准宽度（纸带按它 fit）；缩放后窗口左右宽度跟着纸宽收放，不再固定死。 */
    function baseFrameWidth(stage) {
      var vw = Number(win.innerWidth) || 1200;
      if (stage && Number(stage.width) > 0 && Number(stage.height) > 0) {
        return Math.min(DEFAULT_FRAME_WIDTH,
          Math.max(MIN_FRAME_WIDTH, Math.round(Number(stage.width) - 40)));
      }
      return Math.min(DEFAULT_FRAME_WIDTH, Math.max(MIN_FRAME_WIDTH, vw - 16));
    }

    function defaultFrame(stage) {
      var vw = Number(win.innerWidth) || 1200;
      var vh = Number(win.innerHeight) || 800;
      var width = baseFrameWidth(stage);
      if (stage && Number(stage.width) > 0 && Number(stage.height) > 0) {
        var height = Math.max(MIN_FRAME_HEIGHT,
          Math.round(Number(stage.height) - FRAME_TOP_GAP - FRAME_BOTTOM_GAP));
        return {
          left: Math.round(Number(stage.left) + (Number(stage.width) - width) / 2),
          top: Math.round(Number(stage.top) + FRAME_TOP_GAP),
          width: width,
          height: height
        };
      }
      return { left: Math.round((vw - width) / 2), top: FRAME_TOP_GAP, width: width,
        height: Math.max(MIN_FRAME_HEIGHT, vh - FRAME_TOP_GAP - FRAME_BOTTOM_GAP) };
    }

    function clampFrame(frame) {
      var vw = Number(win.innerWidth) || 1200;
      var vh = Number(win.innerHeight) || 800;
      var width = clamp(Math.round(num(frame.width, DEFAULT_FRAME_WIDTH)),
        MIN_FRAME_WIDTH, Math.max(MIN_FRAME_WIDTH, vw - 8));
      var height = clamp(Math.round(num(frame.height, 400)), MIN_FRAME_HEIGHT, Math.max(MIN_FRAME_HEIGHT, vh - 8));
      var left = clamp(Math.round(num(frame.left, 0)), 8 - width + 60, Math.max(8, vw - 60));
      var top = clamp(Math.round(num(frame.top, 18)), 0, Math.max(0, vh - 40));
      return { left: left, top: top, width: width, height: height };
    }

    function frameFromRecord(rec, stage) {
      if (rec && rec.frameVersion === 3 && rec.frameLeft != null && rec.frameTop != null
          && rec.frameWidth != null && rec.frameHeight != null) {
        return clampFrame({
          left: rec.frameLeft, top: rec.frameTop,
          width: rec.frameWidth, height: rec.frameHeight
        });
      }
      return defaultFrame(stage);
    }

    function applyFrame() {
      var frame = ui.frame;
      if (!frame) return;
      if (ui.viewport && ui.viewport.style) {
        ui.viewport.style.left = Math.round(frame.left) + "px";
        ui.viewport.style.top = Math.round(frame.top) + "px";
        ui.viewport.style.width = Math.round(frame.width) + "px";
        ui.viewport.style.height = Math.round(frame.height) + "px";
      }
      if (ui.resizeTop && ui.resizeTop.style) {
        ui.resizeTop.style.left = Math.round(frame.left) + "px";
        ui.resizeTop.style.top = Math.round(frame.top) + "px";
        ui.resizeTop.style.width = Math.round(frame.width) + "px";
      }
      if (ui.resizeBottom && ui.resizeBottom.style) {
        ui.resizeBottom.style.left = Math.round(frame.left) + "px";
        ui.resizeBottom.style.top = Math.round(frame.top + frame.height - 10) + "px";
        ui.resizeBottom.style.width = Math.round(frame.width) + "px";
      }
      syncPortalRect(false);
    }

    function layoutPages(keepScroll) {
      if (!ui.pages.length) { syncLampSpan(0, 0); return; }
      syncGeometry();
      var stage = boardApi && typeof boardApi.stage === "function" ? boardApi.stage() : null;
      var key = stageKeyOf(stage);
      if (!ui.frameReady || key !== ui.frameStageKey) {
        var rec = recordOf(currentBatchKey());
        if (!ui.frameReady || !ui.frameTouched) {
          ui.frame = frameFromRecord(rec, stage);
        } else {
          ui.frame = clampFrame(ui.frame);
        }
        ui.frameStageKey = key;
        ui.frameReady = true;
      }
      // 原卷弹窗蒙版：上下边界可拖动调高；左右宽度不再固定死——先按基准宽 fit 出纸宽，
      // 窗口宽度跟着纸宽收放（上限视口宽-8）。放大时窗口随纸变宽不再被固定边框吃掉，
      // 缩小时窗口收回到纸边；纸仍宽过视口时才在窗口内横向滚动。
      var fitWidth = baseFrameWidth(stage);
      ui.fitWidth = fitWidth;
      // 选区用纸带显示坐标；缩放/改窗口宽度时按纸带比例同步缩放，贴住原卷内容。
      var oldMetrics = (ui.selections.length || (ui.boxDrag && ui.boxDrag.preview))
        ? support.stripMetrics(ui.pages) : null;
      ui.fitScale = support.layoutPages(ui.pages, fitWidth, ui.zoom);
      if (oldMetrics && oldMetrics.maxW > 0 && oldMetrics.totalH > 0) {
        var newMetrics = support.stripMetrics(ui.pages);
        var sx = newMetrics.maxW / oldMetrics.maxW;
        var sy = newMetrics.totalH / oldMetrics.totalH;
        if (sx !== 1 || sy !== 1) {
          var scalePiece = function (piece) {
            if (!piece) return;
            piece.x *= sx; piece.y *= sy; piece.w *= sx; piece.h *= sy;
          };
          ui.selections.forEach(scalePiece);
          if (ui.boxDrag) {
            if (ui.boxDrag.preview) scalePiece(ui.boxDrag.preview);
            if (ui.boxDrag.start) {
              ui.boxDrag.start.x *= sx;
              ui.boxDrag.start.y *= sy;
            }
          }
        }
      }
      var maxW = 0;
      ui.pages.forEach(function (page) {
        if (page.displayWidth > maxW) maxW = page.displayWidth;
      });
      var vw = Number(win.innerWidth) || 1200;
      var newW = clamp(Math.round(maxW + 16), MIN_FIT_FRAME_WIDTH, Math.max(MIN_FRAME_WIDTH, vw - 8));
      var oldW = Number(ui.frame.width) || 0;
      if (newW !== oldW) {
        var centerX = Number(ui.frame.left) + oldW / 2;
        var nextLeft = Math.round(centerX - newW / 2);
        if (newW <= vw - 16) nextLeft = clamp(nextLeft, 8, vw - 8 - newW);
        else nextLeft = Math.round((vw - newW) / 2);
        ui.frame = clampFrame({
          left: nextLeft, top: ui.frame.top, width: newW, height: ui.frame.height
        });
      } else {
        ui.frame.width = newW;
      }
      applyFrame();
      support.paintSelections(ui.pages, ui.box ? ui.selections : [],
        ui.boxDrag && ui.boxDrag.preview ? ui.boxDrag.preview : null);
      ui.baseLeft = Math.round((ui.frame.width - maxW) / 2);
      ui.baseTop = 0;
      applyPan();
      if (keepScroll) rememberScroll();
    }

    function restoreScroll(rec) {
      if (!ui.viewport) return;
      layoutPages(false);
      var scrollTop = Number(rec && rec.scrollTop) || 0;
      var scrollLeft = Number(rec && rec.scrollLeft) || 0;
      if (!scrollTop && rec && Number(rec.page) > 0) {
        for (var i = 0; i < ui.pages.length; i += 1) {
          if (ui.pages[i].pageNo === Number(rec.page)) {
            scrollTop = Number(ui.pages[i].pageEl && ui.pages[i].pageEl.offsetTop) || 0;
            break;
          }
        }
      }
      ui.scrollTop = Math.max(0, scrollTop);
      ui.scrollLeft = scrollLeft;
      applyPan();
    }

    // ---------- 显隐 / 批次（始终挂载运行，只切换显示/隐藏） ----------

    function updateToggle() {
      var open = Boolean(ui.visible);
      if (state) state.originOpen = open;
      if (ui.root) {
        ui.root.setAttribute("data-open", open ? "true" : "false");
        ui.root.hidden = !open;
      }
    }

    function notifyOpen(open) {
      try { onOpenChange(Boolean(open)); } catch (error) { /* 状态同步失败不挡浏览 */ }
    }

    function showViewer() {
      buildRoot();
      bindWindow();
      boardApi.restore(recordOf(currentBatchKey()), ui.zoom);
      syncGeometry();
      ui.root.hidden = false;
      ui.root.setAttribute("data-open", "true");
      layoutPages(false);
      updateToggle();
      openPortal();
    }

    function hideViewer() {
      if (!ui.root) return;
      ui.overMask = false;
      ui.root.hidden = true;
      ui.root.setAttribute("data-open", "false");
      closePortal();
      updateToggle();
    }

    function enterBatch() {
      loadRecords();
      var key = currentBatchKey();
      var pages = pageList();
      if (!pages.length) {
        if (ui.currentBatchId && ui.currentBatchId !== key) saveRecordFor(ui.currentBatchId);
        else if (ui.visible) saveRecordNow();
        if (ui.visible) {
          ui.visible = false;
          exitBoxMode();
        }
        ui.currentBatchId = key;
        renderPages();
        hideViewer();
        notifyOpen(false);
        return;
      }
      if (ui.currentBatchId && ui.currentBatchId !== key) saveRecordFor(ui.currentBatchId);
      ui.currentBatchId = key;
      var rec = recordOf(key);
      ui.visible = true;
      ui.suspended = false;
      exitBoxMode();
      renderPages();
      syncGeometry();
      ui.zoom = clamp(num(rec.zoom, 1), MIN_ZOOM, MAX_ZOOM);
      showViewer();
      restoreScroll(rec);
      notifyOpen(true);
    }

    function hideInner(notify) {
      if (!ui.visible) return;
      saveRecordNow();
      ui.visible = false;
      ui.suspended = false;
      exitBoxMode();
      hideViewer();
      if (notify !== false) notifyOpen(false);
    }

    function show() {
      if (ui.visible) return;
      loadRecords();
      var key = currentBatchKey();
      var pages = pageList();
      if (!pages.length) {
        toast("这个批次没有原卷页图", "error");
        notifyOpen(false);
        return;
      }
      buildRoot();
      bindWindow();
      if (ui.currentBatchId !== key || !ui.pages.length) {
        ui.currentBatchId = key;
        renderPages();
      }
      var rec = recordOf(key);
      ui.visible = true;
      ui.suspended = false;
      ui.zoom = clamp(num(rec.zoom, 1), MIN_ZOOM, MAX_ZOOM);
      showViewer();
      restoreScroll(rec);
      notifyOpen(true);
    }

    function hide() {
      hideInner(true);
    }

    function toggle() {
      if (ui.visible) hide();
      else show();
    }

    function setOpen(open) {
      if (open) {
        if (state && state.mode !== "review") { notifyOpen(false); return; }
        if (ui.visible) return;
        show();
      } else if (ui.visible) {
        hide();
      }
    }

    function onModeChange(mode) {
      loadRecords();
      if (!state) return;
      if (mode !== "review") {
        if (ui.visible) {
          ui.suspended = true;
          saveRecordNow();
          ui.visible = false;
          exitBoxMode();
          hideViewer();
          notifyOpen(false);
        }
        updateToggle();
        return;
      }
      if (!pageList().length) {
        if (ui.visible) hideInner(false);
        updateToggle();
        return;
      }
      // 只有“同一批次从对比/重题池返回”才恢复挂起状态；换批次交给 enterBatch。
      if (ui.suspended && ui.currentBatchId === currentBatchKey()) {
        ui.suspended = false;
        ui.visible = true;
        renderPages();
        syncGeometry();
        ui.zoom = clamp(num(recordOf(currentBatchKey()).zoom, 1), MIN_ZOOM, MAX_ZOOM);
        showViewer();
        restoreScroll(recordOf(currentBatchKey()));
        notifyOpen(true);
        return;
      }
      ui.suspended = false;
      updateToggle();
    }

    // ---------- 框选模式 ----------

    function currentItemIndex(meta) {
      if (meta && meta.index != null) {
        var index = Number(meta.index);
        if (isFinite(index) && index >= 0 && state && state.items && state.items[index]) return index;
      }
      if (state && state.items && state.items[state.active]) return state.active;
      return -1;
    }

    function clickEntry(action) {
      if (ui.box && ui.box.action === action) {
        cancelBoxMode("已取消框选。");
        return;
      }
      if (isBusy()) {
        toast("AI 正在处理，稍后再框选", "error");
        return;
      }
      var index = state && state.items ? (state.items[state.active] ? state.active : -1) : -1;
      if (action !== "split" && index < 0) {
        toast("先在画布上选一道题，再点【" + (ACTION_LABELS[action] || action) + "】", "error");
        if (deps.dockWarn) dockWarn("还没有选中题目：请先点选一道题再使用该入口。");
        return;
      }
      enterBoxMode(action, { index: index, button: ui.tools[action] || null });
    }

    function setToolActive(action) {
      Object.keys(ui.tools).forEach(function (key) {
        var on = key === action;
        ui.tools[key].setAttribute("aria-pressed", on ? "true" : "false");
        if (ui.tools[key].classList) ui.tools[key].classList.toggle("is-on", on);
      });
    }

    function setHint(text) {
      if (ui.status) ui.status.textContent = text || "";
      if (ui.boxhint) ui.boxhint.textContent = text || "";
    }

    function legacySelectionOf(piece) {
      if (!piece) return null;
      var pages = ui.pages || [];
      var metrics = support.stripMetrics(pages);
      var page = null;
      for (var i = 0; i < pages.length; i += 1) {
        if (pages[i].index === piece.pageIndex) { page = pages[i]; break; }
      }
      if (!page) {
        for (var j = 0; j < metrics.items.length; j += 1) {
          var it = metrics.items[j];
          if (piece.y >= it.top && piece.y <= it.top + it.height) { page = it.page; break; }
        }
      }
      if (!page) return null;
      var item = null;
      for (var k = 0; k < metrics.items.length; k += 1) {
        if (metrics.items[k].page === page || metrics.items[k].page.index === page.index) {
          item = metrics.items[k]; break;
        }
      }
      var offLeft = item ? item.left : 0;
      var offTop = item ? item.top : 0;
      return {
        pageIndex: page.index,
        pageNo: page.pageNo,
        x: piece.x - offLeft,
        y: piece.y - offTop,
        w: piece.w,
        h: piece.h,
        boxWidth: page.displayWidth,
        boxHeight: page.displayHeight
      };
    }

    function selectionHint() {
      var count = ui.selections.length;
      if (!count) return "";
      if (count > 1) {
        return "已选 " + count + " 块，回车拼接并确认；按住 Ctrl 拖可继续追加；Esc 取消。";
      }
      var piece = ui.selections[0];
      var width = Math.round(piece.w);
      var height = Math.round(piece.h);
      if (ui.box && ui.box.action === "split") {
        return "选中了 " + width + "×" + height
          + " 像素：送 AI 识别点【AI 识别新建】，不送 AI 自己手输代码点【手动新建】；按住 Ctrl 拖可再截一块；Esc 取消。";
      }
      return "选中了 " + width + "×" + height
        + " 像素，双击或点【确认框选】确认；按住 Ctrl 拖可再截一块；Esc 取消。";
    }

    function paintCurrentSelections() {
      support.paintSelections(ui.pages, ui.box ? ui.selections : [],
        ui.boxDrag && ui.boxDrag.preview ? ui.boxDrag.preview : null);
    }

    function clearAllSelectionEls() {
      if (ui.pages) ui.pages.forEach(function (page) { clearSelectionEl(page); });
    }

    function refreshBoxbar() {
      var count = ui.selections.length;
      if (ui.boxbar) ui.boxbar.hidden = !(ui.box && count > 0);
      if (count > 0) setHint(selectionHint());
    }

    function enterBoxMode(action, meta) {
      if (!ui.visible) show();
      if (!ui.visible) return false;
      if (!ACTION_LABELS[action]) return false;
      var info = Object.assign({}, meta || {});
      ui.box = { action: action, meta: info, index: currentItemIndex(info), button: info.button || null };
      ui.selections = [];
      ui.boxDrag = null;
      ui.confirming = false;
      if (ui.root) {
        ui.root.setAttribute("data-box-mode", "true");
        ui.root.setAttribute("data-box-action", action);
      }
      if (ui.boxbar) ui.boxbar.hidden = true;
      // 新增切题分流：AI 识别新建 / 手动新建空题位（不送 AI）。
      if (ui.boxOk) {
        ui.boxOk.textContent = action === "split" ? "AI 识别新建"
          : (action === "split_manual" ? "手动新建" : "确认框选");
        ui.boxOk.title = action === "split"
          ? "把框选图送 AI 识别，直接生成题目代码" : "确认当前框选";
      }
      if (ui.boxManual) ui.boxManual.hidden = action !== "split";
      clearAllSelectionEls();
      setToolActive(action);
      setHint(ACTION_HINTS[action] || "在原卷拖框框选（按住 Ctrl 可追加多块）；Esc 取消。");
      if (ui.viewport && ui.viewport.focus) {
        try { ui.viewport.focus({ preventScroll: true }); } catch (error) { /* 聚焦失败不挡框选 */ }
      }
      return true;
    }

    function exitBoxMode() {
      ui.box = null;
      ui.boxDrag = null;
      ui.selections = [];
      ui.confirming = false;
      if (ui.pages) ui.pages.forEach(function (page) { clearSelectionEl(page); });
      if (ui.root) {
        ui.root.setAttribute("data-box-mode", "false");
        ui.root.removeAttribute("data-box-action");
      }
      if (ui.boxbar) ui.boxbar.hidden = true;
      if (ui.boxManual) ui.boxManual.hidden = true;
      setToolActive("");
      setHint("");
    }

    function cancelBoxMode(message) {
      var hadBox = Boolean(ui.box);
      exitBoxMode();
      if (hadBox) {
        if (ui.status) ui.status.textContent = message || "";
        if (message && deps.dock && typeof deps.dock === "function") deps.dock(message);
      }
    }

    function clearSelectionEl(page) {
      support.clearSelectionEl(page);
    }

    function paintSelection(page, sel) {
      support.paintSelection(page, sel);
    }

    function onBoxDown(event, page) {
      if (!ui.box || ui.confirming || ui.boxDrag) return;
      if (event.button != null && event.button !== 0) return;
      var append = Boolean(event.ctrlKey || event.metaKey);
      var pt = support.stripPoint(page, event, ui.pages);
      // 双击确认的前两下会落在选区里：先保留旧选区，真拖动起来才替换；Ctrl 拖可以追加到任意位置。
      var insideExisting = ui.selections.length > 0 && support.pointInsidePieces(ui.selections, pt);
      if (!append && insideExisting) {
        // 允许从旧选区内直接拖出新手势；只有超过最小框时才替换，避免双击时把选区清掉。
      } else if (!append) {
        ui.selections = [];
        clearAllSelectionEls();
      }
      if (event.preventDefault) event.preventDefault();
      if (event.stopPropagation) event.stopPropagation();
      ui.boxDrag = {
        page: page,
        append: append,
        replaceInside: !append && insideExisting,
        start: { x: pt.x, y: pt.y },
        preview: null,
        boxWidth: Number(pt.rect && pt.rect.width) || page.displayWidth || DEFAULT_PAGE_W,
        boxHeight: Number(pt.rect && pt.rect.height) || page.displayHeight || DEFAULT_PAGE_H
      };
      if (!ui.boxDrag.replaceInside && ui.boxbar) ui.boxbar.hidden = true;
      paintCurrentSelections();
    }

    function onResizeDown(edge, event) {
      if (!ui.visible || ui.box || ui.confirming || !ui.frameReady) return;
      if (event && event.button != null && event.button !== 0) return;
      if (ui.frameResize || ui.pan) return;
      var frame = ui.frame;
      ui.frameResize = {
        edge: edge === "top" ? "top" : "bottom",
        startY: Number(event && event.clientY) || 0,
        startTop: frame.top,
        startHeight: frame.height,
        startBottom: frame.top + frame.height
      };
      if (ui.root && ui.root.classList) ui.root.classList.add("is-resizing-height");
      if (event && event.preventDefault) event.preventDefault();
      if (event && event.stopPropagation) event.stopPropagation();
    }

    function onWindowMove(event) {
      if (ui.frameResize) {
        var resize = ui.frameResize;
        var rdy = Number(event.clientY) - resize.startY;
        var vh = Number(win.innerHeight) || 800;
        var nextFrame = {
          left: ui.frame.left, top: ui.frame.top,
          width: ui.frame.width, height: ui.frame.height
        };
        if (resize.edge === "bottom") {
          nextFrame.top = resize.startTop;
          nextFrame.height = clamp(resize.startHeight + rdy, MIN_FRAME_HEIGHT,
            Math.max(MIN_FRAME_HEIGHT, vh - resize.startTop));
        } else {
          var maxH = Math.max(MIN_FRAME_HEIGHT, resize.startBottom);
          nextFrame.height = clamp(resize.startHeight - rdy, MIN_FRAME_HEIGHT, maxH);
          nextFrame.top = resize.startBottom - nextFrame.height;
        }
        ui.frame = clampFrame(nextFrame);
        ui.frameTouched = true;
        applyFrame();
        // 窗口变高/变矮后纵向可滚范围跟着变，立刻把纸带钳回可见范围并重画。
        clampScroll();
        applyPan();
        rememberScroll();
        if (event.preventDefault) event.preventDefault();
        return;
      }
      if (ui.pan) {
        var dx = Number(event.clientX) - ui.pan.x;
        var dy = Number(event.clientY) - ui.pan.y;
        // 小手上下/左右挪动的是整块原卷弹窗蒙版：上边界、下边界与呼吸灯一起跟着走。
        ui.frame = clampFrame({
          left: ui.pan.left + dx, top: ui.pan.top + dy,
          width: ui.frame.width, height: ui.frame.height
        });
        ui.frameTouched = true;
        applyFrame();
        rememberScroll();
        if (event.preventDefault) event.preventDefault();
        return;
      }
      if (ui.boxDrag && ui.box) {
        var drag = ui.boxDrag;
        var pt = support.stripPoint(drag.page, event, ui.pages);
        var piece = {
          pageIndex: drag.page.index,
          x: Math.min(drag.start.x, pt.x),
          y: Math.min(drag.start.y, pt.y),
          w: Math.abs(pt.x - drag.start.x),
          h: Math.abs(pt.y - drag.start.y)
        };
        if (drag.replaceInside) {
          if (piece.w >= MIN_BOX && piece.h >= MIN_BOX) {
            ui.selections = [];
            clearAllSelectionEls();
            drag.replaceInside = false;
            drag.preview = piece;
            if (ui.boxbar) ui.boxbar.hidden = true;
          } else {
            drag.preview = null;
          }
        } else {
          drag.preview = piece;
        }
        paintCurrentSelections();
        if (event.preventDefault) event.preventDefault();
      }
    }

    function onWindowUp(event) {
      if (ui.frameResize) {
        ui.frameResize = null;
        if (ui.root && ui.root.classList) ui.root.classList.remove("is-resizing-height");
        rememberScroll();
        syncPortalRect(true);
        return;
      }
      if (ui.pan) {
        ui.pan = null;
        if (ui.root && ui.root.classList) ui.root.classList.remove("is-panning");
        rememberScroll();
        syncPortalRect(true);
        return;
      }
      if (!ui.boxDrag || !ui.box) return;
      if (event && event.button != null && event.button !== 0) return;
      var drag = ui.boxDrag;
      ui.boxDrag = null;
      var piece = drag.preview;
      if (!piece || !(piece.w >= MIN_BOX) || !(piece.h >= MIN_BOX)) {
        // 取消这次拖框：Ctrl 追加 / 在旧选区内轻点（双击前奏）都保留已有选区。
        paintCurrentSelections();
        if (ui.selections.length) {
          refreshBoxbar();
        } else {
          if (ui.boxbar) ui.boxbar.hidden = true;
          setHint("框太小了，再拖一次。");
        }
        return;
      }
      ui.selections = drag.append ? ui.selections.concat([piece]) : [piece];
      paintCurrentSelections();
      refreshBoxbar();
    }

    function onWindowCancel() {
      if (ui.frameResize) {
        ui.frameResize = null;
        if (ui.root && ui.root.classList) ui.root.classList.remove("is-resizing-height");
      }
      if (ui.pan) {
        ui.pan = null;
        if (ui.root && ui.root.classList) ui.root.classList.remove("is-panning");
      }
      if (ui.boxDrag) {
        ui.boxDrag = null;
        paintCurrentSelections();
        if (ui.selections.length) refreshBoxbar();
        else {
          if (ui.boxbar) ui.boxbar.hidden = true;
          setHint("这次拖拽被打断了，再拖一次。");
        }
      }
    }

    function hasOpenModal() {
      try {
        if (!doc || typeof doc.querySelector !== "function") return false;
        return Boolean(doc.querySelector(".ed-modal:not([hidden]), .ep-modal:not([hidden])"));
      } catch (error) { return false; }
    }

    function onKeyDown(event) {
      var isEsc = event.key === "Escape" || event.key === "Esc";
      if (isEsc) {
        // 浮窗上层还有弹窗/确认框时，Esc 先归它关，不能顺手把原卷浮窗也收了。
        if (hasOpenModal()) return;
        if (ui.box) {
          if (event.preventDefault) event.preventDefault();
          if (event.stopPropagation) event.stopPropagation();
          cancelBoxMode("已取消框选。");
          return;
        }
        if (ui.visible) {
          // 只有鼠标在原卷蒙版上方时，Esc 才最小化蒙版；鼠标在两栏时 Esc 归两栏/宿主。
          if (!ui.overMask) return;
          if (event.preventDefault) event.preventDefault();
          if (event.stopPropagation) event.stopPropagation();
          hide();
          return;
        }
        return;
      }
      if (!ui.box) return;
      if (event.key === "Enter") {
        if (!ui.selections.length) return;
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
        confirmSelection();
      }
    }

    function regionForSelection() {
      var slices = support.regionsForPieces(ui.selections, ui.pages);
      return slices.length ? slices[0] : null;
    }

    function api() {
      if (typeof cropApi === "function") return cropApi();
      return cropApi;
    }

    function cropPage(page, region, meta) {
      return support.cropPage(page, region, meta, api(), deps.cropRegion);
    }

    function confirmSelection(manual) {
      if (!ui.box || !ui.selections.length || ui.confirming) return;
      var useManual = Boolean(manual) && ui.box.action === "split";
      if (!useManual && isBusy()) {
        setHint("AI 正在处理，稍后再确认框选。");
        return;
      }
      var slices = support.regionsForPieces(ui.selections, ui.pages);
      if (!slices.length) {
        setHint("这次框选的坐标没算出来，请再拖一次。");
        return;
      }
      var first = slices[0];
      var firstPage = first.page;
      if (!firstPage) return;
      var box = ui.box;
      var action = useManual ? "split_manual" : box.action;
      var pieceCount = ui.selections.length;
      var legacyFirst = legacySelectionOf(ui.selections[0]);
      ui.confirming = true;
      if (ui.boxbar && ui.boxhint) ui.boxhint.textContent = "正在裁图…";
      support.cropPieces(slices, api(), deps.cropRegion, doc).then(function (cropped) {
        var payload = {
          dataUrl: cropped.dataUrl,
          width: Number(cropped.width) || first.region.w,
          height: Number(cropped.height) || first.region.h,
          region: first.region,
          pageIndex: first.pageIndex,
          pageNo: first.pageNo,
          pageUri: first.pageUri,
          page: firstPage,
          display: legacyFirst ? Object.assign({}, legacyFirst) : null,
          pieces: slices.map(function (slice, at) {
            return {
              order: at + 1,
              pageIndex: slice.pageIndex,
              pageNo: slice.pageNo,
              pageUri: slice.pageUri,
              region: Object.assign({}, slice.region),
              display: slice.display ? Object.assign({}, slice.display) : null
            };
          })
        };
        ui.confirming = false;
        exitBoxMode();
        if (deps.dock) {
          if (slices.length > 1) {
            deps.dock("已框选原卷 " + pieceCount + " 块（" + slices.length
              + " 个页面切片），拼接为 " + payload.width + "×" + payload.height + " 像素。");
          } else {
            deps.dock("已框选原卷第 " + first.pageNo + " 页 "
              + payload.width + "×" + payload.height + " 像素。");
          }
        }
        return Promise.resolve(onConfirm(action, payload, box.meta || {}, box.button)).catch(function (error) {
          dockWarn((ACTION_LABELS[action] || "框选动作") + "失败："
            + ((error && error.message) || "未知原因"));
        });
      }, function (error) {
        ui.confirming = false;
        setHint("裁图失败：" + ((error && error.message) || "未知原因") + "，可再试一次。");
        dockWarn("原卷裁图失败：" + ((error && error.message) || "未知原因"));
      });
    }

    // ---------- 平移 / 缩放 ----------

    function onPanDown(event) {
      if (ui.box || ui.confirming || !ui.visible) return;
      if (event.button != null && event.button !== 0) return;
      if (ui.pan) return;
      var target = event.target;
      if (target && target.closest) {
        var button = target.closest("button, input, select, textarea");
        if (button) return;
      }
      ui.pan = {
        x: Number(event.clientX) || 0,
        y: Number(event.clientY) || 0,
        left: Number(ui.frame && ui.frame.left) || 0,
        top: Number(ui.frame && ui.frame.top) || 0
      };
      if (ui.root && ui.root.classList) ui.root.classList.add("is-panning");
      if (event.preventDefault) event.preventDefault();
    }

    function onWheel(event) {
      if (!ui.visible || !ui.viewport) return;
      // 监听挂在只吃纸带子节点的 viewport 上：滚轮落在原卷蒙版（纸页）上才会冒泡到这里；
      // 落在渲染栏/代码栏上的滚轮根本进不来，照常滚它们自己的内容。
      if (event.preventDefault) event.preventDefault();
      var deltaY = Number(event.deltaY) || 0;
      var deltaX = Number(event.deltaX) || 0;
      if (event.ctrlKey || event.metaKey) {
        var oldZoom = ui.zoom;
        var factor = deltaY < 0 ? 1.12 : (deltaY > 0 ? 1 / 1.12 : 1);
        var nextZoom = clamp(oldZoom * factor, MIN_ZOOM, MAX_ZOOM);
        if (nextZoom === oldZoom) return;
        // 缩放中心＝整个蒙版可视窗口的中心，而不是鼠标位置。
        var frame = ui.frame || {};
        var px = (Number(frame.width) || support.viewportWidth(ui.viewport)) / 2;
        var py = (Number(frame.height) || Number(win.innerHeight) || 400) / 2;
        var oldBaseLeft = ui.baseLeft;
        var contentX = ui.scrollLeft + px - oldBaseLeft;
        var contentY = ui.scrollTop + py - ui.baseTop;
        var ratio = nextZoom / oldZoom;
        ui.zoom = nextZoom;
        boardApi.applyZoom(nextZoom);
        layoutPages(false);
        // 窗口宽度随纸宽收放后，按缩放后的新窗口中心反算纸带偏移（窗口居中于原中心）。
        var newPx = (Number(ui.frame && ui.frame.width) || Number(frame.width)) / 2;
        var newPy = (Number(ui.frame && ui.frame.height) || Number(frame.height)) / 2;
        ui.scrollLeft = contentX * ratio + ui.baseLeft - newPx;
        ui.scrollTop = contentY * ratio + ui.baseTop - newPy;
        applyPan();
        rememberScroll();
        persistRecords();
        return;
      }
      if (event.deltaMode === 1) deltaY *= 16;
      else if (event.deltaMode === 2) deltaY *= Math.max(1, Number(win.innerHeight) || 600);
      // 蒙版窗口内滚动：滚到末页底/左右纸边停住，绝不把纸带滚出窗口露空底。
      ui.scrollTop = (Number(ui.scrollTop) || 0) + deltaY;
      if (deltaX) ui.scrollLeft = (Number(ui.scrollLeft) || 0) + deltaX;
      applyPan();
      rememberScroll();
    }

    function destroy() {
      if (boardApi) boardApi.destroy();
      ui.listeners.forEach(function (entry) {
        if (entry.target && entry.target.removeEventListener) {
          entry.target.removeEventListener(entry.type, entry.handler, entry.options);
        }
      });
      ui.listeners = [];
      if (ui.root && ui.root.parentNode) ui.root.parentNode.removeChild(ui.root);
      ui.root = null;
    }

    // 初次挂载后即拥有根节点，方便外部在批次切换前后直接调用 sync。
    buildRoot();
    bindWindow();

    return {
      show: show, hide: hide, open: show, close: hide, toggle: toggle, setOpen: setOpen,
      minimize: function (on) { if (on === false) show(); else hide(); },
      isOpen: function () { return Boolean(ui.visible); },
      isVisible: function () { return Boolean(ui.visible); },
      isMinimized: function () { return !ui.visible; },
      onModeChange: onModeChange,
      enterBatch: enterBatch,
      enterBoxMode: enterBoxMode,
      cancelBoxMode: cancelBoxMode,
      boxMode: function () { return ui.box ? ui.box.action : ""; },
      getSelection: function () {
        var legacy = ui.selections && ui.selections.length ? legacySelectionOf(ui.selections[0]) : null;
        return legacy ? Object.assign({}, legacy) : null;
      },
      getSelections: function () {
        return (ui.selections || []).map(function (piece) { return Object.assign({}, piece); });
      },
      confirmSelection: confirmSelection,
      regionForSelection: regionForSelection,
      zoom: function () { return ui.zoom; },
      setZoom: function (value) {
        ui.zoom = clamp(num(value, 1), MIN_ZOOM, MAX_ZOOM);
        boardApi.applyZoom(ui.zoom);
        layoutPages(false);
        applyPan();
        rememberScroll();
      },
      scroll: function () { return { left: ui.scrollLeft, top: ui.scrollTop }; },
      getRecord: function () { return Object.assign({}, recordOf(currentBatchKey())); },
      geometry: function () { syncGeometry(); return Object.assign({}, ui.geom); },
      setGeometry: function () { syncGeometry(); layoutPages(false); },
      resetForTest: destroy,
      currentBatchId: function () { return ui.currentBatchId; },
      pages: function () { return ui.pages.slice(); },
      root: function () { return ui.root; }
    };
  }

  global.JzoEditorOriginViewer = {
    create: create,
    notifyPortalOff: function () {
      portalHooks.forEach(function (hook) {
        try { hook(); } catch (error) { /* 逐帧兜底 */ }
      });
    }
  };
})(window);
