/**
 * ui_meta_school_create.js —— 「新建学校」浮动表单：省市级联、按全称预填、入库。
 *
 * 从 ui_meta_school_flow.js 拆出的同目录兄弟文件（550 行红线）：流程那一份只管
 * 「选中记频次」与「简称写回」，这一份只管「新建学校」这一张表单；区划识别与
 * region 文本的纯计算在 ui_meta_school_region.js。
 *
 * 交互口径（2026-12-05 用户第二轮拍板，覆盖「回车自动建档」与「未命中弹确认」）：
 * 学校输入框旁边常驻一颗【新建学校】按钮，点它**直接开表单**——不做「字典里有没有」
 * 的自动判定：模糊搜索下「没命中」不可靠，误判会把老师烦死、还容易误建。
 *
 * 预填（认得出就填，认不出才让老师选，绝不猜）：
 * - 全称 = 搜索框里当前那段字；简称 = 另一个框里老师亲手敲过、且与全称不同的字；
 * - 省 + 市 + 区县 = 拿 dim_regions 的 level1/2/3 名字（连同去后缀写法）在全称里认，
 *   认到哪一级就选到哪一级，**认出的几级都直接选中**，不是只填省；
 * - 第三级（2026-12-05）：县区也进字典，学校可以落在县里；直辖市的区落在第二格。
 */
