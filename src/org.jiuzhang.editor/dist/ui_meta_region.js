/**
 * ui_meta_region.js —— 公共元数据「参考地区」的 省 → 市 → 区县 三级级联。
 *
 * 从 ui_meta_fields.js 拆出的同目录兄弟文件（550 行红线）：
 * 那一半管「字段怎么来」，这一半只管「地区这一格的上下级怎么联动」。
 *
 * 数据源是 dim_regions 的同一份字典：level0（全国 / 东三省）与 level1（省）进省列表，
 * level2（市）按 parent_id 挂到省下面，level3（县 / 区 / 县级市）挂到市下面。
 * 只选到省也合法（记省 ID），选了市记市 ID，选了区县记区县 ID。
 *
 * 2026-12-05 第三级：
 * - 县区扩到 2844 行后，最细一级可以点到县（黑龙江 → 大庆 → 肇州县）；
 * - 直辖市的区与省直管县**直接挂在省级下**（北京 → 东城区），这时第二格就是区县、
 *   第三格锁住——「省 → 县区」两级照样走得通；
 * - 第三格输入框由本模块**就地建**（克隆第二格的样式与无障碍属性），不动 index.html
 *   与 ui_dom：面板来源里没有第三个槽位，而这个模块本来就管「这一格怎么联动」。
 *
 * 对外只暴露读的那几个（getValue / getId / setByName / sync / items）：
 * 字段层据此拿「最深一级」的值与主键，本模块不碰别的字段。
 */
