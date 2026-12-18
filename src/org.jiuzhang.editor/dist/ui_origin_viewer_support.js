/**
 * ui_origin_viewer_support.js —— 原卷浮窗的纯几何、页图 DOM 与坐标换算。
 * 不碰网络、不碰 AI；只给 ui_origin_viewer.js 提供可测的底层。
 */
(function (global) {
  "use strict";

  var DEFAULT_PAGE_W = 1000;
  var DEFAULT_PAGE_H = 1400;
  var PAGE_GAP = 0;
  var MIN_W = 220;
  var MIN_H = 180;
  var MIN_BOX = 6;
  var MIN_ZOOM = 0.2;
  var MAX_ZOOM = 6;
  var ACTION_LABELS = {
    split: "新增切题",
    ai_ocr: "AI识题",
    solution_ocr: "截图解析",
    illustration: "添加配图",
    recrop: "重新切图"
  };
  var ACTION_HINTS = {
    split: "在原卷上拖框框住要新增的题目，双击或点【确认框选】；Esc 取消。",
    ai_ocr: "框住整道题，双击或点【确认框选】后 AI 识别题干与选项；Esc 取消。",
    solution_ocr: "框住原卷解析区域，双击或点【确认框选】后回填答案与解析；Esc 取消。",
    illustration: "框住要插入的配图区域，双击或点【确认框选】插入到渲染栏光标处；Esc 取消。",
    recrop: "框住新的配图区域，双击或点【确认框选】原地替换这张配图；Esc 取消。"
  };

  function clamp(value, min, max) {
    if (max < min) return min;
    return Math.min(max, Math.max(min, value));
  }

  function num(value, fallback) {
    var parsed = Number(value);
    return isFinite(parsed) ? parsed : fallback;
  }

  function dimsOf(page) {
    var width = Number(page && page.naturalWidth) || Number(page && page.width) || DEFAULT_PAGE_W;
    var height = Number(page && page.naturalHeight) || Number(page && page.height) || DEFAULT_PAGE_H;
    return { w: width > 0 ? width : DEFAULT_PAGE_W, h: height > 0 ? height : DEFAULT_PAGE_H };
  }

  function sourceRect(sourcePaneEl, doc, win) {
    var pane = sourcePaneEl || (doc && doc.getElementById && doc.getElementById("edPaneSource"));
    if (pane && pane.getBoundingClientRect) {
      var rect = pane.getBoundingClientRect();
      if (rect && Number(rect.width) > 0 && Number(rect.height) > 0) return rect;
    }
    var vw = num(win.innerWidth, 1200);
    var vh = num(win.innerHeight, 800);
    return { left: 0, top: 0, width: Math.round(vw * 0.34), height: vh };
  }

  function defaultGeometry(sourcePaneEl, doc, win) {
    var rect = sourceRect(sourcePaneEl, doc, win);
    return {
      left: Math.round(Number(rect.left || 0) + 12),
      top: Math.round(Number(rect.top || 0) + 12),
      width: Math.max(MIN_W, Math.min(640, Math.round(Number(rect.width) * 0.5))),
      height: Math.max(MIN_H, Math.min(640, Math.round(Number(rect.height) * 0.5)))
    };
  }

  function clampGeometry(geom, win) {
    var vw = num(win.innerWidth, 1200);
    var vh = num(win.innerHeight, 800);
    var width = clamp(Math.round(num(geom.width, MIN_W)), MIN_W, Math.max(MIN_W, vw - 8));
    var height = clamp(Math.round(num(geom.height, MIN_H)), MIN_H, Math.max(MIN_H, vh - 8));
    var left = clamp(Math.round(num(geom.left, 12)), 8 - width + 60, Math.max(8, vw - 60));
    var top = clamp(Math.round(num(geom.top, 12)), 0, Math.max(0, vh - 40));
    return { left: left, top: top, width: width, height: height };
  }

  function viewportWidth(viewport) {
    if (!viewport) return 360;
    var width = Number(viewport.clientWidth) || 0;
    if (width <= 0 && viewport.getBoundingClientRect) {
      var rect = viewport.getBoundingClientRect();
      width = Number(rect && rect.width) || 0;
    }
    return width > 0 ? width : 360;
  }

  function pagePoint(page, event) {
    var rect = null;
    if (page.pageEl && page.pageEl.getBoundingClientRect) {
      var candidate = page.pageEl.getBoundingClientRect();
      if (candidate && Number(candidate.width) > 0 && Number(candidate.height) > 0) rect = candidate;
    }
    if (!rect && page.layerEl && page.layerEl.getBoundingClientRect) {
      var layerRect = page.layerEl.getBoundingClientRect();
      if (layerRect && Number(layerRect.width) > 0) rect = layerRect;
    }
    if (!rect) {
      rect = { left: 0, top: 0, width: page.displayWidth || DEFAULT_PAGE_W, height: page.displayHeight || DEFAULT_PAGE_H };
    }
    return {
      x: clamp(Number(event.clientX) - Number(rect.left || 0), 0, rect.width),
      y: clamp(Number(event.clientY) - Number(rect.top || 0), 0, rect.height),
      rect: rect
    };
  }

  function renderPages(opts) {
    var pages = Array.isArray(opts.pages) ? opts.pages : [];
    var container = opts.container;
    var keep = opts.keep || null;
    if (keep && container.childNodes && container.removeChild) {
      Array.prototype.slice.call(container.childNodes).forEach(function (node) {
        if (node !== keep) container.removeChild(node);
      });
    } else {
      container.textContent = "";
      if (keep && container.appendChild) container.appendChild(keep);
    }
    var built = [];
    if (!pages.length) {
      if (opts.emptyEl) opts.emptyEl.hidden = false;
      return built;
    }
    if (opts.emptyEl) opts.emptyEl.hidden = true;
    pages.forEach(function (raw, index) {
      var uri = opts.safeAssetUri(raw && raw.uri);
      if (!uri) return;
      var pageNo = Number(raw && raw.page) || index + 1;
      var page = {
        index: index,
        pageNo: pageNo,
        uri: uri,
        naturalWidth: Number(raw && raw.width) || 0,
        naturalHeight: Number(raw && raw.height) || 0,
        displayWidth: 0,
        displayHeight: 0,
        pageEl: null,
        imgEl: null,
        layerEl: null,
        selEl: null
      };
      var pageEl = opts.el("div", "ed-origin-page");
      pageEl.setAttribute("data-page-index", String(index));
      pageEl.setAttribute("data-page-no", String(pageNo));
      var img = opts.doc.createElement("img");
      img.className = "ed-origin-img";
      img.src = uri;
      img.alt = "原卷第 " + pageNo + " 页";
      img.draggable = false;
      if (img.addEventListener) {
        img.addEventListener("load", function () {
          if (Number(img.naturalWidth) > 0 && Number(img.naturalHeight) > 0) {
            page.naturalWidth = Number(img.naturalWidth);
            page.naturalHeight = Number(img.naturalHeight);
            if (opts.onLoad) opts.onLoad(page);
          }
        });
        img.addEventListener("error", function () {
          if (img.parentNode && pageEl.classList) pageEl.classList.add("is-error");
        });
      }
      var layer = opts.el("div", "ed-origin-box-layer");
      layer.setAttribute("data-page-index", String(index));
      var sel = opts.el("div", "ed-origin-selection");
      sel.hidden = true;
      pageEl.appendChild(img);
      pageEl.appendChild(layer);
      pageEl.appendChild(sel);
      page.pageEl = pageEl;
      page.imgEl = img;
      page.layerEl = layer;
      page.selEl = sel;
      built.push(page);
      container.appendChild(pageEl);
      if (layer.addEventListener) {
        layer.addEventListener("pointerdown", function (event) { if (opts.onBoxDown) opts.onBoxDown(event, page); });
        layer.addEventListener("mousedown", function (event) { if (opts.onBoxDown) opts.onBoxDown(event, page); });
        layer.addEventListener("dblclick", function (event) { if (opts.onBoxDblClick) opts.onBoxDblClick(event, page); });
      }
    });
    if (!built.length && opts.emptyEl) opts.emptyEl.hidden = false;
    return built;
  }

  function layoutPages(pages, viewWidth, zoom) {
    if (!pages.length) return 0;
    var maxW = 0;
    pages.forEach(function (page) {
      var dim = dimsOf(page);
      if (dim.w > maxW) maxW = dim.w;
    });
    if (!(maxW > 0)) maxW = DEFAULT_PAGE_W;
    var available = Math.max(100, viewWidth - 16);
    var fitScale = available / maxW;
    pages.forEach(function (page) {
      var dim = dimsOf(page);
      var width = Math.max(1, Math.round(dim.w * fitScale * zoom));
      var height = Math.max(1, Math.round(dim.h * fitScale * zoom));
      page.displayWidth = width;
      page.displayHeight = height;
      if (page.pageEl && page.pageEl.style) {
        page.pageEl.style.width = width + "px";
        page.pageEl.style.height = height + "px";
        page.pageEl.style.marginBottom = PAGE_GAP + "px";
      }
      if (page.imgEl && page.imgEl.style) {
        page.imgEl.style.width = width + "px";
        page.imgEl.style.height = height + "px";
      }
    });
    return fitScale;
  }

  function clearSelectionEl(page) {
    if (!page || !page.selEl) return;
    page.selEl.hidden = true;
    if (page.selEl.style) {
      page.selEl.style.left = "0px";
      page.selEl.style.top = "0px";
      page.selEl.style.width = "0px";
      page.selEl.style.height = "0px";
    }
  }

  function paintSelection(page, sel) {
    if (!page || !page.selEl) return;
    page.selEl.hidden = false;
    page.selEl.style.left = Math.round(sel.x) + "px";
    page.selEl.style.top = Math.round(sel.y) + "px";
    page.selEl.style.width = Math.max(0, Math.round(sel.w)) + "px";
    page.selEl.style.height = Math.max(0, Math.round(sel.h)) + "px";
  }

  function regionForSelection(sel, pages) {
    if (!sel) return null;
    var page = (pages || []).filter(function (each) { return each.index === sel.pageIndex; })[0];
    if (!page) return null;
    var dim = dimsOf(page);
    var displayW = Number(sel.boxWidth) || page.displayWidth || dim.w;
    var displayH = Number(sel.boxHeight) || page.displayHeight || dim.h;
    var sx = dim.w / Math.max(1, displayW);
    var sy = dim.h / Math.max(1, displayH);
    var x = clamp(Math.round(sel.x * sx), 0, Math.max(0, dim.w - 1));
    var y = clamp(Math.round(sel.y * sy), 0, Math.max(0, dim.h - 1));
    var w = clamp(Math.round(sel.w * sx), 1, dim.w - x);
    var h = clamp(Math.round(sel.h * sy), 1, dim.h - y);
    return {
      pageIndex: page.index,
      pageNo: page.pageNo,
      pageUri: page.uri,
      region: { x: x, y: y, w: w, h: h },
      naturalWidth: dim.w,
      naturalHeight: dim.h,
      displayWidth: displayW,
      displayHeight: displayH
    };
  }

  function pointInsideSelection(sel, pageIndex, point) {
    return Boolean(sel && sel.pageIndex === pageIndex
      && point.x >= sel.x && point.x <= sel.x + sel.w
      && point.y >= sel.y && point.y <= sel.y + sel.h);
  }

  function geometryFromRecord(rec, sourcePaneEl, doc, win) {
    if (rec && rec.left != null && rec.top != null && rec.width != null && rec.height != null) {
      return { left: rec.left, top: rec.top, width: rec.width, height: rec.height };
    }
    return defaultGeometry(sourcePaneEl, doc, win);
  }

  function cropPage(page, region, meta, crop, fallback) {
    if (crop && typeof crop.loadPageBitmap === "function"
        && typeof crop.cropRegionToDataUrl === "function") {
      return Promise.resolve(crop.loadPageBitmap(page.uri)).then(function (bitmap) {
        if (!bitmap || !(Number(bitmap.width) > 0) || !(Number(bitmap.height) > 0)) {
          throw new Error("原卷页图取不出来");
        }
        var bw = Number(bitmap.width);
        var bh = Number(bitmap.height);
        var adjust = region;
        if (bw !== meta.naturalWidth || bh !== meta.naturalHeight) {
          var rx = bw / Math.max(1, meta.naturalWidth);
          var ry = bh / Math.max(1, meta.naturalHeight);
          adjust = { x: region.x * rx, y: region.y * ry, w: region.w * rx, h: region.h * ry };
        }
        var cropped = crop.cropRegionToDataUrl(bitmap, adjust);
        if (!cropped || !cropped.dataUrl) throw new Error("框选区域没有像素");
        return cropped;
      });
    }
    if (typeof fallback === "function") return Promise.resolve(fallback(page.uri, region, meta));
    return Promise.reject(new Error("裁图通道没有接上"));
  }

  global.JzoEditorOriginViewerSupport = {
    DEFAULT_PAGE_W: DEFAULT_PAGE_W,
    DEFAULT_PAGE_H: DEFAULT_PAGE_H,
    PAGE_GAP: PAGE_GAP,
    MIN_W: MIN_W,
    MIN_H: MIN_H,
    MIN_BOX: MIN_BOX,
    MIN_ZOOM: MIN_ZOOM,
    MAX_ZOOM: MAX_ZOOM,
    ACTION_LABELS: ACTION_LABELS,
    ACTION_HINTS: ACTION_HINTS,
    clamp: clamp,
    num: num,
    dimsOf: dimsOf,
    sourceRect: sourceRect,
    defaultGeometry: defaultGeometry,
    clampGeometry: clampGeometry,
    viewportWidth: viewportWidth,
    pagePoint: pagePoint,
    renderPages: renderPages,
    layoutPages: layoutPages,
    clearSelectionEl: clearSelectionEl,
    paintSelection: paintSelection,
    regionForSelection: regionForSelection,
    pointInsideSelection: pointInsideSelection,
    geometryFromRecord: geometryFromRecord,
    cropPage: cropPage
  };
})(window);
/**
 * 原卷浮层外壳与宿主 portal：全屏透明无边画布。
 * 原卷查看层铺满整个界面（盖在标签栏/侧栏/辅助栏之上），无边框、无矩形浮板、
 * 不裁剪内容；页面图像由 viewer 在整个界面上任意平移/缩放，这里只负责根节点、
 * 宿主顶层 portal（full:false：宿主只露出「原舞台 + 原卷纸带矩形」，插件栏/辅助栏照常可见可点）
 * 与窗口 resize 通知。
 * 单文件不超过 1000 行。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var hostCall = deps.hostCall || function () { return Promise.resolve({}); };
    var rootEl = deps.rootEl || null;
    var onResize = deps.onResize || function () {};
    var boardRect = typeof deps.boardRect === "function" ? deps.boardRect : null;
    var portal = global.JzoEditorSplitBoardPortal
      ? global.JzoEditorSplitBoardPortal.create({
          hostCall: hostCall, root: rootEl, group: "origin", boardPad: 0
        })
      : null;
    var ui = {
      root: null, board: null, head: null,
      zoom: 1, portalOpen: false, bound: false, listeners: [],
      stage: null
    };

    function vw() {
      return Math.max(1, Number(win.innerWidth) || 1200);
    }

    function vh() {
      return Math.max(1, Number(win.innerHeight) || 800);
    }

    function rect() {
      return { left: 0, top: 0, width: vw(), height: vh() };
    }

    /** 上报给宿主 portal 的浮层矩形＝原卷纸带（蒙版）外接框；不是整个视口。 */
    function portalRect() {
      if (boardRect) {
        try {
          var found = boardRect();
          if (found && Number(found.width) > 0 && Number(found.height) > 0) {
            return {
              left: Number(found.left) || 0,
              top: Number(found.top) || 0,
              width: Number(found.width) || 0,
              height: Number(found.height) || 0
            };
          }
        } catch (error) { /* 取不到退回整视口 */ }
      }
      return rect();
    }

    function onWindowResize() {
      if (!ui.root || ui.root.hidden) return;
      try { onResize({ widthChanged: true }); } catch (error) { /* 重排失败不影响浮窗 */ }
    }

    function build() {
      if (ui.root) return shell();
      var root = el("section", "ed-origin-viewer ed-origin-mask");
      root.setAttribute("data-open", "false");
      root.setAttribute("data-box-mode", "false");
      root.hidden = true;
      var board = el("div", "ed-origin-board");
      board.setAttribute("role", "dialog");
      board.setAttribute("aria-label", "原卷画布");
      board.tabIndex = -1;
      root.appendChild(board);
      ((doc && doc.body) || doc).appendChild(root);
      ui.root = root;
      ui.board = board;
      return shell();
    }

    function shell() {
      return { root: ui.root, board: ui.board, resizeTop: null, resizeBottom: null };
    }

    function addWindowListener(type, handler, options) {
      if (!win || !win.addEventListener) return;
      win.addEventListener(type, handler, options);
      ui.listeners.push({ target: win, type: type, handler: handler, options: options });
    }

    function bind() {
      if (ui.bound) return;
      ui.bound = true;
      addWindowListener("resize", onWindowResize);
    }

    function bindHead(head) {
      ui.head = head || null;
    }

    function restore(record, zoom) {
      var rec = record || {};
      ui.zoom = Number(zoom != null ? zoom : rec.zoom) || 1;
      return geometry();
    }

    function applyZoom(zoom) {
      ui.zoom = Number(zoom) || 1;
      return geometry();
    }

    function geometry() {
      return rect();
    }

    function recordFields() {
      return {};
    }

    function baseWidth() {
      return vw();
    }

    function openPortal() {
      var board = portalRect();
      if (!portal) {
        try {
          return Promise.resolve(hostCall("stage.portal", {
            on: true, full: false, board: board
          })).then(function (result) {
            if (!result || result.on !== true) {
              ui.portalOpen = false;
              return { changed: false, stage: null };
            }
            ui.portalOpen = true;
            ui.stage = result.stage || null;
            return { changed: false, stage: result.stage || null };
          }, function () {
            ui.portalOpen = false;
            return { changed: false, stage: null };
          });
        } catch (error) {
          ui.portalOpen = false;
          return Promise.resolve({ changed: false, stage: null });
        }
      }
      return Promise.resolve(portal.open(board)).then(function (result) {
        ui.portalOpen = true;
        // full:false：宿主 clip-path 只露出原舞台 + 原卷纸带矩形，插件栏/辅助栏不被挡住。
        try { portal.update(board, false, true); } catch (error) { /* 忽略 */ }
        ui.stage = result && result.stage ? result.stage : (portal.stage ? portal.stage() : null);
        return { changed: false, stage: ui.stage };
      }, function () {
        // 旧宿主/测试替身没有 preflight 契约时退回直接顶层透明请求（同样只露舞台+纸带）。
        try {
          return Promise.resolve(hostCall("stage.portal", {
            on: true, full: false, board: board
          })).then(function (result) {
            if (!result || result.on !== true) {
              ui.portalOpen = false;
              return { changed: false, stage: null };
            }
            ui.portalOpen = true;
            return { changed: false, stage: result.stage || null };
          }, function () {
            ui.portalOpen = false;
            return { changed: false, stage: null };
          });
        } catch (error) {
          ui.portalOpen = false;
          return Promise.resolve({ changed: false, stage: null });
        }
      });
    }

    function updatePortal(full, immediate) {
      if (!portal || !ui.portalOpen) return Promise.resolve(null);
      try { return Promise.resolve(portal.update(portalRect(), false, immediate)); }
      catch (error) { return Promise.resolve(null); }
    }

    function closePortal() {
      ui.portalOpen = false;
      ui.stage = null;
      if (!portal) {
        try { Promise.resolve(hostCall("stage.portal", { on: false })).catch(function () {}); } catch (error) { /* 忽略 */ }
        return Promise.resolve(null);
      }
      try { return Promise.resolve(portal.close()).catch(function () { return null; }); }
      catch (error) { return Promise.resolve(null); }
    }

    function resetPortal() {
      ui.portalOpen = false;
      ui.stage = null;
      if (portal && typeof portal.reset === "function") {
        try { portal.reset(); } catch (error) { /* 忽略 */ }
      }
    }

    function destroy() {
      ui.listeners.forEach(function (entry) {
        if (entry.target && entry.target.removeEventListener) {
          entry.target.removeEventListener(entry.type, entry.handler, entry.options);
        }
      });
      ui.listeners = [];
      ui.bound = false;
      if (portal && typeof portal.reset === "function") {
        try { portal.reset(); } catch (error) { /* 忽略 */ }
      }
    }

    return {
      bind: bind,
      bindHead: bindHead,
      build: build,
      closePortal: closePortal,
      destroy: destroy,
      geometry: geometry,
      openPortal: openPortal,
      recordFields: recordFields,
      resetPortal: resetPortal,
      restore: restore,
      applyZoom: applyZoom,
      baseWidth: baseWidth,
      isMoved: function () { return false; },
      isPortalOpen: function () { return ui.portalOpen; },
      rect: rect,
      stage: function () { return ui.stage; },
      updatePortal: updatePortal
    };
  }

  global.JzoEditorOriginBoard = { create: create };
})(window);
