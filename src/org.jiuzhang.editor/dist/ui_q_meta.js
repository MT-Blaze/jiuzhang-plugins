/**
 * ui_q_meta.js —— 渲染栏每道题顶部那张「题目元数据表」：就地编辑、吸顶跟随。
 *
 * 2026-12-04 用户定稿：题目级元数据（题号 / 题型 / 难度 / 模块 / 知识点）从右侧辅助栏搬进题块，
 * 表格吸在题块顶部，滚到下一题自然让位；辅助栏只留批次公共元数据。
 * 问法与小问序号（共几问 / 第几问）已整列删除——知识点一律挂在题目级。
 *
 * 展示一律是胶囊：有值显值（题号显示成「第 2 题」），没值把字段名灰着当提示；
 * 知识点是「每个知识点一颗胶囊 + 末尾永远跟一颗空胶囊『+ 知识点』」。
 * 候选懒挂载：点开某一格才造控件/下拉，一屏二十题不会常驻一整套候选。
 *
 * 数据只有一条链：metaFor（读宿主代持的元数据草稿）→ 写回 panel.meta → draft.save；
 * 不新造存储、不跨帧同步——画布与辅助栏是两个沙箱帧，谁也看不见谁的 DOM。
 *
 * 模块来源（v20）：选中知识点后由引擎的「知识点 → 模块」桥表自动带出——
 * 只有全部知识点唯一指向同一个模块才带，跨模块或没有模块一律留空让老师选；
 * 老师手改一次就记 manual，之后不再被知识点覆盖（界面上标「自动带出 / 手动指定」）。
 */
