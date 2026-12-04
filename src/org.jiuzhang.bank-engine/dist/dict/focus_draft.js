/**
 * 考点树的行内新增草稿：点＋后先摆一行空白节点（不落库），名称格就地编辑。
 * Enter / 失焦提交，Esc 或空名撤掉此行走；本模块只管草稿行的输入与生命周期，
 * 草稿行在表格里的位置由 focus_tree.js 渲染时按 current() 决定。
 */
(function () {
  "use strict";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function create(opts) {
    var draft = null;

    function begin(kind, node, index) {
      if (draft) commit();
      draft = {
        kind: kind,
        node: node,
        parentId: node.parent_id == null ? null : node.parent_id,
        index: index,
        value: ""
      };
      opts.paint();
    }

    function commit() {
      if (!draft) return;
      var current = draft;
      var name = String(current.value || "").trim();
      if (!name) {
        cancel();
        return;
      }
      draft = null;
      window.DcClient.writeJson(opts.api + "/nodes", {
        name: name, parent_id: current.parentId, position: current.index + 2
      }, "POST").then(function (created) {
        opts.paint();
        opts.afterWrite(created, current.kind);
      }).catch(function (error) {
        if (!draft) {
          draft = current;
          opts.paint();
        }
        opts.fail(error, "新增");
      });
    }

    function cancel() {
      if (!draft) return;
      draft = null;
      opts.paint();
    }

    function current() {
      return draft;
    }

    /** 草稿行的名称格：输入框自动聚焦，Enter 提交，Esc 撤销，失焦也算提交。 */
    function head(kindLabel) {
      var box = el("div", "dc-focus-cell-head");
      var active = draft;
      var input = document.createElement("input");
      input.type = "text";
      input.className = "dc-focus-inline-input dc-focus-draft-input";
      input.value = active.value || "";
      input.placeholder = "输入" + kindLabel + "名，Enter 保存，Esc 取消";
      input.setAttribute("aria-label", "新" + kindLabel + "名称");
      input.addEventListener("input", function () {
        if (draft === active) draft.value = input.value;
      });
      input.addEventListener("keydown", function (event) {
        if (event.isComposing || event.keyCode === 229) return;
        if (event.key === "Enter") {
          event.preventDefault();
          commit();
        } else if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          cancel();
        }
      });
      input.addEventListener("blur", function () {
        window.setTimeout(function () {
          if (draft === active) commit();
        }, 0);
      });
      box.appendChild(input);
      return box;
    }

    function focus(root) {
      if (!draft) return;
      var input = root.querySelector(".dc-focus-draft-input");
      if (input && document.activeElement !== input) input.focus();
    }

    /** 草稿行外形：章 / 讲整行（含 colspan），考点夹在讲块里只占末尾两格。 */
    function chapterRow(cell) {
      var tr = el("tr", "dc-focus-chapter-row dc-focus-draft-row");
      tr.appendChild(cell("dc-focus-chapter-order-cell"));
      var box = cell("dc-focus-chapter-cell", 5);
      box.appendChild(head("章"));
      tr.appendChild(box);
      return tr;
    }

    function talkRow(cell) {
      var tr = el("tr", "dc-focus-talk-row dc-focus-draft-row");
      tr.appendChild(cell("dc-focus-talk-order-cell"));
      var box = cell("dc-focus-talk-cell", 3);
      box.appendChild(head("讲"));
      tr.appendChild(box);
      return tr;
    }

    function pointRow(cell, depth) {
      var tr = el("tr", "dc-focus-point-row dc-focus-draft-row");
      tr.appendChild(cell("dc-focus-label-cell"));
      var box = cell("dc-focus-point-cell");
      box.style.paddingLeft = (10 + depth * 18) + "px";
      box.appendChild(head("考点"));
      tr.appendChild(box);
      return tr;
    }

    return { begin: begin, commit: commit, cancel: cancel, current: current,
             head: head, focus: focus, chapterRow: chapterRow,
             talkRow: talkRow, pointRow: pointRow };
  }

  window.DcFocusDraft = { create: create };
})();
