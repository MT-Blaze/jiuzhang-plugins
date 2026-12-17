/**
 * ui_amber.js —— 琥珀灯（军令 #32 · 判据 5.2）。
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）
 *
 * 这盏灯只管一件事：这一题**还有未清项**，老师没弄完。
 * 两项按判据 5.2 的原话：待老师核（源码还没认全）／公式占位。
 * 占位符那一项与底座 pending_pool 的保存前点名同一张名单、同一处扫描范围，
 * 插件不另立标准，也不替底座做决定——灯只报「有事」，能不能保存仍由后端判。
 *
 * 与另外两盏灯的分工（判据 5.2）：
 * - 青黛 #6b8ca6：悬停才亮，说的是「我在这儿」；
 * - 琥珀 #c08a2e：只要还有未清项就**常驻呼吸**，题卡与辅助栏边缘同时亮，清掉才熄；
 * - 红 #9b3b2d：从此只在重题池那一屏用，审核画布再也不出现红色。
 *
 * 两帧共用这一份判定：画布按整批算（题卡一盏盏点亮 + 判据 43 的预扫），
 * 辅助栏按当前题算（表单一动立刻重算，并把结论投给画布那一格）。
 */
(function (global) {
  "use strict";

  // 与底座 pending_pool._PLACEHOLDER_MARKS 同一份名单。识别留在题面上的占位文，
  // 三处都在正文里，藏不住；这里只「读」它判有没有清干净，不参与任何写入判断。
  var PLACEHOLDER_MARKS = ["（待识别", "(待识别", "待补", "【待", "___"];

  function create(deps) {
    var coreState = deps.coreState;
    var PLUGIN_ID = coreState.PLUGIN_ID;
    var panel = coreState.panel;
    var parseExamSource = deps.parseExamSource;
    var publish = deps.publish;
    var readForm = deps.readForm;
    var state = coreState.state;
    var metaFor = deps.metaFor;
    var parsedOf = deps.parsedOf;
    var hostCall = deps.hostCall;
    var panelSay = deps.panelSay;
    var jumpTo = deps.jumpTo;
    var refreshBatches = deps.refreshBatches;
    var panelPoolRefresh = deps.panelPoolRefresh;
    var panelApproveAllEl = deps.dom.panelApproveAllEl;
    var panelRoot = deps.dom.panelRoot;
    var renderBodyEl = deps.dom.renderBodyEl;
    // 辅助栏会被反复 activate，那颗钮的监听只挂一次。
    var approveWired = false;

  function textOf(value) {
    return String(value == null ? "" : value);
  }

  /**
   * 题面里还剩哪些占位文。扫描范围与底座 pending_pool._placeholder_hits 逐字对齐：
   * 题干（stem）＋解析（solution）＋每个选项（options.content）。
   * 底座不扫「答案」行，这里也不多扫一项——灯比后端严，就会出现「灯拦着、后端其实能存」
   * 的假阳性整批卡壳；这条差异已作为「后端不够用的字段」上报。
   */
  function placeholderHits(parsed) {
    var body = parsed || {};
    var texts = [body.stem, body.analysis];
    var choices = Array.isArray(body.choices) ? body.choices : [];
    choices.forEach(function (choice) { texts.push(choice); });
    return PLACEHOLDER_MARKS.filter(function (mark) {
      return texts.some(function (text) { return textOf(text).indexOf(mark) >= 0; });
    });
  }

  /**
   * 这一题还差什么：返回的是「老师看得懂的话」，空数组就是清干净了。
   * 两项与判据 5.2 列的一一对上：源码没认全＝待老师核，占位文＝公式占位。
   */
  function amberReasons(parsed, meta) {
    var body = parsed || {};
    var reasons = [];
    var errors = Array.isArray(body.errors) ? body.errors : [];
    if (errors.length) reasons.push("源码尚未认全");
    var hits = placeholderHits(body);
    if (hits.length) reasons.push("公式占位未清（" + hits.join("、") + "）");
    return reasons;
  }

  function blockAt(index) {
    if (!renderBodyEl || !renderBodyEl.children) return null;
    return renderBodyEl.children[index] || null;
  }

  /** 画布上那道题的灯：只动 data-amber，样式在 effects.css。 */
  function paintBlock(index, reasons) {
    var block = blockAt(index);
    if (!block) return;
    if (reasons && reasons.length) {
      block.setAttribute("data-amber", "on");
      block.setAttribute("data-amber-reasons", reasons.join("；"));
    } else {
      block.removeAttribute("data-amber");
      block.removeAttribute("data-amber-reasons");
    }
  }

  /** 整屏逐格重画：怎么算不归本模块管，调用方给一题一份清单。 */
  function paintAll(reasonsOf) {
    if (!renderBodyEl) return;
    Array.prototype.forEach.call(renderBodyEl.children, function (_cell, index) {
      paintBlock(index, reasonsOf(index) || []);
    });
  }

  /** 辅助栏边缘那一圈：画布没开也照样亮，它报的是「当前这道题还没弄完」。 */
  function paintEdge(reasons) {
    if (!panelRoot) return;
    if (reasons && reasons.length) {
      panelRoot.setAttribute("data-amber", "on");
      panelRoot.setAttribute("data-amber-reasons", reasons.join("；"));
    } else {
      panelRoot.removeAttribute("data-amber");
      panelRoot.removeAttribute("data-amber-reasons");
    }
  }

  /** 这一题的未清项（画布口径）：源码走缓存的解析结果，元数据走宿主代持的草稿。 */
  function reasonsAt(index) {
    var item = state.items[index];
    if (!item) return [];
    return amberReasons(parsedOf(item), metaFor(item, {}));
  }

  /** 整批扫一遍（判据 43）：indexes 按录入序升序，top 就是「最上面那道」。 */
  function scan() {
    var indexes = [];
    for (var index = 0; index < state.items.length; index += 1) {
      if (reasonsAt(index).length) indexes.push(index);
    }
    return { count: indexes.length, indexes: indexes, top: indexes.length ? indexes[0] : -1 };
  }

  /** 画布侧一次性把整屏灯点亮。 */
  function repaintCanvas() {
    if (state.slot !== "stage.center") return;
    paintAll(reasonsAt);
  }

  /**
   * 辅助栏侧的实时灯：表单、知识点胶囊一有动静就算一次，
   * 并把同一份结论投给画布那一格——「左侧题卡与右侧辅助栏边缘同时亮」靠这一句成立。
   */
  function repaintPanel() {
    if (state.slot === "stage.center") return;
    var sel = panel.selection;
    if (!sel || sel.mode !== "review" || !sel.source) {
      paintEdge([]);
      return;
    }
    var reasons = amberReasons(parseExamSource(String(sel.source || "")), readForm() || {});
    paintEdge(reasons);
    if (publish) {
      publish("editor.batch_review", {
        pluginId: PLUGIN_ID, from: "panel", action: "amber",
        index: Number(sel.index) || 0, reasons: reasons
      });
    }
  }

  // ---------- 【全部保存】（军令 #32 · 判据 43）----------
  // 顺序是死的：先整批扫琥珀灯 → 有未清项一题都不存、直接跳到最上面那道 →
  // 全清才逐题走「存入主库」同一条通道（pending.approve）。
  // 池内题不参与：抽走时后端已把它们从待审清单里摘掉，这里就照 state.items 报数，
  // 前端绝不再特判扣一遍——扣一次就对不上账。
  function approveTargets() {
    var targets = [];
    state.items.forEach(function (item) {
      if (item.pendingId && item.status !== "stored") targets.push(item);
    });
    return targets;
  }

  /** 辅助栏那颗钮：画布才有整批的题与滚动条，所以只发令、不在这一帧算账。 */
  function askApproveAll() {
    if (!publish) return;
    publish("editor.batch_review", { pluginId: PLUGIN_ID, from: "panel", action: "approve_all" });
  }

  function tellCanvas(detail) {
    if (!publish) return;
    var body = detail || {};
    body.pluginId = PLUGIN_ID;
    body.from = "canvas";
    body.action = "approve_all";
    publish("editor.batch_review", body);
  }

  var approvePollTimer = 0;

  function stopApprovePoll() {
    if (approvePollTimer) {
      window.clearTimeout(approvePollTimer);
      approvePollTimer = 0;
    }
  }

  /** 后台整批保存的进度轮询：列表卡片静默更新，存完再把结果回给辅助栏念。 */
  function pollApproveAll(batchId) {
    stopApprovePoll();
    var lastDone = -1;
    var misses = 0;
    function finish(job) {
      stopApprovePoll();
      panel.approveBusy = false;
      if (refreshBatches) refreshBatches();
      var errors = job && Array.isArray(job.errors) ? job.errors : [];
      var first = errors.length ? errors[0] : null;
      tellCanvas({
        blocked: false, background: true,
        stored: Number(job && job.stored) || 0,
        failed: Number(job && job.failed) || 0,
        message: first ? (first.message || "未知原因") : ""
      });
    }
    function tick() {
      hostCall("pending.approve_all_status", { batch_id: batchId }).then(function (job) {
        misses = 0;
        var done = Number(job && job.done) || 0;
        if (done !== lastDone) {
          lastDone = done;
          if (refreshBatches) refreshBatches();
        }
        if (job && job.status === "running") {
          approvePollTimer = window.setTimeout(tick, 1500);
          return;
        }
        finish(job);
      }, function () {
        misses += 1;
        if (misses >= 3) {
          stopApprovePoll();
          panel.approveBusy = false;
          if (refreshBatches) refreshBatches();
          return;
        }
        approvePollTimer = window.setTimeout(tick, 2000);
      });
    }
    approvePollTimer = window.setTimeout(tick, 800);
  }

  /** 画布侧执行：扫灯→拦下；全清则一次交给后端后台保存，随即退回批次列表。 */
  function runApproveAll() {
    if (state.slot !== "stage.center") return;
    if (panel.approveBusy) return;
    var loadDraft = deps.loadMetaDraft;
    var started = loadDraft ? loadDraft() : Promise.resolve(null);
    started.then(function () {
      var found = scan();
      if (found.count) {
        repaintCanvas();
        if (jumpTo) jumpTo(found.top);
        tellCanvas({ blocked: true, count: found.count, top: found.top, reasons: reasonsAt(found.top) });
        return null;
      }
      var targets = approveTargets();
      if (!targets.length) {
        tellCanvas({ blocked: false, stored: 0, failed: 0, empty: true });
        return null;
      }
      panel.approveBusy = true;
      var batchId = String(state.batchId || (targets[0] && targets[0].batchId) || "");
      // 全批灯都灭了才动手：先把画布上改过的题一次批量静默写回中转池，否则【全部保存】
      // 存的是上一次存池的旧文，老师以为存的是刚改的那一版。
      var stashFirst = deps.stashBeforeLeave ? deps.stashBeforeLeave() : Promise.resolve(null);
      return stashFirst.then(function () {
        // 整批只发一条指令给后端后台线程顺序入库：不逐题驱动画布重绘/批次重拉，
        // 也就不闪屏、不撞宿主 80 次/10 秒的中继限流。
        return hostCall("pending.approve_all", { batch_id: batchId, engine: true }).then(function (job) {
          var total = Number(job && job.total);
          if (!isFinite(total)) total = targets.length;
          tellCanvas({ blocked: false, started: true, total: total, batch_id: batchId });
          targets.forEach(function (item) { item.status = "stored"; });
          // 交给后台后立即退出审核界面，回批次列表；后台慢慢存。
          if (typeof deps.backToList === "function") {
            deps.backToList("已转后台保存 " + total + " 题，可先离开审核界面继续工作。");
          }
          if (job && job.status === "running") {
            pollApproveAll(batchId);
            return null;
          }
          panel.approveBusy = false;
          if (refreshBatches) refreshBatches();
          tellCanvas({
            blocked: false, background: true,
            stored: Number(job && job.stored) || 0,
            failed: Number(job && job.failed) || 0,
            message: (job && Array.isArray(job.errors) && job.errors[0]
              && job.errors[0].message) || ""
          });
          return null;
        }, function (error) {
          panel.approveBusy = false;
          tellCanvas({ blocked: false, stored: 0, failed: 0, message: (error && error.message) || "未知原因" });
        });
      });
    }).catch(function (error) {
      panel.approveBusy = false;
      tellCanvas({ blocked: false, stored: 0, failed: 0, message: (error && error.message) || "未知原因" });
    });
  }

  /** 辅助栏侧收口：话在这里说，画布只管办事。批次账已由画布自己重拉，这里不重复。 */
  function onCanvasApproveAll(detail) {
    var body = detail || {};
    if (body.blocked) {
      var why = Array.isArray(body.reasons) ? body.reasons.join("；") : "";
      panelSay("还差 " + (Number(body.count) || 0) + " 题没清完，一题都没存。"
        + "已跳到最上面那道（第 " + ((Number(body.top) || 0) + 1) + " 题）："
        + (why || "见题卡上的琥珀灯") + "。", "warn", "invalid");
      return;
    }
    if (body.empty) {
      panelSay("这一批没有待保存的题了（池内那条不参与整批保存）。", "info", "idle");
      return;
    }
    if (body.started) {
      panelSay("已交给后台保存 " + (Number(body.total) || 0)
        + " 题，可先离开本页；保存完成后列表会自动更新。", "info", "running");
      // 池子列表住在辅助栏这一帧的内存里，画布够不着，只能这边自己重取。
      if (panelPoolRefresh) panelPoolRefresh();
      return;
    }
    var stored = Number(body.stored) || 0;
    var failed = Number(body.failed) || 0;
    if (failed) {
      panelSay((body.background ? "后台保存完成，但有失败：" : "整批保存停了：")
        + "成功 " + stored + " 题，失败 " + failed
        + " 题。最后一句报错：" + (body.message || "未知原因"), "error", "failed");
    } else {
      panelSay((body.background ? "后台整批保存完成：共存入 " : "整批保存完成：共存入 ")
        + stored + " 题。", "ok", "created");
    }
    // 池子列表住在辅助栏这一帧的内存里，画布够不着，只能这边自己重取。
    if (panelPoolRefresh) panelPoolRefresh();
  }

  /** 那颗钮只在辅助栏那帧接活：画布这一帧一颗按钮都不许有（军令 #23）。 */
  function wireApproveAll() {
    if (!panelApproveAllEl || state.slot === "stage.center") return;
    if (approveWired) return;
    approveWired = true;
    panelApproveAllEl.addEventListener("click", askApproveAll);
  }

    return {
      PLACEHOLDER_MARKS: PLACEHOLDER_MARKS,
      amberReasons: amberReasons,
      approveTargets: approveTargets,
      askApproveAll: askApproveAll,
      onCanvasApproveAll: onCanvasApproveAll,
      paintAll: paintAll,
      paintBlock: paintBlock,
      paintEdge: paintEdge,
      placeholderHits: placeholderHits,
      reasonsAt: reasonsAt,
      repaintCanvas: repaintCanvas,
      repaintPanel: repaintPanel,
      runApproveAll: runApproveAll,
      scan: scan,
      wireApproveAll: wireApproveAll,
    };
  }

  global.JzoEditorAmber = { create: create };
})(window);
