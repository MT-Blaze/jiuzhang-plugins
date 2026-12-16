/**
 * ui_crop_trim.js —— 渲染栏整题裁图（figure.ed-q-image）的原地裁边（2026-12-16）。
 *
 * 整题裁图不是正文配图：它不挂「放大/缩小/拉黑/删除」工具条。老师点一下裁图，
 * 图上浮出可拖动的八向边框；拖边/角只能往里收（当前裁图以外没有像素可显示），
 * 松手后按新框从原卷页图重切题图，并把新坐标写回页框（pending.set_pages），
 * 左侧切题画板和 F5 重开都看到同一个框。要向外扩仍走左侧【重新切题】画板。
 *
 * 独立模块：删掉本文件、crop_trim.css、index.html 两行引用，以及 plugin.js /
 * ui_columns.js 里的 cropTrim 接线即恢复原样。
 */
(function (global) {
  "use strict";

  var HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
  var MIN_PCT = 2;
  var MIN_SIDE_PX = 4;

  function create(deps) {
    var el = deps.el;
    var state = deps.coreState && deps.coreState.state;
    var updatePageRegion = deps.updatePageRegion;
    var hostCall = deps.hostCall;
    var toast = deps.toast || function () {};
    var dockWarn = deps.dockWarn || toast;
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var renderBodyEl = deps.renderBodyEl;
    var current = null;
    var bound = false;

    function clamp(value, min, max) {
      if (max < min) return min;
      return Math.min(max, Math.max(min, value));
    }

    function round1(value) {
      return Math.round(value * 10) / 10;
    }

    function isBusy() {
      return Boolean(state && state.ai && state.ai.busy);
    }

    function hasClass(node, name) {
      return Boolean(node && node.nodeType === 1 && node.classList
        && node.classList.contains(name));
    }

    /** 当前待审题在页图清单里的框；跨页多块或找不到就交回 null（不在这里裁）。 */
    function findRegion(item) {
      var pendingId = String((item && item.pendingId) || "");
      if (!pendingId) return null;
      var pages = (state && Array.isArray(state.pageImages)) ? state.pageImages : [];
      var matches = [];
      for (var pageIndex = 0; pageIndex < pages.length; pageIndex += 1) {
        var page = pages[pageIndex] || {};
        var regions = Array.isArray(page.regions) ? page.regions : [];
        for (var regionIndex = 0; regionIndex < regions.length; regionIndex += 1) {
          var region = regions[regionIndex];
          if (region && String(region.pending_id || "") === pendingId) {
            matches.push({ page: page, pageIndex: pageIndex,
              regionIndex: regionIndex, region: region });
          }
        }
      }
      return matches.length === 1 ? matches[0] : null;
    }

    function dismiss(session) {
      if (!session) return;
      if (current === session) current = null;
      session.drag = null;
      if (session.overlay && session.overlay.parentNode) {
        session.overlay.parentNode.removeChild(session.overlay);
      }
      if (session.figure && session.figure.classList) {
        session.figure.classList.remove("is-trimming");
      }
    }

    function hide() {
      if (!current) return;
      dismiss(current);
    }

    function buildOverlay() {
      var overlay = el("div", "ed-crop-trim");
      overlay.setAttribute("role", "group");
      overlay.setAttribute("aria-label", "调整切图范围");
      var box = el("div", "ed-crop-trim-box");
      box.style.left = "0%";
      box.style.top = "0%";
      box.style.width = "100%";
      box.style.height = "100%";
      HANDLES.forEach(function (name) {
        var handle = el("div", "ed-crop-trim-handle ed-ct-" + name);
        handle.setAttribute("data-handle", name);
        handle.setAttribute("aria-hidden", "true");
        box.appendChild(handle);
      });
      overlay.appendChild(box);
      var hint = el("div", "ed-crop-trim-hint",
        "拖动边缘或四角裁掉多余部分 · Esc 取消");
      hint.setAttribute("aria-hidden", "true");
      overlay.appendChild(hint);
      return { overlay: overlay, box: box, hint: hint };
    }

    function paintBox(session, box) {
      var node = session.box;
      if (!node || !node.style) return;
      node.style.left = box.left + "%";
      node.style.top = box.top + "%";
      node.style.width = (box.right - box.left) + "%";
      node.style.height = (box.bottom - box.top) + "%";
    }

    function clonePages() {
      var pages = (state && Array.isArray(state.pageImages)) ? state.pageImages : [];
      return pages.map(function (page) {
        var copy = {};
        Object.keys(page || {}).forEach(function (key) { copy[key] = page[key]; });
        copy.regions = (Array.isArray(page.regions) ? page.regions : []).map(
          function (region) {
            var row = {};
            Object.keys(region || {}).forEach(function (key) { row[key] = region[key]; });
            return row;
          });
        return copy;
      });
    }

    function commit(session, nextRegion) {
      var item = session.item;
      session.busy = true;
      if (session.box && session.box.classList) session.box.classList.add("is-busy");
      var started;
      try {
        started = Promise.resolve(updatePageRegion(item, nextRegion, {
          page: Number(session.found.page && session.found.page.page) || 1
        }));
      } catch (error) {
        started = Promise.reject(error);
      }
      return started.then(function () {
        var page = state && state.pageImages ? state.pageImages[session.found.pageIndex] : null;
        var region = page && page.regions ? page.regions[session.found.regionIndex] : null;
        if (region) {
          region.x = nextRegion.x;
          region.y = nextRegion.y;
          region.w = nextRegion.w;
          region.h = nextRegion.h;
        }
        var pages = clonePages();
        if (typeof hostCall !== "function" || !state || !state.batchId) {
          dismiss(session);
          return;
        }
        return hostCall("pending.set_pages", {
          batch_id: String(state.batchId),
          page_images: pages
        }).then(function (result) {
          var saved = (result && Array.isArray(result.page_images)) ? result.page_images : [];
          if (saved.length) state.pageImages = saved;
          dismiss(session);
        }, function (error) {
          dismiss(session);
          dockWarn("切图已重切，但页框坐标没写回："
            + ((error && error.message) || error));
        });
      }, function (error) {
        session.busy = false;
        if (session.box && session.box.classList) session.box.classList.remove("is-busy");
        toast("调整切图失败：" + ((error && error.message) || error));
      });
    }

    function onPointerMove(event) {
      var session = current;
      if (!session || !session.drag) return;
      var drag = session.drag;
      var dx = (event.clientX - drag.startX) / drag.rect.width * 100;
      var dy = (event.clientY - drag.startY) / drag.rect.height * 100;
      var left = 0, top = 0, right = 100, bottom = 100;
      if (drag.handle.indexOf("w") >= 0) left = clamp(dx, 0, right - MIN_PCT);
      if (drag.handle.indexOf("e") >= 0) right = clamp(100 + dx, left + MIN_PCT, 100);
      if (drag.handle.indexOf("n") >= 0) top = clamp(dy, 0, bottom - MIN_PCT);
      if (drag.handle.indexOf("s") >= 0) bottom = clamp(100 + dy, top + MIN_PCT, 100);
      drag.box = { left: left, top: top, right: right, bottom: bottom };
      if (left > 0.01 || top > 0.01 || right < 99.99 || bottom < 99.99) {
        drag.changed = true;
      }
      paintBox(session, drag.box);
      if (event.preventDefault) event.preventDefault();
    }

    function onPointerUp(event) {
      var session = current;
      if (!session || !session.drag) return;
      var drag = session.drag;
      session.drag = null;
      if (session.overlay && session.overlay.classList) {
        session.overlay.classList.remove("is-dragging");
      }
      if (!drag.changed) return;
      var region = session.found.region;
      var x = round1(region.x + region.w * drag.box.left / 100);
      var y = round1(region.y + region.h * drag.box.top / 100);
      var w = round1(region.w * (drag.box.right - drag.box.left) / 100);
      var h = round1(region.h * (drag.box.bottom - drag.box.top) / 100);
      if (w < MIN_SIDE_PX || h < MIN_SIDE_PX) {
        toast("切图范围太小，未调整");
        paintBox(session, { left: 0, top: 0, right: 100, bottom: 100 });
        return;
      }
      if (x === region.x && y === region.y && w === region.w && h === region.h) return;
      commit(session, { x: x, y: y, w: w, h: h });
      if (event.preventDefault) event.preventDefault();
    }

    function bindGlobal() {
      if (bound) return;
      bound = true;
      if (doc && doc.addEventListener) {
        doc.addEventListener("mousedown", function (event) {
          if (!current) return;
          var target = event.target;
          if (current.figure && current.figure.contains
              && current.figure.contains(target)) return;
          hide();
        }, true);
        doc.addEventListener("keydown", function (event) {
          if (!current) return;
          if (event.key === "Escape" || event.key === "Esc") {
            if (event.preventDefault) event.preventDefault();
            if (event.stopPropagation) event.stopPropagation();
            hide();
          }
        }, true);
      }
      if (renderBodyEl && renderBodyEl.addEventListener) {
        renderBodyEl.addEventListener("scroll", hide, true);
      }
      if (win && win.addEventListener) {
        win.addEventListener("resize", hide);
        win.addEventListener("pointermove", onPointerMove, true);
        win.addEventListener("pointerup", onPointerUp, true);
        win.addEventListener("pointercancel", onPointerUp, true);
      }
    }

    function bindOverlay(session) {
      session.overlay.addEventListener("pointerdown", function (event) {
        var target = event.target;
        var handleNode = target && target.closest
          ? target.closest(".ed-crop-trim-handle") : null;
        if (!handleNode) return;
        if (session.busy) return;
        var rect = session.overlay.getBoundingClientRect
          ? session.overlay.getBoundingClientRect() : null;
        if (!rect || !(rect.width > 0) || !(rect.height > 0)) return;
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
        session.drag = {
          handle: String(handleNode.getAttribute("data-handle") || ""),
          startX: event.clientX, startY: event.clientY, rect: rect,
          box: { left: 0, top: 0, right: 100, bottom: 100 }, changed: false
        };
        if (session.overlay.classList) session.overlay.classList.add("is-dragging");
      });
      session.box.addEventListener("click", function (event) {
        if (event.stopPropagation) event.stopPropagation();
      });
    }

    function activate(figure, img, item, index) {
      if (current) hide();
      if (isBusy()) {
        toast("AI 正在处理，稍后再调整切图");
        return;
      }
      var found = findRegion(item);
      if (!found) {
        toast("这道题没有可调整的单页页框");
        return;
      }
      if (typeof updatePageRegion !== "function") {
        toast("切图通道没有接上");
        return;
      }
      var parts = buildOverlay();
      figure.appendChild(parts.overlay);
      if (figure.classList) figure.classList.add("is-trimming");
      current = {
        figure: figure, img: img, item: item, index: index,
        found: found, overlay: parts.overlay, box: parts.box,
        hint: parts.hint, drag: null, busy: false
      };
      bindOverlay(current);
      bindGlobal();
    }

    /** 给一张整题裁图接上「点一下出裁边框」；没有页框坐标的题不接。 */
    function decorateFigure(figure, img, item, index) {
      if (!figure || !img || !item) return figure;
      if (!findRegion(item)) return figure;
      img.setAttribute("data-crop-trim", "1");
      img.title = "点击调整切图范围（裁掉多余部分）";
      figure.addEventListener("click", function (event) {
        var target = event.target;
        if (target !== img) return;
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
        if (current && current.figure === figure) return;
        activate(figure, img, item, index);
      });
      return figure;
    }

    return {
      decorateFigure: decorateFigure,
      hide: hide,
      // 测试/排障用
      current: function () { return current; },
      findRegion: findRegion
    };
  }

  global.JzoEditorCropTrim = { create: create };
})(window);
