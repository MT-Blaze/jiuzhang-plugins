(function () { "use strict"; var STAGES = ["高中", "初中", "小学"]; function order(a, b) { var ao = Number(a.sort_order) || 0; var bo = Number(b.sort_order) || 0; return ao - bo || Number(a.id) - Number(b.id); }
function stageKey(name) { return "st:" + name; }
function subjectKey(name, subjectId) { return "s:" + name + ":" + subjectId; }
function group(versions, subjects) { var meta = {}; (subjects || []).forEach(function (item) { meta[item.id] = item; }); var buckets = STAGES.map(function (name) { return { name: name, subjects: [], bySubject: {} }; }); var byName = {};
buckets.forEach(function (bucket) { byName[bucket.name] = bucket; }); (versions || []).forEach(function (version) { (version.stages || []).forEach(function (stage) { var bucket = byName[stage]; if (!bucket) return; var item = bucket.bySubject[version.subject_id]; if (!item) {
var known = meta[version.subject_id]; item = { id: version.subject_id, name: known ? known.name : "学科 " + version.subject_id, sort_order: known ? known.sort_order : 0, versions: []
}; bucket.bySubject[version.subject_id] = item; bucket.subjects.push(item); }
item.versions.push(version); }); }); buckets.forEach(function (bucket) { bucket.subjects.sort(order); bucket.subjects.forEach(function (item) { item.versions.sort(order); }); }); return buckets; }
function subjectRow(bucket, item, versions, ctx) { var key = subjectKey(bucket.name, item.id); var expanded = ctx.expanded.has(key); var box = ctx.childList(2, expanded); var full = item.versions.length; var li = ctx.makeRow({ level: 2, depth: 1, name: item.name + " · " + full + "个版本",
badge: ctx.hitMode ? versions.length + " 条命中" : "", key: key, hasChildren: versions.length > 0, expanded: expanded, children: box, lazy: versions.length ? function () { versions.forEach(function (version) { box.appendChild(ctx.renderVersion(version)); }); } : null
}); li.classList.add("det-stage-subject"); li.dataset.subjectId = String(item.id); li.dataset.stage = bucket.name; return li; }
function stageRow(bucket, rows, ctx) { var key = stageKey(bucket.name); var expanded = ctx.expanded.has(key); var box = ctx.childList(1, expanded); var total = 0; rows.forEach(function (entry) { total += entry.versions.length; box.appendChild(subjectRow(bucket, entry.item, entry.versions, ctx)); });
var li = ctx.makeRow({ level: 1, depth: 0, name: bucket.name, badge: rows.length + " 个科目 · " + total + " 个版本", key: key, hasChildren: rows.length > 0, expanded: expanded, children: box
}); li.classList.add("det-stage-root"); return li; }
function render(list, ctx) { var emitted = 0; (ctx.groups || []).forEach(function (bucket) { var rows = []; bucket.subjects.forEach(function (item) { var versions = ctx.versionsOf ? ctx.versionsOf(item) : item.versions; if (ctx.hitMode && !versions.length) return;
rows.push({ item: item, versions: versions }); }); if (ctx.hitMode && !rows.length) return; list.appendChild(stageRow(bucket, rows, ctx)); emitted += 1; }); return emitted; }
function singleNode(ctx, key, name, sub, badge, build) { var expanded = ctx.expanded.has(key); var box = ctx.childList(1, expanded); return ctx.makeRow({ level: 1, depth: 0, name: name, sub: sub, badge: badge, key: key, hasChildren: true, expanded: expanded, children: box,
lazy: function () { build(box); }
}); }
function renderFallback(list, ctx) { var pending = ctx.pending || []; if (ctx.hitMode) pending = pending.filter(ctx.versionVisible); if (pending.length) { list.appendChild(singleNode(ctx, "st:pending", "未定学段", "版本尚未挂册次，暂时归不入学段", pending.length + " 个版本", function (box) {
pending.forEach(function (version) { box.appendChild(ctx.renderVersion(version)); }); })); }
var books = ctx.orphans || []; if (ctx.hitMode) books = books.filter(ctx.bookVisible); if (books.length) { list.appendChild(singleNode(ctx, "v:orphan", "未挂版本", "version_id 为空", books.length + " 册", function (box) { books.forEach(function (book) {
box.appendChild(ctx.renderBook(book, 3, ctx.bookShowAll(book))); }); })); }
}
window.DcTextbookStageTree = { STAGES: STAGES, group: group, render: render, renderFallback: renderFallback, stageKey: stageKey, subjectKey: subjectKey
}; })();
