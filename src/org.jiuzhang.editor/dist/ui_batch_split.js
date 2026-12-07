/**
 * ui_batch_split.js —— 「批次列表 | 收集筐」两栏之间的分栏拖动（2026-12-07 版式小刀卡）。
 *
 * 分隔条站在两栏缝隙正中、贯穿整个内容高度：拖动它左栏变窄/右栏变宽（反之亦然），
 * 两栏宽度之和始终等于中栏可用宽度；收集筐跟着右栏铺满，不再自己定宽。
 * 下限：左栏 260px、右栏 240px（中栏本身不足 500px 时退回按比例，绝不压成 0）。
 * 比例存宿主草稿（draft.save / draft.load），窗口变化时按比例还原；双击复位默认比例。
 *
 * 下架：删本文件、index.html 的 #edBatchSplit 与 <script>、plugin.js 的 create 行，
 * 以及 layout.css 的 .ed-batch-split 两段样式即可（两栏回到固定 1.618:1）。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var hostCall = deps.hostCall;
    var bodyEl = deps.dom.batchesBodyEl;
    var leftEl = deps.dom.batchColEl;
    var splitEl = deps.dom.batchSplitEl;
    var PERSIST_KEY = "editor:v2:batch_split";
    // 现有版式就是黄金分割：左 61.8% / 右 38.2%，双击回到这里。
    var DEFAULT_RATIO = 0.618;
    var MIN_LEFT = 260;
    var MIN_RIGHT = 240;
    var ratio = DEFAULT_RATIO;
    var wired = false;
    var dragging = false;

    function gapPx() {
      var style = window.getComputedStyle(bodyEl);
      var gap = parseFloat(style.columnGap || style.gap || "0");
      return isFinite(gap) ? gap : 0;
    }

    function available() {
      return Math.max(0, Math.round(bodyEl.clientWidth - gapPx()));
    }

    /** 左栏可用的像素区间：中栏够宽时卡死 [260, 总宽-240]，不够宽时退回 [0, 总宽]。 */
    function leftRange(total) {
      if (total >= MIN_LEFT + MIN_RIGHT) return [MIN_LEFT, total - MIN_RIGHT];
      return [0, total];
    }

    function clampLeft(px, total) {
      var range = leftRange(total);
      return Math.max(range[0], Math.min(Math.round(px), range[1]));
    }

    /** 落到栅格上：左栏 px、右栏吃掉剩下全部；收集筐跟着右栏铺满。
     *  remember=false 时只按比例落像素、不改用户选定的比例——窗口变窄被下限夹住后，
     *  再拉宽仍回到原来的比例。 */
    function applyLeft(px, remember) {
      var total = available();
      if (!total) return 0;
      var left = clampLeft(px, total);
      var right = total - left;
      bodyEl.style.gridTemplateColumns = left + "px " + right + "px";
      bodyEl.style.setProperty("--ed-split-mid", (left + gapPx() / 2) + "px");
      if (remember !== false) ratio = left / total;
      if (splitEl) {
        var range = leftRange(total);
        splitEl.setAttribute("aria-valuemin", String(range[0]));
        splitEl.setAttribute("aria-valuemax", String(range[1]));
        splitEl.setAttribute("aria-valuenow", String(left));
        splitEl.setAttribute("aria-valuetext", "左栏 " + left + " 像素，右栏 " + right + " 像素");
        splitEl.title = "拖动调整两栏宽度（左 " + left + "px / 右 " + right + "px），双击恢复默认";
      }
      return left;
    }

    function applyRatio(next) {
      var total = available();
      if (!total) return;
      var safe = isFinite(next) ? Math.max(0.05, Math.min(0.95, next)) : DEFAULT_RATIO;
      ratio = safe;
      applyLeft(total * safe, false);
    }

    function saveRatio() {
      hostCall("draft.save", { key: PERSIST_KEY, value: { ratio: ratio } })
        .catch(function () { /* 存不下只影响下次开机，不拦当场拖动 */ });
    }

    function wire() {
      if (wired || !bodyEl || !leftEl || !splitEl) return;
      wired = true;
      applyRatio(ratio);
      hostCall("draft.load", { key: PERSIST_KEY }).then(function (result) {
        var saved = result && result.value;
        var value = saved && Number(saved.ratio);
        if (isFinite(value) && value > 0) applyRatio(value);
      }).catch(function () { /* 取不到就按默认比例跑 */ });

      var drag = null;

      function onMove(event) {
        if (!drag) return;
        event.preventDefault();
        applyLeft(drag.startLeft + (event.clientX - drag.startX), true);
      }

      function onUp() {
        if (!drag) return;
        drag = null;
        dragging = false;
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        window.removeEventListener("pointercancel", onUp);
        document.body.classList.remove("ed-batch-splitting");
        saveRatio();
      }

      splitEl.addEventListener("pointerdown", function (event) {
        if (event.button != null && event.button !== 0) return;
        event.preventDefault();
        event.stopPropagation();
        dragging = true;
        drag = { startX: event.clientX,
                 startLeft: leftEl.getBoundingClientRect().width };
        document.body.classList.add("ed-batch-splitting");
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
        window.addEventListener("pointercancel", onUp);
        try { splitEl.setPointerCapture(event.pointerId); } catch (error) { /* 老引擎 */ }
      });

      splitEl.addEventListener("dblclick", function (event) {
        event.preventDefault();
        event.stopPropagation();
        applyRatio(DEFAULT_RATIO);
        hostCall("draft.save", { key: PERSIST_KEY, value: null })
          .catch(function () { /* 清槽失败不影响当场复位 */ });
      });

      splitEl.addEventListener("keydown", function (event) {
        var total = available();
        var step = event.shiftKey ? 64 : 16;
        var current = total ? ratio * total : 0;
        if (event.key === "ArrowLeft") applyLeft(current - step, true);
        else if (event.key === "ArrowRight") applyLeft(current + step, true);
        else if (event.key === "Home") applyRatio(DEFAULT_RATIO);
        else return;
        event.preventDefault();
        event.stopPropagation();
        saveRatio();
      });

      // 窗口/宿主中栏变了：按存下来的比例重算，不把某一栏钉死在旧像素上。
      window.addEventListener("resize", function () {
        if (!dragging) applyRatio(ratio);
      });
    }

    return {
      wire: wire,
      applyRatio: applyRatio,
    };
  }

  global.JzoEditorBatchSplit = { create: create };
})(window);
