/**
 * 题库看板 · 画布辅助（DOM 小工具）。
 *
 * 四张数据卡的数字刷新与错误条都收在这里；
 * 组合根（plugin.js）在协议入口前调一次 init，把 root / el / 宿主通道交进来。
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

  /** 四张数据卡只刷数字与标签，DOM 骨架归 plugin.js 的 buildSkeleton。
   *  pendingCount 来自宿主 pending.batch_list 的待审池实时汇总；取不到传 null 显示「—」。 */
  function renderStats(stats, pendingCount) {
    var cards = document.getElementById("dbCards");
    if (!cards) return;
    var items = [
      { kind: "total", label: "总题数", value: stats.total_questions },
      { kind: "today", label: "今日入库", value: stats.today_added },
      { kind: "pending", label: "待审核", value: pendingCount },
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

  global.DbUi = {
    init: init,
    num: num,
    showError: showError,
    clearError: clearError,
    renderStats: renderStats
  };
})(window);
