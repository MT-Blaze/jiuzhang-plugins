/**
 * ui_columns.js —— 录题工作台的源码/渲染两栏与题块渲染（单文件不超过 1000 行）。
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
    var amberReasons = deps.amberReasons;
    var metaFor = deps.metaFor;
    // 配图浮动工具条（可整块下架）：没交就不装饰，读图与渲染一切照旧。
    var imageTools = deps.imageTools || null;
    // 每题源码卡片首行的题号与操作按钮（可整块下架）：没加载就不画按钮。
    // 有 AI 入口时才画 AI识题 / 截图解析 / AI解析 三钮（沿用旧的 onAiIdentify 接线判定）。
    var cardTools = global.JzoCardTools ? global.JzoCardTools.create({
      el: el, showAi: typeof deps.onAiIdentify === "function"
    }) : null;
    var state = coreState.state;
    var toast = deps.toast;
    var colsEl = deps.dom.colsEl;
    var dirtyEl = deps.dom.dirtyEl;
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
      imageUri: imageUri,
      el: el,
      toast: toast,
      openCrop: openCrop,
      imageBodyEl: imageBodyEl,
      // 失败显性化（可整块下架）：原卷页徽标由组合根交进来，没交就不画。
      renderPageFailure: deps.renderPageFailure || null,
    });
    var emptyColumnNote = scan.emptyColumnNote;
    var itemImage = scan.itemImage;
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
      // 未入池的新草稿点【保存】：在画布这一帧先存进待审池。
      onSaveDraft: deps.onSaveDraft,
    }) : null;
    // 答案与解析各自成块：标题文案与「空块不画」的判据都收在 ui_answer_blocks.js 一处。
    var answerBlocks = global.JzoAnswerBlocks.create({
      el: el, appendBody: appendBody, appendRich: appendRich,
      // 内联小问切行的唯一实现收在 core_rich（与题干 .ed-subitem 同一族规则）。
      splitSubitems: coreRich && coreRich.splitInlineSubitems
    });
    // 渲染栏原地编辑（题干/选项/答案/解析）：点哪段就改哪段源码，输入自动重渲染。
    var inlineEdit = null;
    // 源码栏四块编辑层：隐藏环境标签，仍回写完整 item.source。
    var srcFields = global.JzoEditorSrcFields ? global.JzoEditorSrcFields.create({
      el: el, document: deps.document || global.document, parseExamSource: parseExamSource,
      optionKeys: OPTION_KEYS, toast: toast,
      examSource: deps.examSource,
      typeFor: function (item) { return typeForItem(item); },
      commitField: function (index, nextSource, options) {
        var item = state.items[index];
        if (!item || item.source === nextSource) return;
        item.source = nextSource; item.parsed = null; item.dirty = true;
        if (options && options.structure) refreshSourceCell(index);
        refreshRow(index);
      },
      growTextarea: function (node) { growTextarea(node); },
      refreshHighlight: function (node) { if (global.JzoSrcHighlight) global.JzoSrcHighlight.refresh(node); }
    }) : null;

  var renderTimer = 0;
  var scrollRestore = false; var alignFrame = 0;
  var scrollEcho = { source: null, render: null };
  var scrollPending = null;

  function holdScroll() {
    var scrolls = [sourceBodyEl, renderBodyEl].map(function (node) { return node ? node.scrollTop : 0; });
    scrollRestore = true;
    scrollPending = null;
    scrollEcho.source = null; scrollEcho.render = null;
    return scrolls;
  }

  function releaseScroll(scrolls) {
    [sourceBodyEl, renderBodyEl].forEach(function (node, position) {
      if (node) node.scrollTop = scrolls[position] || 0;
    });
    window.requestAnimationFrame(function () {
      scrollRestore = false;
      var pending = scrollPending;
      scrollPending = null;
      if (pending === "source") syncScroll(sourceBodyEl);
      else if (pending === "render") syncScroll(renderBodyEl);
    });
  }

  // ---------- 三栏渲染 ----------

  /**
   * 题图异步解码：落地后这一行会把下面整栏顶歪，错开一行；load 不冒泡，只能捕获，一帧合并一次。
   * 重建渲染块后每敲一个字都会重新触发一次 load：alignRows 期间的瞬态缩高会把
   * 最后一题贴底的 scrollTop 钳走，所以这里和 refreshRow 一样先记位、排完放回。
   */
  function alignSoon() {
    if (!alignFrame) alignFrame = window.requestAnimationFrame(function () {
      alignFrame = 0;
      if (!root || root.hidden || state.mode === "compare") return;
      var scrolls = holdScroll();
      alignRows();
      releaseScroll(scrolls);
    });
  }

  function watchAsyncImages() {
    [imageBodyEl, sourceBodyEl, renderBodyEl].forEach(function (body) {
      if (body) ["load", "error"].forEach(function (type) { body.addEventListener(type, alignSoon, true); });
    });
  }

  /** 题号文本：与渲染栏题头胶囊同源（qMeta.questionLabel）；qMeta 没加载时按同一口径兜底。 */
  function questionLabel(item, index) {
    if (qMeta && typeof qMeta.questionLabel === "function") return qMeta.questionLabel(item, index);
    var meta = metaFor ? (metaFor(item, {}) || {}) : {};
    var no = String(meta.question_no == null ? "" : meta.question_no).trim();
    return "第 " + (no || String(Number(index) + 1)) + " 题";
  }

  /** 元数据改了题号 / 重排后，源码卡片左上的题号与按钮索引跟着刷新。 */
  function syncSourceCardNumber(index) {
    var item = state.items[index];
    var cell = sourceBodyEl && sourceBodyEl.children ? sourceBodyEl.children[index] : null;
    if (!item || !cell || !cell.querySelector) return;
    var no = cell.querySelector(".ed-src-card-no");
    if (no) no.textContent = questionLabel(item, index);
    var buttons = cell.querySelectorAll ? cell.querySelectorAll(".ed-src-card-btn") : [];
    Array.prototype.forEach.call(buttons, function (button) {
      button.setAttribute("data-index", String(index));
    });
  }

  /** 源码：四块可编辑字段（题干/选项/答案/解析），底层仍持有完整 exam-zh 源码。 */
  function renderSourceCell(item, index) {
    var cell = el("div", "ed-src-cell");
    cell.setAttribute("data-index", String(index));
    // 源码卡片首行：题号 + 操作按钮；索引写在按钮上，滚动/重排都不脱离本卡。
    if (cardTools) cell.appendChild(cardTools.render(index, questionLabel(item, index)));
    if (srcFields) { srcFields.render(cell, item, index); return cell; }
    var area = document.createElement("textarea");
    area.className = "ed-src-area";
    area.setAttribute("aria-label", "第 " + (index + 1) + " 题 LaTeX 源码");
    area.setAttribute("spellcheck", "false");
    area.setAttribute("data-index", String(index)); area.setAttribute("data-field", "source");
    area.value = item.source;
    area.addEventListener("input", function () { onSourceInput(index, area.value); });
    cell.appendChild(area);
    return cell;
  }

  function onSourceInput(index, value) {
    var item = state.items[index];
    if (!item || item.source === value) return;
    item.source = value;
    item.parsed = null;
    item.dirty = true;
    var holder = sourceBodyEl && sourceBodyEl.children ? sourceBodyEl.children[index] : null;
    if (srcFields && holder && holder.querySelector && holder.querySelector(".ed-src-fields"))
      srcFields.sync(holder, item, index);
    refreshRow(index);
  }

  function parsedOf(item) {
    if (!item.parsed) item.parsed = parseExamSource(item.source);
    return item.parsed;
  }

  /** 题型只认渲染栏题头那份元数据（metaFor）；没有 metaFor 的旧替身按源码解析结果兜底。 */
  function typeForItem(item) {
    if (typeof metaFor === "function") {
      var meta = metaFor(item, {}) || {};
      return String(meta.type || "").trim();
    }
    var parsed = item ? parsedOf(item) : null;
    return parsed && parsed.type ? String(parsed.type) : "";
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
    // 自动切题已关闭：旧数据即使带旧缺图标记也不再显示黄条。
    if (parsed.errors.length) {
      block.appendChild(el("p", "ed-opt-img", "源码尚未认全：" + parsed.errors.join("；")));
    }
    // 自动切题已彻底关闭：整题对照图一律不再显示；正文内嵌配图仍按原位渲染。
    var images = (item.question && Array.isArray(item.question.images)) ? item.question.images : [];
    // 连续序号只作渲染栏视觉前缀（CSS 伪元素画在题干第一个字之前），不写进源码/复制文本。
    var seq = String(index + 1) + ". ";
    block.setAttribute("data-seq", seq);
    var stem = el("div", "ed-q-stem");
    stem.setAttribute("contenteditable", "true");
    stem.setAttribute("data-ed-field", "stem");
    stem.setAttribute("spellcheck", "false");
    stem.setAttribute("data-seq", seq);
    // 题干按换行切块、小问（行首 (1) （1） ⑴ 1.）单独起块：与查重对比共用 appendBody 一份口径。
    appendBody(stem, displayStem(
      parsed.stem || item.source,
      parsed.type || (parsed.hasChoices ? "single_choice" : "")));
    if (stem.firstChild && stem.firstChild.nodeType === 1) {
      stem.firstChild.setAttribute("data-seq", seq);
    }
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
        // 选项图以当前源码为准：源码选项里的 ![](uri) 映射回图片 id 后再取图。
        // item.question 是保存/回填时才同步的旧模型——老师刚把图片地址从选项剪贴到
        // 题干（item.source 已变、parsed 已重算）时，旧 options[*].image_ids 还留着这张图，
        // 若继续无脑按 image_ids 画，题干和原选项下方就会同时出现同一张图。
        var optionDoc = ((item.question && item.question.options) || [])[position] || {};
        var optionIds = Array.isArray(optionDoc.image_ids) ? optionDoc.image_ids : [];
        var imagesById = {};
        images.forEach(function (image) {
          if (image && image.id != null) imagesById[String(image.id)] = image;
        });
        var parsedContent = String(content || "");
        var activeIds = [];
        parsedContent.replace(/!\[[^\]]*\]\(\s*([^)]*?)\s*\)/g, function (whole, uri) {
          var wanted = String(uri || "").trim();
          for (var candidateIndex = 0; candidateIndex < images.length; candidateIndex += 1) {
            var candidate = images[candidateIndex];
            if (!candidate || candidate.id == null) continue;
            if (imageUri(candidate) === wanted && wanted) {
              var id = String(candidate.id);
              if (activeIds.indexOf(id) < 0) activeIds.push(id);
              break;
            }
          }
          return whole;
        });
        // 无地址的旧识别图（没有可渲染 uri）仍按标号兜底；源码里删掉/挪走的真图不许复活。
        optionIds.forEach(function (imageId) {
          var id = String(imageId);
          if (activeIds.indexOf(id) >= 0) return;
          if (!imageUri(imagesById[id])) activeIds.push(id);
        });
        var optionUris = activeIds.map(function (imageId) {
          return imageUri(imagesById[String(imageId)]);
        }).filter(Boolean);
        // 源码（buildExamSource）已把选项图地址写进 \item；同一个地址已由 activeIds 画，
        // 正文里这份不要再画一遍，也保住选项图原有的浮动工具条。
        var displayContent = parsedContent;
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
        activeIds.forEach(function (imageId) {
          var image = imagesById[String(imageId)];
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
    syncSourceCardNumber(index);
  }

  /** 把某一题切成「当前题」，并立刻把选区推给辅助栏。 */
  function activateRow(index) {
    var target = clampValue(Number(index) || 0, 0, Math.max(state.items.length - 1, 0));
    state.active = target;
    syncActiveBits();
    publishSelection();
  }

  /**
   * 删除还没入池的新草稿（空题位 / AI 新建未落池）：只从画布移除，不调池子接口。
   * 辅助栏二次确认后经 editor.batch_review(delete_local) 发令回来；按 index+key 双认，
   * 已在待审池里的题一律不接（必须走 pending.delete，服务端才是事实来源）。
   */
  function removeLocalItem(payload) {
    var body = payload || {};
    var items = state.items || [];
    var index = Number(body.index);
    var key = String(body.key || "");
    if (!isFinite(index) || index < 0 || index >= items.length) index = -1;
    if (index >= 0 && key && String((items[index] && items[index].key) || "") !== key) index = -1;
    if (index < 0 && key) {
      for (var pos = 0; pos < items.length; pos += 1) {
        if (String((items[pos] && items[pos].key) || "") === key) { index = pos; break; }
      }
    }
    if (index < 0 || !items[index]) return false;
    if (items[index].pendingId) return false;
    items.splice(index, 1);
    if (state.active > index) state.active -= 1;
    if (state.active >= items.length) state.active = Math.max(0, items.length - 1);
    renderAll();
    publishSelection();
    queueWorklistSave();
    return true;
  }

  /** 元数据就地改过一格：这一题算「有未保存改动」，把话术与草稿一起推给辅助栏。 */
  function markMetaDirty(index) {
    var item = state.items[index];
    if (!item) return;
    item.dirty = true;
    markDirty();
    syncSourceCardNumber(index);
    queueWorklistSave();
    publishSelectionSoon();
    // 题型改了就同步左栏「选项」块显隐；块数变了行高也要重排。
    if (refreshSourceType(index)) {
      var scrolls = holdScroll();
      alignRows();
      releaseScroll(scrolls);
    }
  }

  /** 把某一题最新的题型同步到源码栏：需要显隐变化时返回 true。 */
  function refreshSourceType(index) {
    var item = state.items[index];
    var cell = sourceBodyEl && sourceBodyEl.children ? sourceBodyEl.children[index] : null;
    if (!item || !cell || !srcFields) return false;
    return Boolean(srcFields.applyType(cell, item, index));
  }

  function growTextarea(node) {
    var blank = String(node.value == null ? "" : node.value).trim() === "";
    var hasEmptyMin = Boolean(node.getAttribute && node.getAttribute("data-empty-h") != null);
    if (hasEmptyMin) {
      if (blank) node.setAttribute("data-empty", "true");
      else if (node.removeAttribute) node.removeAttribute("data-empty");
    }
    var min = Number(node.getAttribute && node.getAttribute("data-min-h")) || 60;
    if (blank && hasEmptyMin) {
      var emptyMin = Number(node.getAttribute("data-empty-h"));
      if (isFinite(emptyMin) && emptyMin > 0) min = emptyMin;
    }
    node.style.height = "auto";
    node.style.height = Math.max(node.scrollHeight, min) + "px";
    if (window.JzoSrcHighlight) window.JzoSrcHighlight.refresh(node);
  }
  /** 行高取两栏较高者：文本框先长到内容高度，再量行高并两轮对齐。 */
  function alignRows() {
    // 逐行清 minHeight / 折文本框再量高会把整栏总高瞬时压短，贴底的 scrollTop
    // 会被浏览器钳走且不回弹；无论谁调这里都先记位、排完放回，不只靠外层自觉。
    var scrolls = holdScroll(); var max = 0;
    for (var pass = 0; pass < 2; pass += 1) {
      Array.prototype.forEach.call(
        sourceBodyEl.querySelectorAll(".ed-src-area"), growTextarea);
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
    releaseScroll(scrolls);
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
    if (info.start != null) try { node.setSelectionRange(info.start, info.end); } catch (error) { /* input 不一定支持 */ }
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
    var scrolls = holdScroll();
    var started = Date.now();
    coreRich.resetMathCount();
    sourceBodyEl.textContent = ""; renderBodyEl.textContent = "";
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
    releaseScroll(scrolls);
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
      var scrolls = holdScroll();
      var block = renderQuestionBlock(item, index);
      renderBodyEl.replaceChild(block, holder);
      // 元数据（题型/题号）或源码变了：同步源码栏「选项」块显隐与题号，再量行高。
      refreshSourceType(index);
      syncSourceCardNumber(index);
      // 只重建了这道题，也要重判它的选项：内容一改自然宽度就变，列数跟着改。
      // 同样先定列数再量行高，否则这道题的渲染栏会比另一栏高一截。
      calibrateChoices();
      var rowH = alignRows();
      releaseScroll(scrolls);
      updateStatusbar(Date.now() - started, rowH);
    }
    publishSelectionSoon();
    queueWorklistSave();
  }

  function scheduleRender() {
    window.clearTimeout(renderTimer);
    renderTimer = window.setTimeout(renderAll, RENDER_DEBOUNCE_MS);
  }

  /** 把回填后的源码写回中栏：四块同步，并把光标停在对应字段末尾。 */
  function writeBackSourceText(item, index, field) {
    var cell = sourceBodyEl && sourceBodyEl.children ? sourceBodyEl.children[index] : null;
    if (srcFields && cell && cell.querySelector && cell.querySelector(".ed-src-fields")) {
      srcFields.writeBack(cell, item, index, field); return;
    }
    var area = sourceBodyEl.querySelector('.ed-src-area[data-index="' + index + '"]');
    if (!area) {
      renderAll();
      return;
    }
    area.value = item.source;
    growTextarea(area);
    var range = fieldRanges(item.source)[field === "solution" ? "solution" : field === "answer" ? "answer" : "stem"];
    // 光标停在改写段末尾：老师接着看结果，不必自己找位置
    if (range && document.activeElement === area) area.setSelectionRange(range.end, range.end);
  }

  /** 渲染栏原地改字后同步源码栏那一格；不整屏重排，不抢渲染栏编辑器焦点。 */
  function refreshSourceCell(index) {
    var item = state.items[index];
    var holder = sourceBodyEl && sourceBodyEl.children[index];
    if (!item || !holder) return;
    syncSourceCardNumber(index);
    // 渲染栏每敲一个字/加删一行都会走到这里：新格没有对齐行高（minHeight），
    // 整格换掉还会让总高瞬时塌缩把两栏 scrollTop 钳走。先原地改值，排完统一放回。
    var scrolls = holdScroll();
    if (holder.querySelector) {
      if (srcFields && holder.querySelector(".ed-src-fields")) {
        srcFields.sync(holder, item, index); alignRows(); releaseScroll(scrolls); return;
      }
      var area = holder.querySelector(".ed-src-area");
      if (area) {
        area.value = item.source; growTextarea(area); alignRows(); releaseScroll(scrolls); return;
      }
    }
    var next = renderSourceCell(item, index);
    sourceBodyEl.replaceChild(next, holder);
    var fresh = next.querySelector && next.querySelector(".ed-src-area");
    if (fresh) growTextarea(fresh);
    alignRows();
    releaseScroll(scrolls);
  }

  /** 单击渲染栏公式：聚焦源码栏对应字段并定位/选中对应公式源码。 */
  function focusSourceAt(index, info) {
    var item = state.items[index];
    if (!item || !info) return false;
    activateRow(index);
    var cell = sourceBodyEl && sourceBodyEl.children ? sourceBodyEl.children[index] : null;
    var area = null, start = Math.max(0, Number(info.start) || 0);
    var end = Math.max(start, Number(info.end) || start);
    if (srcFields && cell && cell.querySelector && cell.querySelector(".ed-src-fields")) {
      var hit = srcFields.focus(cell, item, index, info);
      if (!hit) return false;
      area = hit.node; start = hit.start; end = hit.end;
    } else {
      area = sourceBodyEl && sourceBodyEl.querySelector
        ? sourceBodyEl.querySelector('.ed-src-area[data-index="' + index + '"]') : null;
      if (!area) return false;
      try { area.focus(); area.setSelectionRange(start, end); }
      catch (error) { /* 旧环境不支持选区时不阻塞聚焦 */ }
    }
    var before = String(area.value || "").slice(0, start);
    var lineIndex = before.split("\n").length - 1;
    var lineHeight = 18;
    try {
      var computed = window.getComputedStyle ? window.getComputedStyle(area) : null;
      var parsed = computed ? parseFloat(computed.lineHeight) : NaN;
      if (isFinite(parsed) && parsed > 0) lineHeight = parsed;
    } catch (error) { /* 用兜底行高 */ }
    var scrollCell = area.closest ? area.closest(".ed-src-cell") : null;
    var base = scrollCell && scrollCell.offsetTop ? scrollCell.offsetTop : 0;
    var local = area.offsetTop || 0;
    var pane = sourceBodyEl;
    var target = base + local + lineIndex * lineHeight - (pane.clientHeight || 0) / 3;
    var max = Math.max(0, (pane.scrollHeight || 0) - (pane.clientHeight || 0));
    pane.scrollTop = Math.max(0, Math.min(target, max));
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
    var key = from === sourceBodyEl ? "source" : (from === renderBodyEl ? "render" : "");
    if (!key) return;
    if (scrollRestore) {
      // 守卫只拦瞬态回声；真实滚动记下来，守卫解除那一帧补联动。
      scrollPending = key;
      return;
    }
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
      calibrateChoices: calibrateChoices,
      captureFocus: captureFocus,
      choiceColumns: choiceColumns,
      editingRowIndex: editingRowIndex,
      focusSourceAt: focusSourceAt,
      followActive: followActive,
      growTextarea: growTextarea,
      itemImage: itemImage,
      jumpTo: jumpTo,
      markActiveRow: markActiveRow,
      markDirty: markDirty,
      markMetaDirty: markMetaDirty,
      onSourceInput: onSourceInput,
      parsedOf: parsedOf,
      refreshQMeta: refreshQMeta,
      refreshRow: refreshRow,
      refreshSourceCell: refreshSourceCell,
      removeLocalItem: removeLocalItem,
      renderAll: renderAll,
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
