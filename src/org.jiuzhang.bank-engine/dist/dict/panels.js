(function () { "use strict"; function el(tag, className, text) { var node = document.createElement(tag); if (className) node.className = className; if (text != null) node.textContent = text; return node; }
function stateBox(panel, message) { var box = el("p", "dc-panel-state", message); box.setAttribute("role", "status"); panel.appendChild(box); return box; }
function errorBox(panel, error, retry) { var box = el("p", "dc-panel-state dc-panel-error", "加载失败：" + error.message); box.setAttribute("role", "alert"); panel.appendChild(box); var btn = el("button", "dc-btn", "重试"); btn.type = "button"; btn.addEventListener("click", retry); panel.appendChild(btn);
}
function stat(num, label) { var box = el("div", "dc-stat"); box.appendChild(el("span", "dc-stat-num", String(num))); box.appendChild(el("span", "dc-stat-label", label)); return box; }
function categoryCount(category, counts) { return category.items.reduce(function (sum, item) { return sum + (counts[item.table] || 0); }, 0); }
function renderDashboard(panel, tab, ctx) { panel.textContent = ""; panel.appendChild(el("h2", "dc-panel-title", "数据看板")); var globalsLine = el("p", "dc-panel-hint", "当前全局设置：" + ctx.globals.label()); panel.appendChild(globalsLine); function syncGlobals() { if (!panel.isConnected) {
document.removeEventListener(window.DcGlobals.EVENT_NAME, syncGlobals); return; }
globalsLine.textContent = "当前全局设置：" + ctx.globals.label(); }
document.addEventListener(window.DcGlobals.EVENT_NAME, syncGlobals); var loading = stateBox(panel, "正在读取引擎库状态…"); window.DcClient.fetchJson("/api/bank/engine/status").then(function (status) { if (!panel.isConnected) return; loading.remove(); var row = el("div", "dc-stat-row");
row.appendChild(stat(status.table_count, "数据表")); row.appendChild(stat("v" + status.schema_version, "结构版本")); var integrityStat = stat(status.integrity === "ok" ? "正常" : (status.integrity === "unchecked" ? "未检查" : String(status.integrity)), "完整性（按需）"); var fkStat = stat(status.integrity_checked === false ? "—" : String(status.foreign_key_violations), "外键违规"); row.appendChild(integrityStat); row.appendChild(fkStat); var checkBtn = el("button", "dc-btn", "检查完整性"); checkBtn.type = "button"; checkBtn.addEventListener("click", function () { checkBtn.disabled = true; checkBtn.setAttribute("aria-busy", "true"); window.DcClient.fetchJson("/api/bank/engine/integrity").then(function (info) { checkBtn.disabled = false; checkBtn.removeAttribute("aria-busy"); if (!panel.isConnected) return; var label = info && info.integrity === "ok" ? "正常" : String((info && info.integrity) || "未知"); integrityStat.firstChild.textContent = label; fkStat.firstChild.textContent = String(Number(info && info.foreign_key_violations) || 0); }, function () { checkBtn.disabled = false; checkBtn.removeAttribute("aria-busy"); if (!panel.isConnected) return; integrityStat.firstChild.textContent = "检查失败"; }); }); row.appendChild(checkBtn); panel.appendChild(row);
panel.appendChild(el("h3", "dc-panel-title", "字典分类")); var grid = el("div", "dc-card-grid"); window.DcCatalog.CATEGORIES.forEach(function (category) { var card = el("div", "dc-card"); card.appendChild(el("h3", "dc-card-name", category.title)); var count = el("p", "dc-card-count");
if (category.machine) { count.appendChild(el("strong", "", "整机生效")); count.appendChild(document.createTextNode(" · 闭集＋开集")); } else { count.appendChild(el("strong", "", String(categoryCount(category, status.counts || {}))));
count.appendChild(document.createTextNode(" 行 · " + category.items.length + " 张表")); }
card.appendChild(count); card.appendChild(el("p", "dc-card-desc", category.desc)); var btn = el("button", "dc-btn", "打开分类"); btn.type = "button"; btn.addEventListener("click", function () { ctx.openCategory(category.key); }); card.appendChild(btn); grid.appendChild(card); });
panel.appendChild(grid); }).catch(function (error) { if (!panel.isConnected) return; loading.remove(); errorBox(panel, error, function () { renderDashboard(panel, tab, ctx); }); }); }
function renderSub(host, sub, ctx, category) { if (sub.mode === "module-linkage") { if (window.DcModuleTree) window.DcModuleTree.mount(host, ctx); return; }
if (sub.mode === "linkage") { if (window.DcLinkage) window.DcLinkage.mount(host, ctx); return; }
if (sub.mode === "regions-schools") { if (window.DcEntitySchools) window.DcEntitySchools.mount(host, ctx); return; }
if (sub.mode === "textbooks-chapters") { if (window.DcEntityTextbooks) window.DcEntityTextbooks.mount(host, ctx); return; }
if (sub.mode === "norm-dict") { if (window.DcNormDict) window.DcNormDict.mount(host, ctx); return; }
if (sub.mode === "chapters") { if (window.DcChapterTree) window.DcChapterTree.mount(host, ctx); return; }
var item = window.DcCatalog.itemOf(category, sub.table) || { table: sub.table, name: sub.label
}; window.DcTable.mount(host, item, ctx); }
function renderCategory(panel, tab, ctx, category) { panel.textContent = ""; var subs = window.DcCatalog.subsOf(category); var handle = window.DcSubTabs.mount(panel, { idPrefix: category.key, label: category.title + "二级标签", items: subs.map(function (sub) { return { key: sub.key, label: sub.label,
render: function (host) { renderSub(host, sub, ctx, category); }
}; }), initial: typeof ctx.subFor === "function" ? ctx.subFor(category.key) : "", onActivate: function (subKey) { if (typeof ctx.rememberSub === "function") ctx.rememberSub(category.key, subKey); }
}); if (typeof ctx.registerSubTabs === "function") ctx.registerSubTabs(category.key, handle); }
function renderDict(panel, tab, ctx, category, sub) { panel.textContent = ""; panel.appendChild(el("h2", "dc-panel-title", sub.label)); renderSub(panel, sub, ctx, category); }
window.DcPanels = { renderDashboard: renderDashboard, renderCategory: renderCategory, renderDict: renderDict
}; })();
