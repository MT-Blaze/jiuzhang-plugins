/**
 * core_rules.js —— 跨模块共用的少量纯口径（目前只有「中性兜底难度」）。
 *
 * 字典已加载到 L1–L5 时，缺值/坏值一律兜底中性档 L3，不再偏向 L2；
 * 精简测试只给了单档字典（如 ["L2"]）时退回该字典第一档，保持旧断言不变。
 */
(function (global) {
  "use strict";

  var NEUTRAL_DIFFICULTY = "L3";

  function fallbackDifficulty(values) {
    var list = Array.isArray(values) ? values : [];
    if (list.indexOf(NEUTRAL_DIFFICULTY) >= 0) return NEUTRAL_DIFFICULTY;
    return list[0] || "";
  }

  global.JzoEditorRules = {
    NEUTRAL_DIFFICULTY: NEUTRAL_DIFFICULTY,
    fallbackDifficulty: fallbackDifficulty
  };
})(window);
