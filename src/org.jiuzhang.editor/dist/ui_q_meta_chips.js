/**
 * ui_q_meta_chips.js —— 题目元数据表里的「知识点」那一格：一串胶囊 + 末尾永远一颗空胶囊。
 *
 * 从 ui_q_meta.js 拆出的同目录兄弟文件（单文件 550 行硬上限，拆法＝同目录兄弟文件，不加层）：
 * 那一份管整张表的排版与单值字段就地改，这一份只管知识点怎么挂、怎么摘、候选从哪来。
 *
 * 口径不变（2026-12-04 定稿）：有值一颗胶囊一个知识点，末尾永远跟一颗空胶囊「+ 知识点」；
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
    // 知识点一变，模块要跟着重算：少一个点可能就从「跨模块」变成「唯一」。
    var onPointsChanged = deps.onPointsChanged || function () {};
    // 候选里带回了 module_codes：交回主子（模块自动带出）先记住，别在这里另存一份。
    var onCandidates = deps.onCandidates || function () {};

    var LEVEL_LABELS = { chapter: "章", section: "节", point: "知识点" };

    /** 知识点 code 的层级：math.M01 章 / math.M01.S01 节 / math.M01.S01.K01 末级知识点。 */
    function levelOf(id) {
      var code = String(id || "");
      if (/\.K\d+$/i.test(code)) return "point";
      if (/\.S\d+$/i.test(code)) return "section";
      if (/\.M\d+$/i.test(code)) return "chapter";
      return "point";
    }

    function buildChip(chips, cell, index, item, id, name) {
      var chip = el("span", "ed-q-meta-chip");
      var level = levelOf(id);
      chip.setAttribute("data-knowledge", id);
      chip.setAttribute("data-level", level);
      chip.title = (LEVEL_LABELS[level] || "知识点") + "：" + (name || id);
      chip.appendChild(el("span", "ed-q-meta-chip-name", name || id));
      var remove = el("button", "ed-q-meta-chip-x", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", "摘除知识点 " + (name || id));
      // mousedown 而不是 click：输入框一失焦候选就没了，click 永远等不到。
      remove.addEventListener("mousedown", function (event) {
        event.preventDefault();
        dropPoint(chips, cell, index, item, id);
      });
      chip.appendChild(remove);
      chips.insertBefore(chip, chips.lastChild);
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

    function dropPoint(chips, cell, index, item, id) {
      var meta = metaFor(item, {});
      var ids = pointIdsOf(meta).filter(function (each) { return each !== id; });
      var names = pointNamesOf(meta);
      delete names[id];
      var chip = chips.querySelector('.ed-q-meta-chip[data-knowledge="' + id + '"]');
      if (chip && chip.parentNode) chip.parentNode.removeChild(chip);
      // 空胶囊必须留在最后一位：删掉一个，尾巴那颗还在。
      savePoints(chips, cell, index, item, ids, names, null);
      // 知识点变了，模块要跟着重算：少一个点可能就从「跨模块」变成「唯一」。
      onPointsChanged(item, index);
    }

    function addPoint(chips, cell, index, item, input, id, name) {
      var meta = metaFor(item, {});
      var ids = pointIdsOf(meta);
      var names = pointNamesOf(meta);
      if (!id || ids.indexOf(id) >= 0) return;
      if (ids.length >= POINT_LIMIT) {
        toast("知识点最多挂 " + POINT_LIMIT + " 个，先摘掉一个", "warn");
        return;
      }
      ids.push(id);
      names[id] = name || id;
      buildChip(chips, cell, index, item, id, name || id);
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
                done(rows.map(function (row) {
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

    /** 知识点一格：已有胶囊逐个画，尾巴永远一颗空胶囊（定稿口径）。 */
    function paintKnowledge(chips, cell, index, item) {
      var meta = metaFor ? metaFor(item, {}) : {};
      var ids = pointIdsOf(meta);
      var names = pointNamesOf(meta);
      chips.textContent = "";
      ids.forEach(function (id) { buildChip(chips, cell, index, item, id, names[id] || id); });
      appendGhost(chips, cell, index, item);
      cell.setAttribute("data-points", String(ids.length));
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
