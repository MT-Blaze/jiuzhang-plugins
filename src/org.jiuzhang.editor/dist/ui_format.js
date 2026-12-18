/**
 * ui_format.js —— 辅助栏顶部工具栏的跨帧动作：
 *   · 【返回列表】：请宿主把 view=list 广播给画布；
 *   · 【布局】：源码/渲染左右互换；
 *   · 【原卷】：原卷浮窗显隐开关（与画布浮窗状态双向同步）。
 *
 * 卡片视图已整块下线：这里不再有源码/卡片视图切换。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var PLUGIN_ID = coreState.PLUGIN_ID;
    var alignRows = deps.alignRows;
    var hostCall = deps.hostCall;
    var publish = deps.publish || null;
    var panel = coreState.panel;
    var publishSelection = deps.publishSelection;
    var queueLayoutSave = deps.queueLayoutSave;
    var state = coreState.state;
    var colsEl = deps.dom.colsEl;
    var panelSwapEl = deps.dom.panelSwapEl;
    var panelOriginEl = deps.dom.panelOriginEl;
    var renderBodyEl = deps.dom.renderBodyEl;
    var sourceBodyEl = deps.dom.sourceBodyEl;

    // 互换钮被点击时会先把焦点从源码框夺走：记住最后一只有 data-field 的编辑框，换完把光标送回去。
    var lastFieldNode = null;

    function noteFieldNode(node) {
      lastFieldNode = node;
    }

    // ---------- 原卷浮窗显隐开关（面板帧与画布帧用同一只按钮状态） ----------

    function setOriginButton(on) {
      panel.originOpen = Boolean(on);
      if (!panelOriginEl) return;
      var active = Boolean(on);
      panelOriginEl.setAttribute("aria-pressed", active ? "true" : "false");
      panelOriginEl.setAttribute("title", active ? "隐藏原卷浮窗" : "显示原卷浮窗");
      panelOriginEl.setAttribute("aria-label", active ? "隐藏原卷浮窗" : "显示原卷浮窗");
      if (panelOriginEl.classList) panelOriginEl.classList.toggle("is-on", active);
      panelOriginEl.textContent = "原卷";
    }

    /** 辅助栏点【原卷】：先切换按钮状态，再把显隐意图经宿主总线交给画布帧。 */
    function toggleOriginFromPanel() {
      var previous = Boolean(panel.originOpen);
      var next = !previous;
      setOriginButton(next);
      if (typeof publish === "function") {
        publish("editor.batch_review", {
          pluginId: PLUGIN_ID, from: "panel", action: "origin_state", open: next
        });
        return;
      }
      hostCall("ui.params.set", {
        params: { origin: next ? "true" : "false" },
        snapshot: panel.uiRevisions || {},
        plugin_id: PLUGIN_ID
      }).catch(function () {
        if (panel.selection && panel.selection.origin_open != null) {
          setOriginButton(Boolean(panel.selection.origin_open));
        } else {
          setOriginButton(previous);
        }
      });
    }

    /**
     * 辅助栏帧里按 Esc：焦点在侧栏（或侧栏输入框）时宿主收不到键盘事件，
     * 由辅助栏把「收起原卷浮窗」经宿主总线交给画布帧，效果与在画布帧直接按 Esc 一致。
     * 弹窗开着或已被其他控件消费（defaultPrevented）时不抢。
     */
    function onOriginEscape(event) {
      if (event.defaultPrevented) return;
      if (event.key !== "Escape" && event.key !== "Esc") return;
      if (state.slot === "stage.center") return;
      if (!panel.originOpen) return;
      try {
        if (document.querySelector
            && document.querySelector(".ed-modal:not([hidden]), .ep-modal:not([hidden])")) return;
      } catch (error) { /* 老内核/测试替身不支持选择器时不挡收窗 */ }
      if (event.preventDefault) event.preventDefault();
      if (event.stopPropagation) event.stopPropagation();
      setOriginButton(false);
      if (typeof publish === "function") {
        publish("editor.batch_review", {
          pluginId: PLUGIN_ID, from: "panel", action: "origin_state", open: false
        });
      }
    }
    if (document && document.addEventListener) document.addEventListener("keydown", onOriginEscape);

    // ---------- 布局：源码 / 渲染左右互换（只改视觉顺序，DOM 不挪） ----------

    function setSwapButton(on) {
      panel.swap = Boolean(on);
      if (!panelSwapEl) return;
      // 按钮只写「布局」两个字，不带图标；换没换靠 aria-pressed 与 title 说状态。
      var tip = (panel.swap ? "已互换：渲染在左" : "当前：源码在左") + "，点此左右互换";
      panelSwapEl.setAttribute("aria-pressed", panel.swap ? "true" : "false");
      panelSwapEl.setAttribute("aria-label", "布局（源码与渲染左右互换）");
      panelSwapEl.setAttribute("title", tip);
      panelSwapEl.textContent = "布局";
    }

    function applySwap(next, persist) {
      state.swap = Boolean(next);
      if (colsEl) colsEl.setAttribute("data-swap", state.swap ? "true" : "false");
      setSwapButton(state.swap);
      if (persist) queueLayoutSave();
    }

    /** 辅助栏点互换：同样只把意图交给宿主，画布收到广播后才换位并回投选区。 */
    function toggleSwapFromPanel() {
      var next = !panel.swap;
      setSwapButton(next);
      hostCall("ui.params.set", {
        params: { swap: next ? "true" : "false" },
        snapshot: panel.uiRevisions || {},
        plugin_id: PLUGIN_ID
      }).catch(function () {
        if (panel.selection) setSwapButton(Boolean(panel.selection.swap));
      });
    }

    /** 辅助栏点【返回列表】：意图交给宿主，画布收到广播后才回列表。 */
    function backToListFromPanel() {
      hostCall("ui.params.set", {
        params: { view: "list" },
        snapshot: panel.uiRevisions || {},
        plugin_id: PLUGIN_ID
      }).catch(function () { /* 参数通道没通就留在三栏，绝不擅自改本帧 DOM */ });
    }

    /**
     * 互换的只有视觉位置：源码框与渲染块还是原来那两个 DOM 节点，
     * 值、选区、撤销栈与滚动进度都不会离开元素，所以只需在换序后补一次行高对齐。
     */
    function toggleSwap() {
      var focus = lastFieldNode && document.contains(lastFieldNode) ? lastFieldNode : null;
      var caret = null;
      if (focus) {
        try { caret = [focus.selectionStart, focus.selectionEnd]; } catch (error) { caret = null; }
      }
      var scrolls = [sourceBodyEl, renderBodyEl].map(function (node) {
        return node ? node.scrollTop : 0;
      });
      applySwap(!state.swap, true);
      alignRows();
      [sourceBodyEl, renderBodyEl].forEach(function (node, position) {
        if (node) node.scrollTop = scrolls[position];
      });
      // 点按钮会把焦点从源码框拿走：换完把光标送回原处，老师接着打字
      if (focus && document.activeElement !== focus) {
        try { focus.focus({ preventScroll: true }); } catch (error) { focus.focus(); }
        if (caret) {
          try { focus.setSelectionRange(caret[0], caret[1]); } catch (error) { /* input 不一定支持 */ }
        }
      }
      window.requestAnimationFrame(function () {
        alignRows();
        [sourceBodyEl, renderBodyEl].forEach(function (node, position) {
          if (node) node.scrollTop = scrolls[position];
        });
      });
    }

    return {
      applySwap: applySwap,
      backToListFromPanel: backToListFromPanel,
      lastFieldNode: lastFieldNode,
      noteFieldNode: noteFieldNode,
      setOriginButton: setOriginButton,
      setSwapButton: setSwapButton,
      toggleOriginFromPanel: toggleOriginFromPanel,
      toggleSwap: toggleSwap,
      toggleSwapFromPanel: toggleSwapFromPanel
    };
  }

  global.JzoEditorFormat = { create: create };
})(window);
