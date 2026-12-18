/**
 * split_board_portal.js —— 切题画板向宿主借「顶层 portal」的小桥。
 *
 * 宿主把插件面板临时铺满浏览器视口、保持透明，并用轮廓裁切只露出原舞台与浮板；
 * 本桥负责：申请 portal、上报浮板矩形（普通更新节流、拖动切换整屏捕获即时发送）、
 * 把插件舞台 .ed-root 钉回原舞台矩形，关闭时原样收回。
 *
 * 2026-12-17 加固（切题弹窗关闭后画布错位复发）：
 * - 「是否钉住」只由一个开关决定：html.ed-sb-portal 类。类在，根节点按 CSS 变量
 *   覆盖媒体查询钉在舞台矩形；类不在，根节点必回普通流。关闭时不再先摘类名，
 *   而是等宿主收回 portal、iframe 真正缩回舞台后再摘（阶段内无闪、也不残留）。
 * - 宿主布局变了（沉浸全屏退出/分栏折叠）时由宿主发 stage.portal.stage 推新舞台
 *   矩形，本桥同步更新 CSS 变量，不再拿旧矩形硬钉。
 * - 窗口缩回、宿主通知 stage.portal.off、关闭握手回复，任一条到达都会收摊；
 *   都丢了 1200ms 后再查一次 iframe 是否已缩回，绝不留下固定定位的根节点。
 */
