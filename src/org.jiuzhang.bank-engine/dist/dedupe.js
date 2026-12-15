/**
 * dedupe.js —— 数据看板里的「查重合并」独立入口（window.DbDedupe）。
 *
 * 全库查重：宿主转发 bank.dedupe_groups（只读）与 bank.dedupe_merge（写令牌由宿主代持）。
 * 一组重复题选一道保留（radio），其余副本勾选并入（checkbox）；合并 = 副本的解析、
 * 来源、分类、扩展并入保留题后删除副本。插件不直连后端、不碰浏览器存储。
 */
(function (global) {
  "use strict";

  var TYPE_LABELS = {
    single_choice: "单选", multiple_choice: "多选",
    fill_blank: "填空", solution: "解答", proof: "证明"
  };
  var FIELD_LABELS = {
    answer: "答案", solution: "解析", difficulty: "难度", grade: "年级",
    topics: "考点", sources: "来源", extensions: "扩展"
  };

  function truncate(text, max) {
    var value = String(text == null ? "" : text);
    return value.length > max ? value.slice(0, max) + "…" : value;
  }

  function create(deps) {
    var call = deps.call;
    var el = deps.el;
    var dock = deps.dock || function () {};

    var section = null;
    var statusEl = null;
    var listEl = null;
    var scanBtn = null;
    var loaded = false;
    var busy = false;
    var groups = [];
    var summary = null;
    var picked = {};      // 组序号 → {primary: id, copies: {id: true}}
    var confirming = {};  // 组序号 → true：正在二次确认
    var note = null;      // 合并成功后要保留的一句提示

    function say(text, tone) {
      if (!statusEl) return;
      statusEl.textContent = text || "";
      statusEl.setAttribute("data-tone", tone || "info");
    }

    function resetPicks() {
      picked = {};
      confirming = {};
      groups.forEach(function (group, index) {
        var ids = Array.isArray(group.ids) ? group.ids : [];
        var first = String(ids[0] || "");
        var copies = {};
        ids.forEach(function (id) {
          if (String(id) !== first) copies[String(id)] = true;
        });
        picked[index] = { primary: first, copies: copies };
      });
    }

    function selectedCopies(index) {
      var entry = picked[index] || { primary: "", copies: {} };
      return Object.keys(entry.copies).filter(function (id) {
        return entry.copies[id] && id !== entry.primary;
      });
    }

    function updateGroupButton(index) {
      var button = listEl.querySelector('[data-dedupe-merge="' + index + '"]');
      if (!button) return;
      var count = selectedCopies(index).length;
      button.disabled = busy || count === 0;
      button.textContent = count > 0
        ? ("合并这组（并入 " + count + " 道副本）")
        : "勾选要并入的副本";
    }

    function renderDoc(group, groupIndex, doc, index) {
      var id = String(doc.id || "");
      var entry = picked[groupIndex];
      var isPrimary = entry.primary === id;
      var row = el("div", "db-dedupe-doc");
      row.setAttribute("data-question-id", id);

      var primaryLabel = el("label", "db-dedupe-choice");
      var radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "db-dedupe-primary-" + groupIndex;
      radio.value = id;
      radio.checked = isPrimary;
      radio.addEventListener("change", function () {
        if (!radio.checked) return;
        entry.primary = id;
        if (entry.copies[id]) delete entry.copies[id];
        confirming[groupIndex] = false;
        renderGroups();
      });
      primaryLabel.appendChild(radio);
      primaryLabel.appendChild(document.createTextNode("保留"));
      row.appendChild(primaryLabel);

      var copyLabel = el("label", "db-dedupe-choice");
      var box = document.createElement("input");
      box.type = "checkbox";
      box.value = id;
      box.checked = !isPrimary && Boolean(entry.copies[id]);
      box.disabled = isPrimary;
      box.addEventListener("change", function () {
        if (box.checked) entry.copies[id] = true;
        else delete entry.copies[id];
        confirming[groupIndex] = false;
        updateGroupButton(groupIndex);
      });
      copyLabel.appendChild(box);
      copyLabel.appendChild(document.createTextNode("并入"));
      row.appendChild(copyLabel);

      var main = el("div", "db-dedupe-doc-main");
      var meta = el("div", "db-dedupe-doc-meta");
      meta.appendChild(el("span", "db-dedupe-id", id));
      var typeText = TYPE_LABELS[doc.type] || String(doc.type || "");
      if (typeText) meta.appendChild(el("span", "db-dedupe-tag", typeText));
      if (doc.difficulty) meta.appendChild(el("span", "db-dedupe-tag", String(doc.difficulty)));
      var source = doc.source && typeof doc.source === "object" ? doc.source : null;
      if (source && source.paper_title) {
        meta.appendChild(el("span", "db-dedupe-tag", "来源·" + String(source.paper_title)));
      }
      main.appendChild(meta);
      main.appendChild(el("p", "db-dedupe-stem", truncate(doc.stem || "（无题干）", 110)));
      row.appendChild(main);
      return row;
    }

    function renderGroup(group, index) {
      var card = el("section", "db-dedupe-group");
      card.setAttribute("data-group", String(index));
      var head = el("div", "db-dedupe-group-head");
      var count = Number(group.count) || (Array.isArray(group.ids) ? group.ids.length : 0);
      head.appendChild(el("h3", "db-dedupe-group-title", "重复组 " + (index + 1) + " · 共 " + count + " 道"));
      var diff = Array.isArray(group.differing_fields) ? group.differing_fields : [];
      if (diff.length) {
        var labels = diff.map(function (field) { return FIELD_LABELS[field] || field; });
        head.appendChild(el("span", "db-dedupe-diff", "差异：" + labels.join("、")));
      } else {
        head.appendChild(el("span", "db-dedupe-diff", "内容完全一致"));
      }
      card.appendChild(head);

      var docs = Array.isArray(group.documents) ? group.documents : [];
      if (count > docs.length) {
        card.appendChild(el("p", "db-dedupe-note",
          "这一组共 " + count + " 道，仅列出前 " + docs.length + " 道。"));
      }
      docs.forEach(function (doc, docIndex) {
        if (!doc || typeof doc !== "object") return;
        card.appendChild(renderDoc(group, index, doc, docIndex));
      });

      var acts = el("div", "db-dedupe-acts");
      var entry = picked[index] || { primary: "" };
      if (confirming[index]) {
        var copies = selectedCopies(index);
        acts.appendChild(el("p", "db-dedupe-confirm",
          "将保留 " + entry.primary + "，并入并删除 " + copies.length + " 道副本，确认合并？"));
        var ok = el("button", "db-dedupe-btn db-dedupe-btn-danger", "确认合并");
        ok.type = "button";
        ok.disabled = busy || copies.length === 0;
        ok.addEventListener("click", function () { mergeGroup(index); });
        acts.appendChild(ok);
        var cancel = el("button", "db-dedupe-btn", "取消");
        cancel.type = "button";
        cancel.disabled = busy;
        cancel.addEventListener("click", function () {
          confirming[index] = false;
          renderGroups();
        });
        acts.appendChild(cancel);
      } else {
        var button = el("button", "db-dedupe-btn", "合并这组");
        button.type = "button";
        button.setAttribute("data-dedupe-merge", String(index));
        var copyCount = selectedCopies(index).length;
        button.disabled = busy || copyCount === 0;
        button.textContent = copyCount > 0
          ? ("合并这组（并入 " + copyCount + " 道副本）")
          : "勾选要并入的副本";
        button.addEventListener("click", function () {
          confirming[index] = true;
          renderGroups();
        });
        acts.appendChild(button);
      }
      card.appendChild(acts);
      return card;
    }

    function renderGroups() {
      if (!listEl) return;
      listEl.textContent = "";
      groups.forEach(function (group, index) {
        listEl.appendChild(renderGroup(group, index));
      });
    }

    function render() {
      if (!section) return;
      scanBtn.disabled = busy;
      scanBtn.setAttribute("aria-busy", String(busy));
      scanBtn.textContent = loaded ? "重新查重" : "开始查重";
      if (busy) {
        say(loaded ? "正在重新扫描全库重复题…" : "正在扫描全库重复题…", "info");
      } else if (note) {
        say(note, "ok");
      } else if (state_error) {
        say(state_error, "error");
      } else if (loaded && summary) {
        var groupCount = Number(summary.group_count) || 0;
        var redundant = Number(summary.redundant) || 0;
        var scanned = Number(summary.scanned) || 0;
        var text = groupCount
          ? ("扫描 " + scanned + " 道题，发现 " + groupCount + " 组重复（冗余 " + redundant + " 道）。")
          : ("扫描 " + scanned + " 道题，没有发现重复题。");
        if (Number(summary.truncated) > 0) {
          text += "另有 " + summary.truncated + " 组未列出（仅显示前 " + groups.length + " 组）。";
        }
        say(text, groupCount ? "warn" : "ok");
      } else {
        say("点击【开始查重】扫描全库重复题。", "info");
      }
      renderGroups();
    }

    var state_error = "";

    function load(keepNote) {
      if (busy) return Promise.resolve(null);
      busy = true;
      state_error = "";
      if (!keepNote) note = null;
      render();
      return call("bank.dedupe_groups", {}).then(function (result) {
        busy = false;
        loaded = true;
        summary = result || {};
        groups = Array.isArray(summary.groups) ? summary.groups : [];
        resetPicks();
        render();
        return summary;
      }, function (error) {
        busy = false;
        state_error = "查重失败：" + ((error && error.message) || "未知原因");
        render();
        return null;
      });
    }

    function mergeGroup(index) {
      if (busy) return;
      var entry = picked[index] || { primary: "", copies: {} };
      var copies = selectedCopies(index);
      var group = groups[index];
      if (!group || !entry.primary || !copies.length) return;
      busy = true;
      state_error = "";
      confirming[index] = false;
      render();
      call("bank.dedupe_merge", { primary_id: entry.primary, copy_ids: copies }).then(function () {
        busy = false;
        note = "已合并：保留 " + entry.primary + "，并入并删除 " + copies.length + " 道副本。";
        dock(note);
        return load(true);
      }, function (error) {
        busy = false;
        state_error = "合并失败：" + ((error && error.message) || "未知原因");
        render();
      });
    }

    function build() {
      section = el("section", "db-dedupe-panel");
      section.id = "dbDedupePanel";
      section.setAttribute("aria-label", "查重合并");
      var head = el("div", "db-panel-head");
      head.appendChild(el("h2", "db-panel-title", "查重合并"));
      scanBtn = el("button", "db-dedupe-btn db-dedupe-scan", "开始查重");
      scanBtn.type = "button";
      scanBtn.addEventListener("click", function () { load(false); });
      head.appendChild(scanBtn);
      section.appendChild(head);
      section.appendChild(el("p", "db-dedupe-desc",
        "按题型、题干、选项、配图找出全库重复题；每组选一道保留，其余副本的解析、来源、分类与扩展并入后删除副本。"));
      statusEl = el("p", "db-dedupe-status", "");
      statusEl.setAttribute("role", "status");
      statusEl.setAttribute("aria-live", "polite");
      section.appendChild(statusEl);
      listEl = el("div", "db-dedupe-list");
      section.appendChild(listEl);
      render();
      return section;
    }

    return {
      node: build(),
      refresh: function () {
        if (!loaded || busy) return Promise.resolve(null);
        return load(true);
      }
    };
  }

  global.DbDedupe = { create: create };
})(window);
