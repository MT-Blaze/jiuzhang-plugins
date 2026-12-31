(function () { "use strict"; function fetchJson(url, options) { return window.JzoHttp.requestJson(url, options || {}); }
function writeJson(url, payload, method) { var verb = method || "POST"; var action = verb === "POST" ? "新增" : (verb === "DELETE" ? "删除" : "修改"); var table = String(url || "").split("?")[0].split("/").pop(); return fetchJson("/api/settings").then(function (data) {
var token = data && data.local_token; if (!token) throw new Error("本机未生成就绪令牌：GET /api/settings 没有返回 local_token"); return fetchJson(url, { method: verb, headers: { "Content-Type": "application/json", "X-JZO-Token": String(token) }, body: payload == null ? null : JSON.stringify(payload),
payload: payload
}); }).then(function (result) { if (window.DcOpsLog) window.DcOpsLog.ok("字典" + action + "成功：" + table, "dict." + verb.toLowerCase()); return result; }, function (error) { if (window.DcOpsLog) { window.DcOpsLog.fail("字典" + action + "失败：" + ((error && error.message) || "未知原因"), "dict.error"); }
throw error; }); }
window.DcClient = { fetchJson: fetchJson, writeJson: writeJson }; })();
