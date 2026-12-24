/**
 * ui_ai_box.js —— 原卷浮窗框选后的动作：
 *   ai_ocr        框选整题 → ai.recognize(task=ocr) → 覆盖当前题题干/选项并同步元数据；
 *   solution_ocr  框选解析 → ai.recognize(task=solution_ocr) → 覆盖答案/解析；
 *   split         框选一块卷面 → ai.recognize(task=ocr, context={}) → 新建一道题插在当前题后；
 *   split_manual  框选一块卷面 → 不送 AI，只插一个空题位，老师自己在源码栏手输代码。
 *
 * 识别结果的缝合/元数据写回复用 ui_ai_copilot.js 暴露的 callRecognize / applyResult /
 * applyAiMeta / stashQuietly；本文件只负责框选入口的调度、覆盖语义与新建题落位。
 */
(function (global) {
  "use strict";

  var AI_TIMEOUT_MS = 135000;
  var EDITOR_NS = "org.jiuzhang.editor";
  var FALLBACK_TYPES = ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"];

  function create(deps) {
    var state = deps.coreState && deps.coreState.state;
    var hostCall = deps.hostCall;
    var toast = deps.toast || function () {};
    var dock = deps.dock || function () {};
    var dockWarn = deps.dockWarn || toast;
    var errorDetail = deps.errorDetail || function (error) { return String((error && error.message) || error || ""); };
    var parseExamSource = deps.parseExamSource;
    var buildExamSource = deps.buildExamSource;
    var makeItem = deps.makeItem;
    var replaceField = deps.replaceField;
    var examSource = deps.examSource || null;
    var metaFor = deps.metaFor;
    var markDirty = deps.markDirty || function () {};
    var refreshRow = deps.refreshRow || function () {};
    var refreshQMeta = deps.refreshQMeta || null;
    var writeBackSourceText = deps.writeBackSourceText || function () {};
    var renderAll = deps.renderAll || function () {};
    var jumpTo = deps.jumpTo || function () {};
    var publishSelection = deps.publishSelection || function () {};
    var publishSelectionSoon = deps.publishSelectionSoon || publishSelection;
    var queueWorklistSave = deps.queueWorklistSave || function () {};
    var callRecognize = deps.callRecognize;
    var applyResult = deps.applyResult;
    var applyAiMeta = deps.applyAiMeta;
    var stashQuietly = deps.stashQuietly;
    var focusStem = deps.focusStem || function () {};
    var TYPE_VALUES = deps.typeValues || FALLBACK_TYPES;

    function shortError(error) {
      var message = String((error && error.message) || "未知原因");
      return message.length > 120 ? message.slice(0, 120) + "…" : message;
    }

    function markButton(button, busy) {
      if (!button) return;
      button.disabled = Boolean(busy);
      if (busy) button.setAttribute("aria-busy", "true");
      else button.removeAttribute("aria-busy");
    }

    function itemAt(index) {
      var at = Number(index);
      return state && state.items && at >= 0 ? state.items[at] : null;
    }

    function fail(button, verb, error, index) {
      markButton(button, false);
      if (button) {
        button.setAttribute("data-error", "true");
        button.title = shortError(error) + "（详见底部报错诊断）";
      }
      var prefix = index != null && index >= 0 ? "第 " + (Number(index) + 1) + " 题 " : "";
      toast(prefix + verb + "失败，详见报错诊断", "error");
      dockWarn(prefix + "AI " + verb + "失败：" + shortError(error), errorDetail(error));
    }

    function finishButton(button) {
      if (!button) return;
      markButton(button, false);
      button.removeAttribute("data-error");
    }

    function normalizeResultSource(result, question) {
      if (result && typeof result.source === "string" && result.source.trim()) return result;
      if (!question || typeof question !== "object" || typeof buildExamSource !== "function") return result;
      return Object.assign({}, result || {}, { source: buildExamSource(question) });
    }

    function recognizeRaw(images, context, task) {
      var request = { images: images, context: context || {}, task: task };
      return Promise.resolve(hostCall("ai.recognize", request, AI_TIMEOUT_MS)).then(function (result) {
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

    function refreshMeta(index, item) {
      if (!refreshQMeta || typeof metaFor !== "function") return;
      try {
        refreshQMeta(index, metaFor(item, {}));
      } catch (error) { /* 画布还没挂出这一题时忽略 */ }
    }

    // ---------- AI 识题（覆盖题干/选项，答案解析不动） ----------

    function applyBoxOcr(index, result, button) {
      var item = itemAt(index);
      if (!item) throw new Error("当前题已经不在画布上");
      var incoming = result.question && typeof result.question === "object" ? result.question : null;
      var normalized = normalizeResultSource(result, incoming);
      if (!normalized || !String(normalized.source || "").trim()) throw new Error("模型没有产出正文");
      var ok = applyResult(index, normalized, "ocr");
      if (!ok) throw new Error("模型没有产出正文");
      return Promise.resolve(item.aiMetaPending).catch(function () { return null; }).then(function () {
        if (item.aiMetaPending === undefined) item.aiMetaPending = applyAiMeta ? applyAiMeta(index, normalized) : null;
        refreshMeta(index, item);
        markDirty();
        queueWorklistSave();
        publishSelectionSoon();
        finishButton(button);
        toast("第 " + (index + 1) + " 题识题完成，题干与选项已更新", "ok");
        dock("第 " + (index + 1) + " 题 AI 识题已覆盖题干与选项（答案/解析原样保留）。");
        if (item.batchId && typeof stashQuietly === "function") {
          return Promise.resolve(stashQuietly(index)).then(function (saved) {
            if (saved) {
              refreshRow(index);
              publishSelectionSoon();
              queueWorklistSave();
              dock("第 " + (index + 1) + " 题已存入待审池。");
            }
            return true;
          }, function (error) {
            dockWarn("第 " + (index + 1) + " 题识题已写进画布，但没存进待审池："
              + shortError(error), errorDetail(error));
            return true;
          });
        }
        return true;
      });
    }

    function boxOcr(index, crop, button) {
      var item = itemAt(index);
      if (!item) {
        dockWarn("AI 识题失败：当前没有选中的题目。");
        return Promise.resolve(false);
      }
      if (!crop || !crop.dataUrl) {
        dockWarn("AI 识题失败：框选图没有裁出像素。");
        return Promise.resolve(false);
      }
      markButton(button, true);
      if (button) button.removeAttribute("data-error");
      return Promise.resolve(callRecognize(index, "ocr", { images: [crop.dataUrl] }))
        .then(function (result) { return applyBoxOcr(index, result, button); })
        .catch(function (error) {
          fail(button, "识题", error, index);
          return false;
        });
    }

    // ---------- 截图解析（覆盖解析 + 答案非空时覆盖答案） ----------

    function answerTextOf(value, type, parsed) {
      if (value == null) return "";
      if (typeof value === "string") return value.trim();
      if (typeof value === "object") {
        if (Array.isArray(value.choice_keys) && value.choice_keys.length) return value.choice_keys.join("");
        if (typeof value.final === "string" && value.final.trim()) return value.final.trim();
        if (typeof value.content === "string") return value.content.trim();
      }
      return String(value).trim();
    }

    function emptyAnswerFor(type, choice) {
      if (choice || type === "single_choice" || type === "multiple_choice") {
        return { kind: "choice", choice_keys: [], final: "" };
      }
      return { kind: type === "fill_blank" ? "expression" : "text", content: "", final: "" };
    }

    function answerObjectFor(type, raw) {
      var text = String(raw == null ? "" : raw).trim();
      if (type === "single_choice" || type === "multiple_choice") {
        var letters = text.toUpperCase().replace(/[^A-H]/g, "").split("");
        var unique = [];
        letters.forEach(function (letter) {
          if (unique.indexOf(letter) < 0) unique.push(letter);
        });
        if (type === "single_choice") unique = unique.slice(0, 1);
        return { kind: "choice", choice_keys: unique, final: unique.join("") };
      }
      return {
        kind: type === "fill_blank" ? "expression" : "text",
        content: text,
        final: text
      };
    }

    function extractSolutionPayload(result) {
      var question = result && result.question && typeof result.question === "object" ? result.question : {};
      var hasTopSolution = result && Object.prototype.hasOwnProperty.call(result, "solution");
      var hasQuestionSolution = Object.prototype.hasOwnProperty.call(question, "solution");
      var solution = "";
      var solutionProvided = hasTopSolution || hasQuestionSolution;
      if (hasTopSolution && result.solution != null) solution = String(result.solution);
      else if (hasQuestionSolution && question.solution != null) solution = String(question.solution);
      else if (result && typeof result.source === "string" && result.source.trim() && parseExamSource) {
        var parsed = parseExamSource(result.source);
        if (parsed.analysis) {
          solution = parsed.analysis;
          solutionProvided = true;
        }
      }
      var answer = "";
      if (result && result.answer != null) answer = answerTextOf(result.answer);
      else if (question.answer != null) answer = answerTextOf(question.answer);
      else if (result && typeof result.source === "string" && parseExamSource) {
        answer = String(parseExamSource(result.source).answer || "").trim();
      }
      var solutions = [];
      if (result && Array.isArray(result.solutions)) solutions = result.solutions.slice();
      else if (result && result.question && Array.isArray(result.question.solutions)) {
        solutions = result.question.solutions.slice();
      }
      return {
        solution: solution, answer: answer, solutionProvided: solutionProvided,
        solutions: solutions
      };
    }

    function applyBoxSolution(index, result, button) {
      var item = itemAt(index);
      if (!item) throw new Error("当前题已经不在画布上");
      var extracted = extractSolutionPayload(result || {});
      if (!extracted.solutionProvided && !extracted.answer) {
        throw new Error("模型没有返回可用的解析内容");
      }
      var text = String(item.source == null ? "" : item.source);
      if (extracted.answer) {
        var answerOutcome = replaceField(text, "answer", extracted.answer);
        if (!answerOutcome || !answerOutcome.ok) {
          throw new Error((answerOutcome && answerOutcome.message) || "答案回填失败");
        }
        text = answerOutcome.text;
      }
      if (extracted.solutions && extracted.solutions.length > 1 && examSource
          && typeof examSource.setSolutionEntries === "function") {
        text = examSource.setSolutionEntries(text, extracted.solutions);
      } else if (extracted.solutionProvided) {
        var solutionOutcome = replaceField(text, "solution", extracted.solution);
        if (!solutionOutcome || !solutionOutcome.ok) {
          throw new Error((solutionOutcome && solutionOutcome.message) || "解析回填失败");
        }
        text = solutionOutcome.text;
      }
      item.source = text;
      item.parsed = null;
      var parsed = parseExamSource ? parseExamSource(text) : null;
      var question = item.question && typeof item.question === "object" ? item.question : (item.question = {});
      var type = String((parsed && parsed.type) || question.type || "solution");
      if (extracted.solutionProvided) question.solution = extracted.solution;
      if (extracted.answer) question.answer = answerObjectFor(type, extracted.answer);
      if (extracted.answer) question.type = type;
      item.dirty = true;
      markDirty();
      writeBackSourceText(item, index, "solution");
      refreshRow(index);
      publishSelectionSoon();
      queueWorklistSave();
      finishButton(button);
      toast("第 " + (index + 1) + " 题截图解析已回填", "ok");
      dock("第 " + (index + 1) + " 题截图解析已覆盖解析"
        + (extracted.answer ? "与答案" : "") + "，还没保存。");
      return true;
    }

    function boxSolution(index, crop, button) {
      var item = itemAt(index);
      if (!item) {
        dockWarn("截图解析失败：当前没有选中的题目。");
        return Promise.resolve(false);
      }
      if (!crop || !crop.dataUrl) {
        dockWarn("截图解析失败：框选图没有裁出像素。");
        return Promise.resolve(false);
      }
      markButton(button, true);
      if (button) button.removeAttribute("data-error");
      return Promise.resolve(callRecognize(index, "ocr", {
        images: [crop.dataUrl], task: "solution_ocr"
      })).then(function (result) {
        return applyBoxSolution(index, result, button);
      }).catch(function (error) {
        fail(button, "截图解析", error, index);
        return false;
      });
    }

    // ---------- 新增切题（OCR 新建一道题，插在当前题后） ----------

    function stripAnswerSource(extensions) {
      if (!extensions || typeof extensions !== "object") return extensions;
      var copy = Object.assign({}, extensions);
      var own = copy[EDITOR_NS];
      if (own && typeof own === "object") {
        var editor = Object.assign({}, own);
        delete editor.answer_from;
        if (Object.keys(editor).length) copy[EDITOR_NS] = editor;
        else delete copy[EDITOR_NS];
      }
      return copy;
    }

    function newQuestionDoc(result) {
      var raw = result && result.question && typeof result.question === "object" ? result.question : {};
      var parsed = result && typeof result.source === "string" && parseExamSource
        ? parseExamSource(result.source) : null;
      var type = String(raw.type || (parsed && parsed.type) || "solution");
      if (TYPE_VALUES.indexOf(type) < 0) type = "solution";
      var stem = raw.stem != null ? String(raw.stem) : String((parsed && parsed.stem) || "");
      if (!stem.trim()) throw new Error("模型没有认出题干");
      var isChoice = type === "single_choice" || type === "multiple_choice";
      var options = [];
      if (Array.isArray(raw.options) && raw.options.length) {
        options = raw.options.filter(function (option) {
          return option && typeof option === "object";
        }).map(function (option, position) {
          return Object.assign({}, option, {
            key: String(option.key || "ABCDEFGH".charAt(position) || "A")
          });
        });
      } else if (parsed && Array.isArray(parsed.choices) && parsed.choices.length) {
        options = parsed.choices.map(function (content, position) {
          return { key: "ABCDEFGH".charAt(position) || "A", content: String(content || "") };
        });
      }
      // 选项图在识别结果里只挂在 image_ids（占位符已从正文抹掉）；把 asset:// 引用
      // 补回选项正文，落池时后端才能连同文本一起换成 /static/pending/ 真地址。
      if (isChoice && options.length) {
        options = options.map(function (option) {
          var ids = Array.isArray(option.image_ids) ? option.image_ids : [];
          if (!ids.length) return option;
          var content = String(option.content == null ? "" : option.content);
          ids.forEach(function (id) {
            var one = String(id || "").trim();
            if (!one || content.indexOf("asset://" + one) >= 0) return;
            content = content ? content + "\n![](" + "asset://" + one + ")"
              : "![](asset://" + one + ")";
          });
          return Object.assign({}, option, { content: content });
        });
      }
      var doc = Object.assign({}, raw, {
        schema_version: raw.schema_version || "2.0",
        type: type,
        stem: stem,
        options: isChoice ? options : [],
        solution: "",
        answer: emptyAnswerFor(type, isChoice)
      });
      // AI 结构化结果是旧形状：契约 3.1 根上不允许 question_no / module_code /
      // knowledge_point_ids / knowledge_names；整包发给 pending.save_draft 会被 422
      // 整单拒收。题号属于 source.question_no，模块与知识点由 applyAiMeta 写进
      // extensions / taxonomy，这里先把非法根字段摘干净。
      var legacyNo = String(raw.question_no == null ? "" : raw.question_no).trim().slice(0, 20);
      ["question_no", "module_code", "knowledge_point_ids", "knowledge_names"]
        .forEach(function (key) { delete doc[key]; });
      if (legacyNo) {
        doc.source = Object.assign({},
          doc.source && typeof doc.source === "object" ? doc.source : {});
        if (!doc.source.question_no) doc.source.question_no = legacyNo;
      }
      if (raw.extensions && typeof raw.extensions === "object") {
        doc.extensions = stripAnswerSource(raw.extensions);
      }
      if (Array.isArray(doc.images)) {
        doc.images = doc.images.filter(function (image) {
          return !(image && image.role === "solution");
        });
        if (!doc.images.length) delete doc.images;
      }
      return doc;
    }

    function insertionIndex(meta) {
      var items = state && Array.isArray(state.items) ? state.items : [];
      var anchor = meta && meta.index != null ? Number(meta.index) : NaN;
      if (items.length && isFinite(anchor) && anchor >= 0 && anchor < items.length) {
        return Math.min(items.length, Math.floor(anchor) + 1);
      }
      var active = state ? Number(state.active) : NaN;
      if (items.length && isFinite(active) && active >= 0 && active < items.length) {
        return Math.min(items.length, Math.floor(active) + 1);
      }
      return items.length;
    }

    function boxSplit(crop, meta, button) {
      if (!crop || !crop.dataUrl) {
        dockWarn("新增切题失败：框选图没有裁出像素。");
        return Promise.resolve(false);
      }
      markButton(button, true);
      if (button) button.removeAttribute("data-error");
      return recognizeRaw([crop.dataUrl], {}, "ocr").then(function (result) {
        var doc = newQuestionDoc(result);
        var source = buildExamSource(doc);
        var items = state.items || (state.items = []);
        var at = insertionIndex(meta || {});
        var created = makeItem(doc, source, at);
        created.pendingId = "";
        created.batchId = String((state && state.batchId) || "");
        created.status = "pending";
        created.dirty = true;
        created.pageImage = crop.pageUri ? { uri: crop.pageUri, page: crop.pageNo } : null;
        created.figureAssets = Array.isArray(result.figure_assets) ? result.figure_assets.slice() : [];
        items.splice(at, 0, created);
        state.active = at;
        renderAll();
        jumpTo(at);
        publishSelection();
        publishSelectionSoon();
        queueWorklistSave();
        markDirty();
        focusStem(at);
        if (applyAiMeta && metaFor) {
          try { created.aiMetaPending = applyAiMeta(at, result); } catch (error) { created.aiMetaPending = null; }
        }
        finishButton(button);
        toast("已在第 " + (at + 1) + " 题位置新增一道题", "ok");
        dock("已框选新增一道题（插入第 " + (at + 1) + " 位），答案与解析留空待补。");
        // 有批次就顺手存回待审池；存不了不撤题，老师仍可继续编辑后再保存。
        if (created.batchId && typeof stashQuietly === "function") {
          Promise.resolve(created.aiMetaPending).catch(function () { return null; }).then(function () {
            return stashQuietly(at);
          }).then(function (saved) {
            if (saved) {
              refreshRow(at);
              publishSelectionSoon();
              queueWorklistSave();
              dock("新增的第 " + (at + 1) + " 题已存入待审池。");
            }
          }, function (error) {
            dockWarn("新增题已加入画布，但没存进待审池：" + shortError(error), errorDetail(error));
          });
        }
        return true;
      }).catch(function (error) {
        fail(button, "新增切题", error, null);
        return false;
      });
    }

    // ---------- 新增切题·手动新建（不送 AI，只插一个空题位） ----------

    function blankQuestionDoc() {
      return {
        schema_version: "2.0",
        type: "solution",
        stem: "",
        options: [],
        solution: "",
        answer: emptyAnswerFor("solution", false)
      };
    }

    function boxSplitManual(crop, meta, button) {
      if (!crop) {
        dockWarn("手动新增失败：框选区域没有有效信息。");
        return Promise.resolve(false);
      }
      var doc = blankQuestionDoc();
      var source = buildExamSource(doc);
      var items = state.items || (state.items = []);
      var at = insertionIndex(meta || {});
      var created = makeItem(doc, source, at);
      created.pendingId = "";
      created.batchId = String((state && state.batchId) || "");
      created.status = "pending";
      created.dirty = true;
      created.pageImage = crop.pageUri ? { uri: crop.pageUri, page: crop.pageNo } : null;
      created.figureAssets = [];
      items.splice(at, 0, created);
      state.active = at;
      renderAll();
      jumpTo(at);
      publishSelection();
      publishSelectionSoon();
      queueWorklistSave();
      markDirty();
      focusStem(at);
      finishButton(button);
      toast("已在第 " + (at + 1) + " 题位置新增一个空题位（未送 AI），请手输代码", "ok");
      dock("已新增一个空题位（插入第 " + (at + 1) + " 位，未送 AI），请在中间栏手输题干/答案/解析后保存。");
      return Promise.resolve(true);
    }

    function run(action, crop, meta, button) {
      if (action === "ai_ocr") return boxOcr(meta && meta.index, crop, button);
      if (action === "solution_ocr") return boxSolution(meta && meta.index, crop, button);
      if (action === "split") return boxSplit(crop, meta, button);
      if (action === "split_manual") return boxSplitManual(crop, meta, button);
      return Promise.resolve(false);
    }

    return {
      run: run,
      boxOcr: boxOcr,
      boxSolution: boxSolution,
      boxSplit: boxSplit,
      boxSplitManual: boxSplitManual,
      // 测试/排障：纯函数直接暴露
      blankQuestionDoc: blankQuestionDoc,
      newQuestionDoc: newQuestionDoc,
      emptyAnswerFor: emptyAnswerFor,
      extractSolutionPayload: extractSolutionPayload,
      insertionIndex: insertionIndex
    };
  }

  global.JzoEditorAiBox = { create: create };
})(window);
