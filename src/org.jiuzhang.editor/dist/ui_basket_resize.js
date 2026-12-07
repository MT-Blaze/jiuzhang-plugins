/**
 * ui_basket_resize.js —— 文件收集筐的宽度把手（2026-12-07 版式小刀卡）。
 *
 * 首开取列宽一半；右侧把手左右拖动实时改宽，双击 / Home 复位；
 * 宽度写进宿主草稿（draft.save / draft.load），插件不碰浏览器本地存储。
 * 下限 240px，上限就是中栏列宽——窗口再窄也只靠 max-width 收住，不横向溢出。
 *
 * 下架：删本文件、index.html 的 <script> 与 #edBasketGrip、plugin.js 的 create 行、
 * ui_intake.js 里的两处 .ed-basket-grip 守卫，以及 layout.css 的 .ed-basket
 * width/max-width 与 .ed-basket-grip 两段样式即可（筐回到整列宽）。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var hostCall = deps.hostCall;
    var basketEl = deps.dom.basketEl;
    var basketGripEl = deps.dom.basketGripEl;
    var BASKET_WIDTH_KEY = "editor:v2:basket_width";
    var BASKET_MIN_W = 240;
    var BASKET_DEFAULT_RATIO = 0.5;
    var basketWidthPx = 0;
    var wired = false;

    function basketColumnWidth() {
      var col = basketEl && basketEl.parentElement;
      return col ? Math.max(0, Math.round(col.clientWidth)) : 0;
    }

    /** 首开宽度：列宽一半；列宽本身不足 240px 时退回整列，绝不比列宽还宽。 */
    function basketDefaultWidth() {
      var col = basketColumnWidth();
      if (!col) return BASKET_MIN_W;
      return Math.max(Math.min(BASKET_MIN_W, col), Math.round(col * BASKET_DEFAULT_RATIO));
    }

    /** 把宽度夹进 [min(240, 列宽), 列宽] 后落到样式上；返回实际像素。 */
    function applyBasketWidth(px) {
      var col = basketColumnWidth();
      var max = col || Math.round(px) || BASKET_MIN_W;
      var width = Math.max(Math.min(BASKET_MIN_W, max), Math.min(Math.round(px), max));
      basketWidthPx = width;
      if (basketEl) basketEl.style.width = width + "px";
      if (basketGripEl) {
        basketGripEl.setAttribute("aria-valuemin", String(Math.min(BASKET_MIN_W, max)));
        basketGripEl.setAttribute("aria-valuemax", String(max));
        basketGripEl.setAttribute("aria-valuenow", String(width));
        basketGripEl.setAttribute("aria-valuetext", "收集筐宽 " + width + " 像素");
        basketGripEl.title = "拖动调整收集筐宽度（当前 " + width + "px），双击恢复默认";
      }
      return width;
    }

    /** 与排序选择同一套存取：宿主 draft.save / draft.load。 */
    function saveBasketWidth(width) {
      hostCall("draft.save", { key: BASKET_WIDTH_KEY,
                               value: width ? { width: width } : null })
        .catch(function () { /* 存不下只影响下次开机，不拦当场拖拽 */ });
    }

    function loadBasketWidth() {
      applyBasketWidth(basketDefaultWidth());
      hostCall("draft.load", { key: BASKET_WIDTH_KEY }).then(function (result) {
        var saved = result && result.value;
        var width = saved && Number(saved.width);
        if (isFinite(width) && width > 0) applyBasketWidth(width);
      }).catch(function () { /* 取不到就按首开宽度跑 */ });
    }

    /** 右侧把手：拖动实时改宽，双击复位；拖动期间不触发「点筐选文件」。 */
    function wire() {
      if (wired || !basketEl || !basketGripEl) return;
      wired = true;
      loadBasketWidth();
      var drag = null;

      function onMove(event) {
        if (!drag) return;
        event.preventDefault();
        applyBasketWidth(drag.startWidth + (event.clientX - drag.startX));
      }

      function onUp() {
        if (!drag) return;
        drag = null;
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        window.removeEventListener("pointercancel", onUp);
        basketEl.classList.remove("is-resizing");
        document.body.classList.remove("ed-basket-resizing");
        saveBasketWidth(basketWidthPx);
      }

      basketGripEl.addEventListener("pointerdown", function (event) {
        if (event.button != null && event.button !== 0) return;
        event.preventDefault();
        event.stopPropagation();
        drag = { startX: event.clientX,
                 startWidth: basketEl.getBoundingClientRect().width };
        basketEl.classList.add("is-resizing");
        document.body.classList.add("ed-basket-resizing");
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
        window.addEventListener("pointercancel", onUp);
        try { basketGripEl.setPointerCapture(event.pointerId); } catch (error) { /* 老引擎 */ }
      });

      basketGripEl.addEventListener("dblclick", function (event) {
        event.preventDefault();
        event.stopPropagation();
        applyBasketWidth(basketDefaultWidth());
        saveBasketWidth(0);   // 清槽：下次仍按「列宽一半」现算
      });

      basketGripEl.addEventListener("keydown", function (event) {
        var step = event.shiftKey ? 48 : 12;
        var width = basketWidthPx || basketEl.getBoundingClientRect().width;
        if (event.key === "ArrowLeft") applyBasketWidth(width - step);
        else if (event.key === "ArrowRight") applyBasketWidth(width + step);
        else if (event.key === "Home") applyBasketWidth(basketDefaultWidth());
        else return;
        event.preventDefault();
        event.stopPropagation();
        saveBasketWidth(basketWidthPx);
      });
    }

    return {
      wire: wire,
      defaultWidth: basketDefaultWidth,
    };
  }

  global.JzoEditorBasketResize = { create: create };
})(window);
