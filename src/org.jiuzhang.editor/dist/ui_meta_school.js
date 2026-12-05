/**
 * ui_meta_school.js —— 考试主体「学校」那一侧：全称、地区回显、从名字认学校。
 *
 * 从 ui_meta_fields.js 拆出来的同目录兄弟文件（550 行红线）：那一份管「字段值怎么来、
 * 候选框怎么建」，这一份只管「学校这一格怎么填」。回调全由 ui_meta_fields 交进来，
 * 模块自己不认全局、也不碰别的字段。
 */
(function (global) {
  "use strict";

  function text(value) { return String(value == null ? "" : value).trim(); }

  function create(deps) {
    var dom = deps.dom || {};
    var hostCall = deps.hostCall;
    var panel = deps.panel || {};
    var valueOf = deps.valueOf || function () { return ""; };
    var setValue = deps.setValue || function () {};
    var setMode = deps.setMode || function () {};
    var getMode = deps.getMode || function () { return "school"; };
    var setSchool = deps.setSchool || function () {};
    var onChange = deps.onChange || function () {};
    var bodyFullInput = document.getElementById("epMetaBodyFull");
    var bodyRegionEl = document.getElementById("epMetaBodyRegion");
    var bodyRegionTextEl = document.getElementById("epMetaBodyRegionText");

    /** 全称是老师可改的文字：选到学校时自动带出，改了就按老师改的存（落 exam_org_name）。 */
    function setFullName(value) {
      if (!bodyFullInput) return;
      if (document.activeElement === bodyFullInput) return;
      bodyFullInput.value = text(value);
    }

    /** 所在地区只读回显：按当前参考地区（选了市就是市，只到省就是省）显示，空着就收起。 */
    function renderRegion() {
      if (!bodyRegionEl) return;
      var value = getMode() === "school" ? text(valueOf("region")) : "";
      if (bodyRegionTextEl) bodyRegionTextEl.textContent = value;
      bodyRegionEl.hidden = !value;
    }

    function isSchoolItem(item) {
      return Boolean(item) && (item.kind === "school" || /^school:/.test(text(item.id)));
    }

    /** 候选里点中的是学校：绑 ID、带全称、回显地区；不是学校就当机构留给上层。 */
    function accept(item, typed) {
      if (isSchoolItem(item)) {
        var picked = {
          id: text(item.id).replace(/^school:/, ""),
          full_name: text(item.full_name || item.name),
          short_name: text(item.name)
        };
        setSchool(picked);
        setFullName(picked.full_name);
        renderRegion();
        onChange(picked);
        return;
      }
      // 手打的字不在学校字典里：绑不到 ID，就当机构处理，绝不编一个学校 ID。
      setSchool(null);
      var name = text(typed || (item && item.name));
      if (!name) return;
      hostCall("meta.schools", { q: name, limit: 5 }).then(function (result) {
        var rows = (result && Array.isArray(result.schools)) ? result.schools : [];
        var hit = rows.filter(function (row) {
          return text(row.short_name) === name || text(row.full_name) === name;
        })[0];
        if (!hit) return null;
        var record = {
          id: text(hit.id),
          full_name: text(hit.full_name || hit.short_name),
          short_name: text(hit.short_name || hit.full_name)
        };
        setSchool(record);
        setFullName(record.full_name);
        renderRegion();
        onChange(record);
        return null;
      }, function () { return null; });
    }

    /** 文件名解析出来的校名：先按工作区字典认 ID，认到了就摆成「学校」并带出全称。 */
    function resolveParsed(name) {
      if (!name) return Promise.resolve(null);
      return hostCall("meta.schools", { q: name, limit: 5 }).then(function (result) {
        var rows = (result && Array.isArray(result.schools)) ? result.schools : [];
        var hit = rows.filter(function (row) {
          return text(row.short_name) === name || text(row.full_name) === name;
        })[0];
        if (!hit) return null;
        var record = {
          id: text(hit.id),
          full_name: text(hit.full_name || hit.short_name),
          short_name: text(hit.short_name || hit.full_name)
        };
        setMode("school", { silent: true });
        setValue("body", record.short_name);
        setSchool(record);
        setFullName(record.full_name);
        renderRegion();
        onChange(hit);
        return hit;
      }, function () { return null; });
    }

    /** 学校字典的远程候选：输入框打字时才问，问不到就给空列表。 */
    function remote(query, done) {
      hostCall("meta.schools", { q: query, limit: 8 }).then(function (result) {
        var rows = (result && Array.isArray(result.schools)) ? result.schools : [];
        panel.schoolOptions = rows;
        done(rows.map(function (row) {
          return {
            id: "school:" + text(row.id),
            name: text(row.short_name || row.full_name),
            full_name: text(row.full_name || row.short_name),
            hint: "学校",
            kind: "school"
          };
        }));
      }, function () { done([]); });
    }

    return {
      accept: accept,
      isSchoolItem: isSchoolItem,
      remote: remote,
      renderRegion: renderRegion,
      resolveParsed: resolveParsed,
      setFullName: setFullName,
    };
  }

  global.JzoEditorMetaSchool = { create: create };
})(window);
