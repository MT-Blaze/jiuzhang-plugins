/**
 * core_actions.js —— 试卷记录、成品预览/导出、AI 选题、分组配题与整卷讲题动作。
 * 由 core_store.create 装配，共享同一份 state 与题篮/编号助手。
 */
(function (global) {
  "use strict";

  var LECTURE_COMMAND = "org.jiuzhang.action.view.start_lecture";

  function create(ctx, core) {
    var state = core.state;
    var host = core.host;
    var D = global.JzoPaperDefaults;
    var S = global.JzoPaperSelection;
    var errorText = core.errorText;
    var rerender = core.rerender;
    var toast = ctx.toast;
    var dock = ctx.dock;

    function loadRecords() {
      state.records.loading = true;
      state.records.error = "";
      rerender("records");
      return host.request("paper.records_list", {}, 30000).then(function (result) {
        state.records.loading = false;
        state.records.items = Array.isArray(result.items) ? result.items : [];
        rerender("records");
        return result;
      }, function (error) {
        state.records.loading = false;
        state.records.error = errorText(error);
        rerender("records");
        return null;
      });
    }

    function saveRecord() {
      if (!state.cart.length) { toast("卷面为空，先选几道题"); return Promise.resolve(null); }
      var payload = {
        id: state.currentRecordId || undefined,
        title: state.config.title || "未命名试卷",
        subtitle: state.config.subtitle || "",
        config: state.config,
        template_id: state.activeTemplateId || "",
        questions: state.cart.map(function (item) {
          return {
            question_id: item.question_id,
            score: Number(item.score) || 0,
            solution_space_cm: item.solution_space_cm,
            solution_space_lines: item.solution_space_lines,
            content_override: item.content_override,
            question_snapshot: item.question
          };
        })
      };
      return host.request("paper.records_save", payload, 45000).then(function (result) {
        state.currentRecordId = result.id || state.currentRecordId;
        toast("试卷已保存（" + (result.question_count || state.cart.length) + " 题，共 " + (result.total_score || core.totalScore()) + " 分）");
        if (state.ui.recordsOpen) loadRecords();
        return result;
      }, function (error) {
        toast("保存失败：" + errorText(error));
        dock("保存试卷记录失败：" + errorText(error), "error");
        return null;
      });
    }

    function openRecord(recordId) {
      return host.request("paper.records_get", { id: recordId }, 30000).then(function (record) {
        if (!record) return null;
        var config = D.normalizeConfig(record.config, record.paper_type);
        config.title = record.title || config.title;
        config.subtitle = record.subtitle || "";
        state.config = config;
        state.configDoc = state.configDoc || D.freshConfigDocument();
        state.configDoc.current = config;
        state.activeTemplateId = record.template_id || "";
        state.cart = (record.questions || []).map(function (row) {
          var snapshot = row.question_snapshot || { id: row.question_id, stem: "", type: "solution" };
          return {
            question_id: row.question_id,
            question: snapshot,
            score: Number(row.score) || 0,
            solution_space_cm: row.solution_space_cm == null ? null : Number(row.solution_space_cm),
            solution_space_lines: row.solution_space_lines == null ? null : Number(row.solution_space_lines),
            content_override: row.content_override == null ? null : String(row.content_override)
          };
        });
        state.currentRecordId = record.id;
        state.basketDetached = true;
        state.ui.recordsOpen = false;
        state.ui.view = config.output.default_view === "pdf" ? "pdf" : "edit";
        state.ui.outputMode = config.output.default_mode || "student";
        state.ui.zoom = config.output.zoom || 1;
        state.preview = { previewId: "", pages: [], pageCount: 0, loading: false, error: "", warnings: [], target: "", cached: false };
        core.saveConfigNow({ source: state.ui.slot }).catch(function () {});
        rerender("all");
        toast("已载入试卷记录：" + (record.title || record.id));
        return record;
      }, function (error) {
        toast("载入记录失败：" + errorText(error));
        dock("载入试卷记录失败：" + errorText(error), "error");
        return null;
      });
    }

    function deleteRecord(recordId) {
      return host.request("paper.records_delete", { id: recordId }, 30000).then(function () {
        if (state.currentRecordId === recordId) state.currentRecordId = "";
        return loadRecords();
      }, function (error) {
        toast("删除失败：" + errorText(error));
        return null;
      });
    }

    function exportRecord(recordId, target) {
      if (state.ui.exporting) { toast("已有导出任务进行中"); return Promise.resolve(null); }
      state.ui.exporting = "record:" + target;
      rerender("records");
      return host.request("paper.records_get", { id: recordId }, 30000).then(function (record) {
        if (!record) throw new Error("记录不存在");
        var config = D.normalizeConfig(record.config, record.paper_type);
        config.title = record.title || config.title;
        config.subtitle = record.subtitle || "";
        var payload = {
          target: target,
          title: record.title || "试卷",
          subtitle: record.subtitle || "",
          config: config,
          questions: (record.questions || []).map(function (row) {
            return {
              question: row.question_snapshot || { id: row.question_id, stem: "", type: "solution" },
              score: Number(row.score) || 0,
              solution_space_cm: row.solution_space_cm == null ? null : Number(row.solution_space_cm),
              solution_space_lines: row.solution_space_lines == null ? null : Number(row.solution_space_lines),
              content_override: row.content_override == null ? null : String(row.content_override)
            };
          })
        };
        return host.request("paper.export", payload, 330000);
      }).then(function (result) {
        state.ui.exporting = "";
        rerender("records");
        if (!result) return null;
        var message = "已从记录导出：" + (result.filename || target);
        toast(message);
        dock(message, "info");
        if (result.notice) { dock(result.notice, "warn"); toast(result.notice); }
        return result;
      }, function (error) {
        state.ui.exporting = "";
        rerender("records");
        var text = errorText(error);
        toast("记录导出失败：" + text);
        dock("记录导出失败：" + text, "error", error.log || "");
        return null;
      });
    }

    function compilePreview(target) {
      if (!state.cart.length) { toast("卷面为空，先选几道题"); return Promise.resolve(null); }
      var previewTarget = target || state.ui.outputMode || "student";
      state.ui.view = "pdf";
      state.ui.outputMode = previewTarget;
      state.preview.loading = true;
      state.preview.error = "";
      state.preview.target = previewTarget;
      rerender("all");
      var payload = core.exportPayload(previewTarget);
      return host.request("paper.preview", payload, 200000).then(function (result) {
        state.preview.loading = false;
        state.preview.previewId = result.preview_id || "";
        state.preview.pages = Array.isArray(result.pages) ? result.pages : [];
        state.preview.pageCount = result.page_count || state.preview.pages.length;
        state.preview.warnings = result.warnings || [];
        state.preview.cached = Boolean(result.cached);
        state.preview.signature = core.previewSignature();
        state.preview.error = "";
        rerender("all");
        if (state.preview.warnings.length) dock("成品预览提示：" + state.preview.warnings.join("；"), "warn");
        return result;
      }, function (error) {
        state.preview.loading = false;
        state.preview.error = errorText(error);
        rerender("all");
        dock("成品预览编译失败：" + errorText(error), "error", error.log || "");
        return null;
      });
    }

    function exportTarget(target) {
      if (!state.cart.length) { toast("卷面为空，先选几道题"); return Promise.resolve(null); }
      if (state.ui.exporting) { toast("已有导出任务进行中"); return Promise.resolve(null); }
      state.ui.exporting = target;
      rerender("export");
      var payload = core.exportPayload(target);
      return host.request("paper.export", payload, 330000).then(function (result) {
        state.ui.exporting = "";
        rerender("export");
        var message = "已导出：" + (result.filename || target);
        if (result.bytes) message += "（" + Math.round(result.bytes / 1024) + " KB）";
        toast(message);
        dock(message, "info");
        if (result.notice) { dock(result.notice, "warn"); toast(result.notice); }
        if (result.warnings) dock("导出提示：" + result.warnings, "warn");
        return result;
      }, function (error) {
        state.ui.exporting = "";
        rerender("export");
        var text = errorText(error);
        toast("导出失败：" + text);
        dock("导出失败：" + text, "error", error.log || "");
        return null;
      });
    }

    function collectCandidatesForAi() {
      return host.request("bank.list", S.buildBankPayload(state.filters, 1, 100), 30000).then(function (result) {
        var items = Array.isArray(result.items) ? result.items.slice() : [];
        var total = Number(result.total) || items.length;
        if (total > items.length && items.length < S.MAX_CANDIDATES) {
          return host.request("bank.list", S.buildBankPayload(state.filters, 2, Math.min(100, S.MAX_CANDIDATES - items.length)), 30000).then(function (second) {
            return items.concat(Array.isArray(second.items) ? second.items : []);
          });
        }
        return items;
      });
    }

    function runAiSelect() {
      if (state.ai.busy) return Promise.resolve(null);
      state.ai.busy = true;
      state.ai.error = "";
      state.ai.analysis = "";
      rerender("ai");
      return collectCandidatesForAi().then(function (candidates) {
        if (!candidates.length) throw new Error("当前筛选条件下没有候选题目，请放宽筛选条件");
        var built = S.buildAiPrompt(state.ai.prompt || "按常规考试要求选题", candidates, state.ai.limit);
        return host.request("ai.complete", {
          system: built.system, prompt: built.prompt, max_tokens: 1600, temperature: 0.2
        }, 140000).then(function (result) {
          var byId = {};
          candidates.forEach(function (q) { byId[q.id] = q; });
          var parsed = S.parseAiSelection(result.content || "", Object.keys(byId));
          if (!parsed.ids.length) throw new Error("模型没有返回有效的候选题号（可能未按 JSON 格式作答）");
          var chosen = parsed.ids.map(function (id) { return byId[id]; }).filter(Boolean);
          state.ai.model = result.model || "";
          state.ai.analysis = "已从候选题中选出 " + chosen.length + " 题（" + (result.model || "AI") + "）。"
            + (parsed.reason ? "\n" + parsed.reason : "")
            + (parsed.invalid.length ? "\n已忽略不存在的题号：" + parsed.invalid.join("、") : "");
          return core.addQuestions(chosen, { silent: true }).then(function () {
            if (parsed.invalid.length) {
              dock("AI 返回了不存在的题号，已忽略：" + parsed.invalid.slice(0, 5).join("、"), "warn");
            }
            return { selected: chosen.map(function (q) { return q.id; }), reason: parsed.reason };
          });
        });
      }).then(function (result) {
        state.ai.busy = false;
        rerender("all");
        toast("AI 选题完成：加入 " + ((result && result.selected) || []).length + " 题");
        return result;
      }, function (error) {
        state.ai.busy = false;
        state.ai.error = errorText(error);
        rerender("ai");
        toast("AI 选题不可用：" + state.ai.error);
        dock("AI 选题不可用：" + state.ai.error, "warn");
        return null;
      });
    }

    function clearAiAnalysis() {
      state.ai.analysis = "";
      state.ai.error = "";
      rerender("ai");
    }

    function addBlueprintRow() {
      if (state.blueprint.rows.length >= S.MAX_GROUPS) { toast("最多 10 组"); return; }
      state.blueprint.rows.push({ textbook: "", chapter: "", topic: "", type: "", difficulty: "", count: 5 });
      rerender("blueprint");
    }

    function removeBlueprintRow(index) {
      state.blueprint.rows.splice(index, 1);
      rerender("blueprint");
    }

    function updateBlueprintRow(index, key, value) {
      var row = state.blueprint.rows[index];
      if (!row) return;
      if (key === "count") row.count = Math.max(1, Math.min(30, Math.round(Number(value) || 1)));
      else row[key] = String(value == null ? "" : value);
      if (key === "textbook") { row.chapter = ""; row.topic = ""; }
      if (key === "chapter") row.topic = "";
      rerender("blueprint");
    }

    function blueprintGroupFilters(row) {
      return {
        textbook: row.textbook || "", chapter: row.chapter || "", topic: row.topic || "",
        type: row.type || "", difficulty: row.difficulty || "", keyword: "", rules: []
      };
    }

    function runBlueprint() {
      if (state.blueprint.busy) return Promise.resolve(null);
      var rows = state.blueprint.rows.filter(function (row) {
        return row.textbook || row.chapter || row.topic || row.type || row.difficulty;
      });
      if (!rows.length) { toast("请先添加分组并选择至少一项条件"); return Promise.resolve(null); }
      var total = rows.reduce(function (sum, row) { return sum + Number(row.count || 0); }, 0);
      if (total > S.MAX_TOTAL_COUNT) { toast("分组题量合计不能超过 " + S.MAX_TOTAL_COUNT); return Promise.resolve(null); }
      state.blueprint.busy = true;
      state.blueprint.error = "";
      state.blueprint.result = null;
      rerender("blueprint");
      var queries = rows.map(function (row) {
        var size = Math.min(100, Math.max(20, Number(row.count) * 4));
        return host.request("bank.list", S.buildBankPayload(blueprintGroupFilters(row), 1, size), 30000)
          .then(function (result) { return Array.isArray(result.items) ? result.items : []; })
          .catch(function () { return []; });
      });
      return Promise.all(queries).then(function (groupCandidates) {
        var excludedIds = core.cartIds();
        var excludedKeys = state.cart.map(function (item) { return S.contentKey(item.question); });
        var outcome = S.allocateBlueprint(rows, groupCandidates, excludedIds, excludedKeys);
        state.blueprint.result = {
          rows: outcome.reports,
          totalRequested: outcome.totalRequested,
          totalSelected: outcome.totalSelected
        };
        return core.addQuestions(outcome.selected, { silent: true }).then(function () {
          var shortfall = outcome.reports.filter(function (row) { return row.shortfall > 0; })
            .map(function (row) { return "第 " + row.index + " 组缺 " + row.shortfall + " 题"; });
          if (shortfall.length) dock("分组配题：" + shortfall.join("；"), "warn");
          return outcome;
        });
      }).then(function (outcome) {
        state.blueprint.busy = false;
        rerender("all");
        toast("分组配题完成：选出 " + outcome.totalSelected + " / " + outcome.totalRequested + " 题");
        return outcome;
      }, function (error) {
        state.blueprint.busy = false;
        state.blueprint.error = errorText(error);
        rerender("blueprint");
        toast("分组配题失败：" + state.blueprint.error);
        return null;
      });
    }

    function lectureContext() {
      var items = [];
      core.buildSections().forEach(function (section) {
        section.items.forEach(function (entry) {
          items.push({
            kind: "question",
            question_id: entry.question.id,
            number: entry.number,
            section: section.label || "",
            score: Number(entry.item.score) || 0,
            note: entry.item.content_override ? "本卷已改题文" : ""
          });
        });
      });
      return {
        title: state.config.title || "数学试卷",
        source: "paper",
        source_id: state.currentRecordId || ("draft-" + Date.now().toString(36)),
        items: items
      };
    }

    function startLecture() {
      if (!state.cart.length) { toast("卷面为空，先选几道题"); return Promise.resolve(null); }
      var context = lectureContext();
      return host.request("command.execute", {
        command_id: LECTURE_COMMAND, context: context
      }, 45000).then(function (result) {
        dock("已把 " + context.items.length + " 题讲题清单交给讲题台。", "info");
        toast("已调起讲题台");
        return result;
      }, function (error) {
        var code = error && error.code;
        var message = code === "COMMAND_NOT_FOUND"
          ? "未安装或未启用「讲题台」插件，整卷讲题未能调起（不影响导出与保存）。"
          : "调起讲题台失败：" + errorText(error);
        toast(message);
        dock(message, "warn");
        return null;
      });
    }

    return {
      loadRecords: loadRecords, saveRecord: saveRecord, openRecord: openRecord,
      deleteRecord: deleteRecord, exportRecord: exportRecord,
      compilePreview: compilePreview, exportTarget: exportTarget,
      runAiSelect: runAiSelect, clearAiAnalysis: clearAiAnalysis,
      addBlueprintRow: addBlueprintRow, removeBlueprintRow: removeBlueprintRow,
      updateBlueprintRow: updateBlueprintRow, runBlueprint: runBlueprint,
      startLecture: startLecture
    };
  }

  global.JzoPaperActions = { create: create };
})(window);
