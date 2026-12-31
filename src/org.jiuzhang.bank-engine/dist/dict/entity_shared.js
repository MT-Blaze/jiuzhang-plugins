(function () { "use strict"; var PAGE = 200; function el(tag, className, text) { var node = document.createElement(tag); if (className) node.className = className; if (text != null) node.textContent = text; return node; }
function fetchAll(url, params) { var acc = []; function step(offset) { var query = new URLSearchParams(); Object.keys(params || {}).forEach(function (key) { var value = params[key]; if (value != null && value !== "") query.set(key, String(value)); }); query.set("limit", String(PAGE));
query.set("offset", String(offset)); var glue = url.indexOf("?") === -1 ? "?" : "&"; return window.DcClient.fetchJson(url + glue + query.toString()).then(function (data) { var items = data.items || []; acc = acc.concat(items); var total = data.total || 0;
if (items.length && acc.length < total) return step(offset + PAGE); return { items: acc, total: total }; }); }
return step(0); }
function listAll(table, params) { return fetchAll("/api/bank/engine/dict/" + table, params); }
function nextOrder(rows, getter) { return (rows || []).reduce(function (max, row) { var value = Number(getter ? getter(row) : row.sort_order); if (!isFinite(value)) value = 0; return Math.max(max, value + 1); }, 1); }
function orderValue(value, fallback) { if (value == null || String(value).trim() === "") return fallback; var number = Number(value); if (!isFinite(number) || Math.floor(number) !== number || number < 0) { throw new Error("排序号必须是 0 或正整数"); }
return number; }
function fail(title, error, anchor) { window.DcDialog.alert({ title: title, message: error && error.message ? error.message : String(error), anchor: anchor
}); }
function remove(spec) { var controller = { url: spec.url, reload: function () { return spec.reload(); }, setStatus: spec.setStatus || function () {}
}; window.DcRowOps.deleteRow(controller, spec.row, spec.anchor); }
function inlineEdit(spec) { var host = spec.host; if (!host || host.querySelector("input")) return; var original = spec.value == null ? "" : String(spec.value); var input = document.createElement("input"); input.type = "text"; input.className = "det-inline-input"; input.value = original;
input.setAttribute("aria-label", spec.label || "修改名称"); host.textContent = ""; host.appendChild(input); input.focus(); input.select(); var done = false; function finish(save) { if (done) return; done = true; var value = input.value.trim(); if (!save || !value || value === original) {
host.textContent = original; if (spec.restoreFocus) spec.restoreFocus.focus(); return; }
var payload = {}; payload[spec.field] = value; window.DcClient.writeJson(spec.url, payload, "PUT").then(function () { host.textContent = value; spec.onDone(value); }).catch(function (error) { host.textContent = original; fail("保存失败", error, spec.restoreFocus || host); }); }
input.addEventListener("click", function (event) { event.stopPropagation(); }); input.addEventListener("dblclick", function (event) { event.stopPropagation(); }); input.addEventListener("blur", function () { finish(true); }); input.addEventListener("keydown", function (event) {
event.stopPropagation(); if (event.key === "Enter") { event.preventDefault(); input.blur(); }
else if (event.key === "Escape") { event.preventDefault(); finish(false); }
}); }
function bindNodeClick(button, spec) { var timer = null; var fired = false; function clear() { if (timer) { window.clearTimeout(timer); timer = null; }
}
function toggle() { if (typeof spec.toggle === "function") spec.toggle(); }
button.addEventListener("click", function (event) { if (event.detail > 1) { clear(); return; }
if (!timer) fired = false; clear(); timer = window.setTimeout(function () { timer = null; fired = true; toggle(); }, 200); }); if (typeof spec.edit === "function") { button.addEventListener("dblclick", function (event) { event.preventDefault(); clear(); if (fired) { fired = false; toggle(); }
spec.edit(); }); }
}
function add(spec) { window.DcDialog.open({ title: spec.title, message: spec.message || "", confirmText: "新增", anchor: spec.anchor, fields: spec.fields, onConfirm: function (values) { var payload; try { payload = spec.build(values); } catch (error) { fail(spec.title, error, spec.anchor); return; }
window.DcClient.writeJson(spec.url, payload, "POST").then(function () { spec.onDone(); }).catch(function (error) { fail("新增失败", error, spec.anchor); }); }
}); }
function addInline(li, spec) { var host = spec.host || (li && typeof li._detAddBox === "function" ? li._detAddBox() : null); if (!host) { fail(spec.failTitle || "还不能新增", new Error("这一行当前无法展开子级，请刷新后重试。"), spec.anchor); return null; }
return window.DcTreeAdd.inlineAdd({ host: host, anchor: spec.anchor, liClass: "det-item", placeholder: spec.placeholder, defaultValue: spec.defaultValue, label: spec.label, url: spec.url, payload: spec.payload, onSaved: spec.onSaved, failTitle: spec.failTitle
}); }
function childList(depth, open) { var ul = el("ul", "det-children"); ul.style.setProperty("--det-depth", String(depth)); ul.hidden = !open; return ul; }
function makeRow(opts) { var expandedSet = opts.expandedSet || new Set(); var li = el("li", "det-item"); li._detKey = opts.key || ""; var row = el("div", "det-row"); row.dataset.level = String(opts.level); row.style.setProperty("--det-depth", String(opts.depth || 0));
if (opts.expanded) row.classList.add("is-open"); var isSchool = opts.short != null; if (isSchool) row.classList.add("det-row-school"); function toggle() { var box = li._detBox; if (!box) return; var open = !box.hidden; if (li._detKey) { if (open) expandedSet.delete(li._detKey);
else expandedSet.add(li._detKey); }
if (!open && li._detLazy) { var build = li._detLazy; li._detLazy = null; build(); }
box.hidden = open; if (li._detLabel) li._detLabel.setAttribute("aria-expanded", open ? "false" : "true"); row.classList.toggle("is-open", !open); if (!open) { box.classList.remove("det-reveal"); void box.offsetWidth; box.classList.add("det-reveal"); }
}
li._detAddBox = function () { if (!li._detBox) { var fresh = el("ul", "det-children"); fresh.style.setProperty("--det-depth", String((opts.depth || 0) + 1)); li._detBox = fresh; li.appendChild(fresh); } else if (li._detBox.hidden) { toggle(); }
if (li._detKey) expandedSet.add(li._detKey); li._detBox.hidden = false; if (li._detLabel) li._detLabel.setAttribute("aria-expanded", "true"); row.classList.add("is-open"); return li._detBox; }; var nameSpan = el("span", "det-name", opts.name); var label = el("button", "det-label");
label.type = "button"; label.appendChild(nameSpan); if (opts.hasChildren) { label.setAttribute("aria-expanded", opts.expanded ? "true" : "false"); li._detLabel = label; }
var shortBtn = null; var shortSpan = null; if (isSchool) { shortSpan = el("span", "det-short", opts.short); shortBtn = el("button", "det-label det-short-cell"); shortBtn.type = "button"; shortBtn.appendChild(shortSpan); } else { if (opts.sub) label.appendChild(el("span", "det-sub", opts.sub));
if (opts.tag) label.appendChild(el("span", "det-tag", opts.tag)); }
var crumb = el("span", "det-crumb", opts.crumb || ""); if (!isSchool) label.appendChild(crumb); function activate() { if (opts.hasChildren) toggle(); else if (typeof opts.onSelect === "function") opts.onSelect(li); }
function wireEdit(btn, span, editSpec) { if (!editSpec) return null; btn.title = "双击修改" + (editSpec.label || "名称"); return function start() { inlineEdit({ host: span, value: editSpec.value, label: editSpec.label, url: editSpec.url, field: editSpec.field, onDone: editSpec.onDone, restoreFocus: btn
}); }; }
bindNodeClick(label, { toggle: activate, edit: wireEdit(label, nameSpan, opts.edit)
}); if (shortBtn) { bindNodeClick(shortBtn, { toggle: activate, edit: wireEdit(shortBtn, shortSpan, opts.editShort)
}); }
row.appendChild(label); if (shortBtn) row.appendChild(shortBtn); if (isSchool) row.appendChild(crumb); if (opts.badge) row.appendChild(el("span", "det-badge", opts.badge)); if (opts.sort) { row.appendChild(window.DcTreeAdd.sortChip({ value: opts.sort.value, label: opts.sort.label,
className: "dc-sort det-sort", apply: opts.sort.apply
})); }
var ops = el("span", "det-ops"); if (opts.add) { var addBtn = el("button", "det-op det-op-add", "+"); addBtn.type = "button"; addBtn.setAttribute("aria-label", opts.addLabel || "新增"); addBtn.addEventListener("click", function () { opts.add(addBtn); }); ops.appendChild(addBtn); }
if (opts.remove) { var delBtn = el("button", "det-op det-op-danger", "删"); delBtn.type = "button"; delBtn.setAttribute("aria-label", "删除「" + opts.name + "」"); delBtn.addEventListener("click", function () { opts.remove(delBtn); }); ops.appendChild(delBtn); }
row.appendChild(ops); li.appendChild(row); if (opts.children) { li._detBox = opts.children; li.appendChild(opts.children); }
if (opts.lazy) { if (opts.expanded) opts.lazy(); else li._detLazy = opts.lazy; }
return li; }
function bindTree(expandedSet, onSelect) { return function (opts) { var merged = {}; Object.keys(opts).forEach(function (key) { merged[key] = opts[key]; }); merged.expandedSet = expandedSet; merged.onSelect = onSelect; return makeRow(merged); }; }
window.DcEntityShared = { el: el, fetchAll: fetchAll, listAll: listAll, nextOrder: nextOrder, orderValue: orderValue, fail: fail, remove: remove, inlineEdit: inlineEdit, add: add, addInline: addInline, bindNodeClick: bindNodeClick, childList: childList, makeRow: makeRow, bindTree: bindTree
}; })();