(function (global) {
  "use strict";

  // 与 ui_meta_school_region.REGION_SUFFIXES 同一份、同一顺序：两边拼出来的
  // region 文本必须逐字相同，否则 upsert_school 反查回来的层级会不一样。
  var SUFFIXES = ["特别行政区", "自治区", "自治州", "地区", "省", "市", "盟", "县", "区"];

  function text(value) { return String(value == null ? "" : value).trim(); }

  function stripSuffix(name) {
    var core = text(name);
    for (var index = 0; index < SUFFIXES.length; index += 1) {
      var suffix = SUFFIXES[index];
      if (core.length > suffix.length && core.slice(-suffix.length) === suffix) {
        return core.slice(0, -suffix.length);
      }
    }
    return core;
  }

  function create(options) {
    var province = options.province;
    var city = options.city;
    var rows = options.rows || function () { return []; };
    var onChanged = options.onChanged || function () {};
    var county = options.county || buildCounty();

    function levelOf(row) {
      var level = Number(row && row.level);
      return isFinite(level) ? level : 9;
    }

    function pool() { return (rows() || []).filter(function (row) { return Boolean(row); }); }

    function bySort(a, b) {
      var order = (Number(a.sort_order) || 0) - (Number(b.sort_order) || 0);
      if (order) return order;
      return text(a.name).localeCompare(text(b.name), "zh");
    }

    function itemsOf(list, hintOf) {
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
        if (typeof hintOf === "function") {
          var hint = hintOf(row);
          if (hint) item.hint = hint;
        }
        return item;
      }).filter(Boolean);
    }

    // ---------- 父子关系：只认 parent_id，不按名字猜 ----------

    function childrenOf(row, level) {
      if (!row || row.id == null) return [];
      var parent = text(row.id);
      return pool().filter(function (item) {
        return levelOf(item) === Number(level) && text(item.parent_id) === parent;
      }).sort(bySort);
    }

    function rowOf(id) {
      var wanted = text(id);
      var list = pool();
      for (var index = 0; index < list.length; index += 1) {
        if (text(list[index].id) === wanted) return list[index];
      }
      return null;
    }

    function rowByName(name, level, within) {
      var wanted = text(name);
      if (!wanted) return null;
      var list = (within || pool()).filter(function (row) {
        return levelOf(row) === Number(level) && text(row.name) === wanted;
      });
      return list[0] || null;
    }

    /** 省下面那一级：有地级市给市，没有（直辖市 / 省直管县）直接给区县。 */
    function secondOf(provinceRow) {
      var cities = childrenOf(provinceRow, 2);
      if (cities.length) return { rows: cities, level: 2 };
      var counties = childrenOf(provinceRow, 3);
      return { rows: counties, level: counties.length ? 3 : 0 };
    }

    /** 一个省底下的全部县区：不管中间隔没隔地级，都按父链归到这一省。 */
    function countiesIn(provinceRow) {
      if (!provinceRow) return [];
      var parents = {};
      childrenOf(provinceRow, 2).forEach(function (row) { parents[text(row.id)] = true; });
      return pool().filter(function (row) {
        return levelOf(row) === 3 && (text(row.parent_id) === text(provinceRow.id)
          || parents[text(row.parent_id)]);
      });
    }

    /** 区县的提示：带上父级，免得「城关区」这种同名区一眼认不出是哪个市。 */
    function countyHint(row) {
      var parent = row && row.parent_id != null ? rowOf(row.parent_id) : null;
      return parent && levelOf(parent) === 2 ? text(parent.name) : "";
    }

    // ---------- 省列表 ----------

    /** 省列表：level0 的「全国 / 东三省」永远排在最前，再按字典顺序排各省。 */
    function provinceItems() {
      var list = pool().filter(function (row) { return levelOf(row) <= 1; });
      list.sort(function (a, b) {
        if (levelOf(a) !== levelOf(b)) return levelOf(a) - levelOf(b);
        return bySort(a, b);
      });
      return itemsOf(list);
    }

    function provinceOf(name) {
      var hit = text(name);
      if (!hit) return null;
      var list = pool();
      for (var index = 0; index < list.length; index += 1) {
        var row = list[index];
        if (levelOf(row) <= 1 && text(row.name) === hit) return row;
      }
      return null;
    }

    // ---------- 第二格 / 第三格 ----------

    /** 第二格候选（供字段层直连）：省不在字典里就空。 */
    function cityItems(provinceName) {
      var second = secondOf(provinceOf(provinceName));
      return itemsOf(second.rows, second.level === 3 ? countyHint : null);
    }

    /** 第三格候选：市下面的县 / 区 / 县级市；市不在字典里就空。 */
    function countyItems(cityName) {
      return itemsOf(childrenOf(rowByName(cityName, 2), 3), countyHint);
    }

    /** 第二格的占位：有地级市写「市」，直辖市的区县写「区 / 县」。 */
    function secondPlaceholder(second) {
      if (!second.rows.length) return "这个省下面没有可选区划";
      return second.level === 3 ? "区 / 县（可不选）" : "市（可不选）";
    }

    // ---------- 第三格输入框：就地建 ----------

    /**
     * 克隆第二格的输入框当第三格：类名、触控高度、校验态样式全都跟着第二格走，
     * 面板的 .ep-cascade 是 flex 行，三格自动三等分，不用改 HTML / CSS。
     */
    function buildCounty() {
      var Combo = global.JzoEditorMetaCombo;
      if (!city || !city.input || !city.input.parentNode || !Combo) return null;
      var input = city.input.cloneNode(false);
      input.value = "";
      input.id = "epMetaRegionCounty";
      input.removeAttribute("aria-expanded");
      input.setAttribute("aria-label", "区县（区划字典第三级，可不选）");
      input.placeholder = "区县（可不选）";
      var holder = city.input.parentNode;
      if (city.input.nextSibling) holder.insertBefore(input, city.input.nextSibling);
      else holder.appendChild(input);
      return Combo.create({
        input: input,
        strict: true,
        allowFreeText: false,
        locked: true,
        emptyText: "先选市 / 县，再选区县",
        onChange: onChanged
      });
    }

    // ---------- 联动 ----------

    /** 省一换：第二格候选跟着换；第三格由 syncCounties 决定开还是锁。 */
    function sync() {
      var second = secondOf(provinceOf(province ? province.getValue() : ""));
      if (city) {
        var secondItems = itemsOf(second.rows, second.level === 3 ? countyHint : null);
        city.setItems(secondItems);
        city.setLocked(!secondItems.length);
        if (city.input) city.input.placeholder = secondPlaceholder(second);
      }
      syncCounties();
      return second;
    }

    /** 第二格一换：只重排第三格（直辖市的区落在第二格，这里就没有第三级）。 */
    function syncCounties() {
      if (!county) return;
      var second = secondOf(provinceOf(province ? province.getValue() : ""));
      var counties = second.level === 3 ? []
        : itemsOf(childrenOf(rowByName(city ? city.getValue() : "", 2), 3), countyHint);
      county.setItems(counties);
      county.setLocked(!counties.length);
      if (county.input) {
        county.input.placeholder = counties.length ? "区县（可不选）" : "这一级没有区县";
      }
    }

    /** 最深一级的文字：区县 → 市 → 省（只选到省也合法，记省名）。 */
    function getValue() {
      var deep = county ? text(county.getValue()) : "";
      if (deep) return deep;
      var mid = city ? text(city.getValue()) : "";
      if (mid) return mid;
      return province ? text(province.getValue()) : "";
    }

    /** 最深一级的主键：区县 → 市 → 省；没选中字典行回 null。 */
    function getId() {
      var combos = [county, city, province];
      for (var index = 0; index < combos.length; index += 1) {
        var item = combos[index] ? combos[index].getItem() : null;
        var raw = item && item.id;
        if (raw == null || text(raw) === "") continue;
        var number = Number(raw);
        return isFinite(number) && number > 0 ? number : null;
      }
      return null;
    }

    /** 最深一级那一行（字典行）：拼 region 文本要用省核心名 + 县区核心名。 */
    function deepest() {
      var countyRow = county ? rowOf((county.getItem() || {}).id) : null;
      if (countyRow) return countyRow;
      var cityRow = city ? rowOf((city.getItem() || {}).id) : null;
      if (cityRow) return cityRow;
      return province ? rowOf((province.getItem() || {}).id) : null;
    }

    /**
     * 这一格对外的文字：
     * - 选到第三级（县区）→「省核心名 + 县区核心名」，如「黑龙江肇州」「北京东城」，
     *   与 upsert_school 的反查口径一致（题库靠这段字反查 region_id）；
     * - 只选到市 / 省 → 原样回那一级的名字（「大庆」「黑龙江」），口径一个字都不动。
     */
    function regionText() {
      var leaf = deepest();
      if (!leaf || levelOf(leaf) !== 3) return getValue();
      var provinceRow = province ? rowOf((province.getItem() || {}).id) : null;
      var up = leaf.parent_id == null ? null : rowOf(leaf.parent_id);
      var provinceName = stripSuffix(provinceRow ? provinceRow.name : (up && levelOf(up) <= 1 ? up.name : ""));
      return provinceName + stripSuffix(leaf.name);
    }

    // ---------- 回填 ----------

    /** 按名字把三级摆回去：省 / 市 / 县区哪一级都认，也认「省 + 县区」拼出来的写法。 */
    function setByName(name) {
      var chain = resolve(text(name));
      if (province && province.input !== document.activeElement) {
        province.setValue(chain.province ? text(chain.province.name) : text(name));
      }
      sync();
      if (city && city.input !== document.activeElement) {
        city.setValue(chain.second ? text(chain.second.name) : "",
          chain.second ? chain.second.id : null);
      }
      syncCounties();
      if (county && county.input !== document.activeElement) {
        county.setValue(chain.county ? text(chain.county.name) : "",
          chain.county ? chain.county.id : null);
      }
    }

    /**
     * 一段文字 → { province, second, county } 三行。
     * 先按原样认名字（省 / 市 / 县区都试），再认「省 + 县区」这种拼法（黑龙江肇州）。
     */
    function resolve(value) {
      var empty = { province: null, second: null, county: null };
      var wanted = text(value);
      if (!wanted) return empty;
      var exact = matchName(wanted);
      if (exact) return place(exact);
      var provinceRow = longestProvince(wanted);
      if (!provinceRow) return empty;
      var rest = stripSuffix(wanted.slice(text(provinceRow.name).length));
      if (!rest) return place(provinceRow);
      var second = secondOf(provinceRow);
      // 「省 + 市」按第二格认，「省 + 县」得把全省的县区都摆上来认。
      var leaf = rowByName(rest, second.level === 3 ? 3 : 2, second.rows)
        || rowByName(rest, 3, countiesIn(provinceRow));
      if (leaf) return place(leaf);
      // 省下面的区划都认不出：省名照旧留住，后面几格留空。
      return { province: provinceRow, second: null, county: null };
    }

    function matchName(value) {
      var row = rowByName(value, 1) || rowByName(value, 2);
      if (row) return row;
      var counties = pool().filter(function (item) {
        return levelOf(item) === 3 && text(item.name) === value;
      });
      if (!counties.length) return null;
      // 同名区县（朝阳区 / 鼓楼区）先认当前省里的那一个，再认全国唯一的那一个。
      var here = provinceOf(province ? province.getValue() : "");
      if (here) {
        for (var index = 0; index < counties.length; index += 1) {
          if (sameProvince(counties[index], here)) return counties[index];
        }
      }
      return counties.length === 1 ? counties[0] : null;
    }

    function sameProvince(row, provinceRow) {
      var cursor = row;
      for (var guard = 0; cursor && guard < 4; guard += 1) {
        if (text(cursor.parent_id) === text(provinceRow.id)) return true;
        cursor = cursor.parent_id == null ? null : rowOf(cursor.parent_id);
      }
      return false;
    }

    function longestProvince(value) {
      var best = null;
      pool().forEach(function (row) {
        if (levelOf(row) > 1) return;
        var name = text(row.name);
        if (!name || value.indexOf(name) !== 0) return;
        if (best === null || name.length > text(best.name).length) best = row;
      });
      return best;
    }

    /** 一行 → 三级：直辖市的区算「第二格里的县区」，city 位留空、county 位给它。 */
    function place(row) {
      var level = levelOf(row);
      if (level <= 1) return { province: row, second: null, county: null };
      var up = row.parent_id == null ? null : rowOf(row.parent_id);
      if (level === 2) return { province: up, second: row, county: null };
      if (up && levelOf(up) <= 1) return { province: up, second: row, county: null };
      return { province: up ? rowOf(up.parent_id) : null, second: up, county: row };
    }

    /** 组合框上的「选中省」回调：换省即刷新市候选，再让上层去做整批同步。 */
    function onProvinceAccept() {
      sync();
      onChanged();
    }

    /** 组合框上的「选中市」回调：刷新区县候选。 */
    function onCityAccept() {
      syncCounties();
      onChanged();
    }

    return {
      cityItems: cityItems,
      county: county,
      countyItems: countyItems,
      deepest: deepest,
      getId: getId,
      getValue: getValue,
      onCityAccept: onCityAccept,
      onProvinceAccept: onProvinceAccept,
      provinceItems: provinceItems,
      provinceOf: provinceOf,
      regionText: regionText,
      resolve: resolve,
      setByName: setByName,
      sync: sync,
      syncCounties: syncCounties
    };
  }

  global.JzoEditorMetaRegion = { create: create };
})(window);
