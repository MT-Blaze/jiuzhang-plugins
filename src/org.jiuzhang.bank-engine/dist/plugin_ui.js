/**
 * 题库看板 · 画布辅助（DOM 小工具 + 题库速览挂载）。
 *
 * 四张数据卡的数字刷新、错误条、速览面板的依赖注入都收在这里；
 * 组合根（plugin.js）在协议入口前调一次 init，把 root / el / 宿主通道交进来。
 * 速览面板本体在 browse.js，本模块只负责把 deps 摊平后挂上去——
 * browse.js 不在（被整块下架）时给一行「模块未加载」，看板照旧。
 *
 * 整块下架：删本文件、index.html 的引用与 plugin.js 里 window.DbUi 的调用即可。
 */
(function (global) {
  "use strict";

  var deps = null;

  function init(config) {
    deps = config || {};
  }

  function el(tag, className, text) {
    return deps.el(tag, className, text);
  }

  function num(v) {
    return typeof v === "number" ? String(v) : "—";
  }

  function showError(message) {
    var box = el("div", "db-error");
    box.setAttribute("role", "alert");
    box.textContent = message;
    deps.root.insertBefore(box, deps.root.children[1] || null);
  }

  function clearError() {
    var old = deps.root.querySelector(".db-error");
    if (old && old.parentNode) old.parentNode.removeChild(old);
  }

  /** 四张数据卡只刷数字与标签，DOM 骨架归 plugin.js 的 buildSkeleton。 */
  function renderStats(stats) {
    var cards = document.getElementById("dbCards");
    if (!cards) return;
    var items = [
      { kind: "total", label: "总题数", value: stats.total_questions },
      { kind: "today", label: "今日入库", value: stats.today_added },
      { kind: "pending", label: "待审核", value: stats.pending_review },
      { kind: "stored", label: "已落库", value: stats.stored_total }
    ];
    var cardsNodes = cards.querySelectorAll(".db-card");
    items.forEach(function (item, index) {
      var card = cardsNodes[index];
      if (!card) return;
      card.querySelector(".db-card-label").textContent = item.label;
      card.querySelector(".db-card-value").textContent = num(item.value);
    });
  }

  /** 速览面板整块交给 browse.js；它不在就看板照旧。renderTags 由组合根给（列表标签串同源）。 */
  function buildBrowseNode(renderTags) {
    if (!global.DbBrowse) {
      return el("p", "db-empty", "题库速览模块未加载。");
    }
    var meta = global.DbMeta;
    return global.DbBrowse.mount({
      call: deps.call, el: deps.el, notifyHost: deps.notifyHost, dock: deps.dock,
      difficultyOptions: meta.difficultyOptions,
      moduleList: meta.modules,
      sourceKinds: meta.SOURCE_KINDS,
      renderTags: renderTags,
      moduleText: meta.moduleText
    });
  }

  global.DbUi = {
    init: init,
    num: num,
    showError: showError,
    clearError: clearError,
    renderStats: renderStats,
    buildBrowseNode: buildBrowseNode
  };
})(window);
