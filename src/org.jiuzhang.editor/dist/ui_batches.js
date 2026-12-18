/**
 * ui_batches.js —— plugin.js 的「载入真题」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var COMMAND_QUESTION_ID_RE = coreState.COMMAND_QUESTION_ID_RE;
    var PLUGIN_ID = coreState.PLUGIN_ID;
    var batchListEl = deps.dom.batchListEl;
    var batchNoEl = deps.dom.batchNoEl;
    var batchPurgeCancelEl = deps.dom.batchPurgeCancelEl;
    var batchPurgeEmptyEl = deps.dom.batchPurgeEmptyEl;
    var batchPurgeGroupsEl = deps.dom.batchPurgeGroupsEl;
    var batchPurgeModalEl = deps.dom.batchPurgeModalEl;
    var batchPurgeOkEl = deps.dom.batchPurgeOkEl;
    var batchPurgeSummaryEl = deps.dom.batchPurgeSummaryEl;
    var batchStatEl = deps.dom.batchStatEl;
    var batchesEl = deps.dom.batchesEl;
    var batchesEmptyEl = deps.dom.batchesEmptyEl;
    var poolCanvasEl = deps.dom.poolCanvasEl;
    var buildExamSource = deps.buildExamSource;
    var closeModal = deps.closeModal;
    var colsEl = deps.dom.colsEl;
    var dock = deps.dock;
    var dockWarn = deps.dockWarn;
    var el = deps.el;
    var errorDetail = deps.errorDetail;
    var hostCall = deps.hostCall;
    var loadMetaDraft = deps.loadMetaDraft;
    var makeItem = deps.makeItem;
    var metaFor = deps.metaFor;
    var openModal = deps.openModal;
    var panel = coreState.panel;
    var panelSay = deps.panelSay;
    // 录题偏好（可整块下架）：老师关掉自动暂存后，闲置闸门只重置时钟、不落任何动作。
    var settings = deps.settings || null;
    var parseExamSource = deps.parseExamSource;
    var parsedOf = deps.parsedOf;
    var pending = coreState.pending;
    var publishSelection = deps.publishSelection;
    var publishSelectionSoon = deps.publishSelectionSoon;
    var questionFromParsed = deps.questionFromParsed;
    var renderAll = deps.renderAll;
    // 换批次/载入新题时把三栏滚回顶部（renderAll 自身负责原地保位，不回顶）。
    var resetScroll = deps.resetScroll || function () {};
    var jumpTo = deps.jumpTo || function () {};
    // 原卷浮窗生命周期：进入/离开审核屏与批次页图切换时通知（模块可整块缺席）。
    var onModeChange = deps.onModeChange || function () {};
    var onBatchPages = deps.onBatchPages || function () {};
    // 可选的整批删除按钮：交进来就画，没交就当这颗按钮不存在（模块可整块下架）。
    var renderDeleteBatchButton = deps.renderDeleteBatchButton || function () {};
    // 可选的失败徽标+清单（失败显性化卡）：同上，没交就当不存在。
    var renderBatchFailure = deps.renderBatchFailure || function () {};
    var root = deps.dom.root;
    var state = coreState.state;
    var toast = deps.toast;
    var validateForSave = deps.validateForSave;

    // ---------- 首屏批次列表的「画」（2026-12-07 拆到 ui_batch_view.js） ----------
    // 一行式卡片、排序 / 筛选、日期与徽标都搬去了兄弟文件：本文件只剩数据拉取与动作，
    // 越过 1000 行强制拆分线（AGENTS.md 铁律四）的那一段就此瘦下来。
    // 视图不认识宿主 DOM，这里把画布要用的东西一次交清；动作仍住本文件。
    var batchViewApi = window.JzoEditorBatchView.create({
      batchListEl: batchListEl,
      batchesEl: batchesEl,
      batchesEmptyEl: batchesEmptyEl,
      el: el,
      hostCall: hostCall,
      dock: dock,
      dockWarn: dockWarn,
      errorDetail: errorDetail,
      refreshBatches: function () { return refreshBatches(); },
      // 账目换算与它的文案只此一份：二屏抬头的 renderBatchBar 也念这本账。
      ledgerFor: batchLedger,
      ledgerText: ledgerText,
      // 循环引用：openBatch / openPurge 在本文件更下面，等点下去那一刻再取。
      openBatch: function (id) { return openBatch(id); },
      openPurge: function (card) { return openPurge(card); },
      // 两个可选块原样转交：没交进来时视图自己兜底（可整块下架）。
      renderDeleteBatchButton: renderDeleteBatchButton,
      renderBatchFailure: renderBatchFailure,
      state: state,
      // 预填补全的窗口用没用尽，归本文件的短轮询计时。
      fillSweepExhausted: function () { return fillSweepCount >= FILL_SWEEP_LIMIT; },
    });

    /** 列表渲染归 ui_batch_view.js：本文件只转发，数据与动作仍住这里。 */
    function renderBatchList() {
      return batchViewApi.renderBatchList();
    }

  // ---------- 载入真题（三端分离入口：题库点「去编辑」/ AI 命令） ----------
  function loadForEdit(questionId, from) {
    var id = String(questionId || "");
    if (!COMMAND_QUESTION_ID_RE.test(id)) return Promise.resolve(null);
    return hostCall("bank.get", { id: id }).then(function (document) {
      if (!document || !document.stem) return null;
      var item = makeItem(document, buildExamSource(document), 0);
      item.savedId = document.id || id;
      item.status = "stored";
      state.items = [item];
      state.active = 0;
      state.dirty = false;
      state.batchId = "";
      state.pageImages = [];
      state.scanBatch = false;
      state.route = {};
      // 题库点「去编辑」是从批次列表外直接跳进二屏：先把三栏露出来，滚回最上面。
      setMode("review");
      resetScroll();
      renderAll();
      publishSelectionSoon();
      dock("录题工作台已把题目 " + id + " 序列化成 exam-zh 源码"
        + (from ? "（来自 " + from + "）" : "") + "。");
      return item;
    }).catch(function (error) {
      toast("载入题目失败：" + error.message, "error");
      dock("载入题目 " + id + " 失败：" + error.message);
      return null;
    });
  }

  // ---------- 审核台（军令 #24）：二屏三栏审核（首屏批次列表的画在 ui_batch_view.js） ----------

  function currentBatch() {
    var id = String(state.batchId || "");
    var found = null;
    state.batches.forEach(function (card) {
      if (String(card.batch_id || "") === id) found = card;
    });
    return found;
  }

  /**
   * 批次账目对平（军令 #32 · 第五步）：抽走的题不再算未审数，老师得看见它们去了哪。
   *
   * 四个数都来自底座，插件一个都不自己数：
   * - 未审 = 这一批在 ``pending_questions`` 里的真实行数；
   * - 池内 = 已抽进重题池的条数（``dedupe.pooled``，底座任何状态都给，G2·C1）；
   * - 已保存 = ``approved_json`` 的条数；
   * - 总数 = 录入时累加、彻底删除时回退的那个数。
   * 未审 ＋ 池内 ＋ 已保存 通常正好等于总数；池内【删除】只清池行、不动批次总数，
   * 那一条会在等式上留个缺口。缺口如实写成「已裁删」，绝不抹平成看起来对得上的样子。
   */
  function batchLedger(card, pendingCount) {
    var pending = Number(pendingCount) || 0;
    var total = card ? Number(card.total) || 0 : pending;
    var dedupe = (card && card.dedupe) || null;
    // 底座现在任何状态都给 ``pooled``（G2·C1）；万一拿不到（老底座不带这个字段），
    // 「已裁删」一律不报——把抽进池里的题折进已裁删就是在账上谎报老师删了题（判据 5.4）。
    var pooledKnown = Boolean(dedupe) && dedupe.pooled !== undefined && dedupe.pooled !== null;
    var pooled = Number(dedupe && dedupe.pooled) || 0;
    var stored = Number(card && card.approved_count) || 0;
    var gone = pooledKnown ? total - pending - pooled - stored : 0;
    if (gone < 0) gone = 0;
    return { total: total, pending: pending, pooled: pooled, stored: stored,
             gone: gone, pooledKnown: pooledKnown };
  }

  /** 账目那一串的文案：四个口径共用，卡片与二屏抬头不许各写一套。 */
  function ledgerText(ledger) {
    var parts = ["未审 " + ledger.pending];
    if (ledger.pooled) parts.push("池内 " + ledger.pooled);
    if (ledger.stored) parts.push("已保存 " + ledger.stored);
    if (ledger.gone) parts.push("已裁删 " + ledger.gone);
    return parts.join(" ＋ ") + " ＝ 总数 " + ledger.total;
  }

  // ---------- 一键剔除本批次重复题（军令 #31 · 3.5） ----------
  // 清单由底座 dry-run 给出：batch 组默认勾、bank 组默认不勾，勾选粒度落在每条 drop 上。
  var purgePlan = null;
  var purgeSelected = {};
  var purgeBatchId = "";
  // 打开剔除面板时那张卡片：跨批提示（v14）只在卡片上有，不另开一次初查。
  var purgeCard = null;
  var purgeBusy = false;
  // 预填降级的短轮询：补完就停，不做常驻定时器（最多 ~30s，与后台补写同一窗口）。
  var FILL_SWEEP_LIMIT = 25;
  var fillSweepTimer = 0;
  var fillSweepCount = 0;

  function purgeCheckedIds() {
    var ids = Object.keys(purgeSelected).filter(function (id) { return purgeSelected[id]; });
    ids.sort();
    return ids;
  }

  /** 底部按钮与归零红字都按「本批实读 - 当前勾选」现算，不信服务端上次的 will_empty。 */
  function updatePurgeFooter() {
    var selected = purgeCheckedIds();
    var scanned = purgePlan ? Number(purgePlan.scanned) || 0 : 0;
    if (batchPurgeOkEl) {
      batchPurgeOkEl.disabled = purgeBusy || selected.length === 0;
      batchPurgeOkEl.textContent = "执行剔除（当前勾选 " + selected.length + " 道）";
      if (purgeBusy) {
        batchPurgeOkEl.setAttribute("aria-busy", "true");
      } else {
        batchPurgeOkEl.removeAttribute("aria-busy");
      }
    }
    if (batchPurgeEmptyEl) batchPurgeEmptyEl.hidden = !purgePlan || scanned - selected.length > 0;
  }

  function purgeReasonText(reason) {
    return reason === "batch" ? "批内重复" : "与主库重复";
  }

  function purgeKeepText(group) {
    if (group.reason === "batch") {
      return "保留录入序 #" + (group.seq_keep == null ? "?" : group.seq_keep) + "：" + String(group.keep || "");
    }
    return "主库已有：" + String(group.existing_id || "");
  }

  /** 一组重复：标题栏给全选快捷勾，keep 行只报「保留」、不给任何可勾入口。 */
  function renderPurgeGroup(group, block) {
    var drops = (group && Array.isArray(group.drop)) ? group.drop : [];
    var head = el("div", "ep-purge-head");
    head.appendChild(el("span", "ep-purge-badge", purgeReasonText(group.reason)));
    var fingerprint = String(group.fingerprint || "").slice(0, 8);
    head.appendChild(el("span", "ep-purge-meta",
      (fingerprint ? "指纹 " + fingerprint + " · " : "") + "将删 " + drops.length + " 道"));
    var selectAll = el("button", "ep-btn ep-mini-btn ep-purge-all", "全选");
    selectAll.type = "button";
    head.appendChild(selectAll);
    block.appendChild(head);
    if (group.keep || group.existing_id) {
      block.appendChild(el("p", "ep-purge-keep", purgeKeepText(group)));
    }
    var list = el("div", "ep-purge-list");
    var boxes = [];
    drops.forEach(function (rawId) {
      var id = String(rawId || "");
      var label = el("label", "ep-purge-item");
      var box = document.createElement("input");
      box.type = "checkbox";
      box.setAttribute("data-purge-id", id);
      box.checked = Boolean(purgeSelected[id]);
      box.addEventListener("change", function () {
        if (box.checked) purgeSelected[id] = true;
        else delete purgeSelected[id];
        refreshSelectAll();
        updatePurgeFooter();
      });
      boxes.push(box);
      label.appendChild(box);
      label.appendChild(el("span", "ep-purge-id", id));
      list.appendChild(label);
    });
    block.appendChild(list);

    function refreshSelectAll() {
      var checked = boxes.filter(function (box) { return box.checked; }).length;
      selectAll.textContent = checked === boxes.length ? "全不选" : "全选";
    }
    selectAll.addEventListener("click", function () {
      var allChecked = boxes.length > 0 && boxes.every(function (box) { return box.checked; });
      boxes.forEach(function (box) {
        box.checked = !allChecked;
        if (allChecked) delete purgeSelected[box.getAttribute("data-purge-id")];
        else purgeSelected[box.getAttribute("data-purge-id")] = true;
      });
      refreshSelectAll();
      updatePurgeFooter();
    });
    refreshSelectAll();
  }

  function renderPurgeBody() {
    if (batchPurgeGroupsEl) batchPurgeGroupsEl.textContent = "";
    updatePurgeFooter();
    if (!batchPurgeGroupsEl || !purgePlan) return;
    var groups = Array.isArray(purgePlan.groups) ? purgePlan.groups : [];
    var scanned = Number(purgePlan.scanned) || 0;
    var mainScanned = Number(purgePlan.main_scanned) || 0;
    // 跨批候选（v14）：只在卡片初查结论里，属于「别的批次」那一类，只提示、不剔除。
    var peers = Number((purgeCard && purgeCard.dedupe && purgeCard.dedupe.pool_redundant) || 0);
    var peerNote = peers > 0
      ? "另有 " + peers + " 道与别的批次疑似重复（跨批只提示，不进入本次剔除）。"
      : "";
    if (!groups.length) {
      if (batchPurgeSummaryEl) {
        batchPurgeSummaryEl.textContent = "本批没有可剔除的重复题（本批实读 " + scanned
          + " 道，主库 " + mainScanned + " 道已扫描）。" + peerNote;
      }
      batchPurgeGroupsEl.appendChild(el("p", "ep-purge-empty", "没有可剔除的条目。"));
      if (batchPurgeOkEl) batchPurgeOkEl.hidden = true;
      if (batchPurgeCancelEl) batchPurgeCancelEl.textContent = "关闭";
      return;
    }
    if (batchPurgeSummaryEl) {
      batchPurgeSummaryEl.textContent = "本批实读 " + scanned + " 道，主库 " + mainScanned
        + " 道已扫描；共 " + (Number(purgePlan.redundant) || 0) + " 道重复，已默认勾选 "
        + purgeCheckedIds().length + " 道。" + peerNote;
    }
    groups.forEach(function (group) {
      var block = el("div", "ep-purge-group");
      renderPurgeGroup(group, block);
      batchPurgeGroupsEl.appendChild(block);
    });
  }

  function openPurge(card) {
    var id = String((card && card.batch_id) || "");
    if (!id || purgeBusy) return;
    purgePlan = null;
    purgeSelected = {};
    purgeBatchId = id;
    purgeCard = card || null;
    if (batchPurgeSummaryEl) batchPurgeSummaryEl.textContent = "正在扫描本批重复题…";
    if (batchPurgeGroupsEl) batchPurgeGroupsEl.textContent = "";
    if (batchPurgeEmptyEl) batchPurgeEmptyEl.hidden = true;
    if (batchPurgeOkEl) {
      batchPurgeOkEl.hidden = false;
      batchPurgeOkEl.disabled = true;
      batchPurgeOkEl.textContent = "执行剔除（当前勾选 0 道）";
    }
    if (batchPurgeCancelEl) batchPurgeCancelEl.textContent = "取消";
    openModal(batchPurgeModalEl);
    return hostCall("pending.batch_duplicates", { batch_id: id }).then(function (plan) {
      if (purgeBatchId !== id) return plan;
      purgePlan = plan || {};
      var defaults = Array.isArray(purgePlan.drop_ids) ? purgePlan.drop_ids : [];
      defaults.forEach(function (rawId) { purgeSelected[String(rawId)] = true; });
      renderPurgeBody();
      return plan;
    }, function (error) {
      closeModal(batchPurgeModalEl);
      dockWarn("重复清单没拉下来：" + ((error && error.message) || "未知原因"), errorDetail(error));
      return null;
    });
  }

  /** 执行剔除：勾选集升序提交，expected_drop_ids 原样回显，勾空则显式要求剔空。 */
  function submitPurge() {
    if (purgeBusy || !purgePlan) return;
    var ids = purgeCheckedIds();
    if (!ids.length) return;
    var remain = (Number(purgePlan.scanned) || 0) - ids.length;
    purgeBusy = true;
    updatePurgeFooter();
    hostCall("pending.purge_duplicates", {
      batch_id: purgeBatchId,
      drop_ids: ids,
      expected_drop_ids: ids.slice(),
      allow_empty: remain <= 0
    }).then(function (result) {
      purgeBusy = false;
      closeModal(batchPurgeModalEl);
      var deleted = (result && Array.isArray(result.deleted)) ? result.deleted : ids;
      dock("已从批次 #" + purgeBatchId + " 剔除 " + deleted.length + " 道重复题。");
      var left = Number(result && result.new_redundant) || 0;
      if (left > 0) {
        dock("还有 " + left + " 道重复未剔除（主库组默认不勾），可重扫复核。");
      }
      refreshBatches();
    }, function (error) {
      purgeBusy = false;
      var code = String((error && (error.detailCode || error.code)) || "");
      updatePurgeFooter();
      if (code === "batch_purge_selection_stale" || code === "batch_purge_keep_selected") {
        closeModal(batchPurgeModalEl);
        dock("重复清单已变，正在重新扫描。");
        openPurge({ batch_id: purgeBatchId });
        return;
      }
      if (code === "batch_purge_empty_not_confirmed") {
        // 前后端对「是否剔空」判断不一致时，留弹窗把归零红字亮出来，绝不静默重试。
        if (batchPurgeEmptyEl) batchPurgeEmptyEl.hidden = false;
        dockWarn("服务端要求先确认把本批剔空。", errorDetail(error));
        return;
      }
      dockWarn("剔除没成功：" + ((error && error.message) || "未知原因"), errorDetail(error));
    });
  }

  if (batchPurgeCancelEl) {
    batchPurgeCancelEl.addEventListener("click", function () {
      if (!purgeBusy) closeModal(batchPurgeModalEl);
    });
  }
  if (batchPurgeOkEl) {
    batchPurgeOkEl.addEventListener("click", submitPurge);
  }

  /** 二屏抬头：当前批次号与这一批还剩几道没审（池内的另算，合起来等于总数）。 */
  function renderBatchBar() {
    if (batchNoEl) batchNoEl.textContent = "批次 #" + (state.batchId || "—");
    if (batchStatEl) {
      // 与首屏卡片同一份算法：抬头这一行只是把同一本账换个地方念，不许两处各算各的。
      var ledger = batchLedger(currentBatch(), state.items.length);
      batchStatEl.textContent = ledgerText(ledger);
      batchStatEl.setAttribute("data-pending", String(ledger.pending));
      batchStatEl.setAttribute("data-pooled", String(ledger.pooled));
      batchStatEl.setAttribute("data-stored", String(ledger.stored));
      batchStatEl.setAttribute("data-total", String(ledger.total));
    }
  }

  function setMode(mode) {
    // 六屏：list/review/pool/compare ＋ model_config/ai_config 两只配置内联视图（2026-11-19 起不再做弹窗）。
    state.mode = ["review", "pool", "compare", "model_config", "ai_config"].indexOf(mode) >= 0 ? mode : "list";
    if (root) root.setAttribute("data-mode", state.mode);
    if (batchesEl) batchesEl.hidden = state.mode !== "list";
    if (colsEl) colsEl.hidden = state.mode !== "review" && state.mode !== "compare";
    if (poolCanvasEl) poolCanvasEl.hidden = state.mode !== "pool";
    if (deps.dom.modelConfigModalEl) deps.dom.modelConfigModalEl.hidden = state.mode !== "model_config";
    if (deps.dom.aiConfigModalEl) deps.dom.aiConfigModalEl.hidden = state.mode !== "ai_config";
    onModeChange(state.mode);
  }

  function anyAutofillDegraded(cards) {
    // 判据跟着徽标住在 ui_batch_view.js：这里只问一句，免得两处各写一份。
    return (cards || []).some(function (card) { return batchViewApi.autofillPending(card); });
  }

  /**
   * 有批次还在补预填就短轮询：后台补写只改 meta_json、不推事件，列表必须自己
   * 再读一次才看得见。补完 / 超过窗口立刻停，绝不留常驻定时器。
   */
  function scheduleFillSweep(cards) {
    if (!anyAutofillDegraded(cards)) {
      if (fillSweepTimer) {
        window.clearTimeout(fillSweepTimer);
        fillSweepTimer = 0;
      }
      fillSweepCount = 0;
      return;
    }
    if (fillSweepTimer || fillSweepCount >= FILL_SWEEP_LIMIT) return;
    fillSweepTimer = window.setTimeout(function () {
      fillSweepTimer = 0;
      fillSweepCount += 1;
      refreshBatches();
    }, 1200);
  }

  /** 列表里明确还在解析（route.done===false 或已落进度但未收口的 route）的批次并入现有轮询：
   *  完成后自动重画卡片，状态标从沙漏变绿对号。排队中不单开轮询，免得失联旧批次常驻定时器。 */
  function watchRecognizing(cards) {
    if (typeof deps.watchRoute !== "function") return;
    var isRunning = (window.JzoEditorBatchView && window.JzoEditorBatchView.isRouteRunning)
      || function (route) { return Boolean(route && typeof route === "object" && route.done === false); };
    var ids = (cards || []).filter(function (card) {
      return isRunning(card && card.route);
    }).map(function (card) { return String(card.batch_id || ""); }).filter(Boolean);
    if (ids.length) deps.watchRoute(ids);
  }

  /** 重新拉一遍批次卡片：未审数、总数与「审完变灰」都以底座那边的账为准。 */
  function refreshBatches() {
    return hostCall("pending.batch_list", {}).then(function (result) {
      var cards = (result && Array.isArray(result.batches)) ? result.batches : [];
      state.batches = cards;
      renderBatchList();
      renderBatchBar();
      watchRecognizing(cards);
      var card = currentBatch();
      var runningNow = window.JzoEditorBatchView && window.JzoEditorBatchView.isRouteRunning
        && window.JzoEditorBatchView.isRouteRunning(card && card.route);
      if (state.mode === "review" && card && !card.page_only
          && Number(card.pending_count) === 0 && !state.items.length && !runningNow) {
        backToList("这一批已审完，卡片变灰沉到列表最底下。");
      }
      // 首屏要把最新的批次卡片推给辅助栏：它据此显示原文件名、标准名与公共元数据。
      if (state.mode === "list") publishSelection();
      scheduleFillSweep(cards);
      return cards;
    }).catch(function (error) {
      dockWarn("批次列表没拉下来：" + ((error && error.message) || "未知原因"), errorDetail(error));
      return [];
    });
  }

  /** 画布视图（review / list）也走宿主参数通道：辅助栏那颗【返回列表】才有路。 */
  function publishView(view) {
    hostCall("ui.params.set", {
      params: { view: view === "list" ? "list" : "review" },
      snapshot: panel.uiRevisions || {},
      plugin_id: PLUGIN_ID
    }).catch(function () { /* 参数通道没通，画布自己的落点不受影响 */ });
  }

  // ---------- 每个批次上次审到哪一题（宿主草稿代持，按 batch_id 记忆） ----------
  var BATCH_POSITIONS_KEY = "editor:v2:batch_positions";
  var BATCH_POSITIONS_LIMIT = 60;
  var batchPositions = null;
  var batchPositionsReady = null;

  function loadBatchPositions() {
    if (batchPositionsReady) return batchPositionsReady;
    batchPositionsReady = hostCall("draft.load", { key: BATCH_POSITIONS_KEY }).then(function (result) {
      var value = result && result.value;
      batchPositions = value && typeof value === "object" && !Array.isArray(value) ? value : {};
      return batchPositions;
    }).catch(function () {
      batchPositions = batchPositions || {};
      batchPositionsReady = null;
      return batchPositions;
    });
    return batchPositionsReady;
  }

  /** 记下当前批次审到第几题（优先按 pending_id 认题，题序变了也不至于串题）。 */
  function rememberBatchPosition() {
    var batchId = String(state.batchId || "");
    var item = state.items[state.active];
    if (!batchId || !item) return Promise.resolve(null);
    return loadBatchPositions().then(function (map) {
      map[batchId] = {
        pending_id: String(item.pendingId || ""),
        key: String(item.key || ""),
        index: Math.max(0, Number(state.active) || 0),
        saved_at: Date.now()
      };
      var keys = Object.keys(map);
      if (keys.length > BATCH_POSITIONS_LIMIT) {
        keys.sort(function (a, b) {
          return (Number(map[a] && map[a].saved_at) || 0) - (Number(map[b] && map[b].saved_at) || 0);
        });
        keys.slice(0, keys.length - BATCH_POSITIONS_LIMIT).forEach(function (key) {
          delete map[key];
        });
      }
      return hostCall("draft.save", { key: BATCH_POSITIONS_KEY, value: map });
    }).catch(function () { return null; });
  }

  function lookupBatchPosition(batchId) {
    var id = String(batchId || "");
    if (!id) return Promise.resolve(null);
    return loadBatchPositions().then(function (map) { return map[id] || null; });
  }

  /** 上次记的题还在 → 用它；被删了 → 同序号；都没有 → 第一题。 */
  function savedIndexFor(saved) {
    if (!saved || !state.items.length) return 0;
    var pendingId = String(saved.pending_id || "");
    var key = String(saved.key || "");
    for (var index = 0; index < state.items.length; index += 1) {
      var item = state.items[index];
      if (pendingId && String(item.pendingId || "") === pendingId) return index;
      if (!pendingId && key && String(item.key || "") === key) return index;
    }
    var raw = Number(saved.index);
    return raw >= 0 && raw < state.items.length ? raw : 0;
  }

  /** 点开一个批次：中转站里那一批的待审题直接铺进三栏。 */
  function openBatch(batchId) {
    var id = String(batchId || "");
    if (!id) return Promise.resolve(null);
    // 没走列表直接切到另一批时，先把当前这批审到哪题记下来。
    if (state.mode === "review" && state.batchId && String(state.batchId) !== id) {
      rememberBatchPosition();
    }
    return hostCall("pending.list", { batch_id: id }).then(function (result) {
      var rows = (result && Array.isArray(result.items)) ? result.items : [];
      var pages = (result && Array.isArray(result.page_images)) ? result.page_images : [];
      state.batchId = id;
      // PDF 原卷批次：左栏整卷铺页图，老师像翻 PDF 一样往下滚着框选。
      state.pageImages = pages;
      state.scanBatch = Boolean(result && (result.scan_batch || result.page_only))
        || (!rows.length && pages.length > 0);
      // 解析路由体检（终极军令 任务二）：通道与乱码提示照实转达，绝不自动调 AI。
      state.route = (result && result.route && typeof result.route === "object") ? result.route : {};
      // F5 后重开仍在跑的批次：路由明确未完成才恢复观看，已完成/无路由不添定时器。
      var runningRoute = window.JzoEditorBatchView && window.JzoEditorBatchView.isRouteRunning
        ? window.JzoEditorBatchView.isRouteRunning(state.route)
        : state.route.done === false;
      if (runningRoute && typeof deps.watchRoute === "function") {
        deps.watchRoute([id]);
      }
      state.items = rows.map(function (row, index) {
        var doc = (row && row.question) || {};
        var item = makeItem(doc, buildExamSource(doc), index);
        item.pendingId = String((row && row.id) || "");
        item.batchId = String((row && row.batch_id) || id);
        item.assets = Array.isArray(row.assets) ? row.assets : [];
        // 原卷页属批次层：优先按页号匹配 page.page，页签不连续也不会错页。
        var pageNo = Number(row && row.page_no) || 1;
        var page = null;
        for (var pageIndex = 0; pageIndex < pages.length; pageIndex += 1) {
          if (Number(pages[pageIndex] && pages[pageIndex].page) === pageNo) {
            page = pages[pageIndex];
            break;
          }
        }
        if (!page) page = pages[pageNo - 1] || pages[0] || null;
        item.pageImage = page && page.uri
          ? { uri: String(page.uri), page: Number(page.page) || pageNo }
          : null;
        item.status = "pending";
        return item;
      });
      state.active = 0;
      state.dirty = false;
      setMode("review");
      publishView("review");
      renderBatchBar();
      onBatchPages(id, pages);
      return lookupBatchPosition(id).then(function (saved) {
        // 首次点进这一批 → 第一题顶部；上次审过 → 回到上次那道题（第 10 题就是第 10 题）。
        state.active = savedIndexFor(saved);
        resetScroll();
        renderAll();
        if (state.active > 0) jumpTo(state.active);
        publishSelection();
        noteActivity();
        // PDF 原卷批次：左栏整卷页图就是老师的唯一入口，必须当场指路。
        if (state.scanBatch) {
          var count = state.items.length;
          dock("这一批按原卷大图导入：已铺开 " + pages.length + " 页原卷，"
            + (count
              ? "已按整卷识别建 " + count + " 题；可在原卷视图对照核对，缺题点【新增切题】。"
              : "题目将在整卷识别完成后到位；补题可在原卷视图点【新增切题】。"));
        }
        // 乱码 / 纯扫描件：底座只给提示、不自动调模型，要不要 AI 由老师点按钮决定。
        if (state.route.note) {
          dock("解析路由：" + state.route.note, state.route.garbled ? "warn" : "info");
        }
        // 识别错得再离谱也照切不误：只在底部日志留一行警告，绝不在画布上弹红窗。
        var broken = state.items.filter(function (item) { return parsedOf(item).errors.length > 0; });
        if (broken.length) {
          dockWarn("批次 " + id + " 里有 " + broken.length + " 题识别有出入，已照原样切进来。");
        }
        return state.items;
      });
    }).catch(function (error) {
      dockWarn("批次 " + id + " 切不进来：" + ((error && error.message) || "未知原因"), errorDetail(error));
      return null;
    });
  }

  /** 回批次列表。走之前把改过的题静默存回中转池，别让老师的改动随界面一起没了。 */
  function backToList(note, fromHost) {
    var leaving = state.mode === "review";
    setMode("list");
    if (leaving) {
      // 退出前记住这一批审到哪题；下次再点进同一批直接回到这道题。
      rememberBatchPosition();
      stashBeforeLeave();
    }
    // 辅助栏点的那一下已经走过宿主广播，画布不必把同样的意思再发一遍。
    if (!fromHost) publishView("list");
    // 先用本地缓存的批次卡片把 list 选区发出去：右栏立刻清掉上一题的编辑面，
    // 不必等 batch_list 这次网络往返回来。
    publishSelection();
    refreshBatches();
    if (note) dock(note);
  }

  // 自动暂存只该覆盖「元数据/题面」：以池子里的旧文档为底，逐字保留
  // questionFromParsed 不认识、但底座照收的字段（tags / meta / level / ...）。
  // 合并口径住在 core_doc_merge.js：主保存链（core_save）、单题入库（ui_approve）
  // 与本模块用的是同一份实现，三处各写一份早晚有一处先长出毛病。
  function mergeStashDoc(base, rebuilt) {
    return global.JzoEditorDocMerge.mergeDoc(base, rebuilt);
  }

  /**
   * 一道题存回中转池：带 pending_id 就是原地更新，池子里不会多出一道重影。
   * silent=true 时不打扰老师（自动保存与离开前兜底走这条）。
   * skipValidation=true 只给「补配图」用：缺答案不该把刚切好的图挡在池子外面。
   */
  function stashOne(item, meta, silent, skipValidation, pageNo) {
    var parsed = parseExamSource(item.source);
    var doc = mergeStashDoc(item.question, questionFromParsed(item, parsed, meta || {}));
    var problems = skipValidation ? [] : validateForSave(doc, parsed, meta || {});
    if (problems.length) {
      var reason = problems.slice(0, 3).join("；");
      if (!silent) panelSay("这一题还存不进去：" + reason, "warn", "invalid");
      return Promise.resolve({ ok: false, message: reason });
    }
    var entry = { pending_id: item.pendingId || "", question: doc };
    // 重新切题把这道题换到另一页时，连同页号一起落草稿；刷新后页框与题图才对得上。
    if (Number(pageNo) > 0) entry.page_no = Math.floor(Number(pageNo));
    var payload = { questions: [entry] };
    // 刚切出来的图：字节随草稿一起进池子，落 pending_assets/，主库一个字节都不碰。
    if (item.cropAsset && item.cropAsset.data_url) {
      payload.questions[0].assets = [{
        id: String(item.cropAsset.id || ""),
        data_url: String(item.cropAsset.data_url || "")
      }];
    }
    if (item.batchId) payload.batch_id = item.batchId;
    return hostCall("pending.save_draft", payload).then(function (result) {
      item.dirty = false;
      // 基线跟着存下去的那一份走：老师改完答案再存，来源标记才不会借旧文档复活。
      global.JzoEditorDocMerge.rememberSaved(item, doc);
      if (!item.pendingId && result && Array.isArray(result.saved_ids) && result.saved_ids[0]) {
        item.pendingId = String(result.saved_ids[0]);
        item.batchId = String(result.batch_id || item.batchId || "");
      }
      if (!silent) {
        panelSay("已存为待审（池子编号 " + (item.pendingId || "—") + "）。", "ok", "stashed");
        dock("一道题已存进中转站（待审核池）。");
      }
      return { ok: true, result: result };
    }, function (error) {
      var text = (error && error.message) || "未知原因";
      if (!silent) {
        panelSay("存为待审失败：" + text, "error", "failed");
        dockWarn("存为待审失败：" + text, errorDetail(error));
      }
      return { ok: false, message: text, detail: errorDetail(error) };
    });
  }

  /** 离开审核界面之前，把改过的题一次批量静默存回中转池（只发一次请求，不逐题触发事件）。 */
  function stashBeforeLeave() {
    var targets = state.items.filter(function (item) { return item.pendingId && item.dirty; });
    if (!targets.length) return Promise.resolve(null);
    return loadMetaDraft().then(function () {
      var questions = [];
      var saved = [];
      targets.forEach(function (target) {
        var meta = metaFor(target, {});
        var parsed = parseExamSource(target.source);
        var doc = mergeStashDoc(target.question, questionFromParsed(target, parsed, meta));
        if (validateForSave(doc, parsed, meta).length) return;
        var entry = { pending_id: target.pendingId || "", question: doc };
        if (target.cropAsset && target.cropAsset.data_url) {
          entry.assets = [{
            id: String(target.cropAsset.id || ""),
            data_url: String(target.cropAsset.data_url || "")
          }];
        }
        questions.push(entry);
        saved.push({ target: target, doc: doc });
      });
      if (!questions.length) return null;
      var payload = { questions: questions };
      if (targets[0].batchId) payload.batch_id = targets[0].batchId;
      return hostCall("pending.save_draft", payload).then(function (result) {
        saved.forEach(function (entry) {
          entry.target.dirty = false;
          global.JzoEditorDocMerge.rememberSaved(entry.target, entry.doc);
        });
        return result;
      }, function () {
        // 批量被拒（某一条契约不合规会整单 422）：退回逐题兜底，能存的先存。
        return targets.reduce(function (chain, target) {
          return chain.then(function () {
            return stashOne(target, metaFor(target, {}), true);
          });
        }, Promise.resolve(null));
      });
    }).catch(function () { return null; });
  }

    var IDLE_MS = coreState.IDLE_MS;
    var IDLE_TICK_MS = coreState.IDLE_TICK_MS;
  // ---------- 防呆：三分钟没人碰就静默存回中转池 ----------
  var lastActivityAt = Date.now();
  var idleTimer = 0;
  var idleBusy = false;

  function noteActivity() {
    lastActivityAt = Date.now();
  }

  /** 探针专用：把闲置时钟直接拨到「已经超时」，好验证三分钟那道闸门真的会落。 */
  function markIdleDue() {
    lastActivityAt = Date.now() - IDLE_MS - 1000;
  }

  function startIdleWatch() {
    if (idleTimer) return;
    idleTimer = window.setInterval(function () {
      if (state.slot !== "stage.center" || state.mode !== "review" || idleBusy) return;
      if (!state.items.length) return;
      if (Date.now() - lastActivityAt < IDLE_MS) return;
      autoSaveIdle();
    }, IDLE_TICK_MS);
  }

  /** 长时间无操作 → 静默存回中转池，只在底部日志留一行灰字，绝不弹窗抢老师。 */
  function autoSaveIdle() {
    if (settings && settings.autosaveOn() === false) {
      lastActivityAt = Date.now();
      return;
    }
    var item = state.items[state.active];
    if (!item || !item.pendingId) return;
    idleBusy = true;
    loadMetaDraft().then(function () {
      return stashOne(item, metaFor(item, {}), true);
    }).then(function (outcome) {
      idleBusy = false;
      lastActivityAt = Date.now();
      if (outcome && outcome.ok) {
        dock("检测到长时间无操作，已自动存入待审核池。", "note");
      } else {
        dockWarn("自动存入待审核池没成功：" + ((outcome && outcome.message) || "未知原因"),
          (outcome && outcome.detail) || "");
      }
    }, function () {
      idleBusy = false;
    });
  }

  /** 关闭或刷新页面时的兜底：不等草稿往返，直接把当前题存回中转池。 */
  function stashOnUnload() {
    var item = state.items[state.active];
    if (!item || !item.pendingId) return;
    var meta = metaFor(item, {});
    var parsed = parseExamSource(item.source);
    var doc = mergeStashDoc(item.question, questionFromParsed(item, parsed, meta));
    if (validateForSave(doc, parsed, meta).length) return;
    var payload = { questions: [{ pending_id: item.pendingId, question: doc }] };
    if (item.batchId) payload.batch_id = item.batchId;
    hostCall("pending.save_draft", payload).catch(function () { /* 页面已经在关了 */ });
  }

  /** 中转站动了：保存与删除会把题从池子里带走，画布得把那几道撤下来；暂存只是改内容，不撤。 */
  function onPendingUpdated(payload) {
    var action = String((payload && payload.action) || "");
    var ids = (payload && Array.isArray(payload.pending_ids)) ? payload.pending_ids : [];
    if ((action === "approve" || action === "delete") && ids.length) {
      var before = state.items.length;
      state.items = state.items.filter(function (item) {
        return ids.indexOf(String(item.pendingId)) < 0;
      });
      if (state.items.length !== before) {
        if (state.active >= state.items.length) state.active = Math.max(0, state.items.length - 1);
        renderBatchBar();
        renderAll();
        publishSelection();
      }
    }
    refreshBatches();
  }

  // 开机：三颗排序/筛选钮钉上、再取回上次的选择，整块归 ui_batch_view.js。
  // 草稿晚到也不闪：默认值（时间 ▼ / 全部）本来就是老师最熟的旧顺序。
  // 标题下那行说明已从 index.html 删掉，不再需要开机后去撤。
  batchViewApi.boot();

    return {
      autoSaveIdle: autoSaveIdle,
      idleBusy: idleBusy,
      idleTimer: idleTimer,
      lastActivityAt: lastActivityAt,
      markIdleDue: markIdleDue,
      noteActivity: noteActivity,
      onPendingUpdated: onPendingUpdated,
      startIdleWatch: startIdleWatch,
      stashOnUnload: stashOnUnload,
      // 日期格式化与它的星期表都搬去了 ui_batch_view.js，这里原样透出给探针。
      WEEKDAYS: batchViewApi.WEEKDAYS,
      backToList: backToList,
      batchStamp: batchViewApi.batchStamp,
      // 收集筐的删除钮复用批次列表同一只垃圾桶图标（一处画法，两处使用）。
      batchIcon: batchViewApi.batchIcon,
      currentBatch: currentBatch,
      loadForEdit: loadForEdit,
      openBatch: openBatch,
      rememberBatchPosition: rememberBatchPosition,
      lookupBatchPosition: lookupBatchPosition,
      publishView: publishView,
      refreshBatches: refreshBatches,
      renderBatchBar: renderBatchBar,
      renderBatchList: renderBatchList,
      setMode: setMode,
      stashBeforeLeave: stashBeforeLeave,
      stashOne: stashOne,
    };
  }

  global.JzoEditorBatches = { create: create };
})(window);
