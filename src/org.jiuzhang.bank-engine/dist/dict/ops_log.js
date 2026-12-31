(function () { "use strict"; var FLAG = "dict.ops"; function embedded() { return window.parent && window.parent !== window; }
function post(level, text, topic) { if (!embedded()) return false; var body = String(text == null ? "" : text).slice(0, 400); if (!body) return false; try { window.parent.postMessage({ jzo: FLAG, level: String(level || "info"), text: body, topic: String(topic || "dict.api")
}, window.location.origin); return true; } catch (error) { return false; }
}
window.DcOpsLog = { ok: function (text, topic) { return post("ok", text, topic); }, fail: function (text, topic) { return post("error", text, topic); }, note: function (text, topic) { return post("info", text, topic); }
}; })();
