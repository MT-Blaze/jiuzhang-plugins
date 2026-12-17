/**
 * split_board_portal.js —— 切题画板向宿主借「顶层 portal」的小桥。
 *
 * 宿主把插件面板临时铺满浏览器视口、保持透明，并用轮廓裁切只露出原舞台与浮板；
 * 本桥负责：申请 portal、上报浮板矩形（普通更新节流、拖动切换整屏捕获即时发送）、
 * 把插件舞台 .ed-root 钉回原舞台矩形，关闭时原样收回。
 *
 * 开关无闪的关键：跨沙箱 iframe 改尺寸的同一帧里，用一条媒体查询把 .ed-root 从
 * 普通流切到「钉在舞台矩形」，宿主缩回时媒体查询同步失效、根节点立刻回普通流；
 * 宿主 postMessage 的往返只用来补类名/内联坐标和收尾，不再承担视觉切换。
 */
(function (global) {
  "use strict";

  var instances = [];

  function create(deps) {
    var hostCall = deps.hostCall;
    var root = deps.root || document.getElementById("edRoot");
    var htmlEl = document.documentElement;
    var UPDATE_DELAY_MS = 150;
    var PIN_STYLE_ID = "edSbPortalPin";

    var active = false;
    var full = false;
    var last = null;
    var stageRect = null;
    var viewport = { width: window.innerWidth, height: window.innerHeight };
    var timer = 0;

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

    function remember(result) {
      if (result && result.stage) stageRect = sanitize(result.stage);
      if (result && result.viewport) {
        viewport = {
          width: number(result.viewport.width, window.innerWidth),
          height: number(result.viewport.height, window.innerHeight)
        };
      } else {
        viewport = { width: window.innerWidth, height: window.innerHeight };
      }
    }

    /** 旧接口保留：不再靠隐藏根节点等宿主来回（那会露出底色闪一帧）。 */
    function prepare() {}

    function removePin() {
      var node = document.getElementById(PIN_STYLE_ID);
      if (node && node.parentNode) node.parentNode.removeChild(node);
    }

    /**
     * 找一条只在「iframe 被撑成全视口」时才成立的媒体条件：
     * 舞台尺寸 < 全视口尺寸时取两者中点；这样宿主一改 iframe 尺寸，
     * 媒体查询就在同一次样式计算里生效/失效，跟宿主 DOM 改动同一个绘制帧。
     */
    function pinCondition(stage, vp) {
      // 只在 iframe 被宿主撑到「完整视口」时成立：只要宿主把 iframe 缩回正常舞台
      // （哪怕侧栏/底栏收起导致正常舞台变宽变高），媒体条件立刻失效，定位钉自动松开。
      if (!stage || !vp || !(vp.width > 0) || !(vp.height > 0)) return "";
      if (vp.width <= stage.width + 0.5 && vp.height <= stage.height + 0.5) return "";
      var w = Math.max(0, vp.width - 0.5).toFixed(2);
      var h = Math.max(0, vp.height - 0.5).toFixed(2);
      return "(min-width: " + w + "px) and (min-height: " + h + "px)";
    }

    /** 用媒体查询把根节点钉在舞台矩形，只在 iframe 处于全视口期间生效。 */
    function installPin(stage, vp) {
      removePin();
      if (!stage) return false;
      var cond = pinCondition(stage, vp);
      if (!cond) return false;
      var style = document.createElement("style");
      style.id = PIN_STYLE_ID;
      style.textContent = "@media " + cond + " {"
        + " html, html body { background: transparent !important; overflow: hidden !important; }"
        + " html .ed-root { position: fixed !important;"
        + " left: " + Math.round(stage.left) + "px !important;"
        + " top: " + Math.round(stage.top) + "px !important;"
        + " width: " + Math.round(stage.width) + "px !important;"
        + " height: " + Math.round(stage.height) + "px !important;"
        + " z-index: 1 !important; background: #e9e2d6 !important; overflow: hidden !important; }"
        + "}";
      (document.head || document.documentElement).appendChild(style);
      return true;
    }

    function applyRoot(stage) {
      if (!stage) return;
      htmlEl.classList.remove("ed-sb-portal-wait");
      htmlEl.classList.add("ed-sb-portal");
      // 不再把 left/top/width/height 写死成内联样式：内联钉位在宿主收回全屏
      // 后万一漏清，会让 .ed-root 永久停在旧舞台矩形，整块画布向左错位。
      // 改为只挂带「完整视口」媒体条件的样式表，iframe 一缩回舞台自动失效。
      clearInlineRoot();
      if (!root) return;
      if (!installPin(stage, viewport)) {
        // 极端环境拿不到视口尺寸时的兜底：仍用内联钉位，但尺寸本就不比舞台大。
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
      clearInlineRoot();
    }

    function send() {
      if (!active || !hostCall) return Promise.resolve(null);
      var payload = { on: true, full: full };
      if (last) payload.board = last;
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
      return payload;
    }

    /** 申请进入宿主顶层 portal；成功返回原舞台与视口矩形。 */
    function open(rect) {
      prepare();
      last = sanitize(rect);
      full = false;
      if (!hostCall) return Promise.reject(new Error("没有宿主通道"));
      // 先问舞台矩形但不切面板：拿到坐标后先装好媒体查询，再让宿主撑开 iframe。
      return hostCall("stage.portal", { on: true, full: false, preflight: true }).then(function (pre) {
        if (pre && pre.preflight === true) {
          if (!pre.stage) throw new Error("宿主未返回舞台矩形");
          remember(pre);
          installPin(stageRect, { width: viewport.width, height: viewport.height });
          return hostCall("stage.portal", activatePayload()).then(function (result) {
            if (!result || result.on !== true || !result.stage) {
              removePin();
              throw new Error("宿主未开通顶层浮层通道");
            }
            remember(result);
            active = true;
            applyRoot(stageRect);
            return { stage: stageRect, viewport: viewport };
          });
        }
        // 兼容旧宿主：它在收到 preflight 时已经直接开了 portal。
        if (!pre || pre.on !== true || !pre.stage) {
          throw new Error("宿主未开通顶层浮层通道");
        }
        remember(pre);
        active = true;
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

    /** 无条件收摊：宿主已退出 portal 却漏掉关闭握手时，把钉在舞台矩形上的根节点放回普通流。 */
    function reset() {
      if (timer) { window.clearTimeout(timer); timer = 0; }
      active = false;
      full = false;
      last = null;
      removePin();
      clearRoot();
      stageRect = null;
    }

    function close() {
      if (timer) { window.clearTimeout(timer); timer = 0; }
      var wasActive = active;
      active = false;
      full = false;
      last = null;
      if (!wasActive || !hostCall) {
        removePin();
        clearRoot();
        stageRect = null;
        return Promise.resolve(null);
      }
      // 先把根节点交回媒体查询托管（当前仍是全视口，视觉不变），再摘类名/内联。
      // 宿主一撤销 portal、iframe 缩回舞台，媒体条件同步失效，页面无感回普通流。
      installPin(stageRect, { width: window.innerWidth, height: window.innerHeight });
      clearRoot();
      // 宿主回复万一丢失（页签被切走/iframe 被缩回等），定位钉也必须自己失效；
      // 否则 .ed-root 会永久停在旧舞台矩形里，画布整块错位成「左空一条、右边被截」。
      var releaseTimer = window.setTimeout(removePin, 1200);
      return hostCall("stage.portal", { on: false }).then(function (result) {
        window.clearTimeout(releaseTimer);
        removePin();
        if (result) remember(result);
        stageRect = null;
        return result;
      }, function () {
        window.clearTimeout(releaseTimer);
        removePin();
        stageRect = null;
        return null;
      });
    }

    /**
     * 宿主已经退出 portal（iframe 缩回原舞台尺寸），但本帧仍停在 portal 态：
     * 说明 on:false 握手或回复丢了，立刻撤销钉位与 ed-sb-portal 类，杜绝残留错位。
     */
    function healIfHostLeft() {
      if (!active || !stageRect) return;
      var w = window.innerWidth;
      var h = window.innerHeight;
      if (Math.abs(w - stageRect.width) <= 2 && Math.abs(h - stageRect.height) <= 2) reset();
    }
    window.addEventListener("resize", healIfHostLeft);
    window.addEventListener("pageshow", healIfHostLeft);

    var api = {
      open: open,
      update: update,
      close: close,
      reset: reset,
      prepare: prepare,
      cancelPrepare: function () {
        if (!active) { removePin(); clearRoot(); }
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

  global.JzoEditorSplitBoardPortal = { create: create, resetAll: resetAll };
})(window);
