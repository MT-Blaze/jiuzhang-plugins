/**
 * ui_meta_fields.js —— 公共元数据的「字段与候选」层：无箭头组合框、字典灌入、原文件名回填。
 *
 * 军令：候选框一律不带原生下拉箭头；打字才弹悬浮列表，点中才绑定字典 ID。
 * 卷名与批次同步在 ui_std_name.js；地区级联在 ui_meta_region.js；这里只管「字段值怎么来、怎么填」。
 *
 * 2026-12-04 用户拍板：参考地区改成省 → 市两级；考试层级只认 7 条字典行，不许自由填。
 * 2026-12-05 用户拍板：**机构整个下线**——考试主体只有「一所学校」，没有二选一，
 * 也不再有 dict_exam_orgs 那一套；状态只此一份，回执重绘不会把来源改回去。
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
    // 参考地区的使用频次（只影响候选排序）：实现住在 ui_meta_rank.js。
    var regionPicks = window.JzoEditorMetaRank
      ? window.JzoEditorMetaRank.createRegionPicks({ hostCall: hostCall })
      : null;
    // 最近一次**本机发出去**的地区主键（连批次一起记）：回执只是慢半拍的旧账，
    // 它带着的若正是本机刚发的那一条，就不要再推回级联——否则老师连着选
    // 省 → 市 → 县区时，省那一版的回执会把刚选好的市 / 县区当场抹掉。
    var sentRegion = { batch: "", id: null };
    // 考试主体只有一个来源：一所学校。机构（dict_exam_orgs）2026-12-05 整块下线，
    // 这里**不再有 bodyMode 这类两处维护的状态**——那正是「点机构闪一下又跳回学校」的根：
    // 一次点击改了 state，下一次回执重绘 syncBodyFromMeta 又把来源重置回 school。
    var bodySchool = null;
    // 新节点就地取：ui_dom 的依赖表不在本次可写范围，别的模块一行都不用动。
    var cityInput = document.getElementById("epMetaRegionCity");
    var errorEl = document.getElementById("epMetaError");
    // 学年那一格（由年份 + 学期推导，可改）就地取。
    var academicYearInput = document.getElementById("epMetaAcademicYear");

    function text(value) { return String(value == null ? "" : value).trim(); }

    // ---------- 参考地区频次：只影响排序（读写实现在 ui_meta_rank.js） ----------

    function regionPickOf(item) { return regionPicks ? regionPicks.countOf(item) : 0; }
    function noteRegionPick(item) { if (regionPicks) regionPicks.note(item); }
    function loadRegionPicks() { if (regionPicks) regionPicks.load(); }

    function valueOf(name) {
      if (name === "body") return combos.body ? combos.body.getValue() : "";
      if (name === "region") {
        // 地区这一格对外只有一个值：三级里最深的那一级。选到县区时由级联拼成
        // 「省 + 县」（黑龙江肇州），与 upsert_school 的 region 反查口径一致；
        // 级联没建起来（脚本缺一支）时退回省 / 市两根输入框的老读法。
        if (cascade) return cascade.regionText();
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
      // 拼音只在字典行上有（历史值没有字典行，也就没有拼音）：按当前字典现建
      // 「名字 → 拼音」对照，绝不在前端写死一份拼音表。
      // 候选项的 id 必须是**字典真主键**：以前拿名字当 id，老师手选「月考」以后
      // idOf() 认不出正数主键 → 提交体里 exam_type_id 恒为 null，保存一次就把预填的
      // 类型洗成手动值。历史值没有字典行时才退回名字（走老草稿那条路）。
      var spells = {};
      var ids = {};
      dictRows("exam_types").forEach(function (row) {
        var name = text(row && row.name);
        if (!name) return;
        ids[name] = row && row.id != null && text(row.id) !== "" ? row.id : "";
        spells[name] = {
          initials: text(row && row.initials).toLowerCase(),
          pinyin: text(row && row.pinyin).toLowerCase()
        };
      });
      return uniqueNames([namesOf(panel.engineMeta && panel.engineMeta.exam_types),
        panel.history && panel.history.exam_type]).map(function (name) {
        var item = { id: ids[name] || name, name: name, aliases: EXAM_ALIASES[name] || [] };
        var spell = spells[name];
        if (spell && spell.initials) item.initials = spell.initials;
        if (spell && spell.pinyin) item.pinyin = spell.pinyin;
        return item;
      });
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

    /** 字典名字 → 主键：只认当前字典里的那一行；历史值没有字典行就回空串。 */
    function dictIdOf(key, name) {
      var rows = dictRows(key) || [], want = text(name);
      for (var i = 0; want && i < rows.length; i += 1) {
        if (text(rows[i].name) === want) return rows[i].id;
      }
      return "";
    }


    // ---------- 考试主体：只有一所学校 ----------

    // 学校那一格（全称 / 地区回显 / 按名字认学校）在 ui_meta_school.js：
    // 这里只把「怎么读值、怎么写值」交给它；来源没有第二档，也就没有模式可切。
    var school = window.JzoEditorMetaSchool ? window.JzoEditorMetaSchool.create({
      dom: dom,
      hostCall: hostCall,
      panel: panel,
      valueOf: valueOf,
      setValue: setValue,
      setSchool: function (record) { bodySchool = record || null; },
      // 选中学校后地区级联往上填：市级 → 自动带出父省，与文件名预填同一条路。
      setRegion: function (name) { if (cascade) cascade.setByName(name); },
      getRegion: function () { return valueOf("region"); },
      getProvince: function () { return combos.region ? combos.region.getValue() : ""; },
      onChange: function (record) {
        if (record && typeof deps.onBodySchool === "function") deps.onBodySchool(record);
      },
      // 简称写回字典：明细学校那一份记录要跟着换字，再排一次整批同步。
      onRenamed: function (record) {
        if (typeof deps.onBodySchoolRename === "function") deps.onBodySchoolRename(record);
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
      // ui_meta_parse 归一后把「名字」当 id 传下去（历史写法）：这里按字典把真主键补回来。
      // 少了这一步，老师手打「月考」再失焦，候选绑定就被换成 {id:"月考"}，
      // idOf() 认不出正数主键 → 提交体里 exam_type_id 恒为空。
      var name = valueOf("exam_type");
      var id = dictIdOf("exam_types", name);
      if (text(id) !== "") setValue("exam_type", name, id);
    }
    /**
     * 换来源这件事已经不存在了（机构下线）：保留这个名字只为兼容 ui_meta_parse.js
     * 里那两处历史调用（文件名解析把 data.body 当机构填）。现在它是**空动作**——
     * 没有模式可切，也就没有「刚点完又被回执改回去」的余地。
     */
    function setBodyMode() {}

    function syncFromMeta(meta) {
      setValue("subject", text(meta.subject) || dictName("subjects", meta.subject_id),
        meta.subject_id);
      setValue("grade", text(meta.grade) || dictName("grades", meta.grade_id), meta.grade_id);
      setValue("semester", meta.semester);
      setValue("exam_level", text(meta.exam_level) || dictName("exam_levels", meta.exam_level_id), meta.exam_level_id);
      setValue("exam_type", normalizeExamType(text(meta.exam_type) || dictName("exam_types", meta.exam_type_id)), meta.exam_type_id);
      // 地区：先认省，再认市，再认县区；老草稿里可能只有「哈尔滨」这种市级名字。
      // 回执若是本机刚发出去的那一版（主键对得上），级联里已经是它，不再回推。
      var incoming = Number(meta.region_id) || null;
      var mine = sentRegion.batch === text(panel.batchId) ? sentRegion.id : null;
      if (cascade && !(incoming && mine && incoming === mine)) {
        cascade.setByName(text(meta.region) || dictName("regions", meta.region_id));
      }
      syncBodyFromMeta(meta);
    }
    function syncBodyFromMeta(meta) {
      // 回执只带 ID：名字一律回 school_details 现查。考试主体只认一所学校，
      // 这里也不再读 exam_org_id / exam_org_name——机构下线后这两个键根本不存在。
      var primary = text(meta.school_id) || text((meta.school_ids || [])[0]);
      var details = Array.isArray(meta.school_details) ? meta.school_details : [];
      var row = null;
      details.forEach(function (item) {
        if (!row && primary && text(item && item.id) === primary) row = item;
      });
      if (!row) {
        var body = text(meta.body);
        (panel.schools || []).forEach(function (item) {
          if (row || !body) return;
          if (text(item.short_name) === body || text(item.full_name) === body) row = item;
        });
      }
      if (!row) {
        bodySchool = null;
        // 老师自由填写的主体（打了字、没从候选里选学校）：回执里没有学校行时按 meta.body
        // 摆回输入框，空串才是真清空——晚到的回执不许把刚敲的校名抹掉。
        if (school) school.setBodyText(text(meta.body));
        if (school) school.renderRegion();
        return;
      }
      bodySchool = {
        id: text(row.id),
        full_name: text(row.full_name || row.short_name),
        short_name: text(row.short_name || row.full_name),
        region: text(row.region),
        province: text(row.province),
        region_id: row.region_id != null ? row.region_id : null,
        has_short: row.has_short !== undefined && row.has_short !== null
          ? Boolean(row.has_short) : undefined
      };
      if (school) school.setFromMeta(bodySchool);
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
        // 短字典点一下就全列；只有允许手填新值的字段才多一行「新建」。
        openOnClick: Boolean(settings.openOnClick),
        // 地区三级的长列表：点开就摊开该级全部候选，只渲染前 200 条 + 一行缩小提示；
        // 空格 / 失焦落第一个候选是给地区三格开的（输入法口径），别的字段不受影响。
        maxAll: settings.maxAll,
        dedupeBy: settings.dedupeBy,
        pickFirstOnSpace: Boolean(settings.pickFirstOnSpace),
        autoPickFirstOnBlur: Boolean(settings.autoPickFirstOnBlur),
        // 地区三格的排序（精确优先 + 使用频次）与选中回执；别的字段不传就不变。
        rankByPick: Boolean(settings.rankByPick),
        pickCount: settings.pickCount,
        onPick: settings.onPick,
        allowCreate: Boolean(settings.allowCreate),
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

    function bindFields() {
      makeCombo("subject", dom.panelMetaSubjectEl, {});
      makeCombo("grade", dom.panelMetaGradeEl, {});
      makeCombo("semester", dom.panelMetaSemesterEl, {});
      // 层级必填且只认 7 条字典行：strict + 不许手填。
      // 2026-12-05 用户拍板：点一下就把 7 条全摊开（openOnClick），打字只做过滤。
      makeCombo("exam_level", dom.panelMetaExamLevelEl, {
        strict: true,
        allowFreeText: false,
        openOnClick: true,
        emptyText: "层级只能从字典里选"
      });
      // 类型允许手填：后端会归一去重建档，前端不许在失焦时把字清掉。
      // 点击即全列 11 条，列表底部留一行「新建「XXX」」给新题型。
      makeCombo("exam_type", dom.panelMetaExamTypeEl, {
        strict: false,
        allowFreeText: true,
        openOnClick: true,
        allowCreate: true,
        onAccept: onExamTypeAccept
      });
      // 参考地区：省允许手填（老草稿的「黑吉辽」要留得住），市严格走 level2。
      // 三格都「点开即全列」：省 36（含全国 / 东三省）、市 334、县区 2844，
      // 渲染上限 200 条，其余靠打字收窄；空格 / 失焦落第一个候选（输入法口径）。
      if (dom.panelMetaRegionEl) dom.panelMetaRegionEl.placeholder = "选择省份";
      makeCombo("region", dom.panelMetaRegionEl, {
        strict: false,
        allowFreeText: true,
        openOnClick: true,
        maxAll: 200,
        dedupeBy: "id",
        pickFirstOnSpace: true,
        autoPickFirstOnBlur: true,
        rankByPick: true,
        pickCount: regionPickOf,
        onPick: noteRegionPick,
        emptyText: "字典里没有这个省",
        onAccept: function () { if (cascade) cascade.onProvinceAccept(); }
      });
      // 第二格选中后要重排第三格（区县）：省有地级市时第三格才开。
      makeCombo("region_city", cityInput, {
        strict: true,
        allowFreeText: false,
        openOnClick: true,
        maxAll: 200,
        dedupeBy: "id",
        pickFirstOnSpace: true,
        autoPickFirstOnBlur: true,
        rankByPick: true,
        pickCount: regionPickOf,
        onPick: noteRegionPick,
        emptyText: "该省下无地市",
        onAccept: function () { if (cascade) cascade.onCityAccept(); }
      });
      if (MetaRegion) {
        cascade = MetaRegion.create({
          province: combos.region,
          city: combos.region_city,
          rows: function () { return dictRows("regions"); },
          // 第三格（就地建）也走同一套排序与频次记账。
          picks: regionPickOf,
          onPicked: noteRegionPick,
          onChanged: function () { deps.onChange(); }
        });
      }
      loadRegionPicks();
      // 主体·学校：两个输入框（全称 / 简称）都能搜，候选、键盘与只读回显都在
      // ui_meta_school.js；这里只把这一格注册进 combos，字段读写的口径一条不变。
      // 机构那一格（dict_exam_orgs + 手打新机构）已整块删除：主体只许一所学校。
      if (school) {
        combos.body = school.combo();
      } else {
        makeCombo("body", dom.panelMetaBodyEl, {
          strict: false,
          allowFreeText: true,
          preferRemote: true,
          emptyText: "学校字典里没有这一所"
        });
      }
      // 全称的输入监听整段撤掉：选中后它是只读展示，打字只用于搜学校（由
      // ui_meta_school 接管）。从前每敲一个字就 onChange → 整批 set_meta → 回执重绘，
      // 就是「打一个字闪一下」的根因。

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
      // 地区主键同样取最深一级：区县 → 市 → 省。
      var regionId = cascade ? cascade.getId() : (idOf("region_city") || idOf("region"));
      sentRegion = { batch: text(panel.batchId), id: regionId || null };
      return {
        region_id: regionId || "",
        exam_level_id: idOf("exam_level") || "",
        exam_type_id: idOf("exam_type") || "",
        subject_id: idOf("subject") || "",
        grade_id: idOf("grade") || "",
        // 考试主体只有一个：选中那一所学校的字典号。没选中就是空串。
        // exam_org_id 不再出现——机构下线，后端也不再收这一格。
        school_id: bodySchool ? text(bodySchool.id) : ""
      };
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
      parseSourceName: function (raw) { return parseFields ? parseFields.parseSourceName(raw) : {}; },
      refresh: refresh,
      renderBodyRegion: function () { if (school) school.renderRegion(); },
      syncAcademicYear: function () { if (year) year.sync(); },
      setValue: setValue,
      syncFromMeta: syncFromMeta,
    };
  }

  global.JzoEditorMetaFields = { create: create };
})(window);