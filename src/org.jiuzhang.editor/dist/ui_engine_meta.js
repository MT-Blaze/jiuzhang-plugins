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
    var MODULE_FALLBACK = coreState.MODULE_FALLBACK || [];
    var promise = null;

    /**
     * 模块候选：真源是引擎 meta 的 modules（v18 dim_modules）；引擎还没下发时
     * 退回 core_state.js 里那份 18 模块码常量（带 TODO 标注），保证录题端可用。
     */
    function moduleRows(meta) {
      var rows = meta && meta.modules;
      var out = [];
      if (Array.isArray(rows)) {
        rows.forEach(function (row) {
          var code = row && row.code ? String(row.code) : "";
          if (!code) return;
          out.push({ code: code, name: String(row.name || code) });
        });
      }
      return out.length ? out : MODULE_FALLBACK.slice();
    }

    /** 模块下拉只认 code 当值、name 当文案；字典晚到时要保住老师已选的 code。 */
    function paintModules(meta) {
      if (!dom.panelModuleEl) return;
      var rows = moduleRows(meta);
      var codes = [];
      var labels = {};
      rows.forEach(function (row) {
        codes.push(row.code);
        labels[row.code] = row.name;
      });
      var current = String(dom.panelModuleEl.value || "");
      if (!current && coreState.panel.currentEntry) {
        current = String(coreState.panel.currentEntry.module_code || "");
      }
      // 空串是第一项占位：模块是必填，但默认不许替老师悄悄选第一档。
      labels[""] = "选择模块";
      fillSelect(dom.panelModuleEl, [""].concat(codes), labels, "选择模块");
      dom.panelModuleEl.value = current && codes.indexOf(current) >= 0 ? current : "";
    }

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
      paintModules(meta);
      refreshPreferences();
      renderAll();
    }

    function load() {
      // 引擎字典是异步的：先用手头这份（本地兜底）把模块下拉画出来，字典到了再覆盖。
      paintModules(coreState.panel.engineMeta || null);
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
