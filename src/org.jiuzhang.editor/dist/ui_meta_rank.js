/**
 * ui_meta_rank.js —— 参考地区候选的「两档排序 + 使用频次」与字典行转换。
 *
 * 从 ui_meta_combo.js / ui_meta_region.js / ui_meta_fields.js 拆出的兄弟文件（550 行红线）：
 * - createRank：与学校 rank 同一套两档规则（精确 / 前缀 ≥2 字优先，档内按使用频次、命中分、
 *   短名、拼音、编号），combo 只在字段开了 rankByPick 时调用它；
 * - createRegionPicks：选中一次地区 = pick_count + 1，只影响排序；写失败只回滚本地计数，
 *   绝不弹错、绝不阻塞选择（与学校 school_pick_stats 同一条口径）；
 * - rowsToItems / namesOf / uniqueNames：字典行 → 候选项的公共转换，字段层共用同一份。
 *
 * 本文件只放这三件事，不碰 DOM、不碰别的字段。
 */
(function (global) {
  "use strict";

  var SPELL_KEYS = ["initials", "pinyin", "short_initials", "short_pinyin"];

  function textOf(value) { return String(value == null ? "" : value).trim(); }

  /**
   * 字典行 → 候选项：ID 一律用字典主键，名字只当文案。
   * 抽到这里是因为好几个字段共用同一条转换，各写一份迟早会走形。
   */
  function rowsToItems(rows, hint, kind) {
    return (rows || []).map(function (row) {
      if (typeof row === "string") {
        return { id: textOf(row), name: textOf(row), hint: hint || "" };
      }
      if (!row || !textOf(row.name)) return null;
      var item = {
        id: row.id == null ? textOf(row.name) : row.id,
        name: textOf(row.name),
        hint: hint || "",
        kind: kind || ""
      };
      // 字典行自带的拼音原样带进候选项：「xxtk」与「xuexiaotongkao」都搜得到「学校统考」。
      SPELL_KEYS.forEach(function (key) {
        var value = textOf(row[key]).toLowerCase();
        if (value) item[key] = value;
      });
      return item;
    }).filter(Boolean);
  }

  function namesOf(rows) {
    return (rows || []).map(function (row) {
      return textOf(typeof row === "string" ? row : (row && row.name));
    }).filter(Boolean);
  }

  function uniqueNames(groups) {
    var seen = {};
    var out = [];
    (groups || []).forEach(function (group) {
      namesOf(group).forEach(function (name) {
        if (seen[name]) return;
        seen[name] = true;
        out.push(name);
      });
    });
    return out;
  }

  /**
   * 地区候选的两档排序（与学校 rank 同一套）：精确 / 前缀（≥2 字）压过模糊命中；
   * 档内按使用频次降序，再回到命中分 / 短名 / 拼音 / 编号。
   */
  function createRank(deps) {
    var norm = deps.norm;
    var initialsOf = deps.initialsOf;

    function pickOf(item, countOf) {
      var value = Number(countOf(item));
      return isFinite(value) && value > 0 ? Math.floor(value) : 0;
    }

    function pinyinOf(item) {
      return String(item && item.pinyin ? item.pinyin : "").toLowerCase();
    }

    /** 0 档：输入与名字 / 首字母 / 全拼完全相等，或是它们的前缀且够两个字。 */
    function tierOf(item, needle) {
      if (!needle) return 0;
      var name = norm(item.name);
      if (name === needle || (needle.length >= 2 && name.indexOf(needle) === 0)) return 0;
      var variants = initialsOf(item);
      for (var index = 0; index < variants.length; index += 1) {
        var value = variants[index];
        if (value === needle || (needle.length >= 2 && value.indexOf(needle) === 0)) return 0;
      }
      return 1;
    }

    /** 档内：频次降序 → 命中分 → 短名 → 拼音 → 名字 → 编号（稳定可解释）。 */
    function compare(a, b, needle, countOf) {
      var picks = pickOf(b.item, countOf) - pickOf(a.item, countOf);
      if (picks) return picks;
      if (!needle) {
        var left = pinyinOf(a.item);
        var right = pinyinOf(b.item);
        if (left !== right) return left < right ? -1 : 1;
      }
      if (b.score !== a.score) return b.score - a.score;
      if (a.item.name.length !== b.item.name.length) {
        return a.item.name.length - b.item.name.length;
      }
      var spell = pinyinOf(a.item).localeCompare(pinyinOf(b.item));
      if (spell) return spell;
      var order = String(a.item.name).localeCompare(String(b.item.name), "zh");
      return order || String(a.item.id).localeCompare(String(b.item.id));
    }

    return { compare: compare, tierOf: tierOf };
  }

  /**
   * 地区频次：读一次稀疏表、选中时乐观 +1；写失败只回滚本地计数并静默，
   * 绝不弹错、绝不阻塞这一次选择。没选过的地区一律 0 次。
   */
  function createRegionPicks(deps) {
    var hostCall = deps && deps.hostCall;
    var counts = {};

    function countOf(item) {
      var key = item && item.id != null ? String(item.id) : "";
      var value = Number(counts[key]);
      return isFinite(value) && value > 0 ? Math.floor(value) : 0;
    }

    function note(item) {
      var raw = item && item.id;
      if (raw == null || textOf(raw) === "") return;
      var ident = Number(raw);
      if (!isFinite(ident) || ident <= 0 || Math.floor(ident) !== ident) return;
      var key = String(ident);
      var before = countOf({ id: key });
      counts[key] = before + 1;
      var quiet = function () { counts[key] = before; };
      if (typeof hostCall !== "function") { quiet(); return; }
      try {
        hostCall("meta.region_pick", { region_id: ident }).then(function (result) {
          if (result && result.recorded === true) {
            var count = Number(result.pick_count);
            if (isFinite(count) && count > 0) counts[key] = Math.floor(count);
          } else {
            quiet();
          }
        }, quiet);
      } catch (error) {
        quiet();
      }
    }

    /** 读一次全部频次（稀疏表）：晚到也不重排界面，下一次打开候选自然按新次数排。 */
    function load() {
      if (typeof hostCall !== "function") return;
      try {
        hostCall("meta.region_picks", {}).then(function (result) {
          var picks = result && result.picks;
          if (!picks || typeof picks !== "object") return;
          Object.keys(picks).forEach(function (key) {
            var count = Number(picks[key]);
            if (isFinite(count) && count > 0) counts[key] = Math.floor(count);
          });
        }, function () {});
      } catch (error) {
        // 通道没装 / 宿主不在：频次缺席只影响排序，不影响选地区。
      }
    }

    return { countOf: countOf, load: load, note: note };
  }

  global.JzoEditorMetaRank = {
    createRank: createRank,
    createRegionPicks: createRegionPicks,
    namesOf: namesOf,
    rowsToItems: rowsToItems,
    uniqueNames: uniqueNames
  };
})(window);
