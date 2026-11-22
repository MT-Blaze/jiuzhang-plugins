/**
 * 控制台装配：全局设置 → 页签管理器 → 辅助栏 → 默认【数据看板】。
 * 分类页签经 openCategory 统一开口：已存在直接激活，不存在才新开（阶段一交互核心）。
 * 内嵌模式（?embedded=1&cat=xxx）：作为工作台画布的原地层时只渲染指定分类，
 * 顶栏/辅助栏/页签条由工作台接管，这里不再重复画一份；换表走 window.DcEmbedded.go。
 * 二级标签状态：只认 URL 的 cat/sub 参数，刷新后停在原标签。
 */
(function () {
  "use strict";

  var subMemory = {};

  function defaultSub(category) {
    var subs = window.DcCatalog.subsOf(category);
    return subs.length ? subs[0].key : "";
  }

  function replaceRoute(catKey, subKey) {
    try {
      var url = new URL(window.location.href);
      if (catKey) url.searchParams.set("cat", catKey);
      else url.searchParams.delete("cat");
      if (subKey) url.searchParams.set("sub", subKey);
      else url.searchParams.delete("sub");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    } catch (error) { /* 老浏览器不支持 URL 时只保留页内记忆 */ }
  }

  function boot() {
    var params = new URLSearchParams(window.location.search);
    var embedded = params.get("embedded") === "1";
    if (embedded) document.body.classList.add("dc-embedded");
    // 独立页交给文档滚动，靠 dict_console.css 的 html.dc-standalone 恒留滚动槽
    document.documentElement.classList.toggle("dc-standalone", !embedded);

    var subTabs = {};   // 分类 key -> 二级标签句柄，供内嵌模式原地换表

    var ctx = {
      globals: window.DcGlobals,
      registerSubTabs: function (categoryKey, handle) { subTabs[categoryKey] = handle; },
      subFor: function (categoryKey) {
        var routed = params.get("cat") === categoryKey ? params.get("sub") : "";
        return routed || subMemory[categoryKey] || "";
      },
      rememberSub: function (categoryKey, subKey) {
        if (!subKey) return;
        subMemory[categoryKey] = subKey;
        params.set("cat", categoryKey);
        params.set("sub", subKey);
        replaceRoute(categoryKey, subKey);
      },
      openCategory: function (key) {
        var category = window.DcCatalog.byKey(key);
        if (!category) return;
        tabs.open(category.key, category.title, function (panel, tab) {
          window.DcPanels.renderCategory(panel, tab, ctx, category);
        });
      },
      openDict: function (categoryKey, table) {
        var category = window.DcCatalog.byKey(categoryKey);
        var sub = window.DcCatalog.subOf(category, table);
        if (!category || !sub) return;
        tabs.open("dict:" + sub.key, sub.label, function (panel, tab) {
          window.DcPanels.renderDict(panel, tab, ctx, category, sub);
        });
      }
    };

    var tabs = new window.DcTabs(
      document.getElementById("dcTabs"),
      document.getElementById("dcPanels"),
      { onChange: function (key) {
        var category = window.DcCatalog.byKey(key);
        if (category) {
          replaceRoute(key, subMemory[key] || defaultSub(category));
        } else {
          params.delete("cat");
          params.delete("sub");
          replaceRoute(null, null);
        }
      } }
    );

    if (!embedded) {
      window.DcSidebar.init(ctx, {
        navList: document.getElementById("dcNavList"),
        backupBtn: document.getElementById("dcBackupBtn"),
        importBtn: document.getElementById("dcImportBtn"),
        opsState: document.getElementById("dcOpsState")
      });
    }

    var wanted = String(params.get("cat") || "");
    if (window.DcCatalog.byKey(wanted)) {
      ctx.openCategory(wanted);
    } else {
      tabs.open("dashboard", "题库总览", function (panel, tab) {
        window.DcPanels.renderDashboard(panel, tab, ctx);
      }, { pinned: true });
    }

    // 内嵌模式的原地路由：工作台画布点右栏小标签时走这里换表，不重载本文档。
    if (embedded) {
      window.DcEmbedded = {
        go: function (categoryKey, subKey) {
          if (!window.DcCatalog.byKey(categoryKey)) return false;
          ctx.openCategory(categoryKey);
          if (subKey && subTabs[categoryKey]) subTabs[categoryKey].activate(subKey);
          return true;
        }
      };
    }

    window.DcGlobals.init({
      stage: document.getElementById("dcStage"),
      subject: document.getElementById("dcSubject"),
      textbook: document.getElementById("dcTextbook")
    }, document.getElementById("dcGlobalsState"), {
      toggle: document.getElementById("dcGlobalsToggle"),
      panel: document.getElementById("dcGlobalsPanel"),
      confirm: document.getElementById("dcGlobalsConfirm"),
      label: document.getElementById("dcGlobalsToggleLabel")
    }).catch(function () {
      /* 失败原因已写进辅助栏状态行，画布照常可用 */
    });
  }

  function start() {
    window.DcCatalog.ready.then(boot, function (error) {
      var host = document.getElementById("dcPanels");
      if (!host) return;
      var box = document.createElement("p");
      box.className = "dc-panel-state dc-panel-error";
      box.setAttribute("role", "alert");
      box.textContent = "题库字典目录没读到：" + ((error && error.message) || "未知原因");
      host.appendChild(box);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
