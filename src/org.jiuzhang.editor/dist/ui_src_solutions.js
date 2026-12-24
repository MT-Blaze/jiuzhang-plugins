/**
 * ui_src_solutions.js —— 源码栏「解析」区的多解法管理（主解 + 附加解法）。
 *
 * 单条解析时只在解析块下方放一颗【添加解法】按钮，原有单个 textarea 行为不变；
 * 有两条及以上解析时，主解标题输入框与附加解法行（标题、正文、设为主解、上移、
 * 下移、删除）才出现。所有改动只改 item.source 里的 exam-zh analysis 环境，
 * 由 core_exam_source 的 analysisSpans 单源解析/重建。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var document = deps.document || global.document;
    var examSource = deps.examSource || null;
    var el = deps.el;

    function make(tag, className, text) {
      var node = el ? el(tag, className) : document.createElement(tag);
      if (!el && className) node.className = className;
      if (text != null) node.textContent = String(text);
      return node;
    }

    function attr(node, name, value) {
      if (!node) return;
      if (node.setAttribute) node.setAttribute(name, String(value));
      else node[name] = value;
    }

    function toast(message) {
      if (typeof deps.toast === "function") deps.toast(message, "error");
    }

    function entriesOf(blocks) {
      var solutions = blocks && Array.isArray(blocks.solutions) ? blocks.solutions : [];
      if (solutions.length) return solutions;
      if (blocks && blocks.analysis) {
        return [{ title: blocks.analysisTitle || "", content: blocks.analysis, is_primary: true }];
      }
      return [{ title: "", content: "", is_primary: true }];
    }

    function mark(node) {
      attr(node, "data-solution-ui", "1");
      return node;
    }

    function commit(hooks, item, index, nextSource) {
      if (!nextSource || nextSource === item.source) return;
      if (hooks && typeof hooks.commit === "function") {
        hooks.commit(item, index, nextSource);
        return;
      }
      item.source = nextSource;
      item.parsed = null;
      item.dirty = true;
    }

    function clearUi(content) {
      if (!content || !content.querySelectorAll) return;
      var nodes = content.querySelectorAll('[data-solution-ui="1"]');
      Array.prototype.forEach.call(nodes, function (node) {
        if (node.parentNode) node.parentNode.removeChild(node);
      });
    }

    function addButton(hooks, item, index) {
      var button = mark(make("button", "ed-src-solution-btn ed-src-solution-add", "添加解法"));
      button.type = "button";
      attr(button, "aria-label", "为第 " + (index + 1) + " 题添加一条解析");
      button.addEventListener("click", function () {
        if (!examSource || typeof examSource.addSolution !== "function") return;
        commit(hooks, item, index, examSource.addSolution(item.source));
      });
      return button;
    }

    function titleInput(hooks, item, index, pos, value, placeholder, aria) {
      var input = make("input", "ed-src-solution-title");
      input.type = "text";
      input.value = String(value == null ? "" : value);
      attr(input, "data-field", "solution_title");
      attr(input, "data-pos", pos);
      attr(input, "maxlength", "80");
      attr(input, "placeholder", placeholder || "标题（可选，如 解法一）");
      attr(input, "aria-label", aria || ("第 " + (index + 1) + " 题解析标题"));
      attr(input, "spellcheck", "false");
      attr(input, "autocomplete", "off");
      if (hooks && typeof hooks.bind === "function") {
        hooks.bind(input, item, index, "solution_title", pos);
      }
      return input;
    }

    function actionButton(label, aria, onClick, disabled) {
      var button = make("button", "ed-src-solution-btn", label);
      button.type = "button";
      attr(button, "aria-label", aria || label);
      if (disabled) {
        attr(button, "disabled", "disabled");
        attr(button, "aria-disabled", "true");
      } else if (typeof onClick === "function") {
        button.addEventListener("click", onClick);
      }
      return button;
    }

    function solutionRow(hooks, item, index, pos, entry, total) {
      var row = mark(make("div", "ed-src-solution"));
      attr(row, "data-pos", pos);
      var head = make("div", "ed-src-solution-head");
      var tag = make("span", "ed-src-solution-tag", "附加解析 " + pos);
      head.appendChild(tag);
      head.appendChild(titleInput(hooks, item, index, pos, entry.title,
        "标题（可选，如 解法" + (pos + 1) + "）",
        "第 " + (index + 1) + " 题第 " + (pos + 1) + " 条解析标题"));
      var tools = make("span", "ed-src-solution-tools");
      tools.appendChild(actionButton("设为主解", "把第 " + (pos + 1) + " 条解析设为主解", function () {
        commit(hooks, item, index, examSource.promoteSolution(item.source, pos));
      }));
      tools.appendChild(actionButton("上移", "上移第 " + (pos + 1) + " 条解析",
        pos > 1 ? function () {
          commit(hooks, item, index, examSource.moveSolution(item.source, pos, -1));
        } : null, pos <= 1));
      tools.appendChild(actionButton("下移", "下移第 " + (pos + 1) + " 条解析",
        pos < total - 1 ? function () {
          commit(hooks, item, index, examSource.moveSolution(item.source, pos, 1));
        } : null, pos >= total - 1));
      tools.appendChild(actionButton("删除", "删除第 " + (pos + 1) + " 条解析", function () {
        commit(hooks, item, index, examSource.removeSolution(item.source, pos));
      }));
      head.appendChild(tools);
      row.appendChild(head);

      var area = hooks && typeof hooks.makeArea === "function"
        ? hooks.makeArea(index, "analysis", entry.content, pos, item)
        : make("textarea", "ed-src-area ed-src-field-text", entry.content);
      attr(area, "data-min-h", "24");
      attr(area, "placeholder", "解析内容");
      attr(area, "aria-label", "第 " + (index + 1) + " 题第 " + (pos + 1) + " 条解析");
      mark(area);
      if (hooks && typeof hooks.bind === "function") {
        hooks.bind(area, item, index, "analysis", pos);
      }
      row.appendChild(area);
      return row;
    }

    function attach(content, item, index, blocks, hooks) {
      if (!content || !examSource) return;
      clearUi(content);
      var entries = entriesOf(blocks);
      if (entries.length <= 1) {
        if (entries[0] && entries[0].title) {
          var soloHead = mark(make("div", "ed-src-solution-head ed-src-solution-primary-head"));
          soloHead.appendChild(make("span", "ed-src-solution-tag", "主解"));
          soloHead.appendChild(titleInput(hooks, item, index, 0, entries[0].title,
            "主解标题（可选，如 解法一）", "第 " + (index + 1) + " 题主解标题"));
          if (content.insertBefore) content.insertBefore(soloHead, content.firstChild || null);
          else content.appendChild(soloHead);
        }
        var only = addButton(hooks, item, index);
        if (content.appendChild) content.appendChild(only);
        return;
      }
      var primaryHead = mark(make("div", "ed-src-solution-head ed-src-solution-primary-head"));
      primaryHead.appendChild(make("span", "ed-src-solution-tag", "主解"));
      primaryHead.appendChild(titleInput(hooks, item, index, 0, entries[0].title,
        "主解标题（可选，如 解法一）", "第 " + (index + 1) + " 题主解标题"));
      if (content.insertBefore) content.insertBefore(primaryHead, content.firstChild || null);
      else content.appendChild(primaryHead);

      entries.slice(1).forEach(function (entry, offset) {
        var pos = offset + 1;
        content.appendChild(solutionRow(hooks, item, index, pos, entry, entries.length));
      });
      content.appendChild(addButton(hooks, item, index));
      if (hooks && typeof hooks.growAll === "function") hooks.growAll(content);
    }

    function sync(content, item, index, blocks, hooks) {
      attach(content, item, index, blocks, hooks);
    }

    return {
      attach: attach,
      sync: sync,
      entriesOf: entriesOf
    };
  }

  global.JzoEditorSrcSolutions = { create: create };
})(window);
