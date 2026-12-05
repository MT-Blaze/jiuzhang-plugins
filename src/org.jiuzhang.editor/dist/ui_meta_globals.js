/**
 * ui_meta_globals.js —— 全局设置兜底：学段收年级候选、学科补空、教材版本先记着。
 *
 * 从 ui_meta_fields.js 拆出来的同目录兄弟文件（550 行红线）。全局设置住在宿主本机
 * 存储里（``jzo.dictConsole.globals.v1``），插件沙箱读不到，只能经 dict.globals_get
 * 取一次；取不到就当没设置过，面板照常工作。
 *
 * 优先级与后端同一口径：**文件名解析 → 全局设置 → 留空**。这里只补空着的那一格。
 */
(function (global) {
  "use strict";

  function text(value) { return String(value == null ? "" : value).trim(); }

  function create(deps) {
    var hostCall = deps.hostCall;
    var panel = deps.panel;
    var dictName = deps.dictName || function () { return ""; };
    var getValue = deps.getValue || function () { return ""; };
    var setValue = deps.setValue || function () {};
    var refresh = deps.refresh || function () {};
    var onChange = deps.onChange || function () {};

    /** 取一次就记住：面板整场只问一次宿主，切批次不重问。 */
    function load() {
      if (panel.editorGlobals) return Promise.resolve(panel.editorGlobals);
      return hostCall("dict.globals_get", {}).then(function (result) {
        var current = (result && result.current) || {};
        panel.editorGlobals = {
          stage: text(current.stage),
          subject_id: text(current.subject_id),
          version_id: text(current.version_id)
        };
        panel.editorStage = panel.editorGlobals.stage;
        refresh();
        return panel.editorGlobals;
      }, function () {
        return {};
      });
    }

    /**
     * 学科兜底：只在学科那一格空着时才填（文件名解析已经给出学科时一个字都不动），
     * 填完走正常同步落库——老师手改过的 source=manual 以后也不会被覆盖。
     */
    function apply() {
      return load().then(function (globals) {
        if (text(getValue("subject"))) return null;
        var subjectId = Number(text(globals && globals.subject_id));
        if (!subjectId) return null;
        var name = dictName("subjects", subjectId);
        if (!name) return null;
        setValue("subject", name, subjectId);
        onChange();
        return name;
      }, function () { return null; });
    }

    return { apply: apply, load: load };
  }

  global.JzoEditorMetaGlobals = { create: create };
})(window);
