(function () { "use strict"; function chip(value, label, apply) { return window.DcTreeAdd.sortChip({ value: value, label: label, className: "dc-sort dkl-sort", apply: apply
}); }
function save(url, row, value, refresh) { return window.DcClient.writeJson(url + "/" + row.id, { sort_order: value }, "PUT")
.then(function (saved) { row.sort_order = saved.sort_order; return refresh(); }); }
function reorderPoints(chapterId, pointId, siblings, value, refresh) { var ids = (siblings || []).map(function (item) { return item.id; })
.filter(function (id) { return id !== pointId; }); var index = Math.max(0, Math.min(ids.length, value)); ids.splice(index, 0, pointId); return window.DcClient.writeJson( "/api/bank/engine/linkage/chapters/" + chapterId + "/points/order", { point_ids: ids }, "PUT"
).then(refresh); }
function reorderModulePoints(moduleId, pointId, siblings, value, refresh) { var ids = (siblings || []).map(function (item) { return item.id; })
.filter(function (id) { return id !== pointId; }); var index = Math.max(0, Math.min(ids.length, value)); ids.splice(index, 0, pointId); return window.DcClient.writeJson( "/api/bank/engine/linkage/modules/" + moduleId + "/points/order", { point_ids: ids }, "PUT"
).then(refresh); }
window.DcLinkageSort = { chip: chip, save: save, reorderPoints: reorderPoints, reorderModulePoints: reorderModulePoints
}; })();
