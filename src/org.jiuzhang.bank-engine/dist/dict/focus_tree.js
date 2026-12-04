/**
 * 考点树：章号 | 章名 | 讲序号 | 讲 | 考点N | 考点 六列表，三棵树共用一套交互。
 * 数据只来自 /api/bank/engine/focus-trees/{tree}，写完立即回读，刷新后照旧。
 * 章号按顶层顺序显示「第一章」，双击就地改章序；章名展示时剥掉「第1章 」这类
 * 编号前缀，库中名称不动；讲序号按章内当前顺序显示「第一讲」，双击就地改讲序；
 * 讲名展示时剥掉「1.1 」这类前缀；考点N 按讲内顺序自动编号（考点一、考点二…），
 * 章 / 讲 / 考点三者共用 focus_order.js 的单框编辑。菜单交给 focus_menu.js，
 * 展开状态交给 focus_fold.js。
 */
(function () {
  "use strict";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function api(tree) {
    return "/api/bank/engine/focus-trees/" + encodeURIComponent(tree);
  }

  function fail(error, action) {
    window.DcDialog.alert({
      title: action + "失败",
      message: (error && error.message) || "未知原因"
    });
  }

  function childrenOf(nodes) {
    var map = {};
    nodes.forEach(function (node) {
      var key = node.parent_id == null ? 0 : node.parent_id;
      if (!map[key]) map[key] = [];
      map[key].push(node);
    });
    return map;
  }

  var TALK_PREFIX = /^\s*\d+(?:\.\d+)+\s+/;
  var CHAP_PREFIX = /^\s*第\s*\d+\s*章\s*/;

  /** 讲名展示只剥掉「1.1 」这类章节编号前缀，库中名称原样保留。 */
  function talkLabel(name) {
    var text = String(name == null ? "" : name);
    var cut = text.replace(TALK_PREFIX, "");
    return cut || text;
  }

  /** 章名展示只剥掉「第1章 」这类编号前缀，库中名称原样保留。 */
  function chapterLabel(name) {
    var text = String(name == null ? "" : name);
    var cut = text.replace(CHAP_PREFIX, "");
    return cut || text;
  }

  /** 考点列：讲下所有后代按深度优先平铺，第三级之后的节点靠缩进表达层级。 */
  function descendants(talkId, map) {
    var out = [];
    function walk(parentId, depth) {
      (map[parentId] || []).forEach(function (node, index) {
        out.push({ node: node, depth: depth, index: index });
        walk(node.id, depth + 1);
      });
    }
    walk(talkId, 0);
    return out;
  }

  /** 新建 / 改名共用输入框；anchor 传触发按钮，关闭后焦点归位。 */
  function askName(spec) {
    window.DcDialog.open({
      title: spec.title,
      message: spec.message,
      confirmText: spec.confirmText,
      anchor: spec.anchor,
      fields: [{ key: "name", label: "名称", value: spec.value || "", required: true }],
      onConfirm: function (values) {
        spec.onSubmit(values.name.trim());
      }
    });
  }

  function mount(host, ctx, tree) {
    host.textContent = "";
    var list = el("div", "dc-focus-list");
    host.appendChild(list);
    var latest = [];
    var state = window.DcFocusFold
      ? window.DcFocusFold.load(tree)
      : { chapters: {}, talks: {} };
    var menu = window.DcFocusMenu.create();
    var foldTimer = null;
    var draftCtl = window.DcFocusDraft.create({
      api: api(tree),
      paint: paint,
      afterWrite: afterWrite,
      fail: fail
    });

    function cancelFold() { if (foldTimer) window.clearTimeout(foldTimer); foldTimer = null; }

    function toggleFold(kind, id) {
      if (kind === "chapter") state.chapters[id] = !state.chapters[id];
      else state.talks[id] = !state.talks[id];
      if (window.DcFocusFold) window.DcFocusFold.save(tree, state);
      paint();
    }

    /** 删除子树后忘掉它的展开记录，避免 SQLite 复用同 id 时新节点继承旧状态。 */
    function forgetFold(rootId) {
      var map = childrenOf(latest);
      var changed = false;
      function walk(id) {
        if (state.chapters[id]) { delete state.chapters[id]; changed = true; }
        if (state.talks[id]) { delete state.talks[id]; changed = true; }
        (map[id] || []).forEach(function (child) { walk(child.id); });
      }
      walk(rootId);
      if (changed && window.DcFocusFold) window.DcFocusFold.save(tree, state);
    }

    /** 整行折叠：单击章 / 讲单元格延时判定，双击改名时取消待执行的折叠。 */
    list.addEventListener("click", function (event) {
      if (event.detail > 1) { cancelFold(); return; }
      var target = event.target;
      if (!target || !target.closest) return;
      if (target.closest("button, a, input, textarea, select, .dc-focus-col-resizer")) return;
      var talkCell = target.closest(".dc-focus-talk-cell");
      var chapterCell = talkCell ? null : target.closest(".dc-focus-chapter-cell");
      var cell = talkCell || chapterCell;
      if (!cell) return;
      var kind = talkCell ? "talk" : "chapter";
      var id = cell.getAttribute("data-" + kind + "-id");
      if (id == null) return;
      cancelFold();
      foldTimer = window.setTimeout(function () {
        foldTimer = null;
        toggleFold(kind, id);
      }, 300);
    });
    list.addEventListener("dblclick", cancelFold, true);

    host.addEventListener("contextmenu", function (event) {
      var target = event.target;
      if (!target || !target.closest) return;
      if (target.closest("button, a, input, textarea, select, .dc-focus-name")) return;
      event.preventDefault();
      menu.show([{
        label: "新增根章",
        run: createRoot
      }], { x: event.clientX, y: event.clientY });
    });

    function afterWrite(created, kind) {
      if (kind === "talk" && created) {
        window.DcFocusFold.expandTalk(tree, state, created.id);
      }
      reload();
    }

    function createRoot() {
      askName({
        title: "新增根章",
        message: "新章会出现在这棵树的顶层末尾。",
        confirmText: "新增",
        onSubmit: function (name) {
          window.DcClient.writeJson(api(tree) + "/nodes", {
            name: name, parent_id: null
          }, "POST").then(afterWrite).catch(function (error) {
            fail(error, "新增");
          });
        }
      });
    }

    function remove(node, anchor) {
      window.DcDialog.open({
        title: "删除考点",
        message: "删除「" + node.name + "」会连同其下所有子节点一起删除，确定吗？",
        confirmText: "删除",
        anchor: anchor,
        onConfirm: function () {
          window.DcClient.writeJson(api(tree) + "/nodes/" + node.id, null, "DELETE")
            .then(function () {
              forgetFold(node.id);
              afterWrite();
            }).catch(function (error) { fail(error, "删除"); });
        }
      });
    }

    /** 双击名称 → 行内输入：Enter / 失焦保存，Esc 取消；重名由后端 409 拦下。 */
    function inlineRename(node, nameEl, display) {
      if (nameEl.querySelector("input")) return;
      var shown = display == null ? node.name : display;
      var input = document.createElement("input");
      input.type = "text";
      input.className = "dc-focus-inline-input";
      input.value = shown;
      input.setAttribute("aria-label", "重命名「" + shown + "」");
      nameEl.textContent = "";
      nameEl.appendChild(input);
      input.focus();
      input.select();
      var done = false;

      function finish(save) {
        if (done) return;
        done = true;
        var value = input.value.trim();
        if (!save || !value || value === shown) {
          nameEl.textContent = shown;
          return;
        }
        nameEl.textContent = value;
        window.DcClient.writeJson(api(tree) + "/nodes/" + node.id, {
          name: value
        }, "PUT").then(afterWrite).catch(function (error) {
          nameEl.textContent = shown;
          fail(error, "重命名");
        });
      }

      input.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          finish(true);
        } else if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          finish(false);
        }
      });
      input.addEventListener("blur", function () { finish(true); });
      input.addEventListener("dblclick", function (event) { event.stopPropagation(); });
    }

    function nameEl(node, className, text) {
      var shown = text == null ? node.name : text;
      var span = el("span", "dc-focus-name " + className, shown);
      span.title = "双击改名";
      span.addEventListener("dblclick", function (event) {
        event.preventDefault();
        event.stopPropagation();
        inlineRename(node, span, shown);
      });
      return span;
    }

    function caret(expanded, label, onToggle) {
      var btn = el("button", "dc-focus-caret", expanded ? "▾" : "▸");
      btn.type = "button";
      btn.setAttribute("aria-expanded", expanded ? "true" : "false");
      btn.setAttribute("aria-label", label);
      btn.addEventListener("click", function (event) {
        event.stopPropagation();
        onToggle();
      });
      return btn;
    }

    /** 行内两颗小按钮：＋ 在下方就地插入空白同级行，删除走既有确认框。 */
    function rowActions(node, index, kind, kindLabel, displayName) {
      var box = el("span", "dc-focus-actions");
      var add = el("button", "dc-focus-add", "＋");
      add.type = "button";
      add.title = "在「" + displayName + "」下方新增同级" + kindLabel;
      add.setAttribute("aria-label", "在「" + displayName + "」下方新增同级" + kindLabel);
      add.addEventListener("click", function (event) {
        event.stopPropagation();
        draftCtl.begin(kind, node, index);
      });
      var del = el("button", "dc-focus-del", "删除");
      del.type = "button";
      del.title = "删除「" + node.name + "」";
      del.setAttribute("aria-label", "删除「" + node.name + "」");
      del.addEventListener("click", function (event) {
        event.stopPropagation();
        remove(node, del);
      });
      box.appendChild(add);
      box.appendChild(del);
      return box;
    }

    function head() { return el("div", "dc-focus-cell-head"); }

    function chapterHead(chapter, hasTalks, index) {
      var box = head();
      var label = chapterLabel(chapter.name);
      if (hasTalks) {
        box.appendChild(caret(!!state.chapters[chapter.id], "折叠 / 展开章「" + label + "」",
          function () { toggleFold("chapter", chapter.id); }));
      }
      box.appendChild(nameEl(chapter, "dc-focus-chapter-name", label));
      box.appendChild(rowActions(chapter, index, "chapter", "章", label));
      return box;
    }

    function talkHead(talk, hasPoints, index) {
      var box = head();
      var label = talkLabel(talk.name);
      if (hasPoints) {
        box.appendChild(caret(!!state.talks[talk.id], "折叠 / 展开讲「" + label + "」",
          function () { toggleFold("talk", talk.id); }));
      }
      box.appendChild(nameEl(talk, "dc-focus-talk-name", label));
      box.appendChild(rowActions(talk, index, "talk", "讲", label));
      return box;
    }

    function pointHead(entry) {
      var box = head();
      box.appendChild(nameEl(entry.node, "dc-focus-point-name"));
      box.appendChild(rowActions(entry.node, entry.index, "point", "考点", entry.node.name));
      return box;
    }

    /** 序号格共用参数：节点、当前序号、兄弟总数、展示名，提交后整表回读。 */
    function orderSpec(node, index, total, name) {
      return {
        node: node,
        index: index,
        total: total,
        name: name,
        url: api(tree) + "/nodes/" + node.id + "/order",
        onDone: reload,
        onFail: function (error) { fail(error, "排序"); }
      };
    }

    /** 章号列：按顶层当前顺序显示「第一章」，双击就地改章序，提交后整表回读。 */
    function chapterOrderCell(chapter, index, total) {
      return window.DcFocusOrder.cell("chapter",
        orderSpec(chapter, index, total, chapterLabel(chapter.name)));
    }

    /** 讲序号列：按章内当前顺序显示「第一讲」，双击就地改讲序，提交后整表回读。 */
    function talkOrderCell(talk, index, total) {
      return window.DcFocusOrder.cell("talk",
        orderSpec(talk, index, total, talkLabel(talk.name)));
    }

    /** 考点N 标签格：显示「考点一」，双击就地改序号，提交后整表回读重排；无考点时留空。 */
    function labelCell(entry, total) {
      if (!entry) return window.DcFocusOrder.cell("point", null);
      return window.DcFocusOrder.cell("point",
        orderSpec(entry.node, entry.index, total, entry.node.name));
    }

    function cell(className, colspan) {
      var td = document.createElement("td");
      td.className = "dc-focus-cell " + className;
      if (colspan) td.colSpan = colspan;
      return td;
    }

    function row(className) {
      var tr = document.createElement("tr");
      if (className) tr.className = className;
      return tr;
    }

    function renderTable(nodes) {
      if (window.DcFocusColumns) window.DcFocusColumns.clear(list);
      list.textContent = "";
      var draft = draftCtl.current();
      var table = el("table", "dc-focus-table");
      var colgroup = document.createElement("colgroup");
      ["dc-col-chapter-order", "dc-col-chapter", "dc-col-talk-order",
        "dc-col-talk", "dc-col-label", "dc-col-point"].forEach(function (name) {
        var col = document.createElement("col");
        col.className = name;
        colgroup.appendChild(col);
      });
      table.appendChild(colgroup);
      var tbody = el("tbody");
      table.appendChild(tbody);
      list.appendChild(table);

      if (!nodes.length) {
        var emptyRow = row();
        emptyRow.appendChild(cell("dc-focus-empty-cell dc-focus-col-chapter-order"));
        emptyRow.appendChild(cell("dc-focus-empty-cell dc-focus-col-chapter"));
        emptyRow.appendChild(cell("dc-focus-empty-cell dc-focus-col-talk-order"));
        emptyRow.appendChild(cell("dc-focus-empty-cell dc-focus-col-talk"));
        emptyRow.appendChild(cell("dc-focus-empty-cell dc-focus-col-label"));
        var emptyPoint = cell("dc-focus-empty-cell dc-focus-col-point");
        emptyPoint.appendChild(el("p", "", "这棵树还没有考点。"));
        emptyPoint.appendChild(el("p", "dc-focus-empty-hint", "在空白处右键可新增根章。"));
        emptyRow.appendChild(emptyPoint);
        tbody.appendChild(emptyRow);
        if (window.DcFocusColumns) window.DcFocusColumns.mount(list, table);
        return;
      }

      var map = childrenOf(nodes);
      var chapters = map[0] || [];

      /** 章 / 讲草稿行：排在目标章、目标讲整块之后，外形由 focus_draft.js 提供。 */
      function appendChapterDraft(chapterIndex) {
        if (!draft || draft.kind !== "chapter" || draft.index !== chapterIndex) return;
        tbody.appendChild(draftCtl.chapterRow(cell));
      }

      function appendTalkDraft() {
        tbody.appendChild(draftCtl.talkRow(cell));
      }

      chapters.forEach(function (chapter, chapterIndex) {
        var talks = map[chapter.id] || [];
        var talkDraft = draft && draft.kind === "talk" && draft.parentId === chapter.id
          ? draft.index : -1;
        if (!talks.length) {
          var single = row("dc-focus-chapter-row");
          single.appendChild(chapterOrderCell(chapter, chapterIndex, chapters.length));
          var chapterCell = cell("dc-focus-chapter-cell", 5);
          chapterCell.setAttribute("data-chapter-id", String(chapter.id));
          chapterCell.appendChild(chapterHead(chapter, false, chapterIndex));
          single.appendChild(chapterCell);
          tbody.appendChild(single);
          appendChapterDraft(chapterIndex);
          return;
        }
        if (!state.chapters[chapter.id]) {
          var foldedRow = row("dc-focus-chapter-row is-folded");
          foldedRow.appendChild(chapterOrderCell(chapter, chapterIndex, chapters.length));
          var foldedCell = cell("dc-focus-chapter-cell", 5);
          foldedCell.setAttribute("data-chapter-id", String(chapter.id));
          foldedCell.appendChild(chapterHead(chapter, true, chapterIndex));
          foldedRow.appendChild(foldedCell);
          tbody.appendChild(foldedRow);
          appendChapterDraft(chapterIndex);
          return;
        }

        var blocks = talks.map(function (talk, talkIndex) {
          var isFolded = !state.talks[talk.id];
          var entries = isFolded ? [] : descendants(talk.id, map);
          if (draft && draft.kind === "point" && !isFolded) {
            var at = -1;
            for (var k = 0; k < entries.length; k += 1) {
              if (entries[k].node.id === draft.node.id) { at = k; break; }
            }
            if (at >= 0) {
              var depth = entries[at].depth;
              var end = at + 1;
              while (end < entries.length && entries[end].depth > depth) end += 1;
              entries = entries.slice();
              entries.splice(end, 0, { draft: true, depth: depth });
            }
          }
          return {
            talk: talk, index: talkIndex, folded: isFolded, entries: entries,
            height: isFolded ? 1 : Math.max(1, entries.length)
          };
        });
        var totalRows = blocks.reduce(function (sum, block) {
          return sum + block.height;
        }, 0) + (talkDraft >= 0 ? 1 : 0);
        var first = true;
        blocks.forEach(function (block) {
          for (var i = 0; i < block.height; i += 1) {
            var tr = row(i === 0 ? "dc-focus-talk-row" : "dc-focus-point-row");
            if (first) {
              var orderCell = chapterOrderCell(chapter, chapterIndex, chapters.length);
              orderCell.rowSpan = totalRows;
              tr.appendChild(orderCell);
              var chapterCell = cell("dc-focus-chapter-cell");
              chapterCell.rowSpan = totalRows;
              chapterCell.setAttribute("data-chapter-id", String(chapter.id));
              chapterCell.appendChild(chapterHead(chapter, true, chapterIndex));
              tr.appendChild(chapterCell);
              first = false;
            }
            if (i === 0) {
              var indexCell = talkOrderCell(block.talk, block.index, talks.length);
              if (!block.folded) indexCell.rowSpan = block.height;
              tr.appendChild(indexCell);
              var talkCell = cell("dc-focus-talk-cell");
              talkCell.setAttribute("data-talk-id", String(block.talk.id));
              if (block.folded) {
                talkCell.colSpan = 3;
                talkCell.classList.add("is-folded");
              } else {
                talkCell.rowSpan = block.height;
              }
              talkCell.appendChild(talkHead(block.talk, (map[block.talk.id] || []).length > 0, block.index));
              tr.appendChild(talkCell);
            }
            if (!block.folded) {
              var entry = block.entries[i];
              if (entry && entry.draft) {
                tr = draftCtl.pointRow(cell, entry.depth);
              } else {
                var siblings = entry ? (map[entry.node.parent_id] || []).length : 0;
                tr.appendChild(labelCell(entry, siblings));
                var pointCell = cell("dc-focus-point-cell");
                if (entry) {
                  pointCell.style.paddingLeft = (10 + entry.depth * 18) + "px";
                  pointCell.appendChild(pointHead(entry));
                } else {
                  pointCell.appendChild(el("span", "dc-focus-empty-point", "—"));
                }
                tr.appendChild(pointCell);
              }
            }
            tbody.appendChild(tr);
          }
          if (block.index === talkDraft) appendTalkDraft();
        });
        appendChapterDraft(chapterIndex);
      });
      if (window.DcFocusColumns) window.DcFocusColumns.mount(list, table);
      draftCtl.focus(list);
    }

    function paint() {
      if (host.isConnected) renderTable(latest);
    }

    function reload() {
      window.DcClient.fetchJson(api(tree)).then(function (data) {
        if (!host.isConnected) return;
        latest = data.nodes || [];
        renderTable(latest);
      }).catch(function (error) {
        if (!host.isConnected) return;
        if (window.DcFocusColumns) window.DcFocusColumns.clear(list);
        list.textContent = "";
        var box = el("p", "dc-panel-state dc-panel-error", "加载失败：" + error.message);
        box.setAttribute("role", "alert");
        list.appendChild(box);
        var retry = el("button", "dc-btn", "重试");
        retry.type = "button";
        retry.addEventListener("click", reload);
        list.appendChild(retry);
      });
    }

    reload();
  }

  window.DcFocusTree = { mount: mount };
})();
