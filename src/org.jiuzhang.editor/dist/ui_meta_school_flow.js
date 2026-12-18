/**
 * ui_meta_school_flow.js —— 学校输入框的「选中即记频次」与「新建学校」入口。
 *
 * 从 ui_meta_school.js 拆出来的同目录兄弟文件（550 行红线）：那一份管候选菜单与
 * 回显，这一份只管两件写动作——每次选中给 pending.db 的 school_pick_stats 记一笔；
 * 输入框旁边那颗【新建学校】按钮把浮动表单（ui_meta_school_create.js）叫出来。
 * 所有 DOM 与状态都由 deps 交进来，模块自己不认全局、也不碰别的字段。
 *
 * 2026-12-05 用户第二轮拍板（覆盖上一轮「回车即建档」与「未命中弹确认」）：
 * - **不再做「字典里有没有」的自动判定**：模糊搜索下「没命中」不可靠，
 *   打「矿泉」会命中「矿泉中学」、打「哈中」也可能命中一堆，自动建档只会误建；
 * - 回车只做一件事：把这一趟实搜的第一条选中；一条都没有就把话说清楚，
 *   让老师自己去点【新建学校】。失焦不再弹任何确认框——只有一套入口，不留两套。
 */
(function (global) {
  "use strict";

  var TOAST_MS = 2000;

  function text(value) { return String(value == null ? "" : value).trim(); }

  function create(deps) {
    var hostCall = deps.hostCall;
    var bodyInput = deps.bodyInput;
    var fullInput = deps.fullInput;
    var normalize = deps.normalize;
    var applyRecord = deps.applyRecord;
    var realShort = deps.realShort;
    var onChange = deps.onChange || function () {};
    var onRenamed = deps.onRenamed || null;
    var setHint = deps.setHint || function () {};
    var closeAll = deps.closeAll || function () {};
    var searchRows = deps.searchRows;
    var refreshCandidates = deps.refreshCandidates || function () { return Promise.resolve([]); };
    var getSelected = deps.getSelected || function () { return null; };

    var toastEl = null;
    var toastTimer = 0;
    // 只认老师亲手敲进去的字：程序回填（选中 / 换批）不算，避免把上一所的简称带进新学校。
    var bodyDirty = false;
    // 最后敲的是哪个框：重新选学校时全称框还留着上一所的名字，预填得听「这次敲的那个框」。
    var lastTyped = "";

    // ---------------------------------------------------------------- 轻提示

    /** 右下角气泡：2 秒淡出、pointer-events: none，不遮输入框也不抢焦点。 */
    function toast(message, tone) {
      var value = text(message);
      if (!value) return;
      if (!toastEl) {
        toastEl = document.createElement("div");
        toastEl.className = "ep-school-toast";
        toastEl.setAttribute("role", "status");
        toastEl.setAttribute("aria-live", "polite");
        document.body.appendChild(toastEl);
      }
      window.clearTimeout(toastTimer);
      toastEl.textContent = value;
      toastEl.setAttribute("data-tone", tone || "ok");
      toastEl.setAttribute("data-show", "false");
      // 连续两次提示也要重新走一遍淡入：先落回隐藏态，再在下一帧点亮。
      void toastEl.offsetWidth;
      toastEl.setAttribute("data-show", "true");
      toastTimer = window.setTimeout(function () {
        toastEl.setAttribute("data-show", "false");
      }, TOAST_MS);
    }

    // ---------------------------------------------------------------- 错误话术

    function conflictMessage(error) {
      var name = text(error && (error.existingFullName || error.existing_full_name));
      if (name) return "❌ 简称冲突，已被【" + name + "】占用，请换一个";
      var code = text(error && (error.detailCode || error.detail_code));
      var message = text(error && error.message);
      if (code === "short_name_conflict" || message.indexOf("简称冲突") >= 0) {
        return message.indexOf("简称冲突") >= 0 ? message : "❌ 简称冲突，请换一个";
      }
      return "";
    }

    function reasonOf(error) {
      var conflict = conflictMessage(error);
      if (conflict) return conflict;
      return text(error && error.message) || "未知原因";
    }

    // ---------------------------------------------------------------- 输入态

    function markDirty() {
      // 简称框是「老师亲手写过简称」的证据；lastTyped 记下最后敲的是哪一个框。
      if (document.activeElement === bodyInput) {
        bodyDirty = true;
        lastTyped = "body";
      } else if (document.activeElement === fullInput) {
        lastTyped = "full";
      }
    }

    if (bodyInput) bodyInput.addEventListener("input", markDirty);
    if (fullInput) fullInput.addEventListener("input", markDirty);

    /** 程序回填 / 重新选学校 / 清空之后，把「老师写过简称」的记号归零。 */
    function resetDirty() {
      bodyDirty = false;
      lastTyped = "";
    }

    /**
     * 表单预填用的全称：最后敲哪个框就听哪个框——重新选学校后全称框还留着
     * 上一所的名字，老师若只在简称框里敲了新词，预填绝不能把旧全称带进新学校。
     */
    function prefillFull() {
      if (lastTyped === "body") {
        return text(bodyInput && bodyInput.value) || text(fullInput && fullInput.value);
      }
      return text(fullInput && fullInput.value) || text(bodyInput && bodyInput.value);
    }

    /**
     * 表单预填用的简称：只取老师亲手在简称框里敲过、且与全称不同的字。
     * 选中过的学校会程序回填简称，那不是「这次输入」，绝不能带进新学校。
     */
    function prefillShort() {
      if (!bodyDirty) return "";
      var short = text(bodyInput && bodyInput.value);
      return short && short !== prefillFull() ? short : "";
    }

    // ---------------------------------------------------------------- 回车：只搜不建

    /**
     * 回车：按当前输入实搜一次，有命中就选中第一条；一条都没有就把老师往
     * 【新建学校】上引——**绝不**替老师决定「这是一所新学校」。
     */
    function onEnter(picker, query) {
      var wanted = text(query);
      if (!wanted || !searchRows) return;
      searchRows(wanted).then(function (rows) {
        // 回车到回执之间老师又改了字：这一趟作废，绝不拿旧名字做任何事。
        if (text(picker.input.value) !== wanted) return;
        if (rows && rows.length) {
          if (deps.pick) deps.pick(rows[0]);
          return;
        }
        closeAll();
        setHint("字典里没有「" + wanted + "」：点【新建学校】填全称与地区就能建档。", "note");
      }, function (error) {
        setHint("学校检索没成功：" + reasonOf(error), "error");
      });
    }

    // ---------------------------------------------------------------- 选中即记频次

    /**
     * 记一次使用：fire-and-forget。失败只当没记上，绝不拦住老师选学校，
     * 也不弹错——频次只关系下一次候选的先后，不关系这一次选中。
     */
    function notePick(record) {
      var code = text(record && record.id);
      if (!code) return;
      try {
        hostCall("meta.school_pick", { code: code }).catch(function () {});
      } catch (error) {
        // 宿主通道本身抛错也不影响选中：没有第二处要兜的。
      }
    }

    // ---------------------------------------------------------------- 简称写回

    /** 没有简称的学校：失焦时把老师填的字写回字典（同名冲突由底座原话拦下）。 */
    function commitShort() {
      var target = getSelected();
      if (!target || !bodyInput || realShort(target)) return;
      var value = text(bodyInput.value);
      var before = text(target.short_name);
      if (!value || value === before) return;
      hostCall("meta.school_create", {
        full_name: target.full_name,
        short_name: value
      }).then(function (result) {
        var saved = normalize((result && result.school) || {});
        if (!saved.id) return;
        saved.has_short = true;
        saved.region = target.region;
        saved.province = target.province;
        saved.region_id = target.region_id;
        resetDirty();
        applyRecord(saved);
        if (onRenamed) onRenamed(saved);
        else onChange(saved);
        setHint("简称已写回学校字典：" + (before && before !== saved.full_name
          ? before + " → " : "") + saved.short_name, "ok");
      }, function (error) {
        var message = conflictMessage(error)
          || ("简称没写回去：" + reasonOf(error));
        setHint(message, "error");
        if (bodyInput) {
          bodyInput.readOnly = false;
          bodyInput.focus();
        }
      });
    }

    // ---------------------------------------------------------------- 新建学校

    // 浮动表单是同目录兄弟模块：流程只把它叫出来，表单里的预填 / 级联 / 校验全归它。
    var createDialog = null;
    if (global.JzoEditorMetaSchoolCreate) {
      createDialog = global.JzoEditorMetaSchoolCreate.create({
        hostCall: hostCall,
        regions: deps.regions || function () { return []; },
        searchRows: searchRows,
        normalize: normalize,
        applyRecord: applyRecord,
        onChange: onChange,
        getSelected: getSelected,
        notePick: notePick,
        refreshCandidates: refreshCandidates,
        toast: toast,
        setHint: setHint,
        prefill: function () { return { full: prefillFull(), short: prefillShort() }; }
      });
    }

    return {
      commitShort: commitShort,
      notePick: notePick,
      onEnter: onEnter,
      openCreate: function () { if (createDialog) createDialog.open(); },
      openEdit: function () { if (createDialog) createDialog.openEdit(); },
      resetDirty: resetDirty
    };
  }

  global.JzoEditorMetaSchoolFlow = { create: create };
})(window);
