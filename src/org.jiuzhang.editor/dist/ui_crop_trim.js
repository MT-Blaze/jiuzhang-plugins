/**
 * ui_crop_trim.js —— 已停用（自动切题彻底关闭）。
 *
 * 旧版在整题对照图右下角浮出【重新切题】并支持八向原地裁边；现在渲染栏不再显示整题
 * 对照图，相关交互全部下线。正文内配图的【重新切图】改走原卷浮窗框选（ui_origin_viewer.js）。
 * 本文件仅保留空壳以兼容仍加载它的旧页面/旧测试，不再挂任何按钮或画板。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps && deps.el;
    function decorateFigure(figure) {
      return figure || (typeof el === "function" ? el("figure") : null);
    }
    return {
      decorateFigure: decorateFigure,
      hide: function () {},
      hideMenu: function () {},
      closeBoard: function () {},
      openBoard: function () { return false; },
      current: function () { return null; },
      menu: function () { return null; },
      boardOpen: function () { return false; },
      findRegion: function () { return null; },
      recropSources: function () { return []; }
    };
  }

  global.JzoEditorCropTrim = { create: create };
})(window);
