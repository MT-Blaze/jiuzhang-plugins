/**
 * ui_columns.js —— plugin.js 的「三栏渲染」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var OPTION_KEYS = coreState.OPTION_KEYS;
    var RENDER_DEBOUNCE_MS = coreState.RENDER_DEBOUNCE_MS;
    var reanchorCrop = deps.reanchorCrop;
    var appendBody = deps.appendBody;
    var appendRich = deps.appendRich;
    var buildExamSource = deps.buildExamSource;
    var clampValue = deps.clampValue;
    var coreRich = deps.coreRich;
    var el = deps.el;
    var fieldLabel = deps.fieldLabel;
    var fieldRanges = deps.fieldRanges;
    var keyFromPatchId = deps.keyFromPatchId;
    var openCrop = deps.openCrop;
    var parseExamSource = deps.parseExamSource;
    // 渲染口径：存量题干只在显示时收口（图块独占一行、作答位只留一个），不回写源码。
    var displayStem = deps.displayStem || function (text) { return text; };
    var publishSelection = deps.publishSelection || function () {};
    var publishSelectionSoon = deps.publishSelectionSoon;
    var queueWorklistSave = deps.queueWorklistSave;
    var renderPool = deps.renderPool;
    var replaceField = deps.replaceField;
    var safeAssetUri = deps.safeAssetUri, imageUri = deps.imageUri;
    var setFormatButtons = deps.setFormatButtons;
    var amberReasons = deps.amberReasons;
    var metaFor = deps.metaFor;
    // 配图浮动工具条（可整块下架）：没交就不装饰，读图与渲染一切照旧。
    var imageTools = deps.imageTools || null;
    // 整题裁图原地裁边（可整块下架）：没交就只是普通裁图，点它什么都不弹。
    var cropTrim = deps.cropTrim || null;
    // 每题源码卡片首行的【添加配图】【重新切题】（可整块下架）：没加载就不画按钮。
    var cardTools = global.JzoCardTools ? global.JzoCardTools.create({ el: el }) : null;
    var state = coreState.state;
    var toast = deps.toast;
    var colsEl = deps.dom.colsEl;
    var dirtyEl = deps.dom.dirtyEl;
    var formatEl = deps.dom.formatEl;
    var imageBodyEl = deps.dom.imageBodyEl;
    var imageNameEl = deps.dom.imageNameEl;
    var metricsEl = deps.dom.metricsEl;
    var progressEl = deps.dom.progressEl;
    var renderBodyEl = deps.dom.renderBodyEl;
    var root = deps.dom.root;
    var sourceBodyEl = deps.dom.sourceBodyEl;
    // 纯图片卷的左栏整卷页图拆在同目录 ui_columns_scan.js。
    var scan = global.JzoColumnsScan.create({
      state: state,
      safeAssetUri: safeAssetUri,
      el: el,
      toast: toast,
      openCrop: openCrop,
      imageBodyEl: imageBodyEl,
      // 失败显性化（可整块下架）：原卷页徽标由组合根交进来，没交就不画。
      renderPageFailure: deps.renderPageFailure || null,
    });
    var emptyColumnNote = scan.emptyColumnNote;
    var renderScanGallery = scan.renderScanGallery;
    // 题块顶部的可编辑元数据表（2026-12-04 用户拍板：题目级元数据从辅助栏搬进题块）。
    // 整块可下架：删掉这一块与 ui_q_meta.js、index.html 那一行 <script> 即可回原样。
    // 保存 / 单题删除只在这里发令，写库与二次确认都留在辅助栏那一帧。
    var qMeta = global.JzoEditorQMeta ? global.JzoEditorQMeta.create({
      coreState: coreState, el: el, hostCall: deps.hostCall, toast: toast,
      publish: deps.publish, pluginId: coreState.PLUGIN_ID,
      metaFor: metaFor, writeMeta: deps.writeMeta, modules: deps.modules,
      loadKnowledge: deps.loadKnowledge,
      onEdited: function (index) { return markMetaDirty(index); },
      // 行内两钮先切当前题，再发令。
      activate: function (index) { return activateRow(index); },
      onAiIdentify: deps.onAiIdentify,
    }) : null;
    // 答案与解析各自成块：标题文案与「空块不画」的判据都收在 ui_answer_blocks.js 一处。
    var answerBlocks = global.JzoAnswerBlocks.create({
      el: el, appendBody: appendBody, appendRich: appendRich,
      // 内联小问切行的唯一实现收在 core_rich（与题干 .ed-subitem 同一族规则）。
      splitSubitems: coreRich && coreRich.splitInlineSubitems
    });
    // 渲染栏原地编辑（题干/选项/答案/解析）：点哪段就改哪段源码，输入自动重渲染。
    var inlineEdit = null;

  var renderTimer = 0;
  var scrollRestore = false; var alignFrame = 0;
  // 跨栏联动的回声守卫：程序写过去的那一栏会回弹一次 scroll 事件，
  // 记下目标值原地吃掉，避免 A→B→A 的环。键只有源码 / 渲染两栏。
  var scrollEcho = { source: null, render: null };
  // ---------- 三栏渲染 ----------

  /** 题图异步解码：落地后这一行会把下面整栏顶歪，错开一行；load 不冒泡，只能捕获，一帧合并一次。 */
  function alignSoon() {
    if (!alignFrame) alignFrame = window.requestAnimationFrame(function () {
      alignFrame = 0;
      if (root && !root.hidden && state.mode !== "compare") alignRows();
    });
  }

  function watchAsyncImages() {
    [imageBodyEl, sourceBodyEl, renderBodyEl].forEach(function (body) {
      if (body) ["load", "error"].forEach(function (type) { body.addEventListener(type, alignSoon, true); });
    });
  }

  /** 这一题自己的配图：真题看 images；没有就退到本批次的原卷页；假数据才用 dev 占位图。 */
  function itemImage(item) {
    var images = (item.question && Array.isArray(item.question.images)) ? item.question.images : [];
    for (var index = 0; index < images.length; index += 1) {
      var image = images[index];
      // 单题识别/解析裁出的图（img_fig_*）与选项/解析图不是整题题图：识别时不能拿它们当基准图。
      if (image && (image.role === "option" || image.role === "solution"
          || String(image.id || "").indexOf("img_fig_") === 0)) continue;
      var uri = imageUri(image);
      if (uri) return { uri: uri, id: String((image && image.id) || "") };
    }
    // 原卷页是批次层的东西：题自己没裁图时，左栏拿它给老师对照原卷。
    var page = item && item.pageImage;
    var pageUri = safeAssetUri(page && page.uri);
    if (pageUri) return { uri: pageUri, id: "", page: Number(page.page) || 1 };
    var demo = safeAssetUri(item.dev && item.dev.image_uri);
    return demo ? { uri: demo, id: "" } : null;
  }

  function renderImageCell(item, index) {
    var cell = el("div", "ed-img-cell");
    cell.setAttribute("role", "listitem");
    cell.setAttribute("data-index", String(index));
    var picture = itemImage(item);
    var frame = el("div", "ed-img-frame");
    if (picture) {
      // 原卷页是整页，先按栏宽铺满、再用 CSS 限高；裁切过的题图尺寸随原样。
      if (picture.page) frame.className += " ed-img-page";
      var img = document.createElement("img");
      img.src = picture.uri;
      img.alt = picture.page
        ? "第 " + (index + 1) + " 题 · 原卷第 " + picture.page + " 页"
        : "第 " + (index + 1) + " 题原图";
      // 题图异步解码，落地后由 watchAsyncImages 统一重对齐，这里只管失败兜底。
      img.addEventListener("error", function () {
        if (img.parentNode) {
          img.parentNode.replaceChild(el("p", "ed-img-missing", "原图读取失败"), img);
        }
      });
      frame.appendChild(img);
      var box = el("div", "ed-img-box");
      box.setAttribute("data-box", "stem");
      frame.appendChild(box);
    } else {
      frame.appendChild(el("p", "ed-img-missing", "本题没有配图。框选切题可以把卷子上的这一题裁下来。"));
    }
    cell.appendChild(frame);
    // 切图台入口：点开就是一只跟着鼠标的放大镜，拖拽框选，左键松开切完。
    // 文本还原页是 SVG，沙箱 CSP 既不放 blob: 也不放 data:，canvas 解不动它，
    // 干脆不给切图入口——老师要裁图可以贴一张图或直接改源码。
    var croppable = !(picture && /\.svg(?:$|\?)/i.test(String(picture.uri)));
    if (croppable) {
      var tools = el("div", "ed-img-tools");
      var pageOnly = picture && picture.page;
      var cropBtn = el("button", "ed-img-crop-btn",
        picture && !pageOnly ? "重新框选" : "框选切题");
      cropBtn.type = "button";
      cropBtn.setAttribute("data-index", String(index));
      cropBtn.setAttribute("aria-label",
        (pageOnly ? "从原卷第 " + picture.page + " 页框选切题（第 "
          : (picture ? "重新框选第 " : "框选切题（第 ")) + (index + 1) + " 题）");
      cropBtn.addEventListener("click", function () { openCrop(item, index); });
      tools.appendChild(cropBtn);
      cell.appendChild(tools);
    }
    var paper = (item.question && item.question.source && item.question.source.paper_title) || "无来源卷";
    var caption = "第 " + (index + 1) + " 题 · " + paper;
    if (picture && picture.page) caption += " · 原卷第 " + picture.page + " 页";
    if (!croppable && picture) caption += " · 文本还原页";
    var jump = el("button", "ed-img-jump", "跳到第 " + (index + 1) + " 题");
    jump.type = "button";
    jump.setAttribute("data-index", String(index));
    jump.setAttribute("aria-label", "跳到第 " + (index + 1) + " 题 · " + paper);
    jump.addEventListener("click", function () { jumpTo(index); });
    cell.appendChild(jump);
    cell.appendChild(el("p", "ed-img-caption", caption));
    return cell;
  }

  /** 源码：一整段 exam-zh 源码，可编辑——它是唯一的录入面。 */
  function renderSourceCell(item, index) {
    if (state.format === "boxed") return renderBoxedCell(item, index);
    var cell = el("div", "ed-src-cell");
    cell.setAttribute("data-index", String(index));
    // 卡片首行右端的两枚小按钮：按钮自带题目索引，滚动时不脱离本卡。
    if (cardTools) cell.appendChild(cardTools.render(index));
    var area = document.createElement("textarea");
    area.className = "ed-src-area";
    area.setAttribute("aria-label", "第 " + (index + 1) + " 题 LaTeX 源码");
    area.setAttribute("spellcheck", "false");
    area.setAttribute("data-index", String(index));
    area.setAttribute("data-field", "source");
    area.value = item.source;
    area.addEventListener("input", function () {
      onSourceInput(index, area.value);
    });
    cell.appendChild(area);
    return cell;
  }

  /** 卡片的底线：环境骨架不完整或有游离文本时，绝不自动重组——先如实说明。 */
  function boxedBlockReason(parsed) {
    if (parsed.stray) return "源码里有环境外的内容，请先在源码清掉再拆框";
    if (!parsed.env) return "缺 \\begin{question} 或 \\begin{problem}，拆不出框";
    if (!parsed.hasSolution) return "缺 \\begin{answer} / \\begin{analysis}（或旧 \\begin{solution}），答案与解析没有归属";
    if (parsed.hasChoices && parsed.choices.length < 2) return "选项不足两项";
    return "";
  }

  function boxFieldCell(cell, index, label, envName, value, field, pos, multiline) {
    var wrap = el("div", "ed-box");
    var head = el("div", "ed-box-head");
    head.appendChild(el("span", "ed-box-env", envName));
    head.appendChild(el("span", "ed-box-field", label));
    wrap.appendChild(head);
    var node = document.createElement(multiline ? "textarea" : "input");
    node.className = multiline ? "ed-box-area ed-box-textarea" : "ed-box-area ed-box-input";
    node.setAttribute("data-index", String(index));
    node.setAttribute("data-field", field);
    if (pos != null) node.setAttribute("data-pos", String(pos));
    node.setAttribute("aria-label", label + "（" + envName + " 内容，只能改内容）");
    node.setAttribute("spellcheck", "false");
    if (!multiline) node.setAttribute("type", "text");
    node.value = value;
    node.addEventListener("input", function () {
      onBoxInput(index, field, pos, node.value);
    });
    wrap.appendChild(node);
    cell.appendChild(wrap);
    return node;
  }

  /** 卡片：框里只有内容，\begin{…} 骨架是写死的标记，摸不到也改不了。 */
  function renderBoxedCell(item, index) {
    var cell = el("div", "ed-boxed");
    cell.setAttribute("data-index", String(index));
    var parsed = parsedOf(item);
    var head = el("div", "ed-boxed-head");
    head.appendChild(el("span", "ed-src-tag", "第 " + (index + 1) + " 题 · 卡片（改完自动重组源码）"));
    if (cardTools) head.appendChild(cardTools.render(index));
    cell.appendChild(head);
    var reason = boxedBlockReason(parsed);
    if (reason) {
      cell.appendChild(el("p", "ed-boxed-blocked", "卡片暂不可用：" + reason));
      var area = document.createElement("textarea");
      area.className = "ed-src-area";
      area.setAttribute("aria-label", "第 " + (index + 1) + " 题 LaTeX 源码");
      area.setAttribute("spellcheck", "false");
      area.setAttribute("data-index", String(index));
      area.setAttribute("data-field", "source");
      area.value = item.source;
      area.addEventListener("input", function () {
        onSourceInput(index, area.value);
      });
      cell.appendChild(area);
      return cell;
    }
    boxFieldCell(cell, index, "题干", "\\begin{" + parsed.env + "}", parsed.stem, "stem", null, true);
    if (parsed.hasChoices) {
      parsed.choices.forEach(function (content, position) {
        boxFieldCell(cell, index, "选项 " + (OPTION_KEYS[position] || position + 1),
          "\\item", content, "choice", position, true);
      });
    }
    boxFieldCell(cell, index, "答案", "\\begin{answer}", parsed.answer, "answer", null, false);
    boxFieldCell(cell, index, "解析", "\\begin{analysis}", parsed.analysis, "analysis", null, true);
    return cell;
  }

  /** 框里的内容 → 结构化题目；环境骨架由 buildExamSource 重新给出，不接受外部改写。 */
  function boxesToQuestion(parsed, stem, choices, answer, analysis) {
    var type = parsed.type;
    var question = {
      type: type,
      stem: typeof stem === "string" ? stem : parsed.stem,
      options: [],
      solution: typeof analysis === "string" ? analysis : parsed.analysis
    };
    var list = Array.isArray(choices) ? choices : parsed.choices;
    var text = typeof answer === "string" ? answer : parsed.answer;
    if (type === "single_choice" || type === "multiple_choice") {
      question.options = list.map(function (content, position) {
        return { key: OPTION_KEYS[position] || "A", content: String(content == null ? "" : content) };
      });
      var letters = String(text || "").toUpperCase().replace(/[^A-H]/g, "");
      var unique = [];
      for (var i = 0; i < letters.length; i += 1) {
        if (unique.indexOf(letters.charAt(i)) < 0) unique.push(letters.charAt(i));
      }
      if (type === "single_choice") unique = unique.slice(0, 1);
      question.answer = { kind: "choice", choice_keys: unique, final: unique.join("") };
    } else {
      var value = String(text || "");
      question.answer = {
        kind: type === "fill_blank" ? "expression" : "text",
        content: value,
        final: value
      };
    }
    return question;
  }

  function onSourceInput(index, value) {
    var item = state.items[index];
    if (!item || item.source === value) return;
    item.source = value;
    item.parsed = null;
    item.dirty = true;
    refreshRow(index);
  }

  function onBoxInput(index, field, pos, value) {
    var item = state.items[index];
    if (!item) return;
    var parsed = item.parsed || parseExamSource(item.source);
    item.parsed = parsed;
    var patch = parsed.patch || {
      stem: parsed.stem, choices: parsed.choices.slice(), answer: parsed.answer, analysis: parsed.analysis
    };
    if (field === "choice") {
      var list = patch.choices.slice();
      list[pos] = value;
      patch.choices = list;
    } else if (field === "stem") {
      patch.stem = value;
    } else if (field === "answer") {
      patch.answer = value;
    } else if (field === "analysis") {
      patch.analysis = value;
    } else {
      return;
    }
    parsed.patch = patch;
    var next = buildExamSource(boxesToQuestion(parsed, patch.stem, patch.choices, patch.answer, patch.analysis));
    if (next === item.source) return;
    item.source = next;
    item.parsed = null;
    item.dirty = true;
    refreshRow(index);
  }

  function parsedOf(item) {
    if (!item.parsed) item.parsed = parseExamSource(item.source);
    return item.parsed;
  }

  function renderQuestionBlock(item, index) {
    var parsed = parsedOf(item);
    var block = el("div", "ed-q-block");
    block.setAttribute("data-index", String(index));
    block.setAttribute("data-type", parsed.type);
    block.setAttribute("data-errors", String(parsed.errors.length));
    item.errorCount = parsed.errors.length;
    var meta = metaFor ? metaFor(item, {}) : {};
    // 题目元数据表：永远排在本行最上方，吸在渲染栏顶部（见 layout_q_meta.css 的 .ed-q-meta）。
    if (qMeta) block.appendChild(
      qMeta.render(item, index, parsed, meta, state.items.length));
    // 琥珀灯（军令 #32 · 判据 5.2）：这一题还有未清项就在卡片边缘点灯。
    // 判定口径只有一份，在 ui_amber.js（与底座保存前的点名同一口径），这里只照着画。
    if (amberReasons) {
      var amber = amberReasons(parsed, meta);
      if (amber.length) {
        block.setAttribute("data-amber", "on");
        block.setAttribute("data-amber-reasons", amber.join("；"));
      } else {
        block.removeAttribute("data-amber");
        block.removeAttribute("data-amber-reasons");
      }
    }
    // 缺本地对照图（X 驱动建题）：整卷云端认出了这题、本地没切出图，
    // 题干/选项/答案照常按云端结果建好，但这一题没有本地裁图可对照。
    var editorExt = (item.question && item.question.extensions
        && item.question.extensions["org.jiuzhang.editor"]) || {};
    if (editorExt.local_crop_missing) {
      block.setAttribute("data-local-missing", "on");
      block.appendChild(el("p", "ed-local-missing",
        "本地未切出这道题的图（云端已按整卷结果建题）：题干、答案与解析可直接用，建议对照原卷核对。"));
    } else {
      block.removeAttribute("data-local-missing");
    }

    if (parsed.errors.length) {
      block.appendChild(el("p", "ed-opt-img", "源码尚未认全：" + parsed.errors.join("；")));
    }
    // 自动切出来的题：右边直接看着题图录题干，不用来回对原卷。
    // 题干/选项/解析里的配图各自在正文位置显示，这里只放整题对照图（无 role 或 stem）。
    var images = (item.question && Array.isArray(item.question.images)) ? item.question.images : [];
    images.forEach(function (image) {
      // 单题识别裁出的图（img_fig_*）已在题干/解析正文原位显示，顶部只留整题对照图。
      if (image && (image.role === "option" || image.role === "solution"
          || String(image.id || "").indexOf("img_fig_") === 0)) return;
      var uri = imageUri(image);
      if (!uri) return;
      var figure = el("figure", "ed-q-image");
      var picture = document.createElement("img");
      picture.src = uri;
      picture.alt = "第 " + (index + 1) + " 题题图";
      picture.setAttribute("data-img-uri", uri);
      if (image && image.id) picture.setAttribute("data-img-id", String(image.id));
      figure.appendChild(picture);
      block.appendChild(figure);
      // 整题裁图不挂配图工具条：点图原地裁边重切（ui_crop_trim.js）。
      if (cropTrim) cropTrim.decorateFigure(figure, picture, item, index);
    });
    var stem = el("div", "ed-q-stem");
    stem.setAttribute("contenteditable", "true");
    stem.setAttribute("data-ed-field", "stem");
    stem.setAttribute("spellcheck", "false");
    // 题号完全以原卷为准（只读条里的「原卷第 X 题」）；渲染区不再按数组下标补 1.2.3.
    // 题干按换行切块、小问（行首 (1) （1） ⑴ 1.）单独起块：与查重对比共用 appendBody 一份口径。
    appendBody(stem, displayStem(
      parsed.stem || item.source,
      parsed.type || (parsed.hasChoices ? "single_choice" : "")));
    block.appendChild(stem);

    if (parsed.hasChoices) {
      var list = el("ul", "ed-choices");
      parsed.choices.forEach(function (content, position) {
        var key = OPTION_KEYS[position] || String(position + 1);
        var li = el("li");
        var badge = el("span", "ed-choice-key", key + ".");
        if (parsed.answer && parsed.answer.toUpperCase().indexOf(key) >= 0) {
          badge.className += " is-answer";
        }
        li.appendChild(badge);
        // 纯图选项：正文可能为空，图在 options[*].image_ids 里，按 id 找回图片条目。
        var optionDoc = ((item.question && item.question.options) || [])[position] || {};
        var optionIds = Array.isArray(optionDoc.image_ids) ? optionDoc.image_ids : [];
        var optionUris = optionIds.map(function (imageId) {
          var image = images.filter(function (candidate) {
            return candidate && candidate.id === imageId;
          })[0];
          return imageUri(image);
        }).filter(Boolean);
        // 源码（buildExamSource）已把选项图地址写进 \item；同一个地址已由 image_ids 画，
        // 正文里这份不要再画一遍，也保住选项图原有的浮动工具条。
        var displayContent = String(content || "");
        if (optionUris.length) {
          displayContent = displayContent.replace(/!\[[^\]]*\]\(\s*([^)]*?)\s*\)/g,
            function (whole, uri) {
              return optionUris.indexOf(String(uri || "").trim()) >= 0 ? "" : whole;
            }).trim();
        }
        var text = el("span", "ed-choice-text");
        text.setAttribute("contenteditable", "true");
        text.setAttribute("data-ed-field", "choice");
        text.setAttribute("data-ed-pos", String(position));
        text.setAttribute("spellcheck", "false");
        appendRich(text, displayContent);
        optionIds.forEach(function (imageId) {
          var image = images.filter(function (candidate) {
            return candidate && candidate.id === imageId;
          })[0];
          var optionUri = imageUri(image);
          if (optionUri) {
            var optionImg = coreRich.appendImageRef(text, optionUri, "选项 " + key + " 配图", "");
            // 纯图选项的图不在源码里，删除时按选项键回写 image_ids。
            if (optionImg) optionImg.setAttribute("data-img-option", key);
            if (optionImg && image && image.id) {
              optionImg.setAttribute("data-img-id", String(image.id));
            }
          }
        });
        li.appendChild(text);
        list.appendChild(li);
      });
      block.appendChild(list);
    }
    // 答案与解析各自成块、各有小标题：哪块有值画哪块，两个都空就一块都不画。
    // 公式仍走富文本（appendRich / appendBody 在 ui_answer_blocks.js 里），不吃纯 textContent。
    // 来源角标只认题目自己的扩展键：original 不画，solution / ai_solved 各一枚细字角标。
    answerBlocks.append(block, parsed, (item.question && item.question.extensions) || {});
    if (parsed.stray) block.appendChild(el("pre", "ed-raw", parsed.stray));
    // 单击配图浮出「放大 / 缩小 / 加入黑名单 / 删除」；删除只改这张图的引用。
    if (imageTools) imageTools.decorate(block, item, index);
    return block;
  }

  // ---------- 选项区按「放不放得下」分档：4 列一排 → 2×2 → 1×4 ----------
  // 判据不是死断点，也不是高度：先量四个选项各自的自然宽度（max-content），
  // 再拿渲染栏的**当前**宽度去试档——栏宽由老师拖分隔条决定，所以要用 ResizeObserver
  // 实时重排，不能等下一次整屏渲染。
  // 可用宽度 W_avail = W − indent：W 是选项块外框宽，indent 是悬挂缩进（--ed-choice-indent）。
  //   ① w(A)+w(B)+w(C)+w(D) + 3×gap ≤ W_avail → 4 列一排；
  //   ② 否则 (w(A)+gap+w(B) ≤ W_avail) 且 (w(C)+gap+w(D) ≤ W_avail) → 2×2（A B / C D）；
  //   ③ 两行里有任意一行放不下 → 1×4，每项独占一行（超宽的那项在格内折行）。
  // gap 与 indent 都取 CSS 变量（各 2em），JS 只读算出来的像素值，不另立数字。
  // 连分数 \cfrac 三层高：允许那一行变高，列数仍只看宽度；写 \cfrac 是合法写法，
  // 渲染层不许拦，也不许因为某一项高就去改列数。
  var CHOICES_COLS_WIDE = 4;
  var CHOICES_COLS_MID = 2;
  var CHOICES_COLS_NARROW = 1;
  // 两把尺子都在 CSS 里（--ed-choice-gap: 2em / --ed-choice-indent: 2em，按字号联动）；
  // 只有在读不到计算样式时才用这里的兜底值（14px 字号下都是 2em = 28px）。
  var CHOICES_GAP_FALLBACK = 28;
  var CHOICES_INDENT_FALLBACK = 28;
  var CHOICES_NARROW = "(max-width: 768px)";
  var CHOICES_FIT_TOLERANCE = 0.5; // 亚像素：四舍五入差半像素不该掉一整档
  // 自然宽度只跟内容与字号有关，与栏宽无关：量一次挂在元素上，
  // 拖动分隔条时只重算「放不放得下」，不重复克隆节点。
  var choicesWidthCache = typeof WeakMap === "function" ? new WeakMap() : null;

  /** 窄屏判定：matchMedia 不可用（老浏览器/无头环境）时按宽屏算，交给宽度判据。 */
  function choicesNarrow() {
    try {
      return Boolean(window.matchMedia && window.matchMedia(CHOICES_NARROW).matches);
    } catch (error) {
      return false;
    }
  }

  function invalidateChoicesWidths() {
    choicesWidthCache = typeof WeakMap === "function" ? new WeakMap() : null;
  }

  /** 列间距以 CSS 的 --ed-choice-gap 为唯一事实来源；读不到 columnGap 时退回常量。 */
  function choicesGap(list) {
    try {
      var gap = parseFloat(window.getComputedStyle(list).columnGap);
      if (isFinite(gap) && gap >= 0) return gap;
    } catch (error) { /* 读不到就按约定值 */ }
    return CHOICES_GAP_FALLBACK;
  }

  /** 悬挂缩进以 CSS 的 --ed-choice-indent 为唯一事实来源；W_avail = W − indent 就从这里来。 */
  function choicesIndent(list) {
    try {
      var indent = parseFloat(window.getComputedStyle(list).paddingLeft);
      if (isFinite(indent) && indent >= 0) return indent;
    } catch (error) { /* 读不到就按约定值 */ }
    return CHOICES_INDENT_FALLBACK;
  }

  /**
   * 量一份「自然宽度」：把整块选项离屏克隆一份，每项按 max-content 排开再量。
   * 量的是整个 li 盒子（含 A./B./C./D. 角标与角标后的间距），不是文字节点——
   * 判据里的 gap 是盒与盒之间的距离，角标必须算在宽度里，否则会偏乐观。
   * 位置放到视口外而不是 display:none——display:none 量出来全是 0。
   */
  function measureNaturalWidths(list) {
    if (!document.body || !list.cloneNode) return null;
    var probe = list.cloneNode(true);
    probe.removeAttribute("data-cols");
    probe.style.cssText = "position:absolute;left:-9999px;top:0;display:block;"
      + "width:max-content;max-width:none;visibility:hidden;pointer-events:none";
    document.body.appendChild(probe);
    var items = Array.prototype.slice.call(probe.children);
    items.forEach(function (item) {
      item.style.display = "flex";
      item.style.width = "max-content";
      item.style.flex = "none";
    });
    var widths = items.map(function (item) {
      var rect = item.getBoundingClientRect();
      return Math.max(rect.width, item.offsetWidth || 0);
    });
    document.body.removeChild(probe);
    return widths;
  }

  /** 自然宽度取缓存；量不出来（没布局、全是 0、异常）回 null，由调用方走保底档。 */
  function naturalWidths(list) {
    if (choicesWidthCache && choicesWidthCache.has(list)) return choicesWidthCache.get(list);
    var widths = null;
    try {
      widths = measureNaturalWidths(list);
    } catch (error) {
      widths = null;
    }
    if (!widths || !widths.length) return null;
    for (var index = 0; index < widths.length; index += 1) {
      if (!(widths[index] > 0)) return null;
    }
    if (choicesWidthCache) choicesWidthCache.set(list, widths);
    return widths;
  }

  /** 按「每行 n 个」切成行，逐行问一句：这一行的自然宽度 + 间距，放得下吗？ */
  function choicesFitRows(widths, perRow, gap, available) {
    for (var start = 0; start < widths.length; start += perRow) {
      var row = widths.slice(start, start + perRow);
      var sum = gap * Math.max(row.length - 1, 0);
      for (var index = 0; index < row.length; index += 1) sum += row[index];
      if (sum > available + CHOICES_FIT_TOLERANCE) return false;
    }
    return true;
  }

  /** 定列数：4 列放得下就 4；否则 2×2 两行都放得下就 2；否则 1×4。 */
  function choiceColumns(list) {
    var width = list.getBoundingClientRect().width;
    if (!(width > 0)) width = list.clientWidth || 0;
    var available = Math.max(width - choicesIndent(list), 0); // W_avail = W − indent
    var widths = naturalWidths(list);
    // 保底：量不出自然宽度（jsdom、隐藏、克隆失败）就按 4 列，绝不抛错、绝不白屏。
    if (!widths) return CHOICES_COLS_WIDE;
    var gap = choicesGap(list);
    var columns = CHOICES_COLS_NARROW;
    if (choicesFitRows(widths, CHOICES_COLS_WIDE, gap, available)) {
      columns = CHOICES_COLS_WIDE;
    } else if (choicesFitRows(widths, CHOICES_COLS_MID, gap, available)) {
      columns = CHOICES_COLS_MID;
    }
    // 窄屏只允许 1~2 列：与 CSS 的 768px 断点同一口径，别一边四列一边两列。
    if (choicesNarrow() && columns > CHOICES_COLS_MID) columns = CHOICES_COLS_MID;
    return columns;
  }

  /** 落档：只改 data-cols，同值不写，避免 ResizeObserver 自己勾自己。 */
  function applyChoicesColumns(list) {
    if (!list || !list.setAttribute) return 0;
    var columns = choiceColumns(list);
    if (list.getAttribute("data-cols") !== String(columns)) {
      list.setAttribute("data-cols", String(columns));
    }
    return columns;
  }

  /**
   * 重排渲染栏里每道题的选项。渲染完、改完源码、切题、拖宽都要走这一趟：
   * 列数只认「当前栏宽 + 各选项自然宽度」，不缓存上次的结论。
   */
  function calibrateChoices() {
    if (!renderBodyEl || !renderBodyEl.querySelectorAll) return 0;
    var lists = Array.prototype.slice.call(renderBodyEl.querySelectorAll(".ed-choices"));
    lists.forEach(applyChoicesColumns);
    return lists.length;
  }

  /** 同一帧里的多次触发（拖动时 pointermove 连着来）合并成一次。 */
  var choicesFrame = 0;
  function scheduleChoices() {
    if (choicesFrame) return;
    choicesFrame = window.requestAnimationFrame(function () {
      choicesFrame = 0;
      calibrateChoices();
    });
  }

  // 拖分隔条、拉窗口：渲染栏宽度一变就重排，不等下一次整屏渲染。
  // 只监听宽度变化：列数一变行高会跟着变，跟着高度重算会自己勾自己。
  if (window.ResizeObserver && renderBodyEl) {
    var choicesWidth = renderBodyEl.getBoundingClientRect().width;
    var choicesResize = new window.ResizeObserver(function () {
      var width = renderBodyEl.getBoundingClientRect().width;
      if (Math.abs(width - choicesWidth) < 0.5) return;
      choicesWidth = width;
      scheduleChoices();
    });
    choicesResize.observe(renderBodyEl);
  }
  window.addEventListener("resize", scheduleChoices);
  // 字体晚到会改自然宽度：字号一换，缓存的宽就作废。
  if (document.fonts && document.fonts.ready && document.fonts.ready.then) {
    document.fonts.ready.then(function () {
      invalidateChoicesWidths();
      scheduleChoices();
    }).catch(function () { /* 字体接口失约只影响缓存，不影响判据 */ });
  }

  /** 只换这一题顶部的元数据表：不重排整行、不抢正在编辑的那一格。 */
  function refreshQMeta(index, meta) {
    if (!qMeta) return;
    var item = state.items[index];
    var holder = renderBodyEl && renderBodyEl.children[index];
    if (!item || !holder) return;
    var next = qMeta.render(item, index, parsedOf(item),
                            meta || (metaFor ? metaFor(item, {}) : {}),
                            state.items.length);
    var old = holder.querySelector(".ed-q-meta");
    if (old) holder.replaceChild(next, old);
    else holder.insertBefore(next, holder.firstChild);
  }

  /**
   * 把某一题切成「当前题」，并立刻把选区推给辅助栏。
   * 题块里的【保存】/【删除】落在哪一题，辅助栏那一帧的写库动作就必须认哪一题：
   * 先切题、同步发布，再发令——两条通知按序到达，面板不会拿上一题去写库。
   */
  function activateRow(index) {
    var target = clampValue(Number(index) || 0, 0, Math.max(state.items.length - 1, 0));
    state.active = target;
    syncActiveBits();
    publishSelection();
  }

  /** 元数据就地改过一格：这一题算「有未保存改动」，把话术与草稿一起推给辅助栏。 */
  function markMetaDirty(index) {
    var item = state.items[index];
    if (!item) return;
    item.dirty = true;
    markDirty();
    queueWorklistSave();
    publishSelectionSoon();
  }

  function growTextarea(node) {
    node.style.height = "auto";
    node.style.height = Math.max(node.scrollHeight, 60) + "px";
    if (window.JzoSrcHighlight) window.JzoSrcHighlight.refresh(node);
  }
  /**
   * 行高取三栏较高者：三栏共用一条滚动，短栏余下的高度正是那层极淡底色。
   *
   * 顺序是这件事的全部：文本框必须先长到内容高度，再量行高。
   * 反过来（先量后长）的话，源码栏会在量完之后继续长高一截，
   * 三栏之间的虚线当场错位——老师点一下「源码/卡片」就看见。
   * 所以这里长—量两轮：第一轮让框就位，第二轮按最终高度重新对齐。
   *
   * 量高必须用 getBoundingClientRect 的小数高度：offsetHeight 会把 300.4px 截成 300，
   * 而框框视图里的内容高往往带小数，于是每一行的源码格都比另两栏高出一丝，
   * 虚线一行一行往下飘——这正是「点一下卡片就歪」的真相。
   */
  function alignRows() {
    var max = 0;
    for (var pass = 0; pass < 2; pass += 1) {
      Array.prototype.forEach.call(
        sourceBodyEl.querySelectorAll(".ed-src-area, .ed-box-textarea"), growTextarea);
      max = 0;
      // 原图栏已下架：只对齐源码与渲染两栏。
      var bodies = [sourceBodyEl, renderBodyEl];
      for (var index = 0; index < state.items.length; index += 1) {
        var cells = bodies.map(function (body) { return body.children[index]; });
        // 先清掉上一轮的 minHeight：它只增不减，图片晚到或源码变短会把行一直垫在旧高度上。
        cells.forEach(function (cell) { if (cell) cell.style.minHeight = ""; });
        var rowH = 0;
        cells.forEach(function (cell) {
          if (!cell) return;
          var height = cell.getBoundingClientRect().height;
          if (height > rowH) rowH = height;
        });
        cells.forEach(function (cell) {
          if (cell) cell.style.minHeight = rowH + "px";
        });
        if (index === 0) max = rowH;
      }
    }
    return max;
  }

  function markDirty() {
    state.dirty = state.items.some(function (each) { return each.dirty; });
    if (dirtyEl) {
      dirtyEl.setAttribute("data-dirty", state.dirty ? "true" : "false");
      dirtyEl.textContent = state.dirty ? "有未保存改动" : "未改动";
    }
  }

  function captureFocus() {
    var node = document.activeElement;
    if (!node || !node.getAttribute || node.getAttribute("data-field") == null) return null;
    return {
      index: node.getAttribute("data-index"),
      field: node.getAttribute("data-field"),
      pos: node.getAttribute("data-pos"),
      start: node.selectionStart,
      end: node.selectionEnd
    };
  }

  function restoreFocus(info) {
    if (!info || !sourceBodyEl) return;
    var selector = '[data-field="' + info.field + '"][data-index="' + info.index + '"]';
    if (info.pos != null) selector += '[data-pos="' + info.pos + '"]';
    var node = sourceBodyEl.querySelector(selector);
    if (!node) return;
    node.focus();
    if (info.start != null) {
      try { node.setSelectionRange(info.start, info.end); } catch (error) { /* input 不一定支持 */ }
    }
  }

  function updateStatusbar(elapsed, rowH) {
    var first = state.items[state.active] || state.items[0];
    var pageTotal = Array.isArray(state.pageImages) ? state.pageImages.length : 0;
    var progressText = state.scanBatch
      ? (state.items.length
        ? "第 " + (state.active + 1) + " / " + state.items.length + " 题 · 原卷 " + pageTotal + " 页"
        : "待框选 · 原卷 " + pageTotal + " 页")
      : "第 " + (state.active + 1) + " / " + state.items.length + " 题";
    if (progressEl) {
      progressEl.textContent = progressText;
      progressEl.setAttribute("data-active", String(state.active + 1));
      progressEl.setAttribute("data-total", String(state.items.length));
    }
    if (formatEl) {
      formatEl.setAttribute("data-format", state.format);
      formatEl.textContent = state.format === "boxed" ? "卡片" : "源码";
    }
    setFormatButtons(state.format);
    var errorTotal = 0;
    state.items.forEach(function (item) { errorTotal += Number(item.errorCount || 0); });
    if (metricsEl) {
      metricsEl.textContent = progressText + " · 渲染 " + elapsed + "ms";
      metricsEl.setAttribute("data-render-ms", String(elapsed));
      metricsEl.setAttribute("data-math", String(coreRich.mathCount()));
      metricsEl.setAttribute("data-blocks", String(state.items.length));
      metricsEl.setAttribute("data-errors", String(errorTotal));
      metricsEl.setAttribute("data-question-id", (first && (first.savedId || first.question.id)) || "");
      metricsEl.setAttribute("data-row-h", String(rowH || 0));
      metricsEl.setAttribute("data-pane-w", String(colsEl ? colsEl.clientWidth : 0));
    }
    if (imageNameEl) imageNameEl.textContent = (first && first.dev && first.dev.image_uri) || "未载入";
    markDirty();
    markActiveRow();
    renderPool();
  }

  /**
   * 换了当前题但没重新渲染：只回灌进度与状态位。
   * render-ms 读回上一次实测值——滚一下不许冒充刚渲染过，也不许写成 0。
   */
  function syncActiveBits() {
    var elapsed = Number(metricsEl && metricsEl.getAttribute("data-render-ms"));
    var rowH = Number(metricsEl && metricsEl.getAttribute("data-row-h"));
    updateStatusbar(isNaN(elapsed) ? 0 : elapsed, isNaN(rowH) ? 0 : rowH);
  }

  /**
   * 切进新批次 / 载入新题时把两栏滚回最顶上。
   * renderAll 本身会「原地保住阅读位置」（重排、保存后不回顶），但换批次不是原地刷新：
   * 不清零的话新批次会沿用上一批的 scrollTop，一进来就停在第 18 题。
   */
  function resetScroll() {
    scrollEcho.source = null;
    scrollEcho.render = null;
    [imageBodyEl, sourceBodyEl, renderBodyEl].forEach(function (node) {
      if (node) node.scrollTop = 0;
    });
  }

  function renderAll() {
    if (!root || root.hidden) return;
    // 查重三栏的内容由 ui_dup_compare 独占：整屏重排会把它整块抹掉并重建，
    // 中间渲染区必须保持同一只节点，所以撤销订阅式刷新在这里一律不下手。
    if (state.mode === "compare") return;
    if (!state.items.length && !state.scanBatch) return;
    var focus = captureFocus();
    var scrolls = [sourceBodyEl, renderBodyEl].map(function (node) {
      return node ? node.scrollTop : 0;
    });
    var started = Date.now();
    coreRich.resetMathCount();
    sourceBodyEl.textContent = "";
    renderBodyEl.textContent = "";
    state.items.forEach(function (item, index) {
      sourceBodyEl.appendChild(renderSourceCell(item, index));
      renderBodyEl.appendChild(renderQuestionBlock(item, index));
    });
    if (state.scanBatch && !state.items.length) {
      sourceBodyEl.appendChild(emptyColumnNote(
        "在左侧原卷上拖出一个框，松开鼠标就会生成一道待审新题；题干在这里录入。"));
      renderBodyEl.appendChild(emptyColumnNote(
        "框出的新题会按录入顺序排在最上面。"));
    }
    // 切图台先归位再量行高：量的时候它得在格子里，否则量出来的行高偏小，
    // 归位后格子又长高一截，那一截会再勾一次 ResizeObserver，绕成死循环。
    reanchorCrop();
    // 先把选项列数定下来再量三栏行高：列数会改渲染栏高度，顺序反了虚线当场错位。
    // 整屏重建后必须重判——换批次、换题、改源码都会走到这里。
    calibrateChoices();
    var rowH = alignRows();
    restoreFocus(focus);
    // 清空重建会把滚动线抹回顶部：批量界面里老师的阅读位置必须原地保住
    scrollRestore = true;
    scrollEcho.source = null; scrollEcho.render = null;
    [sourceBodyEl, renderBodyEl].forEach(function (node, position) {
      if (node) node.scrollTop = scrolls[position] || 0;
    });
    window.requestAnimationFrame(function () { scrollRestore = false; });
    updateStatusbar(Date.now() - started, rowH);
  }

  /**
   * 只重建改动那一题的渲染行：源码框继续持有焦点与光标，老师边打字边看到排版结果。
   * 整屏重排留给挂载、格式切换与拖宽——那时焦点本来就不在框里。
   */
  function refreshRow(index) {
    if (!root || root.hidden || state.mode === "compare") return;
    var item = state.items[index];
    if (!item) return;
    var holder = renderBodyEl.children[index];
    if (!holder) {
      scheduleRender();
    } else {
      var started = Date.now();
      // 每敲一个字都会走到这里：重建渲染块、量选项列数、重排三栏行高，
      // 浏览器在这些布局更新里会重算滚动锚点，长高的文本框也会让 scrollTop
      // 被钳到新的最大值。必须先把三栏的阅读位置记下来，做完再原地放回，
      // 期间关掉 syncScroll——否则瞬态 scrollTop 会顺着滚动联动传到另两栏，
      // 变成老师看到的「边打字边上下跳」。
      var scrolls = [sourceBodyEl, renderBodyEl].map(function (node) {
        return node ? node.scrollTop : 0;
      });
      scrollRestore = true;
      scrollEcho.source = null; scrollEcho.render = null;
      var block = renderQuestionBlock(item, index);
      renderBodyEl.replaceChild(block, holder);
      // 只重建了这道题，也要重判它的选项：内容一改自然宽度就变，列数跟着改。
      // 同样先定列数再量行高，否则这道题的渲染栏会比另一栏高一截。
      calibrateChoices();
      var rowH = alignRows();
      [sourceBodyEl, renderBodyEl].forEach(function (node, position) {
        if (node) node.scrollTop = scrolls[position] || 0;
      });
      window.requestAnimationFrame(function () { scrollRestore = false; });
      updateStatusbar(Date.now() - started, rowH);
    }
    publishSelectionSoon();
    queueWorklistSave();
  }

  function scheduleRender() {
    window.clearTimeout(renderTimer);
    renderTimer = window.setTimeout(renderAll, RENDER_DEBOUNCE_MS);
  }

  /** 把回填后的源码写回中栏：源码改 textarea 的值并把光标停在段末，卡片整格重建（框本就从源码拆出来）。 */
  function writeBackSourceText(item, index, field) {
    var area = state.format === "boxed" ? null
      : sourceBodyEl.querySelector('.ed-src-area[data-index="' + index + '"]');
    if (!area) {
      renderAll();
      return;
    }
    area.value = item.source;
    growTextarea(area);
    var range = fieldRanges(item.source)[field === "solution" ? "solution" : field === "answer" ? "answer" : "stem"];
    if (range && document.activeElement === area) {
      // 光标停在改写段末尾：老师接着看结果，不必自己找位置
      area.setSelectionRange(range.end, range.end);
    }
  }

  /** 渲染栏原地改字后同步源码栏那一格；不整屏重排，不抢渲染栏编辑器焦点。 */
  function refreshSourceCell(index) {
    var item = state.items[index];
    var holder = sourceBodyEl && sourceBodyEl.children[index];
    if (!item || !holder) return;
    var next = renderSourceCell(item, index);
    sourceBodyEl.replaceChild(next, holder);
    if (state.format !== "boxed" && next.querySelector) {
      var area = next.querySelector(".ed-src-area");
      if (area) growTextarea(area);
    }
  }

  /** 单击渲染栏公式：聚焦源码栏并定位/选中对应公式源码；卡片格式定位到对应字段框。 */
  function focusSourceAt(index, info) {
    var item = state.items[index];
    if (!item || !info) return false;
    activateRow(index);
    if (state.format !== "boxed") {
      var area = sourceBodyEl && sourceBodyEl.querySelector
        ? sourceBodyEl.querySelector('.ed-src-area[data-index="' + index + '"]') : null;
      if (!area) return false;
      var start = Math.max(0, Number(info.start) || 0);
      var end = Math.max(start, Number(info.end) || start);
      try {
        area.focus();
        area.setSelectionRange(start, end);
      } catch (error) { /* 旧环境不支持选区时不阻塞聚焦 */ }
      var before = String(area.value || "").slice(0, start);
      var lineIndex = before.split("\n").length - 1;
      var lineHeight = 18;
      try {
        var computed = window.getComputedStyle ? window.getComputedStyle(area) : null;
        var parsed = computed ? parseFloat(computed.lineHeight) : NaN;
        if (isFinite(parsed) && parsed > 0) lineHeight = parsed;
      } catch (error) { /* 用兜底行高 */ }
      var cell = area.closest ? area.closest(".ed-src-cell") : null;
      var base = cell && cell.offsetTop ? cell.offsetTop : 0;
      var local = area.offsetTop || 0;
      var pane = sourceBodyEl;
      var target = base + local + lineIndex * lineHeight - (pane.clientHeight || 0) / 3;
      var max = Math.max(0, (pane.scrollHeight || 0) - (pane.clientHeight || 0));
      pane.scrollTop = Math.max(0, Math.min(target, max));
      return true;
    }
    var field = info.field === "analysis" ? "analysis" : info.field;
    var selector = '.ed-box-area[data-index="' + index + '"][data-field="' + field + '"]';
    if (info.field === "choice") selector += '[data-pos="' + String(info.pos) + '"]';
    var node = sourceBodyEl && sourceBodyEl.querySelector
      ? sourceBodyEl.querySelector(selector) : null;
    if (!node) return false;
    var token = String(info.token || "");
    var at = token ? String(node.value || "").indexOf(token) : -1;
    if (at < 0) at = String(node.value || "").length;
    try {
      node.focus();
      node.setSelectionRange(at, at + (token ? token.length : 0));
    } catch (error) { /* 聚焦已足够定位 */ }
    if (node.scrollIntoView) {
      try { node.scrollIntoView({ block: "center" }); } catch (error) { node.scrollIntoView(); }
    }
    return true;
  }

  /** 渲染栏原地编辑把新源码写回当前题；输入时只同步源码栏，失焦后再重渲染归一。 */
  function applyRenderSource(index, nextSource, options) {
    var item = state.items[index];
    if (!item || item.source === nextSource) return;
    item.source = nextSource;
    item.parsed = null;
    item.dirty = true;
    refreshSourceCell(index);
    if (options && options.render === false) {
      markDirty();
      queueWorklistSave();
      publishSelectionSoon();
      return;
    }
    refreshRow(index);
  }

  /**
   * 辅助栏点了【采用】或第三层改了答案/解析才有这条通知。只替换对应段的正文，
   * 目标题认不出来、段找不到、内容超长都如实拒绝——绝不用半截改写覆盖老师的源码。
   */
  function applyAiPatch(payload) {
    var raw = payload && payload.raw ? payload.raw : payload;
    var field = raw && (raw.field === "solution" || raw.field === "stem" || raw.field === "answer") ? raw.field : "";
    var value = String((raw && raw.value) || "");
    if (!field || !value.trim()) {
      toast("AI 回填缺字段或内容为空，源码没动", "error");
      return false;
    }
    var item = state.items[state.active];
    if (!item) {
      toast("画布当前没有题目可回填", "error");
      return false;
    }
    var wanted = keyFromPatchId(raw.id);
    if (wanted && wanted !== String(item.key).replace(/[^A-Za-z0-9_-]/g, "-")) {
      toast("AI 回填的目标不是当前题，源码没动", "error");
      return false;
    }
    var outcome = replaceField(item.source, field, value);
    if (!outcome.ok) {
      toast(outcome.message, "error");
      return false;
    }
    item.source = outcome.text;
    item.dirty = true;
    markDirty();
    writeBackSourceText(item, state.active, field);
    refreshRow(state.active);
    toast("已回填" + fieldLabel(field) + "，还没保存", "ok");
    return true;
  }

  // ---------- 批量滚动：滚到哪一题，当前题就跟到哪一题 ----------
  /**
   * 只认正在编辑的那一格：源码框（textarea）、卡片框（input）与题块里的元数据控件
   * （input / select / 知识点搜索）都算——手还停在那一题上，滚动就不许把当前题抢走。
   */
  function editingRowIndex() {
    var node = document.activeElement;
    if (!node || !node.getAttribute) return -1;
    var editing = node.tagName === "TEXTAREA" || node.tagName === "INPUT"
      || node.tagName === "SELECT";
    var cell = node.closest ? node.closest(".ed-q-meta") : null;
    if (!editing && !cell) return -1;
    var holder = cell || node.closest("[data-index]");
    if (!holder) return -1;
    var raw = holder.getAttribute("data-index");
    if (raw == null) return -1;
    var index = Number(raw);
    return isNaN(index) || index < 0 ? -1 : index;
  }

  /** 当前题 = 视口里露出最多的那一行：只按「顶边越过滚动线」会在滚到底时漏掉最后一题。 */
  function activeFromScroll(top) {
    var body = renderBodyEl || sourceBodyEl || imageBodyEl;
    if (!body) return state.active;
    var bottom = top + Math.max(body.clientHeight || 0, 1);
    var best = state.active;
    var bestArea = -1;
    for (var position = 0; position < body.children.length; position += 1) {
      var cell = body.children[position];
      var visible = Math.min(cell.offsetTop + cell.offsetHeight, bottom) - Math.max(cell.offsetTop, top);
      if (visible > bestArea) {
        bestArea = visible;
        best = position;
      }
    }
    return clampValue(best, 0, Math.max(state.items.length - 1, 0));
  }

  /** 两栏同时高亮当前题：状态不只靠颜色（AGENTS §6），顶部进度条与栏内高亮一起说明。 */
  function markActiveRow() {
    [sourceBodyEl, renderBodyEl].forEach(function (body) {
      if (!body) return;
      Array.prototype.forEach.call(body.children, function (cell, index) {
        if (!cell.classList) return;
        cell.classList.toggle("is-active", index === state.active);
      });
    });
  }

  function jumpTo(index) {
    var target = clampValue(Number(index) || 0, 0, Math.max(state.items.length - 1, 0));
    state.active = target;
    [sourceBodyEl, renderBodyEl].forEach(function (body) {
      var cell = body && body.children[target];
      if (body && cell) body.scrollTop = Math.max(cell.offsetTop - 12, 0);
    });
    syncActiveBits();
    // 切题也重判一次：列数只跟栏宽与内容有关，换题不该沿用上一题的结论。
    scheduleChoices();
    publishSelectionSoon();
    queueWorklistSave();
  }

  function followActive(from) {
    if (!state.items.length || editingRowIndex() >= 0) return;
    var next = activeFromScroll(from ? from.scrollTop : 0);
    if (next === state.active) return;
    state.active = next;
    syncActiveBits();
    publishSelectionSoon();
    queueWorklistSave();
  }

  function scrollRoom(node) {
    return node ? Math.max(0, node.scrollHeight - node.clientHeight) : 0;
  }

  /**
   * 源码栏与渲染栏双向联动：滚哪一栏，另一栏按滚动进度跟随。
   *
   * 行高由 alignRows 逐行拉平，多数时候两栏总高一致，比例就是 1:1；
   * 图片晚到等导致总高仍有差值时，按 scrollTop / 可滚高度 换算，末行不会一边到底
   * 一边还差一截。程序写入的目标值先记进 scrollEcho：对面回弹的 scroll 事件
   * 认出自己人后直接吃掉，绝不反向再写回来，避免抖动与死循环。
   */
  function syncScroll(from) {
    if (scrollRestore) return;
    var key = from === sourceBodyEl ? "source" : (from === renderBodyEl ? "render" : "");
    if (!key) return;
    var expected = scrollEcho[key];
    if (expected != null) {
      scrollEcho[key] = null;
      if (Math.abs(from.scrollTop - expected) <= 1) return;   // 自己刚写下的回声
    }
    followActive(from);
    var other = key === "source" ? renderBodyEl : sourceBodyEl;
    if (!other) return;
    var fromRoom = scrollRoom(from);
    var otherRoom = scrollRoom(other);
    var target = fromRoom > 0
      ? Math.round(from.scrollTop / fromRoom * otherRoom)
      : 0;
    if (Math.abs(other.scrollTop - target) <= 1) return;   // 已经对齐，不写空动作
    scrollEcho[key === "source" ? "render" : "source"] = target;
    other.scrollTop = target;
  }

    inlineEdit = global.JzoEditorRenderEdit ? global.JzoEditorRenderEdit.create({
      el: el,
      document: global.document,
      window: global,
      renderBodyEl: renderBodyEl,
      state: state,
      getItem: function (index) { return state.items[index]; },
      parseExamSource: parseExamSource,
      replaceField: replaceField,
      fieldRanges: fieldRanges,
      focusSourceAt: focusSourceAt,
      applySource: applyRenderSource,
      refreshRow: refreshRow,
      toast: toast,
      optionKeys: OPTION_KEYS,
      isActive: function () {
        return Boolean(root && !root.hidden && state.mode !== "compare");
      }
    }) : null;
    if (inlineEdit) inlineEdit.bind();

    watchAsyncImages();
    return {
      activeFromScroll: activeFromScroll,
      alignRows: alignRows,
      activateRow: activateRow,
      applyAiPatch: applyAiPatch,
      boxFieldCell: boxFieldCell,
      boxedBlockReason: boxedBlockReason,
      boxesToQuestion: boxesToQuestion,
      calibrateChoices: calibrateChoices,
      captureFocus: captureFocus,
      choiceColumns: choiceColumns,
      editingRowIndex: editingRowIndex,
      followActive: followActive,
      growTextarea: growTextarea,
      itemImage: itemImage,
      jumpTo: jumpTo,
      markActiveRow: markActiveRow,
      markDirty: markDirty,
      markMetaDirty: markMetaDirty,
      onBoxInput: onBoxInput,
      onSourceInput: onSourceInput,
      parsedOf: parsedOf,
      refreshQMeta: refreshQMeta,
      refreshRow: refreshRow,
      refreshSourceCell: refreshSourceCell,
      renderAll: renderAll,
      renderBoxedCell: renderBoxedCell,
      renderImageCell: renderImageCell,
      renderQuestionBlock: renderQuestionBlock,
      renderSourceCell: renderSourceCell,
      resetScroll: resetScroll,
      restoreFocus: restoreFocus,
      scheduleRender: scheduleRender,
      syncActiveBits: syncActiveBits,
      syncScroll: syncScroll,
      updateStatusbar: updateStatusbar,
      writeBackSourceText: writeBackSourceText,
    };
  }

  global.JzoEditorColumns = { create: create };
})(window);
