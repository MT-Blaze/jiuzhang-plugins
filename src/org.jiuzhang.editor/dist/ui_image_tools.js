/**
 * ui_image_tools.js —— 渲染栏配图的浮动工具条（2026-12-13）。
 *
 * 单击题干/选项/解析里的行内配图，在题块内浮出四颗按钮：上排「放大」「缩小」，
 * 下排「加入黑名单」「删除」。删除只把这张图从**当前位置**摘掉，加入黑名单先把
 * 图交给底座按 sha256 记账，成功后再删。顶部的整题裁图（figure.ed-q-image）不是
 * 正文配图：它不挂这条工具条，改由 ui_crop_trim.js 原地裁边重切。
 *
 * 约束：
 * - 缩放只改显示上限（行内图 150px），不动源文件；
 * - 所有动作都 stopPropagation，点图/点按钮不触发别处的编辑行为；
 * - AI 忙时整条工具条不出现，避免与识别回填抢同一份文档；
 * - 独立模块，可整块下架：index.html 去掉本文件 + ui_columns 里 decorate 一处即可。
 */
(function (global) {
  "use strict";

  var STEP = 1.25;
  var MIN_SCALE = 0.5;
  var MAX_SCALE = 3;
  var INLINE_BASE = 150;
  var FIGURE_BASE = 690;

  // 与 ui_batch_view 同一套 24 网格、1.8 描边；废纸篓直接借现成那枚。
  var PATHS = {
    "zoom-in": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4.2-4.2M8 11h6M11 8v6",
    "zoom-out": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4.2-4.2M8 11h6",
    // 圆圈 + 斜杠：一眼看出「这张图不要」。
    blacklist: "M12 4.5a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15zM7 17 17 7",
    trash: "M4 7h16M9.5 4.5h5V7h-5z"
      + "M6.5 7l.9 12.1A1.9 1.9 0 0 0 9.3 21h5.4a1.9 1.9 0 0 0 1.9-1.9L17.5 7M10 11v6M14 11v6",
    // 裁切框：两条直角边交叉，表示从原卷上重新框一块。
    recrop: "M6 2v14a2 2 0 0 0 2 2h14M2 6h14a2 2 0 0 1 2 2v14"
  };
  var GLYPHS = { "zoom-in": "＋", "zoom-out": "－", blacklist: "⊘", trash: "删", recrop: "切" };

  // 两颗红按钮都要二次确认：删除只摘本题，拉黑还要落库。文案分开写，
  // 老师一眼能看出自己点的是哪一件事，不会被「拉黑必删除」吓错。
  var CONFIRM_COPY = {
    blacklist: {
      title: "加入黑名单并删除这张图？",
      text: "加入黑名单会同时从本题删除这张图，并写入黑名单；"
        + "以后识别/入库会按内容指纹（sha256 + 感知哈希）自动拦截这张图及其相似变体。",
      ok: "确认拉黑"
    },
    delete: {
      title: "删除这张配图？",
      text: "仅从本题删除这张图片，不加入黑名单。",
      ok: "删除"
    }
  };

  var SVG_NS = "http://www.w3.org/2000/svg";

  function create(deps) {
    var el = deps.el;
    var state = deps.coreState && deps.coreState.state;
    var hostCall = deps.hostCall;
    var toast = deps.toast || function () {};
    var refreshRow = deps.refreshRow || function () {};
    var refreshSourceCell = deps.refreshSourceCell || function () {};
    var markDirty = deps.markDirty || function () {};
    var recropImage = deps.recropImage || null;
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var batchIcon = deps.icon || global.JzoEditorBatchView && global.JzoEditorBatchView.icon;
    var renderBodyEl = deps.renderBodyEl;
    var current = null;
    var activeConfirm = null;

    // ---------- 小工具 ----------
    function hasClass(node, name) {
      return Boolean(node && node.nodeType === 1 && node.classList
        && node.classList.contains(name));
    }

    function iconNode(kind) {
      if (kind === "trash" && typeof batchIcon === "function") {
        try { return batchIcon("trash"); } catch (error) { /* 测试替身没 SVG 时走下面的降级 */ }
      }
      if (doc.createElementNS) {
        var svg = doc.createElementNS(SVG_NS, "svg");
        svg.setAttribute("class", "ed-img-icon");
        svg.setAttribute("aria-hidden", "true");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("width", "18");
        svg.setAttribute("height", "18");
        svg.setAttribute("fill", "none");
        svg.setAttribute("stroke", "currentColor");
        svg.setAttribute("stroke-width", "1.8");
        svg.setAttribute("stroke-linecap", "round");
        svg.setAttribute("stroke-linejoin", "round");
        var path = doc.createElementNS(SVG_NS, "path");
        path.setAttribute("d", PATHS[kind] || "");
        svg.appendChild(path);
        return svg;
      }
      var glyph = el("span", "ed-img-glyph", GLYPHS[kind] || "");
      glyph.setAttribute("aria-hidden", "true");
      return glyph;
    }

    function button(action, label, kind) {
      var node = el("button", "ed-img-tool");
      node.setAttribute("type", "button");
      node.setAttribute("data-action", action);
      node.setAttribute("title", label);
      node.setAttribute("aria-label", label);
      node.appendChild(iconNode(kind || action));
      return node;
    }

    function setOff(node, off) {
      if (!node) return;
      if (off) {
        node.setAttribute("disabled", "disabled");
        if (node.classList) node.classList.add("is-off");
      } else {
        node.removeAttribute("disabled");
        if (node.classList) node.classList.remove("is-off");
      }
    }

    // ---------- 二次确认（复用 panel_dialog.css 的 ep-modal 样式） ----------
    function closeConfirm(confirmed) {
      var dialog = activeConfirm;
      if (!dialog) return;
      activeConfirm = null;
      if (dialog.node && dialog.node.parentNode) {
        dialog.node.parentNode.removeChild(dialog.node);
      }
      var back = dialog.previousFocus;
      if (back && typeof back.focus === "function") {
        try { back.focus(); } catch (error) { /* 触发按钮可能已随工具条收起 */ }
      }
      if (confirmed && typeof dialog.onConfirm === "function") dialog.onConfirm();
    }

    function openConfirm(kind, trigger, onConfirm) {
      var copy = CONFIRM_COPY[kind];
      var host = doc && doc.body;
      if (!copy || !host || !host.appendChild) return;
      if (activeConfirm) closeConfirm(false);

      var node = el("div", "ep-modal ed-q-img-confirm");
      node.setAttribute("role", "dialog");
      node.setAttribute("aria-modal", "true");
      node.setAttribute("aria-labelledby", "edQImgConfirmTitle");
      node.setAttribute("aria-describedby", "edQImgConfirmText");
      var card = el("div", "ep-modal-card");
      var title = el("h3", "ep-modal-title");
      title.id = "edQImgConfirmTitle";
      title.textContent = copy.title;
      var text = el("p", "ep-modal-text");
      text.id = "edQImgConfirmText";
      text.textContent = copy.text;
      var actions = el("div", "ep-actions");
      var cancel = el("button", "ep-btn");
      cancel.setAttribute("type", "button");
      cancel.setAttribute("data-action", "cancel");
      cancel.textContent = "取消";
      var ok = el("button", "ep-btn ep-btn-danger");
      ok.setAttribute("type", "button");
      ok.setAttribute("data-action", "confirm");
      ok.textContent = copy.ok;
      actions.appendChild(cancel);
      actions.appendChild(ok);
      card.appendChild(title);
      card.appendChild(text);
      card.appendChild(actions);
      node.appendChild(card);
      host.appendChild(node);

      activeConfirm = {
        kind: kind, node: node, cancel: cancel, ok: ok,
        previousFocus: (doc && doc.activeElement) || trigger || null,
        onConfirm: onConfirm, busy: false
      };
      // 默认焦点必须落在「取消」：老师回车/误触时不能直接执行危险动作。
      if (typeof cancel.focus === "function") cancel.focus();

      node.addEventListener("click", function (event) {
        if (event.target !== node) return;
        event.preventDefault();
        event.stopPropagation();
        closeConfirm(false);
      });
      cancel.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        closeConfirm(false);
      });
      ok.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        var dialog = activeConfirm;
        if (!dialog || dialog.busy) return;
        // 连点只认第一下：先封按钮，再摘弹窗执行。
        dialog.busy = true;
        setOff(cancel, true);
        setOff(ok, true);
        closeConfirm(true);
      });
    }

    function trapConfirmFocus(event) {
      var dialog = activeConfirm;
      if (!dialog) return;
      var first = dialog.cancel;
      var last = dialog.ok;
      var active = doc.activeElement;
      if (event.shiftKey && active === first) {
        event.preventDefault();
        if (typeof last.focus === "function") last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        if (typeof first.focus === "function") first.focus();
      }
    }

    function pos(node, key) {
      return node && node.getAttribute ? String(node.getAttribute(key) || "") : "";
    }

    function isBusy() {
      return Boolean(state && state.ai && state.ai.busy);
    }

    // ---------- 正文引用 ----------
    function escapeRe(text) {
      return String(text).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    /** 只删指向这张图的引用 token，正文其余字符一个不动。 */
    function stripRefs(text, targets) {
      var value = String(text == null ? "" : text);
      (targets || []).forEach(function (raw) {
        var target = String(raw || "").trim();
        if (!target) return;
        var escaped = escapeRe(target);
        value = value.replace(new RegExp("!\\[[^\\]]*\\]\\(\\s*" + escaped + "\\s*\\)", "g"), "");
        value = value.replace(new RegExp(escaped, "g"), "");
      });
      return value.replace(/[ \t]{2,}/g, " ").replace(/[ \t]+\n/g, "\n");
    }

    function matchEnv(text, name) {
      var begin = "\\begin{" + name + "}";
      var end = "\\end{" + name + "}";
      var start = text.indexOf(begin);
      if (start < 0) return null;
      var bodyAt = start + begin.length;
      var stop = text.indexOf(end, bodyAt);
      if (stop < 0) return null;
      return { start: start, end: stop + end.length, body: text.slice(bodyAt, stop) };
    }

    function replaceEnv(text, found, name, body) {
      return text.slice(0, found.start) + "\\begin{" + name + "}" + body
        + "\\end{" + name + "}" + text.slice(found.end);
    }

    /** 按字段改源码：题面只动 choices 之前，选项只动第 N 个 \item，解析只动 analysis/solution 环境。 */
    function editSource(source, field, targets, optionIndex) {
      var text = String(source == null ? "" : source);
      var question = matchEnv(text, "question");
      var name = "question";
      if (!question) { question = matchEnv(text, "problem"); name = "problem"; }
      if (field === "analysis") {
        // 新格式是 \begin{analysis}；旧格式 \begin{solution} 兼容，两个都要同步删引用。
        var analysis = matchEnv(text, "analysis");
        if (analysis) {
          text = replaceEnv(text, analysis, "analysis", stripRefs(analysis.body, targets));
        }
        var solution = matchEnv(text, "solution");
        return solution ? replaceEnv(text, solution, "solution", stripRefs(solution.body, targets)) : text;
      }
      if (!question) return text;
      var body = question.body;
      if (field === "option") {
        var choices = matchEnv(body, "choices");
        if (choices) {
          var parts = choices.body.split(/\\item\b/);
          var position = Number(optionIndex);
          if (position >= 0 && position + 1 < parts.length) {
            parts[position + 1] = stripRefs(parts[position + 1], targets);
            body = replaceEnv(body, choices, "choices", parts.join("\\item"));
          }
        }
      } else {
        var at = body.indexOf("\\begin{choices}");
        body = at >= 0
          ? stripRefs(body.slice(0, at), targets) + body.slice(at)
          : stripRefs(body, targets);
      }
      return replaceEnv(text, question, name, body);
    }

    function optionAt(question, key) {
      var list = (question && question.options) || [];
      for (var i = 0; i < list.length; i += 1) {
        if (list[i] && String(list[i].key || "") === String(key)) {
          return { option: list[i], index: i };
        }
      }
      return null;
    }

    function questionImageMatches(image, uri, imageId) {
      if (!image || typeof image !== "object") return false;
      if (imageId && String(image.id || "") === imageId) return true;
      return Boolean(uri) && String(image.uri || "") === uri;
    }

    /** 删除一张图：源码引用、文档字段、选项 image_ids / 整题 images 各归各改。 */
    function removeTarget(target, message) {
      var item = target.item;
      var question = (item && item.question) || {};
      var uri = target.uri;
      var imageId = target.imageId;
      var targets = [uri, imageId ? "asset://" + imageId : ""];
      var optionIndex = -1;
      if (target.field === "figure") {
        if (Array.isArray(question.images)) {
          question.images = question.images.filter(function (image) {
            return !questionImageMatches(image, uri, imageId);
          });
        }
      } else if (target.field === "option") {
        var hit = optionAt(question, target.optionKey);
        if (hit) {
          optionIndex = hit.index;
          if (typeof hit.option.content === "string") {
            hit.option.content = stripRefs(hit.option.content, targets);
          }
          if (Array.isArray(hit.option.image_ids) && imageId) {
            hit.option.image_ids = hit.option.image_ids.filter(function (value) {
              return String(value) !== imageId;
            });
          }
        }
      } else if (target.field === "analysis") {
        if (typeof question.solution === "string") question.solution = stripRefs(question.solution, targets);
      } else {
        if (typeof question.stem === "string") question.stem = stripRefs(question.stem, targets);
      }
      if (item) {
        item.source = editSource(item.source, target.field, targets, optionIndex);
        item.question = question;
        item.parsed = null;
        item.dirty = true;
      }
      hide();
      markDirty();
      refreshSourceCell(target.index);
      refreshRow(target.index);
      toast(message || "已从本题删除这张配图");
    }

    // ---------- 工具条 ----------
    function scaleOf(img) {
      var value = Number(pos(img, "data-img-scale"));
      return value >= MIN_SCALE && value <= MAX_SCALE ? value : 1;
    }

    function applyScale(img, scale) {
      var next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));
      img.setAttribute("data-img-scale", String(next));
      if (!img.style) return next;
      var parent = img.parentNode;
      if (parent && parent.tagName === "FIGURE" && hasClass(parent, "ed-q-image")) {
        // 整题图按宽度收，永远不超过栏宽；缩放只动上限。
        img.style.maxWidth = "min(100%, " + Math.round(FIGURE_BASE * next) + "px)";
      } else {
        img.style.maxHeight = Math.round(INLINE_BASE * next) + "px";
        img.style.width = "auto";
      }
      return next;
    }

    function fieldOf(img) {
      if (pos(img, "data-img-option")) {
        return { field: "option", optionKey: pos(img, "data-img-option") };
      }
      var node = img.parentNode;
      while (node && node.nodeType === 1) {
        // 整题裁图（figure.ed-q-image）不是正文配图：不挂配图工具条，走原地裁边。
        if (node.tagName === "FIGURE" && hasClass(node, "ed-q-image")) {
          return { field: "" };
        }
        if (hasClass(node, "ed-q-analysis")) return { field: "analysis" };
        if (hasClass(node, "ed-q-stem")) return { field: "stem" };
        node = node.parentNode;
      }
      // 认不出归属的图（例如答案行里混进来的图）不摆工具条，宁可不删也不乱删。
      return { field: "" };
    }

    function hide() {
      if (!current) return;
      if (current.toolbar.parentNode) current.toolbar.parentNode.removeChild(current.toolbar);
      if (current.img.classList) current.img.classList.remove("ed-img-pick");
      current = null;
    }

    function place(toolbar, img, block) {
      if (!toolbar.style || !img.getBoundingClientRect || !block.getBoundingClientRect) return;
      var imageBox = img.getBoundingClientRect();
      var blockBox = block.getBoundingClientRect();
      toolbar.style.left = Math.max(4, imageBox.right - blockBox.left + 8) + "px";
      toolbar.style.top = Math.max(4, imageBox.top - blockBox.top) + "px";
    }

    function show(block, img, item, index) {
      hide();
      var target = fieldOf(img);
      if (!target.field) return;
      var uri = pos(img, "data-img-uri");
      var imageId = pos(img, "data-img-id");
      var toolbar = el("div", "ed-q-img-tools");
      toolbar.setAttribute("role", "toolbar");
      toolbar.setAttribute("data-img-tools", uri);
      toolbar.setAttribute("aria-label", "配图工具");

      var zoomIn = button("zoom-in", "放大", "zoom-in");
      var zoomOut = button("zoom-out", "缩小", "zoom-out");
      var blacklist = button("blacklist", "加入黑名单", "blacklist");
      var remove = button("delete", "删除", "trash");
      var recrop = button("recrop", "重新切图", "recrop");
      recrop.className += " is-wide";
      var recropLabel = el("span", "ed-img-tool-label", "重新切图");
      recrop.appendChild(recropLabel);
      toolbar.appendChild(zoomIn);
      toolbar.appendChild(zoomOut);
      toolbar.appendChild(blacklist);
      toolbar.appendChild(remove);
      toolbar.appendChild(recrop);

      var info = {
        block: block, img: img, item: item, index: index,
        toolbar: toolbar, uri: uri, imageId: imageId,
        field: target.field, optionKey: target.optionKey || "", busy: false
      };

      function syncBounds() {
        var scale = scaleOf(img);
        setOff(zoomIn, scale >= MAX_SCALE);
        setOff(zoomOut, scale <= MIN_SCALE);
      }

      zoomIn.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy || scaleOf(img) >= MAX_SCALE) return;
        applyScale(img, scaleOf(img) * STEP);
        syncBounds();
      });
      zoomOut.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy || scaleOf(img) <= MIN_SCALE) return;
        applyScale(img, scaleOf(img) / STEP);
        syncBounds();
      });
      blacklist.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy) return;
        if (!uri) { toast("这张图没有托管地址，无法加入黑名单"); return; }
        openConfirm("blacklist", blacklist, function () {
          info.busy = true;
          [zoomIn, zoomOut, blacklist, remove, recrop].forEach(function (node) { setOff(node, true); });
          hostCall("asset.blacklist", { uri: uri }).then(function () {
            info.busy = false;
            removeTarget(info, "已加入黑名单，并从本题移除");
          }, function (error) {
            info.busy = false;
            syncBounds();
            setOff(blacklist, false);
            setOff(remove, false);
            setOff(recrop, false);
            toast("加入黑名单失败：" + ((error && error.message) || error));
          });
        });
      });
      remove.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy) return;
        openConfirm("delete", remove, function () {
          removeTarget(info, "已从本题删除这张配图");
        });
      });
      recrop.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (info.busy) return;
        if (typeof recropImage !== "function") {
          toast("重新切图通道没有接上");
          return;
        }
        var opened = recropImage(item, index, {
          field: info.field,
          optionKey: info.optionKey,
          uri: info.uri,
          imageId: info.imageId
        });
        if (opened === false) return;
        hide();
      });

      block.appendChild(toolbar);
      place(toolbar, img, block);
      if (img.classList) img.classList.add("ed-img-pick");
      syncBounds();
      current = info;
    }

    // ---------- 事件 ----------
    function onClick(block, item, index, event) {
      var target = event.target;
      if (!target || target.nodeType !== 1 || target.tagName !== "IMG") return;
      if (!pos(target, "data-img-uri")) return;
      if (target.closest && target.closest("figure.ed-q-image")) return;
      event.preventDefault();
      event.stopPropagation();
      if (isBusy()) { toast("AI 正在处理，稍后再操作配图"); return; }
      if (current && current.toolbar.parentNode === block
          && current.img === target) return;
      show(block, target, item, index);
    }

    var bound = false;
    function bindGlobal() {
      if (bound) return;
      bound = true;
      if (doc && doc.addEventListener) {
        doc.addEventListener("mousedown", function (event) {
          // 弹窗里的点击不许顺手收掉底下的工具条：确认失败还要原样留着。
          if (activeConfirm) return;
          if (!current) return;
          var target = event.target;
          var node = target;
          while (node && node.nodeType === 1) {
            if (node === current.toolbar) return;
            node = node.parentNode;
          }
          if (target !== current.img) hide();
        }, true);
        doc.addEventListener("keydown", function (event) {
          if (activeConfirm) {
            if (event.key === "Escape" || event.key === "Esc") {
              event.preventDefault();
              event.stopPropagation();
              closeConfirm(false);
              return;
            }
            if (event.key === "Tab") {
              trapConfirmFocus(event);
              return;
            }
          }
          if (current && (event.key === "Escape" || event.key === "Esc")) hide();
        }, true);
      }
      if (renderBodyEl && renderBodyEl.addEventListener) {
        renderBodyEl.addEventListener("scroll", hide, true);
      }
      if (win && win.addEventListener) win.addEventListener("resize", hide);
    }

    function decorate(block, item, index) {
      if (!block || !item) return block;
      bindGlobal();
      block.addEventListener("click", function (event) {
        onClick(block, item, index, event);
      });
      return block;
    }

    return {
      decorate: decorate,
      hide: hide,
      // 测试与后续排障用：当前选中态与缩放口径
      current: function () { return current; },
      applyScale: applyScale,
      stripRefs: stripRefs,
      scaleOf: scaleOf
    };
  }

  global.JzoEditorImageTools = { create: create };
})(window);
