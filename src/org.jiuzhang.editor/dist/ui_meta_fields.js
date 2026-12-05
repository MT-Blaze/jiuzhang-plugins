/**
 * ui_meta_fields.js —— 公共元数据的「字段与候选」层：无箭头组合框、字典灌入、原文件名回填。
 *
 * 军令：候选框一律不带原生下拉箭头；打字才弹悬浮列表，点中才绑定字典 ID。
 * 卷名与批次同步在 ui_std_name.js；地区级联在 ui_meta_region.js；这里只管「字段值怎么来、怎么填」。
 *
 * 2026-12-04 用户拍板：参考地区改成省 → 市两级；考试主体改成「学校 / 机构」二段
 * （选学校时把学校 ID 与学校全称一并交给上层）；考试层级只认 7 条字典行，不许自由填。
 */
(function (global) {
  "use strict";

  var EXAM_ALIASES = {
    "模拟考": ["模考", "模拟", "模拟考试", "一模", "二模", "三模",
      "四模", "五模", "六模", "七模", "八模", "九模", "十模"],
    "高考": ["全国卷", "新高考"],
    "学业水平": ["会考", "学考"],
    "月考": ["月测"],
    "周测": ["周考"],
    "开学考": ["摸底考"]
  };

  function create(deps) {
    var panel = deps.coreState.panel;
    var dom = deps.dom;
    var hostCall = deps.hostCall;
    var metaParse = window.JzoEditorMetaParse;
    var MetaCombo = window.JzoEditorMetaCombo;
    var MetaRegion = window.JzoEditorMetaRegion;
    var itemsFromRows = MetaCombo ? MetaCombo.rowsToItems : function () { return []; };
    var namesOf = MetaCombo ? MetaCombo.namesOf : function () { return []; };
    var uniqueNames = MetaCombo ? MetaCombo.uniqueNames : function () { return []; };
    var combos = {};
    var cascade = null;
    var bodyMode = "school";  // school = 学校字典 / org = dict_exam_orgs 与历史值
    var bodySchool = null;
    // 新节点就地取：ui_dom 的依赖表不在本次可写范围，别的模块一行都不用动。
    var cityInput = document.getElementById("epMetaRegionCity");
    var orgInput = document.getElementById("epMetaBodyOrg");
    var segSchoolEl = document.getElementById("epBodySegSchool");
    var segOrgEl = document.getElementById("epBodySegOrg");
    var errorEl = document.getElementById("epMetaError");
    // 2026-12-05：考试主体改成两个大格，学校那一侧多出「全称」与「所在地区」两行；
    // 年份那一行多出「学年」（由年份 + 学期推导，可改）。节点也都就地取。
    var bodyFullInput = document.getElementById("epMetaBodyFull");
    var bodySchoolPane = document.getElementById("epBodySchoolPane");
    var bodyOrgLine = document.getElementById("epBodyOrgLine");
    var bodyRegionEl = document.getElementById("epMetaBodyRegion");
    var bodyRegionTextEl = document.getElementById("epMetaBodyRegionText");
    var academicYearInput = document.getElementById("epMetaAcademicYear");

    function text(value) { return String(value == null ? "" : value).trim(); }

    function valueOf(name) {
      if (name === "body") {
        var active = bodyMode === "org" ? combos.body_org : combos.body;
        return active ? active.getValue() : "";
      }
      // 参考地区对外只有一个值：选了市就是市（更细），只选到省就是省。
      if (name === "region") {
        var city = combos.region_city ? combos.region_city.getValue() : "";
        if (city) return city;
        return combos.region ? combos.region.getValue() : "";
      }
      var instance = combos[name];
      if (instance) return instance.getValue();
      var node = {
        year: dom.panelMetaYearEl,
        month: dom.panelMetaMonthEl,
        mock_round: dom.panelMetaMockRoundEl
      }[name];
      return node ? text(node.value) : "";
    }

    // ---------- 字典行 → 候选项：ID 用字典主键，名字只当文案 ----------

    function dictRows(name) {
      var rows = panel.engineMeta && panel.engineMeta[name];
      return Array.isArray(rows) ? rows : [];
    }

    /**
     * 年级候选按全局设置的「学段」收口：学段=高中 时只留高中那三个年级。
     * 学段没设置（或字典里的行没写 stage）时原样放行——不替老师砍候选。
     */
    function stageGrades(rows) {
      var stage = text(panel.editorStage);
      if (!stage) return rows;
      var kept = (rows || []).filter(function (row) {
        return text(row && row.stage) === stage;
      });
      return kept.length ? kept : rows;
    }

    function examItems() {
      return uniqueNames([namesOf(panel.engineMeta && panel.engineMeta.exam_types),
        panel.history && panel.history.exam_type]).map(function (name) {
        return { id: name, name: name, aliases: EXAM_ALIASES[name] || [] };
      });
    }

    /** 机构候选：字典行带整数 ID，历史值只作名字联想（没有 ID 就不带 ID）。 */
    function orgItems() {
      var items = itemsFromRows(dictRows("exam_orgs"), "机构");
      var seen = {};
      items.forEach(function (item) { seen[item.name] = true; });
      namesOf(panel.history && panel.history.body).forEach(function (name) {
        if (seen[name]) return;
        seen[name] = true;
        items.push({ id: name, name: name, hint: "用过的机构" });
      });
      return items;
    }

    /** 字典是活的：引擎、历史、本批学校任何一处变了，所有候选框跟着换。 */
    function refresh() {
      if (combos.subject) {
        combos.subject.setItems(itemsFromRows(dictRows("subjects"), "", "subject"));
      }
      if (combos.grade) {
        combos.grade.setItems(itemsFromRows(stageGrades(dictRows("grades")), "", "grade"));
      }
      if (combos.semester) {
        combos.semester.setItems(["上学期", "下学期"].map(function (name) {
          return { id: name, name: name, hint: "" };
        }));
      }
      if (combos.exam_level) {
        // 层级只有字典里的 7 条：不掺历史值，也不给清空后重建的机会。
        combos.exam_level.setItems(itemsFromRows(dictRows("exam_levels"), "层级", "exam_level"));
      }
      if (combos.exam_type) combos.exam_type.setItems(examItems());
      if (combos.body) combos.body.setItems(schoolItems());
      if (combos.body_org) combos.body_org.setItems(orgItems());
      if (cascade) {
        if (combos.region) combos.region.setItems(cascade.provinceItems());
        cascade.sync();
      }
    }

    /** 学校候选只放本批已选中的学校；全库检索走 remote（meta.schools）。 */
    function schoolItems() {
      return (panel.schools || []).map(function (school) {
        return {
          id: "school:" + text(school.id),
          name: text(school.short_name || school.full_name),
          full_name: text(school.full_name || school.short_name),
          hint: "学校",
          kind: "school"
        };
      }).filter(function (item) { return Boolean(item.name); });
    }

    function setValue(name, value, id) {
      var instance = combos[name];
      if (!instance) return;
      if (instance.input === document.activeElement) return;
      instance.setValue(text(value), id);
    }

    /** 字典主键 → 名字：批次 meta 只存 ID，界面要显示的那一行字现查。 */
    function dictName(key, id) {
      var rows = dictRows(key) || [], want = text(id);
      for (var i = 0; want && i < rows.length; i += 1) {
        if (text(rows[i].id) === want) return text(rows[i].name);
      }
      return "";
    }


    // ---------- 考试主体：学校 / 机构 二段 ----------

    // 学校那一侧（全称 / 地区回显 / 按名字认学校）在 ui_meta_school.js：
    // 这里只把「怎么读值、怎么写值、什么时候算源换了」交给它。
    var school = window.JzoEditorMetaSchool ? window.JzoEditorMetaSchool.create({
      dom: dom,
      hostCall: hostCall,
      panel: panel,
      valueOf: valueOf,
      setValue: setValue,
      setMode: setBodyMode,
      getMode: function () { return bodyMode; },
      setSchool: function (record) { bodySchool = record || null; },
      onChange: function (record) {
        if (record && typeof deps.onBodySchool === "function") deps.onBodySchool(record);
      }
    }) : null;

    // 学年（年份 + 学期 ↔ 2022-2023）与全局设置兜底（学段 / 学科 / 教材版本）
    // 也在同目录兄弟文件里：这里只把读写与刷新交给它们。
    var year = window.JzoEditorMetaYear ? window.JzoEditorMetaYear.create({
      dom: dom,
      input: academicYearInput,
      getValue: valueOf,
      onCommit: function () { if (typeof deps.onPlainInput === "function") deps.onPlainInput(); }
    }) : null;

    var globals = window.JzoEditorMetaGlobals ? window.JzoEditorMetaGlobals.create({
      hostCall: hostCall,
      panel: panel,
      dictName: dictName,
      getValue: valueOf,
      setValue: setValue,
      refresh: function () { refresh(); },
      onChange: function () { if (typeof deps.onChange === "function") deps.onChange(); }
    }) : null;

    // 原文件名回填、类型归一、层级级联都在 ui_meta_parse.js：这里只接回调。
    var parseFields = window.JzoEditorMetaParseFields ? window.JzoEditorMetaParseFields.create({
      dom: dom,
      metaParse: metaParse,
      valueOf: valueOf,
      setValue: setValue,
      setBodyMode: setBodyMode,
      setSchool: function (record) { bodySchool = record || null; },
      parseDictNames: function () {
        return {
          grades: namesOf(dictRows("grades")),
          subjects: namesOf(dictRows("subjects")),
          regions: uniqueNames([dictRows("regions")]
            .concat([panel.history && panel.history.region]))
        };
      },
      setRegion: function (name) { if (cascade) cascade.setByName(name); },
      onChange: function () { if (typeof deps.onChange === "function") deps.onChange(); },
      resolveSchool: function (name) { if (school) school.resolveParsed(name); }
    }) : null;

    var normalizeExamType = parseFields ? parseFields.normalizeExamType
      : function (value) { return text(value); };

    function applyExamLevelCascade() {
      if (parseFields) parseFields.applyExamLevelCascade();
    }

    function onExamTypeAccept(item, typed) {
      if (parseFields) parseFields.onExamTypeAccept(item, typed);
    }
    // 模块缺席（文件没引到）时一律退化成空动作：面板别因为一个可选模块白屏。
    function setBodyMode(mode, options) {
      bodyMode = mode === "org" ? "org" : "school";
      var settings = options || {};
      if (segSchoolEl) {
        segSchoolEl.classList.toggle("is-on", bodyMode === "school");
        segSchoolEl.setAttribute("aria-checked", bodyMode === "school" ? "true" : "false");
      }
      if (segOrgEl) {
        segOrgEl.classList.toggle("is-on", bodyMode === "org");
        segOrgEl.setAttribute("aria-checked", bodyMode === "org" ? "true" : "false");
      }
      // 两块大格各带一块面板：学校那侧三行（简称 / 全称 / 地区），机构那侧一行。
      if (bodySchoolPane) bodySchoolPane.hidden = bodyMode !== "school";
      if (bodyOrgLine) bodyOrgLine.hidden = bodyMode !== "org";
      if (dom.panelMetaBodyEl) dom.panelMetaBodyEl.hidden = bodyMode !== "school";
      if (orgInput) orgInput.hidden = bodyMode !== "org";
      if (!settings.silent) {
        // 换来源就清掉另一边：留着会拼出两截主体。
        if (bodyMode === "org") {
          if (combos.body) combos.body.clear();
          bodySchool = null;
          if (school) school.setFullName("");
        } else if (combos.body_org) {
          combos.body_org.clear();
        }
        if (school) school.renderRegion();
        if (typeof deps.onChange === "function") deps.onChange();
      }
    }

    function syncFromMeta(meta) {
      setValue("subject", text(meta.subject) || dictName("subjects", meta.subject_id),
        meta.subject_id);
      setValue("grade", text(meta.grade) || dictName("grades", meta.grade_id), meta.grade_id);
      setValue("semester", meta.semester);
      setValue("exam_level", text(meta.exam_level) || dictName("exam_levels", meta.exam_level_id), meta.exam_level_id);
      setValue("exam_type", normalizeExamType(text(meta.exam_type) || dictName("exam_types", meta.exam_type_id)), meta.exam_type_id);
      // 地区：先认省，再认市；老草稿里可能只有「哈尔滨」这种市级名字。
      cascade && cascade.setByName(text(meta.region) || dictName("regions", meta.region_id));
      syncBodyFromMeta(meta);
    }
    function syncBodyFromMeta(meta) {
      var body = text(meta.body);
      var orgName = text(meta.exam_org_name);
      // 名称不落库：只有 school_ids 时，用回执的学校明细把主体摆回去。
      var primary = text(meta.school_id) || text((meta.school_ids || [])[0]);
      (Array.isArray(meta.school_details) ? meta.school_details : []).forEach(function (row) {
        if (!body && primary && text(row && row.id) === primary) {
          body = text(row.short_name || row.full_name);
          orgName = orgName || text(row.full_name || body);
        }
      });
      var known = null;
      (panel.schools || []).forEach(function (school) {
        if (!body) return;
        if (text(school.short_name) === body || text(school.full_name) === body) known = school;
      });
      if (known) {
        bodySchool = {
          id: text(known.id),
          full_name: text(known.full_name || known.short_name),
          short_name: text(known.short_name || known.full_name)
        };
        setBodyMode("school", { silent: true });
        setValue("body", bodySchool.short_name);
        if (school) school.setFullName(bodySchool.full_name);
        if (school) school.renderRegion();
        return;
      }
      if (!body) {
        bodySchool = null;
        setBodyMode(text(meta.exam_org_id) ? "org" : "school", { silent: true });
        setValue("body", "");
        if (combos.body_org) setValue("body_org", "");
        if (school) school.setFullName("");
        if (school) school.renderRegion();
        return;
      }
      // 不是学校就是机构（联盟 / 教育局）：老草稿的「三省六校」也走这里。
      bodySchool = null;
      setBodyMode("org", { silent: true });
      setValue("body", "");
      setValue("body_org", orgName || body);
      if (school) school.setFullName("");
      if (school) school.renderRegion();
    }


    function makeCombo(name, input, options) {
      if (!input || !MetaCombo) return null;
      var settings = options || {};
      var instance = MetaCombo.create({
        input: input,
        strict: settings.strict !== false,
        allowFreeText: Boolean(settings.allowFreeText),
        preferRemote: Boolean(settings.preferRemote),
        emptyText: settings.emptyText,
        // 只有「主体·学校」连学校字典：否则市候选里会混进同名的学校行。
        remote: settings.remote || (settings.preferRemote
          ? function (query, done) { if (school) school.remote(query, done); else done([]); }
          : null),
        onAccept: settings.onAccept,
        onChange: deps.onChange
      });
      combos[name] = instance;
      return instance;
    }

    function bindBodySegment() {
      if (segSchoolEl) {
        segSchoolEl.addEventListener("click", function () {
          setBodyMode("school");
        });
      }
      if (segOrgEl) {
        segOrgEl.addEventListener("click", function () {
          setBodyMode("org");
        });
      }
    }

    function bindFields() {
      makeCombo("subject", dom.panelMetaSubjectEl, {});
      makeCombo("grade", dom.panelMetaGradeEl, {});
      makeCombo("semester", dom.panelMetaSemesterEl, {});
      // 层级必填且只认 7 条字典行：strict + 不许手填。
      makeCombo("exam_level", dom.panelMetaExamLevelEl, {
        strict: true,
        allowFreeText: false,
        emptyText: "层级只能从字典里选"
      });
      // 类型允许手填：后端会归一去重建档，前端不许在失焦时把字清掉。
      makeCombo("exam_type", dom.panelMetaExamTypeEl, {
        strict: false,
        allowFreeText: true,
        onAccept: onExamTypeAccept
      });
      // 参考地区：省允许手填（老草稿的「黑吉辽」要留得住），市严格走 level2。
      makeCombo("region", dom.panelMetaRegionEl, {
        strict: false,
        allowFreeText: true,
        emptyText: "字典里没有这个省",
        onAccept: function () { if (cascade) cascade.onProvinceAccept(); }
      });
      makeCombo("region_city", cityInput, {
        strict: true,
        allowFreeText: false,
        emptyText: "这个省下面没有可选城市"
      });
      if (MetaRegion) {
        cascade = MetaRegion.create({
          province: combos.region,
          city: combos.region_city,
          rows: function () { return dictRows("regions"); },
          onChanged: function () { deps.onChange(); }
        });
      }
      // 主体·学校：学校字典可搜；主体·机构：dict_exam_orgs 与历史值，允许手打新机构。
      makeCombo("body", dom.panelMetaBodyEl, {
        strict: false,
        allowFreeText: true,
        preferRemote: true,
        emptyText: "学校字典里没有这一所",
        onAccept: function (item, typed) { if (school) school.accept(item, typed); }
      });
      makeCombo("body_org", orgInput, {
        strict: false,
        allowFreeText: true,
        emptyText: "没有这个机构，确认后按手填主体记住"
      });
      bindBodySegment();
      // 全称可改：老师改完就算「考试主体的规范名」，落库时进 exam_org_name。
      if (bodyFullInput) {
        bodyFullInput.addEventListener("input", function () {
          if (bodySchool) bodySchool.full_name = text(bodyFullInput.value);
          if (typeof deps.onChange === "function") deps.onChange();
        });
        bodyFullInput.addEventListener("blur", function () {
          var value = text(bodyFullInput.value);
          if (bodySchool && !value) {
            // 清空全称不算改：退回字典里那一行的全称。
            bodySchool.full_name = bodySchool.short_name;
            if (school) school.setFullName(bodySchool.full_name);
          }
          if (typeof deps.onChange === "function") deps.onChange();
        });
      }
      // 学年在 ui_meta_year.js：年份 + 学期 ↔ 区间，改学年反推年份。
      if (year) year.bindYear();
      [dom.panelMetaYearEl, dom.panelMetaMonthEl, dom.panelMetaMockRoundEl]
        .forEach(function (node) {
          if (!node) return;
          node.addEventListener("input", deps.onPlainInput);
          node.addEventListener("change", deps.onPlainInput);
        });
      if (dom.panelSrcNameEl) {
        dom.panelSrcNameEl.addEventListener("input", deps.onSourceEdited);
        dom.panelSrcNameEl.addEventListener("blur", deps.onSourceBlur);
        dom.panelSrcNameEl.addEventListener("keydown", function (event) {
          // 卷名是一段文字、不是多行输入：回车等于「改完了」，不许把换行塞进名字。
          if (event.key === "Enter") {
            event.preventDefault();
            dom.panelSrcNameEl.blur();
          }
        });
      }
      refresh();
    }

    /** 字典主键：只有真正的字典行才带数字 ID，历史值/手填值一律不带。 */
    function idOf(name) {
      var combo = name === "body" ? null : combos[name];
      if (!combo) return null;
      var item = combo.getItem();
      var raw = item && item.id;
      if (raw == null || String(raw).trim() === "") return null;
      var number = Number(raw);
      return isFinite(number) && number > 0 ? number : null;
    }

    /** 提交体里的字典主键；没选中字典行就是空串，后端据此回退到名字。 */
    function metaIds() {
      var regionId = idOf("region_city") || idOf("region");
      return {
        region_id: regionId || "",
        exam_level_id: idOf("exam_level") || "",
        exam_type_id: idOf("exam_type") || "",
        subject_id: idOf("subject") || "",
        grade_id: idOf("grade") || "",
        school_id: bodyMode === "school" && bodySchool ? text(bodySchool.id) : "",
        exam_org_id: bodyMode === "org" ? (idOf("body_org") || "") : ""
      };
    }

    /** 题库落 dict_exam_orgs 的规范名：选了学校就是学校全称，机构就是机构名。 */
    function orgName() {
      if (bodyMode === "org") return combos.body_org ? combos.body_org.getValue() : "";
      // 全称那一行是老师可改的：改了就以它为准（它就是考试主体的规范名）。
      var full = bodyFullInput ? text(bodyFullInput.value) : "";
      if (full) return full;
      if (bodySchool) {
        // 手打命中字典时 bodySchool 可能只有简称：全称优先，没有就用界面上的字。
        return text(bodySchool.full_name || bodySchool.short_name || valueOf("body"));
      }
      return valueOf("body");
    }

    // ---------- 保存前拦截 ----------

    function showError(message) {
      var text = String(message || "");
      if (errorEl) {
        errorEl.textContent = text;
        errorEl.hidden = !text;
      }
    }

    function clearError() {
      if (!errorEl) return;
      errorEl.textContent = "";
      errorEl.hidden = true;
    }

    /** 层级的候选名单：判断「填的是不是字典里的那一档」用，不再靠输入框的字面。 */
    function levelNames() {
      return namesOf(dictRows("exam_levels"));
    }

    return {
      applyExamLevelCascade: applyExamLevelCascade,
      applyGlobalsFallback: function () { return globals ? globals.apply() : Promise.resolve(null); },
      applyParsed: function (parsed) { if (parseFields) parseFields.apply(parsed); },
      bindFields: bindFields,
      clearError: clearError,
      levelNames: levelNames,
      showError: showError,
      getIds: metaIds,
      getValue: valueOf,
      normalizeExamType: normalizeExamType,
      orgName: orgName,
      parseSourceName: function (raw) { return parseFields ? parseFields.parseSourceName(raw) : {}; },
      refresh: refresh,
      renderBodyRegion: function () { if (school) school.renderRegion(); },
      syncAcademicYear: function () { if (year) year.sync(); },
      setBodyMode: setBodyMode,
      setValue: setValue,
      syncFromMeta: syncFromMeta,
    };
  }

  global.JzoEditorMetaFields = { create: create };
})(window);