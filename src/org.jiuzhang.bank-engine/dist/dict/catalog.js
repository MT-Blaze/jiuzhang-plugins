(function () { "use strict"; var CATEGORIES = []; var ready = window.JzoHttp.requestJson("/api/bank/engine/dict/catalog")
.then(function (body) { var list = body && Array.isArray(body.categories) ? body.categories : []; CATEGORIES.length = 0; list.forEach(function (category) { CATEGORIES.push(category); }); return CATEGORIES; }); function byKey(key) { for (var i = 0; i < CATEGORIES.length; i += 1) {
if (CATEGORIES[i].key === key) return CATEGORIES[i]; }
return null; }
function itemOf(category, table) { if (!category || !table) return null; for (var i = 0; i < category.items.length; i += 1) { if (category.items[i].table === table) return category.items[i]; }
return null; }
function subsOf(category) { if (!category) return []; if (category.subs && category.subs.length) return category.subs; return category.items.map(function (item) { return { key: item.table, label: item.name, table: item.table }; }); }
function subOf(category, table) { if (!category || !table) return null; var subs = subsOf(category); var i; for (i = 0; i < subs.length; i += 1) { if (subs[i].table === table) return subs[i]; }
var item = itemOf(category, table); if (!item || !item.sub) return null; for (i = 0; i < subs.length; i += 1) { if (subs[i].key === item.sub) return subs[i]; }
return null; }
window.DcCatalog = { CATEGORIES: CATEGORIES, ready: ready, byKey: byKey, itemOf: itemOf, subsOf: subsOf, subOf: subOf
}; })();
