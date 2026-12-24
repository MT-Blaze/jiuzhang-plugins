/**
 * ui_ai_copilot.js —— 终极军令 任务一/任务三：API 配置中心 + 单题/批量 AI 识别。
 *
 * 一块可整块下架的 AI 能力：删掉本文件、index.html 里的一行 <script>、API 配置视图段
 * 与覆盖确认弹窗、辅助栏两颗入口、ai_copilot.css，工作台即回到「只有录题与审核」的原样。
 *
 * 分工：
 *   辅助栏（sidebar.right）只放两颗入口——顶部【API 配置】与底部【批量 AI 识别全卷】；
 *   画布（stage.center）才拿得到题图、渲染行与双栏空间，配置视图与逐题动作全在这一帧。
 * 两帧之间只走既有主题 editor.batch_review（action: ai_config / ai_batch），不新增总线主题。
 *
 * 铁律：插件不碰 Key 原文的存取、不联网、不落本地存储；一律经宿主 ai.* 通道，
 * 回读只有掩码。API 出错只亮红点 + 底部【报错诊断】，绝不弹窗打断老师。
 */
(function (global) {
  "use strict";
  function create(deps) {
    var bindSwitcher = deps.bindSwitcher, setSwitcher = deps.setSwitcher;
    var coreState = deps.coreState;
    var state = coreState.state;
    var dom = deps.dom;
    var el = deps.el;
    var hostCall = deps.hostCall;
    var dock = deps.dock;
    var dockWarn = deps.dockWarn;
    var errorDetail = deps.errorDetail;
    var toast = deps.toast;
    var publish = deps.publish;
    var openModal = deps.openModal, closeModal = deps.closeModal;
    var openView = deps.openView, closeView = deps.closeView;
    var itemImage = deps.itemImage;
    var parsedOf = deps.parsedOf;
    var documentFor = deps.documentFor;
    var metaFor = deps.metaFor;
    var markDirty = deps.markDirty;
    var refreshRow = deps.refreshRow;
    var writeBackSourceText = deps.writeBackSourceText;
    var mergeStemSource = deps.mergeStemSource;
    var mergeSolutionSource = deps.mergeSolutionSource;
    var writeMeta = deps.writeMeta;
    var refreshQMeta = deps.refreshQMeta;
    // 元数据候选/写回的纯函数住在兄弟文件；旧测试只加载本文件时自动跳过。
    var aiMeta = global.JzoEditorAiMeta || null;
    // 宿主中继把识别请求放宽到 125 秒，插件这侧必须比它更耐心。
    var AI_TIMEOUT_MS = 135000;
    // 旧测试/精简接线可能不带 TYPE_VALUES，这里留同一份契约白名单兜底。
    var TYPE_VALUES = (coreState && Array.isArray(coreState.TYPE_VALUES))
      ? coreState.TYPE_VALUES
      : ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"];
    // 来源标记落在插件自己的反向域名扩展键下（与后端 answer_extract 同源）。
    var EDITOR_NS = "org.jiuzhang.editor";
    var CONFIG_TIMEOUT_MS = 60000;
    // 与后端 ai_center.TASKS 同口径：tikz 座位没有 resolve_task 调用点，已下线。
    var FALLBACK_TASKS = [
      { key: "ocr", label: "视觉识别(OCR)" },
      { key: "solve", label: "解题" },
      { key: "meta", label: "元数据" },
      { key: "mineru", label: "MinerU 云端解析" }
    ];
    var cluster = null;
    var editingId = "";
    var poolStatus = Object.create(null);  // 账号 id → { state: idle|busy|ok|fail, detail }
    var askChoice = null;      // 覆盖确认窗正在等的那次裁决

    // ---------------------------------------------------------------- 通用
    function text(node) {
      return node ? String(node.value == null ? "" : node.value).trim() : "";
    }
    function setMsg(message, tone) {
      var node = document.getElementById("epAiConfigMsg");
      if (!node) return;
      node.textContent = String(message == null ? "" : message).slice(0, 300);
      node.setAttribute("data-tone", tone || "info");
    }
    function shortError(error) {
      var message = String((error && error.message) || "未知原因");
      return message.length > 120 ? message.slice(0, 120) + "…" : message;
    }
    function imagesOf(item) {
      var picture = itemImage ? itemImage(item) : null;
      return picture && picture.uri ? [picture.uri] : [];
    }
    /** 人工修改的判据：AI 上次落笔之后又被改过；从没跑过 AI 就看脏标记。 */
    function hasHumanEdits(item) {
      if (!item) return false;
      if (item.aiSource != null) return item.source !== item.aiSource;
      return item.dirty === true;
    }
    /**
     * 来源标记跟着答案走（2026-12-08 三档口径）：后端给 AI 产出的答案挂了
     * `answer_from = "ai_solved"`，这里把它并进当前题的 extensions——不并就会在
     * 「存为待审」那一步丢掉。只在「AI 解析」换答案时调用；「AI 识题」不碰答案，
     * 也就不碰来源标记。
     */
    function carryAnswerSource(item, result) {
      var incoming = result && result.question ? result.question.extensions : null;
      var own = incoming && typeof incoming === "object" ? incoming[EDITOR_NS] : null;
      var current = item.question && typeof item.question === "object" ? item.question : {};
      // 契约里 extensions 恒为对象；坏数据（字符串/null）一律当空，别把字符拆成键。
      var base = current.extensions && typeof current.extensions === "object"
        ? current.extensions : {};
      var extensions = Object.assign({}, base);
      var ownExt = extensions[EDITOR_NS];
      var editorExt = ownExt && typeof ownExt === "object" ? Object.assign({}, ownExt) : {};
      var value = own && typeof own === "object"
        ? String(own.answer_from == null ? "" : own.answer_from).trim() : "";
      if (value) editorExt.answer_from = value;
      else delete editorExt.answer_from;
      if (Object.keys(editorExt).length) extensions[EDITOR_NS] = editorExt;
      else delete extensions[EDITOR_NS];
      item.question = Object.assign({}, current, { extensions: extensions });
    }
    /**
     * 两颗按钮各管各的块：识题只换题干/选项，解析只换答案/解析。
     * 底座交回来的 source 是「自己那一半 + 旧内容的完整壳」——这里按块缝合，
     * 另一半（含解析里的图片引用、环境外的老师改动）逐字保留，绝不整段覆盖。
     */
    /**
     * 云端 OCR 的裁图元数据跟着识别结果进当前题：题图条目（img_fig_*）与
     * 选项 image_ids 若只留在 source 里，老师一保存就会被源码重建抹掉。
     * data URL 资产先挂在 item 上，落池时随 pending.save_draft 一起交给后端。
     */
    function carryFigureMeta(item, result, mode) {
      var incoming = result && result.question;
      if (!incoming || typeof incoming !== "object") return;
      var current = item.question && typeof item.question === "object" ? item.question : {};
      var next = Object.assign({}, current);
      var ocr = mode !== "solve";
      // 识别与解析都可能改判题型（解析先判题型再解题），合法五型都同步到当前题。
      if (TYPE_VALUES.indexOf(incoming.type) >= 0) {
        next.type = incoming.type;
      }
      var images = [];
      var seen = Object.create(null);
      [current.images, incoming.images].forEach(function (group) {
        (Array.isArray(group) ? group : []).forEach(function (image) {
          if (!image || typeof image !== "object") return;
          var id = String(image.id || "").trim();
          if (id && seen[id]) return;
          if (id) seen[id] = true;
          images.push(Object.assign({}, image));
        });
      });
      if (images.length) next.images = images;
      var incomingOptions = Array.isArray(incoming.options) ? incoming.options : [];
      if (incomingOptions.length) {
        var baseOptions = Array.isArray(current.options) ? current.options : [];
        var baseByKey = Object.create(null);
        baseOptions.forEach(function (option) {
          var key = String((option && option.key) || "").toUpperCase();
          if (key) baseByKey[key] = option;
        });
        if (ocr) {
          // 识题结果就是新题干/新选项：内容与 image_ids 整体同步，旧值只在识别
          // 结果没给图时兜底，别让占位题旧选项盖住刚识别出的四项。
          next.options = incomingOptions.map(function (option, position) {
            var copy = Object.assign({}, option || {});
            var key = String(copy.key || "").toUpperCase();
            var base = baseByKey[key] || baseOptions[position] || {};
            if (Array.isArray(copy.image_ids) && copy.image_ids.length) {
              copy.image_ids = copy.image_ids.slice(0, 4);
            } else if (base && Array.isArray(base.image_ids) && base.image_ids.length) {
              copy.image_ids = base.image_ids.slice(0, 4);
            } else {
              delete copy.image_ids;
            }
            return copy;
          });
        } else if (baseOptions.length) {
          var byKey = Object.create(null);
          incomingOptions.forEach(function (option) {
            var key = String((option && option.key) || "").toUpperCase();
            if (key) byKey[key] = option;
          });
          next.options = baseOptions.map(function (option, position) {
            var copy = Object.assign({}, option);
            var source = byKey[String((option && option.key) || "").toUpperCase()]
              || incomingOptions[position];
            if (source && Array.isArray(source.image_ids) && source.image_ids.length) {
              copy.image_ids = source.image_ids.slice(0, 4);
            }
            return copy;
          });
        } else {
          next.options = incomingOptions.map(function (option) {
            return Object.assign({}, option);
          });
        }
      }
      item.question = next;
      // 有 assets 就带上；空数组也要覆盖，免得把上一轮没存成的旧资产又发一遍。
      if (Array.isArray(result.figure_assets)) {
        item.figureAssets = result.figure_assets;
      }
    }
    /** 落池后把暂存的 asset:// id 换成底座回执里的真实地址。 */
    function applySavedAssetUris(item, built, assets) {
      var mapping = Object.create(null);
      (Array.isArray(assets) ? assets : []).forEach(function (asset) {
        var id = String((asset && asset.id) || "");
        var uri = String((asset && asset.uri) || "");
        if (id && uri) mapping[id] = uri;
      });
      var ids = Object.keys(mapping);
      if (!ids.length) return;
      function fill(text) {
        var value = String(text == null ? "" : text);
        ids.forEach(function (id) {
          value = value.split("asset://" + id).join(mapping[id]);
        });
        return value;
      }
      item.source = fill(item.source);
      item.aiSource = item.source;
      // 换源必须让解析缓存失效：识题时 refreshRow 已按 asset:// 的临时源解过一遍并缓存，
      // 不清就会一直复用旧缓存，渲染栏继续显示占位而不是刚落池的图。
      item.parsed = null;
      [item.question, built && built.doc].forEach(function (doc) {
        if (!doc || typeof doc !== "object") return;
        if (typeof doc.stem === "string") doc.stem = fill(doc.stem);
        if (typeof doc.solution === "string") doc.solution = fill(doc.solution);
        (Array.isArray(doc.images) ? doc.images : []).forEach(function (image) {
          if (image && mapping[String(image.id || "")]) {
            image.uri = mapping[String(image.id || "")];
          }
        });
        (Array.isArray(doc.options) ? doc.options : []).forEach(function (option) {
          if (option && typeof option.content === "string") {
            option.content = fill(option.content);
          }
        });
      });
    }
    function applyResult(index, result, task) {
      var item = state.items[index];
      var incoming = String((result && result.source) || "");
      if (!item || !incoming.trim()) return false;
      var mode = task === "solve" ? "solve" : "ocr";
      var merged = mode === "solve"
        ? mergeSolutionSource(item.source, incoming)
        : mergeStemSource(item.source, incoming);
      if (!merged) return false;
      // 解析换的是答案，来源标记跟着走；识题不碰答案，旧标记一个字节都不动。
      if (mode === "solve") carryAnswerSource(item, result);
      // 解析也走同一条配图链路：只把 solution 与解析图带回来。旧解析图属于被换掉的
      // 那段解析，一并清掉；题干/选项及其图（含 OCR 裁出的 img_fig_*）原样保留。
      if (mode === "solve") {
        var nextQuestion = Object.assign({}, item.question);
        if (result.question && typeof result.question.solution === "string") {
          nextQuestion.solution = result.question.solution;
        }
        if (Array.isArray(nextQuestion.images)) {
          nextQuestion.images = nextQuestion.images.filter(function (image) {
            return !(image && image.role === "solution");
          });
        }
        item.question = nextQuestion;
      }
      carryFigureMeta(item, result, mode);
      item.aiMetaPending = applyAiMeta(index, result);
      item.source = merged;
      item.aiSource = merged;
      item.parsed = null;
      item.dirty = true;
      markDirty();
      // 换源要落进中栏 textarea：只重建渲染格，老师看到的源码还是旧的。
      if (writeBackSourceText) writeBackSourceText(item, index, mode === "solve" ? "solution" : "stem");
      refreshRow(index);
      return true;
    }
    /** 模型回传的题型/难度/模块/知识点落进元数据草稿；先同步 item.question 兜底。 */
    function applyAiMeta(index, result) {
      var item = state.items[index];
      if (!aiMeta || !item || !result || !result.question) return Promise.resolve(null);
      var limit = (coreState && coreState.POINT_LIMIT) || 8;
      return aiMeta.writeBack(item, result.question, {
        writeMeta: writeMeta,
        refreshQMeta: refreshQMeta,
        metaFor: metaFor
      }, limit, index).then(function (patch) {
        if (patch && typeof refreshRow === "function") refreshRow(index);
        return patch;
      }, function () { return null; });
    }
    /**
     * 静默存回待审池（终极军令 任务三）：识别/解析成功后不再让老师手动点【存为待审】。
     * 只写中转站，不碰主库；校验不过就如实失败，绝不把半截题塞进池子。
     */
    function stashQuietly(index) {
      var item = state.items[index];
      if (!item || typeof documentFor !== "function" || typeof metaFor !== "function") {
        return Promise.reject(new Error("宿主没有提供待审池写入通道"));
      }
      // 等 AI 元数据先落草稿，再组装保存文档，否则刚识别的难度/模块会漏存。
      return Promise.resolve(item.aiMetaPending).catch(function () { return null; }).then(function () {
        // 原图没印答案时 AI 识题只能空着答案/解析：保存与入库都允许空答案，
        // 等老师补答案或点 AI 解析；其他结构性校验照旧。
        var built = documentFor(item, metaFor(item));
        if (built.problems.length) {
          return Promise.reject(new Error("还存不进待审池：" + built.problems.slice(0, 3).join("；")));
        }
        var payload = {
          questions: [{ pending_id: item.pendingId || "", question: built.doc }]
        };
        if (item.figureAssets && item.figureAssets.length) {
          payload.questions[0].assets = item.figureAssets;
        }
        if (item.batchId) payload.batch_id = item.batchId;
        return hostCall("pending.save_draft", payload).then(function (result) {
          var ids = (result && Array.isArray(result.saved_ids)) ? result.saved_ids : [];
          var saved = result && Array.isArray(result.saved_assets)
            ? result.saved_assets[0] : null;
          if (!item.pendingId && ids[0]) item.pendingId = ids[0];
          // 后端把配图字节写进 pending_assets/ 并换了真实地址：正文与题图条目
          // 一起换掉，老师保存后立刻能看见图，不必等重新拉池子。
          applySavedAssetUris(item, built, saved && saved.assets);
          item.figureAssets = [];
          item.dirty = false;
          // 中栏源码里的 asset:// 也要跟着换掉，否则老师看到的是占位而不是刚落的图。
          if (typeof writeBackSourceText === "function") {
            writeBackSourceText(item, index, "stem");
          }
          // AI 落地的这一份就是新基线：接下来老师再改答案，才比得出「改过」。
          global.JzoEditorDocMerge.rememberSaved(item, built.doc);
          if (typeof refreshRow === "function") refreshRow(index);
          return result;
        });
      });
    }
    function askOverwrite(message, onChoice) {
      if (!dom.aiOverwriteModalEl) { onChoice("cancel"); return; }
      if (dom.aiOverwriteModalEl.querySelector(".ep-modal-text")) {
        dom.aiOverwriteModalEl.querySelector(".ep-modal-text").textContent = message;
      }
      askChoice = onChoice;
      openModal(dom.aiOverwriteModalEl);
    }
    function settleAsk(choice) {
      var callback = askChoice;
      askChoice = null;
      closeModal(dom.aiOverwriteModalEl);
      if (callback) callback(choice);
    }

    // ---------------------------------------------------------------- 单题识别
    function callRecognize(index, mode, options) {
      var opts = options || {};
      var item = state.items[index];
      var task = opts.task || (mode === "solve" ? "solve" : "ocr");
      // 解析也带题图：有图才允许复用图里真实看得见的图；没图就纯文字解题。
      var images = Array.isArray(opts.images) ? opts.images.slice() : imagesOf(item);
      if (task === "ocr" && !images.length) {
        var missing = new Error("这一题没有题图可识别：先框选切题，或挂上原卷页图");
        missing.detail = "";
        return Promise.reject(missing);
      }
      var parsed = parsedOf(item);
      var source = (item.question && item.question.source) || {};
      var context = {
        stem: String(parsed.stem || "").slice(0, 6000),
        options: Array.isArray(parsed.choices) ? parsed.choices.map(function (content, position) {
          return { key: "ABCDEFGH"[(position || 0)] || "A", content: String(content || "") };
        }) : [],
        answer: String(parsed.answer || ""),
        solution: String(parsed.analysis || ""),
        type: String(parsed.type || ""),
        question_no: String(source.question_no || "")
      };
      if (task === "solve" && !context.stem.trim()) {
        var noStem = new Error("这一题还没有题干：先识别本题或手输题干，再点解析");
        noStem.detail = "";
        return Promise.reject(noStem);
      }
      function contextWithMeta() {
        if (opts.context !== undefined) return Promise.resolve(opts.context || {});
        if (!aiMeta) return Promise.resolve(context);
        var modules = typeof deps.modules === "function" ? deps.modules() : [];
        var loader = deps.loadKnowledgeCandidates;
        var points = typeof loader === "function"
          ? Promise.resolve(loader(context.stem)).catch(function () { return []; })
          : Promise.resolve([]);
        return Promise.resolve(points).then(function (rows) {
          var picked = rows;
          if (aiMeta && typeof aiMeta.selectKnowledge === "function") {
            // 题干 + 已有解析一起排序，只挑最相关的 30 条候选，别把 347 条全塞给模型。
            picked = aiMeta.selectKnowledge(context.stem + "\n" + (context.solution || ""), rows, 30);
          }
          return aiMeta.buildContext(context, state.items[index], modules, picked, metaFor);
        });
      }
      return contextWithMeta().then(function (full) {
        return hostCall("ai.recognize", {
          images: images,
          context: full,
          task: task
        }, AI_TIMEOUT_MS);
      }).then(function (result) {
        if (!result || result.ok !== true) {
          var failure = new Error((result && result.detail) || "模型没有回话");
          failure.detail = String((result && result.detail) || "");
          failure.code = String((result && result.code) || "");
          failure.needsReview = Boolean(result && result.needs_review);
          throw failure;
        }
        return result;
      });
    }
    function markBusy(button, busy) {
      if (!button) return;
      button.disabled = Boolean(busy);
      if (busy) button.setAttribute("aria-busy", "true");
      else button.removeAttribute("aria-busy");
    }
    function runSingle(index, button, force, mode) {
      var item = state.items[index];
      if (!item) return;
      var task = mode === "solve" ? "solve" : "ocr";
      var verb = task === "solve" ? "解析" : "识别";
      if (!force && hasHumanEdits(item)) {
        askOverwrite("第 " + (index + 1) + " 题检测到人工修改。" + (task === "solve"
          ? "AI 解析会替换答案与解析，题干与选项原样保留。"
          : "AI 识题会替换题干与选项，答案与解析原样保留。"),
          function (choice) {
            // 已经确认过就不再问一遍：force 跳开脏标记复检。
            if (choice === "overwrite") runSingle(index, button, true, task);
          });
        return;
      }
      markBusy(button, true);
      callRecognize(index, task).then(function (result) {
        if (!applyResult(index, result, task)) {
          throw new Error("模型没有产出正文");
        }
        return stashQuietly(index).then(function () {
          if (button) button.removeAttribute("data-error");
          markBusy(button, false);
          toast("第 " + (index + 1) + " 题" + verb + "完成，已存入待审", "ok");
        });
      }, function (error) {
        markBusy(button, false);
        if (button) {
          button.setAttribute("data-error", "true");
          button.setAttribute("title", shortError(error) + "（详见底部报错诊断）");
        }
        if (error && error.needsReview) {
          var copy = aiMeta ? aiMeta.reviewCopy(index, verb, error) : {
            toast: "第 " + (index + 1) + " 题待人工复核，已保留在待审",
            dock: "第 " + (index + 1) + " 题 AI " + verb + "未写库：结果未通过复核，"
              + "请在待审里人工确认后再存。"
          };
          toast(copy.toast, "info");
          dockWarn(copy.dock, errorDetail(error));
        } else {
          toast("第 " + (index + 1) + " 题" + verb + "失败，详见报错诊断", "error");
          dockWarn("第 " + (index + 1) + " 题 AI " + verb + "失败：" + shortError(error), errorDetail(error));
        }
      }).catch(function (error) {
        markBusy(button, false);
        if (button) {
          button.setAttribute("data-error", "true");
          button.setAttribute("title", shortError(error) + "（详见底部报错诊断）");
        }
        toast("第 " + (index + 1) + " 题" + verb + "完成但存入待审失败", "error");
        dockWarn("第 " + (index + 1) + " 题 AI " + verb + "后存入待审失败：" + shortError(error), errorDetail(error));
      });
    }

    // ---------------------------------------------------------------- 批量识别
    // 批量队列住在兄弟文件 ui_ai_copilot_batch.js；旧测试不加载它时退化成空入口。
    var batchApi = global.JzoEditorAiBatch ? global.JzoEditorAiBatch.create({
      state: state, publish: publish, toast: toast, dockWarn: dockWarn,
      parsedOf: parsedOf, imagesOf: imagesOf, hasHumanEdits: hasHumanEdits,
      askOverwrite: askOverwrite, callRecognize: callRecognize,
      applyResult: applyResult, stashQuietly: stashQuietly, errorDetail: errorDetail
    }) : { runBatch: function () {}, runBatchSolve: function () {} };

    // ---------------------------------------------------------------- 配置中心
    function taskList() {
      var list = cluster && Array.isArray(cluster.tasks) ? cluster.tasks : [];
      return list.length ? list : FALLBACK_TASKS;
    }
    function resetAccountForm(collapse) {
      editingId = "";
      var name = document.getElementById("epAiName");
      var base = document.getElementById("epAiBase");
      var key = document.getElementById("epAiKey");
      if (name) name.value = "";
      if (base) base.value = "";
      if (key) { key.value = ""; key.placeholder = "留空＝保留旧 Key"; }
      if (collapse) setAccountFormOpen(false);
    }
    /** 新增表单默认收起：只有点【+ 新增接口】或编辑某行时才铺开。 */
    function setAccountFormOpen(open) {
      setSwitcher("epAiAccountForm", "epAiNewAccount", open, "+ 新增接口", "收起表单");
    }
    function fillAccountForm(account) {
      editingId = String((account && account.id) || "");
      var name = document.getElementById("epAiName");
      var base = document.getElementById("epAiBase");
      var key = document.getElementById("epAiKey");
      if (name) name.value = String((account && account.name) || "");
      if (base) base.value = String((account && account.base_url) || "");
      if (key) { key.value = ""; key.placeholder = "留空＝保留旧 Key"; }
      setAccountFormOpen(true);
      setMsg("正在编辑「" + ((account && account.name) || "") + "」：Key 留空表示不改。", "info");
    }
    /** 图标按钮的四种状态：待测 / 旋转中 / 通过 / 失败；失败原因只进悬停提示。 */
    function paintTestButton(button, status) {
      if (!button) return;
      var state = (status && status.state) || "idle";
      var detail = String((status && status.detail) || "");
      button.setAttribute("data-state", state);
      if (state === "busy") {
        button.textContent = "⟳";
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        button.title = "正在测试连接…";
        button.setAttribute("aria-label", "正在测试连接");
        return;
      }
      button.disabled = false;
      button.removeAttribute("aria-busy");
      if (state === "ok") {
        button.textContent = "✅";
        button.title = detail || "连接正常";
        button.setAttribute("aria-label", "连接正常");
      } else if (state === "fail") {
        button.textContent = "❌";
        button.title = "连接失败：" + (detail || "未知原因");
        button.setAttribute("aria-label", button.title);
      } else {
        button.textContent = "⟳";
        button.title = "测试连通性";
        button.setAttribute("aria-label", "测试连通性");
      }
    }
    function setPoolStatus(accountId, state, detail) {
      poolStatus[accountId] = { state: state, detail: detail || "" };
      var list = document.getElementById("epAiPoolList");
      if (!list) return;
      var rows = list.querySelectorAll(".ep-ai-acc");
      for (var i = 0; i < rows.length; i += 1) {
        if (rows[i].getAttribute("data-id") !== accountId) continue;
        paintTestButton(rows[i].querySelector(".ep-ai-test"), poolStatus[accountId]);
        return;
      }
    }
    /** 连通性＝让底座代持 Key 去读一次 GET {base}/models；插件始终碰不到原文。 */
    function testAccount(accountId) {
      if (!accountId) return Promise.resolve(false);
      setPoolStatus(accountId, "busy", "");
      return hostCall("ai.models", { account_id: accountId }, CONFIG_TIMEOUT_MS).then(
        function (result) {
          if (result && result.ok) {
            setPoolStatus(accountId, "ok", "连接正常");
            return true;
          }
          setPoolStatus(accountId, "fail", (result && result.detail) || "模型服务没有回声");
          return false;
        },
        function (error) {
          setPoolStatus(accountId, "fail", shortError(error));
          return false;
        }
      );
    }
    function renderPool() {
      var list = document.getElementById("epAiPoolList");
      if (!list) return;
      list.textContent = "";
      var accounts = (cluster && Array.isArray(cluster.accounts)) ? cluster.accounts : [];
      if (!accounts.length) {
        list.appendChild(el("p", "ep-ai-empty", "还没有账号。点下方【+ 新增接口】添加第一个。"));
        return;
      }
      accounts.forEach(function (account) {
        var accountId = String(account.id || "");
        var accountName = String(account.name || "未命名");
        var row = el("div", "ep-ai-acc");
        row.setAttribute("data-id", accountId);
        var name = el("strong", "ep-ai-acc-name", accountName);
        name.title = accountName;
        row.appendChild(name);
        var acts = el("div", "ep-ai-acc-acts");
        var test = el("button", "ep-btn ep-icon-btn ep-ai-test");
        test.type = "button";
        paintTestButton(test, poolStatus[accountId]);
        test.addEventListener("click", function () {
          if (test.disabled) return;
          testAccount(accountId);
        });
        var edit = el("button", "ep-btn ep-icon-btn", "✎");
        edit.type = "button";
        edit.title = "编辑「" + accountName + "」";
        edit.setAttribute("aria-label", "编辑 " + accountName);
        edit.addEventListener("click", function () { fillAccountForm(account); });
        var del = el("button", "ep-btn ep-icon-btn ep-ai-del", "🗑");
        del.type = "button";
        del.title = "删除「" + accountName + "」";
        del.setAttribute("aria-label", "删除 " + accountName);
        var armed = false;
        var timer = 0;
        function armDelete(on) {
          armed = on;
          del.textContent = on ? "⚠" : "🗑";
          del.setAttribute("data-armed", on ? "true" : "false");
          del.title = on ? "再点一次确认删除「" + accountName + "」" : "删除「" + accountName + "」";
          del.setAttribute("aria-label", del.title);
        }
        del.addEventListener("click", function () {
          if (!armed) {
            armDelete(true);
            timer = window.setTimeout(function () { armDelete(false); }, 3000);
            return;
          }
          window.clearTimeout(timer);
          removeAccount(accountId);
        });
        acts.appendChild(test);
        acts.appendChild(edit);
        acts.appendChild(del);
        row.appendChild(acts);
        list.appendChild(row);
      });
    }
    function removeAccount(accountId) {
      if (!accountId) return;
      hostCall("ai.account_delete", { account_id: accountId }, CONFIG_TIMEOUT_MS)
        .then(function () {
          if (editingId === accountId) resetAccountForm(true);
          delete poolStatus[accountId];
          return loadCluster();
        }).then(function () {
          setMsg("账号已删除；它的指派与 .env 密钥一并清掉。", "ok");
        }, configFailed("删除账号失败"));
    }
    function fillModels(datalist, models) {
      if (!datalist) return;
      datalist.textContent = "";
      (Array.isArray(models) ? models : []).slice(0, 300).forEach(function (name) {
        var option = document.createElement("option");
        option.value = String(name || "");
        datalist.appendChild(option);
      });
    }
    function renderAssignments() {
      var list = document.getElementById("epAiAssignList");
      if (!list) return;
      list.textContent = "";
      var accounts = (cluster && Array.isArray(cluster.accounts)) ? cluster.accounts : [];
      var assignments = (cluster && cluster.assignments) || {};
      taskList().forEach(function (task) {
        var key = String(task.key || "");
        var label = String(task.label || key);
        var isMineru = key === "mineru";
        var assignment = assignments[key] || {};
        var row = el("div", "ep-ai-task");
        row.setAttribute("data-task", key);
        var head = el("div", "ep-ai-job-head");
        head.appendChild(el("span", "ep-ai-job-label", label));
        var ready = el("span", "ep-ai-job-ready", assignment.ready ? "已就绪" : "未指派");
        ready.setAttribute("data-ready", assignment.ready ? "true" : "false");
        head.appendChild(ready);
        row.appendChild(head);
        var select = document.createElement("select");
        select.className = "ep-ai-select";
        select.setAttribute("aria-label", label + " · 账号");
        var placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = accounts.length ? "选择账号" : "先在左侧添加账号";
        select.appendChild(placeholder);
        accounts.forEach(function (account) {
          var option = document.createElement("option");
          option.value = String(account.id || "");
          option.textContent = String(account.name || account.id || "");
          select.appendChild(option);
        });
        select.value = String(assignment.account_id || "");
        row.appendChild(select);
        var datalist = document.createElement("datalist");
        datalist.id = "epAiModels-" + key;
        var model = document.createElement("input");
        model.className = "ep-ai-input";
        model.type = "text";
        model.maxLength = 128;
        model.value = String(assignment.model || (isMineru ? "mineru" : ""));
        model.setAttribute("list", datalist.id);
        model.setAttribute("placeholder", isMineru ? "MinerU 固定 vlm" : "模型名（下拉里没有就手输）");
        model.setAttribute("aria-label", label + " · 模型");
        row.appendChild(model);
        row.appendChild(datalist);
        var effortLevels = Object.create(null);
        var effortList = document.createElement("datalist");
        effortList.id = "epAiEfforts-" + key;
        var effort = document.createElement("input");
        effort.className = "ep-ai-input ep-ai-effort";
        effort.type = "text";
        effort.maxLength = 32;
        effort.value = String(assignment.reasoning_effort || "");
        effort.setAttribute("list", effortList.id);
        effort.setAttribute("placeholder", "思考档位（自动）");
        effort.setAttribute("aria-label", label + " · 思考档位");
        if (!isMineru) {
          row.appendChild(effort);
          row.appendChild(effortList);
        }
        function refreshEffort() {
          var current = String(model.value || "").trim();
          var base = current === String(assignment.model || "").trim()
            && Array.isArray(assignment.reasoning_options) ? assignment.reasoning_options : [];
          var extra = effortLevels[current] || [];
          fillModels(effortList, base.concat(extra).filter(function (name, index, list) {
            return name && list.indexOf(name) === index;
          }));
        }
        model.addEventListener("input", refreshEffort);
        model.addEventListener("change", refreshEffort);
        refreshEffort();
        var acts = el("div", "ep-actions ep-ai-job-acts");
        var pull = el("button", "ep-btn ep-mini-btn", "拉取模型");
        pull.type = "button";
        var save = el("button", "ep-btn ep-mini-btn ep-btn-primary", "保存指派");
        save.type = "button";
        if (!isMineru) acts.appendChild(pull);
        acts.appendChild(save);
        row.appendChild(acts);
        pull.addEventListener("click", function () {
          var accountId = String(select.value || "");
          if (!accountId) { setMsg("先给「" + label + "」选一个账号，再拉模型。", "warn"); return; }
          pull.setAttribute("aria-busy", "true");
          hostCall("ai.models", { account_id: accountId }, CONFIG_TIMEOUT_MS).then(function (result) {
            pull.removeAttribute("aria-busy");
            if (!result || result.ok === false) {
              pull.setAttribute("data-error", "true");
              setMsg("拉模型失败：" + ((result && result.detail) || "模型服务没有回声"), "error");
              dockWarn("拉取模型失败", (result && result.detail) || "");
              return;
            }
            pull.removeAttribute("data-error");
            fillModels(datalist, result.models);
            var levels = result.reasoning_levels && typeof result.reasoning_levels === "object"
              ? result.reasoning_levels : {};
            Object.keys(levels).forEach(function (name) {
              effortLevels[name] = Array.isArray(levels[name]) ? levels[name] : [];
            });
            refreshEffort();
            setMsg((result.host ? result.host + " · " : "") + "拉到 "
              + ((result.models || []).length) + " 个模型；下拉里没有就直接手输。", "ok");
          }, function (error) {
            pull.removeAttribute("aria-busy");
            pull.setAttribute("data-error", "true");
            setMsg("拉模型失败：" + shortError(error), "error");
            dockWarn("拉取模型失败", errorDetail(error));
          });
        });
        save.addEventListener("click", function () {
          var accountId = String(select.value || "");
          var modelName = String(model.value || "").trim() || (isMineru ? "mineru" : "");
          var effortValue = isMineru ? "" : String(effort.value || "").trim();
          if (effortValue && !/^[A-Za-z0-9_.-]{1,32}$/.test(effortValue)) {
            setMsg("思考档位只收字母、数字、下划线、点或横线（最长 32 字符），留空＝自动。", "warn");
            return;
          }
          if (!accountId) { setMsg("先给「" + label + "」选一个账号。", "warn"); return; }
          if (!modelName) { setMsg("模型名不能为空；下拉里没有就手动输入。", "warn"); return; }
          hostCall("ai.assign", {
            task: key, account_id: accountId, model: modelName, reasoning_effort: effortValue
          }, CONFIG_TIMEOUT_MS).then(function (result) {
            var saved = result && result.assignments ? result.assignments[key] : null;
            var backAccount = String((saved && saved.account_id) || "");
            var backModel = String((saved && saved.model) || "").trim();
            var backEffort = String((saved && saved.reasoning_effort) || "");
            if (result && Array.isArray(result.tasks)) cluster = result;
            renderPool();
            renderAssignments();
            // 只认服务端回读：提交值与回读对不上就报错，绝不拿本地变量拼「已指派」。
            if (!saved || backAccount !== accountId || backModel !== modelName
                || backEffort !== effortValue) {
              var submittedName = accountId;
              accounts.forEach(function (item) {
                if (String(item.id || "") === accountId) {
                  submittedName = String(item.name || accountId);
                }
              });
              var backName = String((saved && saved.account_name) || backAccount || "空");
              setMsg("指派没有落地：「" + label + "」提交的是 " + submittedName + " / "
                + modelName + "，服务端回读是 " + backName + " / "
                + (backModel || "空") + "（档位 " + (effortValue || "自动") + " → "
                + (backEffort || "自动") + "）。请重试或检查账号是否还在。", "error");
              dockWarn("指派未生效", "task=" + key + "，提交 " + accountId + "/" + modelName
                + "，回读 " + (backAccount || "空") + "/" + (backModel || "空")
                + "（档位 " + (effortValue || "自动") + " → " + (backEffort || "自动") + "）");
              return;
            }
            var accountName = String((saved && saved.account_name) || accountId);
            setMsg("已把「" + label + "」指派到 " + modelName
              + (effortValue ? "（思考档位 " + effortValue + "）" : "") + "。", "ok");
            dock("指派已更新：" + label + " → " + accountName + " / " + modelName,
              "note", "ai.assign");
          }, configFailed("保存指派失败"));
        });
        list.appendChild(row);
      });
    }
    function configFailed(prefix) {
      return function (error) {
        setMsg(prefix + "：" + shortError(error), "error");
        dockWarn(prefix, errorDetail(error));
      };
    }
    function renderCluster() {
      renderPool();
      renderAssignments();
    }
    function loadCluster() {
      return hostCall("ai.center", {}, CONFIG_TIMEOUT_MS).then(function (result) {
        cluster = result && typeof result === "object" ? result : { accounts: [], assignments: {} };
        renderCluster();
        return cluster;
      });
    }
    function saveAccount() {
      var name = text(document.getElementById("epAiName"));
      var baseUrl = text(document.getElementById("epAiBase"));
      var apiKey = text(document.getElementById("epAiKey"));
      if (!name) { setMsg("账号名称不能为空。", "warn"); return; }
      if (!/^https?:\/\//i.test(baseUrl)) { setMsg("Base URL 必须是 http(s) 直链。", "warn"); return; }
      var payload = { name: name, base_url: baseUrl };
      if (editingId) payload.id = editingId;
      // Key 留空＝保留旧 Key：字段干脆不发，绝不用空串覆盖已存的密钥。
      if (apiKey) payload.api_key = apiKey;
      var savedId = editingId;
      hostCall("ai.account_save", payload, CONFIG_TIMEOUT_MS).then(function (saved) {
        savedId = String((saved && saved.id) || savedId || "");
        return loadCluster();
      }).then(function () {
        resetAccountForm(true);
        if (!savedId) {
          setMsg("账号已保存；密钥只写在本机 .env，这里只看得到掩码。", "ok");
          return;
        }
        setMsg("账号已保存，正在验证连通性…", "info");
        testAccount(savedId).then(function (ok) {
          setMsg(ok
            ? "账号已保存，连接正常。"
            : "账号已保存，但连通性测试未通过：悬停红叉看原因。", ok ? "ok" : "error");
        });
      }, configFailed("保存账号失败"));
    }
    function openConfig() {
      if (!dom.aiConfigModalEl) return;
      if (state.mode === "ai_config") { closeView(); return; }
      resetAccountForm(true);
      setMsg("正在读取密钥池…", "info");
      openView("ai_config");
      loadCluster().then(function () {
        setMsg("", "info");
      }, configFailed("读取配置失败"));
    }

    // ---------------------------------------------------------------- 装配
    /** 单题 AI 三钮现住源码卡片工具栏，点击统一在源码/渲染两栏上做事件委托。 */
    function wireMetaAiBody(body) {
      if (!body || !body.addEventListener || body.getAttribute("data-ai-wired") === "1") return;
      body.setAttribute("data-ai-wired", "1");
      body.addEventListener("click", function (event) {
        var node = event.target;
        while (node && node !== body) {
          if (node.classList && node.classList.contains("ed-q-meta-ai")) {
            // 旧按钮写 data-mode="ocr"：原卷浮窗只认 ai_ocr，这里统一收口成 ai_ocr。
            var raw = node.getAttribute("data-mode") || "ai_ocr";
            var mode = raw === "ocr" ? "ai_ocr" : raw;
            var index = Number(node.getAttribute("data-index")) || 0;
            if ((mode === "ai_ocr" || mode === "solution_ocr")
                && typeof deps.onBoxAction === "function") {
              deps.onBoxAction(index, mode, node);
              return;
            }
            runSingle(index, node, false, mode);
            return;
          }
          node = node.parentNode;
        }
      });
    }
    function wireMetaAi() {
      wireMetaAiBody(dom.renderBodyEl);
      wireMetaAiBody(dom.sourceBodyEl);
    }
    function wireCanvas() {
      wireMetaAi();
      var listConfig = document.getElementById("epAiConfigList");
      if (listConfig) listConfig.addEventListener("click", openConfig);
      var modal = dom.aiConfigModalEl;
      if (!modal) return;
      var back = document.getElementById("epAiConfigBack");
      if (back) back.addEventListener("click", closeView);
      var save = document.getElementById("epAiSaveAccount");
      if (save) save.addEventListener("click", saveAccount);
      var reset = document.getElementById("epAiResetAccount");
      if (reset) reset.addEventListener("click", function () { resetAccountForm(); });
      bindSwitcher("epAiAccountForm", "epAiNewAccount", "+ 新增接口", "收起表单", resetAccountForm);
      var ok = document.getElementById("epAiOverwriteOk");
      if (ok) ok.addEventListener("click", function () { settleAsk("overwrite"); });
      var skip = document.getElementById("epAiOverwriteSkip");
      if (skip) skip.addEventListener("click", function () { settleAsk("skip"); });
      var cancel = document.getElementById("epAiOverwriteCancel");
      if (cancel) cancel.addEventListener("click", function () { settleAsk("cancel"); });
    }
    function wirePanel() {
      var config = dom.panelAiConfigEl;
      if (config) {
        config.addEventListener("click", function () {
          publish("editor.batch_review", { action: "ai_config", from: "panel" });
        });
      }
      wireBatchButton(dom.panelAiBatchEl, "ai_batch", "正在逐题识别…");
      wireBatchButton(document.getElementById("epAiBatchSolve"), "ai_batch_solve", "正在逐题解析…");
    }
    function wireBatchButton(button, action, busyText) {
      if (!button) return;
      button.addEventListener("click", function () {
        if (button.disabled) return;
        // 防连点：点下去当场变灰，不等画布回执。
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        button.removeAttribute("data-error");
        var note = dom.panelAiBatchNoteEl;
        if (note) {
          note.textContent = busyText;
          note.setAttribute("data-tone", "busy");
        }
        publish("editor.batch_review", { action: action, from: "panel" });
      });
    }
    function releaseBatchButtons() {
      [dom.panelAiBatchEl, document.getElementById("epAiBatchSolve")].forEach(function (node) {
        if (!node) return;
        node.disabled = false;
        node.removeAttribute("aria-busy");
      });
    }
    /** 画布把每一题的进度与结果回投辅助栏：话在那边说，红点也亮在那颗钮上。 */
    function onBatchReport(payload) {
      var note = dom.panelAiBatchNoteEl;
      var button = dom.panelAiBatchEl;
      var solveButton = document.getElementById("epAiBatchSolve");
      var phase = String((payload && payload.phase) || "");
      var verb = String((payload && payload.mode) || "") === "solve" ? "解析" : "识别";
      if (phase === "progress") {
        if (note) {
          note.textContent = "AI " + verb + " " + (Number(payload.index) || 0) + " / "
            + (Number(payload.total) || 0) + " …";
          note.setAttribute("data-tone", "busy");
        }
        return;
      }
      if (phase !== "done") return;
      releaseBatchButtons();
      var failed = Number(payload.failed) || 0;
      if (note) {
        var message = String(payload.message || "");
        note.textContent = message && !Number(payload.total)
          ? message
          : "批量" + verb + "完成：成功 " + (Number(payload.applied) || 0)
            + " · 跳过 " + (Number(payload.skipped) || 0) + " · 失败 " + failed;
        note.setAttribute("data-tone", failed || message ? "error" : "ok");
      }
      var active = verb === "解析" ? solveButton : button;
      if (active) {
        if (failed) active.setAttribute("data-error", "true");
        else active.removeAttribute("data-error");
      }
      if (failed && payload.message) dockWarn("批量 AI " + verb + "有题目失败。", String(payload.message));
    }
    return {
      applyResult: applyResult,
      applyAiMeta: applyAiMeta,
      callRecognize: callRecognize,
      hasHumanEdits: hasHumanEdits,
      stashQuietly: stashQuietly,
      onBatchReport: onBatchReport,
      openConfig: openConfig,
      runBatch: batchApi.runBatch,
      runBatchSolve: batchApi.runBatchSolve,
      runSingle: runSingle,
      wireCanvas: wireCanvas,
      wirePanel: wirePanel,
    };
  }
  global.JzoEditorAiCopilot = { create: create };
})(window);
