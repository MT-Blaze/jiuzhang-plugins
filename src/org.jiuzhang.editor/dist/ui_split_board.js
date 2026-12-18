/**
 * ui_split_board.js —— 悬浮切题画板：整条纸带 + 框选编辑 + 确认/放弃。
 *
 * 所有原卷页接成一条纸带，画板本身就是屏幕：框只认纸带坐标，一次可以框穿两页；
 * 落到存储层时才按页界线机械拆块。Ctrl+滚轮缩放比例记在宿主数据舱里，换批次也生效。
 * 整块独立：删掉 index.html 那颗按钮、本脚本与三份 split_board_* 模块即下架。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var state = deps.coreState.state;
    var dock = deps.dock;
    var dockWarn = deps.dockWarn;
    var errorDetail = deps.errorDetail;
    var hostCall = deps.hostCall;
    var renderAll = deps.renderAll;
    var refreshBatches = deps.refreshBatches;
    var splitPageRegion = deps.splitPageRegion;
    var updatePageRegion = deps.updatePageRegion;
    var splitSpanRegion = deps.splitSpanRegion || function () {
      return Promise.reject(new Error("跨页切题通道没有接上"));
    };
    var updateSpanRegion = deps.updateSpanRegion || function () {
      return Promise.reject(new Error("跨页重切通道没有接上"));
    };
    var closeCrop = deps.closeCrop || function () {};
    var toast = deps.toast;
    var openButton = deps.dom.splitBoardBtnEl;
    // 每题卡片右端的【新增切题】：源码栏事件委托，点哪题只开哪题。
    var sourceBodyEl = deps.dom.sourceBodyEl;
    var boardDom = window.JzoEditorSplitBoardDom
      ? window.JzoEditorSplitBoardDom.create({ el: el }) : null;
    var geom = window.JzoEditorSplitBoardGeom
      ? window.JzoEditorSplitBoardGeom.create() : null;
    var ops = null;

    var MIN_BOX_CSS = 6;          // 新框最小屏幕边长：手抖点一下不算框
    var MIN_REGION = 6;           // 纸带坐标里的最小边长
    var ZOOM_MIN = 0.2;
    var ZOOM_MAX = 5;
    var ZOOM_KEY = "split_board_zoom";
    var ZOOM_SAVE_MS = 260;
    var BORDER = 2;              // 外圈青黛描边宽度（px），外框宽度按内容宽 + 两侧描边算
    var BOARD_MARGIN = 4;        // 浮板离浏览器视口边缘的最小留白
    var BOARD_MIN_HEIGHT = 240;  // 浮板最小高度（px），窗口比这还矮时以视口为准
    var prefsStore = (window.JzoEditorSplitBoardPrefs || window.JzoEditorSplitBoardZoom)
      ? (window.JzoEditorSplitBoardPrefs || window.JzoEditorSplitBoardZoom).create({
        hostCall: hostCall, key: ZOOM_KEY, min: ZOOM_MIN, max: ZOOM_MAX, delay: ZOOM_SAVE_MS
      }) : null;
    // 借宿主全屏 portal 才能把浮板拖到整个屏幕；根节点钉位只用媒体条件，缩回即自动失效。
    var portal = window.JzoEditorSplitBoardPortal
      ? window.JzoEditorSplitBoardPortal.create({
        hostCall: hostCall, root: (deps.dom && deps.dom.root) || null
      }) : null;
    var session = null;

    function clamp(value, min, max) {
      if (max < min) return min;
      return Math.min(max, Math.max(min, value));
    }

    function round1(value) { return Math.round(value * 10) / 10; }

    /** 按真实页号找页下标；页签不是从 1 连续时也不能退化成 pageNo-1。 */
    function pageIndexOf(boardSession, pageNo) {
      var wanted = Number(pageNo) || 1;
      var pages = boardSession.pages || [];
      for (var index = 0; index < pages.length; index += 1) {
        if (Number(pages[index].page) === wanted || Number(pages[index].pageNo) === wanted) {
          return index;
        }
      }
      return clamp(wanted - 1, 0, Math.max(0, pages.length - 1));
    }

    /** 读浮窗偏好（位置/高度/缩放）；宿主慢或读失败最多等 500ms 就按默认值开板。 */
    function readPrefsWithTimeout() {
      if (!prefsStore) return Promise.resolve(null);
      return new Promise(function (resolve) {
        var done = false;
        var timer = window.setTimeout(function () {
          if (done) return;
          done = true;
          resolve(null);
        }, 500);
        function finish(value) {
          if (done) return;
          done = true;
          window.clearTimeout(timer);
          resolve(value || null);
        }
        try {
          prefsStore.read().then(finish, function () { finish(null); });
        } catch (error) { finish(null); }
      });
    }

    function prefNumber(value, positiveOnly) {
      if (value === null || value === undefined || value === "") return null;
      var num = Number(value);
      if (!isFinite(num)) return null;
      if (positiveOnly && !(num > 0)) return null;
      return num;
    }

    function prefsSnapshot(boardSession) {
      if (!boardSession) return null;
      return {
        scale: boardSession.scale,
        x: boardSession.x,
        y: boardSession.y,
        height: boardSession.height
      };
    }

    function savePrefs(boardSession, immediate) {
      if (!prefsStore || !boardSession) return;
      var snapshot = prefsSnapshot(boardSession);
      if (immediate) prefsStore.save(snapshot);
      else prefsStore.queue(snapshot);
    }

    function copyRegion(region) {
      return {
        no: Number(region && region.no) || 0,
        x: Number(region && region.x) || 0,
        y: Number(region && region.y) || 0,
        w: Number(region && region.w) || 0,
        h: Number(region && region.h) || 0,
        label: String((region && region.label) || ""),
        text: String((region && region.text) || ""),
        pending_id: String((region && region.pending_id) || "")
      };
    }

    function copyRect(rect) {
      return {
        x: Number(rect && rect.x) || 0,
        y: Number(rect && rect.y) || 0,
        w: Number(rect && rect.w) || 0,
        h: Number(rect && rect.h) || 0
      };
    }

    function itemOf(pendingId) {
      if (!pendingId) return null;
      var items = Array.isArray(state.items) ? state.items : [];
      for (var index = 0; index < items.length; index += 1) {
        if (String(items[index].pendingId || "") === pendingId) return items[index];
      }
      return null;
    }

    function open(options) {
      if (session) return;
      if (!geom || !boardDom) { toast("切题画板的模块没加载全，画板打不开。", "error"); return; }
      var targetIndex = options && options.index != null ? Number(options.index) : -1;
      if (isNaN(targetIndex) || targetIndex < 0 || !state.items[targetIndex]) targetIndex = -1;
      var anchor = (options && options.anchor) || null;
      var pages = Array.isArray(state.pageImages) ? state.pageImages : [];
      if (!state.batchId) { toast("当前不在批次里，切不了题。", "error"); return; }
      if (!pages.length) { toast("这一批没有原卷页图，切题画板打不开。", "error"); return; }
      for (var index = 0; index < pages.length; index += 1) {
        if (!(Number(pages[index].width) > 0) || !(Number(pages[index].height) > 0)) {
          toast("原卷页图缺少像素尺寸，切题画板打不开。", "error"); return;
        }
      }
      closeCrop();
      var shell = boardDom.buildShell(pages);
      shell.mask.classList.add("is-loading");
      var htmlEl = document.documentElement, bodyEl = document.body;
      var boardSession = {
        shell: shell, pages: boardDom.buildPages(shell, pages),
        rows: [], stripHeight: 0,
        live: [], removed: [], selected: null, drag: null,
        scale: 1, baseWidth: 0, scrollTarget: 0, scrollFrame: 0,
        // 浮板在浏览器视口里的矩形；全局拖动只改 x/y，不改纸带坐标。
        x: 0, y: 18, width: 0, height: 0, dragPos: null, heightDrag: null,
        portal: false, portalStage: null, portalClip: Promise.resolve(null),
        active: true,
        busy: false, partial: false, partialWarned: false,
        prevFocus: document.activeElement, prevHtmlOverflow: htmlEl.style.overflow,
        prevBodyOverflow: bodyEl.style.overflow, prevBodyPadding: bodyEl.style.paddingRight
      };
      session = boardSession;
      document.body.appendChild(shell.mask);
      // 锁死底层滚动：遮罩盖满视口，body/html 同时收走滚动条，滚轮只许画板吃。
      var gap = window.innerWidth - htmlEl.clientWidth;
      htmlEl.style.overflow = "hidden";
      bodyEl.style.overflow = "hidden";
      if (gap > 0) bodyEl.style.paddingRight = gap + "px";
      document.body.classList.add("ed-sb-locked");
      var openOptions = { index: targetIndex, anchor: anchor };
      // 浮窗偏好与宿主 portal 并行取：偏好必须赶在第一次 layout/focus 前就位，
      // 否则持久化的缩放会把已算好的滚动位置甩到别的页上去。
      var prefsPromise = readPrefsWithTimeout();
      // 优先向宿主借顶层 portal（全视口可拖、面板仍可见可用）；旧宿主不认识就退回画布内浮层。
      if (portal) {
        var portalPromise = portal.open(null).then(function (geo) {
          return { ok: true, geo: geo };
        }, function () {
          return { ok: false };
        });
        Promise.all([portalPromise, prefsPromise]).then(function (results) {
          var portalResult = results[0];
          if (session !== boardSession) {
            if (portalResult.ok) portal.close();
            else portal.cancelPrepare();
            return;
          }
          if (portalResult.ok) {
            boardSession.portal = true;
            boardSession.portalStage = portalResult.geo && portalResult.geo.stage
              ? portalResult.geo.stage : null;
          } else {
            portal.cancelPrepare();
            boardSession.portal = false;
          }
          finishOpen(boardSession, openOptions, results[1]);
        });
      } else {
        prefsPromise.then(function (prefs) {
          finishOpen(boardSession, openOptions, prefs);
        });
      }
    }

    /** portal 就绪（或退回画布内）后按当前视口与上次偏好重算尺寸并摆板。 */
    function finishOpen(boardSession, options, prefs) {
      if (session !== boardSession) return;
      var targetIndex = options && options.index != null ? Number(options.index) : -1;
      if (isNaN(targetIndex) || targetIndex < 0 || !state.items[targetIndex]) targetIndex = -1;
      var anchor = (options && options.anchor) || null;
      var vw = window.innerWidth, vh = window.innerHeight;
      var stage = boardSession.portal && boardSession.portalStage ? boardSession.portalStage : null;
      var saved = prefs || {};
      var savedScale = prefNumber(saved.scale, true);
      var savedX = prefNumber(saved.x, false);
      var savedY = prefNumber(saved.y, false);
      var savedHeight = prefNumber(saved.height, true);
      var scale = savedScale !== null ? clamp(savedScale, ZOOM_MIN, ZOOM_MAX) : 1;
      var maxWidth = Math.max(120, vw - BOARD_MARGIN * 2);
      var maxHeight = Math.max(120, vh - BOARD_MARGIN * 2);
      var defaultWidth = Math.min(820, Math.max(200, vw - BOARD_MARGIN * 2));
      var baseHeight = stage && stage.height > 0 ? stage.height - 36 : vh - 36;
      var defaultHeight = Math.min(maxHeight, Math.max(BOARD_MIN_HEIGHT, baseHeight));
      var minHeight = Math.min(BOARD_MIN_HEIGHT, maxHeight);
      boardSession.scale = scale;
      boardSession.baseWidth = Math.max(120, defaultWidth - BORDER * 2);
      var contentWidth = Math.round(boardSession.baseWidth * scale) + BORDER * 2;
      boardSession.width = clamp(contentWidth, Math.min(260, maxWidth), maxWidth);
      boardSession.height = savedHeight !== null
        ? clamp(savedHeight, minHeight, maxHeight) : defaultHeight;
      boardSession.x = savedX !== null ? savedX : (vw - boardSession.width) / 2;
      boardSession.y = savedY !== null ? savedY
        : (stage ? Math.min(18, Math.max(BOARD_MARGIN, (vh - boardSession.height) / 2)) : 18);
      layoutStrip(boardSession);
      var staleCount = ops.loadRegions(boardSession);
      applyScale(boardSession, { silentPortal: true });
      ops.refreshState(boardSession);
      bindBoard(boardSession);
      // 用户存过位置就沿用，不再被当前题卡片挪走；没存过位置才贴卡片左缘。
      if (anchor && savedX === null && savedY === null) alignToAnchor(boardSession, anchor);
      // 再滚到这道题的页、选中它已有的框，第 5 题点开看到的只能是第 5 题。
      if (targetIndex >= 0) focusQuestion(boardSession, targetIndex, anchor);
      if (boardSession.pendingPageNo != null) {
        var pendingIndex = pageIndexOf(boardSession, boardSession.pendingPageNo);
        var pendingRow = boardSession.rows[pendingIndex];
        if (pendingRow) {
          var pendingScroll = boardSession.shell.scroll;
          var pendingMax = Math.max(0, pendingScroll.scrollHeight - pendingScroll.clientHeight);
          var pendingTop = clamp(Math.round(pendingRow.top * boardSession.scale), 0, pendingMax);
          pendingScroll.scrollTop = pendingTop;
          boardSession.scrollTarget = pendingTop;
        }
        boardSession.pendingPageNo = null;
      }
      // 先把浮板矩形报给宿主（裁切轮廓圈到浮板），页图解码完再亮画板。
      boardSession.portalClip = pushPortalRect(boardSession, false, true);
      ops.revealWhenReady(boardSession, boardSession.portalClip);
      if (staleCount) {
        dock("检测到 " + staleCount + " 个框的旧题图与当前框不一致；"
          + "按【⏎ 确认切分】会按最新框重切。");
      }
    }

    /** 失败清单「定位原卷页」：打开浮纸画板并滚到该页页首。 */
    function openAt(pageNo) {
      var wanted = Number(pageNo) || 1;
      open();
      if (!session) return;
      var boardSession = session;
      var scroll = boardSession.shell.scroll;
      var pageIndex = pageIndexOf(boardSession, wanted);
      var row = boardSession.rows[pageIndex];
      if (row) {
        var max = Math.max(0, scroll.scrollHeight - scroll.clientHeight);
        var top = clamp(Math.round(row.top * boardSession.scale), 0, max);
        scroll.scrollTop = top;
        boardSession.scrollTarget = top;
      } else {
        boardSession.pendingPageNo = wanted;
      }
    }

    /** 浮板左缘贴到被点的卡片左缘；越出当前视口可见区就压回 8px 边距内。 */
    function alignToAnchor(boardSession, anchor) {
      if (!anchor || !anchor.getBoundingClientRect) return;
      var board = boardSession.shell.board;
      var width = boardSession.width || (board ? board.offsetWidth : 0);
      if (!width) return;
      var rect = anchor.getBoundingClientRect();
      var vw = window.innerWidth;
      var margin = 8;
      var maxLeft = Math.max(margin, vw - width - margin);
      boardSession.x = clamp(rect.left, margin, maxLeft);
      applyBoardRect(boardSession);
    }

    /** 打开后落到指定题：标题点名、滚到它的页、选中它已有的框。 */
    function focusQuestion(boardSession, index, anchor) {
      var item = state.items[index];
      if (!item) return;
      var pendingId = String(item.pendingId || "");
      var rec = null;
      var pageIndex = -1;
      if (pendingId) {
        boardSession.live.forEach(function (box) {
          if (!rec && String(box.pending_id || "") === pendingId) rec = box;
        });
        boardSession.pages.forEach(function (pageRec, position) {
          if (pageIndex >= 0) return;
          var regions = Array.isArray(pageRec.page.regions) ? pageRec.page.regions : [];
          for (var at = 0; at < regions.length; at += 1) {
            if (String(regions[at] && regions[at].pending_id || "") === pendingId) {
              pageIndex = position;
              return;
            }
          }
        });
      }
      if (pageIndex < 0) {
        var pageNo = Number(item.pageImage && item.pageImage.page) || 1;
        pageIndex = pageIndexOf(boardSession, pageNo);
      }
      if (rec) ops.selectBox(boardSession, rec);
      boardSession.shell.title.textContent = "重新切题 · 第 " + (index + 1) + " 题";
      var scroll = boardSession.shell.scroll;
      var scale = boardSession.scale;
      var scrollRect = scroll.getBoundingClientRect();
      var clientHeight = Math.max(1, scroll.clientHeight);
      var max = Math.max(0, scroll.scrollHeight - clientHeight);
      var top = 0;
      var anchorRect = (anchor && anchor.getBoundingClientRect)
        ? anchor.getBoundingClientRect() : null;
      if (rec) {
        var boxTop = rec.rect.y * scale;
        var boxHeight = rec.rect.h * scale;
        var anchorTop = anchorRect ? anchorRect.top - scrollRect.top : 0;
        // 卡片锚点只有落在滚动区可见范围内才拿来对齐，否则居中并保证选中框完整可见。
        if (anchorRect && anchorTop >= 0 && anchorTop <= clientHeight - 24) {
          top = boxTop - anchorTop;
        } else {
          top = boxTop - Math.max(0, (clientHeight - boxHeight) / 2);
        }
        var lower = Math.max(0, boxTop + boxHeight - clientHeight);
        var upper = Math.min(max, Math.max(0, boxTop));
        if (lower <= upper) top = clamp(top, lower, upper);
        else top = upper;
      } else {
        var row = boardSession.rows[pageIndex];
        if (row) top = row.top * scale;
      }
      scroll.scrollTop = clamp(top, 0, max);
      boardSession.scrollTarget = scroll.scrollTop;
    }

    /** 卡片按钮入口：只认被点卡片自己的 data-index，不读当前题。 */
    function openFor(index, anchor) {
      if (session) return;
      var target = Number(index);
      if (isNaN(target) || target < 0 || !state.items[target]) return;
      open({ index: target, anchor: anchor });
    }

    function boardRect(boardSession) {
      return {
        left: boardSession.x, top: boardSession.y,
        width: boardSession.width, height: boardSession.height
      };
    }

    /** 把外框矩形报给宿主更新裁切轮廓；拖动时由调用方切 full 整屏捕获。 */
    function pushPortalRect(boardSession, wantFull, immediate) {
      if (!portal || !boardSession || !boardSession.portal) return Promise.resolve(null);
      return portal.update(boardRect(boardSession), wantFull, immediate);
    }

    /** 浮板矩形钳在浏览器视口内，并落到 DOM：所有拖动/缩放最终都走这里。 */
    function applyBoardRect(boardSession) {
      var vw = window.innerWidth, vh = window.innerHeight;
      var maxWidth = Math.max(120, vw - BOARD_MARGIN * 2);
      var maxHeight = Math.max(120, vh - BOARD_MARGIN * 2);
      if (!(boardSession.width > 0)) boardSession.width = Math.min(820, maxWidth);
      boardSession.width = clamp(boardSession.width, Math.min(260, maxWidth), maxWidth);
      boardSession.height = clamp(boardSession.height, Math.min(BOARD_MIN_HEIGHT, maxHeight), maxHeight);
      boardSession.x = clamp(boardSession.x, BOARD_MARGIN,
        Math.max(BOARD_MARGIN, vw - boardSession.width - BOARD_MARGIN));
      boardSession.y = clamp(boardSession.y, BOARD_MARGIN,
        Math.max(BOARD_MARGIN, vh - boardSession.height - BOARD_MARGIN));
      var board = boardSession.shell.board;
      board.style.left = Math.round(boardSession.x) + "px";
      board.style.top = Math.round(boardSession.y) + "px";
      board.style.width = Math.round(boardSession.width) + "px";
      board.style.height = Math.round(boardSession.height) + "px";
    }

    function settleScroll(boardSession) {
      var scroll = boardSession.shell.scroll;
      if (!scroll) return;
      var max = Math.max(0, scroll.scrollHeight - scroll.clientHeight);
      boardSession.scrollTarget = clamp(boardSession.scrollTarget, 0, max);
      if (scroll.scrollTop > max) scroll.scrollTop = max;
    }

    function layoutStrip(boardSession) {
      boardSession.rows = geom.layout(boardSession.pages, boardSession.baseWidth);
      boardSession.stripHeight = geom.stripHeight(boardSession.rows);
    }

    function applyScale(boardSession, options) {
      boardSession.shell.pagesEl.style.width =
        Math.round(boardSession.baseWidth * boardSession.scale) + "px";
      boardSession.shell.zoom.textContent = Math.round(boardSession.scale * 100) + "%";
      // 外框随缩放内容撑大：宽度跟住当前纸带宽度（到视口上限为止），不再用固定尺寸裁内容。
      var contentWidth = Math.round(boardSession.baseWidth * boardSession.scale) + BORDER * 2;
      var maxWidth = Math.max(120, window.innerWidth - BOARD_MARGIN * 2);
      boardSession.width = clamp(contentWidth, Math.min(260, maxWidth), maxWidth);
      applyBoardRect(boardSession);
      repaintAll(boardSession);
      var scroll = boardSession.shell.scroll;
      var maxLeft = Math.max(0, scroll.scrollWidth - scroll.clientWidth);
      if (scroll.scrollLeft > maxLeft) scroll.scrollLeft = maxLeft;
      var max = scroll.scrollHeight - scroll.clientHeight;
      boardSession.scrollTarget = clamp(boardSession.scrollTarget, 0, Math.max(0, max));
      if (!(options && options.silentPortal)) {
        pushPortalRect(boardSession, false, Boolean(options && options.immediatePortal));
      }
    }

    function repaintAll(boardSession) {
      boardSession.live.forEach(function (rec) { ops.paintBox(boardSession, rec); });
    }

    // ---------- 手势 ----------

    // ---------- 浮板拖动：整个浏览器视口内自由拖动，钳在视口内 ----------

    function bindPaperDrag(boardSession) {
      var shell = boardSession.shell;
      var start = function (event) {
        if (event.button !== 0 || boardSession.busy) return;
        // 头里的按钮（关闭/缩放）归按钮，不触发拖板。
        if (event.target && event.target.closest && event.target.closest("button")) return;
        boardSession.dragPos = {
          pointerId: event.pointerId,
          startX: event.clientX, startY: event.clientY,
          baseX: boardSession.x, baseY: boardSession.y
        };
        shell.board.classList.add("is-dragging");
        if (shell.head.setPointerCapture && event.pointerId != null) {
          try { shell.head.setPointerCapture(event.pointerId); } catch (error) { /* 捕获失败照常拖 */ }
        }
        // 整屏捕获期间由宿主放开裁切，指针拖出原画布/当前轮廓也不丢事件。
        pushPortalRect(boardSession, true, true);
        event.preventDefault();
      };
      var move = function (event) {
        if (!boardSession.dragPos) return;
        var drag = boardSession.dragPos;
        boardSession.x = drag.baseX + event.clientX - drag.startX;
        boardSession.y = drag.baseY + event.clientY - drag.startY;
        applyBoardRect(boardSession);
        event.preventDefault();
      };
      var stop = function (event) {
        if (!boardSession.dragPos) return;
        boardSession.dragPos = null;
        shell.board.classList.remove("is-dragging");
        if (shell.head.releasePointerCapture && event && event.pointerId != null) {
          try { shell.head.releasePointerCapture(event.pointerId); } catch (error) { /* 已经松开了 */ }
        }
        // 松手立即把裁切轮廓收回到「原舞台 + 浮板新位置」，并记住新位置。
        pushPortalRect(boardSession, false, true);
        savePrefs(boardSession, true);
      };
      shell.head.addEventListener("pointerdown", start);
      shell.head.addEventListener("pointermove", move);
      shell.head.addEventListener("pointerup", stop);
      shell.head.addEventListener("pointercancel", stop);
    }

    // ---------- 纵向高度调整：拖上/下边缘，只改高度不动纸带坐标 ----------

    function onHeightPointerMove(event) {
      var boardSession = session;
      if (!boardSession || !boardSession.heightDrag) return;
      var drag = boardSession.heightDrag;
      var dy = event.clientY - drag.startY;
      var vh = window.innerHeight;
      var maxViewport = Math.max(120, vh - BOARD_MARGIN * 2);
      var minHeight = Math.min(BOARD_MIN_HEIGHT, maxViewport);
      var maxHeight = maxViewport;
      var nextHeight;
      if (drag.edge === "bottom") {
        maxHeight = Math.max(minHeight,
          Math.min(maxHeight, vh - BOARD_MARGIN - drag.startTop));
        nextHeight = clamp(drag.startHeight + dy, minHeight, maxHeight);
        boardSession.height = nextHeight;
        boardSession.y = drag.startTop;
      } else {
        maxHeight = Math.max(minHeight,
          Math.min(maxHeight, drag.startBottom - BOARD_MARGIN));
        nextHeight = clamp(drag.startHeight - dy, minHeight, maxHeight);
        boardSession.height = nextHeight;
        boardSession.y = drag.startBottom - nextHeight;
      }
      applyBoardRect(boardSession);
      settleScroll(boardSession);
      event.preventDefault();
    }

    function onHeightPointerUp(event) {
      var boardSession = session;
      if (!boardSession || !boardSession.heightDrag) return;
      var drag = boardSession.heightDrag;
      boardSession.heightDrag = null;
      boardSession.shell.board.classList.remove("is-resizing-height");
      if (drag.node && drag.node.releasePointerCapture && event && event.pointerId != null) {
        try { drag.node.releasePointerCapture(event.pointerId); } catch (error) { /* 已经松开了 */ }
      }
      // 松手立即把裁切轮廓收回到「原舞台 + 新高度浮板」，并记住新高度与位置。
      pushPortalRect(boardSession, false, true);
      savePrefs(boardSession, true);
      if (event && event.preventDefault) event.preventDefault();
    }

    function bindHeightResize(boardSession) {
      var shell = boardSession.shell;
      var handles = [
        { node: shell.resizeTop, edge: "top" },
        { node: shell.resizeBottom, edge: "bottom" }
      ];
      handles.forEach(function (entry) {
        if (!entry.node) return;
        entry.node.addEventListener("pointerdown", function (event) {
          if (event.button !== 0 || boardSession.busy || boardSession.heightDrag) return;
          boardSession.heightDrag = {
            node: entry.node, edge: entry.edge,
            startY: event.clientY,
            startTop: boardSession.y,
            startHeight: boardSession.height,
            startBottom: boardSession.y + boardSession.height
          };
          shell.board.classList.add("is-resizing-height");
          if (entry.node.setPointerCapture && event.pointerId != null) {
            try { entry.node.setPointerCapture(event.pointerId); } catch (error) { /* 捕获失败照常拖 */ }
          }
          // 拖边可能越过当前联合裁切轮廓：与拖板相同，整屏捕获期间先放开裁切。
          pushPortalRect(boardSession, true, true);
          event.preventDefault();
          event.stopPropagation();
        });
      });
      window.addEventListener("pointermove", onHeightPointerMove, true);
      window.addEventListener("pointerup", onHeightPointerUp, true);
      window.addEventListener("pointercancel", onHeightPointerUp, true);
    }

    /** 点击归属：点浮窗内→激活（键盘/滚轮归浮窗），点浮窗外→失活（全部归底层页面）。 */
    function focusBoard(boardSession) {
      var board = boardSession && boardSession.shell && boardSession.shell.board;
      if (!board) return;
      if (document.activeElement && board.contains(document.activeElement)) return;
      try { board.focus({ preventScroll: true }); }
      catch (error) { try { board.focus(); } catch (ignored) { /* 焦点尽力而为 */ } }
    }

    function setBoardActive(boardSession, active) {
      if (!boardSession || boardSession !== session) return;
      var next = Boolean(active);
      if (boardSession.active === next) return;
      boardSession.active = next;
      var board = boardSession.shell.board;
      board.classList.toggle("is-inactive", !next);
      if (!next && document.activeElement && board.contains(document.activeElement)) {
        try { document.activeElement.blur(); } catch (error) { /* 焦点交回页面 */ }
      }
    }

    function onDocumentPointerDown(event) {
      if (!session) return;
      var boardSession = session;
      var board = boardSession.shell.board;
      var target = event.target;
      var inside = Boolean(board && target
        && (target === board || (board.contains && board.contains(target))));
      if (inside) {
        if (!boardSession.active) setBoardActive(boardSession, true);
        focusBoard(boardSession);
      } else {
        setBoardActive(boardSession, false);
      }
    }

    function onWindowBlur() {
      if (session) setBoardActive(session, false);
    }

    /** 浮窗失活时滚轮落在浮窗上：把滚动交给指针底下那一栏（渲染栏/代码栏），不滚浮窗。 */
    function scrollUnderlyingAt(clientX, clientY, delta, deltaMode) {
      if (!document.elementsFromPoint) return false;
      var nodes = document.elementsFromPoint(clientX, clientY);
      for (var index = 0; index < nodes.length; index += 1) {
        var node = nodes[index];
        if (!node || !node.closest) continue;
        if (node.closest("#edSbMask")) continue;
        var style = window.getComputedStyle(node);
        var overflowY = style.overflowY;
        var scrollable = (overflowY === "auto" || overflowY === "scroll" || overflowY === "overlay")
          && node.scrollHeight > node.clientHeight + 1;
        if (!scrollable) continue;
        var amount = delta;
        if (deltaMode === 1) amount *= 16;
        else if (deltaMode === 2) amount *= node.clientHeight;
        node.scrollTop += amount;
        return true;
      }
      return false;
    }

    function bindBoard(boardSession) {
      var shell = boardSession.shell;
      bindPaperDrag(boardSession);
      bindHeightResize(boardSession);
      shell.mask.addEventListener("wheel", function (event) {
        event.preventDefault();
        if (!boardSession.active) {
          // 浮窗失活：滚轮按指针位置交给底层的那一栏，浮窗原卷不动。
          scrollUnderlyingAt(event.clientX, event.clientY, event.deltaY, event.deltaMode);
          return;
        }
        // 标题 / 底部按钮一带也要滚纸带，不必非把鼠标挪到页面上。
        if (!shell.scroll.contains(event.target)) onWheel(boardSession, event);
      }, { passive: false });
      shell.scroll.addEventListener("wheel", function (event) {
        if (!boardSession.active) return;   // 失活交给 mask 统一转交底层页面
        onWheel(boardSession, event);
      }, { passive: false });
      shell.close.addEventListener("click", function () { discard(boardSession); });
      shell.cancel.addEventListener("click", function () { discard(boardSession); });
      shell.ok.addEventListener("click", function () { ops.save(boardSession); });
      shell.zoomOut.addEventListener("click", function () { zoomBy(boardSession, 1 / 1.2); });
      shell.zoomIn.addEventListener("click", function () { zoomBy(boardSession, 1.2); });
      shell.layer.addEventListener("pointerdown", function (event) {
        onPointerDown(boardSession, event);
      });
      window.addEventListener("pointermove", onPointerMove, true);
      window.addEventListener("pointerup", onPointerUp, true);
      window.addEventListener("pointercancel", onPointerUp, true);
      document.addEventListener("pointerdown", onDocumentPointerDown, true);
      document.addEventListener("keydown", onKey, true);
      window.addEventListener("blur", onWindowBlur);
      window.addEventListener("resize", onResize);
    }

    function unbindBoard(boardSession) {
      if (boardSession.shell.mask && boardSession.shell.mask.parentNode) {
        boardSession.shell.mask.parentNode.removeChild(boardSession.shell.mask);
      }
      document.body.classList.remove("ed-sb-locked");
      window.removeEventListener("pointermove", onHeightPointerMove, true);
      window.removeEventListener("pointerup", onHeightPointerUp, true);
      window.removeEventListener("pointercancel", onHeightPointerUp, true);
      window.removeEventListener("pointermove", onPointerMove, true);
      window.removeEventListener("pointerup", onPointerUp, true);
      window.removeEventListener("pointercancel", onPointerUp, true);
      document.removeEventListener("pointerdown", onDocumentPointerDown, true);
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("blur", onWindowBlur);
      window.removeEventListener("resize", onResize);
    }

    function onPointerDown(boardSession, event) {
      if (event.button !== 0 || boardSession.busy) return;
      var rec = ops.recOfNode(event.target);
      if (rec) {
        if (event.target.closest(".ed-sb-box-x")) {
          event.preventDefault();
          event.stopPropagation();
          ops.removeBox(boardSession, rec);
          return;
        }
        ops.selectBox(boardSession, rec);
        var point = ops.pointOf(boardSession, event.clientX, event.clientY);
        if (!point) return;
        var handle = event.target.closest(".ed-sb-handle");
        boardSession.drag = {
          kind: handle ? "resize" : "move",
          handle: handle ? String(handle.getAttribute("data-handle") || "") : "",
          rec: rec, start: copyRect(rec.rect), startPoint: point, moved: false
        };
        event.preventDefault();
        return;
      }
      ops.selectBox(boardSession, null);
      var start = ops.pointOf(boardSession, event.clientX, event.clientY);
      if (!start) return;
      var temp = el("div", "ed-sb-box is-new is-drawing");
      boardSession.shell.layer.appendChild(temp);
      boardSession.drag = {
        kind: "create", startPoint: start, el: temp, rect: null
      };
      event.preventDefault();
    }

    function onPointerMove(event) {
      if (!session || !session.drag) return;
      var drag = session.drag;
      var point = ops.pointOf(session, event.clientX, event.clientY);
      if (!point) return;
      if (drag.kind === "create") {
        drag.rect = geom.clampRect(geom.rectBetween(drag.startPoint, point),
          session.baseWidth, session.stripHeight);
        paintRect(session, drag.el, drag.rect);
        event.preventDefault();
        return;
      }
      if (drag.kind === "move") {
        var start = drag.start;
        drag.rec.rect.x = clamp(start.x + point.x - drag.startPoint.x,
          0, Math.max(0, session.baseWidth - start.w));
        drag.rec.rect.y = clamp(start.y + point.y - drag.startPoint.y,
          0, Math.max(0, session.stripHeight - start.h));
      } else {
        resizeRect(drag, point, session);
      }
      drag.moved = true;
      if (!drag.rec.isNew) drag.rec.modified = true;
      ops.paintBox(session, drag.rec);
      ops.refreshState(session);
      event.preventDefault();
    }

    function paintRect(boardSession, node, rect) {
      var scale = boardSession.scale;
      node.style.left = (rect.x * scale) + "px";
      node.style.top = (rect.y * scale) + "px";
      node.style.width = (rect.w * scale) + "px";
      node.style.height = (rect.h * scale) + "px";
    }

    function resizeRect(drag, point, boardSession) {
      var start = drag.start;
      var handle = drag.handle;
      var left = start.x;
      var top = start.y;
      var right = start.x + start.w;
      var bottom = start.y + start.h;
      if (handle.indexOf("w") >= 0) left = clamp(point.x, 0, right - MIN_REGION);
      if (handle.indexOf("e") >= 0) right = clamp(point.x, left + MIN_REGION, boardSession.baseWidth);
      if (handle.indexOf("n") >= 0) top = clamp(point.y, 0, bottom - MIN_REGION);
      if (handle.indexOf("s") >= 0) bottom = clamp(point.y, top + MIN_REGION, boardSession.stripHeight);
      drag.rec.rect = {
        x: left, y: top, w: right - left, h: bottom - top
      };
    }

    function onPointerUp(event) {
      if (!session || !session.drag) return;
      var drag = session.drag;
      session.drag = null;
      if (drag.kind === "create") {
        var box = drag.el.getBoundingClientRect();
        if (drag.el.parentNode) drag.el.parentNode.removeChild(drag.el);
        if (!drag.rect) return;
        if (box.width < MIN_BOX_CSS || box.height < MIN_BOX_CSS) return;
        var created = ops.addBox(session, roundRect(drag.rect), {
          no: 0, label: "", text: "", pending_id: ""
        }, true);
        ops.selectBox(session, created);
        ops.refreshState(session);
        return;
      }
      if (!drag.moved) return;
      // 手一松就把坐标收成一位小数：与底座落库口径一致，也免得浮点尾数乱跳。
      drag.rec.rect = roundRect(drag.rec.rect);
      ops.paintBox(session, drag.rec);
      if (!drag.rec.isNew) drag.rec.modified = true;
      ops.refreshState(session);
      event.preventDefault();
    }

    function roundRect(rect) {
      return {
        x: round1(clamp(rect.x, 0, session.baseWidth)),
        y: round1(clamp(rect.y, 0, session.stripHeight)),
        w: round1(rect.w),
        h: round1(rect.h)
      };
    }

    function onWheel(boardSession, event) {
      event.preventDefault();
      if (boardSession.busy) return;
      if (event.ctrlKey || event.metaKey) {
        zoomAt(boardSession, Math.exp(-event.deltaY * 0.0015),
          event.clientX, event.clientY);
        return;
      }
      var delta = event.deltaY;
      if (event.deltaMode === 1) delta *= 16;
      else if (event.deltaMode === 2) delta *= boardSession.shell.scroll.clientHeight;
      if (!boardSession.scrollFrame) {
        boardSession.scrollTarget = boardSession.shell.scroll.scrollTop;
      }
      var max = boardSession.shell.scroll.scrollHeight - boardSession.shell.scroll.clientHeight;
      boardSession.scrollTarget = clamp(boardSession.scrollTarget + delta, 0, Math.max(0, max));
      startScroll(boardSession);
    }

    function startScroll(boardSession) {
      if (boardSession.scrollFrame) return;
      var step = function () {
        boardSession.scrollFrame = 0;
        if (session !== boardSession) return;
        var scroll = boardSession.shell.scroll;
        var diff = boardSession.scrollTarget - scroll.scrollTop;
        if (Math.abs(diff) < 0.5) { scroll.scrollTop = boardSession.scrollTarget; return; }
        scroll.scrollTop += diff * 0.32;
        boardSession.scrollFrame = window.requestAnimationFrame(step);
      };
      boardSession.scrollFrame = window.requestAnimationFrame(step);
    }

    /** Ctrl+滚轮：以鼠标下的纸带点为锚，缩放前后该点纹丝不动。 */
    function zoomAt(boardSession, factor, clientX, clientY) {
      var next = clamp(boardSession.scale * factor, ZOOM_MIN, ZOOM_MAX);
      if (Math.abs(next - boardSession.scale) < 0.001) return;
      var before = boardSession.shell.pagesEl.getBoundingClientRect();
      var oldScale = boardSession.scale;
      var pointX = (clientX - before.left) / oldScale;
      var pointY = (clientY - before.top) / oldScale;
      boardSession.scale = next;
      applyScale(boardSession);
      var after = boardSession.shell.pagesEl.getBoundingClientRect();
      var scroll = boardSession.shell.scroll;
      scroll.scrollLeft += after.left + pointX * next - clientX;
      scroll.scrollTop += after.top + pointY * next - clientY;
      boardSession.scrollTarget = scroll.scrollTop;
      savePrefs(boardSession, false);
    }

    /** 右上 − / ＋：以滚动区中心为锚缩放，纸带与框一起无损跟随。 */
    function zoomBy(boardSession, factor) {
      if (!boardSession || boardSession.busy) return;
      var rect = boardSession.shell.scroll.getBoundingClientRect();
      zoomAt(boardSession, factor, rect.left + rect.width / 2, rect.top + rect.height / 2);
      pushPortalRect(boardSession, false, true);
    }

    function onResize() {
      if (!session) return;
      var boardSession = session;
      // 视口或宿主舞台尺寸变了：只重算外框上限/位置，不改纸带基准坐标。
      boardSession.height = Math.min(boardSession.height,
        Math.max(BOARD_MIN_HEIGHT, window.innerHeight - BOARD_MARGIN * 2));
      applyScale(boardSession, { silentPortal: true });
      if (boardSession.portal) pushPortalRect(boardSession, false, true);
    }
    // ---------- 键盘 ----------
    function onKey(event) {
      if (!session) return;
      if (event.key === "Escape" || event.key === "Esc") {
        ["preventDefault","stopPropagation","stopImmediatePropagation"].forEach(function (n) { if (event[n]) event[n](); });
        discard(session); return;   // 失活也关；与右上角 X 同一条 discard → close
      }
      if (!session.active) return;
      if (event.key === "Tab") {
        var list = Array.prototype.slice.call(session.shell.board.querySelectorAll(
          "button:not([disabled]), [tabindex='0']"
        )).filter(function (node) { return node.offsetParent !== null; });
        if (!list.length) { event.preventDefault(); session.shell.board.focus(); return; }
        var first = list[0];
        var last = list[list.length - 1];
        if (event.shiftKey && (document.activeElement === first
            || document.activeElement === session.shell.board)) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        event.stopPropagation();
        ops.save(session);
        return;
      }
      if (event.key === "Delete" || event.key === "Backspace") {
        if (!session.selected) return;
        event.preventDefault();
        event.stopPropagation();
        ops.removeBox(session, session.selected);
      }
    }
    // ---------- 放弃 / 确认 ----------

    function discard(boardSession) {
      if (boardSession.busy || boardSession !== session) return;
      if (boardSession.partial && !boardSession.partialWarned) {
        boardSession.partialWarned = true;
        toast("已有改动写进了中转站；再按一次 Esc 仍可关闭，但建议按【确认切分】收尾。", "error"); return;
      }
      close();
      dock(boardSession.partial
        ? "切题画板已关闭：此前的部分改动已经落库。"
        : "已放弃本次切题改动，原卷一个字节都没动。");
    }

    function close() {
      var boardSession = session;
      if (!boardSession) return;
      session = null;
      if (prefsStore) prefsStore.flush(prefsSnapshot(boardSession));
      if (boardSession.scrollFrame) {
        window.cancelAnimationFrame(boardSession.scrollFrame);
        boardSession.scrollFrame = 0;
      }
      unbindBoard(boardSession);
      if (portal) portal.close();
      document.documentElement.style.overflow = boardSession.prevHtmlOverflow || "";
      document.body.style.overflow = boardSession.prevBodyOverflow || "";
      document.body.style.paddingRight = boardSession.prevBodyPadding || "";
      if (boardSession.prevFocus && boardSession.prevFocus.focus
          && document.contains(boardSession.prevFocus)) {
        // 入口按钮多在旧位置：还焦点时绝不能顺带把源码栏滚回去，否则滚动联动会把渲染栏也拽走。
        try {
          boardSession.prevFocus.focus({ preventScroll: true });
        } catch (error) { /* 焦点回不去不影响收摊 */ }
      }
    }

    ops = global.JzoEditorSplitBoardOps
      ? global.JzoEditorSplitBoardOps.create({
        state: state, geom: geom, boardDom: boardDom, round1: round1, clamp: clamp,
        copyRegion: copyRegion, copyRect: copyRect, itemOf: itemOf, hostCall: hostCall,
        dock: dock, dockWarn: dockWarn, errorDetail: errorDetail, toast: toast,
        renderAll: renderAll, refreshBatches: refreshBatches,
        splitPageRegion: splitPageRegion, updatePageRegion: updatePageRegion,
        splitSpanRegion: splitSpanRegion, updateSpanRegion: updateSpanRegion,
        close: close, getSession: function () { return session; },
      })
      : null;
    if (openButton) {
      openButton.addEventListener("click", function (event) {
        event.preventDefault();
        open();
      });
    }
    // 每题源码卡片【新增切题】：优先交组合根的 openCardSplit（原卷浮窗框选），未接则旧画板兜底。
    if (sourceBodyEl) {
      sourceBodyEl.addEventListener("click", function (event) {
        var button = event.target && event.target.closest
          ? event.target.closest('[data-card-action="split"]') : null;
        if (!button || !sourceBodyEl.contains(button)) return;
        event.preventDefault();
        var card = button.closest(".ed-src-cell");
        var index = card ? Number(card.getAttribute("data-index"))
          : Number(button.getAttribute("data-index"));
        if (typeof deps.openCardSplit === "function") return deps.openCardSplit(index, card || button);
        openFor(index, card || button);
      });
    }

    return {
      open: open,
      openAt: openAt,
      openFor: openFor,
      close: close,
      isOpen: function () { return Boolean(session); }
    };
  }

  global.JzoEditorSplitBoard = { create: create };
})(window);
