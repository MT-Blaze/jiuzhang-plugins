/**
 * ui_meta_region.js —— 公共元数据「参考地区」的省 → 市 两级级联（2026-12-04 用户拍板）。
 *
 * 从 ui_meta_fields.js 拆出的同目录兄弟文件（550 行红线）：
 * 那一半管「字段怎么来」，这一半只管「地区这一格的上下级怎么联动」。
 *
 * 数据源是 dim_regions 的同一份字典：level0（全国 / 东三省）与 level1（省）进省列表，
 * level2（市）按 parent_id 挂到省下面。只选到省也合法（记省 ID），选了市就记市 ID。
 */
(function (global) {
  "use strict";

  function create(options) {
    var province = options.province;
    var city = options.city;
    var rows = options.rows || function () { return []; };
    var onChanged = options.onChanged || function () {};

    function text(value) { return String(value == null ? "" : value).trim(); }

    function levelOf(row) {
      var level = Number(row && row.level);
      return isFinite(level) ? level : 9;
    }

    function itemsOf(list) {
      return (list || []).map(function (row) {
        if (!row || !text(row.name)) return null;
        var item = {
          id: row.id == null ? text(row.name) : row.id,
          name: text(row.name),
          kind: "region"
        };
        // 拼音跟着字典行走（库里算好的一份）：有了它，「hlj」与「heilongjiang」
        // 才都搜得到「黑龙江」。
        ["initials", "pinyin"].forEach(function (key) {
          var value = text(row[key]).toLowerCase();
          if (value) item[key] = value;
        });
        return item;
      }).filter(Boolean);
    }

    /** 省列表：level0 的「全国 / 东三省」永远排在最前，再按字典顺序排各省。 */
    function provinceItems() {
      var list = (rows() || []).filter(function (row) {
        return Boolean(row) && levelOf(row) <= 1;
      });
      list.sort(function (a, b) {
        if (levelOf(a) !== levelOf(b)) return levelOf(a) - levelOf(b);
        var order = (Number(a.sort_order) || 0) - (Number(b.sort_order) || 0);
        if (order) return order;
        return text(a.name).localeCompare(text(b.name), "zh");
      });
      return itemsOf(list);
    }

    function provinceOf(name) {
      var hit = text(name);
      if (!hit) return null;
      var list = rows() || [];
      for (var index = 0; index < list.length; index += 1) {
        var row = list[index];
        if (row && levelOf(row) <= 1 && text(row.name) === hit) return row;
      }
      return null;
    }

    function cityItems(provinceName) {
      var parent = provinceOf(provinceName);
      if (!parent || parent.id == null) return [];
      var pid = text(parent.id);
      return itemsOf((rows() || []).filter(function (row) {
        return Boolean(row) && levelOf(row) === 2 && text(row.parent_id) === pid;
      }));
    }

    /** 省一换，市的候选跟着换；没有下一级（全国 / 东三省 / 字典还没到）就锁住并清空。 */
    function sync() {
      if (!city) return [];
      var name = province ? province.getValue() : "";
      var list = cityItems(name);
      city.setItems(list);
      city.setLocked(!list.length);
      return list;
    }

    /** 按名字把「省 / 市」摆回去：市级名字自动认父省；字典里没有的写法原样留在省输入框。 */
    function setByName(name) {
      var region = text(name);
      var provinceName = region;
      var cityName = "";
      if (region && !provinceOf(region)) {
        var list = rows() || [];
        for (var index = 0; index < list.length; index += 1) {
          var row = list[index];
          if (!row || levelOf(row) !== 2 || text(row.name) !== region) continue;
          var parent = (rows() || []).filter(function (item) {
            return Boolean(item) && text(item.id) === text(row.parent_id);
          })[0];
          provinceName = parent ? text(parent.name) : region;
          cityName = region;
          break;
        }
      }
      // 不带 ID：候选里排第一的那条会被 findExact 认出来，ID 自然就是字典主键。
      if (province && province.input !== document.activeElement) province.setValue(provinceName);
      sync();
      if (city && city.input !== document.activeElement) city.setValue(cityName);
    }

    /** 组合框上的「选中省」回调：换省即刷新市候选，再让上层去做整批同步。 */
    function onProvinceAccept() {
      sync();
      onChanged();
    }

    return {
      cityItems: cityItems,
      onProvinceAccept: onProvinceAccept,
      provinceItems: provinceItems,
      provinceOf: provinceOf,
      setByName: setByName,
      sync: sync,
    };
  }

  global.JzoEditorMetaRegion = { create: create };
})(window);
