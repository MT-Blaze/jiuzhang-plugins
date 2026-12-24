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
 * 知识点那一格（胶囊串）住在同目录兄弟文件 ui_q_meta_chips.js：表只管排版与单值字段。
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

    // 模块来源只认三个值：auto（知识点自动带出）/ manual（老师手改）/ ai（AI 识别给出）。
    var MODULE_SOURCE_LABELS = { auto: "自动带出", manual: "手动指定", ai: "AI识别" };
    // 知识点 code → 已挂模块 code 数组：引擎搜索一次记住，之后本页不再问。
    var moduleCache = {};
    var modulePending = {};

    // 行内显示字段（2026-12-17 用户定稿）：左侧固定「题号 / 题型 / 难度」，
    // 中间优先显示「模块」再排「知识点」；右侧只留 保存 / 删除
    // （AI识题 / 截图解析 / AI解析 已搬到源码卡片工具栏 src_card_tools.js，全页只留一处入口）。
    // 中间放不下时换到第二行浮在题图上，不把这一行撑高（高度在 CSS 里写死）。
    // kind 决定点开时造哪种控件（text 文本框 / pick 下拉 / knowledge 胶囊串）。
    var FIELDS = [
      { key: "question_no", label: "题号", kind: "text", max: 20, numbered: true },
      { key: "type", label: "题型", kind: "pick" },
      { key: "difficulty", label: "难度", kind: "pick" },
      { key: "module_code", label: "模块", kind: "pick" },
      { key: "knowledge", label: "知识点", kind: "knowledge" }
    ];
    var LEFT_FIELDS = { question_no: true, type: true, difficulty: true };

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
      // AI 认出的模块与老师手选同级保护，不随知识点自动重算被改掉。
      if (source === "manual" || source === "ai") return;
      var current = text(meta.module_code);
      if (current && source !== "auto") return;
      var ids = pointIdsOf(meta);
      if (!ids.length) return;
      commonModuleCode(ids, pointNamesOf(meta)).then(function (code) {
        var latest = metaFor ? metaFor(item, {}) : {};
        var latestSource = text(latest.module_source);
        if (latestSource === "manual" || latestSource === "ai") return;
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

    // ---------- 知识点：胶囊串住在兄弟文件 ui_q_meta_chips.js ----------

    // 挂载、摘除、候选懒挂载都由它管；表这边只把「写回草稿」与「模块重算」递过去。
    var knowledge = global.JzoEditorQMetaChips.create({
      text: text,
      el: el,
      metaFor: metaFor,
      writeMeta: writeMeta,
      hostCall: hostCall,
      pointIdsOf: pointIdsOf,
      pointNamesOf: pointNamesOf,
      POINT_LIMIT: POINT_LIMIT,
      onEdited: onEdited,
      toast: toast,
      onPointsChanged: applyAutoModule,
      onCandidates: rememberModules,
      loadKnowledge: deps.loadKnowledge
    });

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

    /** 下拉候选：题型 / 难度 / 模块（模块字段已不显示，保留兼容分支）。 */
    function pickOptions(field) {
      var options;
      if (field.key === "type") {
        options = TYPE_VALUES.map(function (code) { return { value: code, label: TYPE_LABELS[code] || code }; });
      } else if (field.key === "difficulty") {
        options = DIFFICULTY_VALUES.map(function (code) { return { value: code, label: DIFFICULTY_LABELS[code] || code }; });
      } else {
        options = moduleRows().map(function (row) { return { value: row.code, label: row.name }; });
      }
      return [{ value: "", label: "—" }].concat(options);
    }

    /** 点一下胶囊直接弹出列表：不用原生 select（它需要点第二下才会展开）。 */
    function buildMenu(cell, field, meta, onPick) {
      var menu = document.createElement("div");
      menu.className = "ed-q-meta-editor ed-q-meta-menu";
      menu.setAttribute("role", "listbox");
      menu.setAttribute("aria-label", field.label);
      var current = text(meta[field.key]);
      pickOptions(field).forEach(function (option) {
        var item = document.createElement("button");
        item.type = "button";
        item.className = "ed-q-meta-option";
        item.setAttribute("role", "option");
        item.setAttribute("data-value", option.value);
        var selected = option.value === current;
        item.setAttribute("aria-selected", selected ? "true" : "false");
        if (selected) item.setAttribute("data-selected", "true");
        item.textContent = option.label;
        item.addEventListener("click", function (event) {
          event.stopPropagation();
          onPick(option.value);
        });
        menu.appendChild(item);
      });
      cell.appendChild(menu);
      return menu;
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
        var closed = false;
        var cleanup = function () {
          document.removeEventListener("mousedown", onDocDown, true);
          document.removeEventListener("keydown", onKey, true);
        };
        var finish = function () {
          if (closed) return;
          closed = true;
          cleanup();
          close();
        };
        var onDocDown = function (event) {
          if (!cell.contains(event.target)) finish();
        };
        var onKey = function (event) {
          if (String(event.key || "") === "Escape") { event.preventDefault(); finish(); }
        };
        var menu = buildMenu(cell, field, meta, function (value) {
          if (closed) return;
          closed = true;
          cleanup();
          var ok = commit(cell, field, index, item, value);
          endCell(cell, button);
          if (!ok) repaint(cell, field, metaFor ? metaFor(item, {}) : meta, item);
        });
        window.setTimeout(function () {
          if (closed) return;
          document.addEventListener("mousedown", onDocDown, true);
          document.addEventListener("keydown", onKey, true);
        }, 0);
        var selected = menu.querySelector('[data-selected="true"]') || menu.querySelector(".ed-q-meta-option");
        if (selected) { try { selected.focus(); } catch (error) { /* 抢不到焦点就算了 */ } }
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

    // ---------- 中间标签流：首行让开左侧题号与右侧按钮，折行后铺满整宽 ----------
    function syncMetaLayout(wrap) {
      if (!wrap || !wrap.querySelector || !global.document) return;
      var left = wrap.querySelector(".ed-q-meta-left");
      var acts = wrap.querySelector(".ed-q-meta-acts");
      if (!left || !acts) return;
      var box = wrap.getBoundingClientRect ? wrap.getBoundingClientRect() : null;
      var leftBox = left.getBoundingClientRect ? left.getBoundingClientRect() : null;
      var actsBox = acts.getBoundingClientRect ? acts.getBoundingClientRect() : null;
      if (!box || !leftBox || !actsBox || !box.width || !leftBox.width || !actsBox.width) return;
      wrap.style.setProperty("--meta-left-w", Math.ceil(leftBox.width + 6) + "px");
      wrap.style.setProperty("--meta-right-reserve", Math.ceil(actsBox.width + 6) + "px");
    }

    function scheduleMetaLayout(wrap) {
      if (!wrap) return;
      if (!global.requestAnimationFrame) {
        syncMetaLayout(wrap);
        return;
      }
      global.requestAnimationFrame(function () { syncMetaLayout(wrap); });
      if (global.ResizeObserver && !wrap.__metaRO) {
        wrap.__metaRO = new global.ResizeObserver(function () { syncMetaLayout(wrap); });
        wrap.__metaRO.observe(wrap);
      }
    }

    if (global.addEventListener && global.document && !global.__metaLayoutResizeBound) {
      global.__metaLayoutResizeBound = true;
      global.addEventListener("resize", function () {
        if (!global.document.querySelectorAll) return;
        Array.prototype.forEach.call(global.document.querySelectorAll(".ed-q-meta"), syncMetaLayout);
      });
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
      // 还没入池的新草稿（空题位 / AI 新建未落池）：点【保存】先在画布这一帧
      // 存进待审池，不能冒充主库题走 bank 写库；拿到池子编号后再点才入库。
      if (action === "approve_one" && !item.pendingId && !item.savedId
          && !(item.question && item.question.id)
          && typeof deps.onSaveDraft === "function") {
        deps.onSaveDraft(index, extra && extra.meta);
        return;
      }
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
     * 题号文本：与题头「第 N 题」胶囊同源（meta.question_no）；
     * 胶囊还空着时退回当前顺序号，保证源码卡片与渲染栏都看得到题号。
     */
    function questionLabel(item, index, meta) {
      var data = meta || (metaFor ? metaFor(item, {}) : {});
      var value = text(data && data.question_no).trim();
      return "第 " + (value || String(Number(index) + 1)) + " 题";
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
      var left = el("div", "ed-q-meta-left");
      var mid = el("div", "ed-q-meta-mid");
      var flow = el("div", "ed-q-meta-flow");
      // 有知识点标签时优先展示二级标签/末级知识点，不再把一级大模块（如「集合与常用逻辑用语」）
      // 塞进中间那行；只有知识点为空（没有二级标签可展示）时才用一级模块兜底。
      var hasKnowledge = pointIdsOf(data).length > 0;
      FIELDS.forEach(function (field) {
        if (field.key === "module_code" && hasKnowledge) return;
        var cell = el("span", "ed-q-meta-cell");
        cell.setAttribute("data-field", field.key);
        var target = LEFT_FIELDS[field.key] ? left : flow;
        if (field.kind === "knowledge") {
          var chips = el("span", "ed-q-meta-chips");
          cell.appendChild(chips);
          target.appendChild(cell);
          knowledge.paintKnowledge(chips, cell, index, item);
          return;
        }
        var button = el("button", "ed-q-meta-v");
        button.type = "button";
        paintButton(button, field, data, item);
        button.addEventListener("click", function () { beginEdit(cell, field, index, item); });
        cell.appendChild(button);
        target.appendChild(cell);
      });
      mid.appendChild(flow);
      wrap.appendChild(left);
      wrap.appendChild(mid);
      wrap.appendChild(buildActions(index, item));
      scheduleMetaLayout(wrap);
      return wrap;
    }

    return {
      render: render,
      // 源码卡片题号与题头胶囊共用同一份口径。
      questionLabel: questionLabel,
      // 探针与别的模块共用同一份字段名单，不另抄一遍。
      fields: FIELDS.map(function (field) { return field.key; })
    };
  }

  global.JzoEditorQMeta = { create: create };
})(window);
