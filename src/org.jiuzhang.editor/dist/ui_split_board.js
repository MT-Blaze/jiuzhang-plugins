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
    // 每题卡片右端的【重新切题】：源码栏事件委托，点哪题只开哪题。
    var sourceBodyEl = deps.dom.sourceBodyEl;
    var boardDom = window.JzoEditorSplitBoardDom
      ? window.JzoEditorSplitBoardDom.create({ el: el }) : null;
    var geom = window.JzoEditorSplitBoardGeom
      ? window.JzoEditorSplitBoardGeom.create() : null;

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
      var staleCount = loadRegions(boardSession);
      applyScale(boardSession, { silentPortal: true });
      refreshState(boardSession);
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
      revealWhenReady(boardSession, boardSession.portalClip);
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
      if (rec) selectBox(boardSession, rec);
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
      boardSession.live.forEach(function (rec) { paintBox(boardSession, rec); });
    }

    /**
     * 首帧防闪：画板先以 visibility:hidden 挂进 DOM 完成量宽与布局，
     * 等所有页图解码完（最多等 700ms，坏图也不卡死）再一次性亮出来。
     */
    function revealWhenReady(boardSession, extra) {
      var shell = boardSession.shell;
      var nodes = shell.pagesEl.querySelectorAll("img");
      var waits = [];
      if (extra && typeof extra.then === "function") {
        waits.push(extra.then(function () {}, function () {}));
      }
      for (var index = 0; index < nodes.length; index += 1) {
        (function (img) {
          if (img.decode) {
            waits.push(img.decode().catch(function () { /* 解码失败也继续亮板 */ }));
          } else if (!(img.complete && img.naturalWidth > 0)) {
            waits.push(new Promise(function (resolve) {
              img.addEventListener("load", resolve, { once: true });
              img.addEventListener("error", resolve, { once: true });
            }));
          }
        })(nodes[index]);
      }
      var timeout = new Promise(function (resolve) {
        window.setTimeout(resolve, 700);
      });
      Promise.race([Promise.all(waits), timeout]).then(function () {
        if (session !== boardSession) return;
        shell.mask.classList.remove("is-loading");
        if (!boardSession.active) return;
        try { shell.board.focus(); } catch (error) { /* 焦点尽力而为 */ }
      });
    }
    // ---------- 框 ----------

    /** 框按「纸带基准像素 × 当前缩放」落位；跨页框就是一条长矩形，没有页缝。 */
    function paintBox(boardSession, rec) {
      var scale = boardSession.scale;
      rec.el.style.left = (rec.rect.x * scale) + "px";
      rec.el.style.top = (rec.rect.y * scale) + "px";
      rec.el.style.width = (rec.rect.w * scale) + "px";
      rec.el.style.height = (rec.rect.h * scale) + "px";
    }

    function addBox(boardSession, rect, meta, isNew) {
      var pieces = geom.piecesOf(rect, boardSession.pages, boardSession.rows,
        boardSession.baseWidth);
      var rec = {
        rect: copyRect(rect),
        pending_id: String((meta && meta.pending_id) || ""),
        no: Number(meta && meta.no) || 0,
        label: String((meta && meta.label) || ""),
        text: String((meta && meta.text) || ""),
        crossPage: pieces.length > 1,
        isNew: Boolean(isNew), modified: Boolean(isNew), deleted: false, el: null
      };
      rec.el = boardDom.buildBox(boardSession.shell, rec, function (target) {
        removeBox(session, target);
      });
      paintBox(boardSession, rec);
      boardSession.live.push(rec);
      return rec;
    }

    function loadRegions(boardSession) {
      var groups = [], byPending = {};
      var staleCount = 0;
      // 旧题图是否还停在旧框上：自动切出的题图按框裁，图宽高比应与框一致；
      // 老师手工裁的图与跨页拼接图不参与（见 cropIsStale）。
      var sizes = renderedSizes();
      boardSession.pages.forEach(function (pageRec, pageIndex) {
        var regions = Array.isArray(pageRec.page.regions) ? pageRec.page.regions : [];
        regions.forEach(function (region) {
          var copy = copyRegion(region);
          if (!(copy.w > 0 && copy.h > 0)) return;
          var rect = geom.rectOfRegion(pageIndex, copy, boardSession.pages,
            boardSession.rows, boardSession.baseWidth);
          if (!rect) return;
          if (!copy.pending_id) {
            addBox(boardSession, rect, {
              no: copy.no, label: copy.label, text: copy.text, pending_id: ""
            }, false);
            return;
          }
          // 同一个待审题被跨页拆成几块时，重开画板要还原成一只整框。
          var group = byPending[copy.pending_id];
          if (!group) {
            group = { pending_id: copy.pending_id, pieces: [], no: copy.no,
              label: copy.label, text: copy.text, cross: false };
            byPending[copy.pending_id] = group;
            groups.push(group);
          }
          group.pieces.push({ pageIndex: pageIndex, region: copy });
          if (region.cross_page) group.cross = true;
          if (!group.no && copy.no) group.no = copy.no;
          if (!group.label && copy.label) group.label = copy.label;
          if (!group.text && copy.text) group.text = copy.text;
        });
      });
      groups.forEach(function (group) {
        group.pieces.sort(function (a, b) { return a.pageIndex - b.pageIndex; });
        var rect = geom.rectOfPieces(group.pieces, boardSession.pages,
          boardSession.rows, boardSession.baseWidth);
        if (!rect) return;
        var box = addBox(boardSession, rect, {
          no: group.no, label: group.label, text: group.text,
          pending_id: group.pending_id
        }, false);
        // 旧账自愈：框已入池但题图还是旧框裁的（如老师早先拖过框、当年没绑上题），
        // 开板即标成「微调」，按确认就按最新框重切，不用老师从头再拖一遍。
        if (cropIsStale(itemOf(group.pending_id), group, sizes)) {
          box.modified = true;
          staleCount += 1;
        }
      });
      return staleCount;
    }

    var CROP_ASPECT_TOLERANCE = 0.05;

    function stemImageOf(item) {
      var images = (item && item.question && Array.isArray(item.question.images))
        ? item.question.images : [];
      for (var index = 0; index < images.length; index += 1) {
        var image = images[index];
        if (!image || String(image.role || "") !== "stem") continue;
        var uri = String(image.uri || "");
        if (uri.indexOf("/static/") === 0) return { id: String(image.id || ""), uri: uri };
      }
      return null;
    }

    /** 左/右栏已落地的题图尺寸：按 src 收，没加载完的自然不在表里（宁可不判）。 */
    function renderedSizes() {
      var sizes = {};
      var nodes = document.querySelectorAll("#edRenderBody .ed-q-image img");
      for (var index = 0; index < nodes.length; index += 1) {
        var node = nodes[index];
        var src = String(node.getAttribute("src") || "");
        if (!src || !(node.naturalWidth > 0) || !(node.naturalHeight > 0)) continue;
        sizes[src] = { w: node.naturalWidth, h: node.naturalHeight };
      }
      return sizes;
    }

    function cropIsStale(item, group, sizes) {
      if (!item || group.cross || group.pieces.length !== 1) return false;
      // 跨页题的主图是两段纵拼出来的，天然比页框高：多出来的 _seg 资产就是证据。
      if (Array.isArray(item.assets) && item.assets.length > 1) return false;
      var image = stemImageOf(item);
      // 只认自动切图的原生题图：老师手工裁的（img_crop_）宽高比本来就可以与框不同，
      // 一律不碰，免得一次「确认」把人工选的图盖掉。
      if (!image || !/^img_auto_/.test(image.id)) return false;
      var size = sizes[image.uri];
      if (!size) return false;
      var region = group.pieces[0].region;
      if (!(Number(region.w) > 0 && Number(region.h) > 0)) return false;
      var regionAspect = Number(region.w) / Number(region.h);
      var imageAspect = size.w / size.h;
      return Math.abs(imageAspect / regionAspect - 1) > CROP_ASPECT_TOLERANCE;
    }

    function removeBox(boardSession, rec) {
      if (!boardSession || !rec || rec.deleted) return;
      rec.deleted = true;
      if (rec.el && rec.el.parentNode) rec.el.parentNode.removeChild(rec.el);
      boardSession.live = boardSession.live.filter(function (item) { return item !== rec; });
      if (!rec.isNew) boardSession.removed.push(rec);
      if (boardSession.selected === rec) boardSession.selected = null;
      refreshState(boardSession);
    }

    function selectBox(boardSession, rec) {
      var previous = boardSession.selected;
      if (previous && previous.el) previous.el.classList.remove("is-selected");
      boardSession.selected = rec || null;
      if (rec && rec.el) rec.el.classList.add("is-selected");
    }

    function refreshState(boardSession) {
      var added = 0, adjusted = 0;
      boardSession.live.forEach(function (rec) {
        if (rec.isNew) added += 1;
        else if (rec.modified) adjusted += 1;
      });
      var removed = boardSession.removed.length;
      var shell = boardSession.shell;
      shell.count.textContent = (added || adjusted || removed)
        ? ("新增 " + added + " · 删除 " + removed + " · 微调 " + adjusted)
        : "没有改动";
      shell.count.setAttribute("data-added", String(added));
      shell.count.setAttribute("data-removed", String(removed));
      shell.count.setAttribute("data-adjusted", String(adjusted));
      if (!boardSession.busy) shell.ok.disabled = false;
    }

    function hasChanges(boardSession) {
      if (boardSession.removed.length) return true;
      return boardSession.live.some(function (rec) { return rec.isNew || rec.modified; });
    }
    // ---------- 坐标换算 ----------

    /** 鼠标位置 → 纸带基准坐标；整条纸带只有一个坐标系，无论落在哪一页。 */
    function pointOf(boardSession, clientX, clientY) {
      var rect = boardSession.shell.pagesEl.getBoundingClientRect();
      return geom.point(rect, boardSession.scale, clientX, clientY,
        boardSession.baseWidth, boardSession.stripHeight);
    }

    function recOfNode(node) {
      if (!session || !node || !node.closest) return null;
      var box = node.closest(".ed-sb-box");
      if (!box) return null;
      for (var index = 0; index < session.live.length; index += 1) {
        if (session.live[index].el === box) return session.live[index];
      }
      return null;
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
      shell.ok.addEventListener("click", function () { save(boardSession); });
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
      var rec = recOfNode(event.target);
      if (rec) {
        if (event.target.closest(".ed-sb-box-x")) {
          event.preventDefault();
          event.stopPropagation();
          removeBox(boardSession, rec);
          return;
        }
        selectBox(boardSession, rec);
        var point = pointOf(boardSession, event.clientX, event.clientY);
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
      selectBox(boardSession, null);
      var start = pointOf(boardSession, event.clientX, event.clientY);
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
      var point = pointOf(session, event.clientX, event.clientY);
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
      paintBox(session, drag.rec);
      refreshState(session);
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
        var created = addBox(session, roundRect(drag.rect), {
          no: 0, label: "", text: "", pending_id: ""
        }, true);
        selectBox(session, created);
        refreshState(session);
        return;
      }
      if (!drag.moved) return;
      // 手一松就把坐标收成一位小数：与底座落库口径一致，也免得浮点尾数乱跳。
      drag.rec.rect = roundRect(drag.rec.rect);
      paintBox(session, drag.rec);
      if (!drag.rec.isNew) drag.rec.modified = true;
      refreshState(session);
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
      if (!session || !session.active) return;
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
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        discard(session);
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        event.stopPropagation();
        save(session);
        return;
      }
      if (event.key === "Delete" || event.key === "Backspace") {
        if (!session.selected) return;
        event.preventDefault();
        event.stopPropagation();
        removeBox(session, session.selected);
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
        try { boardSession.prevFocus.focus(); } catch (error) { /* 焦点回不去不影响收摊 */ }
      }
    }

    function setBusy(boardSession, busy, text) {
      boardSession.busy = busy;
      boardSession.shell.board.classList.toggle("is-busy", busy);
      boardSession.shell.ok.disabled = busy;
      boardSession.shell.cancel.disabled = busy;
      boardSession.shell.close.disabled = busy;
      boardSession.shell.zoomIn.disabled = busy;
      boardSession.shell.zoomOut.disabled = busy;
      if (busy && text) boardSession.shell.count.textContent = text;
      if (!busy && !text) refreshState(boardSession);
    }
    // ---------- 落库 ----------

    function pagePieces(boardSession, rec) {
      var out = [];
      geom.piecesOf(rec.rect, boardSession.pages, boardSession.rows,
        boardSession.baseWidth).forEach(function (piece) {
        var pageRec = boardSession.pages[piece.pageIndex];
        var source = state.pageImages[piece.pageIndex] || {};
        out.push({
          pageIndex: piece.pageIndex,
          pageNo: pageRec.pageNo,
          uri: String(source.uri || ""),
          region: {
            no: 0,
            x: round1(piece.region.x),
            y: round1(piece.region.y),
            w: round1(piece.region.w),
            h: round1(piece.region.h),
            label: rec.label,
            text: rec.text
          }
        });
      });
      return out;
    }

    /** 最终页图清单：跨页框按页界线拆块，同一 pending_id 的块仍是同一道题。 */
    function collectPages(boardSession) {
      var source = Array.isArray(state.pageImages) ? state.pageImages : [];
      var buckets = boardSession.pages.map(function () { return []; });
      boardSession.live.forEach(function (rec) {
        if (rec.deleted) return;
        geom.piecesOf(rec.rect, boardSession.pages, boardSession.rows,
          boardSession.baseWidth).forEach(function (piece) {
          var pageRec = boardSession.pages[piece.pageIndex];
          var width = pageRec.width, height = pageRec.height;
          var w = round1(clamp(piece.region.w, 0, width));
          var h = round1(clamp(piece.region.h, 0, height));
          if (w < 4 || h < 4) return;   // 页缝上蹭出来的碎条不值得落库
          var region = {
            no: 0,
            x: round1(clamp(piece.region.x, 0, Math.max(0, width - w))),
            y: round1(clamp(piece.region.y, 0, Math.max(0, height - h))),
            w: w,
            h: h,
            label: rec.label,
            text: rec.text
          };
          if (rec.pending_id) region.pending_id = rec.pending_id;
          buckets[piece.pageIndex].push(region);
        });
      });
      return boardSession.pages.map(function (pageRec, index) {
        var original = source[index] || {};
        var regions = buckets[index];
        regions.sort(function (a, b) {
          return a.y !== b.y ? a.y - b.y : a.x - b.x;
        });
        regions.forEach(function (region, order) { region.no = order + 1; });
        return {
          name: String(original.name || ""), uri: String(original.uri || ""),
          page: Number(original.page) || pageRec.pageNo,
          width: pageRec.width, height: pageRec.height, regions: regions
        };
      });
    }

    function save(boardSession) {
      if (!boardSession || boardSession !== session || boardSession.busy) return;
      if (!hasChanges(boardSession)) {
        close();
        dock("切题画板没有改动，已关闭。");
        return;
      }
      var added = 0;
      var adjusted = 0;
      boardSession.live.forEach(function (rec) {
        if (rec.isNew) added += 1;
        else if (rec.modified) adjusted += 1;
      });
      var removed = boardSession.removed.length;
      setBusy(boardSession, true, "正在提交…");

      var chain = Promise.resolve();
      // 先补新框：新题一旦建成，后面就算某一步失败，重试也不会重复建题。
      boardSession.live.forEach(function (rec) {
        if (!rec.isNew || rec.pending_id) return;
        chain = chain.then(function () { return createFromBox(boardSession, rec); });
      });
      // 再按新坐标重切已入池的题图。
      boardSession.live.forEach(function (rec) {
        if (rec.isNew || !rec.modified || rec.updated || !rec.pending_id) return;
        chain = chain.then(function () { return updateBox(boardSession, rec); });
      });
      // 最后删题：删除不可逆，放在所有新增/重切之后。
      boardSession.removed.forEach(function (rec) {
        if (rec.deletedOnServer) return;
        var item = itemOf(rec.pending_id);
        if (!item || !item.pendingId) return;
        chain = chain.then(function () {
          return hostCall("pending.delete", { pending_id: item.pendingId })
            .then(function () {
              rec.deletedOnServer = true;
              boardSession.partial = true;
              state.items = state.items.filter(function (entry) { return entry !== item; });
            });
        });
      });

      chain.then(function () {
        var pages = collectPages(boardSession);
        for (var index = 0; index < pages.length; index += 1) {
          if (!pages[index].name) throw new Error("原卷页图缺少文件名，坐标写不回去");
        }
        return hostCall("pending.set_pages", {
          batch_id: String(state.batchId || ""),
          page_images: pages
        }).then(function (result) {
          var saved = (result && Array.isArray(result.page_images)) ? result.page_images : [];
          state.pageImages = saved.length ? saved : pages;
          if (state.active >= state.items.length) {
            state.active = Math.max(0, state.items.length - 1);
          }
          close();
          renderAll();
          refreshBatches();
          dock("切题画板已提交：新增 " + added + " 框、删除 " + removed
            + " 框、微调 " + adjusted + " 框。");
        });
      }).catch(function (error) {
        setBusy(boardSession, false);
        dockWarn("切题画板的改动没存住：" + ((error && error.message) || "未知原因"),
          errorDetail(error));
        toast("切题改动没存住，画板还开着，可以再按一次确认。", "error");
      });
    }

    function createFromBox(boardSession, rec) {
      var pieces = pagePieces(boardSession, rec);
      if (!pieces.length) return Promise.reject(new Error("这个框没有落到任何一页上"));
      var first = pieces[0];
      var page = state.pageImages[first.pageIndex] || {};
      var pseudo = {
        batchId: String(state.batchId || ""), question: {},
        pageImage: { uri: String(page.uri || ""), page: first.pageNo }
      };
      var task = pieces.length > 1
        ? splitSpanRegion(pseudo, pieces)
        : splitPageRegion(pseudo, pieces[0].region, { page: first.pageNo });
      return task.then(function (created) {
        if (!created || !created.pendingId) throw new Error("新框没能生成待审题");
        rec.pending_id = created.pendingId;
        boardSession.partial = true;
        return created;
      });
    }

    function updateBox(boardSession, rec) {
      var item = itemOf(rec.pending_id);
      if (!item) return Promise.resolve();
      var pieces = pagePieces(boardSession, rec);
      if (!pieces.length) return Promise.resolve();
      var task = pieces.length > 1
        ? updateSpanRegion(item, pieces)
        : updatePageRegion(item, pieces[0].region, { page: pieces[0].pageNo });
      return task.then(function () {
        rec.updated = true;
        boardSession.partial = true;
      });
    }

    if (openButton) {
      openButton.addEventListener("click", function (event) {
        event.preventDefault();
        open();
      });
    }
    // 每题卡片上的【重新切题】：事件委托在源码栏，按钮滚到哪题就只开哪题。
    if (sourceBodyEl) {
      sourceBodyEl.addEventListener("click", function (event) {
        var button = event.target && event.target.closest
          ? event.target.closest('[data-card-action="split"]') : null;
        if (!button || !sourceBodyEl.contains(button)) return;
        event.preventDefault();
        // 按钮自己也带 data-index，锚点必须回到卡片本身，不能拿按钮当卡片。
        var card = button.closest(".ed-src-cell, .ed-boxed");
        var index = card ? Number(card.getAttribute("data-index"))
          : Number(button.getAttribute("data-index"));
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
