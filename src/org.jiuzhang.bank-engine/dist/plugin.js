(function () { "use strict"; var PROTOCOL = "jzo-plugin/1"; var REQUEST_TIMEOUT_MS = 15000; var REFRESH_DEBOUNCE_MS = 280; var PLUGIN_ID = "org.jiuzhang.bank-engine"; var HEAT_RANGES = [
{ key: "week", label: "近一周", title: "近一周", days: 7 }, { key: "month", label: "近一月", title: "近一月", days: 30 }, { key: "year", label: "近一年", title: "过去 365 天", days: 365 }
]; var DEFAULT_HEAT_RANGE = "week"; var WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]; var root = document.getElementById("root"); var seq = 0; var pending = new Map(); var refreshTimer = 0; var activated = false; var activeSlot = ""; var heatRange = DEFAULT_HEAT_RANGE;
var heatDays = []; var uiDedupe = null; function call(method, payload) { return new Promise(function (resolve, reject) { seq += 1; var id = "p" + seq + "_" + Date.now().toString(36); var timer = window.setTimeout(function () { pending.delete(id); reject(new Error(method + " 超时（15s）"));
}, REQUEST_TIMEOUT_MS); pending.set(id, { resolve: function (value) { window.clearTimeout(timer); resolve(value); }, reject: function (error) { window.clearTimeout(timer); reject(error); }
}); window.parent.postMessage({ protocol: PROTOCOL, id: id, kind: "request", method: method, payload: payload || {}
}, "*"); }); }
function notifyHost(event, payload) { window.parent.postMessage({ protocol: PROTOCOL, kind: "notification", event: event, payload: payload || {}
}, "*"); }
function dock(text) { notifyHost("region.dock", { text: text }); }
function reply(target, id, result) { target.postMessage({ protocol: PROTOCOL, id: id, kind: "response", ok: true, result: result }, "*"); }
function fail(target, id, code, message) { target.postMessage({ protocol: PROTOCOL, id: id, kind: "response", ok: false, error: { code: code, message: message, retryable: false }
}, "*"); }
function escapeHtml(text) { return String(text == null ? "" : text)
.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
function el(tag, className, text) { var node = document.createElement(tag); if (className) node.className = className; if (text !== undefined && text !== null) node.textContent = text; return node; }
function buildDictNav() { root.textContent = ""; window.DbRail.mount(root, { call: call, dock: dock, el: el }); root.hidden = false; }
function levelOf(count) { if (count <= 0) return 0; if (count <= 2) return 1; if (count <= 5) return 2; if (count <= 9) return 3; return 4; }
function buildSkeleton() { root.textContent = ""; root.appendChild(el("h1", "db-title", "数据看板")); var sub = el("p", "db-sub", "录题数据一览 · 数据来自当前活跃题库（只读）"); root.appendChild(sub); var cards = el("div", "db-cards"); cards.id = "dbCards"; ["total", "today", "pending", "stored"].forEach(function (kind) {
var card = el("div", "db-card"); card.setAttribute("data-kind", kind); card.appendChild(el("div", "db-card-label", "")); card.appendChild(el("div", "db-card-value", "—")); cards.appendChild(card); }); root.appendChild(cards); var heatPanel = el("section", "db-heatmap-panel");
var head = el("div", "db-panel-head"); var title = el("h2", "db-panel-title", heatSpec().title + "录题数据"); title.id = "dbHeatTitle"; head.appendChild(title); var sw = el("div", "db-range-switch"); sw.id = "dbRangeSwitch"; sw.setAttribute("role", "group"); sw.setAttribute("aria-label", "热力图时间范围");
HEAT_RANGES.forEach(function (spec) { var button = el("button", "db-range-btn", spec.label); button.type = "button"; button.setAttribute("data-range", spec.key); button.setAttribute("aria-pressed", String(spec.key === heatRange));
button.addEventListener("click", function () { setHeatRange(spec.key); }); sw.appendChild(button); }); head.appendChild(sw); heatPanel.appendChild(head); var scroll = el("div", "db-heatmap-scroll"); var grid = el("div", "db-heatmap db-heatmap--" + heatRange); grid.id = "dbHeatmap";
grid.setAttribute("role", "img"); grid.setAttribute("aria-label", heatSpec().title + "按日入库数量热力图"); scroll.appendChild(grid); heatPanel.appendChild(scroll); var legend = el("div", "db-legend"); legend.appendChild(el("span", "", "少")); [0, 1, 2, 3, 4].forEach(function (level) {
var cell = el("span", "db-cell"); cell.setAttribute("data-level", String(level)); legend.appendChild(cell); }); legend.appendChild(el("span", "", "多")); heatPanel.appendChild(legend); root.appendChild(heatPanel);
window.DbUi.init({ root: root, el: el, call: call, notifyHost: notifyHost, dock: dock }); if (window.DbDedupe) { uiDedupe = window.DbDedupe.create({ call: call, el: el, dock: dock }); root.appendChild(uiDedupe.node); }
root.hidden = false; }
function heatSpec(key) { var wanted = key || heatRange; for (var i = 0; i < HEAT_RANGES.length; i += 1) { if (HEAT_RANGES[i].key === wanted) return HEAT_RANGES[i]; }
return HEAT_RANGES[HEAT_RANGES.length - 1]; }
function weekdayIndex(date) { var day = new Date(String(date) + "T00:00:00Z"); return (day.getUTCDay() + 6) % 7; }
function cellNode(cell, className) { var node = el("span", className || "db-cell"); node.setAttribute("data-level", String(levelOf(cell.count))); node.setAttribute("data-date", cell.date); node.title = cell.date + "：" + cell.count + " 题";
node.setAttribute("aria-label", cell.date + "，" + cell.count + " 题"); return node; }
function blankCell(className) { var blank = el("span", className || "db-cell"); blank.style.visibility = "hidden"; return blank; }
function appendYearGrid(fragment, days) { var pad = days.length ? weekdayIndex(days[0].date) : 0; for (var i = 0; i < pad; i += 1) fragment.appendChild(blankCell()); days.forEach(function (cell) { fragment.appendChild(cellNode(cell)); }); }
function appendMonthGrid(fragment, days) { days.forEach(function (cell) { fragment.appendChild(cellNode(cell)); }); var slots = Math.max(35, Math.ceil(days.length / 7) * 7); for (var i = days.length; i < slots; i += 1) fragment.appendChild(blankCell()); }
function appendWeekGrid(fragment, days) { days.forEach(function (cell) { var node = cellNode(cell, "db-cell db-cell--lg"); node.appendChild(el("span", "db-cell-weekday", WEEKDAY_LABELS[weekdayIndex(cell.date)])); node.appendChild(el("span", "db-cell-count", String(cell.count)));
fragment.appendChild(node); }); }
function drawHeatmap() { var grid = document.getElementById("dbHeatmap"); if (!grid) return; var spec = heatSpec(); var days = heatDays.length > spec.days ? heatDays.slice(heatDays.length - spec.days) : heatDays.slice(); grid.textContent = ""; grid.className = "db-heatmap db-heatmap--" + heatRange;
grid.setAttribute("aria-label", spec.title + "按日入库数量热力图"); var fragment = document.createDocumentFragment(); if (heatRange === "week") appendWeekGrid(fragment, days); else if (heatRange === "month") appendMonthGrid(fragment, days); else appendYearGrid(fragment, days); grid.appendChild(fragment); }
function setHeatRange(key) { var spec = heatSpec(key); if (spec.key === heatRange) return; heatRange = spec.key; var title = document.getElementById("dbHeatTitle"); if (title) title.textContent = spec.title + "录题数据"; var buttons = document.querySelectorAll(".db-range-btn");
for (var i = 0; i < buttons.length; i += 1) { buttons[i].setAttribute("aria-pressed", String(buttons[i].getAttribute("data-range") === heatRange)); }
drawHeatmap(); }
function renderHeatmap(days) { if (!Array.isArray(days)) return; heatDays = days; drawHeatmap(); }
function pendingPoolCount() { return call("pending.batch_list", { light: true, summary: true }).then(function (result) { var batches = result && result.batches; if (!Array.isArray(batches)) return null; var total = 0; for (var i = 0; i < batches.length; i += 1) { var count = batches[i] && batches[i].pending_count;
if (typeof count !== "number" || !isFinite(count) || count < 0) return null; total += Math.floor(count); }
return total; }).catch(function () { return null; }); }
function loadAll(firstLoad) { window.DbMeta.ensureDictionary(call, function () { }); return Promise.all([
call("bank.dashboard_stats"), call("bank.dashboard_heatmap"), pendingPoolCount()
]).then(function (results) { window.DbUi.clearError(); window.DbUi.renderStats(results[0] || {}, results[2]); renderHeatmap(results[1]); if (firstLoad) { var stats = results[0] || {}; dock("数据看板已就绪：共 " + window.DbUi.num(stats.total_questions) + " 题，今日入库 "
+ window.DbUi.num(stats.today_added) + " 题。"); }
}).catch(function (error) { window.DbUi.clearError(); window.DbUi.showError("看板数据加载失败：" + error.message + "（底座其它功能不受影响）"); if (firstLoad) dock("数据看板加载失败：" + error.message); }); }
function scheduleRefresh() { if (!activated) return; window.clearTimeout(refreshTimer); refreshTimer = window.setTimeout(function () { loadAll(false); }, REFRESH_DEBOUNCE_MS); }
var COMMAND_GRADES = ["高一", "高二", "高三"]; var COMMAND_DIFFICULTIES = ["L1", "L2", "L3", "L4", "L5"]; var COMMAND_TYPES = ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"]; function cut(value, max) { if (typeof value !== "string") return "";
return value.length > max ? value.slice(0, max) : value; }
function pick(value, allowed) { return allowed.indexOf(value) >= 0 ? value : ""; }
function clampLimit(value) { var limit = Number(value); if (!isFinite(limit)) return 5; return Math.max(1, Math.min(20, Math.round(limit))); }
window.addEventListener("message", function (event) { var msg = event.data; if (!msg || msg.protocol !== PROTOCOL) return; if (msg.kind === "response") { var waiter = pending.get(msg.id); if (!waiter) return; pending.delete(msg.id); if (msg.ok) waiter.resolve(msg.result || {});
else waiter.reject(new Error((msg.error && msg.error.message) || (msg.error && msg.error.code) || "宿主返回失败")); return; }
if (msg.kind === "notification") { if (msg.event === "system.question_updated" || msg.event === "question.updated"
|| msg.event === "system.pending_updated") { scheduleRefresh(); }
return; }
if (msg.kind !== "request") return; try { if (msg.method === "plugin.activate") { activeSlot = (msg.payload && msg.payload.slot) || "stage.center"; if (activeSlot !== "stage.center") { buildDictNav(); reply(event.source, msg.id, { ready: true, plugin_id: PLUGIN_ID, slot: activeSlot }); return; }
activated = true; if (!root.hidden && document.getElementById("dbCards")) { loadAll(false); } else { buildSkeleton(); loadAll(true); }
reply(event.source, msg.id, { ready: true, plugin_id: PLUGIN_ID, slot: activeSlot }); return; }
if (msg.method === "plugin.deactivate") { if (activeSlot === "stage.center") { activated = false; window.clearTimeout(refreshTimer); } else { root.hidden = true; }
reply(event.source, msg.id, { ready: false }); return; }
if (msg.method === "question.render") { var question = (msg.payload && msg.payload.question) || {}; if (typeof question.stem !== "string") { fail(event.source, msg.id, "INVALID_PAYLOAD", "题目缺少 stem。"); return; }
var html = '<article class="db-rendered">' + escapeHtml(question.stem) + "</article>"; reply(event.source, msg.id, { html: html, height: 96 }); return; }
if (msg.method === "command.execute") { var commandPayload = msg.payload || {}; var commandContext = commandPayload.context; if (typeof commandContext !== "object" || commandContext === null || Array.isArray(commandContext)) { commandContext = {}; }
var commandId = cut(commandPayload.command_id, 120); if (commandId === "org.jiuzhang.action.data.bank_stats") { call("bank.stats", {}).then(function (result) { reply(event.source, msg.id, result); }, function (error) { fail(event.source, msg.id, "INTERNAL_ERROR", error.message); });
} else if (commandId === "org.jiuzhang.action.data.bank_search") { var searchFilters = { q: cut(commandContext.query, 100), grade: pick(commandContext.grade, COMMAND_GRADES), difficulty: pick(commandContext.difficulty, COMMAND_DIFFICULTIES), type: pick(commandContext.type, COMMAND_TYPES), page: 1,
page_size: clampLimit(commandContext.limit)
}; var wantedModule = cut(commandContext.module, 64); if (wantedModule) searchFilters.module = wantedModule; call("bank.list", searchFilters).then(function (result) { var items = ((result && result.items) || []).map(function (item) { return { id: item.id, type: item.type,
difficulty: item.difficulty, difficulty_label: window.DbMeta.difficultyText(item), module_name: window.DbMeta.moduleText(item), module_code: window.DbMeta.derivedValue(item, "module_code") || "", volume_code: window.DbMeta.volumeText(item), usage_count: window.DbMeta.usageCountOf(item),
stem: cut(item.stem, 120)
}; }); var total = result && typeof result.total === "number" ? result.total : items.length; reply(event.source, msg.id, { total: total, items: items }); }, function (error) { fail(event.source, msg.id, "INTERNAL_ERROR", error.message); }); } else {
fail(event.source, msg.id, "UNSUPPORTED_COMMAND", "不认识的题库命令：" + commandId); }
return; }
if (msg.method === "theme.changed" || msg.method === "locale.changed"
|| msg.method === "question.updated") { reply(event.source, msg.id, { accepted: true }); return; }
fail(event.source, msg.id, "UNSUPPORTED_METHOD", "未实现的方法：" + String(msg.method)); } catch (error) { fail(event.source, msg.id, "INTERNAL_ERROR", "插件内部错误，请重试。"); }
}); })();
