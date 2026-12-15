/**
 * ui_ai_copilot_batch.js —— AI 批量识别/解析的队列与逐题串行（ui_ai_copilot.js 的兄弟文件）。
 *
 * 逐题调用识别、回写、静默存池，失败只记这一道并继续下一道；进度走 editor.batch_review。
 * 旧测试只加载 ui_ai_copilot.js、不调用批量入口时不依赖本文件。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var state = deps.state;
    var publish = deps.publish;
    var toast = deps.toast;
    var dockWarn = deps.dockWarn;
    var parsedOf = deps.parsedOf;
    var imagesOf = deps.imagesOf;
    var hasHumanEdits = deps.hasHumanEdits;
    var askOverwrite = deps.askOverwrite;
    var callRecognize = deps.callRecognize;
    var applyResult = deps.applyResult;
    var stashQuietly = deps.stashQuietly;
    var errorDetail = deps.errorDetail;
    var batchBusy = false;

    function report(payload) {
      publish("editor.batch_review", Object.assign({ action: "ai_batch", from: "canvas" }, payload));
    }

    function startBatch(targets, overwriteHuman, mode) {
      batchBusy = true;
      var task = mode === "solve" ? "solve" : "ocr";
      var verb = task === "solve" ? "解析" : "识别";
      var stats = { total: targets.length, applied: 0, skipped: 0, failed: 0 };
      var firstError = "";
      var position = 0;

      function step() {
        if (position >= targets.length) {
          batchBusy = false;
          report({
            phase: "done", mode: task, total: stats.total, applied: stats.applied,
            skipped: stats.skipped, failed: stats.failed, message: firstError
          });
          // 批量只弹一枚总气泡；逐题失败详情已经在报错诊断里。
          toast("批量 AI " + verb + "完成：成功 " + stats.applied + " · 跳过 "
            + stats.skipped + " · 失败 " + stats.failed, stats.failed ? "error" : "ok");
          if (firstError) dockWarn("AI 批量" + verb + "有题目失败，完整原因见报错诊断。", firstError);
          return;
        }
        var index = targets[position];
        position += 1;
        if (!overwriteHuman && hasHumanEdits(state.items[index])) {
          stats.skipped += 1;
          report({ phase: "progress", index: position, total: stats.total });
          step();
          return;
        }
        report({ phase: "progress", index: position, total: stats.total });
        callRecognize(index, task).then(function (result) {
          if (!applyResult(index, result, task)) throw new Error("模型没有产出正文");
          return stashQuietly(index);
        }).then(function () {
          stats.applied += 1;
          step();
        }, function (error) {
          stats.failed += 1;
          if (!firstError) firstError = "第 " + (index + 1) + " 题：" + errorDetail(error);
          step();
        });
      }
      step();
    }

    function runBatch(mode) {
      if (batchBusy) return;
      var task = mode === "solve" ? "solve" : "ocr";
      var verb = task === "solve" ? "解析" : "识别";
      if (!state.items.length) {
        report({ phase: "done", mode: task, total: 0, applied: 0, skipped: 0, failed: 0,
          message: "这一批还没有题目可" + verb });
        return;
      }
      var targets = [];
      state.items.forEach(function (item, index) {
        if (task === "solve") {
          var parsed = parsedOf(item);
          if (String(parsed.stem || "").trim()) targets.push(index);
        } else if (imagesOf(item).length) {
          targets.push(index);
        }
      });
      if (!targets.length) {
        report({ phase: "done", mode: task, total: 0, applied: 0, skipped: 0, failed: 0,
          message: task === "solve"
            ? "这一批还没有题干可解析：先识别或手输题干"
            : "这一批没有题图可识别：先框选切题或挂上原卷页图" });
        toast("批量 AI " + verb + "没有可处理的题目", "error");
        dockWarn("批量 AI " + verb + "没有可处理的题目。");
        return;
      }
      var human = targets.filter(function (index) { return hasHumanEdits(state.items[index]); });
      if (!human.length) { startBatch(targets, false, task); return; }
      askOverwrite("这批里有 " + human.length + " 道题检测到人工修改。要连同它们一起覆盖，还是跳过？",
        function (choice) {
          if (choice === "cancel") {
            report({ phase: "done", mode: task, total: targets.length, applied: 0,
              skipped: 0, failed: 0, message: "" });
            return;
          }
          startBatch(targets, choice === "overwrite", task);
        });
    }

    function runBatchSolve() {
      runBatch("solve");
    }

    return { runBatch: runBatch, runBatchSolve: runBatchSolve };
  }

  global.JzoEditorAiBatch = { create: create };
})(window);
