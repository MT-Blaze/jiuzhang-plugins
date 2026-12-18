/**
 * ui_illustration.js —— 源码栏【添加配图】：原图变画板，框一块，双击确认
 * （终极军令 任务四；独立整块，连同 index.html 那颗按钮一起删即下架）。
 *
 * 与切图台（ui_crop.js）的分工：切图台管「这道题的图从哪来」，
 * 本模块管「题干/解析/选项里怎么长出一张配图」。画布、取图、裁像素复用
 * ui_crop 已经调好的底层（layoutCrop / cropPoint / cropRegionToDataUrl），
 * 不另造一套坐标换算。
 *
 * 插入规则（与识题/回填的配图同一套代码）：
 *   题干/解析/选项一律写 Markdown 图片引用 ![](uri)，独占一行；
 *   渲染、删除、组卷打印都走同一条 Markdown 配图链路，不再另造 LaTeX 排版壳。
 * 光标位置以老师在源码/卡片里最后一次落点为准，点按钮不会把它弄丢。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var clampValue = deps.clampValue;
    var coreState = deps.coreState;
    var cropApi = deps.cropApi;
    var dock = deps.dock;
    var dockWarn = deps.dockWarn;
    var el = deps.el;
    var errorDetail = deps.errorDetail;
    var fieldRanges = deps.fieldRanges;
    var growTextarea = deps.growTextarea;
    var hostCall = deps.hostCall;
    var itemImage = deps.itemImage;
    var onBoxInput = deps.onBoxInput;
    var onSourceInput = deps.onSourceInput;
    var safeAssetUri = deps.safeAssetUri || function (value) {
      return String(value == null ? "" : value);
    };
    var state = coreState.state;
    var sourceBodyEl = deps.dom.sourceBodyEl;
    var addButton = deps.dom.addIllustrationEl;
    var markDirty = deps.markDirty || function () {};
    var refreshRow = deps.refreshRow || function () {};
    var refreshSourceCell = deps.refreshSourceCell || function () {};

    var MIN_SIDE = 6;             // 最小选区边长（CSS 像素）
    var board = null;
    var caret = null;

    // ---------- 光标记忆：源码 textarea / 卡片输入框各自带 data-index、data-field ----------

    function nodeField(node) {
      if (!node || !node.getAttribute) return "";
      return node.getAttribute("data-field") == null ? "" : String(node.getAttribute("data-field"));
    }

    function nodeIndexOf(node) {
      if (!node || !node.getAttribute) return -1;
      var raw = node.getAttribute("data-index");
      if (raw == null) return -1;
      var index = Number(raw);
      return isNaN(index) || index < 0 ? -1 : index;
    }

    function rememberCaret(node) {
      var field = nodeField(node);
      var index = nodeIndexOf(node);
      if (!field || index < 0) return;
      if (node.tagName !== "TEXTAREA" && node.tagName !== "INPUT") return;
      var pos = node.getAttribute("data-pos");
      caret = {
        index: index,
        field: field,
        pos: pos == null ? null : Number(pos),
        start: Number(node.selectionStart) || 0,
        end: Number(node.selectionEnd) || 0
      };
    }

    function trackEvents() {
      ["focusin", "click", "keyup", "select", "input"].forEach(function (type) {
        sourceBodyEl.addEventListener(type, function (event) {
          rememberCaret(event.target);
        });
      });
    }

    /** 只认老师真的在某个可编辑字段里落过光标的位置；没点过不替老师默认插到题干末尾。 */
    function usableCaret() {
      var info = caret;
      if (!info || !state.items[info.index]) return null;
      var live = info.field === "source" ? sourceNode(info.index) : boxNode(info);
      return live ? info : null;
    }

    var TARGET_LABELS = { stem: "题干", choice: "选项", solution: "解析" };

    function targetLabel(kind) {
      return TARGET_LABELS[kind] || "题干";
    }

    function actionLabel(mode) {
      return mode === "replace" ? "重新切图" : "添加配图";
    }

    /** 光标落在哪一类位置：题干 / 选项 / 解析（源码与卡片两种格式口径一致）。 */
    function insertionTarget(info, item) {
      if (!info) return "stem";
      var field = String(info.field || "");
      if (field === "choice") return "choice";
      if (field === "stem") return "stem";
      if (field === "analysis" || field === "answer") return "solution";
      if (field === "source") {
        var node = sourceNode(info.index);
        var value = node ? node.value : String((item && item.source) || "");
        var position = Math.max(0, Number(info.start) || 0);
        var ranges = fieldRanges ? fieldRanges(value) : null;
        if (ranges && ((ranges.solution && position >= ranges.solution.start
              && position <= ranges.solution.end)
            || (ranges.answer && position >= ranges.answer.start
              && position <= ranges.answer.end))) {
          return "solution";
        }
        if (sourceContext(value, position) === "choice") return "choice";
        return "stem";
      }
      return "stem";
    }

    // ---------- 画板 ----------

    function sourceNode(index) {
      return sourceBodyEl.querySelector('.ed-src-area[data-index="' + index + '"]');
    }

    function boxNode(info) {
      var selector = '.ed-box-area[data-index="' + info.index + '"][data-field="' + info.field + '"]';
      if (info.pos != null) selector += '[data-pos="' + info.pos + '"]';
      return sourceBodyEl.querySelector(selector);
    }

    // ---------- 浮纸面板：白纸悬浮在遮罩上，可横向拖动 ----------

    function buildShell(index, targetKind, sources, defaultIndex, mode) {
      var replacing = mode === "replace";
      var mask = el("div", "ed-il-mask");
      var paper = el("section", "ed-il-paper");
      paper.setAttribute("role", "dialog");
      paper.setAttribute("aria-modal", "true");
      paper.setAttribute("aria-labelledby", "edIlTitle");
      paper.tabIndex = -1;

      var head = el("header", "ed-il-head");
      var title = el("h2", "ed-il-title",
        actionLabel(mode) + " · 第 " + (index + 1) + " 题 · " + targetLabel(targetKind));
      title.id = "edIlTitle";
      var dragNote = el("span", "ed-il-drag-note", "拖标题横向移动");
      var closeBtn = el("button", "ed-il-close", "×");
      closeBtn.type = "button";
      closeBtn.title = "取消" + actionLabel(mode) + "（Esc）";
      closeBtn.setAttribute("aria-label", "取消" + actionLabel(mode));
      head.appendChild(title);
      head.appendChild(dragNote);
      head.appendChild(closeBtn);

      var body = el("div", "ed-il-body");
      // 图源：解析配图默认取原卷答案页（解析可能不在本题裁图范围内）；多页时可在这里切换。
      var sourceBar = el("div", "ed-il-sources");
      var sourceLabel = el("span", "ed-il-source-note", "图源");
      var sourceSelect = document.createElement("select");
      sourceSelect.className = "ed-il-source-select";
      sourceSelect.setAttribute("aria-label", "配图图源");
      (sources || []).forEach(function (source, position) {
        var option = document.createElement("option");
        option.value = String(position);
        option.textContent = String((source && source.label) || ("图源 " + (position + 1)));
        sourceSelect.appendChild(option);
      });
      sourceSelect.value = String(defaultIndex || 0);
      sourceBar.appendChild(sourceLabel);
      sourceBar.appendChild(sourceSelect);
      sourceBar.hidden = !((sources || []).length > 1 || targetKind === "solution");
      body.appendChild(sourceBar);
      var frame = el("div", "ed-img-frame ed-il-frame");
      body.appendChild(frame);

      var foot = el("footer", "ed-il-foot");
      var hint = el("p", "ed-illustration-hint", "正在取图…");
      var cancel = el("button", "ed-il-cancel", "取消");
      cancel.type = "button";
      var ok = el("button", "ed-il-ok", replacing ? "替换这张图" : "插入选区");
      ok.type = "button";
      foot.appendChild(hint);
      foot.appendChild(cancel);
      foot.appendChild(ok);

      paper.appendChild(head);
      paper.appendChild(body);
      paper.appendChild(foot);
      mask.appendChild(paper);
      return {
        mask: mask, paper: paper, head: head, body: body, frame: frame,
        sourceBar: sourceBar, sourceSelect: sourceSelect,
        hint: hint, close: closeBtn, cancel: cancel, ok: ok
      };
    }

    function lockPage(session) {
      var htmlEl = document.documentElement, bodyEl = document.body;
      session.prevHtmlOverflow = htmlEl.style.overflow;
      session.prevBodyOverflow = bodyEl.style.overflow;
      session.prevBodyPadding = bodyEl.style.paddingRight;
      var gap = window.innerWidth - htmlEl.clientWidth;
      htmlEl.style.overflow = "hidden";
      bodyEl.style.overflow = "hidden";
      if (gap > 0) bodyEl.style.paddingRight = gap + "px";
      document.body.classList.add("ed-il-locked");
    }

    function unlockPage(session) {
      document.documentElement.style.overflow = session.prevHtmlOverflow || "";
      document.body.style.overflow = session.prevBodyOverflow || "";
      document.body.style.paddingRight = session.prevBodyPadding || "";
      document.body.classList.remove("ed-il-locked");
    }

    function clampOffset(session, value) {
      var paper = session.shell.paper;
      var room = Math.max(0, window.innerWidth - paper.offsetWidth);
      var limit = room / 2;
      return clampValue(Number(value) || 0, -limit, limit);
    }

    function applyOffset(session) {
      session.offset = clampOffset(session, session.offset);
      session.shell.paper.style.setProperty("--ed-il-dx", session.offset + "px");
    }

    function bindPaperDrag(session) {
      var shell = session.shell;
      var move = null;
      shell.head.addEventListener("pointerdown", function (event) {
        if (event.button !== 0 || session.busy) return;
        if (event.target && event.target.closest && event.target.closest("button")) return;
        move = { x: event.clientX, base: session.offset };
        shell.paper.classList.add("is-dragging");
        if (shell.head.setPointerCapture && event.pointerId != null) {
          try { shell.head.setPointerCapture(event.pointerId); } catch (error) { /* 捕获失败照常拖 */ }
        }
        event.preventDefault();
      });
      shell.head.addEventListener("pointermove", function (event) {
        if (!move) return;
        session.offset = clampOffset(session, move.base + event.clientX - move.x);
        applyOffset(session);
        event.preventDefault();
      });
      function stop(event) {
        if (!move) return;
        move = null;
        shell.paper.classList.remove("is-dragging");
        if (shell.head.releasePointerCapture && event && event.pointerId != null) {
          try { shell.head.releasePointerCapture(event.pointerId); } catch (error) { /* 已经松开了 */ }
        }
      }
      shell.head.addEventListener("pointerup", stop);
      shell.head.addEventListener("pointercancel", stop);
    }

    /**
     * 滚轮只滚面板自己的内容：遮罩上兜底 preventDefault 挡住底层页面，
     * 落在纸面里则手工把位移交给 .ed-il-body。滚轮永远不改源码 / 渲染两栏。
     */
    function bindWheel(session) {
      var shell = session.shell;
      shell.mask.addEventListener("wheel", function (event) {
        event.preventDefault();
        var body = shell.body;
        var delta = event.deltaY;
        if (event.deltaMode === 1) delta *= 16;
        else if (event.deltaMode === 2) delta *= body.clientHeight;
        body.scrollTop += delta;
      }, { passive: false });
    }

    function pointInRect(rect, point) {
      return Boolean(rect && point
        && point.x >= rect.x && point.x <= rect.x + rect.w
        && point.y >= rect.y && point.y <= rect.y + rect.h);
    }

    function draw(session) {
      cropApi.drawCropCanvas(session);
    }

    function unbind(session) {
      window.removeEventListener("pointermove", session.onMove, true);
      window.removeEventListener("mousemove", session.onMove, true);
      window.removeEventListener("pointerup", session.onUp, true);
      window.removeEventListener("mouseup", session.onUp, true);
      window.removeEventListener("pointercancel", session.onCancel, true);
      window.removeEventListener("keydown", session.onKey, true);
      window.removeEventListener("resize", session.onResize);
      if (session.onPendingKey) {
        document.removeEventListener("keydown", session.onPendingKey, true);
      }
    }

    function closeBoard() {
      var session = board;
      if (!session) return;
      board = null;
      unbind(session);
      if (session.shell && session.shell.mask && session.shell.mask.parentNode) {
        session.shell.mask.parentNode.removeChild(session.shell.mask);
      }
      unlockPage(session);
      if (session.prevFocus && session.prevFocus.focus
          && document.contains(session.prevFocus)) {
        try { session.prevFocus.focus(); } catch (error) { /* 焦点回不去不影响收摊 */ }
      }
      // 位图来自 ui_crop 的整页缓存，收摊时不关——关了下一题就解不开同一页。
    }

    function isBoard(session) {
      return Boolean(session) && board === session;
    }

    function boardHint(session) {
      var label = targetLabel(session.target);
      var verb = session.mode === "replace" ? "替换" : "插入";
      return "从图上拖出要" + verb + label + "的一块，双击确认；Esc 取消。";
    }

    function mount(session, bitmap) {
      session.bitmap = bitmap;
      session.width = bitmap.width;
      session.height = bitmap.height;
      var canvas = document.createElement("canvas");
      canvas.className = "ed-illustration-canvas";
      canvas.setAttribute("aria-label", "配图画板：拖拽框选，双击确认，Esc 取消");
      session.canvas = canvas;
      session.ctx = canvas.getContext("2d");
      session.shell.frame.appendChild(canvas);
      bindCanvas(session);
      cropApi.layoutCrop(session);
      session.hint.textContent = boardHint(session);
    }

    function showBitmap(session, bitmap) {
      if (!session.canvas) {
        mount(session, bitmap);
        return;
      }
      session.bitmap = bitmap;
      session.width = bitmap.width;
      session.height = bitmap.height;
      session.rect = null;
      session.dragging = false;
      cropApi.layoutCrop(session);
      session.hint.textContent = boardHint(session);
    }

    function loadSource(session, index) {
      var source = session.sourceList[index];
      if (!source) return;
      session.sourceIndex = index;
      session.source = source;
      session.rect = null;
      session.dragging = false;
      if (session.shell && session.shell.sourceSelect) {
        session.shell.sourceSelect.value = String(index);
      }
      session.hint.textContent = "正在取图…";
      var token = (session.sourceToken || 0) + 1;
      session.sourceToken = token;
      cropApi.loadPageBitmap(source.uri).then(function (bitmap) {
        if (!isBoard(session) || session.sourceToken !== token) return;
        showBitmap(session, bitmap);
      }, function (error) {
        if (!isBoard(session) || session.sourceToken !== token) return;
        session.hint.textContent = "这张图取不出来（" + ((error && error.message) || "未知原因") + "）。";
      });
    }

    function switchSource(session, index) {
      if (!isBoard(session) || session.busy) {
        if (session.shell && session.shell.sourceSelect) {
          session.shell.sourceSelect.value = String(session.sourceIndex);
        }
        return;
      }
      loadSource(session, index);
    }

    function bindCanvas(session) {
      var canvas = session.canvas;
      var startDrag = function (event) {
        if (event.button !== 0 || session.busy) return;
        var point = cropApi.cropPoint(session, event.clientX, event.clientY);
        // 双击确认的前两下会落在框内：这里绝不能再清框，否则框刚画好就没了。
        if (pointInRect(session.rect, point)) return;
        if (event.detail > 1) return;
        event.preventDefault();
        session.dragging = true;
        session.start = point;
        session.rect = null;
        draw(session);
        if (canvas.setPointerCapture && event.pointerId != null) {
          try { canvas.setPointerCapture(event.pointerId); } catch (error) { /* 捕获失败照常拖 */ }
        }
      };
      canvas.addEventListener("pointerdown", startDrag);
      canvas.addEventListener("mousedown", startDrag);
      // 点击不许冒泡：纯图片卷的页格把单击当成「重新开切图台」。
      canvas.addEventListener("click", function (event) {
        event.stopPropagation();
      });
      canvas.addEventListener("dblclick", function (event) {
        event.preventDefault();
        event.stopPropagation();
        confirmSelection(session);
      });

      session.onMove = function (event) {
        if (!isBoard(session) || !session.dragging || !session.bitmap) return;
        var point = cropApi.cropPoint(session, event.clientX, event.clientY);
        session.rect = {
          x: Math.min(session.start.x, point.x),
          y: Math.min(session.start.y, point.y),
          w: Math.abs(point.x - session.start.x),
          h: Math.abs(point.y - session.start.y)
        };
        draw(session);
      };
      session.onUp = function (event) {
        if (!isBoard(session) || !session.dragging) return;
        if (event.button !== 0) return;
        session.dragging = false;
        var rect = session.rect;
        if (!rect || rect.w < MIN_SIDE || rect.h < MIN_SIDE) {
          session.rect = null;
          draw(session);
          session.hint.textContent = "框太小了，再拖一次。";
          return;
        }
        session.hint.textContent = "选中了 " + Math.round(rect.w) + "×" + Math.round(rect.h)
          + " 像素，双击确认；Esc 取消。";
      };
      session.onCancel = function () {
        if (!isBoard(session) || !session.dragging) return;
        session.dragging = false;
        session.rect = null;
        session.hint.textContent = "这次拖拽被打断了，再拖一次。";
        draw(session);
      };
      session.onKey = function (event) {
        if (!isBoard(session) || event.key !== "Escape") return;
        event.preventDefault();
        var cancelText = "已取消" + actionLabel(session.mode) + "。";
        closeBoard();
        dock(cancelText);
      };
      session.onResize = function () {
        if (!isBoard(session) || !session.canvas || !session.canvas.parentNode) return;
        applyOffset(session);
        cropApi.layoutCrop(session);
      };

      window.addEventListener("pointermove", session.onMove, true);
      window.addEventListener("mousemove", session.onMove, true);
      window.addEventListener("pointerup", session.onUp, true);
      window.addEventListener("mouseup", session.onUp, true);
      window.addEventListener("pointercancel", session.onCancel, true);
      window.addEventListener("keydown", session.onKey, true);
      window.addEventListener("resize", session.onResize);
    }

    function confirmSelection(session) {
      if (!isBoard(session) || session.busy) return;
      var rect = session.rect;
      var scale = Number(session.scale);
      if (!rect || !(scale > 0) || rect.w < MIN_SIDE || rect.h < MIN_SIDE) {
        session.hint.textContent = "先拖出一个框，再双击确认。";
        return;
      }
      var cropped = cropApi.cropRegionToDataUrl(session.bitmap, {
        x: rect.x / scale,
        y: rect.y / scale,
        w: rect.w / scale,
        h: rect.h / scale
      });
      if (!cropped) {
        session.hint.textContent = "这次框选的坐标没算出来，请再拖一次。";
        return;
      }
      session.busy = true;
      session.hint.textContent = "正在保存配图…";
      hostCall("asset.upload", { data_url: cropped.dataUrl }).then(function (result) {
        if (!isBoard(session)) return;
        var uri = String((result && result.uri) || "");
        if (!uri) {
          session.busy = false;
          session.hint.textContent = "底座没有返回配图地址，再双击试一次。";
          return;
        }
        var target = {
          index: session.index,
          field: session.field,
          pos: session.pos,
          start: session.startOffset,
          end: session.endOffset,
          target: session.target
        };
        var mode = session.mode || "insert";
        var replaceInfo = session.replace || null;
        closeBoard();
        if (mode === "replace" && replaceInfo) replaceAsset(replaceInfo, uri);
        else insertAsset(target, uri);
      }, function (error) {
        if (!isBoard(session)) return;
        session.busy = false;
        session.hint.textContent = "没存住：" + ((error && error.message) || "未知原因") + "，再双击试一次。";
        dockWarn("配图没存住：" + ((error && error.message) || "未知原因"), errorDetail(error));
      });
    }

    function sourceContext(text, offset) {
      var before = String(text || "").slice(0, Math.max(0, Number(offset) || 0));
      var begin = before.lastIndexOf("\\begin{choices}");
      var end = before.lastIndexOf("\\end{choices}");
      return begin >= 0 && begin > end ? "choice" : "body";
    }

    /** 与识题/回填同一套：Markdown 图片引用，独占一行；题干/解析/选项共用这一个写法。 */
    function imageSnippet(uri) {
      return "\n![](" + uri + ")\n";
    }

    function spliceValue(value, start, end, snippet) {
      var text = String(value == null ? "" : value);
      var from = clampValue(Number(start) || 0, 0, text.length);
      var to = clampValue(Number(end) || from, from, text.length);
      return {
        text: text.slice(0, from) + snippet + text.slice(to),
        at: from + snippet.length
      };
    }

    function insertAsset(info, uri) {
      var item = state.items[info.index];
      if (!item) {
        dockWarn("配图已存好，但第 " + (info.index + 1) + " 题已经不在画布上，没法插入。");
        return;
      }
      var node;
      var value;
      var targetKind = String(info.target || "");
      if (info.field === "source") {
        node = sourceNode(info.index);
        value = node ? node.value : item.source;
        if (!targetKind) {
          targetKind = insertionTarget({
            index: info.index, field: info.field, start: info.start
          }, item);
        }
      } else {
        node = boxNode(info);
        if (!node) {
          dockWarn("光标所在的输入框已经重建，请把光标重新放好再试一次。");
          return;
        }
        value = node.value;
        if (!targetKind) {
          targetKind = info.field === "choice" ? "choice"
            : ((info.field === "analysis" || info.field === "answer") ? "solution" : "stem");
        }
      }
      var snippet = imageSnippet(uri);
      var next = spliceValue(value, info.start, info.end, snippet);
      if (info.field === "source") {
        if (node) {
          node.value = next.text;
          growTextarea(node);
          node.focus();
          try { node.setSelectionRange(next.at, next.at); } catch (error) { /* 光标尽力而为 */ }
        }
        onSourceInput(info.index, next.text);
      } else {
        node.value = next.text;
        node.focus();
        try { node.setSelectionRange(next.at, next.at); } catch (error) { /* input 不一定支持 */ }
        onBoxInput(info.index, info.field, info.pos, next.text);
      }
      dock("配图已插入第 " + (info.index + 1) + " 题的"
        + targetLabel(targetKind) + "，还没保存。");
    }

    function escapeRe(text) {
      return String(text).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    /** 把正文/源码里指向旧图的引用换成新图：Markdown 保留 alt，裸地址也一并换。 */
    function replaceRefText(text, oldUri, newUri) {
      var value = String(text == null ? "" : text);
      var oldTarget = String(oldUri || "").trim();
      if (!oldTarget || oldTarget === newUri) return value;
      var escaped = escapeRe(oldTarget);
      value = value.replace(new RegExp("!\\[([^\\]]*)\\]\\(\\s*" + escaped + "\\s*\\)", "g"),
        function (whole, alt) { return "![" + alt + "](" + newUri + ")"; });
      return value.replace(new RegExp(escaped, "g"), newUri);
    }

    /**
     * 行内配图「重新切图」：新图已上传，把本题里这张旧图的引用原地换掉——
     * 源码、题干/选项/解析字段、images 清单里的同一张图一起改，id 保持不变，
     * 不改变它在题干/解析/选项里的渲染身份。
     */
    function replaceAsset(info, newUri) {
      var item = state.items[info.index];
      if (!item) {
        dockWarn("新图已存好，但第 " + (info.index + 1) + " 题已经不在画布上，没法替换。");
        return;
      }
      var oldUri = String(info.uri || "").trim();
      var oldId = String(info.imageId || "").trim();
      var question = item.question || (item.question = {});
      var images = Array.isArray(question.images) ? question.images : [];
      var matched = false;
      images.forEach(function (image) {
        if (!image || typeof image !== "object") return;
        var sameId = oldId && String(image.id || "") === oldId;
        var sameUri = oldUri && String(image.uri || "") === oldUri;
        if (!sameId && !sameUri) return;
        image.uri = newUri;
        matched = true;
      });
      if (typeof question.stem === "string") {
        question.stem = replaceRefText(question.stem, oldUri, newUri);
      }
      if (typeof question.solution === "string") {
        question.solution = replaceRefText(question.solution, oldUri, newUri);
      }
      (Array.isArray(question.options) ? question.options : []).forEach(function (option) {
        if (option && typeof option.content === "string") {
          option.content = replaceRefText(option.content, oldUri, newUri);
        }
      });
      var nextSource = replaceRefText(item.source, oldUri, newUri);
      if (nextSource !== item.source) item.source = nextSource;
      item.parsed = null;
      item.dirty = true;
      markDirty();
      refreshSourceCell(info.index);
      refreshRow(info.index);
      dock("第 " + (info.index + 1) + " 题配图已重新切图并替换"
        + (matched ? "" : "（源码引用已更新）") + "。");
    }

    function openBoard() {
      var info = usableCaret();
      if (!info) {
        dockWarn("先在要插入配图的位置（题干、选项或解析）点一下鼠标，再点【添加配图】。");
        return;
      }
      openWith(info, null);
    }

    /** 每题卡片右端的【添加配图】：只认本题已落下的光标，没点过先请老师选位置。 */
    function openBoardFor(index, anchor) {
      var at = Number(index);
      if (isNaN(at) || at < 0 || !state.items[at]) return;
      var info = usableCaret();
      if (!info || Number(info.index) !== at) {
        dockWarn("第 " + (at + 1) + " 题还没选插入位置：先在题干、选项或解析里点一下鼠标，再点【添加配图】。");
        return;
      }
      openWith(info, anchor);
    }

    /** 浮纸左缘贴到被点的卡片左缘；越出画布可见区就压回 8px 边距内。 */
    function alignToAnchor(session, anchor) {
      if (!anchor || !anchor.getBoundingClientRect) return;
      var paper = session.shell.paper;
      var width = paper ? paper.offsetWidth : 0;
      if (!width) return;
      var rect = anchor.getBoundingClientRect();
      var vw = window.innerWidth;
      var margin = 8;
      var maxLeft = Math.max(margin, vw - width - margin);
      var left = clampValue(rect.left, margin, maxLeft);
      session.offset = left - (vw - width) / 2;
      applyOffset(session);
    }

    /** 解析配图图源：批次识别出的答案页里、原卷页图可用的那些页。 */
    function solutionPageSources() {
      var route = (state && state.route) || {};
      var info = route.answer_pages || {};
      var rawPages = Array.isArray(info.pages) ? info.pages : [];
      var roles = info.roles && typeof info.roles === "object" ? info.roles : {};
      var pages = Array.isArray(state.pageImages) ? state.pageImages : [];
      var list = [];
      rawPages.forEach(function (rawNo) {
        var pageNo = Number(rawNo);
        if (!(pageNo > 0)) return;
        var entry = null;
        for (var index = 0; index < pages.length; index += 1) {
          if (Number(pages[index] && pages[index].page) === pageNo) {
            entry = pages[index];
            break;
          }
        }
        var uri = safeAssetUri(entry && entry.uri);
        if (!uri || /\.svg(?:$|\?)/i.test(uri)) return;
        var role = String(roles[String(pageNo)] || roles[pageNo] || "");
        var tag = role === "solution" ? " · 解析" : (role === "table" ? " · 答案表" : "");
        list.push({
          uri: uri,
          page: pageNo,
          role: role,
          label: "原卷第 " + pageNo + " 页" + tag
        });
      });
      return list;
    }

    /** 按插入位置选图源：题干/选项从本题裁图切；解析优先原卷解析页，没有再退回本题裁图。 */
    function illustrationSources(item, targetKind) {
      if (targetKind === "solution") {
        var answerPages = solutionPageSources();
        if (answerPages.length) return answerPages;
      }
      var picture = itemImage(item);
      if (!picture || !picture.uri) return [];
      if (/\.svg(?:$|\?)/i.test(String(picture.uri))) return [];
      return [{
        uri: picture.uri,
        page: Number(picture.page) || 0,
        role: targetKind === "choice" ? "option" : (targetKind === "solution" ? "solution" : "stem"),
        label: picture.page ? "原卷第 " + Number(picture.page) + " 页" : "本题裁图"
      }];
    }

    /** 重新切图可用的整页图源：本题所在原卷页（与本题裁图互为补充）。 */
    function pageImageSources(item, targetKind) {
      var pages = Array.isArray(state.pageImages) ? state.pageImages : [];
      var pageNo = Number(item && item.pageImage && item.pageImage.page) || 0;
      var list = [];
      function push(uri, page) {
        var safe = safeAssetUri(uri);
        if (!safe || /\.svg(?:$|\?)/i.test(String(safe))) return;
        list.push({
          uri: safe, page: page,
          role: targetKind === "choice" ? "option" : (targetKind === "solution" ? "solution" : "stem"),
          label: page ? "原卷第 " + page + " 页（整页）" : "原卷页"
        });
      }
      pages.forEach(function (entry) {
        var no = Number(entry && entry.page) || 0;
        if (pageNo && no && no !== pageNo) return;
        push(entry && entry.uri, no || pageNo);
      });
      if (!list.length && item && item.pageImage) push(item.pageImage.uri, pageNo);
      return list;
    }

    /** 重新切图图源顺序：解析优先答案页；其余优先本题裁图，再给整页原卷。 */
    function replaceSources(item, targetKind) {
      var list = [];
      var seen = {};
      function push(source) {
        if (!source || !source.uri || seen[source.uri]) return;
        seen[source.uri] = true;
        list.push(source);
      }
      if (targetKind === "solution") solutionPageSources().forEach(push);
      var picture = itemImage(item);
      if (picture && picture.uri && !/\.svg(?:$|\?)/i.test(String(picture.uri))) {
        push({
          uri: picture.uri, page: Number(picture.page) || 0,
          role: targetKind === "choice" ? "option" : (targetKind === "solution" ? "solution" : "stem"),
          label: picture.page ? "原卷第 " + Number(picture.page) + " 页" : "本题裁图"
        });
      }
      pageImageSources(item, targetKind).forEach(push);
      return list;
    }

    function openWith(info, anchor, options) {
      var item = state.items[info.index];
      if (!item) return false;
      var opts = options || {};
      var mode = opts.mode === "replace" ? "replace" : "insert";
      closeBoard();
      var targetKind = opts.targetKind || insertionTarget(info, item);
      var sources = Array.isArray(opts.sources) ? opts.sources : illustrationSources(item, targetKind);
      if (!sources.length) {
        if (mode === "replace") {
          dockWarn("第 " + (info.index + 1) + " 题没有可用于重新切图的原图。");
        } else if (targetKind === "solution") {
          dockWarn("第 " + (info.index + 1) + " 题没有可用的解析页图，也没有本题裁图。");
        } else if (/\.svg(?:$|\?)/i.test(String((itemImage(item) || {}).uri || ""))) {
          dockWarn("文本还原页是矢量图，框不出像素配图。");
        } else {
          dockWarn("第 " + (info.index + 1) + " 题还没有原图：先用【重新切题】框出这道题，或在题图里贴一张。");
        }
        return false;
      }
      var defaultIndex = 0;
      if (targetKind === "solution") {
        for (var index = 0; index < sources.length; index += 1) {
          if (sources[index].role === "solution") { defaultIndex = index; break; }
        }
      }
      var shell = buildShell(info.index, targetKind, sources, defaultIndex, mode);
      var session = {
        index: info.index,
        field: info.field,
        pos: info.pos == null ? null : Number(info.pos),
        startOffset: Number(info.start) || 0,
        endOffset: Number(info.end) || 0,
        target: targetKind,
        mode: mode,
        replace: opts.replace || null,
        sourceList: sources,
        sourceIndex: defaultIndex,
        source: null,
        sourceToken: 0,
        shell: shell,
        hint: shell.hint,
        bitmap: null,
        width: 0,
        height: 0,
        scale: 1,
        dpr: 1,
        rect: null,
        start: null,
        dragging: false,
        busy: false,
        canvas: null,
        ctx: null,
        offset: 0,
        prevFocus: document.activeElement
      };
      board = session;
      document.body.appendChild(shell.mask);
      lockPage(session);
      // 与切题画板同一口径：只在本插件画布舞台里浮起，不请宿主钉全屏。
      bindWheel(session);
      bindPaperDrag(session);
      applyOffset(session);
      if (anchor) alignToAnchor(session, anchor);
      var cancelText = "已取消" + actionLabel(mode) + "。";
      // 取图完成前也要能 Esc 取消：画布还没挂上，bindCanvas 的键盘通道尚未接好。
      session.onPendingKey = function (event) {
        if (!isBoard(session) || session.canvas || event.key !== "Escape") return;
        event.preventDefault();
        cancelBoard(cancelText);
      };
      document.addEventListener("keydown", session.onPendingKey, true);
      shell.close.addEventListener("click", function () { cancelBoard(cancelText); });
      shell.cancel.addEventListener("click", function () { cancelBoard(cancelText); });
      shell.ok.addEventListener("click", function () { confirmSelection(session); });
      if (shell.sourceSelect) {
        shell.sourceSelect.addEventListener("change", function () {
          var next = Number(shell.sourceSelect.value);
          if (isNaN(next) || !session.sourceList[next] || next === session.sourceIndex) return;
          switchSource(session, next);
        });
      }
      shell.paper.focus();
      loadSource(session, defaultIndex);
      return true;
    }

    /** 行内配图工具条的【重新切图】：开同一块画板，选图后原地替换这张配图。 */
    function openReplaceBoard(item, index, target, anchor) {
      var at = Number(index);
      if (isNaN(at) || at < 0 || !state.items[at]) return false;
      if (state.ai && state.ai.busy) {
        dockWarn("AI 正在处理，稍后再重新切图。");
        return false;
      }
      var field = String((target && target.field) || "stem");
      var targetKind = field === "option" ? "choice" : (field === "analysis" ? "solution" : "stem");
      var sources = replaceSources(item || state.items[at], targetKind);
      var replace = {
        index: at,
        field: field,
        optionKey: String((target && target.optionKey) || ""),
        uri: String((target && target.uri) || ""),
        imageId: String((target && target.imageId) || "")
      };
      return openWith({
        index: at, field: "image", pos: null, start: 0, end: 0
      }, anchor || null, {
        mode: "replace", targetKind: targetKind, sources: sources, replace: replace
      });
    }

    function cancelBoard(message) {
      var session = board;
      if (!session || session.busy) return;
      closeBoard();
      dock(message || "已取消添加配图。");
    }

    if (addButton) {
      addButton.addEventListener("click", openBoard);
    }
    if (sourceBodyEl) {
      trackEvents();
      // 每题卡片上的【添加配图】：事件委托在源码栏，点哪题只开哪题的配图画板。
      sourceBodyEl.addEventListener("click", function (event) {
        var button = event.target && event.target.closest
          ? event.target.closest('[data-card-action="illustration"]') : null;
        if (!button || !sourceBodyEl.contains(button)) return;
        event.preventDefault();
        // 按钮自己也带 data-index，锚点必须回到卡片本身，不能拿按钮当卡片。
        var card = button.closest(".ed-src-cell, .ed-boxed");
        var index = card ? Number(card.getAttribute("data-index"))
          : Number(button.getAttribute("data-index"));
        openBoardFor(index, card || button);
      });
    }

    return {
      openBoard: openBoard,
      openBoardFor: openBoardFor,
      openReplaceBoard: openReplaceBoard,
      closeBoard: closeBoard,
      isOpen: function () { return Boolean(board); },
      sourceContext: sourceContext,
      insertionTarget: insertionTarget,
      illustrationSources: illustrationSources,
      imageSnippet: imageSnippet
    };
  }

  global.JzoEditorIllustration = { create: create };
})(window);
