/**
 * 考点树表的列宽拖拽：章名 | 讲序号 之间、讲 | 考点N 之间两条分隔条。
 *
 * 宽度只存章名 / 讲两列百分比，考点列吃掉剩余；章号、讲序号、考点N 列是固定 px，
 * 不参与拖动。拖动只改表头 col 的宽度，不碰行结构，章 / 讲的 rowspan 合并自然保持对齐。
 * 偏好交给宿主页面暴露的 JzoLocalPrefs（浏览器本地存储）记忆，三个考点页共用一套；
 * 插件源码不直接出现浏览器存储字样，插件边界检查保持干净。
 */
(function () {
  "use strict";

  var KEY = "dict.focus.columns.v1";
  var DEFAULTS = { chapter: 30, talk: 25 };
  var MIN_PX = { chapter: 180, talk: 150, point: 180 };
  var CHAPTER_ORDER_PX = 76;
  var TALK_ORDER_PX = 76;

  function num(value) {
    return typeof value === "number" && isFinite(value) && value > 0;
  }

  function clamp(value, low, high) {
    return Math.min(Math.max(value, low), high);
  }

  function loadWidths() {
    var prefs = window.JzoLocalPrefs;
    var data = prefs ? prefs.read(KEY, null) : null;
    if (data && num(data.chapter) && num(data.talk) &&
        data.chapter + data.talk <= 92) {
      return { chapter: data.chapter, talk: data.talk };
    }
    return { chapter: DEFAULTS.chapter, talk: DEFAULTS.talk };
  }

  function saveWidths(state) {
    if (!window.JzoLocalPrefs) return;
    window.JzoLocalPrefs.write(KEY, {
      chapter: Math.round(state.chapter * 100) / 100,
      talk: Math.round(state.talk * 100) / 100
    });
  }

  /** 像素下限换算成当前表宽下的百分比，窄屏时仍保证三列都能看见。 */
  function limits(width) {
    var w = width || 1;
    return {
      chapter: Math.min(24, Math.max(8, MIN_PX.chapter / w * 100)),
      talk: Math.min(24, Math.max(8, MIN_PX.talk / w * 100)),
      point: Math.min(30, Math.max(16, MIN_PX.point / w * 100))
    };
  }

  function apply(state) {
    state.cols[0].style.width = state.chapter.toFixed(2) + "%";
    state.cols[1].style.width = state.talk.toFixed(2) + "%";
    if (state.cols[2]) state.cols[2].style.width = "auto";
  }

  function place(state) {
    var listRect = state.list.getBoundingClientRect();
    var tableRect = state.table.getBoundingClientRect();
    var left = tableRect.left - listRect.left;
    var top = tableRect.top - listRect.top;
    var width = tableRect.width;
    var chapterEdge = cellRight(state, ".dc-focus-chapter-cell");
    if (chapterEdge == null) {
      chapterEdge = left + CHAPTER_ORDER_PX + width * state.chapter / 100;
    }
    state.handles[0].style.left = chapterEdge + "px";
    var talkEdge = cellRight(state, ".dc-focus-talk-cell");
    if (talkEdge == null) {
      talkEdge = left + CHAPTER_ORDER_PX + width * state.chapter / 100
        + TALK_ORDER_PX + width * state.talk / 100;
    }
    state.handles[1].style.left = talkEdge + "px";
    state.handles.forEach(function (handle) {
      handle.style.top = top + "px";
      handle.style.height = tableRect.height + "px";
    });
  }

  /** 实测讲列右边界；只有折叠行带 colspan，跳过它们，实在没有就交给百分比兜底。 */
  function cellRight(state, selector) {
    var cells = state.table.querySelectorAll(selector);
    for (var i = 0; i < cells.length; i += 1) {
      if (cells[i].colSpan > 1) continue;
      var rect = cells[i].getBoundingClientRect();
      if (rect.width) return rect.right - state.list.getBoundingClientRect().left;
    }
    return null;
  }

  function stopDrag(state, persist) {
    var drag = state.drag;
    if (!drag) return;
    state.drag = null;
    document.removeEventListener("pointermove", drag.move, true);
    document.removeEventListener("pointerup", drag.up, true);
    document.removeEventListener("pointercancel", drag.up, true);
    window.removeEventListener("blur", drag.up, true);
    document.documentElement.classList.remove("dc-focus-col-dragging");
    if (persist) saveWidths(state);
  }

  function beginDrag(state, index, event) {
    if (event.button != null && event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    var width = state.table.getBoundingClientRect().width;
    if (!width) return;
    stopDrag(state, false);
    var startX = event.clientX;
    var start = { chapter: state.chapter, talk: state.talk };
    var drag = {};

    drag.move = function (moveEvent) {
      var steps = (moveEvent.clientX - startX) / width * 100;
      var lim = limits(width);
      if (index === 0) {
        state.chapter = clamp(start.chapter + steps, lim.chapter,
          100 - start.talk - lim.point);
      } else {
        state.talk = clamp(start.talk + steps, lim.talk,
          100 - start.chapter - lim.point);
      }
      apply(state);
      place(state);
    };
    drag.up = function () {
      stopDrag(state, true);
      place(state);
    };
    state.drag = drag;
    document.documentElement.classList.add("dc-focus-col-dragging");
    document.addEventListener("pointermove", drag.move, true);
    document.addEventListener("pointerup", drag.up, true);
    document.addEventListener("pointercancel", drag.up, true);
    window.addEventListener("blur", drag.up, true);
  }

  function makeHandle(state, index, label) {
    var handle = document.createElement("div");
    handle.className = "dc-focus-col-resizer";
    handle.setAttribute("role", "separator");
    handle.setAttribute("aria-orientation", "vertical");
    handle.setAttribute("aria-label", label);
    handle.title = label + "（左右拖动）";
    handle.addEventListener("pointerdown", function (event) {
      beginDrag(state, index, event);
    });
    return handle;
  }

  function clear(list) {
    var state = list && list.__dcFocusColumns;
    if (!state) return;
    stopDrag(state, false);
    if (state.observer) state.observer.disconnect();
    window.removeEventListener("resize", state.onResize);
    state.handles.forEach(function (handle) {
      if (handle.parentNode) handle.parentNode.removeChild(handle);
    });
    list.__dcFocusColumns = null;
  }

  function mount(list, table) {
    clear(list);
    var cols = table.querySelectorAll("colgroup col");
    if (cols.length < 6) return;
    var widths = loadWidths();
    var state = {
      list: list,
      table: table,
      cols: [cols[1], cols[3], cols[5] || null],
      chapter: widths.chapter,
      talk: widths.talk,
      handles: [],
      drag: null,
      observer: null,
      onResize: null
    };
    apply(state);
    state.handles.push(makeHandle(state, 0, "调整章名列宽度"));
    state.handles.push(makeHandle(state, 1, "调整讲列宽度"));
    state.handles.forEach(function (handle) { list.appendChild(handle); });
    list.__dcFocusColumns = state;
    state.onResize = function () { place(state); };
    window.addEventListener("resize", state.onResize);
    if (window.ResizeObserver) {
      state.observer = new window.ResizeObserver(function () { place(state); });
      state.observer.observe(table);
    }
    place(state);
  }

  window.DcFocusColumns = { mount: mount, clear: clear };
})();
