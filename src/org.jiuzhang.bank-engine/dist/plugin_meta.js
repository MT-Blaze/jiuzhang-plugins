/**
 * 题库看板 · 派生字段与字典标签（纯数据模块，无 DOM）。
 *
 * v18 读契约：模块 / 卷别 / 引用次数不进文档根部（根只收契约白名单），
 * 由引擎挂在 extensions["org.jiuzhang.bank-engine"] 回显；module_code / volume_code
 * 另有 extensions["org.jiuzhang.editor"] 镜像。读取顺序一律：
 * 文档根部（旧数据兼容）→ 引擎回显 → 录题插件镜像。
 *
 * 难度五级标签的唯一事实源是 dict_difficulties；内置五级文案只是字典没读到时的兜底。
 * 字段不存在时返回 undefined / null，由调用方决定显示「—」，绝不冒充 0。
 *
 * 整块下架：删本文件、index.html 的引用与 plugin.js 里 window.DbMeta 的调用即可。
 */
(function (global) {
  "use strict";

  // 难度五级（v18）：名称与种子 dict_difficulties 保持一致，绝不再出现 L1–L4 旧文案。
  var DIFFICULTY_CODES = ["L1", "L2", "L3", "L4", "L5"];
  var DIFFICULTY_LABELS = {
    L1: "概念理解", L2: "规范熟练", L3: "性质应用", L4: "综合迁移", L5: "融合创新"
  };

  var ENGINE_META_NS = "org.jiuzhang.bank-engine";
  var EDITOR_META_NS = "org.jiuzhang.editor";

  var dictState = "idle"; // idle / loading / ready：难度字典只拉一次

  function labelFromDict(code) {
    var key = String(code || "");
    return DIFFICULTY_LABELS[key] || key;
  }

  /** 难度文案：优先用后端附带的字典名，其次按 code 查字典缓存，最后原样回显。 */
  function difficultyText(item) {
    if (!item) return "";
    if (typeof item.difficulty_label === "string" && item.difficulty_label) {
      return item.difficulty_label;
    }
    return labelFromDict(item.difficulty);
  }

  function extensionOf(item, namespace) {
    if (!item || typeof item !== "object") return null;
    var extensions = item.extensions;
    if (!extensions || typeof extensions !== "object") return null;
    var meta = extensions[namespace];
    return meta && typeof meta === "object" ? meta : null;
  }

  /**
   * 取一个派生字段：根部 → extensions["org.jiuzhang.bank-engine"] → extensions["org.jiuzhang.editor"]。
   * 全都没有时返回 undefined（调用方据此区分「没有这个字段」与「值就是 0 / 空」）。
   */
  function derivedValue(item, key) {
    var sources = [
      item, extensionOf(item, ENGINE_META_NS), extensionOf(item, EDITOR_META_NS)
    ];
    for (var i = 0; i < sources.length; i += 1) {
      var source = sources[i];
      if (!source || typeof source !== "object") continue;
      var value = source[key];
      if (value !== undefined && value !== null && value !== "") return value;
    }
    return undefined;
  }

  /** 模块名：优先人话名称，其次 node 编码；完全没有就不出标签。 */
  function moduleText(item) {
    var name = derivedValue(item, "module_name");
    if (typeof name === "string" && name) return name;
    name = derivedValue(item, "module");
    if (typeof name === "string" && name) return name;
    var code = derivedValue(item, "module_code");
    return typeof code === "string" ? code : "";
  }

  /** 卷别编码（v18），旧文档没有就空着。 */
  function volumeText(item) {
    var code = derivedValue(item, "volume_code");
    return typeof code === "string" ? code : "";
  }

  /**
   * 引用次数：根部 → 引擎回显。字段不存在时返回 null（不是 0）；
   * 只有后端明确给了数字 0 才显示 0 次。
   */
  function usageCountOf(item) {
    var raw = derivedValue(item, "usage_count");
    if (raw === undefined || raw === null || raw === "") return null;
    var count = Number(raw);
    if (!isFinite(count) || count < 0) return null;
    return Math.floor(count);
  }

  /** 引用次数文案：读不到显示「—」，不冒充 0。 */
  function usageText(item) {
    var count = usageCountOf(item);
    return count === null ? "引用 —" : "引用 " + count + " 次";
  }

  /**
   * 难度字典只拉一次：成功覆盖难度标签与模块清单，失败保持内置文案照常可用。
   * call 由组合根（plugin.js）注入；ready 由组合根给（刷新已渲染的列表与下拉）。
   */
  function ensureDictionary(call, ready) {
    if (dictState !== "idle") return;
    dictState = "loading";
    call("bank.engine_meta").then(function (meta) {
      var rows = meta && Array.isArray(meta.difficulties) ? meta.difficulties : [];
      var next = {};
      rows.forEach(function (row) {
        var code = String((row && row.code) || "").trim();
        var name = String((row && row.name) || "").trim();
        if (code && name) next[code] = name;
      });
      if (Object.keys(next).length) {
        DIFFICULTY_CODES.forEach(function (code) {
          if (!next[code]) next[code] = DIFFICULTY_LABELS[code];
        });
        DIFFICULTY_LABELS = next;
      }
      dictState = "ready";
      if (typeof ready === "function") ready();
    }).catch(function () {
      // 字典读不到不是错误：内置五级文案兜底，看板照常可用。
      dictState = "idle";
    });
  }

  global.DbMeta = {
    DIFFICULTY_CODES: DIFFICULTY_CODES,
    difficultyText: difficultyText,
    moduleText: moduleText,
    volumeText: volumeText,
    usageCountOf: usageCountOf,
    usageText: usageText,
    derivedValue: derivedValue,
    ensureDictionary: ensureDictionary
  };
})(window);
