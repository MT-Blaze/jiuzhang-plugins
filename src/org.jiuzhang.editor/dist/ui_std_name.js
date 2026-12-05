/**
 * ui_std_name.js —— 公共元数据面板的「卷名 + 批次同步」层。
 *
 * 卷名默认取原文件名、老师随时可改；改完就是这一批的正式卷名（落 exams.name）。
 * 改卷名不重跑文件名解析。批次公共字段改一处即整批 PATCH。
 * 字段与候选框在 ui_meta_fields.js，控件本体在 ui_meta_combo.js，正则解析在 core_meta_parse.js。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var panel = coreState.panel;
    var dom = deps.dom;
    var addSchoolRecord = deps.addSchoolRecord;
    var cancelSchoolConfirm = deps.cancelSchoolConfirm;
    var dockWarn = deps.dockWarn;
    var errorDetail = deps.errorDetail;
    var hostCall = deps.hostCall;
    var panelSay = deps.panelSay;
    var refreshBatches = deps.refreshBatches;
    var renderFoldSummary = deps.renderFoldSummary;
    var renderSchools = deps.renderSchools;
    var uiSchoolDict = deps.uiSchoolDict;

    var panelSrcNameEl = dom.panelSrcNameEl;
    var panelMetaYearEl = dom.panelMetaYearEl;
    var panelMetaMonthEl = dom.panelMetaMonthEl;
    var panelMetaMockRoundEl = dom.panelMetaMockRoundEl;
    var metaSyncTimer = 0;
    var metaRules = null;

    /** 卷名是折行的 textarea：高度按内容量，名字多长就多高，绝不横向滚动 / 截断。 */
    function fitNameHeight() {
      if (!panelSrcNameEl) return;
      // 面板还没上屏（hidden / 0 宽）时量出来是 0，别把高度压死。
      if (!panelSrcNameEl.getClientRects().length) return;
      panelSrcNameEl.style.height = "auto";
      panelSrcNameEl.style.height = panelSrcNameEl.scrollHeight + "px";
    }

    // 宿主拖窄 / 拖宽右栏时，折行数会变，高度跟着重算。
    if (typeof window.addEventListener === "function") {
      window.addEventListener("resize", fitNameHeight);
    }

    /** 类型 × 字段矩阵与月份推学期：规则在 ui_meta_hist，这里只把字段读写交给它。 */
    function fieldRules() {
      return metaRules || (metaRules = window.JzoEditorMetaHist.fieldRules({
        fields: fields,
        dom: dom,
        panel: panel,
        hintEl: document.getElementById("epSemesterHint")
      }));
    }

    var fields = window.JzoEditorMetaFields.create({
      coreState: coreState,
      dom: dom,
      hostCall: hostCall,
      onChange: function () { onMetaFieldChange(); },
      onPlainInput: function () { onPlainMetaInput(); },
      onSourceEdited: function () { panel.srcNameEdited = true; fitNameHeight(); },
      onSourceBlur: function () { onSourceNameBlur(); },
      onBodySchool: function (record) { bindBodySchool(record); },
      onBodySchoolRename: function (record) { renameBodySchool(record); }
    });

    function text(value) { return String(value == null ? "" : value).trim(); }

    function valueOf(name) { return fields.getValue(name); }

    // ---------- 卷名：默认原文件名，老师可改，改完就是正式卷名 ----------

    /** 卷名回退顺序：display_name → source_name → 卡片上的原文件名 → 空。 */
    function displayNameOf() {
      var meta = panel.batchMeta || {};
      var card = panel.batchCard || {};
      return text(meta.display_name) || text(meta.source_name)
        || text(card.source_name) || "";
    }

    /** 原文件名底档：只读，旧批次 meta 里没有时用卡片上那份兜底。 */
    function archiveNameOf() {
      var meta = panel.batchMeta || {};
      var card = panel.batchCard || {};
      return text(meta.source_name) || text(card.source_name) || "";
    }

    /** 输入框里的卷名：老师正在改时以输入框为准。 */
    function currentDisplayName() {
      return text(panelSrcNameEl && panelSrcNameEl.value);
    }

    function renderTopLines() {
      if (panelSrcNameEl) {
        var name = displayNameOf();
        panelSrcNameEl.setAttribute("data-name", name);
        if (document.activeElement !== panelSrcNameEl && !panel.srcNameEdited) {
          panelSrcNameEl.value = name;
        }
        // 打开批次先把这一版名字记成「已显示」：失焦时没改字就不必再同步一次。
        if (document.activeElement !== panelSrcNameEl) {
          panel.srcParsedName = name;
        }
        fitNameHeight();
      }
      renderFoldSummary();
    }

    // ---------- 条件字段：类型 × 字段矩阵（学期/月份/轮次）在 ui_meta_hist ----------

    function toggleExamFields() { fieldRules().toggle(); }

    // ---------- 主体是学校：第五行自动收起 ----------

    function releaseAutoSchool(body) {
      var id = text(panel.bodyAutoSchoolId);
      if (!id) return;
      var record = panel.schools.filter(function (item) {
        return text(item.id) === id;
      })[0];
      if (record && (body === text(record.short_name) || body === text(record.full_name))) return;
      panel.schools = panel.schools.filter(function (item) { return text(item.id) !== id; });
      panel.schoolDropped[id] = true;
      delete panel.schoolAdded[id];
      panel.bodyAutoSchoolId = "";
    }

    function bindBodySchool(record) {
      if (!record || !record.id) return;
      addSchoolRecord(record);
      panel.bodyAutoSchoolId = text(record.id);
      delete panel.schoolDropped[text(record.id)];
      renderSchools();
      fields.refresh();
    }

    /** 简称写回字典以后：明细那一行换字再排同步（不走 addSchoolRecord，免得再报一次重复）。 */
    function renameBodySchool(record) {
      if (!record || !record.id) return;
      (panel.schools || []).forEach(function (item) {
        if (text(item.id) !== text(record.id)) return;
        item.full_name = text(record.full_name || item.full_name);
        item.short_name = text(record.short_name || item.short_name);
      });
      panel.bodyAutoSchoolId = text(record.id);
      renderSchools();
      queueMetaSync();
    }
    function rememberBodySchool(meta) {
      panel.bodyAutoSchoolId = "";
      var body = text(meta && meta.body);
      if (!body) return;
      var hit = panel.schools.filter(function (item) {
        return text(item.short_name) === body || text(item.full_name) === body;
      })[0];
      if (hit) panel.bodyAutoSchoolId = text(hit.id);
    }

    // ---------- 字段变化：主体联动、条件显隐、卷名与整批同步 ----------

    function onMetaFieldChange() {
      fields.applyExamLevelCascade();
      // 层级一补齐，红字与那条「没保存」的注记立刻退场：错的是上一个状态，不是这一版。
      if (examLevelOf()) {
        fields.clearError();
        flagExamLevel(false);
        if (dom.panelMetaConfirmNoteEl) {
          dom.panelMetaConfirmNoteEl.textContent = "核对完点确定，字段立刻存到后台";
        }
        if (examLevelBlocked) {
          examLevelBlocked = false;
          panelSay("考试层级补上了，点【确定】就能存。", "info", "idle");
        }
      }
      var body = valueOf("body");
      if (body !== panel.lastBody) {
        panel.lastBody = body;
        releaseAutoSchool(body);
        var known = panel.groups ? panel.groups[body] : null;
        if (known && known.length) hydrateGroupSchools(known);
      }
      toggleExamFields();
      fieldRules().syncFromMonth();
      // 年份 / 学期 / 地区一变：学年跟着重算，主体那块只读的地区回显也跟着换。
      fields.syncAcademicYear();
      fields.renderBodyRegion();
      renderSchools();
      renderTopLines();
      queueMetaSync();
    }

    function onPlainMetaInput() {
      // 年份/月份/轮次是裸输入框：月份一敲下去就要把学期预填出来，不等失焦。
      fieldRules().syncFromMonth();
      // 年份一改，学年立刻跟着走（下学期跨年时区间起点要往前挪一年）。
      fields.syncAcademicYear();
      renderTopLines();
      queueMetaSync();
    }

    function onSourceNameBlur() {
      var raw = currentDisplayName();
      if (panelSrcNameEl) panelSrcNameEl.setAttribute("data-name", raw);
      panel.srcParsedName = raw;
      panel.srcNameEdited = false;
      // 改卷名只落名字：不重跑文件名解析，结构化字段一个都不许被改名带偏。
      applyNameSync();
    }

    function onSceneChange() { onMetaFieldChange(); }

    // ---------- 批次同步 ----------

    function schoolIds() {
      return panel.schools.map(function (item) { return text(item.id); }).filter(Boolean);
    }

    /** 保存前的必填闸：层级是 7 条字典行之一，空着或填了字典外的字都不许提交。 */
    var EXAM_LEVEL_REQUIRED = "考试层级必填：请从 7 个层级里选一个再保存。";

    function examLevelOf() {
      var level = valueOf("exam_level");
      var names = fields.levelNames();
      if (!level) return "";
      // 字典还没到（候选为空）时不误伤老草稿；字典到了就只认那 7 条。
      if (!names.length) return level;
      return names.indexOf(level) >= 0 ? level : "";
    }

    function flagExamLevel(on) {
      if (!dom.panelMetaExamLevelEl) return;
      if (on) {
        dom.panelMetaExamLevelEl.setAttribute("aria-invalid", "true");
        dom.panelMetaExamLevelEl.classList.add("is-invalid");
      } else {
        dom.panelMetaExamLevelEl.removeAttribute("aria-invalid");
        dom.panelMetaExamLevelEl.classList.remove("is-invalid");
      }
    }

    var examLevelBlocked = false;

    /** 面板整份公共字段：卷名是 display_name，source_name 只跟着批次卡片列走。 */
    function metaPayload(examLevel) {
      var examType = fields.normalizeExamType(valueOf("exam_type"));
      var national = examLevel === "全国统考";
      var ids = fields.getIds();
      var name = currentDisplayName();
      var payload = {
        batch_id: panel.batchId,
        // 正式卷名（默认原文件名，老师可改）。
        display_name: name,
        // 原文件名底档：只读，改卷名时一个字都不动。
        source_name: archiveNameOf(),
        year: valueOf("year"),
        region: national ? "" : valueOf("region"),
        grade: valueOf("grade"),
        body: national ? "" : valueOf("body"),
        // 题库侧认这个名字建／认 dict_exam_orgs：选学校时是学校全称，选机构时是机构名。
        exam_org_name: national ? "" : text(fields.orgName()),
        exam_level: examLevel,
        exam_type: examType,
        month: window.JzoEditorMetaHist.monthApplies(examType) ? valueOf("month") : "",
        mock_round: window.JzoEditorMetaHist.isMockType(examType) ? valueOf("mock_round") : "",
        // 学期只送给有学期的类型：竞赛/自招/强基/模拟考/高考一律强制清空。
        semester: window.JzoEditorMetaHist.semesterApplies(examType) ? valueOf("semester") : "",
        subject: valueOf("subject"),
        school_ids: schoolIds()
      };
      // 字典主键：地区 / 层级 / 类型 / 学科 / 年级 / 学校 / 主体各一枚，后端优先按它们落外键。
      Object.keys(ids).forEach(function (key) {
        payload[key] = national && (key === "region_id" || key === "school_id"
          || key === "exam_org_id") ? "" : ids[key];
      });
      return payload;
    }

    function sendMeta(payload) {
      panel.metaSyncing = true;
      return hostCall("pending.set_meta", payload).then(function (result) {
        panel.metaSyncing = false;
        panel.batchMeta = (result && result.meta) || payload;
        panel.batchCard = (result && result.batch) || panel.batchCard;
        renderMetaView();
        var synced = Number(result && result.synced) || 0;
        var patched = Number(result && result.patched) || 0;
        var skipped = Number(result && result.skipped) || 0;
        var warnings = (result && Array.isArray(result.warnings)) ? result.warnings : [];
        warnings.slice(0, 3).forEach(function (warning) { dockWarn(warning); });
        panelSay("公共元数据已同步：" + synced + " 道题"
          + (patched ? "，主库补写 " + patched + " 道" : "")
          + (skipped ? "，" + skipped + " 道没同步上" : "") + "。",
          skipped ? "warn" : "ok", "meta");
        return result;
      }).catch(function (error) {
        panel.metaSyncing = false;
        var message = (error && error.message) || "未知原因";
        panelSay("公共元数据没同步上：" + message, "error", "failed");
        dockWarn("公共元数据没同步上：" + message, errorDetail(error));
        return null;
      });
    }

    function applyMetaSync(options) {
      var silent = Boolean(options && options.silent);
      var examLevel = examLevelOf();
      if (!examLevel) {
        if (valueOf("exam_level")) fields.setValue("exam_level", "");
        // 只有老师按【确定】/点保存时才把红字摆出来；改别的字段时的自动同步只静静跳过，
        // 省得还没填到层级就先挨一顿红。
        if (!silent) {
          examLevelBlocked = true;
          fields.showError(EXAM_LEVEL_REQUIRED);
          flagExamLevel(true);
          // 面板话术异步落一次：点【确定】时同一帧里的话术会被它自己的成功提示盖掉
          // （【确定】那颗钮在 plugin.js 里，先写完「已封存」才轮到我们纠正它）。
          window.setTimeout(function () {
            panelSay(EXAM_LEVEL_REQUIRED, "error", "failed");
            dockWarn(EXAM_LEVEL_REQUIRED);
            if (dom.panelMetaConfirmNoteEl) {
              dom.panelMetaConfirmNoteEl.textContent = "考试层级还没选，这一版没有保存";
            }
          }, 0);
        }
        return Promise.resolve(null);
      }
      fields.clearError();
      flagExamLevel(false);
      if (!panel.batchId) return Promise.resolve(null);
      window.clearTimeout(metaSyncTimer);
      return sendMeta(metaPayload(examLevel));
    }

    /**
     * 改卷名：不受「考试层级必填」闸门影响。名字是老师当场定的正式名，
     * 先落库、再补层级；其余公共字段按当前面板值一并带上，不丢已有值。
     */
    function applyNameSync() {
      if (!panel.batchId) return Promise.resolve(null);
      window.clearTimeout(metaSyncTimer);
      return sendMeta(metaPayload(examLevelOf())).then(function (result) {
        // 批次列表那一行一直读卡片上的 source_name：名字落了库就让它立刻重画。
        if (typeof refreshBatches === "function") refreshBatches();
        return result;
      });
    }

    function queueMetaSync() {
      window.clearTimeout(metaSyncTimer);
      metaSyncTimer = window.setTimeout(function () { applyMetaSync({ silent: true }); }, 400);
    }

    // ---------- 回执合并与视图刷新 ----------

    /**
     * 回执只当加法：老师刚建档的学校还没进快照，晚到的旧回执不许把它抹掉；
     * 老师亲手摘掉的也不许被旧回执请回来。
     */
    function mergeSchools(details) {
      var rows = [];
      var known = {};
      (details || []).forEach(function (item) {
        var id = text(item && item.id);
        if (!id || panel.schoolDropped[id]) return;
        known[id] = true;
        rows.push({
          id: id,
          full_name: text(item && item.full_name),
          short_name: text(item && (item.short_name || item.full_name))
        });
      });
      panel.schools.forEach(function (item) {
        var id = text(item.id);
        if (!id || known[id] || !panel.schoolAdded[id]) return;
        known[id] = true;
        rows.push({
          id: id,
          full_name: text(item.full_name),
          short_name: text(item.short_name || item.full_name)
        });
      });
      return rows;
    }

    function renderMetaView() {
      var meta = panel.batchMeta || {};
      if (Array.isArray(meta.school_details)) {
        panel.schools = mergeSchools(meta.school_details);
      }
      fields.refresh();
      renderSchools();
      renderTopLines();
    }

    /**
     * 批次元数据还在路上：先把整段临时藏起来。
     * 宁可晚半拍出现，也不要「先空后填」闪一下——字段值只有一次绘制机会。
     */
    function setMetaLoading(on) {
      var node = dom.panelMetaSecEl;
      panel.metaLoading = Boolean(on);
      if (!node) return;
      if (on) {
        if (panel.metaHiddenBefore == null) panel.metaHiddenBefore = Boolean(node.hidden);
        node.hidden = true;
        node.setAttribute("aria-busy", "true");
        node.setAttribute("data-loading", "true");
        return;
      }
      node.hidden = Boolean(panel.metaHiddenBefore);
      panel.metaHiddenBefore = null;
      node.removeAttribute("aria-busy");
      node.removeAttribute("data-loading");
    }

    /** 打字时绝不整块重画：记下焦点与选区，画完原样还回去（「闪」就是这么来的）。 */
    function keepFocus(run) {
      var node = dom.panelMetaSecEl;
      var active = document.activeElement;
      var tracked = (node && active && node.contains(active)) ? active : null;
      var start = -1;
      var end = -1;
      if (tracked) {
        try { start = tracked.selectionStart; end = tracked.selectionEnd; }
        catch (error) { start = -1; }
      }
      run();
      if (!tracked) return;
      if (document.activeElement !== tracked) {
        try { tracked.focus({ preventScroll: true }); }
        catch (error) { try { tracked.focus(); } catch (ignored) { /* 节点已不在 DOM 里 */ } }
      }
      if (start != null && start >= 0 && typeof tracked.setSelectionRange === "function") {
        try { tracked.setSelectionRange(start, end); } catch (error) { /* 非文本输入框 */ }
      }
    }

    function focusInsideMeta() {
      var node = dom.panelMetaSecEl;
      var active = document.activeElement;
      return Boolean(node && active && active !== document.body && node.contains(active));
    }

    function renderBatchMeta() {
      // 打字时只重画值，绝不换掉正在编辑的 DOM：焦点与光标由 keepFocus 兜住。
      keepFocus(renderBatchMetaNow);
    }

    function renderBatchMetaNow() {
      // 元数据没到手就先不画：空值一笔都不许落到输入框里。
      if (panel.metaLoading && text(panel.batchId)) return;
      var meta = panel.batchMeta || {};
      if (text(panel.batchId) !== text(panel.schoolBatchId)) {
        panel.schoolBatchId = text(panel.batchId);
        panel.schoolAdded = {};
        panel.schoolDropped = {};
        panel.bodyAutoSchoolId = "";
        panel.srcParsedName = "";
        panel.srcNameEdited = false;
        uiSchoolDict.resetConflictCheck();
        cancelSchoolConfirm();
        if (dom.panelSchoolInputEl) dom.panelSchoolInputEl.value = "";
      }
      if (panelMetaYearEl) panelMetaYearEl.value = meta.year == null ? "" : text(meta.year);
      if (panelMetaMonthEl) panelMetaMonthEl.value = meta.month == null ? "" : text(meta.month);
      if (panelMetaMockRoundEl) {
        panelMetaMockRoundEl.value = meta.mock_round == null ? "" : text(meta.mock_round);
      }
      var details = Array.isArray(meta.school_details) ? meta.school_details : [];
      panel.schools = mergeSchools(details);
      rememberBodySchool(meta);
      fields.refresh();
      fields.syncFromMeta(meta);
      fields.applyExamLevelCascade();
      panel.lastBody = valueOf("body");
      toggleExamFields();
      fieldRules().reset();
      fields.syncAcademicYear();
      fields.renderBodyRegion();
      renderSchools();
      renderTopLines();
      // 全局设置兜底（学段收年级候选、学科补空）：只在空着时动手，填完照常落库。
      fields.applyGlobalsFallback();
    }

    /** 主体换了一个：历史里记过同一主体的，按字典把学校 ID 自动带出来。 */
    function hydrateGroupSchools(names) {
      var wanted = namesOf(names);
      if (!wanted.length) return Promise.resolve(null);
      return wanted.reduce(function (chain, name) {
        return chain.then(function () {
          return hostCall("meta.schools", { q: name, limit: 5 }).then(function (result) {
            var rows = (result && Array.isArray(result.schools)) ? result.schools : [];
            var hit = rows.filter(function (record) {
              return text(record.short_name) === name || text(record.full_name) === name;
            })[0];
            if (hit) addSchoolRecord(hit);
            return null;
          }, function () { return null; });
        });
      }, Promise.resolve(null)).then(function () {
        renderSchools();
        return null;
      });
    }

    function namesOf(rows) {
      return (rows || []).map(function (row) {
        return text(typeof row === "string" ? row : (row && row.name));
      }).filter(Boolean);
    }

    // ---------- 批次切换 ----------

    function loadBatchMeta(batchId) {
      var id = text(batchId);
      // 同一批回执 + 光标在这一屏里：绝不整段 hidden（焦点当场丢，就是「闪」的根）。
      var typing = id === text(panel.schoolBatchId) && focusInsideMeta();
      panel.batchId = id;
      if (!id) {
        panel.batchCard = null;
        panel.batchMeta = {};
        panel.schools = [];
        setMetaLoading(false);
        renderBatchMeta();
        return Promise.resolve(null);
      }
      if (!typing) setMetaLoading(true);
      return hostCall("pending.batch_list", {}).then(function (result) {
        var cards = (result && Array.isArray(result.batches)) ? result.batches : [];
        var card = null;
        for (var index = 0; index < cards.length; index += 1) {
          if (text(cards[index].batch_id) === id) { card = cards[index]; break; }
        }
        if (!card) return null;
        panel.batchCard = card;
        panel.batchMeta = (card.meta && typeof card.meta === "object") ? card.meta : {};
        if (!typing) setMetaLoading(false);
        // 一次画好：值、字典 ID、卷名全来自 meta_json，不再现场解析。
        renderBatchMeta();
        return card;
      }).catch(function () {
        if (!typing) setMetaLoading(false);
        renderBatchMeta();
        return null;
      });
    }

    function syncBatchContext(batchId) {
      var id = text(batchId);
      if (id === text(panel.batchId) && panel.batchCard) return Promise.resolve(null);
      return loadBatchMeta(id);
    }

    function bindFields() { fields.bindFields(); }

    return {
      applyMetaSync: applyMetaSync,
      applyNameSync: applyNameSync,
      archiveNameOf: archiveNameOf,
      bindFields: bindFields,
      displayNameOf: displayNameOf,
      hydrateGroupSchools: hydrateGroupSchools,
      loadBatchMeta: loadBatchMeta,
      mergeSchools: mergeSchools,
      metaSyncTimer: metaSyncTimer,
      onMetaFieldChange: onMetaFieldChange,
      onSceneChange: onSceneChange,
      parseSourceName: function (raw) { return fields.parseSourceName(raw); },
      queueMetaSync: queueMetaSync,
      refreshDicts: function () { fields.refresh(); },
      renderBatchMeta: renderBatchMeta,
      renderMetaView: renderMetaView,
      renderTopLines: renderTopLines,
      syncBatchContext: syncBatchContext,
      toggleExamFields: toggleExamFields,
    };
  }

  global.JzoEditorStdName = { create: create };
})(window);