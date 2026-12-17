/**
 * ui_q_meta_chips.js —— 题目元数据表里的「知识点」那一格：一串胶囊 + 末尾永远一颗空胶囊。
 *
 * 从 ui_q_meta.js 拆出的同目录兄弟文件（单文件 550 行硬上限，拆法＝同目录兄弟文件，不加层）：
 * 那一份管整张表的排版与单值字段就地改，这一份只管知识点怎么挂、怎么摘、候选从哪来。
 *
 * 口径（2026-12-15 用户定稿）：一级大模块不在本题元数据行显示；知识点一格只显示
 * 二级标签（节，如「集合」）+ 末级知识点胶囊，末尾永远跟一颗空胶囊「+ 知识点」。
 * 旧数据里混入的一级章节节点（math.M01）不回显；末级知识点缺二级标签时按 code 前缀
 * （math.M01.S01.K01 → math.M01.S01）向字典补出二级标签名。
 * 候选懒挂载——点开空胶囊才向字典要候选，一屏二十题不会常驻一整套候选。
 */
(function (global) {
  "use strict";

  var KNOWLEDGE_SEARCH_LIMIT = 8;
  var GHOST_TEXT = "+ 知识点";

  function create(deps) {
    var text = deps.text;
    var el = deps.el;
    var metaFor = deps.metaFor;
    var writeMeta = deps.writeMeta;
    var hostCall = deps.hostCall;
    var pointIdsOf = deps.pointIdsOf;
    var pointNamesOf = deps.pointNamesOf;
    var POINT_LIMIT = deps.POINT_LIMIT;
    var onEdited = deps.onEdited;
    var toast = deps.toast || function () {};
    // 知识点一变，模块要跟着重算：少一个点可能就从「跨模块」变成「唯一」（模块不再显示但仍要存）。
    var onPointsChanged = deps.onPointsChanged || function () {};
    // 候选里带回了 module_codes：交回主子（模块自动带出）先记住，别在这里另存一份。
    var onCandidates = deps.onCandidates || function () {};
    // 整本知识点字典加载器（复用 AI 候选缓存）：用来补二级标签的中文名。
    var loadKnowledge = deps.loadKnowledge || null;
    var knowledgeNames = {};
    var knowledgeState = 0; // 0 未加载 / 1 加载中 / 2 已结束
    var knowledgeWaiters = [];

    var LEVEL_LABELS = { chapter: "一级标签", section: "二级标签", point: "知识点" };

    /** 知识点 code 的层级：math.M01 一级章 / math.M01.S01 二级节 / math.M01.S01.K01 末级知识点。 */
    function levelOf(id) {
      var code = String(id || "");
      if (/\.K\d+$/i.test(code)) return "point";
      if (/\.S\d+$/i.test(code)) return "section";
      if (/\.M\d+$/i.test(code)) return "chapter";
      return "point";
    }

    /** math.M01.S01.K01 → math.M01.S01；认不出返回空串。 */
    function sectionOf(id) {
      var match = /^(.*\.S\d+)\.K\d+$/i.exec(String(id || ""));
      return match ? match[1] : "";
    }

    function loadDictionary(callback) {
      if (knowledgeState === 2) {
        if (callback) callback(false);
        return;
      }
      if (callback) knowledgeWaiters.push(callback);
      if (knowledgeState === 1) return;
      if (typeof loadKnowledge !== "function") {
        knowledgeState = 2;
        flushWaiters(false);
        return;
      }
      knowledgeState = 1;
      Promise.resolve(loadKnowledge()).then(function (rows) {
        (Array.isArray(rows) ? rows : []).forEach(function (row) {
          var code = text(row && (row.code || row.id));
          var name = text(row && row.name);
          if (code && name) knowledgeNames[code] = name;
        });
        knowledgeState = 2;
        flushWaiters(true);
      }, function () {
        knowledgeState = 2;
        flushWaiters(false);
      });
    }

    function flushWaiters(loaded) {
      var list = knowledgeWaiters.slice();
      knowledgeWaiters = [];
      list.forEach(function (callback) {
        try { callback(loaded); } catch (error) { /* 个别格子已卸载就算了 */ }
      });
    }

    /** 只把 has-module .ed-q-meta-chip 摘掉，保留末尾的空胶囊/搜索框。 */
    function removeChips(chips) {
      Array.prototype.slice.call(chips.querySelectorAll(".ed-q-meta-chip"))
        .forEach(function (node) {
          if (node.parentNode) node.parentNode.removeChild(node);
        });
    }

    function buildChip(chips, cell, index, item, entry) {
      var chip = el("span", "ed-q-meta-chip");
      var level = entry.level;
      chip.setAttribute("data-knowledge", entry.id);
      chip.setAttribute("data-level", level);
      if (entry.removable === false) chip.setAttribute("data-derived", "true");
      chip.title = (LEVEL_LABELS[level] || "知识点") + "：" + entry.name
        + (entry.removable === false ? "（由知识点带出）" : "");
      chip.appendChild(el("span", "ed-q-meta-chip-name", entry.name));
      if (entry.removable !== false) {
        var remove = el("button", "ed-q-meta-chip-x", "×");
        remove.type = "button";
        remove.setAttribute("aria-label", "摘除知识点 " + entry.name);
        // mousedown 而不是 click：输入框一失焦候选就没了，click 永远等不到。
        remove.addEventListener("mousedown", function (event) {
          event.preventDefault();
          dropPoint(chips, cell, index, item, entry.id);
        });
        chip.appendChild(remove);
      }
      var tail = chips.querySelector(".ed-q-meta-ghost, .ed-q-meta-search");
      if (tail) chips.insertBefore(chip, tail);
      else chips.appendChild(chip);
      return chip;
    }

    function savePoints(chips, cell, index, item, ids, names, done) {
      if (!writeMeta) { if (done) done(); return; }
      writeMeta(item, {
        knowledge_point_ids: ids.slice(),
        knowledge_names: Object.assign({}, names)
      }).then(function () {
        cell.setAttribute("data-points", String(ids.length));
        if (onEdited) onEdited(index);
        if (done) done();
      }, function () { toast("知识点没写进草稿，稍后再试", "error"); });
    }

    /**
     * 展示清单：隐藏一级章节点；只显示二级标签 + 末级知识点，二级排前。
     * 末级知识点没有对应二级标签时按 code 前缀补一颗「只显示不可摘」的二级胶囊。
     */
    function buildDisplayList(ids, names) {
      var sections = [];
      var sectionMap = {};
      var points = [];
      var chapters = [];
      var chapterMap = {};
      var missingName = false;

      function addChapter(code, explicit) {
        if (!code || chapterMap[code]) return;
        var name = text(names[code] || knowledgeNames[code] || code);
        var entry = { id: code, level: "chapter", name: name, removable: !!explicit };
        chapterMap[code] = entry;
        chapters.push(entry);
      }

      function addSection(code, explicit) {
        if (!code) return;
        if (sectionMap[code]) {
          if (explicit) sectionMap[code].removable = true;
          return;
        }
        var name = text(names[code] || knowledgeNames[code]);
        var entry = { id: code, level: "section", name: name, removable: !!explicit };
        sectionMap[code] = entry;
        sections.push(entry);
      }

      ids.forEach(function (id) {
        var level = levelOf(id);
        if (level === "chapter") {
          addChapter(id, true);
          return;
        }
        if (level === "section") {
          addSection(id, true);
          return;
        }
        points.push({
          id: id,
          level: "point",
          name: text(names[id] || knowledgeNames[id] || id),
          removable: true
        });
        var parent = sectionOf(id);
        if (parent) addSection(parent, false);
      });
      sections.forEach(function (entry) {
        if (!entry.name) {
          missingName = true;
          if (entry.removable) entry.name = entry.id;
        }
      });
      var items = sections.concat(points).filter(function (entry) {
        return !(entry.level === "section" && !entry.name);
      });
      // 没有二级标签/末级知识点时，才回退显示一级标签（如数学.M01「集合与常用逻辑用语」）。
      if (!items.length && chapters.length) items = chapters;
      return { items: items, missingName: missingName };
    }

    function drawEntries(chips, cell, index, item, ids, names) {
      removeChips(chips);
      var display = buildDisplayList(ids, names);
      display.items.forEach(function (entry) {
        buildChip(chips, cell, index, item, entry);
      });
      cell.setAttribute("data-points", String(ids.filter(function (id) {
        return levelOf(id) !== "chapter";
      }).length));
      if (display.missingName && knowledgeState < 2) {
        loadDictionary(function () { paintKnowledge(chips, cell, index, item); });
      }
      return display;
    }

    function dropPoint(chips, cell, index, item, id) {
      var meta = metaFor(item, {});
      var ids = pointIdsOf(meta).filter(function (each) {
        return each !== id && levelOf(each) !== "chapter";
      });
      var names = pointNamesOf(meta);
      delete names[id];
      Object.keys(names).forEach(function (key) {
        if (levelOf(key) === "chapter") delete names[key];
      });
      // 空胶囊必须留在最后一位：删掉一个，尾巴那颗还在。
      drawEntries(chips, cell, index, item, ids, names);
      savePoints(chips, cell, index, item, ids, names, null);
      // 知识点变了，模块要跟着重算：少一个点可能就从「跨模块」变成「唯一」。
      onPointsChanged(item, index);
    }

    function addPoint(chips, cell, index, item, input, id, name) {
      var meta = metaFor(item, {});
      var ids = pointIdsOf(meta).filter(function (each) {
        return levelOf(each) !== "chapter";
      });
      var names = pointNamesOf(meta);
      if (!id || ids.indexOf(id) >= 0) return;
      if (ids.length >= POINT_LIMIT) {
        toast("知识点最多挂 " + POINT_LIMIT + " 个，先摘掉一个", "warn");
        return;
      }
      ids.push(id);
      names[id] = name || id;
      drawEntries(chips, cell, index, item, ids, names);
      if (input) { input.value = ""; try { input.focus(); } catch (error) { /* 抢不到焦点就算了 */ } }
      savePoints(chips, cell, index, item, ids, names, null);
      // 录题面板的「自动带出」就在这里发生：选完知识点立刻按模块桥表算一次。
      onPointsChanged(item, index);
    }

    function closeKnowledge(chips, cell, index, item) {
      var input = chips.querySelector(".ed-q-meta-search");
      if (input && input.parentNode) input.parentNode.removeChild(input);
      if (!chips.querySelector(".ed-q-meta-ghost")) appendGhost(chips, cell, index, item);
    }

    function appendGhost(chips, cell, index, item) {
      var ghost = el("button", "ed-q-meta-ghost", GHOST_TEXT);
      ghost.type = "button";
      ghost.setAttribute("data-act", "add-knowledge");
      ghost.setAttribute("aria-label", "添加知识点");
      ghost.title = "点一下搜知识点；候选只在点开时才向字典要";
      ghost.addEventListener("click", function () {
        openKnowledge(chips, cell, index, item);
      });
      chips.appendChild(ghost);
      return ghost;
    }

    /** 点空胶囊才造输入框与候选列表：候选懒挂载，一屏二十题也不发请求。 */
    function openKnowledge(chips, cell, index, item) {
      if (chips.querySelector(".ed-q-meta-search")) return;
      var ghost = chips.querySelector(".ed-q-meta-ghost");
      if (ghost) ghost.setAttribute("hidden", "true");
      var input = document.createElement("input");
      input.className = "ed-q-meta-search";
      input.type = "text";
      input.maxLength = 24;
      input.setAttribute("autocomplete", "off");
      input.setAttribute("placeholder", "搜知识点");
      input.setAttribute("aria-label", "搜索并挂载知识点");
      chips.appendChild(input);
      input.focus();
      if (global.JzoEditorMetaCombo) {
        global.JzoEditorMetaCombo.create({
          input: input,
          strict: true,
          emptyText: "知识点字典里没有这一条",
          remote: function (query, done) {
            hostCall("bank.engine_knowledge", { q: query, limit: KNOWLEDGE_SEARCH_LIMIT })
              .then(function (result) {
                var rows = (result && Array.isArray(result.items)) ? result.items : [];
                // 候选里带回了 module_codes：先记下来，选中的那一刻就能算出模块。
                onCandidates(rows);
                // 有二级标签候选时不把一级大模块（math.M01）摆给老师选；
                // 整批都是一级标签时才回退保留，作为「没有二级才填一级」的兜底。
                var secondary = rows.filter(function (row) {
                  var code = text(row && (row.code || row.id));
                  return !/\.M\d+$/i.test(code);
                });
                var preferred = secondary.length ? secondary : rows;
                done(preferred.map(function (row) {
                  // v24：拼音两列原样透传，候选框的 initialsScore 才认得「hs」这种首字母。
                  return {
                    id: text(row && row.id), name: text(row && row.name),
                    hint: text(row && row.path),
                    initials: text(row && row.initials),
                    pinyin: text(row && row.pinyin)
                  };
                }));
              }, function () { done([]); });
          },
          onPick: function (picked) {
            addPoint(chips, cell, index, item, input, text(picked && picked.id), text(picked && picked.name));
          }
        });
      }
      input.addEventListener("keydown", function (event) {
        if (String(event.key || "") !== "Escape") return;
        event.preventDefault();
        input.value = "";
        closeKnowledge(chips, cell, index, item);
      });
      input.addEventListener("blur", function () {
        window.setTimeout(function () {
          if (document.activeElement === input) return;
          closeKnowledge(chips, cell, index, item);
        }, 200);
      });
    }

    /** 知识点一格：直接画二级标签 + 末级知识点胶囊，尾巴永远一颗空胶囊。 */
    function paintKnowledge(chips, cell, index, item) {
      var meta = metaFor ? metaFor(item, {}) : {};
      var ids = pointIdsOf(meta);
      var names = pointNamesOf(meta);
      chips.textContent = "";
      appendGhost(chips, cell, index, item);
      drawEntries(chips, cell, index, item, ids, names);
      // 老草稿 / 已入库题回显时模块可能还是空的：延后一拍补算，别在渲染里发请求。
      if (ids.length) {
        window.setTimeout(function () { onPointsChanged(item, index); }, 300);
      }
    }

    return {
      paintKnowledge: paintKnowledge
    };
  }

  global.JzoEditorQMetaChips = { create: create };
})(window);
