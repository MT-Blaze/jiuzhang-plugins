/**
 * ui_meta_combo.js —— 公共元数据的「无箭头模糊搜索」输入框（军令：砸掉原生下拉）。
 *
 * 只认宿主给的一份候选：打字才弹悬浮 ul，点中才填值并记住字典 ID；
 * 字典里没有的词，离开输入框时要么清空、要么爆红报错，绝不留一个说不清来路的词。
 * 组件不碰业务，回调都在 create(options) 里交给 ui_std_name。
 *
 * 2026-12-05 用户拍板：短字典（层级 7 / 类型 11）点一下输入框就全列，打字只做过滤。
 * 2026-12-06：地区三级同一条路（省 36 / 市 334 / 县区 2844，上限 200 + 一行缩小提示）；
 * 空格选中**当前高亮项**（用户 ↑↓ 停在哪就选哪），还没有任何高亮时才落第一个候选；
 * 候选为空时空格 / 失焦都什么都不选。
 *
 * 2026-12-06 第二轮（地区排序）：与学校同一套两档规则——输入与名字 / 拼音 / 首字母
 * 完全相等、或输入是它们的前缀且长度 ≥2 的算 0 档，其余命中算 1 档；档内先按
 * 使用频次降序，频次相同再回到命中分 / 短名 / 拼音 / 编号。没有输入（点开全列表）时
 * 按频次降序、再按拼音升序。只有显式开 rankByPick 的字段（地区三格）走这一套，
 * 别的候选框一行不动。
 */
