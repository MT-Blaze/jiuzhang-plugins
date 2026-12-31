(function (global) { "use strict"; var DIFFICULTY_CODES = ["L1", "L2", "L3", "L4", "L5"]; var DIFFICULTY_LABELS = { L1: "概念理解", L2: "规范熟练", L3: "性质应用", L4: "综合迁移", L5: "融合创新"
}; var ENGINE_META_NS = "org.jiuzhang.bank-engine"; var EDITOR_META_NS = "org.jiuzhang.editor"; var dictState = "idle"; function labelFromDict(code) { var key = String(code || ""); return DIFFICULTY_LABELS[key] || key; }
function difficultyText(item) { if (!item) return ""; if (typeof item.difficulty_label === "string" && item.difficulty_label) { return item.difficulty_label; }
return labelFromDict(item.difficulty); }
function extensionOf(item, namespace) { if (!item || typeof item !== "object") return null; var extensions = item.extensions; if (!extensions || typeof extensions !== "object") return null; var meta = extensions[namespace]; return meta && typeof meta === "object" ? meta : null; }
function derivedValue(item, key) { var sources = [
item, extensionOf(item, ENGINE_META_NS), extensionOf(item, EDITOR_META_NS)
]; for (var i = 0; i < sources.length; i += 1) { var source = sources[i]; if (!source || typeof source !== "object") continue; var value = source[key]; if (value !== undefined && value !== null && value !== "") return value; }
return undefined; }
function moduleText(item) { var name = derivedValue(item, "module_name"); if (typeof name === "string" && name) return name; name = derivedValue(item, "module"); if (typeof name === "string" && name) return name; var code = derivedValue(item, "module_code");
return typeof code === "string" ? code : ""; }
function volumeText(item) { var code = derivedValue(item, "volume_code"); return typeof code === "string" ? code : ""; }
function usageCountOf(item) { var raw = derivedValue(item, "usage_count"); if (raw === undefined || raw === null || raw === "") return null; var count = Number(raw); if (!isFinite(count) || count < 0) return null; return Math.floor(count); }
function usageText(item) { var count = usageCountOf(item); return count === null ? "引用 —" : "引用 " + count + " 次"; }
function ensureDictionary(call, ready) { if (dictState !== "idle") return; dictState = "loading"; call("bank.engine_meta").then(function (meta) { var rows = meta && Array.isArray(meta.difficulties) ? meta.difficulties : []; var next = {}; rows.forEach(function (row) {
var code = String((row && row.code) || "").trim(); var name = String((row && row.name) || "").trim(); if (code && name) next[code] = name; }); if (Object.keys(next).length) { DIFFICULTY_CODES.forEach(function (code) { if (!next[code]) next[code] = DIFFICULTY_LABELS[code]; });
DIFFICULTY_LABELS = next; }
dictState = "ready"; if (typeof ready === "function") ready(); }).catch(function () { dictState = "idle"; }); }
global.DbMeta = { DIFFICULTY_CODES: DIFFICULTY_CODES, difficultyText: difficultyText, moduleText: moduleText, volumeText: volumeText, usageCountOf: usageCountOf, usageText: usageText, derivedValue: derivedValue, ensureDictionary: ensureDictionary
}; })(window);
