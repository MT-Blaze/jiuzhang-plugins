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
 * - 省 + 市 / 县 = 拿 dim_regions 的 level1 / level2 名字（连同去后缀写法）在全称里认，
 *   认到第二级就以它为最细一级、省取它的 parent_id；**两级都直接选中**，不是只填省。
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
    var trigger = document.getElementById("epBodySchoolNew");
    var comboFactory = global.JzoEditorMetaCombo || null;

    var modal = null;
    var nameInput = null;
    var shortInput = null;
    var provinceInput = null;
    var cityInput = null;
    var errorEl = null;
    var submitBtn = null;
    var cancelBtn = null;
    var provinceCombo = null;
    var cityCombo = null;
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

    function citiesOf(province) {
      return (Region ? Region.citiesOf(province, rowsOf()) : []).sort(orderBySort);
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
      card.appendChild(title);

      var note = document.createElement("p");
      note.className = "ep-school-dialog-note";
      note.textContent = "全称必填；省份与市 / 县从区划字典里选。认不出的两级留空，由老师自己挑。";
      card.appendChild(note);

      nameInput = makeInput(120, "学校全称", "学校全称（必填）");
      shortInput = makeInput(60, "学校简称（可不填）", "学校简称（选填）");
      provinceInput = makeInput(64, "省份", "省份（区划字典第一级）");
      cityInput = makeInput(64, "市 / 县", "市 / 县（区划字典第二级）");
      nameInput.id = "epSchoolCreateName";
      shortInput.id = "epSchoolCreateShort";
      provinceInput.id = "epSchoolCreateProvince";
      cityInput.id = "epSchoolCreateCity";
      card.appendChild(makeField("学校全称 *", nameInput));
      card.appendChild(makeField("学校简称", shortInput));

      var cascade = document.createElement("div");
      cascade.className = "ep-school-cascade";
      cascade.appendChild(makeField("省份", provinceInput));
      cascade.appendChild(makeField("市 / 县", cityInput));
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
      if (comboFactory) {
        provinceCombo = comboFactory.create({
          input: provinceInput,
          strict: true,
          allowFreeText: false,
          openOnClick: true,
          emptyText: "省份要从字典里选",
          onAccept: function (item) {
            regionTouched = true;
            syncCities(item);
            scheduleCheck();
          }
        });
        cityCombo = comboFactory.create({
          input: cityInput,
          strict: true,
          allowFreeText: false,
          openOnClick: true,
          locked: true,
          emptyText: "先选省份，再选市 / 县",
          onAccept: function () {
            regionTouched = true;
            scheduleCheck();
          }
        });
      }

      cancelBtn.addEventListener("click", function () { close(true); });
      submitBtn.addEventListener("click", submit);
      nameInput.addEventListener("input", function () {
        if (!regionTouched) applyRegion(text(nameInput.value));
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

    /** 省一换：市 / 县候选整批换掉，没有下级就锁住并清空（北京这类直辖市就落在省一级）。 */
    function syncCities(province) {
      if (!cityCombo) return;
      var list = citiesOf(province);
      cityCombo.setItems(toItems(list));
      cityCombo.setLocked(!list.length);
      cityCombo.setValue("", null);
      if (cityInput) {
        cityInput.placeholder = list.length ? "市 / 县" : "该省没有下一级区划";
      }
    }

    /** 按全称把省 + 市 / 县摆回去：两级都直接选中，认不出就都留空。 */
    function applyRegion(fullName) {
      if (!provinceCombo || !cityCombo || !Region) return;
      var hit = Region.recognize(fullName, rowsOf());
      provinceCombo.setItems(toItems(provinces()));
      provinceCombo.setValue(hit.province ? text(hit.province.name) : "", hit.province ? hit.province.id : null);
      var list = citiesOf(hit.province);
      cityCombo.setItems(toItems(list));
      cityCombo.setLocked(!list.length);
      if (cityInput) {
        cityInput.placeholder = list.length ? "市 / 县" : "该省没有下一级区划";
      }
      cityCombo.setValue(hit.city && list.length ? text(hit.city.name) : "",
        hit.city && list.length ? hit.city.id : null);
    }

    function selectedRegion() {
      var city = cityCombo ? cityCombo.getItem() : null;
      if (city && text(city.id)) return city;
      var province = provinceCombo ? provinceCombo.getItem() : null;
      return province && text(province.id) ? province : null;
    }

    // ---------------------------------------------------------------- 窗内校验

    function showError(message) {
      var line = text(message);
      errorEl.textContent = line;
      errorEl.hidden = !line;
    }

    function syncBusy() {
      var blocked = busy || Boolean(conflict);
      submitBtn.disabled = blocked;
      submitBtn.setAttribute("aria-busy", busy ? "true" : "false");
      submitBtn.setAttribute("aria-disabled", blocked ? "true" : "false");
      submitBtn.textContent = busy ? "正在入库…" : "新建并入库";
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
        var same = null;
        rows.forEach(function (row) {
          if (same === null && Region.norm(row && row.full_name) === wanted) same = row;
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
          if (clash !== null || Region.norm(row && row.short_name) !== Region.norm(shortWanted)) return;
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
      var full = text(nameInput.value);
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
      if (conflict) {
        showError(conflict);
        return;
      }
      var region = Region
        ? Region.regionText(provinceCombo ? provinceCombo.getItem() : null,
          cityCombo ? cityCombo.getItem() : null)
        : "";
      var regionId = selectedRegion() ? selectedRegion().id : "";
      busy = true;
      syncBusy();
      hostCall("meta.school_create", {
        full_name: full,
        short_name: text(shortInput.value),
        region: region,
        region_id: regionId
      }).then(function (result) {
        var school = (result && result.school) || {};
        var id = text(school.id);
        if (!id) throw new Error("底座没有回学校编号");
        // 新学校刚进字典：顺手重查一次候选，把地区 / 简称 / 频次一起带回来。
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
        applyRecord(record);
        onChange(record);
        notePick(record);
        setHint("", "");
        toast("已入库", "ok");
      }, function (error) {
        busy = false;
        syncBusy();
        // 失败不关窗、不清输入：老师改一个字就能再提交一次。
        showError("建档失败：" + (text(error && error.message) || "未知原因"));
      });
    }

    // ---------------------------------------------------------------- 开合

    function open() {
      if (anyOpen) return;
      build();
      var seed = prefill() || {};
      var typedFull = text(seed.full);
      var typedShort = text(seed.short);
      nameInput.value = typedFull;
      shortInput.value = typedShort && typedShort !== typedFull ? typedShort : "";
      regionTouched = false;
      conflict = "";
      showError("");
      if (provinceCombo && cityCombo) {
        provinceCombo.setItems(toItems(provinces()));
        cityCombo.setItems([]);
        cityCombo.setLocked(true);
      }
      applyRegion(typedFull);
      restoreFocus = document.activeElement;
      modal.hidden = false;
      anyOpen = true;
      syncBusy();
      nameInput.focus();
      try { nameInput.select(); } catch (error) { /* 老浏览器没有 select */ }
      scheduleCheck();
    }

    function close(restore) {
      if (!modal || modal.hidden) return;
      window.clearTimeout(checkTimer);
      checkSeq += 1;
      if (provinceCombo) provinceCombo.close();
      if (cityCombo) cityCombo.close();
      modal.hidden = true;
      anyOpen = false;
      busy = false;
      conflict = "";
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

    return {
      close: function () { close(true); },
      isOpen: function () { return anyOpen; },
      open: open
    };
  }

  global.JzoEditorMetaSchoolCreate = {
    create: create,
    isOpen: function () { return anyOpen; }
  };
})(window);