(function (global) {
  "use strict";

  var CHECK_DELAY_MS = 240;
  // 两个兄弟模块共用一个「表单开着」的记号：输入框失焦时据此不抹掉老师刚敲的字。
  var anyOpen = false;

  function text(value) { return String(value == null ? "" : value).trim(); }

  function create(deps) {
    var Region = global.JzoEditorSchoolRegion || null;
    var hostCall = deps.hostCall;
    var regionsOf = deps.regions || function () { return []; };
    var searchRows = deps.searchRows || function () { return Promise.resolve([]); };
    var normalize = deps.normalize || function (row) { return row || {}; };
    var applyRecord = deps.applyRecord || function () {};
    var onChange = deps.onChange || function () {};
    var notePick = deps.notePick || function () {};
    var refreshCandidates = deps.refreshCandidates || function () { return Promise.resolve([]); };
    var toast = deps.toast || function () {};
    var setHint = deps.setHint || function () {};
    // 预填只用「这次输入」：全称与简称都由流程模块按脏标记算好交进来。
    var prefill = deps.prefill || function () { return { full: "", short: "" }; };
    // 修改模式认当前选中的学校（流程模块拿着同一份 selected）。
    var getSelected = deps.getSelected || function () { return null; };
    var trigger = document.getElementById("epBodySchoolNew");
    var editTrigger = document.getElementById("epBodySchoolEdit");
    var comboFactory = global.JzoEditorMetaCombo || null;

    var modal = null;
    var titleEl = null;
    var noteEl = null;
    var mode = "create";
    var editingRecord = null;
    var nameInput = null;
    var shortInput = null;
    var provinceInput = null;
    var cityInput = null;
    var countyInput = null;
    var errorEl = null;
    var submitBtn = null;
    var cancelBtn = null;
    var provinceCombo = null;
    var cityCombo = null;
    var countyCombo = null;
    var busy = false;
    var regionTouched = false;
    var checkTimer = 0;
    var checkSeq = 0;
    var conflict = "";
    var restoreFocus = null;

    // ---------------------------------------------------------------- 区划字典

    function rowsOf() {
      return (regionsOf() || []).filter(function (row) { return Boolean(row); });
    }

    function orderBySort(a, b) {
      var order = (Number(a.sort_order) || 0) - (Number(b.sort_order) || 0);
      if (order) return order;
      return text(a.name).localeCompare(text(b.name), "zh");
    }

    function provinces() {
      return rowsOf().filter(function (row) { return Number(row.level) === 1; }).sort(orderBySort);
    }

    /** 省下面那一格的可选行：有地级市就给市，没有就直接给县区（北京 → 东城区）。 */
    function secondOf(province) {
      if (!Region) return { rows: [], level: 0 };
      var found = Region.secondLevelOf(province, rowsOf());
      return { rows: (found.rows || []).slice().sort(orderBySort), level: found.level };
    }

    /** 市下面那一格：level3 的县 / 区 / 县级市。 */
    function countiesOf(city) {
      return (Region ? Region.countiesOf(city, rowsOf()) : []).sort(orderBySort);
    }

    function toItems(rows) {
      return (rows || []).map(function (row) {
        return { id: row.id, name: text(row.name), kind: "region" };
      }).filter(function (item) { return Boolean(item.name); });
    }

    // ---------------------------------------------------------------- 表单骨架

    function makeInput(maxLength, placeholder, label) {
      var input = document.createElement("input");
      input.type = "text";
      input.className = "ep-input ep-school-input";
      input.maxLength = maxLength;
      input.autocomplete = "off";
      input.placeholder = placeholder;
      input.setAttribute("aria-label", label);
      return input;
    }

    function makeField(label, input) {
      var wrap = document.createElement("label");
      wrap.className = "ep-school-field";
      var span = document.createElement("span");
      span.className = "ep-school-field-label";
      span.textContent = label;
      wrap.appendChild(span);
      wrap.appendChild(input);
      return wrap;
    }

    function build() {
      if (modal) return;
      modal = document.createElement("div");
      modal.className = "ep-school-modal";
      modal.id = "epSchoolCreateModal";
      modal.hidden = true;

      var card = document.createElement("div");
      card.className = "ep-school-dialog";
      card.id = "epSchoolCreateDialog";
      card.setAttribute("role", "dialog");
      card.setAttribute("aria-modal", "true");
      card.setAttribute("aria-labelledby", "epSchoolCreateTitle");

      var title = document.createElement("h3");
      title.className = "ep-school-dialog-title";
      title.id = "epSchoolCreateTitle";
      title.textContent = "新建学校";
      titleEl = title;
      card.appendChild(title);

      var note = document.createElement("p");
      note.className = "ep-school-dialog-note";
      note.textContent = "全称必填；省份 / 市 / 区县从区划字典里选。认不出的几级留空，由老师自己挑。";
      noteEl = note;
      card.appendChild(note);

      nameInput = makeInput(120, "学校全称", "学校全称（必填）");
      shortInput = makeInput(60, "学校简称（可不填）", "学校简称（选填）");
      provinceInput = makeInput(64, "省份", "省份（区划字典第一级）");
      cityInput = makeInput(64, "市 / 县", "市 / 县（区划字典第二级）");
      countyInput = makeInput(64, "区县", "区县（区划字典第三级，可不选）");
      nameInput.id = "epSchoolCreateName";
      shortInput.id = "epSchoolCreateShort";
      provinceInput.id = "epSchoolCreateProvince";
      cityInput.id = "epSchoolCreateCity";
      countyInput.id = "epSchoolCreateCounty";
      card.appendChild(makeField("学校全称 *", nameInput));
      card.appendChild(makeField("学校简称", shortInput));

      var cascade = document.createElement("div");
      cascade.className = "ep-school-cascade";
      cascade.appendChild(makeField("省份", provinceInput));
      cascade.appendChild(makeField("市 / 县", cityInput));
      cascade.appendChild(makeField("区县", countyInput));
      card.appendChild(cascade);

      errorEl = document.createElement("p");
      errorEl.className = "ep-school-dialog-error";
      errorEl.setAttribute("role", "alert");
      errorEl.hidden = true;
      card.appendChild(errorEl);

      var actions = document.createElement("div");
      actions.className = "ep-school-dialog-actions";
      cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "ep-btn ep-mini-btn";
      cancelBtn.textContent = "取消";
      submitBtn = document.createElement("button");
      submitBtn.type = "button";
      submitBtn.className = "ep-btn ep-btn-primary ep-mini-btn";
      submitBtn.textContent = "新建并入库";
      actions.appendChild(cancelBtn);
      actions.appendChild(submitBtn);
      card.appendChild(actions);
      modal.appendChild(card);
      document.body.appendChild(modal);

      // 省 → 市 / 县 级联：两级都用面板同款无箭头候选框，点一下摊开、打字过滤。
      // 三格同一套规矩：只能从字典里选、点一下摊开、选中后重排下一格。
      function regionCombo(input, setup) {
        var rules = setup || {};
        return comboFactory.create({
          input: input,
          strict: true,
          allowFreeText: false,
          openOnClick: true,
          locked: Boolean(rules.locked),
          emptyText: rules.emptyText,
          onAccept: function (item) {
            regionTouched = true;
            if (typeof rules.after === "function") rules.after(item);
            scheduleCheck();
          }
        });
      }

      if (comboFactory) {
        provinceCombo = regionCombo(provinceInput, {
          emptyText: "省份要从字典里选",
          after: function (item) { syncCities(item); }
        });
        cityCombo = regionCombo(cityInput, {
          locked: true,
          emptyText: "先选省份，再选市 / 县",
          after: function (item) { syncCounties(item); }
        });
        countyCombo = regionCombo(countyInput, {
          locked: true,
          emptyText: "先选市 / 县，再选区县"
        });
      }

      cancelBtn.addEventListener("click", function () { close(true); });
      submitBtn.addEventListener("click", submit);
      nameInput.addEventListener("input", function () {
        // 修改模式保留学校原地区，不因改了全称就重猜地区；新建仍按名字自动认。
        if (mode !== "edit" && !regionTouched) applyRegion(text(nameInput.value));
        scheduleCheck();
      });
      shortInput.addEventListener("input", scheduleCheck);
      card.addEventListener("keydown", function (event) {
        if (event.defaultPrevented) return;
        // 表单里没有多行框：回车就是提交，不存在换行歧义。
        if (event.key === "Enter" && event.target !== cancelBtn && event.target !== submitBtn) {
          event.preventDefault();
          submit();
        }
      });
      modal.addEventListener("keydown", onKeydown);
    }

    function focusables() {
      var nodes = modal.querySelectorAll("input, button");
      var out = [];
      for (var i = 0; i < nodes.length; i += 1) {
        if (!nodes[i].disabled && nodes[i].getClientRects().length) out.push(nodes[i]);
      }
      return out;
    }

    /** 焦点圈在表单里（关掉还焦），Esc 先给候选框收菜单、再关表单。 */
    function onKeydown(event) {
      if (event.key === "Escape") {
        if (event.defaultPrevented) return;
        event.preventDefault();
        close(true);
        return;
      }
      if (event.key !== "Tab") return;
      var nodes = focusables();
      if (!nodes.length) return;
      var first = nodes[0];
      var last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    // ---------------------------------------------------------------- 预填与级联

    /** 省一换：第二格整批换掉；没有地级市（直辖市 / 省直管县）就直接给区县。 */
    function syncCities(province, picks) {
      if (!cityCombo) return;
      var chosen = picks || {};
      var second = secondOf(province);
      cityCombo.setItems(toItems(second.rows));
      cityCombo.setLocked(!second.rows.length);
      if (cityInput) {
        cityInput.placeholder = !second.rows.length ? "该省没有下一级区划"
          : (second.level === 3 ? "区 / 县（可不选）" : "市（可不选）");
      }
      cityCombo.setValue(text((chosen.city || {}).name), chosen.city ? chosen.city.id : null);
      // 直辖市的区就落在第二格：它是县区，不给第三格。
      syncCounties(second.level === 3 ? null : chosen.city, chosen.county);
    }

    /** 市一换：第三格候选跟着换；这一级没有县区就锁住并清空。 */
    function syncCounties(city, county) {
      if (!countyCombo) return;
      var list = countiesOf(city);
      countyCombo.setItems(toItems(list));
      countyCombo.setLocked(!list.length);
      if (countyInput) countyInput.placeholder = list.length ? "区县（可不选）" : "这一级没有区县";
      countyCombo.setValue(text((county || {}).name), county ? county.id : null);
    }

    /** 按全称把省 / 市 / 区县摆回去：认到哪一级就选到哪一级，认不出就留空。 */
    function applyRegion(fullName) {
      if (!provinceCombo || !cityCombo || !Region) return;
      var hit = Region.recognize(fullName, rowsOf());
      var direct = secondOf(hit.province).level === 3;
      provinceCombo.setItems(toItems(provinces()));
      provinceCombo.setValue(text((hit.province || {}).name), hit.province ? hit.province.id : null);
      syncCities(hit.province, {
        city: direct ? hit.county : hit.city,
        county: direct ? null : hit.county
      });
    }

    /** 最细一级那一条：区县 → 市 → 省。保存的 region_id 就是它。 */
    function selectedRegion() {
      var chain = [countyCombo, cityCombo, provinceCombo];
      for (var index = 0; index < chain.length; index += 1) {
        var item = chain[index] ? chain[index].getItem() : null;
        if (item && text(item.id)) return item;
      }
      return null;
    }

    /** 拼 region 文本用的三级：直辖市的区落在第二格，它是县区、不是市。 */
    function selectedChain() {
      var province = provinceCombo ? provinceCombo.getItem() : null;
      var second = cityCombo ? cityCombo.getItem() : null;
      var direct = secondOf(province).level === 3;
      return {
        province: province,
        city: direct ? null : second,
        county: direct ? second : (countyCombo ? countyCombo.getItem() : null)
      };
    }

    // ---------------------------------------------------------------- 窗内校验

    function showError(message) {
      var line = text(message);
      errorEl.textContent = line;
      errorEl.hidden = !line;
    }

    function syncBusy() {
      var blocked = busy || Boolean(conflict);
      var editing = mode === "edit";
      submitBtn.disabled = blocked;
      submitBtn.setAttribute("aria-busy", busy ? "true" : "false");
      submitBtn.setAttribute("aria-disabled", blocked ? "true" : "false");
      submitBtn.textContent = busy
        ? (editing ? "正在保存…" : "正在入库…")
        : (editing ? "保存修改" : "新建并入库");
    }

    function setMode(next) {
      mode = next === "edit" ? "edit" : "create";
      var editing = mode === "edit";
      modal.setAttribute("data-mode", mode);
      if (titleEl) titleEl.textContent = editing ? "修改学校" : "新建学校";
      if (noteEl) {
        noteEl.textContent = editing
          ? "修改当前学校的全称 / 简称 / 地区；学校编号不变，题库里按编号关联的数据不受影响。"
          : "全称必填；省份 / 市 / 区县从区划字典里选。认不出的几级留空，由老师自己挑。";
      }
      if (submitBtn) syncBusy();
    }

    function scheduleCheck() {
      window.clearTimeout(checkTimer);
      checkTimer = window.setTimeout(check, CHECK_DELAY_MS);
    }

    /**
     * 实时查同全称 / 同简称：全称同名（不论地区）一律拦下——后端把同全称当同一所，
     * 这里再建一次只会让人困惑；简称只按「同地区」报冲突，跨地区的同名简称是合法的。
     */
    function check() {
      if (!modal || modal.hidden || !Region) return;
      var full = text(nameInput.value);
      var short = text(shortInput.value);
      if (full.length < 2) {
        conflict = "";
        showError(full ? "学校全称太短，请写全" : "学校全称不能为空");
        syncBusy();
        return;
      }
      var seq = ++checkSeq;
      var wanted = Region.norm(full);
      var shortWanted = short && Region.norm(short) !== wanted ? short : "";
      var jobs = [searchRows(full)];
      if (shortWanted) jobs.push(searchRows(shortWanted));
      Promise.all(jobs).then(function (results) {
        if (seq !== checkSeq || !modal || modal.hidden) return;
        var rows = Array.isArray(results[0]) ? results[0] : [];
        var editingId = mode === "edit" && editingRecord ? text(editingRecord.id) : "";
        var same = null;
        rows.forEach(function (row) {
          if (same !== null) return;
          if (editingId && text(row && row.id) === editingId) return;
          if (Region.norm(row && row.full_name) === wanted) same = row;
        });
        if (same !== null) {
          conflict = "字典里已有同全称的学校「" + text(same.full_name) + "」，不要重复建档。";
          showError(conflict);
          syncBusy();
          return;
        }
        var regionId = selectedRegion() ? text(selectedRegion().id) : "";
        var clash = null;
        (Array.isArray(results[1]) ? results[1] : []).forEach(function (row) {
          if (clash !== null) return;
          if (editingId && text(row && row.id) === editingId) return;
          if (Region.norm(row && row.short_name) !== Region.norm(shortWanted)) return;
          var sameRegion = regionId && row.region_id != null && text(row.region_id) === regionId;
          if (sameRegion || text(row.source) === "workspace") clash = row;
        });
        if (clash !== null) {
          conflict = "❌ 简称冲突，已被【" + text(clash.full_name) + "】占用，请换一个";
          showError(conflict);
        } else {
          conflict = "";
          showError("");
        }
        syncBusy();
      }, function () {
        if (seq !== checkSeq) return;
        // 字典这次没查成：不替老师下结论，也不解除已有的拦截。
      });
    }

    // ---------------------------------------------------------------- 提交

    function submit() {
      if (busy) return;
      var editing = mode === "edit" && editingRecord ? editingRecord : null;
      var targetId = editing ? text(editing.id) : "";
      var full = text(nameInput.value);
      if (editing && !targetId) {
        showError("当前没有选中的学校，无法修改。");
        return;
      }
      if (full.length < 2) {
        showError(full ? "学校全称太短，请写全" : "学校全称不能为空");
        nameInput.focus();
        return;
      }
      if (provinceCombo && text(provinceCombo.getValue()) && !provinceCombo.getItem()) {
        showError("省份要从字典里选：请在候选里点一个。");
        provinceInput.focus();
        return;
      }
      if (cityCombo && text(cityCombo.getValue()) && !cityCombo.getItem()) {
        showError("市 / 县要从字典里选：请在候选里点一个。");
        cityInput.focus();
        return;
      }
      if (countyCombo && text(countyCombo.getValue()) && !countyCombo.getItem()) {
        showError("区县要从字典里选：请在候选里点一个。");
        countyInput.focus();
        return;
      }
      if (conflict) {
        showError(conflict);
        return;
      }
      // region 文本 = 省核心名 + 最深一级核心名（「黑龙江肇州」），与 upsert_school 同口径。
      var chain = selectedChain();
      var region = Region
        ? Region.regionText(chain.province, chain.city, chain.county)
        : "";
      // 修改模式没动地区：不送 region，后端保留学校原地区不被改名带偏。
      if (editing && !regionTouched) region = "";
      var regionId = selectedRegion() ? selectedRegion().id : "";
      busy = true;
      syncBusy();
      var request = editing
        ? hostCall("meta.school_update", {
          id: targetId,
          full_name: full,
          short_name: text(shortInput.value),
          region: region
        })
        : hostCall("meta.school_create", {
          full_name: full,
          short_name: text(shortInput.value),
          region: region,
          region_id: regionId
        });
      request.then(function (result) {
        var school = (result && result.school) || {};
        var id = text(school.id) || targetId;
        if (!id) throw new Error("底座没有回学校编号");
        // 刚改 / 刚建的学校：顺手重查一次候选，把地区 / 简称 / 频次一起带回来。
        return refreshCandidates(full).then(function (rows) {
          var hit = null;
          (rows || []).forEach(function (row) {
            if (hit === null && text(row && row.id) === id) hit = row;
          });
          return hit ? normalize(hit) : normalize(school);
        }, function () { return normalize(school); });
      }).then(function (record) {
        busy = false;
        syncBusy();
        close(false);
        if (editing) {
          // 改名不动本批参考地区：静默回填当前校名，只把新名字同步进本批。
          applyRecord(record, { silent: true });
          onChange(record);
          setHint("学校已更新：" + text(record.short_name || record.full_name), "ok");
          toast("已保存修改", "ok");
          return;
        }
        applyRecord(record);
        onChange(record);
        notePick(record);
        setHint("", "");
        toast("已入库", "ok");
      }, function (error) {
        busy = false;
        syncBusy();
        // 失败不关窗、不清输入：老师改一个字就能再提交一次。
        showError((editing ? "保存失败：" : "建档失败：")
          + (text(error && error.message) || "未知原因"));
      });
    }

    // ---------------------------------------------------------------- 开合

    function resetRegionFields() {
      if (provinceCombo && cityCombo) {
        provinceCombo.setItems(toItems(provinces()));
        cityCombo.setItems([]);
        cityCombo.setLocked(true);
      }
      if (countyCombo) {
        countyCombo.setItems([]);
        countyCombo.setLocked(true);
      }
    }

    /** 修改模式按学校已落库的地区（region_id / 省名 / 市名）摆回三级级联，不按新全称重猜。 */
    function applyStoredRegion(record, fullName) {
      if (!provinceCombo || !cityCombo || !Region) return;
      var rows = rowsOf();
      var province = null, city = null, county = null;
      var wantedId = record && record.region_id != null ? text(record.region_id) : "";
      var leaf = null;
      if (wantedId) {
        rows.forEach(function (row) {
          if (leaf === null && text(row && row.id) === wantedId) leaf = row;
        });
      }
      if (leaf) {
        var level = Number(leaf.level);
        if (level === 1) {
          province = leaf;
        } else if (level === 2) {
          city = leaf;
          province = Region.parentOf(leaf, rows);
        } else if (level === 3) {
          var up = Region.parentOf(leaf, rows);
          if (up && Number(up.level) === 1) {
            province = up;
            county = leaf;
          } else {
            county = leaf;
            city = up;
            province = up ? Region.parentOf(up, rows) : null;
          }
        }
      }
      if (!province && record && text(record.province)) {
        rows.forEach(function (row) {
          if (province !== null || Number(row.level) !== 1) return;
          if (Region.norm(row.name) === Region.norm(record.province)) province = row;
        });
      }
      if (!province && record && text(record.region)) {
        rows.forEach(function (row) {
          if (province !== null || Number(row.level) !== 1) return;
          var forms = Region.formsOf(row.name);
          for (var i = 0; i < forms.length; i += 1) {
            if (forms[i] && text(record.region).indexOf(forms[i]) >= 0) {
              province = row;
              return;
            }
          }
        });
      }
      if (!province && record && text(record.region)) {
        var guessed = Region.recognize(text(record.province || "") + text(record.region || ""), rows);
        province = guessed.province;
        city = city || guessed.city;
        county = county || guessed.county;
      }
      if (!province) {
        applyRegion(fullName);
        return;
      }
      if (!city && !county && record && text(record.region)) {
        var second = secondOf(province);
        second.rows.forEach(function (row) {
          if (city !== null || county !== null) return;
          if (Region.norm(row.name) !== Region.norm(record.region)) return;
          if (second.level === 3) county = row;
          else city = row;
        });
      }
      provinceCombo.setValue(text(province.name), province.id);
      var direct = secondOf(province).level === 3;
      if (direct) {
        syncCities(province, { city: county || city || null, county: null });
      } else {
        syncCities(province, { city: city, county: county });
      }
    }

    function finishOpen() {
      restoreFocus = document.activeElement;
      modal.hidden = false;
      anyOpen = true;
      syncBusy();
      nameInput.focus();
      try { nameInput.select(); } catch (error) { /* 老浏览器没有 select */ }
      scheduleCheck();
    }

    function open() {
      if (anyOpen) return;
      build();
      setMode("create");
      editingRecord = null;
      var seed = prefill() || {};
      var typedFull = text(seed.full);
      var typedShort = text(seed.short);
      nameInput.value = typedFull;
      shortInput.value = typedShort && typedShort !== typedFull ? typedShort : "";
      regionTouched = false;
      conflict = "";
      showError("");
      resetRegionFields();
      applyRegion(typedFull);
      finishOpen();
    }

    /** 修改当前选中的学校：同一张表单，标题 / 按钮 / 提交接口换成修改口径。 */
    function openEdit() {
      if (anyOpen) return;
      var record = getSelected();
      if (!record || !text(record.id)) {
        setHint("先选中一所学校，再点【修改学校】。", "note");
        return;
      }
      build();
      setMode("edit");
      editingRecord = {
        id: text(record.id),
        full_name: text(record.full_name),
        short_name: text(record.short_name),
        region: text(record.region),
        province: text(record.province),
        region_id: record.region_id != null ? record.region_id : null
      };
      var full = editingRecord.full_name || editingRecord.short_name;
      var short = editingRecord.short_name && editingRecord.short_name !== full
        ? editingRecord.short_name : "";
      nameInput.value = full;
      shortInput.value = short;
      regionTouched = false;
      conflict = "";
      showError("");
      resetRegionFields();
      applyStoredRegion(editingRecord, full);
      finishOpen();
    }

    function close(restore) {
      if (!modal || modal.hidden) return;
      window.clearTimeout(checkTimer);
      checkSeq += 1;
      if (provinceCombo) provinceCombo.close();
      if (cityCombo) cityCombo.close();
      if (countyCombo) countyCombo.close();
      modal.hidden = true;
      anyOpen = false;
      busy = false;
      conflict = "";
      editingRecord = null;
      var back = restoreFocus;
      restoreFocus = null;
      if (restore && back && typeof back.focus === "function" && back.getClientRects().length) {
        back.focus();
      }
    }

    if (trigger) {
      trigger.addEventListener("click", function (event) {
        event.preventDefault();
        open();
      });
    }
    if (editTrigger) {
      editTrigger.addEventListener("click", function (event) {
        event.preventDefault();
        openEdit();
      });
    }

    return {
      close: function () { close(true); },
      isOpen: function () { return anyOpen; },
      open: open,
      openEdit: openEdit
    };
  }

  global.JzoEditorMetaSchoolCreate = {
    create: create,
    isOpen: function () { return anyOpen; }
  };
})(window);