(function (global) {
  "use strict";

  var SEQ = 0;
  var MAX_MATCHES = 12;
  // 全列（还没打字）时的上限：层级 7 / 类型 11 都要一条不漏地摊开；
  // 过滤态仍守 12 条，避免窄栏里滚成一条长龙。
  var MAX_ALL = 40;

  function moreNote(total, shown) { var left = total - shown; return left > 0 ? "还有 " + left + " 条，继续输入缩小范围" : ""; }
  function text(value) { return String(value == null ? "" : value); }

  function norm(value) {
    return text(value).toLowerCase().replace(/\s+/g, "");
  }

  // 纯字母输入才去比拼音：中文 / 数字混着的查询照旧只比名字。
  // 拼音由后端字典载荷算好（initials / pinyin，学校再多简称两份），前端一个音节都不许现算。
  var LETTERS = /^[a-z]+$/;
  var SPELL_KEYS = ["initials", "pinyin", "short_initials", "short_pinyin"];

  /** 候选项上的拼音串：首字母与全拼、全称与简称，四份都收进来一起比。 */
  function initialsOf(item) {
    if (!item) return [];
    var out = [];
    SPELL_KEYS.forEach(function (key) {
      var value = String(item[key] == null ? "" : item[key]).toLowerCase();
      if (value && out.indexOf(value) < 0) out.push(value);
    });
    return out;
  }

  /** 拼音命中分：前缀（含完全相等）3 分、子串 2 分，不命中 0 分。 */
  function initialsScore(item, needle) {
    if (!LETTERS.test(needle)) return 0;
    var variants = initialsOf(item);
    var best = 0;
    for (var i = 0; i < variants.length; i += 1) {
      var value = variants[i];
      if (value.indexOf(needle) === 0) return 3;
      if (value.indexOf(needle) >= 0) best = Math.max(best, 2);
    }
    return best;
  }

  function create(options) {
    var input = options && options.input;
    if (!input) return null;
    var strict = options.strict !== false;
    var allowFree = Boolean(options.allowFreeText);
    // 考试主体同时吃历史值与学校远程结果：两边同名的，学校那条优先（才认得出学校）。
    var preferRemote = Boolean(options.preferRemote);
    // 点一下全列；上限与「按主键去重」按字段给；空格 / 失焦落第一个只给地区三格开。
    var openOnClick = Boolean(options.openOnClick);
    var maxAll = Math.max(1, Number(options.maxAll) || MAX_ALL);
    var dedupeBy = String(options.dedupeBy || "name");
    var pickFirstOnSpace = Boolean(options.pickFirstOnSpace);
    var autoPickFirstOnBlur = Boolean(options.autoPickFirstOnBlur);
    // 地区三格的「精确优先 + 使用频次」排序：只有显式开了才换次序。
    var rankByPick = Boolean(options.rankByPick);
    var pickCountOf = typeof options.pickCount === "function"
      ? options.pickCount
      : function () { return 0; };
    // 两档排序的实现住在 ui_meta_rank.js（createRank）：本文件只在开了 rankByPick
    // 的字段上调用它，别的候选框一行不动；模块缺席时退回老次序。
    var rank = null;
    if (rankByPick && global.JzoEditorMetaRank) {
      rank = global.JzoEditorMetaRank.createRank({ norm: norm, initialsOf: initialsOf });
    }
    // 列表底部那一行「新建「XXX」」：只有允许手填新值的字段（考试类型）才要它。
    var allowCreate = Boolean(options.allowCreate);
    var seq = ++SEQ;
    // 锁住的输入框（例如还没选省时的「市」）：不接受输入、不弹候选，值一律清空。
    var locked = Boolean(options.locked);
    var items = [];
    var remoteItems = [];
    var matches = [];
    var active = -1;
    var bound = null;
    var open = false;
    var query = "";
    var remoteTimer = 0;
    var remoteSeq = 0;
    var invalidTimer = 0;

    var menu = document.createElement("ul");
    menu.className = "ep-pick-menu";
    menu.id = "epPickMenu" + seq;
    menu.setAttribute("role", "listbox");
    menu.hidden = true;
    document.body.appendChild(menu);

    input.classList.add("ep-pick");
    input.setAttribute("autocomplete", "off");
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", menu.id);

    function close() {
      open = false;
      active = -1;
      menu.hidden = true;
      menu.textContent = "";
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    function position() {
      var rect = input.getBoundingClientRect();
      var margin = 8;
      var spaceBelow = Math.max(0, window.innerHeight - rect.bottom - margin);
      var spaceAbove = Math.max(0, rect.top - margin);
      var below = spaceBelow >= spaceAbove;
      // 菜单高度上限跟着可用空间走：7 条层级 / 11 条类型要能**整块**看见，
      // 而不是被写死的 224px 拦腰截断（「点开只看见六条」就是这么来的）。
      var room = Math.max(160, below ? spaceBelow : spaceAbove);
      var height = Math.min(room, 420);
      menu.style.maxHeight = Math.round(height) + "px";
      var top = below ? rect.bottom + 4 : Math.max(margin, rect.top - height - 4);
      // 宽度与横向位置一起夹进视口：第三格贴右缘，往右铺会把「继续输入缩小范围」挤出屏幕。
      var width = Math.min(Math.max(rect.width, 168), Math.max(120, window.innerWidth - margin * 2));
      var left = Math.min(Math.max(rect.left, margin), window.innerWidth - margin - width);
      menu.style.left = left + "px";
      menu.style.top = Math.round(top) + "px";
      menu.style.width = width + "px";
    }

    function show() {
      open = true;
      menu.hidden = false;
      input.setAttribute("aria-expanded", "true");
      position();
    }

    function allItems() {
      var seen = {};
      var out = [];
      var pool = preferRemote ? remoteItems.concat(items) : items.concat(remoteItems);
      pool.forEach(function (item) {
        if (!item) return;
        // 同名只留一条；地区是同典同级，按主键去重（重名区县是真实的两行）。
        var key = dedupeBy === "id" ? "id:" + text(item.id)
          : (norm(item.name) || ("id:" + text(item.id)));
        if (!key || seen[key]) return;
        seen[key] = true;
        out.push(item);
      });
      return out;
    }

    function scoreOf(item, needle) {
      var name = norm(item.name);
      if (!name) return 0;
      // 中文子串是老师最肯定的输法：名字档永远压过拼音档。
      if (name === needle) return 4;
      if (name.indexOf(needle) === 0) return 3;
      if (name.indexOf(needle) >= 0) return 2;
      var letters = initialsScore(item, needle);
      if (letters) return letters;
      var aliases = Array.isArray(item.aliases) ? item.aliases : [];
      for (var i = 0; i < aliases.length; i += 1) {
        var alias = norm(aliases[i]);
        if (alias && (alias === needle || alias.indexOf(needle) >= 0)) return 1;
      }
      return 0;
    }

    function findExact(value) {
      var needle = norm(value);
      if (!needle) return null;
      var pool = allItems();
      for (var i = 0; i < pool.length; i += 1) {
        if (norm(pool[i].name) === needle) return pool[i];
        var aliases = Array.isArray(pool[i].aliases) ? pool[i].aliases : [];
        for (var j = 0; j < aliases.length; j += 1) {
          if (norm(aliases[j]) === needle) return pool[i];
        }
      }
      return null;
    }

    /** 打了字但字典里没有这一项时，列表底部留一条「新建「XXX」」供老师拍板。 */
    function createItem(needle) {
      if (!allowCreate || !needle || !query) return null;
      if (findExact(query)) return null;
      return { id: "", name: query, hint: "新建", create: true };
    }

    function mergeInto(target, source) {
      if (!Array.isArray(source)) return;
      source.forEach(function (item) {
        if (item && text(item.name)) target.push(item);
      });
    }

    function render() {
      var needle = norm(query);
      // 没打字又不许全列的字段：一个候选都不摊开（长字典靠打字收窄）。
      if (!needle && !openOnClick) { close(); return; }
      var scored = [];
      allItems().forEach(function (item) {
        if (!needle) { scored.push({ item: item, score: 0 }); return; }
        var score = scoreOf(item, needle);
        if (score > 0) scored.push({ item: item, score: score });
      });
      scored.sort(function (a, b) {
        if (rank) {
          // 第一关键字是命中档：冷门的精确命中永远压过常用的模糊命中。
          var tier = rank.tierOf(a.item, needle) - rank.tierOf(b.item, needle);
          if (tier) return tier;
          return rank.compare(a, b, needle, pickCountOf);
        }
        if (b.score !== a.score) return b.score - a.score;
        if (a.item.name.length !== b.item.name.length) {
          return a.item.name.length - b.item.name.length;
        }
        return a.item.name.localeCompare(b.item.name, "zh");
      });
      // 全列上限按字段给（地区 200、层级 / 类型 40），过滤态仍守 12 条。
      var cap = needle ? MAX_MATCHES : maxAll;
      matches = scored.slice(0, cap).map(function (row) { return row.item; });
      var moreText = moreNote(scored.length, matches.length);
      var create = createItem(needle);
      if (create) matches.push(create);
      // 打开时把「当前值」那一行顶成高亮：老师一眼看得出现在挂在哪一档。
      active = matches.length ? 0 : -1;
      var current = findExact(input.value);
      if (current) {
        var at = matches.indexOf(current);
        if (at >= 0) active = at;
      }
      menu.textContent = "";
      if (!matches.length) {
        var empty = document.createElement("li");
        empty.className = "ep-pick-empty";
        empty.textContent = options.emptyText || ("字典里没有「" + query + "」");
        menu.appendChild(empty);
      } else {
        matches.forEach(function (item, index) {
          var row = document.createElement("li");
          row.className = "ep-pick-item";
          row.id = menu.id + "-" + index;
          row.setAttribute("role", "option");
          row.setAttribute("data-active", index === active ? "true" : "false");
          var name = document.createElement("span");
          name.className = "ep-pick-name";
          name.textContent = item.name;
          row.appendChild(name);
          if (item.hint) {
            var hint = document.createElement("span");
            hint.className = "ep-pick-hint";
            hint.textContent = item.hint;
            row.appendChild(hint);
          }
          row.addEventListener("mousedown", function (event) {
            event.preventDefault();
            pick(item);
          });
          menu.appendChild(row);
        });
        if (moreText) {
          var tail = document.createElement("li");
          tail.className = "ep-pick-more";
          tail.setAttribute("role", "presentation");
          tail.textContent = moreText;
          menu.appendChild(tail);
        }
        var current = matches[active];
        if (current) input.setAttribute("aria-activedescendant", menu.id + "-" + active);
      }
      show();
    }

    function move(step) {
      if (!matches.length) return;
      active = (active + step + matches.length) % matches.length;
      var rows = menu.querySelectorAll(".ep-pick-item");
      for (var i = 0; i < rows.length; i += 1) {
        rows[i].setAttribute("data-active", i === active ? "true" : "false");
      }
      if (rows[active]) {
        input.setAttribute("aria-activedescendant", rows[active].id);
        if (rows[active].scrollIntoView) rows[active].scrollIntoView({ block: "nearest" });
      }
    }

    function clearInvalid() {
      window.clearTimeout(invalidTimer);
      input.classList.remove("is-invalid");
      input.removeAttribute("aria-invalid");
      input.removeAttribute("data-pick-error");
    }

    function flagInvalid(message) {
      input.classList.add("is-invalid");
      input.setAttribute("aria-invalid", "true");
      input.setAttribute("data-pick-error", message || "字典里没有这一项");
      input.title = message || "字典里没有这一项，请从候选里选";
      window.clearTimeout(invalidTimer);
      invalidTimer = window.setTimeout(function () {
        if (String(input.value || "").trim()) {
          // 留着红标：老师没改之前，错误一直看得见。
          return;
        }
        clearInvalid();
      }, 1800);
    }

    function notify() {
      if (typeof options.onChange === "function") options.onChange();
    }
    /** 第一个真候选（「新建」那一行只是手填出口，不能替老师拍板）。 */
    function firstPickOf(list) {
      for (var i = 0; i < list.length; i += 1) if (list[i] && !list[i].create) return list[i];
      return null;
    }

    function pick(item, pickOptions) {
      input.value = text(item.name);
      // 「新建」那一行只把老师打的字定下来：字典里没有主键，bound 留空走手填那条路。
      bound = item.create ? null : item;
      clearInvalid();
      // 先还焦点再收菜单，否则 focus 监听会把列表又摊开；失焦自动选中时不还焦点。
      if (!(pickOptions && pickOptions.focus === false)) input.focus();
      close();
      if (typeof options.onPick === "function") options.onPick(item);
      if (typeof options.onAccept === "function") options.onAccept(item, text(item.name));
      notify();
    }

    /** 离开输入框才判词：打得半截不打断，松手那一刻才要一个确定的字典项。 */
    function validate() {
      if (locked) return;
      var raw = text(input.value).trim();
      if (!raw) {
        bound = null;
        clearInvalid();
        notify();
        return;
      }
      var exact = findExact(raw);
      if (exact) {
        bound = exact;
        if (text(exact.name) !== raw) input.value = text(exact.name);
        clearInvalid();
        if (typeof options.onAccept === "function") options.onAccept(exact, raw);
        notify();
        return;
      }
      if (allowFree) {
        bound = null;
        flagInvalid("字典里没有「" + raw + "」，确认后按手填主体记住");
        notify();
        return;
      }
      input.value = "";
      bound = null;
      if (strict) flagInvalid("字典里没有「" + raw + "」，已清空");
      notify();
    }

    function requestRemote(value) {
      if (typeof options.remote !== "function" || !value) return;
      window.clearTimeout(remoteTimer);
      var token = ++remoteSeq;
      remoteTimer = window.setTimeout(function () {
        options.remote(value, function (rows) {
          if (token !== remoteSeq) return;
          remoteItems = [];
          mergeInto(remoteItems, rows);
          if (open) render();
        });
      }, 160);
    }

    input.addEventListener("input", function () {
      if (locked) return;
      query = text(input.value).trim();
      bound = null;
      clearInvalid();
      if (!query) { close(); return; }
      render();
      requestRemote(query);
    });

    input.addEventListener("keydown", function (event) {
      var key = String(event.key || "");
      if (key === "ArrowDown") {
        event.preventDefault();
        if (!open) render();
        else move(1);
        return;
      }
      if (key === "ArrowUp") {
        event.preventDefault();
        if (open) move(-1);
        return;
      }
      if (key === "Enter") {
        if (!open || !matches.length) return;
        event.preventDefault();
        pick(matches[active] || matches[0]);
        return;
      }
      if (key === " " || key === "Spacebar") {
        // 空格 = 选中**当前高亮项**：老师用 ↑↓ 停在哪一行就选哪一行（输入法口径）。
        // 还没有任何高亮（active < 0，例如候选刚清空）时才退化为第一个候选；
        // 列表没开或没有候选时什么都不选（绝不落空值）。
        if (!pickFirstOnSpace || !open) return;
        event.preventDefault();
        var chosen = active >= 0 && matches[active] ? matches[active] : firstPickOf(matches);
        if (chosen) pick(chosen);
        return;
      }
      if (key === "Escape") {
        if (open) {
          event.preventDefault();
          close();
        }
      }
    });

    /** 点一下（或聚焦）就把候选全摊开，当前值那行高亮；不拿框里的旧值当过滤词。 */
    function openWholeList() {
      if (locked || !openOnClick) return;
      if (open) { position(); return; }
      query = "";
      render();
    }

    input.addEventListener("focus", openWholeList);
    input.addEventListener("click", openWholeList);

    input.addEventListener("blur", function () {
      window.setTimeout(function () {
        // 打了半截就点走 / Tab 走：把第一个候选落下来；空框点开全列表再点走不替老师选。
        if (autoPickFirstOnBlur && !locked) {
          var raw = text(input.value).trim();
          var first = raw && !findExact(raw) ? firstPickOf(matches) : null;
          if (first) { pick(first, { focus: false }); return; }
        }
        close();
        validate();
      }, 0);
    });

    window.addEventListener("resize", function () {
      if (open) position();
    });
    window.addEventListener("scroll", function (event) {
      if (!open) return;
      // 列表自己滚动（200 条要滚）不是页面动了：只认列表外的滚动，否则长列表一滚就关。
      var target = event && event.target;
      if (target && (target === menu || (menu.contains && menu.contains(target)))) return;
      close();
    }, true);

    return {
      input: input,
      menu: menu,
      isLocked: function () { return locked; },
      /** 级联的下一级：上游一清空就锁住，锁住时把残值一并抹掉，绝不留半截旧值。 */
      setLocked: function (on) {
        locked = Boolean(on);
        input.disabled = locked;
        input.setAttribute("aria-disabled", locked ? "true" : "false");
        if (locked) {
          input.value = "";
          bound = null;
          clearInvalid();
          close();
        }
      },
      setItems: function (next) {
        items = Array.isArray(next) ? next.slice() : [];
        if (open) render();   // 上游一换，开着的下级菜单当场换成新候选
      },
      setValue: function (name, id) {
        input.value = text(name);
        var hit = findExact(name);
        if (id == null) {
          bound = hit;
        } else if (hit && text(hit.id) === text(id)) {
          bound = hit;
        } else {
          bound = { id: text(id), name: text(name) };
        }
        clearInvalid();
      },
      getValue: function () { return text(input.value).trim(); },
      getItem: function () { return bound || findExact(input.value); },
      refresh: function () { if (open) render(); },
      clear: function () {
        input.value = "";
        bound = null;
        clearInvalid();
        close();
      },
      clearInvalid: clearInvalid,
      close: close,
      validate: validate
    };
  }

  global.JzoEditorMetaCombo = { create: create };
  global.JzoEditorMetaCombo.initialsOf = initialsOf;
  // 字典行转换与两档排序的实现住在 ui_meta_rank.js（550 行红线下的拆分）。
  // 本文件先于它加载，所以这里只留转发函数：调用发生时再取真实实现。
  function throughRank(name, fallback) {
    return function () {
      var rank = global.JzoEditorMetaRank;
      return rank && typeof rank[name] === "function"
        ? rank[name].apply(rank, arguments)
        : fallback;
    };
  }
  global.JzoEditorMetaCombo.rowsToItems = throughRank("rowsToItems", []);
  global.JzoEditorMetaCombo.namesOf = throughRank("namesOf", []);
  global.JzoEditorMetaCombo.uniqueNames = throughRank("uniqueNames", []);
})(window);