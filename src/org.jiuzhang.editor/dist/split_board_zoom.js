/**
 * split_board_zoom.js —— 切题画板的记忆（位置 / 高度 / 缩放）。
 *
 * 文件名沿用旧缩放模块，避免改动下架清单与既有引用；存的值从单一 scale 扩展为
 * {scale, x, y, height}，旧数据只带 scale 也照常读。只借宿主 draft.save / draft.load
 * 存进当前工作区的数据舱（按插件分箱，天然跨题跨批次）；插件侧不碰浏览器本地存储。
 * 读失败、读回 null、类型不对一律交回调用方走默认值。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var hostCall = deps.hostCall;
    var key = deps.key;
    var min = deps.min;
    var max = deps.max;
    var delay = Number(deps.delay) > 0 ? Number(deps.delay) : 260;
    var timer = 0;

    function clamp(value, low, high) {
      if (high < low) return low;
      return Math.min(high, Math.max(low, value));
    }

    function numOrNull(value) {
      if (value === null || value === undefined || value === "") return null;
      var num = Number(value);
      return isFinite(num) ? num : null;
    }

    /** 统一清洗存下来的偏好；返回值只含有效字段，没有任何有效字段时返回 null。 */
    function sanitize(value) {
      if (value === null || value === undefined) return null;
      if (typeof value !== "object") {
        var legacy = Number(value);
        if (!isFinite(legacy) || !(legacy > 0)) return null;
        return { scale: clamp(legacy, min, max), x: null, y: null, height: null };
      }
      var out = { scale: null, x: null, y: null, height: null };
      var scale = numOrNull(value.scale);
      if (scale !== null && scale > 0) out.scale = clamp(scale, min, max);
      var x = numOrNull(value.x);
      if (x !== null) out.x = x;
      var y = numOrNull(value.y);
      if (y !== null) out.y = y;
      var height = numOrNull(value.height);
      if (height !== null && height > 0) out.height = height;
      if (out.scale === null && out.x === null && out.y === null && out.height === null) return null;
      return out;
    }

    function read() {
      try {
        return hostCall("draft.load", { key: key }).then(function (result) {
          try {
            if (!result || result.ok === false) return null;
            return sanitize(result.value);
          } catch (error) {
            return null;
          }
        }, function () {
          return null;
        });
      } catch (error) {
        return Promise.resolve(null);
      }
    }

    function save(state) {
      if (timer) { window.clearTimeout(timer); timer = 0; }
      var clean = sanitize(state);
      if (!clean) return;
      var value = {};
      if (clean.scale !== null) value.scale = Math.round(clean.scale * 1000) / 1000;
      if (clean.x !== null) value.x = Math.round(clean.x * 10) / 10;
      if (clean.y !== null) value.y = Math.round(clean.y * 10) / 10;
      if (clean.height !== null) value.height = Math.round(clean.height * 10) / 10;
      try {
        hostCall("draft.save", { key: key, value: value }).catch(function () {
          /* 偏好存不下，不影响切题 */
        });
      } catch (error) { /* 宿主没有这口子就只在本会话生效 */ }
    }

    function queue(state) {
      if (timer) window.clearTimeout(timer);
      var snapshot = state;
      timer = window.setTimeout(function () {
        timer = 0;
        save(snapshot);
      }, delay);
    }

    function flush(state) {
      if (!timer) return;
      window.clearTimeout(timer);
      timer = 0;
      save(state);
    }

    return { read: read, save: save, queue: queue, flush: flush, sanitize: sanitize };
  }

  global.JzoEditorSplitBoardPrefs = { create: create };
  // 旧名保留为同一实现，避免外部仍按旧全局名取用时断档。
  global.JzoEditorSplitBoardZoom = global.JzoEditorSplitBoardPrefs;
})(window);
