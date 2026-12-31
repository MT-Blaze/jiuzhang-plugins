(function () { "use strict"; function el(tag, className, text) { var node = document.createElement(tag); if (className) node.className = className; if (text != null) node.textContent = text; return node; }
function ghostRow(spec) { var options = spec || {}; var text = options.text || "添加子节点"; var li = el("li", "dc-ghost-item"); if (typeof options.lines === "function") li.appendChild(options.lines()); if (typeof options.guide === "function") li.appendChild(options.guide());
var button = el("button", "dc-ghost-add", "\uFF0B " + text); button.type = "button"; var label = options.label || text; button.setAttribute("aria-label", label); button.title = label; button.addEventListener("click", function (event) { event.preventDefault(); event.stopPropagation();
options.onClick(button); }); li.appendChild(button); return li; }
function emptyAdd(spec) { var options = spec || {}; var button = el("button", "node-empty-add", "\uFF0B 添加"); button.type = "button"; button.setAttribute("aria-label", options.label || "添加"); button.title = options.label || "添加"; button.addEventListener("click", function (event) {
event.preventDefault(); event.stopPropagation(); options.onClick(button); }); return button; }
function nextOrder(rows, getter) { return (rows || []).reduce(function (max, row) { var raw = getter ? getter(row) : row && row.sort_order; var value = Number(raw); if (!isFinite(value) || value < 0) value = 0; return Math.max(max, value + 1); }, 1); }
function timestampCode() { return "custom_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6); }
function fail(title, error, anchor) { window.DcDialog.alert({ title: title, message: error && error.message ? error.message : String(error), anchor: anchor
}); }
function inlineAdd(spec) { if (!spec || !spec.host) throw new Error("缺少行内新增的挂载容器"); var host = spec.host; var existing = host.querySelector(".dc-inline-row input"); if (existing) { existing.focus(); existing.select(); return existing.parentNode; }
var li = el("li", spec.liClass || "dc-inline-item"); var row = el("div", spec.rowClass || "dc-inline-row"); if (typeof spec.lines === "function") row.appendChild(spec.lines()); if (typeof spec.guide === "function") row.appendChild(spec.guide());
var input = el("input", spec.inputClass || "dc-inline-input"); input.type = "text"; input.value = spec.defaultValue || ""; input.placeholder = spec.placeholder || "输入名称"; input.setAttribute("aria-label", spec.label || "新增名称"); row.appendChild(input); li.appendChild(row);
if (spec.before && spec.before.parentNode === host) host.insertBefore(li, spec.before); else host.appendChild(li); input.focus(); input.select(); var done = false; function finish(save) { if (done) return; var name = input.value.trim(); if (!save || !name) { done = true; li.remove();
if (spec.anchor && typeof spec.anchor.focus === "function") spec.anchor.focus(); if (typeof spec.onCancel === "function") spec.onCancel(); return; }
var payload; try { payload = spec.payload(name); } catch (error) { fail(spec.failTitle || "还不能新增", error, input); return; }
done = true; input.disabled = true; input.setAttribute("aria-busy", "true"); window.DcClient.writeJson(spec.url, payload, "POST").then(function (created) { li.remove(); if (typeof spec.onSaved === "function") spec.onSaved(created); }).catch(function (error) { done = false; input.disabled = false;
input.setAttribute("aria-busy", "false"); input.focus(); input.select(); fail(spec.failTitle || "新增失败", error, input); }); }
input.addEventListener("click", function (event) { event.stopPropagation(); }); input.addEventListener("dblclick", function (event) { event.stopPropagation(); }); input.addEventListener("blur", function () { finish(true); }); input.addEventListener("keydown", function (event) {
event.stopPropagation(); if (event.key === "Enter") { event.preventDefault(); input.blur(); } else if (event.key === "Escape") { event.preventDefault(); finish(false); }
}); return li; }
function sortChip(spec) { var button = el("button", spec.className || "dc-sort", "#" + spec.value); button.type = "button"; var label = spec.label || "排序号"; button.title = label + "：" + spec.value + "，点击修改"; button.setAttribute("aria-label", label + "，当前 " + spec.value + "，点击修改");
button.addEventListener("click", function (event) { event.preventDefault(); event.stopPropagation(); if (button.querySelector("input")) return; var input = document.createElement("input"); input.type = "number"; input.min = "0"; input.step = "1"; input.value = String(spec.value);
input.className = "dc-sort-input"; input.setAttribute("aria-label", label); button.textContent = ""; button.appendChild(input); input.focus(); input.select(); var busy = false; function restore() { button.textContent = "#" + spec.value; button.removeAttribute("aria-busy"); }
function finish(save) { if (busy) return; var raw = input.value.trim(); if (!save || raw === "") { restore(); return; }
var value = Number(raw); if (!isFinite(value) || Math.floor(value) !== value || value < 0) { fail("排序号无效", new Error("排序号必须是 0 或正整数"), input); input.focus(); input.select(); return; }
if (value === Number(spec.value)) { restore(); return; }
busy = true; input.disabled = true; button.setAttribute("aria-busy", "true"); Promise.resolve(spec.apply(value)).then(function () { spec.value = value; restore(); }).catch(function (error) { busy = false; input.disabled = false; restore(); fail(spec.failTitle || "排序保存失败", error, button); }); }
input.addEventListener("click", function (click) { click.stopPropagation(); }); input.addEventListener("blur", function () { finish(true); }); input.addEventListener("keydown", function (keyEvent) { keyEvent.stopPropagation(); if (keyEvent.key === "Enter") { keyEvent.preventDefault(); input.blur();
} else if (keyEvent.key === "Escape") { keyEvent.preventDefault(); finish(false); button.focus(); }
}); }); return button; }
window.DcTreeAdd = { ghostRow: ghostRow, emptyAdd: emptyAdd, nextOrder: nextOrder, timestampCode: timestampCode, fail: fail, inlineAdd: inlineAdd, sortChip: sortChip
}; })();
