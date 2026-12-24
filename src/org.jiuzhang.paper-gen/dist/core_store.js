/**
 * core_store.js —— 组卷排版状态与业务动作（不碰 DOM，只经宿主 Host API）。
 *
 * 状态：配置/模板、题篮同步的已选题目、筛选与分页、成品预览、试卷记录、AI/分组配题。
 * 所有请求走宿主 relay（paper.* / bank.* / basket.* / ai.complete / command.execute），
 * 沙箱内不直连网络、不持久化本地存储，也不看写令牌。
 */
(function (global) {
  "use strict";

  var PLUGIN_ID = "org.jiuzhang.paper-gen";
  var LECTURE_COMMAND = "org.jiuzhang.action.view.start_lecture";

  function create(ctx) {
    var host = ctx.host;
    var dock = ctx.dock;
    var toast = ctx.toast;
    var D = global.JzoPaperDefaults;
    var S = global.JzoPaperSelection;
    var R = global.JzoPaperRender;

    var state = {
      ready: false,
      configDoc: null,
      config: null,
      templates: [],
      activeTemplateId: "exam_19",
      catalog: { textbooks: [], chapters: [], chapter_knowledge: [], knowledge: [], types: [], difficulties: [], grades: [], modules: [] },
      cart: [],
      stream: { tab: "all", page: 1, pageSize: 10, total: 0, loading: false, error: "", items: [] },
      selectedPage: 1,
      selectedPageSize: 8,
      expandedAnswers: {},
      answerBusy: {},
      filters: { textbook: "", chapter: "", topic: "", type: "", difficulty: "", grade: "", module: "", keyword: "", rules: [] },
      ui: {
        view: "edit", zoom: 1, outputMode: "student", popover: "",
        splitRatio: 45, recordsOpen: false, slot: "stage.center",
        exporting: "", aiOpen: false, blueprintOpen: false
      },
      preview: { previewId: "", pages: [], pageCount: 0, loading: false, error: "", warnings: [], target: "", cached: false },
      records: { items: [], loading: false, error: "", search: "", type: "", sort: "newest" },
      currentRecordId: "",
      ai: { prompt: "", limit: 10, busy: false, analysis: "", error: "", model: "", review: false },
      blueprint: { rows: [], busy: false, result: null, error: "" },
      pandoc: { available: null, message: "" },
      basketDetached: false,
      configSaving: false,
      configDirty: false,
      loadError: ""
    };

    var configSaveTimer = 0;
    var configSaveSeq = 0;
    var questionRefreshTimer = 0;

    function rerender(parts) {
      if (typeof ctx.rerender === "function") ctx.rerender(parts || "all");
    }

    function errorText(error) {
      if (!error) return "未知错误";
      var text = error.message || String(error);
      if (error.detail) text += "（" + String(error.detail).slice(0, 600) + "）";
      return text;
    }

    // ---------- 配置 / 模板 ----------
    function applyConfigDocument(doc) {
      var normalized = D.normalizeConfigDocument(doc);
      if (!doc || doc.configured === false) {
        normalized = D.freshConfigDocument();
      }
      state.configDoc = normalized;
      state.templates = normalized.templates.slice();
      state.config = normalized.current;
      state.activeTemplateId = normalized.active_template_id || "";
      state.ui.view = state.config.output.default_view === "pdf" ? "pdf" : "edit";
      state.ui.outputMode = state.config.output.default_mode || "student";
      state.ui.zoom = state.config.output.zoom || 1;
    }

    function configPayload() {
      return {
        active_template_id: state.activeTemplateId,
        templates: state.templates,
        current: state.config,
        output: {
          default_view: state.config.output.default_view,
          default_mode: state.config.output.default_mode
        }
      };
    }

    function publishConfigChanged(source) {
      host.notify("paper.config_changed", { source: source || state.ui.slot, at: Date.now() });
    }

    function saveConfigNow(options) {
      var opts = options || {};
      window.clearTimeout(configSaveTimer);
      configSaveTimer = 0;
      var seq = ++configSaveSeq;
      state.configDirty = false;
      var payload = configPayload();
      return host.request("paper.config_save", payload, 30000).then(function (saved) {
        if (seq !== configSaveSeq && !opts.force) return saved;
        state.configDoc = D.normalizeConfigDocument(saved);
        state.templates = state.configDoc.templates.slice();
        state.configSaving = false;
        if (!opts.silent) publishConfigChanged(opts.source);
        return saved;
      }, function (error) {
        state.configSaving = false;
        state.configDirty = true;
        dock("保存组卷配置失败：" + errorText(error), "error");
        throw error;
      });
    }

    function queueConfigSave(delay, source) {
      state.configDirty = true;
      state.configSaving = true;
      window.clearTimeout(configSaveTimer);
      configSaveTimer = window.setTimeout(function () {
        saveConfigNow({ source: source || state.ui.slot }).catch(function () { /* 已记底栏 */ });
      }, delay == null ? 500 : delay);
    }

    function touchConfig(options) {
      var opts = options || {};
      state.config = D.normalizeConfig(state.config, state.config.paper_type);
      if (opts.syncOutput) {
        state.config.output.default_view = state.ui.view;
        state.config.output.default_mode = state.ui.outputMode;
        state.config.output.zoom = state.ui.zoom;
      }
      queueConfigSave(opts.delay, opts.source);
      rerender(opts.parts || "all");
    }

    function loadConfigFromServer(silent) {
      return host.request("paper.config_load", {}, 30000).then(function (doc) {
        var empty = !doc || doc.configured === false;
        if (empty && !silent) {
          applyConfigDocument(D.freshConfigDocument());
        } else {
          applyConfigDocument(doc);
        }
        rerender("all");
        return state.config;
      }, function (error) {
        if (!silent) {
          applyConfigDocument(D.freshConfigDocument());
          dock("读取组卷配置失败，已回落默认模板：" + errorText(error), "warn");
          rerender("all");
        }
        return state.config;
      });
    }

    function templateList() {
      return D.builtinPresets().concat(state.templates.map(function (tpl) {
        return { id: tpl.id, name: tpl.name, builtin: false, description: "我的模板", config: tpl.config };
      }));
    }

    function applyTemplate(templateId) {
      var id = String(templateId || "");
      var builtin = D.builtinPresets().filter(function (item) { return item.id === id; })[0];
      var custom = state.templates.filter(function (item) { return item.id === id; })[0];
      var next = null;
      if (builtin) next = D.applyPreset(state.config, id);
      else if (custom) next = D.clone(custom.config);
      if (!next) return;
      next.title = state.config.title;
      next.subtitle = state.config.subtitle;
      next.output = D.clone(state.config.output);
      state.config = D.normalizeConfig(next, next.paper_type);
      state.activeTemplateId = id;
      state.configDirty = true;
      saveConfigNow({ source: state.ui.slot }).catch(function () {});
      rerender("all");
      toast("已应用模板：" + (builtin ? builtin.name : custom.name));
    }

    function templateBaseName(name) {
      return D.pickString(name, 24, "我的模板") || "我的模板";
    }

    function newTemplateId() {
      return "tpl_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    }

    function saveAsTemplate(name) {
      var cleanName = templateBaseName(name);
      if (!cleanName) { toast("模板名称不能为空"); return; }
      var config = D.clone(state.config);
      config.output = D.clone(state.config.output);
      var id = newTemplateId();
      state.templates.push({ id: id, name: cleanName, builtin: false, config: config });
      state.activeTemplateId = id;
      state.configDirty = true;
      saveConfigNow({ source: state.ui.slot }).then(function () {
        toast("已另存为模板：" + cleanName);
      }).catch(function () {});
      rerender("all");
    }

    function renameTemplate(id, name) {
      var clean = templateBaseName(name);
      var target = state.templates.filter(function (item) { return item.id === id; })[0];
      if (!target || !clean) return;
      target.name = clean;
      saveConfigNow({ source: state.ui.slot }).catch(function () {});
      rerender("all");
    }

    function deleteTemplate(id) {
      var before = state.templates.length;
      state.templates = state.templates.filter(function (item) { return item.id !== id; });
      if (state.templates.length === before) return;
      if (state.activeTemplateId === id) state.activeTemplateId = "";
      saveConfigNow({ source: state.ui.slot }).catch(function () {});
      rerender("all");
      toast("已删除模板");
    }

    function exportTemplateJson() {
      return JSON.stringify({
        version: 1,
        exported_at: new Date().toISOString(),
        templates: state.templates,
        current: state.config
      }, null, 2);
    }

    function importTemplateJson(text) {
      var parsed;
      try { parsed = JSON.parse(String(text || "")); } catch (error) {
        throw new Error("不是合法的 JSON 文本");
      }
      var incoming = Array.isArray(parsed) ? parsed
        : (parsed && Array.isArray(parsed.templates) ? parsed.templates : null);
      if (!incoming) throw new Error("JSON 里没有 templates 数组");
      if (incoming.length > 60) throw new Error("模板数量超过 60 上限");
      var added = 0;
      incoming.forEach(function (raw) {
        if (!raw || typeof raw !== "object") return;
        var id = D.pickString(raw.id, 64, "");
        if (!/^[A-Za-z0-9_-]{1,64}$/.test(id) || state.templates.some(function (item) { return item.id === id; })) {
          id = newTemplateId();
        }
        try {
          var tpl = D.normalizeTemplate({ id: id, name: raw.name || "导入模板", config: raw.config });
          state.templates.push(tpl);
          added += 1;
        } catch (error) { /* 单条坏模板跳过 */ }
      });
      if (parsed.current && typeof parsed.current === "object") {
        state.config = D.normalizeConfig(parsed.current, parsed.current.paper_type);
        state.configDirty = true;
      }
      saveConfigNow({ source: state.ui.slot }).catch(function () {});
      rerender("all");
      toast("已导入 " + added + " 套模板");
    }

    // ---------- 题篮 / 已选题目 ----------
    function buildCartItem(question, preset) {
      var options = preset || {};
      return {
        question_id: question.id,
        question: question,
        score: typeof options.score === "number" ? options.score : D.scoreFor(state.config, question.type),
        solution_space_cm: options.solution_space_cm == null ? null : options.solution_space_cm,
        solution_space_lines: options.solution_space_lines == null ? null : options.solution_space_lines,
        content_override: options.content_override == null ? null : options.content_override
      };
    }

    function cartIds() {
      return state.cart.map(function (item) { return item.question_id; });
    }

    function cartHas(questionId) {
      return state.cart.some(function (item) { return item.question_id === questionId; });
    }

    function cartIndex(questionId) {
      for (var i = 0; i < state.cart.length; i += 1) {
        if (state.cart[i].question_id === questionId) return i;
      }
      return -1;
    }

    function reconcileBasket(payload, appendOnly) {
      var items = payload && Array.isArray(payload.items) ? payload.items : [];
      var docs = {};
      var order = [];
      items.forEach(function (entry) {
        if (!entry || !entry.question_id || !entry.question) return;
        docs[entry.question_id] = entry.question;
        order.push(entry.question_id);
      });
      var existing = {};
      state.cart.forEach(function (item) { existing[item.question_id] = item; });
      var next = [];
      if (appendOnly) {
        next = state.cart.slice();
      } else {
        order.forEach(function (id) {
          if (existing[id]) next.push(existing[id]);
        });
      }
      order.forEach(function (id) {
        if (next.some(function (item) { return item.question_id === id; })) return;
        next.push(buildCartItem(docs[id]));
      });
      state.cart = next;
      rerender("all");
    }

    function loadBasket(preserve) {
      return host.request("basket.list", { expand: true }, 30000).then(function (result) {
        if (!preserve) {
          state.cart = [];
          state.basketDetached = false;
        }
        reconcileBasket(result, Boolean(preserve));
        return result;
      }, function (error) {
        dock("读取题篮失败：" + errorText(error), "warn");
        return { items: [] };
      });
    }

    function persistBasketAdd(questionId) {
      return host.request("basket.add", { question_id: questionId }, 30000);
    }

    function addQuestions(questions, options) {
      var opts = options || {};
      var added = [];
      (questions || []).forEach(function (question) {
        if (!question || !question.id || cartHas(question.id)) return;
        var item = buildCartItem(question, opts);
        state.cart.push(item);
        added.push(item.question_id);
      });
      if (!added.length) {
        if (!opts.silent) toast("所选题目已在卷面中");
        rerender("all");
        return Promise.resolve({ added: [], errors: [] });
      }
      state.basketDetached = false;
      rerender("all");
      if (opts.silentBasket) return Promise.resolve({ added: added, errors: [] });
      var errors = [];
      var chain = Promise.resolve();
      added.forEach(function (questionId) {
        chain = chain.then(function () {
          return persistBasketAdd(questionId).catch(function (error) {
            errors.push(questionId + "：" + errorText(error));
          });
        });
      });
      return chain.then(function () {
        if (errors.length && !opts.silent) {
          dock("部分题目入篮失败（本地卷面已保留）：" + errors.slice(0, 3).join("；"), "warn");
        }
        return { added: added, errors: errors };
      });
    }

    function addQuestion(question) {
      return addQuestions([question]).then(function (result) {
        if (result.added.length) toast("已加入卷面");
        return result;
      });
    }

    function removeQuestion(questionId) {
      var index = cartIndex(questionId);
      if (index < 0) return;
      state.cart.splice(index, 1);
      state.basketDetached = false;
      rerender("all");
      host.request("basket.remove", { question_id: questionId }, 30000).catch(function () { /* 可能只在本卷记录里 */ });
    }

    function clearCart(options) {
      var opts = options || {};
      if (!state.cart.length) return;
      state.cart = [];
      state.basketDetached = false;
      state.currentRecordId = "";
      state.preview = { previewId: "", pages: [], pageCount: 0, loading: false, error: "", warnings: [], target: "", cached: false };
      rerender("all");
      if (!opts.localOnly) {
        host.request("basket.clear", {}, 30000).catch(function (error) {
          dock("清空题篮失败：" + errorText(error), "warn");
        });
      }
    }

    function moveQuestion(fromIndex, toIndex) {
      if (fromIndex < 0 || fromIndex >= state.cart.length || toIndex < 0 || toIndex >= state.cart.length) return;
      if (fromIndex === toIndex) return;
      var item = state.cart.splice(fromIndex, 1)[0];
      state.cart.splice(toIndex, 0, item);
      rerender("all");
    }

    function reorderQuestion(questionId, targetId, after) {
      var from = cartIndex(questionId);
      var target = cartIndex(targetId);
      if (from < 0 || target < 0 || from === target) return;
      var item = state.cart.splice(from, 1)[0];
      var targetAfter = cartIndex(targetId);
      var insertAt = after ? targetAfter + 1 : targetAfter;
      state.cart.splice(insertAt, 0, item);
      rerender("all");
    }

    function moveQuestionWithinType(questionId, direction) {
      var index = cartIndex(questionId);
      if (index < 0) return;
      var qType = state.cart[index].question.type;
      var candidate = index + (direction === "up" ? -1 : 1);
      while (candidate >= 0 && candidate < state.cart.length) {
        if (state.cart[candidate].question.type === qType) {
          var item = state.cart.splice(index, 1)[0];
          state.cart.splice(candidate, 0, item);
          rerender("all");
          return;
        }
        candidate += direction === "up" ? -1 : 1;
      }
    }

    function moveSection(qType, direction) {
      var order = state.config.components.sections.order.slice();
      var index = order.indexOf(qType);
      if (index < 0) return;
      var swap = index + (direction === "up" ? -1 : 1);
      if (swap < 0 || swap >= order.length) return;
      var tmp = order[index]; order[index] = order[swap]; order[swap] = tmp;
      state.config.components.sections.order = order;
      touchConfig({ parts: "all" });
    }

    function setScore(questionId, value) {
      var item = state.cart[cartIndex(questionId)];
      if (!item) return;
      item.score = Math.max(0, Math.min(100, Math.round(Number(value) || 0)));
      rerender("all");
    }

    function setSpaceCm(questionId, value) {
      var item = state.cart[cartIndex(questionId)];
      if (!item) return;
      var number = Number(value);
      if (!isFinite(number)) number = 0;
      item.solution_space_cm = Math.round(Math.max(0, Math.min(30, number)) * 10) / 10;
      item.solution_space_lines = null;
      rerender("all");
    }

    function setSpaceLines(questionId, value) {
      var item = state.cart[cartIndex(questionId)];
      if (!item) return;
      var number = Math.round(Number(value));
      if (!isFinite(number) || number < 0) number = 0;
      item.solution_space_lines = Math.min(60, number);
      item.solution_space_cm = null;
      rerender("all");
    }

    function setGlobalSpace(value) {
      var number = Math.round(Math.max(0, Math.min(30, Number(value) || 0)) * 10) / 10;
      state.config.components.answer_area.solution_space_cm = number;
      state.cart.forEach(function (item) {
        if (item.solution_space_cm != null || item.solution_space_lines != null) return;
      });
      touchConfig({ parts: "all" });
    }

    function setOverride(questionId, text) {
      var item = state.cart[cartIndex(questionId)];
      if (!item) return;
      item.content_override = text && String(text).trim() ? String(text) : null;
      rerender("all");
    }

    function resetQuestionSpace(questionId) {
      var item = state.cart[cartIndex(questionId)];
      if (!item) return;
      item.solution_space_cm = null;
      item.solution_space_lines = null;
      rerender("all");
    }

    // ---------- 编号与分区（与后端 latex_gen 同口径） ----------
    function buildSections() {
      var config = state.config;
      var sections = config.components.sections;
      var numbered = 0;
      function consume(item, cartIndex) {
        numbered += 1;
        return { cartIndex: cartIndex, item: item, question: item.question, number: numbered };
      }
      if (!sections.enabled) {
        return [{
          type: "all", label: "", header: "", items: state.cart.map(function (item, index) { return consume(item, index); })
        }];
      }
      var grouped = {};
      state.cart.forEach(function (item, index) {
        var qType = item.question.type || "solution";
        if (qType === "proof") qType = "solution";
        if (!grouped[qType]) grouped[qType] = [];
        grouped[qType].push({ item: item, index: index });
      });
      var order = sections.order.filter(function (qType) { return grouped[qType] && grouped[qType].length; });
      Object.keys(grouped).forEach(function (qType) {
        if (order.indexOf(qType) < 0 && grouped[qType].length) order.push(qType);
      });
      var result = [];
      numbered = 0;
      order.forEach(function (qType) {
        if (config.paper_type === "exam_19" && sections.number_mode === "gaokao19" && D.EXAM_19_STARTS[qType] != null) {
          numbered = D.EXAM_19_STARTS[qType] - 1;
        }
        var items = grouped[qType].map(function (entry) { return consume(entry.item, entry.index); });
        var scores = items.map(function (entry) { return Number(entry.item.score) || 0; });
        var total = scores.reduce(function (sum, value) { return sum + value; }, 0);
        var unit = scores.length ? scores[0] : 0;
        var count = items.length;
        var longStyle = (config.paper_type === "exam" || config.paper_type === "exam_19") && sections.show_description;
        var label = D.sectionLabel(config, qType, longStyle);
        var header = "";
        if (longStyle) {
          if (qType === "single_choice") {
            header = label + "：本题共 " + count + " 小题，每小题 " + unit + " 分，共 " + total + " 分。\n在每小题给出的四个选项中，只有一项是符合题目要求的。";
          } else if (qType === "multiple_choice") {
            header = label + "：本题共 " + count + " 小题，每小题 " + unit + " 分，共 " + total + " 分。\n在每小题给出的四个选项中，有多项符合题目要求。\n全部选对的得 " + unit + " 分，部分选对的得部分分，有选错的得 0 分。";
          } else if (qType === "fill_blank") {
            header = label + "：本题共 " + count + " 小题，每小题 " + unit + " 分，共 " + total + " 分。";
          } else {
            header = label + "：本题共 " + count + " 小题，共 " + total + " 分。解答应写出文字说明、证明过程或演算步骤。";
          }
        } else {
          header = label + "（本题共 " + count + " 小题" + (sections.show_scores ? "，共 " + total + " 分" : "") + "）";
        }
        result.push({ type: qType, label: label, header: header, items: items });
      });
      return result;
    }

    function totalScore() {
      return state.cart.reduce(function (sum, item) { return sum + (Number(item.score) || 0); }, 0);
    }

    function exportPayload(target) {
      return {
        target: target || "student",
        title: state.config.title || "九章算子 · 数学试题",
        subtitle: state.config.subtitle || "",
        config: state.config,
        questions: state.cart.map(function (item) {
          return {
            question: item.question,
            score: Number(item.score) || 0,
            solution_space_cm: item.solution_space_cm,
            solution_space_lines: item.solution_space_lines,
            content_override: item.content_override
          };
        })
      };
    }

    function previewSignature() {
      return JSON.stringify({
        title: state.config.title || "",
        subtitle: state.config.subtitle || "",
        config: state.config,
        questions: state.cart.map(function (item) {
          return {
            id: item.question_id,
            score: Number(item.score) || 0,
            cm: item.solution_space_cm,
            lines: item.solution_space_lines,
            override: item.content_override
          };
        })
      });
    }

    // ---------- 资源库与筛选 ----------
    function loadCatalog() {
      return host.request("bank.paper_catalog", {}, 30000).then(function (data) {
        state.catalog = {
          textbooks: Array.isArray(data.textbooks) ? data.textbooks : [],
          chapters: Array.isArray(data.chapters) ? data.chapters : [],
          chapter_knowledge: Array.isArray(data.chapter_knowledge) ? data.chapter_knowledge : [],
          knowledge: Array.isArray(data.knowledge) ? data.knowledge : [],
          types: Array.isArray(data.types) ? data.types : [],
          difficulties: Array.isArray(data.difficulties) ? data.difficulties : [],
          grades: Array.isArray(data.grades) ? data.grades : [],
          modules: Array.isArray(data.modules) ? data.modules : []
        };
        return state.catalog;
      }, function () {
        return state.catalog;
      });
    }

    function loadBankPage(page, options) {
      var opts = options || {};
      var requestedPage = Math.max(1, Number(page) || 1);
      state.stream.loading = true;
      state.stream.error = "";
      if (!opts.silent) rerender("stream");
      var payload = S.buildBankPayload(state.filters, requestedPage, state.stream.pageSize);
      return host.request("bank.list", payload, 30000).then(function (result) {
        state.stream.loading = false;
        state.stream.page = result.page || requestedPage;
        state.stream.total = result.total || 0;
        state.stream.items = Array.isArray(result.items) ? result.items : [];
        state.stream.error = "";
        rerender("stream");
        return result;
      }, function (error) {
        state.stream.loading = false;
        state.stream.error = errorText(error);
        state.stream.items = [];
        rerender("stream");
        return null;
      });
    }

    function setFilter(key, value, immediate) {
      state.filters[key] = value;
      if (key === "textbook") {
        state.filters.chapter = "";
        state.filters.topic = "";
      } else if (key === "chapter") {
        state.filters.topic = "";
      }
      state.stream.page = 1;
      if (immediate === false) return;
      loadBankPage(1);
      rerender("filter");
    }

    function setKeyword(value) {
      state.filters.keyword = String(value || "").slice(0, 100);
    }

    function setRule(index, patch) {
      if (!state.filters.rules[index]) return;
      Object.assign(state.filters.rules[index], patch);
      state.stream.page = 1;
      loadBankPage(1);
      rerender("filter");
    }

    function addRule() {
      if (state.filters.rules.length >= 8) { toast("最多 8 条关键词条件"); return; }
      state.filters.rules.push({ field: "all", operator: "include", keyword: "" });
      rerender("filter");
    }

    function removeRule(index) {
      state.filters.rules.splice(index, 1);
      state.stream.page = 1;
      loadBankPage(1);
      rerender("filter");
    }

    function clearFilters() {
      state.filters = { textbook: "", chapter: "", topic: "", type: "", difficulty: "", grade: "", module: "", keyword: "", rules: [] };
      state.stream.page = 1;
      loadBankPage(1);
      rerender("all");
    }

    function toggleAnswer(questionId) {
      var next = !state.expandedAnswers[questionId];
      if (next) state.expandedAnswers[questionId] = true;
      else delete state.expandedAnswers[questionId];
      rerender("stream");
    }

    // ---------- 启动与事件 ----------
    function loadInitial() {
      state.ready = false;
      state.loadError = "";
      return Promise.all([
        loadConfigFromServer(false),
        loadCatalog(),
        loadBasket(false),
        host.request("paper.pandoc_status", {}, 10000).then(function (info) {
          state.pandoc = info || { available: null, message: "" };
        }, function () { /* 可选能力 */ })
      ]).then(function () {
        state.ready = true;
        loadBankPage(1, { silent: true });
        rerender("all");
      }, function (error) {
        state.ready = true;
        state.loadError = errorText(error);
        rerender("all");
      });
    }

    function onBasketChanged(payload) {
      if (payload && payload.pluginId === PLUGIN_ID) return;
      loadBasket(state.basketDetached || state.cart.length > 0);
    }

    function onQuestionUpdated(payload) {
      var id = payload && payload.id;
      if (!id || !cartHas(id)) return;
      window.clearTimeout(questionRefreshTimer);
      questionRefreshTimer = window.setTimeout(function () {
        host.request("bank.get", { id: id }, 20000).then(function (doc) {
          if (!doc || !doc.id) return;
          state.cart.forEach(function (item) {
            if (item.question_id === id) item.question = doc;
          });
          rerender("all");
        }, function () { /* 题可能被删，保留快照 */ });
      }, 280);
    }

    function onConfigChanged(payload) {
      if (payload && payload.source === state.ui.slot) return;
      if (state.configDirty) return;
      loadConfigFromServer(true);
    }

    function onUiParamsChanged(payload) {
      var values = payload && payload.values;
      if (!values || typeof values !== "object") return;
      if (values.answers === "显示") {
        state.ui.outputMode = "explain";
        rerender("all");
      } else if (values.answers === "隐藏") {
        state.ui.outputMode = "student";
        rerender("all");
      }
    }

    var actions = global.JzoPaperActions ? global.JzoPaperActions.create(ctx, {
      state: state, host: host, rerender: rerender, errorText: errorText,
      toast: toast, dock: dock, D: D, S: S, R: R,
      addQuestions: addQuestions, buildCartItem: buildCartItem, cartHas: cartHas,
      cartIndex: cartIndex, cartIds: cartIds, buildSections: buildSections,
      totalScore: totalScore, exportPayload: exportPayload, previewSignature: previewSignature,
      saveConfigNow: saveConfigNow
    }) : {};

    var base = {
      state: state,
      applyTemplate: applyTemplate,
      saveAsTemplate: saveAsTemplate,
      renameTemplate: renameTemplate,
      deleteTemplate: deleteTemplate,
      exportTemplateJson: exportTemplateJson,
      importTemplateJson: importTemplateJson,
      templateList: templateList,
      touchConfig: touchConfig,
      saveConfigNow: saveConfigNow,
      queueConfigSave: queueConfigSave,
      loadInitial: loadInitial,
      loadConfigFromServer: loadConfigFromServer,
      addQuestion: addQuestion,
      addQuestions: addQuestions,
      removeQuestion: removeQuestion,
      clearCart: clearCart,
      moveQuestion: moveQuestion,
      reorderQuestion: reorderQuestion,
      moveQuestionWithinType: moveQuestionWithinType,
      moveSection: moveSection,
      setScore: setScore,
      setSpaceCm: setSpaceCm,
      setSpaceLines: setSpaceLines,
      setGlobalSpace: setGlobalSpace,
      setOverride: setOverride,
      resetQuestionSpace: resetQuestionSpace,
      cartHas: cartHas,
      cartIndex: cartIndex,
      buildSections: buildSections,
      totalScore: totalScore,
      exportPayload: exportPayload,
      previewSignature: previewSignature,
      loadCatalog: loadCatalog,
      loadBankPage: loadBankPage,
      setFilter: setFilter,
      setKeyword: setKeyword,
      setRule: setRule,
      addRule: addRule,
      removeRule: removeRule,
      clearFilters: clearFilters,
      toggleAnswer: toggleAnswer,
      onBasketChanged: onBasketChanged,
      onQuestionUpdated: onQuestionUpdated,
      onConfigChanged: onConfigChanged,
      onUiParamsChanged: onUiParamsChanged,
      errorText: errorText,
      publishConfigChanged: publishConfigChanged
    };
    return Object.assign(base, actions);
  }

  global.JzoPaperStore = { create: create };
})(window);
