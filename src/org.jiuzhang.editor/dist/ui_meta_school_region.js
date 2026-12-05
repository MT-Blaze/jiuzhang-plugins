/**
 * ui_meta_school_region.js —— 校名里的行政区划识别与 region 文本拼装（纯函数，不碰 DOM）。
 *
 * 从 ui_meta_school_create.js 拆出的同目录兄弟文件（550 行红线）：那一份只管浮层
 * 骨架与提交流程，这一份只管两件纯计算——「全称里认得出哪个省 / 哪个市（县）」
 * 与「省 + 市拼成题库引擎认得的 region 文本」。
 *
 * 口径（与后端 school_catalog / engines.regions 对齐，2026-12-05 用户确认）：
 * - 认名字时带上「省 / 市 / 县 / 区」后缀的各种写法，「哈尔滨市第三中学校」要认得出
 *   「哈尔滨」，「黑龙江省实验中学」要认得出「黑龙江」；
 * - 命中的写法越长越可信（「海南省」压过「海南」），同长时第二级优先（「吉林市」是市）；
 * - region 文本 = 省核心名 + 第二级核心名，**去后缀**再拼（「黑龙江哈尔滨」「吉林吉林」），
 *   与题库引擎 upsert_school 的反查口径一致；只选到省就只写省名；
 * - 认不出就回空，绝不按相近字猜。
 */
(function (global) {
  "use strict";

  // 与 dim_regions 的行政通名一致：认名字与拼 region 文本都去这一层后缀。
  var REGION_SUFFIXES = ["特别行政区", "自治区", "自治州", "地区", "省", "市", "盟", "县"];

  function text(value) { return String(value == null ? "" : value).trim(); }

  /** 与后端 school_catalog._norm 同口径：空白与「第 / 省 / 市 / 县 / 区」抹平再比。 */
  function norm(value) {
    return text(value).toLowerCase().replace(/[\s第省市县区]+/g, "");
  }

  /** 只去后缀、不猜：认不出的名字原样留着。 */
  function stripSuffix(name) {
    var core = text(name);
    for (var i = 0; i < REGION_SUFFIXES.length; i += 1) {
      var suffix = REGION_SUFFIXES[i];
      if (core.length > suffix.length && core.slice(-suffix.length) === suffix) {
        return core.slice(0, -suffix.length);
      }
    }
    return core;
  }

  /** 一个区划名在文件名 / 校名里可能出现的写法：原样、去后缀、加后缀。 */
  function formsOf(name) {
    var core = text(name);
    if (!core) return [];
    var forms = [core];
    REGION_SUFFIXES.forEach(function (suffix) {
      if (core.length > suffix.length && core.slice(-suffix.length) === suffix) {
        forms.push(core.slice(0, -suffix.length));
      }
      forms.push(core + suffix);
    });
    return forms.filter(function (form) { return form.length >= 2; });
  }

  /**
   * 在全称里认区划：level1（省）与 level2（市 / 州 / 盟 / 地区）一起比，
   * 命中的写法越长越可信，同长时第二级优先。返回 { province, city }，认不出为 null。
   */
  function recognize(fullName, rows) {
    var hay = text(fullName);
    var pool = (rows || []).filter(function (row) { return Boolean(row); });
    if (!hay || !pool.length) return { province: null, city: null };
    var best = null;
    pool.forEach(function (row) {
      var level = Number(row.level);
      if (level !== 1 && level !== 2) return;
      formsOf(row.name).forEach(function (form) {
        if (hay.indexOf(form) < 0) return;
        var key = form.length * 10 + (level === 2 ? 2 : 1);
        if (best === null || key > best.key) best = { row: row, key: key };
      });
    });
    if (best === null) return { province: null, city: null };
    if (Number(best.row.level) === 1) return { province: best.row, city: null };
    var parent = null;
    pool.forEach(function (row) {
      if (parent === null && text(row.id) === text(best.row.parent_id)) parent = row;
    });
    return { province: parent, city: best.row };
  }

  /** 省下面那一级：level2 按 parent_id 挂过来（市 / 州 / 盟 / 地区都在这一级）。 */
  function citiesOf(province, rows) {
    if (!province || province.id == null) return [];
    var parent = text(province.id);
    return (rows || []).filter(function (row) {
      return Boolean(row) && Number(row.level) === 2 && text(row.parent_id) === parent;
    });
  }

  /** region 文本：省核心名 + 第二级核心名；只选到省就只写省名。 */
  function regionText(province, city) {
    var parts = [];
    if (province) parts.push(stripSuffix(province.name));
    if (city) parts.push(stripSuffix(city.name));
    return parts.join("");
  }

  global.JzoEditorSchoolRegion = {
    REGION_SUFFIXES: REGION_SUFFIXES,
    citiesOf: citiesOf,
    formsOf: formsOf,
    norm: norm,
    recognize: recognize,
    regionText: regionText,
    stripSuffix: stripSuffix
  };
})(window);