(function (global) {
  "use strict";

  var KNOWLEDGE_SEARCH_LIMIT = 8;
  var GHOST_TEXT = "+ 知识点";

  function text(value) { return String(value == null ? "" : value); }

  function create(deps) {
    var coreState = deps.coreState;
    var TYPE_VALUES = coreState.TYPE_VALUES;
    var TYPE_LABELS = coreState.TYPE_LABELS;
    var DIFFICULTY_VALUES = coreState.DIFFICULTY_VALUES;
    var DIFFICULTY_LABELS = coreState.DIFFICULTY_LABELS;
    var POINT_LIMIT = coreState.POINT_LIMIT;
    var MODULE_FALLBACK = coreState.MODULE_FALLBACK;
    var el = deps.el;
    var metaFor = deps.metaFor;
    var writeMeta = deps.writeMeta;
    var hostCall = deps.hostCall;
    var onEdited = deps.onEdited;
    var publish = deps.publish;
    var pluginId = deps.pluginId || "";
    var toast = deps.toast || function () {};

    // 模块来源只认两个值：auto（知识点自动带出）/ manual（老师手改）。
    var MODULE_SOURCE_LABELS = { auto: "自动带出", manual: "手动指定" };
    // 知识点 code → 已挂模块 code 数组：引擎搜索一次记住，之后本页不再问。
    var moduleCache = {};
    var modulePending = {};

    // 五个字段（定稿）：题号 / 题型 / 难度 / 模块 / 知识点。
    // kind 决定点开时造哪种控件（text 文本框 / pick 下拉 / knowledge 胶囊串）。
    var FIELDS = [
      { key: "question_no", label: "题号", kind: "text", max: 20, numbered: true },
      { key: "type", label: "题型", kind: "pick" },
      { key: "difficulty", label: "难度", kind: "pick" },
      { key: "module_code", label: "模块", kind: "pick" },
      { key: "knowledge", label: "知识点", kind: "knowledge" }
    ];

    function moduleRows() {
      var rows = typeof deps.modules === "function" ? deps.modules() : null;
      if (!Array.isArray(rows) || !rows.length) rows = MODULE_FALLBACK;
      return (rows || []).map(function (row) {
        return { code: text(row && row.code), name: text(row && (row.name || row.code)) };
      }).filter(function (row) { return row.code; });
    }

    function moduleName(code) {
      var rows = moduleRows();
      for (var index = 0; index < rows.length; index += 1) {
        if (rows[index].code === code) return rows[index].name;
      }
      return code;
    }

    /** 知识点只存 code + 中文名映射（与辅助栏胶囊同一形状）。 */
    function pointIdsOf(meta) {
      var raw = meta && Array.isArray(meta.knowledge_point_ids) ? meta.knowledge_point_ids : [];
      return raw.map(text).filter(Boolean).slice(0, POINT_LIMIT);
    }

    function pointNamesOf(meta) {
      var raw = meta && meta.knowledge_names && typeof meta.knowledge_names === "object"
        ? meta.knowledge_names : {};
      var out = {};
      Object.keys(raw).forEach(function (key) { out[key] = text(raw[key]); });
      return out;
    }

    // ---------- 模块来源：知识点自动带出 / 老师手动指定（v20） ----------

    /** 引擎的搜索结果里带了 module_codes：顺手记住，本页不再为同一个点回查。 */
    function rememberModules(rows) {
      (Array.isArray(rows) ? rows : []).forEach(function (row) {
        var code = text(row && row.id);
        if (!code) return;
        var codes = Array.isArray(row.module_codes) ? row.module_codes : [];
        moduleCache[code] = codes.map(text).filter(Boolean);
      });
    }

    /** 单点查模块：先吃候选里带回来的，没赶上再按名称回查一次引擎字典。 */
    function lookupModules(code, name) {
      if (moduleCache[code]) return Promise.resolve(moduleCache[code]);
      if (modulePending[code]) return modulePending[code];
      modulePending[code] = hostCall("bank.engine_knowledge", {
        q: text(name || code).slice(0, 100), limit: 20
      }).then(function (result) {
        rememberModules(result && result.items);
        delete modulePending[code];
        return moduleCache[code] || [];
      }, function () {
        delete modulePending[code];
        return [];
      });
      return modulePending[code];
    }

    /** 全部知识点唯一指向同一个模块才返回它；跨模块 / 有点没模块一律返回空串。 */
    function commonModuleCode(ids, names) {
      if (!ids.length) return Promise.resolve("");
      return Promise.all(ids.map(function (id) {
        return lookupModules(id, names[id]);
      })).then(function (lists) {
        if (lists.some(function (list) { return !list.length; })) return "";
        var common = lists[0].slice();
        lists.slice(1).forEach(function (list) {
          common = common.filter(function (code) { return list.indexOf(code) >= 0; });
        });
        return common.length === 1 ? common[0] : "";
      });
    }

    /** 只重画模块那一格：自动带出发生在异步回话之后，胶囊得当场换成新值。 */
    function repaintModuleCell(index, item) {
      var cell = document.querySelector(
        '.ed-q-meta[data-index="' + index + '"] .ed-q-meta-cell[data-field="module_code"]');
      // 老师正在手改这一格时不回灌，别把下拉拆掉。
      if (!cell || cell.getAttribute("data-editing") === "true") return;
      var button = cell.querySelector(".ed-q-meta-v");
      if (!button) return;
      var field = null;
      FIELDS.forEach(function (each) {
        if (each.key === "module_code") field = each;
      });
      if (field) paintButton(button, field, metaFor ? metaFor(item, {}) : {}, item);
    }

    /**
     * 按当前知识点重算模块并写回草稿。
     * 只在「没手改过」且「现在没有模块」或「来源本来就是 auto」时动手：
     * 老草稿里已有模块却没有来源标记的，一律当老师手动设的，绝不覆盖。
     */
    function applyAutoModule(item, index) {
      var meta = metaFor ? metaFor(item, {}) : {};
      var source = text(meta.module_source);
      if (source === "manual") return;
      var current = text(meta.module_code);
      if (current && source !== "auto") return;
      var ids = pointIdsOf(meta);
      if (!ids.length) return;
      commonModuleCode(ids, pointNamesOf(meta)).then(function (code) {
        var latest = metaFor ? metaFor(item, {}) : {};
        if (text(latest.module_source) === "manual") return;
        if (text(latest.module_code) !== current) return;
        if (code === current) return;
        if (!writeMeta) return;
        writeMeta(item, {
          module_code: code,
          module_source: code ? "auto" : ""
        }).then(function () {
          repaintModuleCell(index, item);
          if (onEdited) onEdited(index);
        }, function () { /* 写不进草稿就算了：保存时后端还会按同一规则再派生一次 */ });
      });
    }

    /** 胶囊上显示什么：有值就是值本身，没值返回空串（由字段名当占位）。 */
    function displayOf(field, meta, item) {
      var data = meta || {};
      if (field.key === "type") return TYPE_LABELS[data.type] || TYPE_LABELS[item && item.type] || "";
      if (field.key === "difficulty") {
        var code = text(data.difficulty);
        return code ? (DIFFICULTY_LABELS[code] || code) : "";
      }
      if (field.key === "module_code") {
        var moduleCode = text(data.module_code);
        if (!moduleCode) return "";
        var source = MODULE_SOURCE_LABELS[text(data.module_source)];
        return moduleName(moduleCode) + (source ? " · " + source : "");
      }
      var value = text(data[field.key]).trim();
      if (!value) return "";
      // 题号是原卷题号，读给老师听要成「第 2 题」，不能只留一个裸数字。
      return field.numbered ? "第 " + value + " 题" : value;
    }

    /** 胶囊：有值显值；没值把字段名灰着当提示——绝不画「字段名：值」那种键值对。 */
    function paintButton(button, field, meta, item) {
      var shown = displayOf(field, meta, item);
      var empty = !shown;
      button.textContent = empty ? field.label : shown;
      button.setAttribute("data-empty", empty ? "true" : "false");
      button.title = empty
        ? field.label + "未填，点一下填写"
        : field.label + "：" + shown + "（点一下就地改）";
      button.setAttribute("aria-label", empty
        ? field.label + "未填，点击填写"
        : field.label + "：" + shown + "，点击修改");
      // 模块这颗胶囊额外标出来源：自动带出 / 手动指定（v20），样式与文案都靠它。
      if (field.key === "module_code") {
        var moduleSource = text((meta || {}).module_source);
        if (moduleSource) button.setAttribute("data-module-source", moduleSource);
        else button.removeAttribute("data-module-source");
      }
    }

    // ---------- 知识点：一题一组胶囊，尾巴永远跟一颗空胶囊 ----------

    function buildChip(chips, cell, index, item, id, name) {
      var chip = el("span", "ed-q-meta-chip");
      chip.setAttribute("data-knowledge", id);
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
      applyAutoModule(item, index);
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
      applyAutoModule(item, index);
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
                rememberModules(rows);
                done(rows.map(function (row) {
                  return {
                    id: text(row && row.id), name: text(row && row.name),
                    hint: text(row && row.path)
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
        window.setTimeout(function () { applyAutoModule(item, index); }, 300);
      }
    }

    // ---------- 单值字段：点胶囊 → 就地变控件 ----------

    function beginCell(cell, field, index, item) {
      if (cell.getAttribute("data-editing") === "true") return null;
      cell.setAttribute("data-editing", "true");
      var button = cell.querySelector(".ed-q-meta-v");
      if (button) button.setAttribute("hidden", "true");
      return button;
    }

    function endCell(cell, button) {
      var editor = cell.querySelector(".ed-q-meta-editor");
      if (editor && editor.parentNode) editor.parentNode.removeChild(editor);
      cell.removeAttribute("data-editing");
      if (button) button.removeAttribute("hidden");
    }

    function repaint(cell, field, meta, item) {
      var button = cell.querySelector(".ed-q-meta-v");
      if (button) paintButton(button, field, meta, item);
    }

    /**
     * 一次改动的唯一出口：先规整值，再落草稿。
     * 失败（不是数字、字典里没有）只回一句人话并把格子还原——绝不写半截值。
     */
    function commit(cell, field, index, item, raw) {
      var patch = {};
      var value = text(raw).trim();
      if (field.kind === "pick") {
        if (field.key === "type") {
          patch.type = TYPE_VALUES.indexOf(value) >= 0 ? value : "";
        } else if (field.key === "difficulty") {
          var known = DIFFICULTY_VALUES.indexOf(value) >= 0;
          if (value && !known) {
            toast("难度只认字典里的档位", "error");
            return false;
          }
          patch.difficulty = known ? value : "";
        } else {
          // 老师亲手选的模块记 manual：之后知识点再怎么变也不许覆盖它。
          patch.module_code = value.slice(0, 64);
          patch.module_source = value ? "manual" : "";
        }
      } else {
        patch[field.key] = value.slice(0, field.max || 64);
      }
      repaint(cell, field, metaFor(item, patch), item);
      if (writeMeta) {
        writeMeta(item, patch).then(function () {
          if (onEdited) onEdited(index);
        }, function () {
          toast("元数据没写进草稿，稍后再试", "error");
        });
      }
      return true;
    }

    function buildInput(cell, field, meta) {
      var input = document.createElement("input");
      input.className = "ed-q-meta-editor ed-q-meta-input";
      input.type = "text";
      input.setAttribute("autocomplete", "off");
      input.setAttribute("spellcheck", "false");
      input.setAttribute("aria-label", field.label);
      if (field.max) input.maxLength = field.max;
      input.value = text(meta[field.key]).trim();
      cell.appendChild(input);
      return input;
    }

    function buildSelect(cell, field, meta) {
      var select = document.createElement("select");
      select.className = "ed-q-meta-editor ed-q-meta-select";
      select.setAttribute("aria-label", field.label);
      var options;
      if (field.key === "type") {
        options = TYPE_VALUES.map(function (code) { return { value: code, label: TYPE_LABELS[code] || code }; });
      } else if (field.key === "difficulty") {
        options = DIFFICULTY_VALUES.map(function (code) { return { value: code, label: DIFFICULTY_LABELS[code] || code }; });
      } else {
        options = moduleRows().map(function (row) { return { value: row.code, label: row.name }; });
      }
      var blank = document.createElement("option");
      blank.value = "";
      blank.textContent = "—";
      select.appendChild(blank);
      options.forEach(function (option) {
        var node = document.createElement("option");
        node.value = option.value;
        node.textContent = option.label;
        select.appendChild(node);
      });
      select.value = text(meta[field.key]);
      cell.appendChild(select);
      return select;
    }

    function beginEdit(cell, field, index, item) {
      var button = beginCell(cell, field, index, item);
      if (button === null) return;
      var meta = metaFor ? metaFor(item, {}) : {};
      var close = function () {
        endCell(cell, button);
        repaint(cell, field, metaFor ? metaFor(item, {}) : meta, item);
      };
      if (field.kind === "pick") {
        var select = buildSelect(cell, field, meta);
        select.addEventListener("change", function () {
          var ok = commit(cell, field, index, item, select.value);
          endCell(cell, button);
          if (!ok) repaint(cell, field, metaFor(item, {}), item);
        });
        select.addEventListener("blur", function () {
          window.setTimeout(function () { endCell(cell, button); }, 120);
        });
        select.addEventListener("keydown", function (event) {
          if (String(event.key || "") === "Escape") { event.preventDefault(); close(); }
        });
        select.focus();
        return;
      }
      var input = buildInput(cell, field, meta);
      var cancelled = false;
      input.addEventListener("keydown", function (event) {
        var key = String(event.key || "");
        if (key === "Enter") { event.preventDefault(); input.blur(); }
        if (key === "Escape") { event.preventDefault(); cancelled = true; input.blur(); }
      });
      input.addEventListener("blur", function () {
        endCell(cell, button);
        if (cancelled || input.value === text(meta[field.key]).trim()) {
          repaint(cell, field, metaFor(item, {}), item);
          return;
        }
        if (!commit(cell, field, index, item, input.value)) {
          repaint(cell, field, metaFor(item, {}), item);
        }
      });
      input.focus();
      if (input.select) input.select();
    }

    // ---------- 单题两钮：保存 / 删除（写库与二次确认都在辅助栏） ----------

    /**
     * 画布 → 辅助栏：这一题要保存 / 要删。
     * 走既有的 editor.batch_review 主题（from=canvas 分头），不另开新主题；
     * 写库、二次确认与话术都留在辅助栏那一帧——它才有弹窗与状态区。
     */
    function request(action, index, extra) {
      var items = coreState.state.items || [];
      var item = items[index];
      if (!item || !publish) return;
      // 先把这一题切成当前题并立刻同步选区：辅助栏的写库动作认的是「当前题」，
      // 否则在别的题上点【保存】会被当成串行而拒办。
      if (typeof deps.activate === "function") deps.activate(index);
      var payload = {
        pluginId: pluginId,
        from: "canvas",
        action: action,
        index: index,
        key: text(item.key),
        pending_id: text(item.pendingId),
        batch_id: text(item.batchId || coreState.state.batchId)
      };
      if (extra && typeof extra === "object") {
        Object.keys(extra).forEach(function (name) { payload[name] = extra[name]; });
      }
      publish("editor.batch_review", payload);
    }

    function buildActions(index, item) {
      var box = el("div", "ed-q-meta-acts");
      if (typeof deps.onAiIdentify === "function") {
        var ai = el("span", "ed-q-meta-ais");
        [
          ["ocr", "AI识题", "识别结果整题替换当前正文，并静默存入待审池；有人工修改时会先问"],
          ["solve", "AI解析", "只补答案与解析，题干与选项原样保留；完成后静默存入待审池"]
        ].forEach(function (spec) {
          var button = el("button", "ed-q-meta-ai", spec[1]);
          button.type = "button";
          button.setAttribute("data-index", String(index));
          button.setAttribute("data-mode", spec[0]);
          button.setAttribute("aria-label", spec[1] + " · 第 " + (index + 1) + " 题");
          button.setAttribute("title", spec[2]);
          ai.appendChild(button);
        });
        box.appendChild(ai);
      }
      var save = el("button", "ed-q-meta-act", "保存");
      save.type = "button";
      save.setAttribute("data-act", "approve");
      save.setAttribute("data-index", String(index));
      save.setAttribute("title", "把当前这一题存进主库");
      save.addEventListener("click", function () {
        request("approve_one", index, { meta: metaFor ? metaFor(item, {}) : {} });
      });
      box.appendChild(save);
      var remove = el("button", "ed-q-meta-act is-danger", "删除");
      remove.type = "button";
      remove.setAttribute("data-act", "delete");
      remove.setAttribute("data-index", String(index));
      remove.setAttribute("title", "把这一题从待审核池删掉，删前会再问一次");
      remove.addEventListener("click", function () {
        request("delete_one", index, null);
      });
      box.appendChild(remove);
      return box;
    }

    /**
     * 一道题的元数据表。整张表吸在题块顶部（CSS 的 .ed-q-meta 是 sticky）：
     * 滚到下一题时它自然让位，超出渲染栏顶部就吸附住。
     */
    function render(item, index, parsed, meta, total) {
      var data = meta || (metaFor ? metaFor(item, {}) : {});
      var wrap = el("div", "ed-q-meta");
      wrap.setAttribute("data-index", String(index));
      wrap.setAttribute("data-total", String(total || 0));
      wrap.setAttribute("data-q-meta", "table");
      wrap.setAttribute("role", "group");
      wrap.setAttribute("aria-label",
        "第 " + (index + 1) + " 题元数据：" + FIELDS.map(function (field) {
          return field.label;
        }).join(" / ") + "（点胶囊就地改）");
      var grid = el("div", "ed-q-meta-grid");
      FIELDS.forEach(function (field) {
        var cell = el("span", "ed-q-meta-cell");
        cell.setAttribute("data-field", field.key);
        if (field.kind === "knowledge") {
          var chips = el("span", "ed-q-meta-chips");
          cell.appendChild(chips);
          grid.appendChild(cell);
          paintKnowledge(chips, cell, index, item);
          return;
        }
        var button = el("button", "ed-q-meta-v");
        button.type = "button";
        paintButton(button, field, data, item);
        button.addEventListener("click", function () { beginEdit(cell, field, index, item); });
        cell.appendChild(button);
        grid.appendChild(cell);
      });
      wrap.appendChild(grid);
      wrap.appendChild(buildActions(index, item));
      return wrap;
    }

    return {
      render: render,
      // 探针与别的模块共用同一份字段名单，不另抄一遍。
      fields: FIELDS.map(function (field) { return field.key; })
    };
  }

  global.JzoEditorQMeta = { create: create };
})(window);
