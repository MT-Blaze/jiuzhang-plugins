/**
 * ui_model_install.js —— 本地模型安装/卸载动线（现在本地只保留 MinerU·本地一个接口）。
 *
 * 点头才出网（models.mineru_install，国内镜像测速选路）；卸载弹确认后调
 * models.uninstall_mineru（后端先停服再删 engines/mineru/）。失败显性不静默。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var dockWarn = deps.dockWarn;
    var hostCall = deps.hostCall;
    var refreshed = deps.refreshed;
    var say = deps.say;
    var timer = null;

    function busy(button, label) {
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      button.textContent = label;
    }

    function restore(button, label) {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      button.textContent = label;
    }

    function stopPolling() {
      if (timer) window.clearInterval(timer);
      timer = null;
    }

    function watch(name) {
      if (timer) return;
      var polls = 0;
      timer = window.setInterval(function () {
        polls += 1;
        hostCall("models.mineru_status", {}, 15000).then(function (status) {
          var state = String((status && status.state) || "");
          var step = String((status && status.step) || "");
          var message = String((status && status.message) || "");
          if (state === "installing") {
            say("正在安装" + name + "：" + (step || "准备中") + (message ? "（" + message + "）" : ""));
            if (polls < 300) return;
          }
          stopPolling();
          if (state === "error") {
            say(name + "安装失败：" + message);
            dockWarn("模型配置：" + name + "安装失败：" + message);
          }
          refreshed();
        }, function () { stopPolling(); });
      }, 4000);
    }

    function install(entry, button) {
      var name = String(entry.name || "MinerU·本地");
      if (!window.confirm("安装本地 MinerU 会把隔离环境装进 engines/mineru/（国内镜像，首次约 1–2GB 依赖 + 1–3GB 模型），仍要安装？")) return;
      busy(button, "安装中…");
      say("正在发起" + name + "一键安装（国内镜像测速选路）…");
      hostCall("models.mineru_install", {}, 20000).then(function () {
        watch(name);
      }, function (error) {
        restore(button, String(entry.state || "") === "blocked" ? "重试安装" : "安装");
        say("安装请求失败：" + ((error && error.message) || "未知原因"));
        dockWarn("模型配置：" + name + "安装请求失败：" + ((error && error.message) || "未知原因"));
      });
    }

    function uninstall(entry, button) {
      var name = String(entry.name || entry.id || "MinerU·本地");
      if (!window.confirm("确认卸载「" + name + "」？将先停服务再删除 engines/mineru/ 整个目录（含已下权重），下次使用要重新安装。已保存题目不受影响。")) return;
      busy(button, "卸载中…");
      say("正在卸载" + name + "…");
      hostCall("models.uninstall_mineru", {}, 60000).then(function (result) {
        say(String((result && result.message) || (name + " 已卸载。")));
        refreshed();
      }, function (error) {
        restore(button, "卸载");
        say("卸载失败：" + ((error && error.message) || "未知原因"));
        dockWarn("模型配置：" + name + "卸载失败：" + ((error && error.message) || "未知原因"));
      });
    }

    return { install: install, uninstall: uninstall };
  }

  global.JzoEditorModelInstall = { create: create };
})(window);
