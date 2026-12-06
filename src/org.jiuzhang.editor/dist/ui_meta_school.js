/**
 * ui_meta_school.js —— 考试主体「学校」那一侧：两个搜索框、候选、只读回显与简称写回。
 *
 * 从 ui_meta_fields.js 拆出来的同目录兄弟文件（550 行红线）：那一份管「字段值怎么来、
 * 候选框怎么建」，这一份只管「学校这一格怎么填」；回调全由 ui_meta_fields 交进来，
 * 模块自己不认全局、也不碰别的字段。考试主体只有这一所学校（机构已下线）。
 *
 * 三条硬口径（2026-12-05 用户拍板）：全称与简称都能搜（候选一行画全「全称 · 简称 ·
 * 地区」，上下键 / 回车 / Esc 都能用）；选中后全称只读，换学校只能点「换一所学校」；
 * 输入时不重绘——打字只做 240ms 防抖检索，输入框的 value / 焦点 / 光标一个字节都不动
 * （从前每次 input 都触发整批 set_meta、回执又把公共元数据整段重画，就是「打一个字闪一下」）。
 */
(function (global) {
  "use strict";

  var SEARCH_DELAY_MS = 240;
  var SEARCH_LIMIT = 8;
  var SETTLE_DELAY_MS = 140;
  var SCHOOL_LEVEL = "学校统考";
  // 只有校内自己出的卷子才自动落「学校统考」；一模二模仍是市级 / 省级卷。
  var SCHOOL_TYPES = ["月考", "期中", "期末", "开学考", "周测"];

  function text(value) { return String(value == null ? "" : value).trim(); }

  function normalizeType(value) {
    var parse = global.JzoEditorMetaParseFields;
    if (parse && typeof parse.normalizeExamType === "function") {
      return parse.normalizeExamType(value);
    }
    return text(value).replace(/\s+/g, "");
  }

  /** 有没有「真简称」：空串或与全称一模一样都算没有（出厂种子里有 60 行这样）。 */
  function realShort(record) {
    if (!record) return false;
    if (record.has_short !== undefined && record.has_short !== null) {
      return Boolean(record.has_short);
    }
    var short = text(record.short_name);
    return Boolean(short) && short !== text(record.full_name);
  }

  function create(deps) {
    var hostCall = deps.hostCall;
    var panel = deps.panel || {};
    var valueOf = deps.valueOf || function () { return ""; };
    var setValue = deps.setValue || function () {};
    // 只有「一所学校」这一个来源（机构下线）：没有模式可切，也就不存在
    // 「点完机构又被回执 reset 回学校」那条回跳路径。
    var setSchool = deps.setSchool || function () {};
    var onChange = deps.onChange || function () {};
    var onRenamed = deps.onRenamed || null;
    var setRegion = deps.setRegion || function () {};
    var getRegion = deps.getRegion || function () { return valueOf("region"); };
    var getProvince = deps.getProvince || function () { return ""; };

    var bodyInput = document.getElementById("epMetaBody");
    var fullInput = document.getElementById("epMetaBodyFull");
    var regionEl = document.getElementById("epMetaBodyRegion");
    var regionTextEl = document.getElementById("epMetaBodyRegionText");
    var hintEl = document.getElementById("epMetaBodyHint");
    var changeEl = document.getElementById("epBodySchoolChange");

    var pickers = [];
    var menuSeq = 0;
    var selected = null;
    var editing = true;
    var comboShim = null;
    var settleTimer = 0;
    var hintTimer = 0;
    // 回车只搜不建、选中记频次、新建表单入口在 ui_meta_school_flow.js（同目录兄弟文件）。
    var flow = window.JzoEditorMetaSchoolFlow ? window.JzoEditorMetaSchoolFlow.create({
      hostCall: hostCall,
      bodyInput: bodyInput,
      fullInput: fullInput,
      normalize: normalize,
      applyRecord: applyRecord,
      realShort: realShort,
      getSelected: function () { return selected; },
      onChange: onChange,
      onRenamed: onRenamed,
      setHint: setHint,
      closeAll: function () { closeAll(); },
      // 区划字典（level1 省 / level2 市·县）交给新建学校表单做省市级联与预填。
      regions: function () { return panel.engineMeta && panel.engineMeta.regions; },
      pick: function (row) { pick(row); },
      searchRows: function (query) { return searchRows(query); },
      refreshCandidates: function (query) {
        return searchRows(query).then(function (rows) { panel.schoolOptions = rows; return rows; });
      }
    }) : null;

    // ---------------------------------------------------------------- 提示语

    function setHint(message, tone) {
      if (!hintEl) return;
      window.clearTimeout(hintTimer);
      var value = text(message);
      hintEl.textContent = value;
      hintEl.hidden = !value;
      hintEl.setAttribute("data-tone", tone || "");
      if (!value || tone === "error") return;
      // 成功/说明只留一会儿：别把面板占成一块公告栏。
      hintTimer = window.setTimeout(function () {
        if (hintEl.textContent === value) {
          hintEl.textContent = "";
          hintEl.hidden = true;
        }
      }, 6000);
    }

    // ---------------------------------------------------------------- 记录归一

    function normalize(row) {
      var full = text(row && (row.full_name || row.name));
      var short = text(row && row.short_name);
      var hasShort = row && row.has_short !== undefined && row.has_short !== null
        ? Boolean(row.has_short)
        : (Boolean(short) && short !== full);
      return {
        id: text(row && row.id).replace(/^school:/, ""),
        full_name: full,
        short_name: short || full,
        region: text(row && row.region),
        province: text(row && row.province),
        region_id: row && row.region_id != null ? row.region_id : null,
        has_short: hasShort
      };
    }

    // ---------------------------------------------------------------- 回显

    /** 所在地区只读回显：市 / 省两级一起给（只认到省时就只显示省）。 */
    function renderRegion() {
      if (!regionEl) return;
      var value = text(getRegion());
      var province = text(getProvince());
      var label = value && province && province !== value
        ? value + " / " + province
        : (value || province);
      if (regionTextEl) regionTextEl.textContent = label;
      regionEl.hidden = !label;
    }

    function writeBody(value) {
      if (!bodyInput) return;
      bodyInput.value = text(value);
    }

    /** 两个框里还有没有老师敲的字：有字一律不清空，两个都空着才算显式清空。 */
    function hasSchoolText() {
      return Boolean(text(bodyInput && bodyInput.value) || text(fullInput && fullInput.value));
    }

    /** 老师正在这两个框里打字：回执刷新一律绕开，绝不抹掉刚敲的字。 */
    function typingNow() {
      var active = document.activeElement;
      return editing && (active === bodyInput || active === fullInput);
    }

    /** 选中学校后：全称、简称、地区、可推导的层级一次填好；全称落成只读。 */
    function applyRecord(record, options) {
      var settings = options || {};
      selected = record;
      if (flow) flow.resetDirty();
      editing = Boolean(settings.keepEditing);
      setSchool(record);
      if (fullInput) {
        fullInput.value = text(record.full_name);
        fullInput.readOnly = true;
      }
      var editable = !realShort(record);
      if (bodyInput) {
        bodyInput.readOnly = !editable;
        bodyInput.value = editable ? "" : text(record.short_name);
        bodyInput.placeholder = editable
          ? "这所学校还没有简称：填一个，离开输入框就写回字典"
          : "字典里的简称（只读）";
      }
      if (comboShim) comboShim.current = record;
      if (changeEl) changeEl.hidden = false;
      if (!settings.silent) {
        var place = text(record.region) || text(record.province);
        if (place) setRegion(place);
        applySchoolLevel();
      }
      renderRegion();
      // 回执重画不动提示语：老师刚看到的「已写回」不许被一条晚到的回执抹掉。
      if (settings.silent) return;
      if (editable) {
        setHint("这所学校在字典里还没有简称：填一个，失焦即写回。", "note");
      } else {
        setHint("", "");
      }
    }
    /** 考试类型是校内自己出的那五类时，层级自动落「学校统考」。 */
    function applySchoolLevel() {
      var raw = text(valueOf("exam_type"));
      var type = normalizeType(raw);
      if (!type) return;
      var hit = SCHOOL_TYPES.some(function (name) { return type.indexOf(name) >= 0; });
      if (!hit) return;
      if (text(valueOf("exam_level")) === SCHOOL_LEVEL) return;
      setValue("exam_level", SCHOOL_LEVEL);
      setHint("考试类型是「" + type + "」，层级已自动填成「学校统考」。", "note");
    }

    /** 退回「可以重新输入」的状态：选中态、只读、候选与地区一起收掉（清空与自由填写共用）。 */
    function resetEditable() {
      selected = null;
      editing = true;
      if (flow) flow.resetDirty();
      closeAll();
      if (comboShim) comboShim.current = null;
      if (fullInput) {
        fullInput.value = "";
        fullInput.readOnly = false;
      }
      if (bodyInput) {
        bodyInput.value = "";
        bodyInput.readOnly = false;
        bodyInput.placeholder = "搜「哈三中」这类简称或全称";
      }
      if (changeEl) changeEl.hidden = true;
    }

    function clear() {
      // 正在搜学校：绝不因为一条晚到的回执把老师刚敲的字抹掉。
      if (typingNow()) return;
      resetEditable();
      setHint("", "");
      renderRegion();
    }

    /**
     * 回执里那一格「老师自己填写的主体」：meta.body 有字就摆回输入框，空串才是真清空。
     * 打了字没选候选时，晚到的回执不许把校名抹掉；只动输入框，不弹候选、不碰字典。
     */
    function setBodyText(name) {
      var value = text(name);
      if (!value) { clear(); return; }
      if (typingNow()) return;
      // 新建学校的浮动表单开着：不去动老师手上这一次输入（与失焦那条同一个判据）。
      if (window.JzoEditorMetaSchoolCreate && window.JzoEditorMetaSchoolCreate.isOpen()) return;
      resetEditable();
      if (bodyInput) bodyInput.value = value;
      renderRegion();
    }

    // ---------------------------------------------------------------- 候选菜单

    function makePicker(input) {
      if (!input) return null;
      var menu = document.createElement("ul");
      menu.className = "ep-pick-menu ep-school-menu";
      menu.id = "epSchoolPick" + (++menuSeq);
      menu.hidden = true;
      menu.setAttribute("role", "listbox");
      document.body.appendChild(menu);
      var picker = {
        input: input, menu: menu, rows: [], active: -1,
        timer: 0, token: 0, query: ""
      };
      input.classList.add("ep-pick");
      input.setAttribute("autocomplete", "off");
      input.setAttribute("role", "combobox");
      input.addEventListener("input", function () { onType(picker); });
      input.addEventListener("keydown", function (event) { onKey(picker, event); });
      input.addEventListener("focus", function () { closeOthers(picker); });
      input.addEventListener("blur", function () { onBlur(picker); });
      pickers.push(picker);
      return picker;
    }
    function onType(picker) {
      if (!editing) return;
      window.clearTimeout(picker.timer);
      picker.query = text(picker.input.value);
      if (!picker.query) {
        closePicker(picker);
        return;
      }
      var token = ++picker.token;
      picker.timer = window.setTimeout(function () { search(picker, token); }, SEARCH_DELAY_MS);
    }

    function searchRows(query) {
      return hostCall("meta.schools", { q: query, limit: SEARCH_LIMIT }).then(function (result) {
        return (result && Array.isArray(result.schools)) ? result.schools : [];
      });
    }

    function search(picker, token) {
      var query = picker.query;
      searchRows(query).then(function (rows) {
        if (token !== picker.token || !editing) return;
        picker.rowsQuery = query;
        renderPicker(picker, rows);
      }, function () {
        if (token === picker.token) closePicker(picker);
      });
    }

    function position(picker) {
      var rect = picker.input.getBoundingClientRect();
      var height = Math.min(244, window.innerHeight - 16);
      var below = window.innerHeight - rect.bottom;
      var top = below >= 180
        ? rect.bottom + 4
        : Math.max(8, rect.top - Math.min(height, 240) - 4);
      // 面板是窄栏：候选按两行画（全称+简称 / 地区），宽度不超出输入框太多。
      var width = Math.round(Math.max(rect.width, 240));
      var left = Math.min(Math.round(rect.left), Math.max(8, window.innerWidth - width - 8));
      picker.menu.style.left = left + "px";
      picker.menu.style.top = Math.round(top) + "px";
      picker.menu.style.width = width + "px";
    }

    function openPicker(picker) {
      picker.menu.hidden = false;
      picker.input.setAttribute("aria-expanded", "true");
      position(picker);
    }

    function closePicker(picker) {
      picker.rows = [];
      picker.active = -1;
      picker.menu.hidden = true;
      picker.menu.textContent = "";
      picker.input.setAttribute("aria-expanded", "false");
      picker.input.removeAttribute("aria-activedescendant");
    }

    function closeOthers(picker) {
      pickers.forEach(function (other) {
        if (other !== picker) closePicker(other);
      });
    }

    function closeAll() { pickers.forEach(closePicker); }

    function renderPicker(picker, rows) {
      picker.rows = rows.filter(function (row) { return Boolean(row && row.id); });
      picker.active = picker.rows.length ? 0 : -1;
      picker.menu.textContent = "";
      if (!picker.rows.length) {
        var empty = document.createElement("li");
        empty.className = "ep-pick-empty";
        empty.textContent = "学校字典里没有「" + picker.query
          + "」：换个简称再搜，或点下面的【新建学校】直接建档";
        picker.menu.appendChild(empty);
        // 空结果没有任何可点的项：让鼠标穿透，别把下面的【新建学校】按钮挡死。
        picker.menu.setAttribute("data-empty", "true");
        openPicker(picker);
        return;
      }
      picker.menu.removeAttribute("data-empty");
      picker.rows.forEach(function (row, index) {
        var record = normalize(row);
        var item = document.createElement("li");
        item.className = "ep-pick-item ep-school-opt";
        item.id = picker.menu.id + "-" + index;
        item.setAttribute("role", "option");
        item.setAttribute("data-active", index === picker.active ? "true" : "false");
        item.setAttribute("data-school-id", record.id);
        var main = document.createElement("span");
        main.className = "ep-school-opt-main";
        var full = document.createElement("span");
        full.className = "ep-school-opt-name";
        full.textContent = record.full_name;
        main.appendChild(full);
        var alias = document.createElement("span");
        alias.className = "ep-school-opt-alias";
        alias.textContent = record.has_short ? record.short_name : "无简称";
        main.appendChild(alias);
        item.appendChild(main);
        var region = document.createElement("span");
        region.className = "ep-school-opt-region";
        region.textContent = [record.region, record.province].filter(Boolean).join(" / ") || "地区未填";
        item.appendChild(region);
        if (selected && selected.id === record.id) {
          var check = document.createElement("span");
          check.className = "ep-school-opt-check";
          check.textContent = "✓";
          check.setAttribute("aria-label", "已选中");
          item.appendChild(check);
        }
        item.addEventListener("mousedown", function (event) {
          // mousedown 而不是 click：输入框失焦会先把菜单收掉，click 永远等不到。
          event.preventDefault();
          pick(row);
        });
        picker.menu.appendChild(item);
      });
      picker.input.setAttribute("aria-activedescendant", picker.menu.id + "-" + picker.active);
      openPicker(picker);
    }

    function move(picker, step) {
      if (!picker.rows.length) return;
      picker.active = (picker.active + step + picker.rows.length) % picker.rows.length;
      var nodes = picker.menu.querySelectorAll(".ep-school-opt");
      for (var i = 0; i < nodes.length; i += 1) {
        nodes[i].setAttribute("data-active", i === picker.active ? "true" : "false");
      }
      if (nodes[picker.active]) {
        picker.input.setAttribute("aria-activedescendant", nodes[picker.active].id);
        if (nodes[picker.active].scrollIntoView) {
          nodes[picker.active].scrollIntoView({ block: "nearest" });
        }
      }
    }

    function onKey(picker, event) {
      var key = String(event.key || "");
      if (key === "ArrowDown") {
        event.preventDefault();
        if (picker.menu.hidden) { if (picker.rows.length) openPicker(picker); }
        else move(picker, 1);
        return;
      }
      if (key === "ArrowUp") {
        event.preventDefault();
        if (!picker.menu.hidden) move(picker, -1);
        return;
      }
      if (key === "Enter") {
        var query = text(picker.input.value);
        if (!query) return;
        event.preventDefault();
        // 候选就是这一次输入的结果：直接选中，不再多问一次字典。
        if (!picker.menu.hidden && picker.rows.length && picker.rowsQuery === query) {
          pick(picker.rows[picker.active] || picker.rows[0]);
          return;
        }
        // 其余情况（还没搜 / 空结果 / 菜单被 Esc 收起）先实搜一次：能命中就选中，
        // 一条都没有只提示去点【新建学校】——绝不替老师判定这是一所新学校。
        if (flow) flow.onEnter(picker, query);
        return;
      }
      if (key === "Escape") {
        if (!picker.menu.hidden) {
          event.preventDefault();
          closePicker(picker);
        }
        return;
      }
      if (key === "Tab") closeAll();
    }

    function onBlur(picker) {
      window.clearTimeout(settleTimer);
      settleTimer = window.setTimeout(function () {
        // 焦点走了就收起自己的候选：两个框各挂一个菜单，绝不许两张一起摊着。
        // 这一步必须排在「焦点还在别的输入框」判断之前，否则切到另一个框时旧菜单不关。
        if (picker) closePicker(picker);
        // 新建学校的浮动表单开着：绝不因为点了一下表单就把老师刚敲的字抹掉。
        if (window.JzoEditorMetaSchoolCreate && window.JzoEditorMetaSchoolCreate.isOpen()) return;
        var active = document.activeElement;
        if (active === bodyInput || active === fullInput || active === changeEl) return;
        if (!editing) return;
        if (selected) applyRecord(selected);
        // 老师打了字却没从候选里选学校：这是他要的主体，一个字都不许抹。
        // 只有两个框都空着（他把字删光了）才算「显式清空」，后端才去掉 source.body。
        else if (!hasSchoolText()) clear();
      }, SETTLE_DELAY_MS);
    }

    function pick(row) {
      var record = normalize(row);
      if (!record.id) return;
      applyRecord(record);
      closeAll();
      onChange(record);
      // 选中即记一次使用：fire-and-forget，失败不影响这次选中。
      if (flow) flow.notePick(record);
    }

    // ---------------------------------------------------------------- 对外

    function combo() {
      if (comboShim) return comboShim;
      comboShim = {
        input: bodyInput,
        current: null,
        setItems: function () {},
        setValue: function (name) { writeBody(name); },
        getValue: function () {
          var typed = bodyInput ? text(bodyInput.value) : "";
          if (typed) return typed;
          // 没有简称的学校：输入框空着也把全称当作主体名交给上层，绝不送一个空主体。
          if (comboShim.current) return text(comboShim.current.short_name);
          // 老师只在全称框里写了字、也没选候选：那同样是他要的主体名，别丢。
          return text(fullInput && fullInput.value);
        },
        getItem: function () { return comboShim.current || selected; },
        clear: function () { clear(); },
        refresh: function () {},
        close: function () { closeAll(); },
        validate: function () {}
      };
      return comboShim;
    }

    /** 换一所学校：解锁两个输入框（选中的学校先不动，重新选中才替换）。 */
    function unlock() {
      window.clearTimeout(settleTimer);
      editing = true;
      if (flow) flow.resetDirty();
      closeAll();
      if (fullInput) fullInput.readOnly = false;
      if (bodyInput) {
        bodyInput.readOnly = false;
        bodyInput.placeholder = "搜「哈三中」这类简称或全称";
        bodyInput.focus();
        try { bodyInput.select(); } catch (error) { /* 老浏览器没有 select */ }
      }
      if (changeEl) changeEl.hidden = true;
      setHint("输入全称或简称都能搜；选中后全称只读。", "note");
    }

    function resolveParsed(name) {
      var wanted = text(name);
      if (!wanted) return Promise.resolve(null);
      return hostCall("meta.schools", { q: wanted, limit: 5 }).then(function (result) {
        var rows = (result && Array.isArray(result.schools)) ? result.schools : [];
        var hit = null;
        rows.forEach(function (row) {
          if (hit) return;
          if (text(row.full_name) === wanted || text(row.short_name) === wanted) hit = row;
        });
        if (!hit) return null;
        var record = normalize(hit);
        applyRecord(record);
        onChange(record);
        return hit;
      }, function () { return null; });
    }

    function attach() {
      makePicker(bodyInput);
      makePicker(fullInput);
      if (bodyInput) {
        bodyInput.addEventListener("blur", function () {
          if (editing || !selected || realShort(selected)) return;
          window.setTimeout(function () { if (flow) flow.commitShort(); }, 0);
        });
      }
      if (changeEl) changeEl.addEventListener("click", unlock);
      clear();
    }

    attach();

    return {
      applyRecord: applyRecord,
      clear: clear,
      combo: combo,
      remote: function (query, done) {
        hostCall("meta.schools", { q: query, limit: SEARCH_LIMIT }).then(function (result) {
          var rows = (result && Array.isArray(result.schools)) ? result.schools : [];
          panel.schoolOptions = rows;
          if (typeof done === "function") done(rows);
        }, function () { if (typeof done === "function") done([]); });
      },
      renderRegion: renderRegion,
      resolveParsed: resolveParsed,
      setBodyText: setBodyText,
      setFromMeta: function (record) {
        // 回执里带来的学校：老师正在搜学校时先不摆，别抢他手里的输入。
        if (typingNow()) return;
        if (!record || !text(record.id)) { clear(); return; }
        applyRecord(normalize(record), { silent: true });
      },
      unlock: unlock
    };
  }

  global.JzoEditorMetaSchool = { create: create };
})(window);
