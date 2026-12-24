/**
 * core_host.js —— 沙箱插件 ↔ 宿主的 jzo-plugin/1 协议封装。
 *
 * 只走 postMessage：请求 id 必须匹配 ^[A-Za-z0-9_-]{1,80}$（不用带点号的插件 id），
 * 响应原样带回 id；通知单向幂等；宿主发来的请求由 handlers 应答。
 */
(function (global) {
  "use strict";

  var PROTOCOL = "jzo-plugin/1";
  var DEFAULT_TIMEOUT = 30000;

  function create(deps) {
    deps = deps || {};
    var seq = 0;
    var pending = new Map();
    var requestHandlers = {};
    var eventHandlers = {};
    var targetWindow = global.parent && global.parent !== global ? global.parent : null;

    function nextId() {
      seq += 1;
      return "p" + seq + "_" + Date.now().toString(36);
    }

    function post(message) {
      if (!targetWindow || typeof targetWindow.postMessage !== "function") return false;
      try {
        targetWindow.postMessage(message, "*");
        return true;
      } catch (error) {
        return false;
      }
    }

    function request(method, payload, timeoutMs) {
      return new Promise(function (resolve, reject) {
        var id = nextId();
        var timeout = Number(timeoutMs) > 0 ? Number(timeoutMs) : DEFAULT_TIMEOUT;
        var timer = global.setTimeout(function () {
          if (!pending.has(id)) return;
          pending.delete(id);
          reject(new Error("宿主响应超时（" + Math.round(timeout / 1000) + "s）：" + method));
        }, timeout);
        pending.set(id, {
          resolve: function (value) { global.clearTimeout(timer); resolve(value); },
          reject: function (error) { global.clearTimeout(timer); reject(error); }
        });
        var sent = post({
          protocol: PROTOCOL, id: id, kind: "request", method: method, payload: payload || {}
        });
        if (!sent) {
          pending.delete(id);
          global.clearTimeout(timer);
          reject(new Error("没有可通信的宿主窗口"));
        }
      });
    }

    function notify(event, payload) {
      post({ protocol: PROTOCOL, kind: "notification", event: event, payload: payload || {} });
    }

    function dock(text, level, detail) {
      var packet = { text: String(text == null ? "" : text).slice(0, 200) };
      if (level) packet.level = level;
      if (detail) packet.detail = String(detail).slice(0, 20000);
      notify("region.dock", packet);
    }

    function reply(source, id, result) {
      try {
        source.postMessage({ protocol: PROTOCOL, id: id, kind: "response", ok: true, result: result }, "*");
      } catch (error) { /* 对端已摘除 */ }
    }

    function failReply(source, id, code, message) {
      try {
        source.postMessage({
          protocol: PROTOCOL, id: id, kind: "response", ok: false,
          error: { code: code, message: message, retryable: false }
        }, "*");
      } catch (error) { /* 对端已摘除 */ }
    }

    function onRequest(method, handler) {
      requestHandlers[method] = handler;
    }

    function onEvent(name, handler) {
      eventHandlers[name] = handler;
    }

    global.addEventListener("message", function (event) {
      var message = event.data;
      if (!message || message.protocol !== PROTOCOL) return;
      if (message.kind === "response") {
        var waiter = pending.get(message.id);
        if (!waiter) return;
        pending.delete(message.id);
        if (message.ok) {
          waiter.resolve(message.result || {});
        } else {
          var error = message.error || {};
          var failure = new Error(error.message || error.code || "宿主请求失败");
          failure.code = error.code || "HOST_ERROR";
          failure.retryable = Boolean(error.retryable);
          failure.detail = error.detail || "";
          waiter.reject(failure);
        }
        return;
      }
      if (message.kind === "notification") {
        var eventName = String(message.event || "");
        if (message.event === "ui.params.changed" || message.event === "basket.changed"
            || message.event === "system.question_updated" || message.event === "question.updated"
            || message.event === "paper.config_changed") {
          var handler = eventHandlers[eventName];
          if (handler) {
            try { handler(message.payload || {}); } catch (error) { dock("事件处理异常：" + error.message, "error"); }
          }
        }
        return;
      }
      if (message.kind === "request") {
        var method = String(message.method || "");
        if (method === "question.render") {
          reply(event.source, message.id, { html: "", height: 0 });
          return;
        }
        if (method === "theme.changed" || method === "locale.changed" || method === "question.updated") {
          reply(event.source, message.id, { accepted: true });
          return;
        }
        var handlerFn = requestHandlers[method];
        if (!handlerFn) {
          failReply(event.source, message.id, "UNSUPPORTED_METHOD", "未实现的方法：" + method);
          return;
        }
        Promise.resolve().then(function () {
          return handlerFn(message.payload || {});
        }).then(function (result) {
          reply(event.source, message.id, result === undefined ? {} : result);
        }, function (error) {
          failReply(event.source, message.id, (error && error.code) || "INVALID_PAYLOAD",
            (error && error.message) || "插件处理失败");
        });
      }
    });

    return {
      dock: dock,
      notify: notify,
      onEvent: onEvent,
      onRequest: onRequest,
      request: request
    };
  }

  global.JzoPaperHost = { create: create, PROTOCOL: PROTOCOL };
})(window);
