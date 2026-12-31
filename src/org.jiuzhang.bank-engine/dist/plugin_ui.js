(function (global) { "use strict"; var deps = null; function init(config) { deps = config || {}; }
function el(tag, className, text) { return deps.el(tag, className, text); }
function num(v) { return typeof v === "number" ? String(v) : "—"; }
function showError(message) { var box = el("div", "db-error"); box.setAttribute("role", "alert"); box.textContent = message; deps.root.insertBefore(box, deps.root.children[1] || null); }
function clearError() { var old = deps.root.querySelector(".db-error"); if (old && old.parentNode) old.parentNode.removeChild(old); }
function renderStats(stats, pendingCount) { var cards = document.getElementById("dbCards"); if (!cards) return; var items = [
{ kind: "total", label: "总题数", value: stats.total_questions }, { kind: "today", label: "今日入库", value: stats.today_added }, { kind: "pending", label: "待审核", value: pendingCount }, { kind: "stored", label: "已落库", value: stats.stored_total }
]; var cardsNodes = cards.querySelectorAll(".db-card"); items.forEach(function (item, index) { var card = cardsNodes[index]; if (!card) return; card.querySelector(".db-card-label").textContent = item.label; card.querySelector(".db-card-value").textContent = num(item.value); }); }
global.DbUi = { init: init, num: num, showError: showError, clearError: clearError, renderStats: renderStats
}; })(window);
