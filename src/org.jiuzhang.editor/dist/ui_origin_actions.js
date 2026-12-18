/**
 * ui_origin_actions.js —— 原卷浮窗框选确认后的动作分发：
 *   illustration → 插入渲染栏光标处；recrop → 原地替换正文配图；
 *   ai_ocr / solution_ocr / split → 交给 ui_ai_box.js。
 * 也负责题卡按钮（AI识题 / 截图解析 / 源码卡片新增切题）进入原卷浮窗框选模式。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var state = deps.coreState && deps.coreState.state;
    var toast = deps.toast || function () {};
    var dockWarn = deps.dockWarn || toast;
    var illustration = deps.illustration || null;
    var aiBox = deps.aiBox || null;

    function viewerApi() {
      var value = deps.viewer;
      if (typeof value === "function") {
        try { return value(); } catch (error) { return null; }
      }
      return value || null;
    }

    function validItem(index) {
      var at = Number(index);
      return Boolean(state && state.items && isFinite(at) && at >= 0 && state.items[at]);
    }

    function run(action, crop, meta, button) {
      try {
        if (action === "illustration" && illustration) {
          return Promise.resolve(illustration.insertFromCrop(crop, meta)).catch(function (error) {
            dockWarn("添加配图失败：" + ((error && error.message) || "未知原因"));
            return false;
          });
        }
        if (action === "recrop" && illustration) {
          return Promise.resolve(illustration.replaceFromCrop(crop, meta)).catch(function (error) {
            dockWarn("重新切图失败：" + ((error && error.message) || "未知原因"));
            return false;
          });
        }
        if (aiBox) return aiBox.run(action, crop, meta, button);
      } catch (error) {
        dockWarn("框选动作失败：" + ((error && error.message) || "未知原因"));
      }
      return Promise.resolve(false);
    }

    function openBox(action, meta) {
      var info = Object.assign({}, meta || {});
      var viewer = viewerApi();
      if (!viewer || typeof viewer.enterBoxMode !== "function") {
        dockWarn("原卷浮窗没有接上，暂时无法框选。");
        return false;
      }
      if ((action === "ai_ocr" || action === "solution_ocr" || action === "recrop")
          && !validItem(info.index)) {
        toast("先点选一道题，再使用该功能", "error");
        dockWarn("还没有选中题目：请先点选一道题再操作。");
        return false;
      }
      if (state && state.ai && state.ai.busy) {
        toast("AI 正在处理，稍后再框选", "error");
        return false;
      }
      if (action === "split" && !validItem(info.index)) info.index = -1;
      return viewer.enterBoxMode(action, info);
    }

    return {
      run: run,
      openBox: openBox
    };
  }

  global.JzoEditorOriginActions = { create: create };
})(window);
