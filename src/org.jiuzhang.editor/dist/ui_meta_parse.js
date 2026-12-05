/**
 * ui_meta_parse.js —— 考试类型归一、原文件名回填、层级级联（从 ui_meta_fields.js 拆出）。
 *
 * 550 行红线下的拆分：那一份管「字段值怎么来、候选框怎么建」，这一份只管
 * 「文件名 / 类型 / 层级这三件事怎么互相带着走」。正则真源仍只有一处
 * （core_meta_parse.js），这里只做归一、翻译与显隐联动。
 */
(function (global) {
  "use strict";

  function text(value) { return String(value == null ? "" : value).trim(); }

  /** 考试类型归一：与后端 writer_exam.normalize_exam_type_name 同一口径。 */
  function normalizeExamType(value) {
    var name = text(value).replace(/\s+/g, "");
    name = name.replace(/模拟考考试/g, "模拟考").replace(/模拟考试/g, "模拟考");
    while (/考试$/.test(name) && name.length > 2) name = name.slice(0, -2);
    return name.slice(0, 64);
  }

  function create(deps) {
    var dom = deps.dom || {};
    var metaParse = deps.metaParse || null;
    var valueOf = deps.valueOf || function () { return ""; };
    var setValue = deps.setValue || function () {};
    var setBodyMode = deps.setBodyMode || function () {};
    var setSchool = deps.setSchool || function () {};
    var parseDictNames = deps.parseDictNames || function () { return {}; };
    var onChange = deps.onChange || function () {};
    var resolveSchool = deps.resolveSchool || function () {};

    function parseSourceName(raw) {
      return metaParse ? metaParse.parseSourceName(raw, parseDictNames()) : {};
    }

    /** 文件名里的东西回填到各格：年份/月份/轮次是裸输入框，其余交给组合框认字典。 */
    function apply(parsed) {
      var data = parsed || {};
      if (data.year && dom.panelMetaYearEl) dom.panelMetaYearEl.value = text(data.year);
      if (data.month && dom.panelMetaMonthEl) dom.panelMetaMonthEl.value = text(data.month);
      if (data.mock_round && dom.panelMetaMockRoundEl) {
        dom.panelMetaMockRoundEl.value = text(data.mock_round);
      }
      if (data.exam_type) setValue("exam_type", normalizeExamType(data.exam_type));
      if (data.grade) setValue("grade", data.grade);
      if (data.subject) setValue("subject", data.subject);
      if (data.semester) setValue("semester", data.semester);
      if (data.body) {
        setBodyMode("org", { silent: true });
        setValue("body_org", data.body);
      }
      // 地区走省 → 市两级级联：市级名字要认回父省，不能当一根普通输入框写。
      if (data.region) deps.setRegion(data.region);
      onChange();
      resolveSchool(data.body_kind === "school" ? data.body : data.school);
    }

    /** 层级选「全国统考」：参考地区与考试主体整块收起，值也一起清掉。 */
    function applyExamLevelCascade() {
      var national = valueOf("exam_level") === "全国统考";
      if (dom.panelRegionFieldEl) dom.panelRegionFieldEl.hidden = national;
      if (dom.panelBodyFieldEl) dom.panelBodyFieldEl.hidden = national;
      if (!national) return;
      setValue("region", "");
      setValue("region_city", "");
      setValue("body", "");
      setValue("body_org", "");
      setSchool(null);
    }

    /** 敲「二模」也要认：归一成模拟考，顺手把轮次填上。 */
    function onExamTypeAccept(item, typed) {
      var raw = text(typed || (item && item.name));
      var canonical = normalizeExamType(text(item && item.name) || raw);
      if (canonical) setValue("exam_type", canonical, canonical);
      var mock = canonical === "模拟考" || canonical === "模考"
        || /[一二三四五六七八九十\d]+模/.test(canonical + raw);
      if (!mock) {
        onChange();
        return;
      }
      var round = raw.match(/([一二三四五六七八九十\d]+)模/);
      if (round && dom.panelMetaMockRoundEl) {
        var value = metaParse ? metaParse.toNumber(round[1]) : Number(round[1]);
        if (value >= 1 && value <= 10) dom.panelMetaMockRoundEl.value = String(value);
      }
      onChange();
    }

    return {
      apply: apply,
      applyExamLevelCascade: applyExamLevelCascade,
      normalizeExamType: normalizeExamType,
      onExamTypeAccept: onExamTypeAccept,
      parseSourceName: parseSourceName,
    };
  }

  global.JzoEditorMetaParseFields = { create: create, normalizeExamType: normalizeExamType };
})(window);
