/**
 * ui_engine_meta.js —— 题型 / 难度文案的唯一真源（dict_question_types / dict_difficulties）。
 *
 * engine_meta 晚于首屏到达：这里按库里的 code / name 就地重建 coreState 的
 * 难度表——meta strip、辅助栏下拉、录题偏好下拉拿的都是同一份对象引用。
 * 难度没有本地兜底：字典没回来时保持空表，界面只显示占位符或原样 code。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var dom = deps.dom;
    var fillSelect = deps.fillSelect;
    var hostCall = deps.hostCall;
    var renderAll = deps.renderAll;
    var refreshPreferences = deps.refreshPreferences;
    var promise = null;

    function apply(meta) {
      if (!meta || typeof meta !== "object") return;
      coreState.panel.engineMeta = meta;
      var typeRows = meta.question_types;
      if (typeRows && typeRows.length) {
        typeRows.forEach(function (row) {
          if (row && row.code) coreState.TYPE_LABELS[row.code] = String(row.name || row.code);
        });
      }
      var rows = meta.difficulties;
      if (rows && rows.length) {
        var values = [];
        var labels = {};
        rows.forEach(function (row) {
          // 库里 name 不带 code；下拉与只读条统一拼成「code name」口径。
          if (!row || !row.code) return;
          var code = String(row.code);
          var name = String(row.name || code);
          values.push(code);
          labels[code] = name.indexOf(code + " ") === 0 ? name : code + " " + name;
        });
        if (values.length) {
          coreState.DIFFICULTY_VALUES.length = 0;
          values.forEach(function (code) { coreState.DIFFICULTY_VALUES.push(code); });
          Object.keys(coreState.DIFFICULTY_LABELS).forEach(function (code) {
            delete coreState.DIFFICULTY_LABELS[code];
          });
          Object.keys(labels).forEach(function (code) {
            coreState.DIFFICULTY_LABELS[code] = labels[code];
          });
        }
      }
      if (dom.panelTypeEl) fillSelect(dom.panelTypeEl, coreState.TYPE_VALUES, coreState.TYPE_LABELS);
      if (dom.panelDifficultyEl) {
        // 字典晚到前下拉只有占位项；重建后把当前题已选的 code 放回去，别让 L5 掉成第一项。
        var current = String(dom.panelDifficultyEl.value || "");
        if (!current && coreState.panel.currentEntry) {
          current = String(coreState.panel.currentEntry.difficulty || "");
        }
        if (!current && coreState.panel.selection && coreState.panel.selection.defaults) {
          current = String(coreState.panel.selection.defaults.difficulty || "");
        }
        fillSelect(dom.panelDifficultyEl, coreState.DIFFICULTY_VALUES, coreState.DIFFICULTY_LABELS);
        if (current && coreState.DIFFICULTY_VALUES.indexOf(current) >= 0) {
          dom.panelDifficultyEl.value = current;
        }
      }
      refreshPreferences();
      renderAll();
    }

    function load() {
      if (!promise) {
        promise = hostCall("bank.engine_meta", {}).then(apply, function () {
          // 引擎没建成就不造假名：难度保持空表，界面显示占位或原样 code。
          return null;
        });
      }
      return promise;
    }

    return { load: load };
  }

  global.JzoEditorEngineMeta = { create: create };
})(window);
