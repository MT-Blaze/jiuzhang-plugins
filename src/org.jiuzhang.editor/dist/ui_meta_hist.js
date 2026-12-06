/**
 * ui_meta_hist.js —— plugin.js 的「批次公共元数据」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 * 2026-12 起把「类型 × 字段矩阵」与「月份推学期」收在这里：结构化字段仍按类型
 * 显隐与推导，但卷名不再由这些字段拼装——名字归老师手定（display_name）。
 */
(function (global) {
  "use strict";

  // 学期不适用的类型（主公 2026-12 矩阵）：竞赛 / 自主招生 / 强基计划 / 模拟考 / 高考。
  var NO_SEMESTER_TYPES = { "竞赛": 1, "自主招生": 1, "强基计划": 1, "模拟考": 1, "模考": 1, "高考": 1 };
  // 有月份的类型：月考 / 学业水平 / 竞赛 / 自主招生 / 强基计划。
  var MONTH_TYPES = { "月考": 1, "学业水平": 1, "竞赛": 1, "自主招生": 1, "强基计划": 1 };

  function text(value) { return String(value == null ? "" : value).trim(); }

  /** 模拟考一族：「模拟考 / 模考 / 一模 / 2模」都算。 */
  function isMockType(examType) {
    return examType === "模拟考" || examType === "模考"
      || /[零一二三四五六七八九十\d]+模/.test(examType);
  }

  /** 这一类型有没有学期：模拟考一族与竞赛/自招/强基/高考都没有。 */
  function semesterApplies(examType) {
    return !isMockType(examType) && !NO_SEMESTER_TYPES[examType];
  }

  function monthApplies(examType) { return Boolean(MONTH_TYPES[examType]); }

  /** 月份定学期：9–12 与 1 月是上学期（1 月跨年），2–8 月是下学期。 */
  function semesterFromMonth(value) {
    var month = Number(value);
    if (!(month >= 1 && month <= 12)) return "";
    return month === 1 || month >= 9 ? "上学期" : "下学期";
  }

  function create(deps) {
    var coreState = deps.coreState;
    var hostCall = deps.hostCall;
    var panel = coreState.panel;
    var refreshDicts = deps.refreshDicts;

  // ---------- 批次公共元数据（辅助栏顶部） ----------

  /** 历史值：地区 / 主体 / 学科各一份联想，另有主体 → 明细学校的对应。 */
  function loadMetaHistory() {
    return hostCall("pending.meta_history", {}).then(function (result) {
      panel.history = (result && result.history) || {};
      panel.groups = (result && result.groups) || {};
      if (typeof refreshDicts === "function") refreshDicts();
      return panel.history;
    }).catch(function () {
      return null;
    });
  }

    return {
      loadMetaHistory: loadMetaHistory,
    };
  }

  /**
   * 面板字段规则：按类型显隐、清空，以及「月份推学期」的预填。
   * 推导只是预填——老师手改过（source=manual）就不再被覆盖；学期不适用的类型
   * 直接连值一起清掉，标准名与保存都不许再带它。
   */
  function fieldRules(deps) {
    var panel = deps.panel;
    var fields = deps.fields;
    var dom = deps.dom || {};
    var hintEl = deps.hintEl;
    var monthFieldEl = dom.panelMonthFieldEl;
    var roundFieldEl = dom.panelMockRoundFieldEl;
    var semesterFieldEl = dom.panelSemesterFieldEl;
    var semesterInputEl = dom.panelMetaSemesterEl;

    function examType() {
      var raw = fields.getValue("exam_type");
      if (!raw && panel.batchMeta) raw = panel.batchMeta.exam_type;
      return fields.normalizeExamType(raw);
    }

    function paintSource() {
      panel.semesterSource = panel.semesterSource || "";
      if (semesterFieldEl) semesterFieldEl.setAttribute("data-source", panel.semesterSource);
      if (hintEl) hintEl.hidden = panel.semesterSource !== "derived-from-month";
      if (semesterInputEl) {
        semesterInputEl.title = panel.semesterSource === "derived-from-month"
          ? "按月份推算的学期，可以直接改" : "";
      }
    }

    /** 学期不适用：字段隐藏 + 值清空 + 来源归零，标准名与保存都不许再带它。 */
    function clearSemester() {
      if (text(fields.getValue("semester"))) fields.setValue("semester", "");
      panel.lastSemester = "";
      panel.semesterSource = "";
    }

    /** 类型 × 字段：月份/轮次/学期按类型出现；学期不适用时顺手清空。 */
    function toggle() {
      var type = examType();
      if (monthFieldEl) monthFieldEl.hidden = !monthApplies(type);
      if (roundFieldEl) roundFieldEl.hidden = !isMockType(type);
      if (semesterFieldEl) semesterFieldEl.hidden = !semesterApplies(type);
      if (semesterApplies(type)) paintSource();
      else clearSemester();
    }

    /**
     * 学期预填：月份能定学期时推一次。输入框里的学期与上次记的不一样，就算老师
     * 手改（清空也算），从此不再覆盖。
     */
    function syncFromMonth() {
      var type = examType();
      var current = text(fields.getValue("semester"));
      if (current !== text(panel.lastSemester)) panel.semesterSource = "manual";
      panel.lastSemester = current;
      if (panel.semesterSource === "manual" || !semesterApplies(type) || !monthApplies(type)) {
        paintSource();
        return;
      }
      var derived = semesterFromMonth(fields.getValue("month"));
      if (!derived) { paintSource(); return; }
      if (current !== derived) {
        fields.setValue("semester", derived);
        panel.lastSemester = derived;
      }
      panel.semesterSource = "derived-from-month";
      paintSource();
    }

    /**
     * 打开批次：已有学期与「月份能推出来的那个」一致，就算推出来的（不会冻住）；
     * 不一致才是老师定过的；空着就按月份预填。
     */
    function reset() {
      var type = examType();
      var stored = text(fields.getValue("semester"));
      var derived = semesterApplies(type) && monthApplies(type)
        ? semesterFromMonth(fields.getValue("month")) : "";
      panel.semesterSource = stored && stored !== derived ? "manual"
        : (derived && stored === derived ? "derived-from-month" : "");
      panel.lastSemester = stored;
      if (stored) paintSource();
      else syncFromMonth();
    }

    if (semesterInputEl) {
      semesterInputEl.addEventListener("input", function () {
        panel.semesterSource = "manual";
        paintSource();
      });
    }

    return { reset: reset, syncFromMonth: syncFromMonth, toggle: toggle };
  }

  global.JzoEditorMetaHist = {
    create: create,
    fieldRules: fieldRules,
    isMockType: isMockType,
    monthApplies: monthApplies,
    semesterApplies: semesterApplies,
    semesterFromMonth: semesterFromMonth
  };
})(window);