(function (global) {
  "use strict";

  var instances = [];
  var activeTokens = [];
  var STAGE_VARS = ["--ed-sb-stage-left", "--ed-sb-stage-top",
    "--ed-sb-stage-width", "--ed-sb-stage-height"];

  function create(deps) {
    var hostCall = deps.hostCall;
    var root = deps.root || document.getElementById("edRoot");
    var htmlEl = document.documentElement;
    var UPDATE_DELAY_MS = 150;
    var LEGACY_PIN_STYLE_ID = "edSbPortalPin";

    var token = {};
    var group = String(deps.group || "split");
    var boardPad = deps.boardPad;
    var active = false;
    var full = false;
    var last = null;
    var stageRect = null;
    var viewport = { width: window.innerWidth, height: window.innerHeight };
    var timer = 0;

    /** 只让不同类浮层（切题画板 ↔ 原卷浮板）互相让路；同类实例各管各的。 */
    function hasOtherActive() {
      for (var i = 0; i < activeTokens.length; i += 1) {
        var entry = activeTokens[i];
        if (entry.token !== token && entry.group !== group) return true;
      }
      return false;
    }

    function registerActive() {
      for (var i = 0; i < activeTokens.length; i += 1) {
        if (activeTokens[i].token === token) return;
      }
      activeTokens.push({ token: token, group: group });
    }

    function unregisterActive() {
      for (var i = activeTokens.length - 1; i >= 0; i -= 1) {
        if (activeTokens[i].token === token) activeTokens.splice(i, 1);
      }
    }

    function number(value, fallback) {
      var n = Number(value);
      return isFinite(n) ? n : fallback;
    }

    function sanitize(rect) {
      if (!rect || typeof rect !== "object") return null;
      return {
        left: number(rect.left, 0),
        top: number(rect.top, 0),
        width: Math.max(0, number(rect.width, 0)),
        height: Math.max(0, number(rect.height, 0))
      };
    }

    function sanitizeViewport(value) {
      if (!value || typeof value !== "object") {
        return { width: window.innerWidth, height: window.innerHeight };
      }
      return {
        width: number(value.width, window.innerWidth),
        height: number(value.height, window.innerHeight)
      };
    }

    function remember(result) {
      if (result && result.stage) stageRect = sanitize(result.stage);
      if (result && result.viewport) viewport = sanitizeViewport(result.viewport);
    }

    /** 旧接口保留：不再靠隐藏根节点等宿主来回（那会露出底色闪一帧）。 */
    function prepare() {}

    function removePin() {
      var node = document.getElementById(LEGACY_PIN_STYLE_ID);
      if (node && node.parentNode) node.parentNode.removeChild(node);
    }

    /**
     * 找一条只在「iframe 被撑成全视口」时才成立的媒体条件：
     * 舞台尺寸 < 全视口尺寸时取两者中点；这样宿主一改 iframe 尺寸，
     * 媒体查询就在同一次样式计算里生效/失效，跟宿主 DOM 改动同一个绘制帧。
     */
    function pinCondition(stage, vp) {
      if (!stage || !vp || !(vp.width > 0) || !(vp.height > 0)) return "";
      if (vp.width <= stage.width + 0.5 && vp.height <= stage.height + 0.5) return "";
      var w = Math.max(0, vp.width - 0.5).toFixed(2);
      var h = Math.max(0, vp.height - 0.5).toFixed(2);
      return "(min-width: " + w + "px) and (min-height: " + h + "px)";
    }

    function setStageVars(stage) {
      if (!stage) return;
      htmlEl.style.setProperty("--ed-sb-stage-left", Math.round(stage.left) + "px");
      htmlEl.style.setProperty("--ed-sb-stage-top", Math.round(stage.top) + "px");
      htmlEl.style.setProperty("--ed-sb-stage-width", Math.round(stage.width) + "px");
      htmlEl.style.setProperty("--ed-sb-stage-height", Math.round(stage.height) + "px");
    }

    function clearStageVars() {
      STAGE_VARS.forEach(function (name) { htmlEl.style.removeProperty(name); });
    }

    /**
     * 仅在 iframe 已被宿主撑成全视口时生效的急速钉位：根节点按 html.ed-sb-portal
     * 下的 CSS 变量落到舞台矩形。iframe 处于正常舞台大小时这条不生效，静态规则
     * html.ed-sb-portal .ed-root { 0/0/100%/100% } 正好填满原舞台，开板前一帧不闪。
     */
    function installPin(stage, vp) {
      removePin();
      if (!stage) return false;
      var cond = pinCondition(stage, vp);
      if (!cond) return false;
      var style = document.createElement("style");
      style.id = LEGACY_PIN_STYLE_ID;
      style.textContent = "@media " + cond + " {"
        + " html.ed-sb-portal .ed-root { position: fixed !important;"
        + " left: var(--ed-sb-stage-left, 0px) !important;"
        + " top: var(--ed-sb-stage-top, 0px) !important;"
        + " width: var(--ed-sb-stage-width, 100%) !important;"
        + " height: var(--ed-sb-stage-height, 100%) !important;"
        + " z-index: 1 !important; background: #e9e2d6 !important; overflow: hidden !important; }"
        + "}";
      (document.head || document.documentElement).appendChild(style);
      return true;
    }

    function applyRoot(stage) {
      if (!stage) return;
      htmlEl.classList.remove("ed-sb-portal-wait");
      htmlEl.classList.add("ed-sb-portal");
      clearInlineRoot();
      setStageVars(stage);
      if (root && !installPin(stage, viewport)) {
        // 极端环境拿不到视口尺寸时的兜底：inline 兜底只在这里出现，clearRoot 必清。
        root.style.position = "fixed";
        root.style.left = Math.round(stage.left) + "px";
        root.style.top = Math.round(stage.top) + "px";
        root.style.width = Math.round(stage.width) + "px";
        root.style.height = Math.round(stage.height) + "px";
        root.style.zIndex = "1";
      }
    }

    function clearInlineRoot() {
      if (!root) return;
      root.style.position = "";
      root.style.left = "";
      root.style.top = "";
      root.style.width = "";
      root.style.height = "";
      root.style.zIndex = "";
    }

    function clearRoot() {
      htmlEl.classList.remove("ed-sb-portal-wait");
      htmlEl.classList.remove("ed-sb-portal");
      clearStageVars();
      clearInlineRoot();
    }

    function isFullViewport() {
      if (!viewport || !(viewport.width > 0) || !(viewport.height > 0)) return false;
      return window.innerWidth >= viewport.width - 0.5
        && window.innerHeight >= viewport.height - 0.5;
    }

    /** 宿主已收回 portal、iframe 已缩回舞台：撤掉所有钉位与类名。 */
    function settleIfHostLeft() {
      if (active || hasOtherActive()) return;
      if (!htmlEl.classList.contains("ed-sb-portal")
          && !document.getElementById(LEGACY_PIN_STYLE_ID)) return;
      if (isFullViewport()) return;   // 宿主还在 portal 里：保持钉住，等 on:false/off 再收
      removePin();
      clearRoot();
      stageRect = null;
    }

    function send() {
      if (!active || !hostCall) return Promise.resolve(null);
      var payload = { on: true, full: full };
      if (last) payload.board = last;
      if (boardPad != null) payload.pad = boardPad;
      return hostCall("stage.portal", payload).then(function (result) {
        if (!result || result.on !== true) return null;
        remember(result);
        if (active) applyRoot(stageRect);
        return result;
      }, function () { return null; });
    }

    function activatePayload() {
      var payload = { on: true, full: false };
      if (last) payload.board = last;
      if (boardPad != null) payload.pad = boardPad;
      return payload;
    }

    /** 申请进入宿主顶层 portal；成功返回原舞台与视口矩形。 */
    function open(rect) {
      prepare();
      last = sanitize(rect);
      full = false;
      if (!hostCall) return Promise.reject(new Error("没有宿主通道"));
      // 先问舞台矩形但不切面板：先把类名与 CSS 变量装好（iframe 仍是正常舞台尺寸，
      // 静态规则正好 100% 填满，不闪），宿主撑开 iframe 的同一帧媒体规则接力钉位。
      return hostCall("stage.portal", { on: true, full: false, preflight: true }).then(function (pre) {
        if (pre && pre.preflight === true) {
          if (!pre.stage) throw new Error("宿主未返回舞台矩形");
          remember(pre);
          applyRoot(stageRect);
          return hostCall("stage.portal", activatePayload()).then(function (result) {
            if (!result || result.on !== true || !result.stage) {
              if (!active) { removePin(); clearRoot(); stageRect = null; }
              throw new Error("宿主未开通顶层浮层通道");
            }
            remember(result);
            active = true;
            registerActive();
            applyRoot(stageRect);
            return { stage: stageRect, viewport: viewport };
          }, function (error) {
            if (!active) { removePin(); clearRoot(); stageRect = null; }
            throw error;
          });
        }
        // 兼容旧宿主：它在收到 preflight 时已经直接开了 portal。
        if (!pre || pre.on !== true || !pre.stage) {
          throw new Error("宿主未开通顶层浮层通道");
        }
        remember(pre);
        active = true;
        registerActive();
        applyRoot(stageRect);
        return { stage: stageRect, viewport: viewport };
      });
    }

    /**
     * 上报浮板矩形。immediate=true 用于开板/拖动开始与结束，立刻往返；
     * 普通缩放更新按 150ms 合并，避开宿主 relay 频率闸。
     */
    function update(rect, wantFull, immediate) {
      if (!active) return Promise.resolve(null);
      var board = sanitize(rect);
      if (board) last = board;
      if (immediate) {
        if (timer) { window.clearTimeout(timer); timer = 0; }
        full = wantFull === true;
        return send();
      }
      if (full) return Promise.resolve(null);
      if (timer) return Promise.resolve(null);
      timer = window.setTimeout(function () {
        timer = 0;
        if (active) send();
      }, UPDATE_DELAY_MS);
      return Promise.resolve(null);
    }

    /** 宿主布局变化时推来的新舞台矩形：更新变量并重钉（仅开板期间）。 */
    function updateStage(stage, nextViewport) {
      var next = sanitize(stage);
      if (!next) return;
      stageRect = next;
      if (nextViewport) viewport = sanitizeViewport(nextViewport);
      if (active) applyRoot(stageRect);
    }

    /** 无条件收摊：宿主已退出 portal 却漏掉关闭握手时，把钉住的根节点放回普通流。 */
    function reset() {
      if (timer) { window.clearTimeout(timer); timer = 0; }
      active = false;
      full = false;
      last = null;
      unregisterActive();
      if (hasOtherActive()) return;
      removePin();
      clearRoot();
      stageRect = null;
    }

    function close() {
      if (timer) { window.clearTimeout(timer); timer = 0; }
      active = false;
      full = false;
      last = null;
      unregisterActive();
      if (hasOtherActive()) return Promise.resolve(null);
      if (!hostCall) {
        removePin();
        clearRoot();
        stageRect = null;
        return Promise.resolve(null);
      }
      // 先不摘 html.ed-sb-portal：宿主还没收回前 iframe 仍是全视口，类名在才钉得住
      // 舞台矩形；等宿主撤销 portal（reply / stage.portal.off / iframe 缩回 resize）再收。
      var releaseTimer = window.setTimeout(function () {
        releaseTimer = 0;
        settleIfHostLeft();
      }, 1200);
      return hostCall("stage.portal", { on: false }).then(function (result) {
        if (releaseTimer) { window.clearTimeout(releaseTimer); releaseTimer = 0; }
        settleIfHostLeft();
        return result;
      }, function () {
        if (releaseTimer) { window.clearTimeout(releaseTimer); releaseTimer = 0; }
        settleIfHostLeft();
        return null;
      });
    }

    /**
     * 1) 宿主已退出 portal（iframe 缩回原舞台尺寸）但 active 仍真：说明 on:false 握手
     *    或通知丢了，立刻 reset；
     * 2) 已关闭（active=false）但 html 仍挂着 portal 类：iframe 一缩回就收摊。
     */
    function healIfHostLeft() {
      if (active) {
        if (!stageRect) return;
        var w = window.innerWidth;
        var h = window.innerHeight;
        if (Math.abs(w - stageRect.width) <= 2 && Math.abs(h - stageRect.height) <= 2) reset();
        return;
      }
      settleIfHostLeft();
    }
    window.addEventListener("resize", healIfHostLeft);
    window.addEventListener("pageshow", healIfHostLeft);

    var api = {
      open: open,
      update: update,
      updateStage: updateStage,
      close: close,
      reset: reset,
      prepare: prepare,
      cancelPrepare: function () {
        if (!active) { removePin(); clearRoot(); clearStageVars(); }
      },
      applyRoot: applyRoot,
      clearRoot: clearRoot,
      isActive: function () { return active; },
      stage: function () { return stageRect; },
      viewport: function () { return viewport; }
    };
    instances.push(api);
    return api;
  }

  function resetAll() {
    instances.forEach(function (api) {
      try { api.reset(); } catch (error) { /* 逐帧兜底，一个失败不挡其余 */ }
    });
  }

  function updateStageAll(payload) {
    if (!payload || !payload.stage) return;
    instances.forEach(function (api) {
      try { api.updateStage(payload.stage, payload.viewport); } catch (error) { /* 同上 */ }
    });
  }

  global.JzoEditorSplitBoardPortal = {
    create: create,
    resetAll: resetAll,
    updateStage: updateStageAll
  };
})(window);
