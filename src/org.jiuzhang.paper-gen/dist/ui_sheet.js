/**
 * ui_sheet.js —— 右栏「卷面工作区」：视图切换、操作/导出栏、A4 编辑卷面与 XeLaTeX 成品预览。
 */
(function (global) {
  "use strict";

  var PAGE_W = 794;
  var PAGE_H = 1123;
  var FOOTER_RESERVE = 30;
  var HEADER_RESERVE = 26;
  var CM_PX = 96 / 2.54;

  function create(ctx) {
    var store = ctx.store;
    var state = store.state;
    var R = global.JzoPaperRender;
    var D = global.JzoPaperDefaults;
    var doc = global.document;
    var wrap = doc.getElementById("pgRight");
    var esc = R.escapeHtml;
    var dragState = null;
    var mathHooked = false;

    function sectionLabels() {
      return {
        exam_19: "高考试卷（19题）", exam: "常规试卷", quiz: "小测", practice: "练习题"
      };
    }

    function exportButtons() {
      var busy = state.ui.exporting;
      var items = [
        ["student_pdf", "学生版 PDF"], ["explain_pdf", "解析版 PDF"],
        ["inplace_pdf", "答案原位 PDF"], ["answers_pdf", "集中答案 PDF"],
        ["sheet_pdf", "答题卡 PDF"], ["tex", "TeX 源码包"],
        ["word", "Word 学生版"], ["word_answers", "Word 解析版"], ["bundle", "一键打包"]
      ];
      return items.map(function (entry) {
        var label = busy === entry[0] ? entry[1] + "…" : entry[1];
        return '<button type="button" class="pg-btn pg-btn-mini" data-export="' + entry[0] + '"'
          + (busy ? " disabled" : "") + ">" + label + "</button>";
      }).join("");
    }

    function renderHeader() {
      var c = state.config;
      var output = state.ui.outputMode;
      var modeOptions = [
        ["student", "学生版（空白）"], ["explain", "解析版（题目+答案+解析）"],
        ["inplace", "答案原位版"], ["answers", "集中答案版"], ["sheet", "答题卡（A3）"]
      ].map(function (pair) {
        return '<option value="' + pair[0] + '"' + (output === pair[0] ? " selected" : "") + ">" + pair[1] + "</option>";
      }).join("");
      return `
        <div class="pg-right-top">
          <div class="pg-view-switch" role="group" aria-label="卷面视图">
            <button type="button" class="pg-seg-btn${state.ui.view === "edit" ? " is-active" : ""}" data-view="edit" aria-pressed="${state.ui.view === "edit"}">编辑卷面</button>
            <button type="button" class="pg-seg-btn${state.ui.view === "pdf" ? " is-active" : ""}" data-view="pdf" aria-pressed="${state.ui.view === "pdf"}">成品预览</button>
          </div>
          <div class="pg-right-tools">
            <label class="pg-inline-field"><span>输出看式</span>
              <select class="pg-select" id="pgOutputMode" aria-label="输出看式">${modeOptions}</select></label>
            <div class="pg-zoom" role="group" aria-label="缩放">
              <button type="button" class="pg-icon-btn" data-zoom="out" aria-label="缩小">－</button>
              <span class="pg-zoom-value">${Math.round(state.ui.zoom * 100)}%</span>
              <button type="button" class="pg-icon-btn" data-zoom="in" aria-label="放大">＋</button>
              <button type="button" class="pg-link-btn" data-zoom="reset">100%</button>
            </div>
            <button type="button" class="pg-btn pg-btn-mini" data-action="refresh">刷新</button>
          </div>
        </div>
        <div class="pg-right-actions">
          <button type="button" class="pg-btn pg-btn-primary" data-action="save" ${state.cart.length ? "" : "disabled"}>保存试卷</button>
          <button type="button" class="pg-btn" data-action="preview" ${state.cart.length ? "" : "disabled"}>${state.preview.loading ? "编译中…" : "编译成品预览"}</button>
          <button type="button" class="pg-btn" data-action="lecture" ${state.cart.length ? "" : "disabled"}>整卷讲题</button>
          <button type="button" class="pg-btn" data-action="records">试卷记录</button>
          <span class="pg-score-summary">共 ${state.cart.length} 题 · 满分 ${store.totalScore()} 分</span>
        </div>
        <div class="pg-export-bar"><span class="pg-export-label">导出</span>${exportButtons()}</div>`;
    }

    function footerText(page, pages) {
      var footer = state.config.components.page_footer;
      if (!footer.enabled || !footer.text) return "";
      return String(footer.text).replace(/\{page\}/g, String(page)).replace(/\{pages\}/g, String(pages));
    }

    function coverHtml() {
      var c = state.config;
      var cover = c.components.cover;
      if (!cover.enabled) return "";
      var html = '<div class="pg-cover">';
      if (cover.show_secret && (c.paper_type === "exam" || c.paper_type === "exam_19")) {
        html += '<div class="pg-secret">绝密★启用前</div>';
      }
      html += '<h2 class="pg-paper-title">' + esc(c.title || "九章算子 · 数学试题") + "</h2>";
      html += '<div class="pg-paper-subject">' + esc(cover.subject || "数学") + "</div>";
      if (c.subtitle) html += '<div class="pg-paper-subtitle">' + esc(c.subtitle) + "</div>";
      if (cover.show_exam_info && (c.paper_type === "exam" || c.paper_type === "exam_19")) {
        html += '<div class="pg-exam-info">本试卷共 @@PAGES@@ 页，' + state.cart.length
          + " 题。全卷满分 " + store.totalScore() + " 分。考试用时 " + cover.minutes + " 分钟。</div>";
      }
      html += "</div>";
      return html;
    }

    function noticeHtml() {
      var notice = state.config.components.notice;
      if (!notice.enabled || !notice.items.length) return "";
      return '<section class="pg-notice"><strong>' + esc(notice.title || "注意事项：") + "</strong><ol>"
        + notice.items.map(function (item) { return "<li>" + esc(item) + "</li>"; }).join("") + "</ol></section>";
    }

    function candidateHtml() {
      var candidate = state.config.components.candidate;
      if (!candidate.enabled) return "";
      return '<div class="pg-candidate">' + candidate.fields.map(function (name) {
        return '<span class="pg-candidate-field">' + esc(name) + "：<span class=\"pg-underline\"></span></span>";
      }).join("") + "</div>";
    }

    function answerToggleHtml(questionId) {
      var showAnswers = state.ui.outputMode === "explain" || state.ui.outputMode === "inplace"
        || Boolean(state.expandedAnswers["sheet:" + questionId]);
      return showAnswers ? '<div class="pg-sheet-answer">' + R.answerHtml(state.cart[store.cartIndex(questionId)].question, {
        inplace: state.ui.outputMode === "inplace"
      }) + "</div>" : "";
    }

    function toolbarHtml(entry) {
      var q = entry.question;
      var written = q.type === "solution" || q.type === "proof";
      var showAnswers = state.ui.outputMode === "explain" || state.ui.outputMode === "inplace"
        || Boolean(state.expandedAnswers["sheet:" + q.id]);
      var spaceVal = D.solutionSpaceFor(state.config, entry.item).toFixed(1);
      var html = '<div class="pg-sheet-toolbar" role="toolbar" aria-label="第 ' + entry.number + ' 题操作">';
      html += '<span class="pg-tool-drag" title="按住拖拽排序" aria-hidden="true">⋮⋮</span>';
      html += '<button type="button" class="pg-tool-btn" data-sheet-action="answer" aria-pressed="' + showAnswers + '">' + (showAnswers ? "收起答案" : "答案/解析") + "</button>";
      html += '<button type="button" class="pg-tool-btn" data-sheet-action="override">改题文</button>';
      if (written) {
        html += '<span class="pg-tool-space"><span>留白</span>'
          + '<button type="button" class="pg-tool-btn" data-sheet-space="-1">-1</button>'
          + '<button type="button" class="pg-tool-btn" data-sheet-space="-0.5">-0.5</button>'
          + '<input type="number" class="pg-input pg-input-xs" min="0" max="30" step="0.5" data-sheet-space-input value="' + esc(spaceVal) + '" aria-label="本题留白厘米">'
          + '<button type="button" class="pg-tool-btn" data-sheet-space="0.5">+0.5</button>'
          + '<button type="button" class="pg-tool-btn" data-sheet-space="1">+1</button><span>cm</span></span>';
      }
      html += '<button type="button" class="pg-tool-btn" data-sheet-action="up" title="上移">↑</button>';
      html += '<button type="button" class="pg-tool-btn" data-sheet-action="down" title="下移">↓</button>';
      html += '<button type="button" class="pg-tool-btn pg-tool-danger" data-sheet-action="remove" title="移出试卷">×</button>';
      html += "</div>";
      return html;
    }

    function questionBlockHtml(entry, section) {
      var q = entry.question;
      var item = entry.item;
      var written = q.type === "solution" || q.type === "proof";
      var inplace = state.ui.outputMode === "inplace";
      var choice = q.type === "single_choice" || q.type === "multiple_choice";
      var answer = R.answerText(q);
      var blankText = inplace && choice && answer ? "（ " + answer + " ）" : "（　　）";
      var stem = R.stemHtml(q, {
        override: item.content_override,
        appendChoiceBlank: choice,
        blankText: blankText
      });
      var options = choice ? R.optionsHtml(q) : "";
      var spaceHtml = "";
      if (written && (state.ui.outputMode === "student" || state.ui.outputMode === "answers")) {
        var cm = D.solutionSpaceFor(state.config, item);
        var heightPx = item.solution_space_lines != null
          ? item.solution_space_lines * D.SOLUTION_LINE_PX
          : Math.round(cm * CM_PX);
        spaceHtml = '<div class="pg-sheet-space' + (heightPx <= 0 ? " is-zero" : "") + '" style="height:'
          + Math.max(20, heightPx) + 'px"><span>解答题留白 ' + cm.toFixed(1) + " cm"
          + (item.solution_space_lines != null ? "（" + item.solution_space_lines + " 行）" : "") + "</span></div>";
      }
      var heading = written
        ? '<div class="pg-sheet-qhead"><span class="pg-sheet-num">' + entry.number + ".</span>"
          + (state.config.components.sections.show_scores ? '<span class="pg-sheet-points">（' + esc(item.score) + " 分）</span>" : "") + "</div>"
        : '<span class="pg-sheet-num">' + entry.number + ".</span>";
      return `<div class="pg-sheet-q ${written ? "is-written" : "is-objective"}" draggable="true" data-sheet-qid="${esc(q.id)}" data-sheet-qtype="${esc(q.type === "proof" ? "solution" : q.type)}">
        ${toolbarHtml(entry)}
        <div class="pg-sheet-qbody">${heading}<div class="pg-sheet-stem">${stem}${options}${spaceHtml}${answerToggleHtml(q.id)}</div></div>
      </div>`;
    }

    function blocksForMeasure() {
      var blocks = [];
      var firstExtras = [];
      if (coverHtml()) firstExtras.push({ type: "cover", html: coverHtml() });
      if (noticeHtml()) firstExtras.push({ type: "notice", html: noticeHtml() });
      if (candidateHtml()) firstExtras.push({ type: "candidate", html: candidateHtml() });
      var sections = store.buildSections();
      var sectionEnabled = state.config.components.sections.enabled;
      sections.forEach(function (section, sectionIndex) {
        if (sectionEnabled) {
          blocks.push({
            type: "section",
            qType: section.type,
            html: '<div class="pg-sheet-section" data-sheet-section="' + esc(section.type) + '">'
              + '<div class="pg-sheet-section-head"><span>' + esc(section.header).replace(/\n/g, "<br>") + "</span>"
              + '<span class="pg-section-order">'
              + '<button type="button" class="pg-tool-btn" data-section-move="up" data-section-type="' + esc(section.type) + '"' + (sectionIndex === 0 ? " disabled" : "") + ' title="上移整个大题">↑</button>'
              + '<button type="button" class="pg-tool-btn" data-section-move="down" data-section-type="' + esc(section.type) + '"' + (sectionIndex === sections.length - 1 ? " disabled" : "") + ' title="下移整个大题">↓</button>'
              + "</span></div></div>"
          });
        }
        section.items.forEach(function (entry) {
          blocks.push({ type: "question", qType: section.type, html: questionBlockHtml(entry, section) });
        });
      });
      if (!state.cart.length) {
        blocks.push({ type: "empty", html: '<div class="pg-sheet-empty">先选几道题，开始组卷</div>' });
      }
      return { firstExtras: firstExtras, blocks: blocks };
    }

    function paginate(measured) {
      var page = state.config.page;
      var headerReserve = state.config.components.page_header.enabled ? HEADER_RESERVE : 0;
      var contentW = Math.round(PAGE_W - (page.margin_left + page.margin_right) * CM_PX);
      var contentH = Math.round(PAGE_H - (page.margin_top + page.margin_bottom) * CM_PX - FOOTER_RESERVE - headerReserve);
      var pages = [{ blocks: [], used: 0 }];
      function push(html, height) {
        var current = pages[pages.length - 1];
        if (current.blocks.length && current.used + height > contentH) {
          pages.push({ blocks: [], used: 0 });
          current = pages[pages.length - 1];
        }
        current.blocks.push(html);
        current.used += height;
      }
      measured.firstExtras.forEach(function (block) { push(block.html, block.height); });
      measured.blocks.forEach(function (block) { push(block.html, block.height); });
      return { pages: pages, contentW: contentW, contentH: contentH };
    }

    function measure(blocksHtml, widthPx, styleText) {
      var measure = doc.createElement("div");
      measure.className = "pg-measure pg-a4-content";
      measure.setAttribute("aria-hidden", "true");
      measure.style.position = "absolute";
      measure.style.left = "-99999px";
      measure.style.top = "0";
      measure.style.width = (widthPx || 600) + "px";
      measure.style.pointerEvents = "none";
      measure.style.visibility = "hidden";
      if (styleText) measure.style.cssText += ";" + styleText;
      measure.innerHTML = blocksHtml;
      wrap.appendChild(measure);
      var heights = Array.prototype.map.call(measure.children, function (node) {
        return Math.max(18, Math.ceil(node.getBoundingClientRect().height) + 8);
      });
      wrap.removeChild(measure);
      return heights;
    }

    function renderEdit() {
      var data = blocksForMeasure();
      var page = state.config.page;
      var contentW = Math.round(PAGE_W - (page.margin_left + page.margin_right) * CM_PX);
      var typo = state.config.typography;
      var fonts = state.config.fonts;
      var px = function (bp) { return (Math.round(Number(bp) * 96 / 72 * 100) / 100) + "px"; };
      var latinMap = { times: '"Times New Roman", Times, serif', termes: '"TeX Gyre Termes", Times, serif', stix: '"STIX Two Text", "Times New Roman", serif', xits: 'XITS, "Times New Roman", serif', lm: '"Latin Modern Roman", Times, serif', newcm: '"New Computer Modern", Times, serif', garamond: '"EB Garamond", Georgia, serif', pala: '"TeX Gyre Pagella", Palatino, serif' };
      var cjkMap = { fandol: '"FandolSong", "SimSun", "Songti SC", serif', windows: '"SimSun", "Microsoft YaHei", serif', mac: '"Songti SC", "PingFang SC", serif', ubuntu: '"Noto Serif CJK SC", "Source Han Serif SC", serif' };
      var pageVars = "--pg-zoom:" + state.ui.zoom
        + ";--pg-body-size:" + px(typo.body_size) + ";--pg-body-leading:" + px(typo.body_leading)
        + ";--pg-title-size:" + px(typo.title_size) + ";--pg-title-leading:" + px(typo.title_leading)
        + ";--pg-subject-size:" + px(typo.subject_size) + ";--pg-subject-leading:" + px(typo.subject_leading)
        + ";--pg-subtitle-size:" + px(typo.subtitle_size) + ";--pg-subtitle-leading:" + px(typo.subtitle_leading)
        + ";--pg-section-size:" + px(typo.section_size) + ";--pg-section-leading:" + px(typo.section_leading)
        + ";--pg-latin-font:" + (latinMap[fonts.latin] || latinMap.times)
        + ";--pg-cjk-font:" + (cjkMap[fonts.cjk] || cjkMap.fandol);
      var allHtml = data.firstExtras.map(function (b) { return '<div class="pg-flow-block pg-flow-' + b.type + '">' + b.html + "</div>"; }).join("")
        + data.blocks.map(function (b) { return '<div class="pg-flow-block pg-flow-' + b.type + '">' + b.html + "</div>"; }).join("");
      var heights;
      try { heights = measure(allHtml, contentW, pageVars); } catch (error) { heights = []; }
      var index = 0;
      var measured = {
        firstExtras: data.firstExtras.map(function (b, i) { return { html: b.html, height: heights[i] || 40 }; }),
        blocks: data.blocks.map(function (b, i) {
          return { html: b.html, height: heights[data.firstExtras.length + i] || 40 };
        })
      };
      var layout = paginate(measured);
      var totalPages = layout.pages.length;
      var header = state.config.components.page_header;
      var html = '<div class="pg-pages" style="' + pageVars + '">';
      var pad = [
        Math.round(page.margin_top * CM_PX), Math.round(page.margin_right * CM_PX),
        Math.round(page.margin_bottom * CM_PX), Math.round(page.margin_left * CM_PX)
      ];
      var padCss = "padding:" + pad[0] + "px " + pad[1] + "px " + pad[2] + "px " + pad[3] + "px";
      layout.pages.forEach(function (pageData, pageIndex) {
        var headerHtml = header.enabled && header.text
          ? '<div class="pg-page-running-head">' + esc(header.text) + "</div>" : "";
        var footerHtml = footerText(pageIndex + 1, totalPages);
        html += '<section class="pg-a4-page" aria-label="第 ' + (pageIndex + 1) + ' 页，共 ' + totalPages + ' 页" style="' + padCss + '">'
          + headerHtml
          + '<div class="pg-a4-content" style="width:' + contentW + 'px">' + pageData.blocks.join("") + "</div>"
          + (footerHtml ? '<div class="pg-page-running-foot">' + esc(footerHtml) + "</div>" : "")
          + "</section>";
      });
      html += "</div>";
      return html.replace(/@@PAGES@@/g, String(totalPages));
    }

    function renderPdfPreview() {
      var preview = state.preview;
      if (preview.loading) {
        return '<div class="pg-preview-state" role="status"><span class="pg-spinner"></span>正在用 XeLaTeX 编译成品预览，请稍候…</div>';
      }
      if (preview.error) {
        return '<div class="pg-preview-state pg-alert pg-alert-warn" role="alert"><strong>成品预览编译失败</strong><p>'
          + esc(preview.error) + '</p><button type="button" class="pg-btn pg-btn-primary" data-action="preview">重试</button></div>';
      }
      if (!preview.previewId) {
        return '<div class="pg-preview-state"><p>还没有成品预览。选择输出看式后点击【编译成品预览】，即可查看后端 XeLaTeX 编译的 PDF 页面。</p>'
          + '<button type="button" class="pg-btn pg-btn-primary" data-action="preview">编译成品预览</button></div>';
      }
      var stale = preview.signature && preview.signature !== store.previewSignature();
      var html = "";
      if (stale) {
        html += '<div class="pg-preview-stale" role="status">卷面或参数已变化，当前显示的是上次编译结果。'
          + '<button type="button" class="pg-btn pg-btn-mini pg-btn-primary" data-action="preview">重新编译</button></div>';
      }
      if (preview.warnings && preview.warnings.length) {
        html += '<div class="pg-alert pg-alert-warn">' + preview.warnings.map(function (item) { return "<div>" + esc(item) + "</div>"; }).join("") + "</div>";
      }
      html += '<div class="pg-pdf-pages" style="--pg-preview-zoom:' + state.ui.zoom + '">';
      (preview.pages || []).forEach(function (size, index) {
        var width = Math.round((Number(size[0]) || 595.28) * 96 / 72);
        var height = Math.round((Number(size[1]) || 841.89) * 96 / 72);
        html += '<figure class="pg-pdf-page" style="--page-w:' + width + ";--page-h:" + height + '">'
          + '<img loading="lazy" src="/api/paper-gen/preview/' + encodeURIComponent(preview.previewId)
          + "/pages/" + (index + 1) + '" alt="成品第 ' + (index + 1) + ' 页">'
          + '<figcaption>第 ' + (index + 1) + " / " + preview.pages.length + " 页</figcaption></figure>";
      });
      html += "</div>";
      return html;
    }

    function render() {
      if (!wrap) return;
      if (!state.config) {
        wrap.innerHTML = '<div class="pg-preview-state">正在加载组卷工作台…</div>';
        return;
      }
      var body = state.ui.view === "pdf" ? renderPdfPreview() : renderEdit();
      wrap.innerHTML = renderHeader() + '<div class="pg-canvas-wrap" id="pgCanvasWrap">' + body + "</div>";
      if (!mathHooked && global.JzoMath && typeof global.JzoMath.onReady === "function") {
        mathHooked = true;
        global.JzoMath.onReady(function () {
          if (state.ui.view === "edit") render();
        });
      }
    }

    function currentEntry(questionId) {
      var index = store.cartIndex(questionId);
      if (index < 0) return null;
      var sections = store.buildSections();
      for (var i = 0; i < sections.length; i += 1) {
        for (var j = 0; j < sections[i].items.length; j += 1) {
          if (sections[i].items[j].question.id === questionId) return sections[i].items[j];
        }
      }
      return null;
    }

    function openOverride(questionId) {
      var index = store.cartIndex(questionId);
      if (index < 0) return;
      var item = state.cart[index];
      var original = String(item.question.stem || "");
      ctx.modal.open({
        title: "改题文（仅本卷生效）",
        message: "只修改本试卷中的题文，不改题库原题；清空后确定可恢复原题文。",
        value: item.content_override != null ? item.content_override : original,
        multiline: true,
        wide: true,
        confirmText: "保存本卷题文",
        onConfirm: function (value) {
          var text = String(value || "");
          store.setOverride(questionId, text.trim() === original.trim() ? null : text);
        }
      });
    }

    function adjustSpace(questionId, delta) {
      var index = store.cartIndex(questionId);
      if (index < 0) return;
      var current = D.solutionSpaceFor(state.config, state.cart[index]);
      store.setSpaceCm(questionId, current + Number(delta));
    }

    function bind() {
      if (!wrap) return;
      wrap.addEventListener("click", function (event) {
        var target = event.target;
        if (!target) return;
        var view = target.closest("[data-view]");
        if (view) {
          var nextView = view.getAttribute("data-view");
          if (nextView === state.ui.view) return;
          state.ui.view = nextView;
          state.config.output.default_view = nextView;
          store.queueConfigSave(400, state.ui.slot);
          render();
          if (nextView === "pdf" && state.cart.length) {
            var preview = state.preview;
            if (!preview.previewId || preview.target !== state.ui.outputMode) {
              store.compilePreview(state.ui.outputMode);
            }
          }
          return;
        }
        var zoom = target.closest("[data-zoom]");
        if (zoom) {
          var action = zoom.getAttribute("data-zoom");
          if (action === "in") state.ui.zoom = Math.min(1.6, Math.round((state.ui.zoom + 0.1) * 10) / 10);
          else if (action === "out") state.ui.zoom = Math.max(0.5, Math.round((state.ui.zoom - 0.1) * 10) / 10);
          else state.ui.zoom = 1;
          state.config.output.zoom = state.ui.zoom;
          store.queueConfigSave(500, state.ui.slot);
          render();
          return;
        }
        var actionBtn = target.closest("[data-action]");
        if (actionBtn) {
          var action = actionBtn.getAttribute("data-action");
          if (action === "save") store.saveRecord();
          else if (action === "preview") store.compilePreview(state.ui.outputMode);
          else if (action === "lecture") store.startLecture();
          else if (action === "records") ctx.showRecords();
          else if (action === "refresh") {
            if (state.ui.view === "pdf") store.compilePreview(state.ui.outputMode);
            else render();
          }
          return;
        }
        var exportBtn = target.closest("[data-export]");
        if (exportBtn) { store.exportTarget(exportBtn.getAttribute("data-export")); return; }
        var sectionMove = target.closest("[data-section-move]");
        if (sectionMove) {
          store.moveSection(sectionMove.getAttribute("data-section-type"), sectionMove.getAttribute("data-section-move"));
          return;
        }
        var sheetAction = target.closest("[data-sheet-action]");
        if (sheetAction) {
          var card = sheetAction.closest("[data-sheet-qid]");
          if (!card) return;
          var qid = card.getAttribute("data-sheet-qid");
          var kind = sheetAction.getAttribute("data-sheet-action");
          if (kind === "answer") {
            var key = "sheet:" + qid;
            if (state.expandedAnswers[key]) delete state.expandedAnswers[key];
            else state.expandedAnswers[key] = true;
            render();
          } else if (kind === "override") openOverride(qid);
          else if (kind === "remove") store.removeQuestion(qid);
          else if (kind === "up") store.moveQuestionWithinType(qid, "up");
          else if (kind === "down") store.moveQuestionWithinType(qid, "down");
          return;
        }
        var spaceBtn = target.closest("[data-sheet-space]");
        if (spaceBtn) {
          var spaceCard = spaceBtn.closest("[data-sheet-qid]");
          if (spaceCard) adjustSpace(spaceCard.getAttribute("data-sheet-qid"), spaceBtn.getAttribute("data-sheet-space"));
        }
      });
      wrap.addEventListener("change", function (event) {
        var target = event.target;
        if (!target) return;
        if (target.id === "pgOutputMode") {
          state.ui.outputMode = target.value;
          state.config.output.default_mode = target.value;
          store.touchConfig({ syncOutput: true, source: state.ui.slot, parts: "sheet" });
          if (state.ui.view === "pdf") store.compilePreview(target.value);
          return;
        }
        if (target.getAttribute("data-sheet-space-input") != null) {
          var card = target.closest("[data-sheet-qid]");
          if (card) store.setSpaceCm(card.getAttribute("data-sheet-qid"), target.value);
        }
      });
      wrap.addEventListener("dragstart", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-sheet-q") : null;
        if (!card) return;
        dragState = {
          id: card.getAttribute("data-sheet-qid"),
          qtype: card.getAttribute("data-sheet-qtype")
        };
        try {
          event.dataTransfer.effectAllowed = "move";
          event.dataTransfer.setData("text/plain", dragState.id);
        } catch (error) { /* 老浏览器 */ }
        card.classList.add("is-dragging");
      });
      wrap.addEventListener("dragover", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-sheet-q") : null;
        if (!card || !dragState) return;
        event.preventDefault();
        card.classList.add("is-drag-over");
      });
      wrap.addEventListener("dragleave", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-sheet-q") : null;
        if (card) card.classList.remove("is-drag-over");
      });
      wrap.addEventListener("dragend", function () {
        dragState = null;
        wrap.querySelectorAll(".is-dragging, .is-drag-over").forEach(function (node) {
          node.classList.remove("is-dragging", "is-drag-over");
        });
      });
      wrap.addEventListener("drop", function (event) {
        var card = event.target.closest ? event.target.closest(".pg-sheet-q") : null;
        if (!card || !dragState) return;
        event.preventDefault();
        card.classList.remove("is-drag-over");
        var targetId = card.getAttribute("data-sheet-qid");
        var targetType = card.getAttribute("data-sheet-qtype");
        if (!targetId || targetId === dragState.id) return;
        if (targetType !== dragState.qtype) {
          ctx.toast("跨题型顺序请用大题头上移 / 下移调整");
          return;
        }
        var rect = card.getBoundingClientRect();
        var after = event.clientY > rect.top + rect.height / 2;
        if (state.ui.zoom !== 1) {
          after = event.clientY > rect.top + rect.height / 2;
        }
        store.reorderQuestion(dragState.id, targetId, after);
        dragState = null;
      });
    }

    return { render: render, bind: bind, openOverride: openOverride };
  }

  global.JzoPaperSheet = { create: create };
})(window);
