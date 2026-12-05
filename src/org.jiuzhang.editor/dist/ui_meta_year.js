/**
 * ui_meta_year.js —— 「学年」这一格：年份 + 学期 ↔ 2022-2023（2026-12-05 用户拍板）。
 *
 * 从 ui_meta_fields.js 拆出来的同目录兄弟文件（550 行红线）：那一份管「字段值怎么来」，
 * 这一份只管「学年区间怎么由年份 + 学期推出来、老师改学年时怎么反推年份」。
 *
 * 口径与后端 autofill_school.academic_year_of 同一套：
 * 上学期考在学年起始年 Y → Y-(Y+1)；下学期考在结束年 → (Y-1)-Y；学期空着就不编。
 */
(function (global) {
  "use strict";

  function text(value) { return String(value == null ? "" : value).trim(); }

  /** 学期定学年：上学期 Y-(Y+1)、下学期 (Y-1)-Y；学期空着回空串（不猜）。 */
  function academicYearOf(year, semester) {
    var value = Number(text(year));
    if (!(value >= 1900 && value <= 2100)) return "";
    if (text(semester) === "上学期") return value + "-" + (value + 1);
    if (text(semester) === "下学期") return (value - 1) + "-" + value;
    return "";
  }

  /**
   * 三个回调都由 ui_meta_fields 交进来：读年份/学期、写年份、通知上层同步。
   * 模块自己不认全局、不碰别的输入框。
   */
  function create(deps) {
    var dom = deps.dom || {};
    var yearEl = dom.panelMetaYearEl || null;
    var input = deps.input || null;
    var getValue = deps.getValue || function () { return ""; };
    var onCommit = deps.onCommit || function () {};

    /** 年份或学期一变就把学年刷新一遍：老师正在改学年时不抢输入框。 */
    function sync() {
      if (!input) return "";
      if (document.activeElement === input) return text(input.value);
      var value = academicYearOf(getValue("year"), getValue("semester"));
      input.value = value;
      return value;
    }

    /** 老师改学年：反推年份（学期不动），再把区间写成跟输入一致的那一个。 */
    function commit() {
      if (!input) return;
      var raw = text(input.value);
      var hit = raw.match(/^((?:19|20)\d{2})\s*[-–—~至]\s*((?:19|20)\d{2})$/);
      var start = hit ? Number(hit[1]) : 0;
      var end = hit ? Number(hit[2]) : 0;
      if (!start || end !== start + 1) {
        // 认不出的写法：退回按年份 + 学期推出来的那一个，绝不把脏字留在格子里。
        sync();
        return;
      }
      var year = getValue("semester") === "下学期" ? end : start;
      if (yearEl) yearEl.value = String(year);
      sync();
      onCommit();
    }

    /** 回车等于「改完了」：不许把换行塞进这一格。 */
    function bindYear() {
      if (!input) return;
      input.addEventListener("blur", commit);
      input.addEventListener("keydown", function (event) {
        if (event.key !== "Enter") return;
        event.preventDefault();
        commit();
        input.blur();
      });
    }

    return { academicYearOf: academicYearOf, bindYear: bindYear, commit: commit, sync: sync };
  }

  global.JzoEditorMetaYear = { academicYearOf: academicYearOf, create: create };
})(window);
