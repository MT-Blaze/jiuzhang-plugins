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
    var dockWarn = deps.dockWarn;
    var errorDetail = deps.errorDetail;
    var hostCall = deps.hostCall;
    var panelSay = deps.panelSay;
    var refreshBatches = deps.refreshBatches;
    var renderFoldSummary = deps.renderFoldSummary;

    var panelSrcNameEl = dom.panelSrcNameEl;
    var panelMetaYearEl = dom.panelMetaYearEl;
    var panelMetaMonthEl = dom.panelMetaMonthEl;
    var panelMetaMockRoundEl = dom.panelMetaMockRoundEl;
    var metaSyncTimer = 0;
    // 面板里现在摆着的是哪一批的 meta（2026-12-06 现场事故的守卫）：切批途中、这一批
    // 还没加载完时，任何自动同步都不许发——上一批排队的同步曾经把 B-001 的地区写进 B-002。
    var metaBatchId = "";
    var metaRules = null;
    var panelMetaFillNoteEl = dom.panelMetaFillNoteEl;
    // 降级补全的短轮询：字典慢过 100ms 预算时，后台补写可能比这一帧晚到。
    // 只在这段时间里轻量刷新这一批的 meta，补完就停，不做常驻定时器。
    var FILL_POLL_LIMIT = 32;
    var fillPollTimer = 0;
    var fillPollCount = 0;
    var fillPollBusy = false;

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
      // 「按月份推算，可改」那行小字已删（2026-12-05）：不再把 hintEl 交给 ui_meta_hist。
      return metaRules || (metaRules = window.JzoEditorMetaHist.fieldRules({
        fields: fields,
        dom: dom,
        panel: panel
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

    /**
     * 类型还没定：输入框空着、批次上也还没存过类型。
     * 矩阵对「空类型」是按有学期算的（月份推学期与保存都要它），所以这里只补
     * 「一进面板先不摆学期框」这一初始态——类型一定下来，显隐照旧交回矩阵。
     */
    function examTypeUndecided() {
      var raw = valueOf("exam_type");
      if (!raw && panel.batchMeta) raw = panel.batchMeta.exam_type;
      return !text(raw);
    }

    function toggleExamFields() {
      fieldRules().toggle();
      if (examTypeUndecided() && dom.panelSemesterFieldEl) dom.panelSemesterFieldEl.hidden = true;
    }

    /**
     * 收起即清空：月份 / 轮次被类型收走时，框里的旧值一个都不许留着。
     * 光靠回执抹（meta.month 回空）会留下「已经收起、字还在」的一瞬，
     * 老师若这时按【确定】，看到的是一个月份但保存的是空——这里当场清掉。
     */
    function dropHiddenValues() {
      if (dom.panelMonthFieldEl && dom.panelMonthFieldEl.hidden && panelMetaMonthEl) {
        panelMetaMonthEl.value = "";
      }
      if (dom.panelMockRoundFieldEl && dom.panelMockRoundFieldEl.hidden && panelMetaMockRoundEl) {
        panelMetaMockRoundEl.value = "";
      }
    }

    // ---------- 考试主体：只有一所学校（机构下线） ----------

    /**
     * 选中一所学校：本批的学校名单**整条换成这一所**（单校约束），
     * 再排一次整批同步。以前的 addSchoolRecord 是往名单里追加，现在没有第二格。
     */
    function bindBodySchool(record) {
      if (!record || !record.id) return;
      var id = text(record.id);
      panel.schools = [{
        id: id,
        full_name: text(record.full_name || record.short_name),
        short_name: text(record.short_name || record.full_name)
      }];
      // 本地先记一笔：这所还没进回执快照，晚到的旧回执不许把它抹掉。
      panel.schoolAdded[id] = true;
      delete panel.schoolDropped[id];
      panel.bodyAutoSchoolId = id;
      fields.refresh();
      queueMetaSync();
    }

    /** 简称写回字典以后：名单里那一条换字，再排一次同步。 */
    function renameBodySchool(record) {
      if (!record || !record.id) return;
      (panel.schools || []).forEach(function (item) {
        if (text(item.id) !== text(record.id)) return;
        item.full_name = text(record.full_name || item.full_name);
        item.short_name = text(record.short_name || item.short_name);
      });
      panel.bodyAutoSchoolId = text(record.id);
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
        // 底部常驻说明已删：这个槽只当场写「已封存 / 层级还没选」，补齐后就把错误话术收回。
        if (dom.panelMetaConfirmNoteEl) {
          dom.panelMetaConfirmNoteEl.textContent = "";
        }
        if (examLevelBlocked) {
          examLevelBlocked = false;
          panelSay("考试层级补上了，点【确定】就能存。", "info", "idle");
        }
      }
      // 主体换了一所：名单跟着选中那一所走（单校），不再按历史「主体 → 多校名单」回灌。
      panel.lastBody = valueOf("body");
      toggleExamFields();
      dropHiddenValues();
      fieldRules().syncFromMonth();
      // 年份 / 学期一变：学年跟着重算（学校那块只读的地区回显已随那一行一起删掉）。
      fields.syncAcademicYear();
      fields.renderBodyRegion();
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

    /** 考试主体只许一所学校：最多一个 ID，多出来的（老草稿）一律不收。 */
    function schoolIds() {
      return panel.schools.map(function (item) { return text(item.id); })
        .filter(Boolean).slice(0, 1);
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
        exam_level: examLevel,
        exam_type: examType,
        month: window.JzoEditorMetaHist.monthApplies(examType) ? valueOf("month") : "",
        mock_round: window.JzoEditorMetaHist.isMockType(examType) ? valueOf("mock_round") : "",
        // 学期只送给有学期的类型：竞赛/自招/强基/模拟考/高考一律强制清空。
        semester: window.JzoEditorMetaHist.semesterApplies(examType) ? valueOf("semester") : "",
        subject: valueOf("subject"),
        // 考试主体只许一所学校：长度恒 ≤ 1。
        school_ids: schoolIds()
      };
      // 字典主键：地区 / 层级 / 类型 / 学科 / 年级 / 学校各一枚，后端优先按它们落外键。
      // 机构下线（2026-12-05）：exam_org_id / exam_org_name 一个都不发，
      // 题库侧要的规范名由后端按 school_id 现查学校全称。
      Object.keys(ids).forEach(function (key) {
        payload[key] = national && (key === "region_id" || key === "school_id")
          ? "" : ids[key];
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
      // 切批 / 这一批的 meta 还没加载好：一个字节都不发（见 metaBatchId 的注释）。
      if (panel.metaLoading || text(metaBatchId) !== text(panel.batchId)) {
        return Promise.resolve(null);
      }
      window.clearTimeout(metaSyncTimer);
      return sendMeta(metaPayload(examLevel));
    }

    /**
     * 改卷名：不受「考试层级必填」闸门影响。名字是老师当场定的正式名，
     * 先落库、再补层级；其余公共字段按当前面板值一并带上，不丢已有值。
     */
    function applyNameSync() {
      if (!panel.batchId) return Promise.resolve(null);
      // 同 applyMetaSync：meta 还没属于这一批时，改名也只会把上一批的整份字段带过去。
      if (panel.metaLoading || text(metaBatchId) !== text(panel.batchId)) {
        return Promise.resolve(null);
      }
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
     * 回执里的学校明细 → 本批的「那一所」学校（单校约束：只留第一条）。
     * 回执只当加法：老师刚选中的学校还没进快照，晚到的旧回执不许把它抹掉；
     * 老师亲手换掉的那所也不许被旧回执请回来。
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
          short_name: text(item && (item.short_name || item.full_name)),
          region: text(item && item.region),
          province: text(item && item.province),
          region_id: item && item.region_id != null ? item.region_id : null,
          has_short: item && item.has_short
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
      return rows.slice(0, 1);
    }

    function renderMetaView() {
      var meta = panel.batchMeta || {};
      if (Array.isArray(meta.school_details)) {
        panel.schools = mergeSchools(meta.school_details);
      }
      fields.refresh();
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

    // 加载态是谁点亮的：只有点亮它的那一次请求才有权复位。
    // 晚到的旧响应（切批 / 回执不是这一批）如果无脑复位，会把后一批正在等的 loading
    // 提前抹掉，面板先闪出上一批的值；反过来漏了复位，metaLoading 就永远停在 true——
    // 面板整段 hidden、自动同步全部静默停摆，还不报错（2026-12-07 现场事故）。
    var metaLoadSeq = 0;
    var metaLoadingOwner = 0;

    function beginMetaLoading() {
      metaLoadSeq += 1;
      metaLoadingOwner = metaLoadSeq;
      setMetaLoading(true);
      return metaLoadSeq;
    }

    /** 只复位自己点亮的加载态：没点亮（silent / 打字中）或已被新请求接管就一个字节都不动。 */
    function endMetaLoading(token) {
      if (!token || token !== metaLoadingOwner) return;
      metaLoadingOwner = 0;
      setMetaLoading(false);
    }

    /** 面板归零（批次清空）用：加载态一律收干净，不管是谁点亮的。 */
    function clearMetaLoading() {
      metaLoadingOwner = 0;
      setMetaLoading(false);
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
        stopFillPoll();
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
      dropHiddenValues();
      fieldRules().reset();
      fields.syncAcademicYear();
      fields.renderBodyRegion();
      renderTopLines();
      // 全局设置兜底（学段收年级候选、学科补空）：只在空着时动手，填完照常落库。
      fields.applyGlobalsFallback();
      renderFillState(meta);
    }

    // ---------- 批次切换 ----------

    function autofillMissing(meta) {
      if (!meta) return true;
      var hasRegion = Boolean(meta.region_id || text(meta.region));
      var hasSchool = Boolean(meta.school_id
        || (Array.isArray(meta.school_ids) && meta.school_ids.length));
      var hasLevel = Boolean(meta.exam_level_id || text(meta.exam_level));
      return !(hasRegion && hasSchool && hasLevel);
    }

    /** 还在补，而且确实还有缺的字典字段：老师手填齐了就不必再提示 / 轮询。 */
    function autofillDegraded(meta) {
      var block = meta && meta.autofill;
      return Boolean(block && block.degraded) && autofillMissing(meta);
    }

    function stopFillPoll() {
      if (fillPollTimer) {
        window.clearTimeout(fillPollTimer);
        fillPollTimer = 0;
      }
      fillPollCount = 0;
      fillPollBusy = false;
    }

    /**
     * 降级补全的短轮询：只在 meta.autofill.degraded 为真时跑，补完即停。
     * 走 silent 模式——不藏整段、不摆加载态，老师正在看 / 正在填的字段不闪。
     */
    function pollFillOnce(batchId) {
      if (!batchId || fillPollTimer || fillPollBusy) return;
      if (fillPollCount >= FILL_POLL_LIMIT) return;
      fillPollTimer = window.setTimeout(function () {
        fillPollTimer = 0;
        if (text(panel.batchId) !== batchId) { stopFillPoll(); return; }
        fillPollCount += 1;
        fillPollBusy = true;
        loadBatchMeta(batchId, { silent: true }).then(function (card) {
          fillPollBusy = false;
          if (card && autofillDegraded(panel.batchMeta)) {
            // 补写窗口走完仍然缺：改口径为「没补全」，别一直说「还在补」。
            if (fillPollCount >= FILL_POLL_LIMIT) renderFillState(panel.batchMeta);
            else pollFillOnce(batchId);
          } else {
            stopFillPoll();
          }
        }, function () {
          fillPollBusy = false;
          pollFillOnce(batchId);
        });
      }, 1000);
    }

    function renderFillState(meta) {
      var degraded = autofillDegraded(meta);
      var exhausted = degraded && fillPollCount >= FILL_POLL_LIMIT;
      if (panelMetaFillNoteEl) {
        panelMetaFillNoteEl.hidden = !degraded;
        panelMetaFillNoteEl.textContent = !degraded ? ""
          : exhausted
            ? "● 元数据没补全：字典读取超时，请手动填写学校 / 地区 / 考试层级"
            : "● 元数据补全中：学校 / 地区 / 考试层级稍后自动填上";
      }
      if (degraded && text(panel.batchId)) pollFillOnce(text(panel.batchId));
      else if (!degraded) stopFillPoll();
    }

    function loadBatchMeta(batchId, options) {
      var silent = Boolean(options && options.silent);
      var id = text(batchId);
      if (id !== text(panel.batchId)) {
        // 切批：上一批排队的自动同步当场作废，并标明「这一批的 meta 还没到手」。
        window.clearTimeout(metaSyncTimer);
        metaSyncTimer = 0;
        metaBatchId = "";
      }
      // 同一批回执 + 光标在这一屏里：绝不整段 hidden（焦点当场丢，就是「闪」的根）。
      var typing = id === text(panel.schoolBatchId) && focusInsideMeta();
      panel.batchId = id;
      if (!id) {
        panel.batchCard = null;
        panel.batchMeta = {};
        panel.schools = [];
        metaBatchId = "";
        clearMetaLoading();
        stopFillPoll();
        renderBatchMeta();
        return Promise.resolve(null);
      }
      var loadingToken = 0;
      if (!typing && !silent) loadingToken = beginMetaLoading();
      return hostCall("pending.batch_list", {}).then(function (result) {
        var card = null;
        // 每一条 return 路径（拿不到卡片 / 回执回来时已经换批 / 正常落到这一批）
        // 都必须把加载态还回去，否则 metaLoading 卡在 true，面板整段 hidden 且不报错。
        try {
          var cards = (result && Array.isArray(result.batches)) ? result.batches : [];
          for (var index = 0; index < cards.length; index += 1) {
            if (text(cards[index].batch_id) === id) { card = cards[index]; break; }
          }
          if (!card) return null;
          // 静默轮询与切批可能同时在飞：响应回来时已经换了一批就丢弃，
          // 不许上一批的 meta 把老师刚打开的这一批覆盖掉。
          if (text(panel.batchId) !== id) return null;
          panel.batchCard = card;
          panel.batchMeta = (card.meta && typeof card.meta === "object") ? card.meta : {};
          // 从这一刻起，面板上的值与自动同步都只属于这一批。
          metaBatchId = id;
        } finally {
          // 先复位再画：renderBatchMetaNow 在 metaLoading 为真时会整段不画。
          endMetaLoading(loadingToken);
          // 换批后的旧响应：新批的 meta 早在「列表选中」那一刻就由 claimBatchMeta 认领好了
          // （metaBatchId 与 panel.batchId 对得上），只是当时 metaLoading 还是 true，那次重画
          // 被挡掉。这里补画一次：否则面板虽然可见，输入框里还是上一批的值，下一次自动同步
          // 就会把上一批的值写进新批——跨批污染正是 metaBatchId 守卫要拦的东西。
          // 后一批自己的 loading 还在飞时 metaBatchId 已被清空，此处不画，也不抢它的加载态。
          if (text(panel.batchId) !== id && text(metaBatchId) === text(panel.batchId)) {
            renderBatchMeta();
          }
        }
        // 一次画好：值、字典 ID、卷名全来自 meta_json，不再现场解析。
        renderBatchMeta();
        return card;
      }).catch(function () {
        endMetaLoading(loadingToken);
        renderBatchMeta();
        return null;
      });
    }

    /**
     * 面板自己接管了某一批：把这一批 meta 的所有权认领回来。
     *
     * 列表选中（ui_panel.js 的 applyListSelection）与「同一批再点一次」（syncBatchContext
     * 早退）都是面板直接换上这一批的卡片与 meta、不经过 loadBatchMeta。不认领的话
     * metaBatchId 会一直停在上一批（或空着），这一批自己的自动同步全被当成串批静默丢掉。
     * 只有面板上的卡片确实是这一批时才认领——「同一批」这个前提不许放宽成猜测。
     */
    function claimBatchMeta(batchId) {
      var id = text(batchId);
      if (id && !(panel.batchCard && text(panel.batchCard.batch_id) === id)) return false;
      if (id !== text(panel.batchId)) return false;
      metaBatchId = id;
      return true;
    }

    function syncBatchContext(batchId) {
      var id = text(batchId);
      // 同一批再点一次不算切批，但必须把这一批的 meta 所有权认领回来：
      // 列表选中已经用卡片 meta 把面板摆好了，这里不认领，自动同步一个字节都不发。
      if (id === text(panel.batchId) && panel.batchCard
          && text(panel.batchCard.batch_id) === id) {
        claimBatchMeta(id);
        return Promise.resolve(null);
      }
      return loadBatchMeta(id);
    }

    function bindFields() { fields.bindFields(); }

    return {
      applyMetaSync: applyMetaSync,
      bindFields: bindFields,
      claimBatchMeta: claimBatchMeta,
      displayNameOf: displayNameOf,
      loadBatchMeta: loadBatchMeta,
      onMetaFieldChange: onMetaFieldChange,
      queueMetaSync: queueMetaSync,
      refreshDicts: function () { fields.refresh(); },
      renderBatchMeta: renderBatchMeta,
      syncBatchContext: syncBatchContext,
    };
  }

  global.JzoEditorStdName = { create: create };
})(window);