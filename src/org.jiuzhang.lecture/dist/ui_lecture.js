/**
 * 讲题台 · 逐题讲解界面（org.jiuzhang.lecture / ui_lecture.js）。
 *
 * 左侧进度 + 当前项、题头、题干与选项、答案解析折叠、知识点与关联例题；
 * 中间是题干区 + 透明 SVG 批注层；下方批注工具条（笔/橡皮/颜色/粗细/撤销重做/清空）。
 * 所有题目/加载状态由 plugin.js 放进 viewModel，本模块只管画与把事件交给回调。
 */
(function (global) {
  "use strict";

  var COLORS = ["#a63b2b", "#1f6feb", "#2f7d5b", "#1f1c18"];

  function create(ctx) {
    var container = ctx.container;
    var core = global.JzoLectureCore;
    var rich = global.JzoLectureRich;
    var refs = {};
    var shellBuilt = false;
    var draw = null;
    var revealed = {};
    var lastSessionKey = "";
    var currentMetaKey = "";
    var view = null;

    function el(tag, className, text) {
      return rich.el(tag, className, text);
    }

    function button(className, text) {
      var node = el("button", className, text);
      node.type = "button";
      return node;
    }

    function buildShell() {
      container.textContent = "";
      var wrap = el("div", "lc-lecture-wrap");

      var top = el("header", "lc-top");
      var mark = el("div", "lc-brand-mark", "讲");
      mark.setAttribute("aria-hidden", "true");
      top.appendChild(mark);
      var heading = el("div", "lc-top-title");
      refs.title = el("h1", "lc-session-title", "讲题台");
      refs.meta = el("p", "lc-session-meta", "");
      heading.appendChild(refs.title);
      heading.appendChild(refs.meta);
      top.appendChild(heading);
      var actions = el("div", "lc-top-actions");
      refs.homeBtn = button("lc-btn", "返回首页");
      refs.homeBtn.addEventListener("click", function () {
        if (ctx.onHome) ctx.onHome();
      });
      refs.prevBtn = button("lc-btn", "上一题");
      refs.prevBtn.addEventListener("click", function () {
        if (ctx.onPrev) ctx.onPrev();
      });
      refs.nextBtn = button("lc-btn lc-btn-primary", "下一题");
      refs.nextBtn.addEventListener("click", function () {
        if (ctx.onNext) ctx.onNext();
      });
      actions.appendChild(refs.homeBtn);
      actions.appendChild(refs.prevBtn);
      actions.appendChild(refs.nextBtn);
      top.appendChild(actions);
      wrap.appendChild(top);

      var body = el("div", "lc-body");
      var nav = el("aside", "lc-nav");
      nav.setAttribute("aria-label", "讲题进度");
      refs.progressText = el("span", "lc-progress-text", "");
      refs.progressMeta = el("span", "lc-progress-meta", "");
      var progressHead = el("div", "lc-progress-head");
      progressHead.appendChild(refs.progressText);
      progressHead.appendChild(refs.progressMeta);
      nav.appendChild(progressHead);
      var track = el("div", "lc-progress-track");
      refs.progressBar = el("div", "lc-progress-bar");
      track.appendChild(refs.progressBar);
      nav.appendChild(track);
      refs.navList = el("ol", "lc-nav-list");
      nav.appendChild(refs.navList);
      body.appendChild(nav);

      var stage = el("section", "lc-stage");
      refs.stageHead = el("header", "lc-stage-head");
      stage.appendChild(refs.stageHead);
      var board = el("div", "lc-board");
      refs.board = el("div", "lc-board-inner");
      refs.board.id = "lcBoard";
      refs.content = el("div", "lc-content");
      refs.board.appendChild(refs.content);
      refs.svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      refs.svg.id = "lcSvg";
      refs.svg.setAttribute("class", "lc-annotate");
      refs.svg.setAttribute("viewBox", "0 0 1000 1000");
      refs.svg.setAttribute("preserveAspectRatio", "none");
      refs.svg.setAttribute("aria-label", "手写批注层");
      refs.board.appendChild(refs.svg);
      board.appendChild(refs.board);
      refs.answerWrap = el("div", "lc-answer-wrap");
      refs.answerWrap.hidden = true;
      refs.answer = el("div", "lc-answer");
      refs.answerWrap.appendChild(refs.answer);
      board.appendChild(refs.answerWrap);
      stage.appendChild(board);
      refs.stage = stage;

      var bar = el("div", "lc-annotate-bar");
      bar.setAttribute("role", "toolbar");
      bar.setAttribute("aria-label", "批注工具");
      refs.penBtn = button("lc-tool", "笔");
      refs.penBtn.id = "lcToolPen";
      refs.penBtn.setAttribute("aria-pressed", "true");
      refs.penBtn.addEventListener("click", function () { if (draw) draw.setTool("pen"); });
      refs.eraserBtn = button("lc-tool", "橡皮");
      refs.eraserBtn.id = "lcToolEraser";
      refs.eraserBtn.setAttribute("aria-pressed", "false");
      refs.eraserBtn.addEventListener("click", function () { if (draw) draw.setTool("eraser"); });
      bar.appendChild(refs.penBtn);
      bar.appendChild(refs.eraserBtn);
      var colorGroup = el("span", "lc-color-group");
      colorGroup.setAttribute("role", "group");
      colorGroup.setAttribute("aria-label", "批注颜色");
      refs.colorBtns = COLORS.map(function (value) {
        var swatch = button("lc-color", "");
        swatch.setAttribute("data-color", value);
        swatch.setAttribute("aria-label", "颜色 " + value);
        swatch.style.backgroundColor = value;
        swatch.addEventListener("click", function () { if (draw) draw.setColor(value); });
        colorGroup.appendChild(swatch);
        return swatch;
      });
      bar.appendChild(colorGroup);
      var widthLabel = el("label", "lc-width-pick");
      widthLabel.appendChild(el("span", "lc-width-text", "粗细"));
      refs.widthSelect = document.createElement("select");
      refs.widthSelect.className = "lc-select";
      refs.widthSelect.setAttribute("aria-label", "批注粗细");
      [2, 4, 7].forEach(function (value) {
        var option = document.createElement("option");
        option.value = String(value);
        option.textContent = value + " px";
        refs.widthSelect.appendChild(option);
      });
      refs.widthSelect.value = "4";
      refs.widthSelect.addEventListener("change", function () {
        if (draw) draw.setWidth(refs.widthSelect.value);
      });
      widthLabel.appendChild(refs.widthSelect);
      bar.appendChild(widthLabel);
      refs.undoBtn = button("lc-tool", "撤销");
      refs.undoBtn.id = "lcUndo";
      refs.undoBtn.addEventListener("click", function () { if (draw) draw.undo(); });
      refs.redoBtn = button("lc-tool", "重做");
      refs.redoBtn.id = "lcRedo";
      refs.redoBtn.addEventListener("click", function () { if (draw) draw.redo(); });
      refs.clearBtn = button("lc-tool lc-tool-danger", "清空");
      refs.clearBtn.id = "lcClear";
      refs.clearBtn.addEventListener("click", function () { if (draw) draw.clear(); });
      bar.appendChild(refs.undoBtn);
      bar.appendChild(refs.redoBtn);
      bar.appendChild(refs.clearBtn);
      stage.appendChild(bar);
      refs.bar = bar;
      body.appendChild(stage);
      wrap.appendChild(body);
      container.appendChild(wrap);
      shellBuilt = true;

      draw = global.JzoLectureDraw.create({
        svg: refs.svg,
        board: refs.board,
        store: ctx.annotateStore,
        onChange: function () {
          if (ctx.onAnnotationChange) ctx.onAnnotationChange();
        },
        onState: applyToolbarState
      });
      draw.setTool("pen");
      draw.setColor(COLORS[0]);
      draw.setWidth(4);
    }

    function applyToolbarState(state) {
      if (!refs.penBtn) return;
      refs.penBtn.setAttribute("aria-pressed", state.tool === "pen" ? "true" : "false");
      refs.eraserBtn.setAttribute("aria-pressed", state.tool === "eraser" ? "true" : "false");
      refs.penBtn.classList.toggle("is-active", state.tool === "pen");
      refs.eraserBtn.classList.toggle("is-active", state.tool === "eraser");
      refs.colorBtns.forEach(function (swatch) {
        swatch.classList.toggle("is-active", swatch.getAttribute("data-color") === state.color);
      });
      if (String(refs.widthSelect.value) !== String(state.width)) {
        refs.widthSelect.value = String(state.width);
      }
      refs.undoBtn.disabled = !state.canUndo;
      refs.redoBtn.disabled = !state.canRedo;
      refs.clearBtn.disabled = !state.strokeCount;
    }

    function metaFor(vm) {
      if (!vm.session || !vm.session.items || !vm.session.items.length) return null;
      var source = vm.session.source;
      var sourceId = vm.session.source_id || "";
      var itemKey = vm.example
        ? ("q:" + vm.example.questionId)
        : core.itemKeyFor(vm.session.items[vm.activeIndex]);
      return {
        key: core.annotationKey(source, sourceId, itemKey),
        source: source,
        source_id: sourceId,
        item_key: itemKey
      };
    }

    function renderNav(vm) {
      var items = vm.session.items || [];
      refs.navList.textContent = "";
      refs.progressText.textContent = "第 " + (vm.activeIndex + 1) + " / " + items.length + " 项";
      var questionCount = 0;
      var knowledgeCount = 0;
      items.forEach(function (item) {
        if (item.kind === "knowledge") knowledgeCount += 1;
        else questionCount += 1;
      });
      refs.progressMeta.textContent = "题目 " + questionCount + " · 知识点 " + knowledgeCount;
      refs.progressBar.style.width = (items.length
        ? Math.round((vm.activeIndex + 1) / items.length * 100) : 0) + "%";
      items.forEach(function (item, index) {
        var row = document.createElement("li");
        var btn = button("lc-nav-item" + (index === vm.activeIndex ? " is-active" : ""));
        if (index === vm.activeIndex) btn.setAttribute("aria-current", "true");
        var badge = el("span", "lc-nav-no", item.kind === "knowledge" ? "知" : String(item.number));
        var label = el("span", "lc-nav-label", core.itemSummary(item));
        btn.appendChild(badge);
        btn.appendChild(label);
        btn.addEventListener("click", function () {
          if (ctx.onSelectIndex) ctx.onSelectIndex(index);
        });
        row.appendChild(btn);
        refs.navList.appendChild(row);
      });
    }

    function formatScore(score) {
      var numeric = Number(score);
      if (!isFinite(numeric) || numeric <= 0) return "";
      return "（" + numeric + " 分）";
    }

    function renderKnowledge(vm, item) {
      var wrap = el("article", "lc-knowledge");
      wrap.appendChild(el("p", "lc-kicker", "知识点"));
      wrap.appendChild(el("h2", "lc-knowledge-title", item.title || "未命名知识点"));
      if (item.point_id) {
        wrap.appendChild(el("p", "lc-knowledge-id", "知识点 id：" + item.point_id));
      }
      if (vm.itemNote || item.note) {
        var note = el("div", "lc-item-note");
        rich.appendBody(note, vm.itemNote || item.note);
        wrap.appendChild(note);
      }
      var examples = Array.isArray(item.example_ids) ? item.example_ids : [];
      var head = el("div", "lc-example-head");
      head.appendChild(el("h3", "lc-example-title", "关联例题"));
      head.appendChild(el("span", "lc-example-count", examples.length + " 题"));
      wrap.appendChild(head);
      if (!examples.length) {
        wrap.appendChild(el("p", "lc-placeholder", "此知识点暂未关联例题，仅展示标题与说明。"));
        return wrap;
      }
      var list = el("div", "lc-example-list");
      examples.forEach(function (id, index) {
        var btn = button("lc-example-btn");
        btn.appendChild(el("span", "lc-example-index", "例 " + (index + 1)));
        btn.appendChild(el("span", "lc-example-id", id));
        btn.appendChild(el("span", "lc-example-go", "讲这题 →"));
        btn.addEventListener("click", function () {
          if (ctx.onOpenExample) ctx.onOpenExample(id);
        });
        list.appendChild(btn);
      });
      wrap.appendChild(list);
      return wrap;
    }

    function renderQuestionState(state) {
      if (state && state.status === "error") {
        var box = el("div", "lc-error-box");
        box.setAttribute("role", "alert");
        box.appendChild(el("p", "lc-error", state.message || "题目加载失败"));
        var retry = button("lc-btn", "重试");
        retry.addEventListener("click", function () {
          if (ctx.onRetryQuestion && typeof state.questionId === "string") {
            ctx.onRetryQuestion(state.questionId);
          }
        });
        box.appendChild(retry);
        return box;
      }
      if (!state || state.status === "loading" || !state.doc) {
        var loading = el("div", "lc-loading", "正在加载题目…");
        loading.setAttribute("role", "status");
        return loading;
      }
      return rich.buildStemOptionsView(state.doc);
    }

    function renderStage(vm) {
      refs.stageHead.textContent = "";
      refs.content.textContent = "";
      refs.answer.textContent = "";
      refs.answerWrap.hidden = true;
      var session = vm.session;
      var item = session.items[vm.activeIndex];
      var meta = metaFor(vm);
      currentMetaKey = vm.example ? (session.key + "|example:" + vm.example.questionId)
        : (session.key + "|item:" + vm.activeIndex);
      var state = vm.example ? vm.example.question : vm.question;
      var doc = state && state.status === "ok" ? state.doc : null;
      var isQuestionView = item.kind === "question" || Boolean(vm.example);
      if (refs.board) refs.board.classList.toggle("annotate-off", !isQuestionView);
      if (refs.bar) refs.bar.hidden = !isQuestionView;

      if (vm.example) {
        var back = button("lc-mini", "← 返回知识点");
        back.addEventListener("click", function () {
          if (ctx.onBackToExample) ctx.onBackToExample();
        });
        refs.stageHead.appendChild(back);
        refs.stageHead.appendChild(el("span", "lc-kicker", "例题讲解"));
        refs.stageHead.appendChild(el("code", "lc-qid", vm.example.questionId));
      } else if (item.kind === "knowledge") {
        refs.stageHead.appendChild(el("span", "lc-kicker", "知识点"));
      } else {
        var title = el("h2", "lc-stage-title",
          "第 " + item.number + " 题" + formatScore(item.score));
        refs.stageHead.appendChild(title);
        if (item.section) refs.stageHead.appendChild(el("span", "lc-section-tag", item.section));
        if (item.question_id) refs.stageHead.appendChild(el("code", "lc-qid", item.question_id));
      }

      if (!isQuestionView) {
        refs.content.appendChild(renderKnowledge(vm, item));
        refs.answerWrap.hidden = true;
      } else {
        if (item.note && !vm.example) {
          var qNote = el("div", "lc-item-note");
          rich.appendBody(qNote, item.note);
          refs.content.appendChild(qNote);
        }
        refs.content.appendChild(renderQuestionState(state));
        if (doc) {
          refs.answer.appendChild(rich.buildAnswerView(doc));
          var show = revealed[currentMetaKey] === true;
          refs.answerWrap.hidden = !show;
          var toggle = button("lc-toggle", show ? "收起答案与解析" : "显示答案与解析");
          toggle.setAttribute("aria-expanded", show ? "true" : "false");
          toggle.addEventListener("click", function () {
            var next = revealed[currentMetaKey] !== true;
            revealed[currentMetaKey] = next;
            refs.answerWrap.hidden = !next;
            toggle.textContent = next ? "收起答案与解析" : "显示答案与解析";
            toggle.setAttribute("aria-expanded", next ? "true" : "false");
          });
          refs.stageHead.appendChild(toggle);
        }
      }

      if (isQuestionView && meta) draw.setItem(meta);
      else draw.setItem(null);
    }

    function render(vm) {
      if (!shellBuilt) buildShell();
      view = vm || {};
      if (!view.session) {
        container.hidden = true;
        return;
      }
      container.hidden = false;
      if (view.session.key !== lastSessionKey) {
        lastSessionKey = view.session.key;
        revealed = {};
      }
      refs.title.textContent = view.session.title || "讲题";
      refs.meta.textContent = [
        core.sourceLabel(view.session.source),
        (view.session.source_id ? "来源 " + view.session.source_id : ""),
        (view.session.items || []).length + " 项"
      ].filter(Boolean).join(" · ");
      var total = (view.session.items || []).length;
      refs.prevBtn.disabled = view.activeIndex <= 0;
      refs.nextBtn.disabled = view.activeIndex >= total - 1;
      refs.prevBtn.textContent = view.activeIndex <= 0 ? "已是第一题" : "上一题";
      refs.nextBtn.textContent = view.activeIndex >= total - 1 ? "已是最后一题" : "下一题";
      renderNav(view);
      renderStage(view);
    }

    function refreshDraw() {
      if (draw) draw.refresh();
    }

    return {
      refreshAnnotation: refreshDraw,
      render: render,
      reset: function () {
        revealed = {};
        lastSessionKey = "";
        if (draw) draw.setItem(null);
      }
    };
  }

  global.JzoLectureLecture = { create: create };
})(window);
