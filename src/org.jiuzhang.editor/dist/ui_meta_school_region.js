/**
 * ui_meta_school_region.js —— 校名里的行政区划识别与 region 文本拼装（纯函数，不碰 DOM）。
 *
 * 从 ui_meta_school_create.js 拆出的同目录兄弟文件（550 行红线）：那一份只管浮层
 * 骨架与提交流程，这一份只管两件纯计算——「全称里认得出哪个省 / 哪个市（县）」
 * 与「省 + 市 / 县拼成题库引擎认得的 region 文本」。
 *
 * 口径（与后端 school_catalog / engines.regions 对齐，2026-12-05 用户确认）：
 * - 认名字时带上「省 / 市 / 县 / 区」后缀的各种写法，「哈尔滨市第三中学校」要认得出
 *   「哈尔滨」，「黑龙江省实验中学」要认得出「黑龙江」；
 * - 命中的写法越长越可信（「海南省」压过「海南」），同长时**级次越深越优先**
 *   （「吉林市」是市、「肇州县」是县——县比市细，学校真的落在县）；
 * - region 文本 = 省核心名 + 最深一级核心名，**去后缀**再拼（「黑龙江哈尔滨」
 *   「黑龙江肇州」），与题库引擎 upsert_school 的反查口径一致；只选到省就只写省名；
 * - 认不出就回空，绝不按相近字猜。
 *
 * 2026-12-05 第三级：dim_regions 补了 2844 个县区（level=3），直辖市与省直管县
 * 的县区直接挂在省级下（parent 是 level1），所以「省 → 县」两级也要走通。
 */
(function (global) {
  "use strict";

  // 与 dim_regions 的行政通名一致：认名字与拼 region 文本都去这一层后缀。
  var REGION_SUFFIXES = ["特别行政区", "自治区", "自治州", "地区", "省", "市", "盟", "县", "区"];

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

  /** 某一行的父行：字典是平表，父子关系只在 parent_id 上。 */
  function parentOf(row, rows) {
    if (!row || row.parent_id == null) return null;
    var pid = text(row.parent_id);
    var pool = (rows || []).filter(function (item) { return Boolean(item); });
    for (var i = 0; i < pool.length; i += 1) {
      if (text(pool[i].id) === pid) return pool[i];
    }
    return null;
  }

  /**
   * 在全称里认区划：level1（省）、level2（市 / 州 / 盟 / 地区）与 level3（县 / 区 /
   * 县级市）一起比，命中的写法越长越可信，同长时级次深的优先。
   * 返回 { province, city, county }：county 是最深一级（没有县区时为空），
   * city 仍是它的上一级（直辖市的区，city 为空、province 是省）。认不出全为 null。
   */
  function recognize(fullName, rows) {
    var hay = text(fullName);
    var pool = (rows || []).filter(function (row) { return Boolean(row); });
    if (!hay || !pool.length) return { province: null, city: null, county: null };
    var best = null;
    pool.forEach(function (row) {
      var level = Number(row.level);
      if (level !== 1 && level !== 2 && level !== 3) return;
      formsOf(row.name).forEach(function (form) {
        if (hay.indexOf(form) < 0) return;
        // 写法长度压过级次；同长时县区最细，其次市，最后省。
        var key = form.length * 10 + (level === 3 ? 3 : (level === 2 ? 2 : 1));
        if (best === null || key > best.key) best = { row: row, key: key };
      });
    });
    if (best === null) return { province: null, city: null, county: null };
    var level = Number(best.row.level);
    if (level === 1) return { province: best.row, city: null, county: null };
    var up = parentOf(best.row, pool);
    if (level === 2) return { province: up, city: best.row, county: null };
    // level 3：父级可能是地级市（大庆肇州），也可能是省（北京的区、省直管县）。
    if (up && Number(up.level) === 1) {
      return { province: up, city: null, county: best.row };
    }
    return { province: up ? parentOf(up, pool) : null, city: up, county: best.row };
  }

  /** 省下面那一级：level2 按 parent_id 挂过来（市 / 州 / 盟 / 地区都在这一级）。 */
  function citiesOf(province, rows) {
    return childrenOf(province, rows, 2);
  }

  /** 市下面那一级：level3 的县 / 区 / 县级市。 */
  function countiesOf(city, rows) {
    return childrenOf(city, rows, 3);
  }

  /** 某一行的直接下级（按 level 过滤）：父子只认 parent_id，不按名字猜。 */
  function childrenOf(row, rows, level) {
    if (!row || row.id == null) return [];
    var parent = text(row.id);
    return (rows || []).filter(function (item) {
      return Boolean(item) && Number(item.level) === Number(level)
        && text(item.parent_id) === parent;
    });
  }

  /**
   * 省 / 市 的下一级候选：省有地级市就给市，没有（直辖市、省直管县）就直接给县区。
   * 这是「北京 → 直接出现东城区」那条两级走法的唯一判据。
   */
  function secondLevelOf(province, rows) {
    var cities = citiesOf(province, rows);
    if (cities.length) return { rows: cities, level: 2 };
    var counties = countiesOf(province, rows);
    if (counties.length) return { rows: counties, level: 3 };
    return { rows: [], level: 0 };
  }

  /** region 文本：省核心名 + 最深一级核心名；只选到省就只写省名。 */
  function regionText(province, city, county) {
    var parts = [];
    if (province) parts.push(stripSuffix(province.name));
    var leaf = county || city;
    if (leaf) parts.push(stripSuffix(leaf.name));
    return parts.join("");
  }

  global.JzoEditorSchoolRegion = {
    REGION_SUFFIXES: REGION_SUFFIXES,
    childrenOf: childrenOf,
    citiesOf: citiesOf,
    countiesOf: countiesOf,
    formsOf: formsOf,
    norm: norm,
    parentOf: parentOf,
    recognize: recognize,
    regionText: regionText,
    secondLevelOf: secondLevelOf,
    stripSuffix: stripSuffix
  };
})(window);
