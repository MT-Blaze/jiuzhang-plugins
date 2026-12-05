/**
 * 知识点与考点 · 模块树（v20）：模块 → 知识点 → 考点，两段台阶。
 * 教材章节不再是知识点的必经入口：章节与模块的关系由知识点派生，
 * 原六级章节树整体降级为「教材对照」标签页（见 linkage_tree.js）。
 * 没有挂模块的知识点走顶部搜索（候选含全部知识点，标出各自所属模块）。
 * 模块行默认折叠，点名称展开并懒加载该模块下的知识点；知识点下仍挂考点子树。
 * 整块下架：删本文件、dict.html 引用行与 panels.js 的 module-linkage 分支即可。
 */
(function () {
  "use strict";

  var MODULE_URL = "/api/bank/engine/linkage/modules";
  var POINT_URL = "/api/bank/engine/dict/dim_knowledge_points";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function foldOf(box, track, key, label, onOpen) {
    return {
      open: function () {
        track[key] = true;
        box.hidden = false;
        if (label) label.setAttribute("aria-expanded", "true");
        return onOpen ? onOpen() : Promise.resolve();
      },
      close: function () {
        track[key] = false;
        box.hidden = true;
        if (label) label.setAttribute("aria-expanded", "false");
      },
      isClosed: function () { return box.hidden; }
    };
  }

  function mount(panel, ctx) {
    var G = window.DcLinkGuide;
    var wrap = el("section", "dkl-wrap dkm-wrap");
    wrap.setAttribute("aria-label", "模块与知识点折叠树");

    // ---------- 顶部搜索：没有模块的知识点只能从这里找到 ----------
    var search = el("div", "dkm-search");
    var input = el("input", "dkm-search-input");
    input.type = "search";
    input.setAttribute("autocomplete", "off");
    input.setAttribute("placeholder", "搜知识点（含未挂模块的）");
    input.setAttribute("aria-label", "按名称搜索知识点，候选包含未挂模块的知识点");
    search.appendChild(input);
    var resultList = el("ul", "dkl-list dkm-results");
    resultList.setAttribute("aria-label", "知识点搜索结果");
    search.appendChild(resultList);

    var tree = el("div", "dkl-tree");
    var live = el("p", "dc-sr-only", "");
    live.setAttribute("role", "status");
    live.setAttribute("aria-live", "polite");
    wrap.appendChild(search);
    wrap.appendChild(tree);
    wrap.appendChild(live);
    panel.appendChild(wrap);

    var expanded = {};
    var pointsCache = {};
    var searchSeq = 0;
    var loadSeq = 0;

    function setStatus(text) { live.textContent = text; }

    function dictController(url, reload) {
      return { url: url, ctx: ctx, reload: reload, setStatus: setStatus };
    }

    // ---------- 知识点（第二级）：主知识点 + 考点子树 ----------
    function pointNode(point, prefix, isLast, moduleId, reloadPoints) {
      var li = el("li", "dkl-node dkl-point");
      li.setAttribute("data-id", String(point.id));
      li.setAttribute("role", "treeitem");
      li.draggable = true;
      var row = el("div", "dkl-row dkl-row-point");
      row.appendChild(G.lines(prefix, isLast));
      row.appendChild(G.span(prefix, isLast));
      var nameBtn = G.nameButton(point.name, "主知识点「" + point.name + "」", function (button) {
        window.DcRowOps.editCell(dictController(POINT_URL), button, point,
          { key: "name", label: "名称" });
      }, function () {
        if (fold.isClosed()) fold.open(); else fold.close();
      });
      row.appendChild(nameBtn);
      var badge = el("span", "dkl-badge dkm-badge", "");
      row.appendChild(badge);
      row.appendChild(G.sort(point.sort_order, "知识点「" + point.name + "」的排序号",
        function (value) {
          return window.DcLinkageSort.reorderModulePoints(
            moduleId, point.id, pointsCache[moduleId] || [], value,
            function () { return reloadPoints(true); }
          ).then(function () { setStatus("模块内知识点顺序已保存。"); });
        }));
      var grip = el("span", "dkl-grip", "⠿");
      grip.setAttribute("aria-hidden", "true");
      row.appendChild(grip);
      var ops = el("div", "dkl-ops");
      ops.appendChild(G.opButton("删除", true, "删除主知识点「" + point.name + "」", function (button) {
        window.DcRowOps.deleteRow(dictController(POINT_URL, function () {
          return reloadPoints(true);
        }), point, button);
      }));
      row.appendChild(ops);
      li.appendChild(row);
      var examPoints = window.DcLinkageExamPoints.mount({
        point: point,
        prefix: G.childPrefix(prefix, isLast),
        status: setStatus,
        onCount: function (count) { badge.textContent = count + " 个考点"; }
      });
      li.appendChild(examPoints.el);
      var fold = foldOf(examPoints.el, expanded, "p" + point.id, nameBtn, function () {
        return examPoints.open();
      });
      if (expanded["p" + point.id]) fold.open(); else fold.close();
      return li;
    }

    // ---------- 模块（第一级）：默认折叠，展开才问该模块的知识点 ----------
    function moduleNode(module) {
      var li = el("li", "dkl-node dkm-module");
      li.setAttribute("data-module-id", String(module.id));
      li.setAttribute("role", "treeitem");
      var row = el("div", "dkl-row dkl-row-module");
      var nameBtn = G.nameButton(module.name, "模块「" + module.name + "」", null, function () {
        if (fold.isClosed()) fold.open(); else fold.close();
      });
      row.appendChild(nameBtn);
      row.appendChild(el("span", "dkl-sub", module.code));
      var badge = el("span", "dkl-badge", "");
      row.appendChild(badge);
      li.appendChild(row);

      var pointList = el("ul", "dkl-list dkl-children dkm-point-list");
      pointList.setAttribute("role", "group");
      pointList.setAttribute("aria-label", "「" + module.name + "」的知识点");
      pointList.hidden = true;
      li.appendChild(pointList);
      var painted = false;

      function paintPoints() {
        var rows = pointsCache[module.id] || [];
        pointList.textContent = "";
        rows.forEach(function (point) {
          pointList.appendChild(pointNode(point, [], false, module.id, ensurePoints));
        });
        if (rows.length) {
          pointList.appendChild(G.ghost([], "添加知识点",
            "为模块「" + module.name + "」新增知识点", function (button) { addPoint(button); }));
        } else {
          pointList.appendChild(G.empty([], "该模块下还没有知识点。", {
            label: "为模块「" + module.name + "」新增知识点",
            onClick: function (button) { addPoint(button); }
          }));
        }
        badge.textContent = rows.length + " 个知识点";
        painted = true;
      }

      function ensurePoints(force) {
        if (!force && pointsCache[module.id]) {
          paintPoints();
          return Promise.resolve();
        }
        return window.DcClient.fetchJson(
          MODULE_URL + "/" + module.id + "/points"
        ).then(function (data) {
          pointsCache[module.id] = data.items || [];
          paintPoints();
        }).catch(function (error) {
          pointList.textContent = "";
          pointList.appendChild(G.empty([], "知识点加载失败：" + error.message));
        });
      }

      var fold = foldOf(pointList, expanded, "m" + module.id, nameBtn, function () {
        return painted ? Promise.resolve() : ensurePoints(false);
      });

      function addPoint(anchor) {
        fold.open().then(function () {
          window.DcLinkageAdd.pointToModule({
            module: module, host: pointList, prefix: [], anchor: anchor,
            before: pointList.querySelector(":scope > .dc-ghost-item")
              || pointList.querySelector(":scope > .dkl-empty"),
            onDone: function () {
              ensurePoints(true).then(function () {
                setStatus("已在模块「" + module.name + "」下新增知识点。");
              });
            }
          });
        });
      }

      window.DcDnd.attach(pointList, {
        onOrder: function (ids) {
          if (!ids.length) return;
          window.DcClient.writeJson(
            MODULE_URL + "/" + module.id + "/points/order", { point_ids: ids }, "PUT"
          ).then(function () {
            var byId = {};
            (pointsCache[module.id] || []).forEach(function (point) { byId[point.id] = point; });
            pointsCache[module.id] = ids.map(function (id) { return byId[id]; }).filter(Boolean);
            paintPoints();
            setStatus("模块内知识点顺序已保存。");
          }).catch(function (error) {
            window.DcDialog.alert({ title: "排序保存失败", message: error.message });
            ensurePoints(true);
          });
        }
      });

      if (expanded["m" + module.id]) fold.open(); else fold.close();
      return li;
    }

    // ---------- 搜索：候选含未挂模块的知识点，行上标出所属模块 ----------
    function searchHead(text) {
      var li = el("li", "dkm-search-head", text);
      return li;
    }

    function searchPointRow(point) {
      var li = el("li", "dkl-node dkl-point dkm-result");
      li.setAttribute("data-id", String(point.point_id));
      li.setAttribute("role", "treeitem");
      var row = el("div", "dkl-row dkl-row-point");
      var nameBtn = G.nameButton(point.name, "知识点「" + point.name + "」", function (button) {
        window.DcRowOps.editCell(dictController(POINT_URL), button, point,
          { key: "name", label: "名称" });
      }, function () {
        if (fold.isClosed()) fold.open(); else fold.close();
      });
      row.appendChild(nameBtn);
      var names = Array.isArray(point.module_names) ? point.module_names : [];
      row.appendChild(el("span", "dkl-sub dkm-modules-hint",
        names.length ? names.join(" / ") : "未挂模块"));
      var badge = el("span", "dkl-badge", "");
      row.appendChild(badge);
      li.appendChild(row);
      var examPoints = window.DcLinkageExamPoints.mount({
        point: { id: point.point_id, name: point.name, code: point.code,
          subject_id: point.subject_id, parent_id: point.parent_id, sort_order: 0 },
        prefix: [],
        status: setStatus,
        onCount: function (count) { badge.textContent = count + " 个考点"; }
      });
      li.appendChild(examPoints.el);
      var fold = foldOf(examPoints.el, expanded, "s" + point.point_id, nameBtn, function () {
        return examPoints.open();
      });
      fold.close();
      return li;
    }

    function runSearch(raw) {
      var query = String(raw || "").trim();
      var seq = ++searchSeq;
      resultList.textContent = "";
      if (!query) return;
      var g = ctx.globals.query();
      var params = new URLSearchParams();
      params.set("q", query.slice(0, 100));
      params.set("limit", "20");
      if (g.subject_id) params.set("subject_id", String(g.subject_id));
      window.DcClient.fetchJson(
        "/api/bank/engine/knowledge-points?" + params.toString()
      ).then(function (data) {
        if (seq !== searchSeq || !wrap.isConnected) return;
        var rows = data.items || [];
        resultList.textContent = "";
        if (!rows.length) {
          resultList.appendChild(searchHead("没有匹配的知识点。"));
          return;
        }
        resultList.appendChild(searchHead("搜索结果（" + rows.length + " 条，点名称看考点）："));
        rows.forEach(function (point) { resultList.appendChild(searchPointRow(point)); });
      }).catch(function (error) {
        if (seq !== searchSeq || !wrap.isConnected) return;
        resultList.textContent = "";
        resultList.appendChild(searchHead("搜索失败：" + error.message));
      });
    }

    var searchTimer = 0;
    input.addEventListener("input", function () {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(function () { runSearch(input.value); }, 220);
    });
    input.addEventListener("keydown", function (event) {
      if (String(event.key || "") !== "Escape") return;
      event.preventDefault();
      input.value = "";
      runSearch("");
    });

    // ---------- 装载 ----------
    function notice(text) {
      tree.textContent = "";
      var ul = el("ul", "dkl-list dkl-books");
      ul.setAttribute("role", "tree");
      ul.appendChild(G.empty([], text));
      tree.appendChild(ul);
    }

    function scopedUrl(path) {
      var g = ctx.globals.query();
      var pairs = [];
      if (g.subject_id) pairs.push("subject_id=" + encodeURIComponent(g.subject_id));
      return pairs.length ? path + "?" + pairs.join("&") : path;
    }

    function load() {
      var seq = ++loadSeq;
      tree.textContent = "";
      pointsCache = {};
      expanded = {};
      window.DcClient.fetchJson(scopedUrl(MODULE_URL)).then(function (data) {
        if (!wrap.isConnected || seq !== loadSeq) return;
        var modules = data.items || [];
        if (!modules.length) {
          notice("当前学科还没有模块（模块目前只建了数学）：先用上方搜索找知识点，或到「教材对照」按章节看。");
          return;
        }
        var ul = el("ul", "dkl-list dkm-modules");
        ul.setAttribute("role", "tree");
        ul.setAttribute("aria-label", "模块 → 知识点");
        modules.forEach(function (module) {
          var node = moduleNode(module);
          var badge = node.querySelector(".dkl-badge");
          if (badge) badge.textContent = (module.point_count || 0) + " 个知识点";
          ul.appendChild(node);
        });
        tree.appendChild(ul);
        setStatus("模块清单已载入：" + modules.length + " 个模块。");
      }).catch(function (error) {
        if (!wrap.isConnected || seq !== loadSeq) return;
        notice("模块树加载失败：" + error.message);
      });
    }

    function onGlobals() {
      if (!wrap.isConnected) {
        document.removeEventListener(window.DcGlobals.EVENT_NAME, onGlobals);
        return;
      }
      load();
    }
    document.addEventListener(window.DcGlobals.EVENT_NAME, onGlobals);
    load();
    return wrap;
  }

  window.DcModuleTree = { mount: mount };
})();
