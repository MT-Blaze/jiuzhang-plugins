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
    // 可选的整批删除按钮：交进来就画，没交就当这颗按钮不存在（模块可整块下架）。
    var renderDeleteBatchButton = deps.renderDeleteBatchButton || function () {};
    // 可选的失败徽标+清单（失败显性化卡）：同上，没交就当不存在。
    var renderBatchFailure = deps.renderBatchFailure || function () {};
    var root = deps.dom.root;
    var state = coreState.state;
    var toast = deps.toast;
    var validateForSave = deps.validateForSave;

    // ---------- 批次卡片的一行式工具条（2026-12-07 用户拍板） ----------
    // 三颗动作按钮只留图标，文字进 title / aria-label；图标是手写路径的内联 SVG。
    // W3C 的 SVG 命名空间标识符不是网络地址（浏览器不会去取），拼出来免得被当成外链。
    var ICON_NS = "http" + "://www.w3.org/2000/svg";
    var ICON_PATHS = {
      // 删除重复：两份重叠方框＋斜杠；删除批次：垃圾桶；重新识别：循环箭头。
      dedupe: "M8 8V5.5A1.5 1.5 0 0 1 9.5 4h9A1.5 1.5 0 0 1 20 5.5v9a1.5 1.5 0 0 1-1.5 1.5H16"
        + "M4 9.5A1.5 1.5 0 0 1 5.5 8h9A1.5 1.5 0 0 1 16 9.5v9a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 4 18.5z"
        + "M4 20 20 4",
      trash: "M4 7h16M9.5 4.5h5V7h-5z"
        + "M6.5 7l.9 12.1A1.9 1.9 0 0 0 9.3 21h5.4a1.9 1.9 0 0 0 1.9-1.9L17.5 7M10 11v6M14 11v6",
      return: "M3 12a9 9 0 0 1 15.3-6.4L21 8M21 3v5h-5"
    };
    // 排序与「只看未完成」交宿主草稿代持（draft.save / draft.load）；插件不碰本地存储、不出网。
    var BATCH_VIEW_DRAFT_KEY = "editor:v2:batch_view";
    var SORT_DEFAULT_DIR = { time: "desc", name: "asc" };
    var SORT_LABELS = { time: "时间", name: "名称" };
    var batchView = { key: "time", dir: "desc", filter: "all" };
    var sortButtons = {};
    // 中文卷名按拼音序（ICU 的 zh-Hans-CN 规则）；不自己造比较函数。
    var zhCollator = null;
    try {
      zhCollator = new window.Intl.Collator("zh-Hans-CN", { numeric: true, sensitivity: "base" });
    } catch (error) {
      zhCollator = null;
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
      // 题库点「去编辑」是从批次列表外直接跳进二屏：先把三栏露出来。
      setMode("review");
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

  // ---------- 审核台（军令 #24）：首屏批次列表，二屏三栏审核 ----------
  var WEEKDAYS = "日一二三四五六";

  /**
   * 完整时刻 → 「2024-10-31-星期四-15:30:27」。只进日期的 title / 读屏标签，不做时区换算。
   *
   * 卡片上只画到「日」，秒必须在这一格留着：同一天解析的两批要能分辨先后，
   * 悬停看到的这一串就是库里的 started_at 原值（到秒）。
   */
  function batchStamp(createdAt) {
    var text = String(createdAt == null ? "" : createdAt);
    var hit = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(text);
    if (!hit) return text.slice(0, 19) || "时间未知";
    var day = new Date(Number(hit[1]), Number(hit[2]) - 1, Number(hit[3]));
    return hit[1] + "-" + hit[2] + "-" + hit[3] + "-星期" + WEEKDAYS.charAt(day.getDay())
      + "-" + hit[4] + ":" + hit[5] + (hit[6] ? ":" + hit[6] : "");
  }

  /**
   * 卡片上的日期：「12-07」；跨年才带年份「2025-12-07」。
   *
   * 只截到「日」：同一天解析的批次显示同一个日期，谁先谁后由列表顺序承担
   * （排序仍按完整时刻比，精确到秒）。完整时刻在 title 与读屏标签里，卡片上不显示。
   */
  function batchDateLabel(moment) {
    var text = String(moment == null ? "" : moment);
    var hit = /^(\d{4})-(\d{2})-(\d{2})/.exec(text);
    if (!hit) return text.slice(0, 10) || "时间未知";
    // 今年内不写年份：一年里的批次都是「月-日」，扫一列就够认。
    return hit[1] === String(new Date().getFullYear())
      ? hit[2] + "-" + hit[3]
      : hit[1] + "-" + hit[2] + "-" + hit[3];
  }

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

  /**
   * 3.1a 后台初查的显形：只在批次卡片上补一行**文字**，不加按钮、不弹窗、不加占位页。
   *
   * 三态文案（军令 #31 台账 ⑧.1/⑧.2）：
   * - `done` 且扫出冗余 → 红字两栏，条数与【剔除重复】弹窗的默认勾选集同源同尺；
   * - `pending` → 加载态（`aria-busy`），底座还没扫完；
   * - `failed` → 主库读不通，如实报「未完成」并提醒存入前仍会强校验。
   * **任何路径都不许写「没有重复」**：`done` 且冗余为 0 时这一行干脆不出，
   * 终局裁决永远在老师点【存入主库】那次强校验，卡片不作免检承诺。
   */
  function renderBatchDedupe(card, row) {
    var info = (card && card.dedupe && typeof card.dedupe === "object") ? card.dedupe : {};
    var status = String(info.status || "pending");
    var text = "";
    var loading = false;
    if (status === "done") {
      var redundant = Number(info.redundant) || 0;
      if (redundant <= 0) return;
      text = "后台初查：疑似重复 " + redundant + " 道"
        + "（批内重复 " + (Number(info.batch_redundant) || 0) + " 题"
        + " / 主库已有 " + (Number(info.bank_redundant) || 0) + " 题）"
        + "，已初查 " + (Number(info.scanned) || 0) + " 题，仍待你拍板";
    } else if (status === "failed") {
      text = "初查未完成（主库读不通），存入前仍会强校验";
    } else {
      text = "初查结果未出，存入前仍会强校验";
      loading = true;
    }
    // 卡片只有一行：徽标压成「疑重 3」/「初查未完成」，完整那句搬进 title 与读屏标签。
    var shortText = status === "done"
      ? "疑重 " + (Number(info.redundant) || 0)
      : (status === "failed" ? "初查未完成" : "初查中…");
    var note = el("span", "ed-batch-dedupe", shortText);
    note.setAttribute("data-dedupe-status", status);
    note.title = text;
    note.setAttribute("aria-label", text);
    if (loading) note.setAttribute("aria-busy", "true");
    row.appendChild(note);
  }

  /**
   * 预填降级的显形（2026-12-06）：字典慢过 100ms 预算时，这一批只写进了文件名
   * 规则命中的值，学校 / 地区 / 考试层级还在后台补。给一行文字状态，别让老师
   * 以为永远填不上；补完由 refreshBatches 的短轮询自动重画。
   */
  function autofillPending(card) {
    var meta = card && card.meta;
    var block = meta && meta.autofill;
    if (!block || !block.degraded) return false;
    var hasRegion = Boolean(meta.region_id || meta.region);
    var hasSchool = Boolean(meta.school_id
      || (Array.isArray(meta.school_ids) && meta.school_ids.length));
    var hasLevel = Boolean(meta.exam_level_id || meta.exam_level);
    return !(hasRegion && hasSchool && hasLevel);
  }

  function renderBatchAutofill(card, row) {
    if (!autofillPending(card)) return;
    var full = fillSweepCount >= FILL_SWEEP_LIMIT
      ? "元数据补全超时，请手动填写"
      : "元数据补全中…";
    var note = el("span", "ed-batch-fill",
      fillSweepCount >= FILL_SWEEP_LIMIT ? "补全超时" : "补全中…");
    note.setAttribute("data-autofill-status", "degraded");
    note.setAttribute("role", "status");
    note.title = "字典刚就绪：学校 / 地区 / 考试层级正在后台补全，完成后这一行会自动更新（" + full + "）";
    note.setAttribute("aria-label", full);
    row.appendChild(note);
  }

  // ---------- 一行式批次卡：内联图标、排序、只看未完成 ----------

  /** 内联 SVG 图标（24 网格，描边吃 currentColor；不引外部图标库、不出网）。 */
  function batchIcon(kind) {
    var svg = document.createElementNS(ICON_NS, "svg");
    svg.setAttribute("class", "ed-batch-icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "20");
    svg.setAttribute("height", "20");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.8");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    var path = document.createElementNS(ICON_NS, "path");
    path.setAttribute("d", ICON_PATHS[kind] || "");
    svg.appendChild(path);
    return svg;
  }

  /** 删除 / 重新识别由兄弟模块渲染：文字换图标，文字搬进 title 与 aria-label；
   *  等待期它们会改 textContent，MutationObserver 把图标补回，等待文案留在 title。 */
  function iconizeBatchButton(button, kind) {
    if (!button) return;
    var label = String(button.textContent || "").trim();
    if (label && !button.title) button.title = label;
    if (label && !button.getAttribute("aria-label")) button.setAttribute("aria-label", label);
    button.setAttribute("data-icon", kind);
    function paint() {
      if (button.getAttribute("data-icon") !== kind) return;
      var busy = String(button.textContent || "").trim();
      if (busy && busy !== label) button.title = busy;
      if (button.querySelector("svg.ed-batch-icon")) return;
      while (button.firstChild) button.removeChild(button.firstChild);
      button.appendChild(batchIcon(kind));
    }
    paint();
    if (typeof window.MutationObserver !== "function") return;
    var observer = new window.MutationObserver(function () {
      observer.disconnect(); paint();
      observer.observe(button, { childList: true, characterData: true, subtree: true });
    });
    observer.observe(button, { childList: true, characterData: true, subtree: true });
  }

  /**
   * 卷名：原文件名优先，老批次才退到批次标签（标签本身就是时间戳）。
   *
   * 两样都没有的畸形批次也不再拿「批次 #B-001」顶上：批次编号不再显示，
   * 缺名字就如实写「未命名卷」，编号只留在 title / 读屏与日志里。
   */
  function batchNameOf(card) {
    return String(card.source_name || card.label || "未命名卷");
  }

  /** 审核完成＝待审归零且不是纯图卷待框选（与卡片变灰同一判据）。 */
  function batchDone(card) {
    return (Number(card.pending_count) || 0) === 0 && !card.page_only;
  }

  /** 名称列：中文按拼音序（zh-Hans-CN），数字按数值；不自己造比较函数。 */
  function compareBatchName(left, right) {
    var a = batchNameOf(left), b = batchNameOf(right);
    return zhCollator ? zhCollator.compare(a, b) : a.localeCompare(b, "zh-Hans-CN");
  }

  /**
   * 排序用的完整时刻（秒级）：开始解析的时刻为准，老批次才退到建批次时刻。
   *
   * 卡片上只画到「日」，排序一点精度都不砍——同一天的两批照样能分出先后。
   */
  function batchSortTime(card) {
    return String((card && (card.parse_started_at || card.created_at)) || "");
  }

  function compareBatchCards(left, right) {
    var order = batchView.key === "name"
      ? compareBatchName(left, right)
      : batchSortTime(left).localeCompare(batchSortTime(right));
    if (batchView.dir === "desc") order = -order;
    if (order) return order;
    // 同名 / 同一秒的两批固定「新的在前」，两次绘制不会互换位置。
    var newest = batchSortTime(right).localeCompare(batchSortTime(left));
    if (newest) return newest;
    return -String(left.batch_id || "").localeCompare(String(right.batch_id || ""));
  }

  function saveBatchView() {
    hostCall("draft.save", { key: BATCH_VIEW_DRAFT_KEY,
      value: { key: batchView.key, dir: batchView.dir, filter: batchView.filter } })
      .catch(function () { /* 草稿代持失败只影响下次开机，不拦当场排序 */ });
  }

  /** 时间 / 名称：点同一颗翻转升降序，换一颗按该列默认方向重排。 */
  function chooseBatchSort(key) {
    if (!Object.prototype.hasOwnProperty.call(SORT_DEFAULT_DIR, key)) return;
    if (batchView.key === key) batchView.dir = batchView.dir === "asc" ? "desc" : "asc";
    else { batchView.key = key; batchView.dir = SORT_DEFAULT_DIR[key]; }
    paintBatchView();
    renderBatchList();
    saveBatchView();
  }

  /** 第三颗：整批已审完的藏起来，只留还没审完的（不渲染，不是挪到末尾）。 */
  function toggleOnlyPending() {
    batchView.filter = batchView.filter === "pending" ? "all" : "pending";
    paintBatchView();
    renderBatchList();
    saveBatchView();
  }

  function paintBatchView() {
    Object.keys(SORT_LABELS).forEach(function (key) {
      var button = sortButtons[key];
      if (!button) return;
      var active = batchView.key === key;
      var tail = active ? "（当前" + (batchView.dir === "asc" ? "升序" : "降序") + "，再点反向）" : "";
      button.textContent = SORT_LABELS[key]
        + (active ? (batchView.dir === "asc" ? " ▲" : " ▼") : "");
      button.className = "ed-batch-sort" + (active ? " is-active" : "");
      button.setAttribute("aria-pressed", active ? "true" : "false");
      button.setAttribute("data-sort-dir", active ? batchView.dir : "");
      button.title = "按" + SORT_LABELS[key] + "排序" + tail;
      button.setAttribute("aria-label", button.title);
    });
    var only = sortButtons.filter;
    if (!only) return;
    var on = batchView.filter === "pending";
    only.className = "ed-batch-sort ed-batch-only-pending" + (on ? " is-active" : "");
    only.textContent = "只看未完成" + (on ? " ✓" : "");
    only.setAttribute("aria-pressed", on ? "true" : "false");
    only.title = on ? "当前只看未审完的批次；再点恢复全部" : "隐藏已审完的批次，只看未审完";
    only.setAttribute("aria-label", only.title);
  }

  /** 标题行右端的三颗轻量钮（时间 / 名称 / 只看未完成），与模型配置同一行。 */
  function installBatchView() {
    var head = batchesEl && batchesEl.querySelector(".ed-batches-head");
    if (!head) return;
    var group = el("div", "ed-batch-sort-group");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "批次排序与筛选");
    Object.keys(SORT_LABELS).forEach(function (key) {
      var button = el("button", "ed-batch-sort");
      button.type = "button";
      button.setAttribute("data-sort", key);
      button.addEventListener("click", function () { chooseBatchSort(key); });
      sortButtons[key] = button;
      group.appendChild(button);
    });
    var only = el("button", "ed-batch-sort ed-batch-only-pending");
    only.type = "button";
    only.setAttribute("data-filter", "pending");
    only.addEventListener("click", toggleOnlyPending);
    sortButtons.filter = only;
    group.appendChild(only);
    head.appendChild(group);
    paintBatchView();
  }

  /** 标题下那行操作说明整行撤除（2026-12-07）：把高度留给卡片。 */
  function removeBatchHint() {
    var hint = document.getElementById("edBatchesHint");
    if (hint && hint.parentNode) hint.parentNode.removeChild(hint);
  }

  /** 只认两种排序键 / 两种方向 / 两种筛选；草稿写坏就回默认。 */
  function sanitizeBatchView(raw) {
    var source = (raw && typeof raw === "object") ? raw : {};
    var key = (source.key === "time" || source.key === "name") ? source.key : "time";
    var dir = (source.dir === "asc" || source.dir === "desc") ? source.dir : SORT_DEFAULT_DIR[key];
    return { key: key, dir: dir, filter: source.filter === "pending" ? "pending" : "all" };
  }

  /**
   * 首屏：批次列表。一张卡片只用一行：
   *
   *   卷名 ………… [疑重][初查未完成][待审 3/22]  12-07  [⧉][🗑][↻]
   *
   * 左边卷名吃掉余宽；右端依次是状态徽标、待审 N/M、日期、三颗图标按钮。日期是
   * 固定的一列，所有卡片的日期竖直对齐。日期＝这一批**开始解析**的那一天（底座给
   * `parse_started_at`，老批次才退到 `created_at`）：不显示时分、不显示批次号、
   * 不显示池内 / 已保存 / 已裁删的账。审完的整行变灰、点不动。
   *
   * 排序与「只看未完成」都在内存里做（批次数最多几十条，一次 batch_list 就全拿到了），
   * 选择由宿主草稿代持，下次开机照旧。被筛掉的卡片不渲染，不是挪到列表末尾。
   */
  function renderBatchList() {
    if (!batchListEl) return;
    batchListEl.textContent = "";
    var all = state.batches.slice();
    var cards = all.filter(function (card) {
      return batchView.filter !== "pending" || !batchDone(card);
    });
    cards.sort(compareBatchCards);
    cards.forEach(function (card) {
      var pending = Number(card.pending_count) || 0;
      var total = Number(card.total) || 0;
      var pageOnly = Boolean(card.page_only);
      var done = pending === 0 && !pageOnly;
      var row = el("div", "ed-batch-row");
      row.setAttribute("data-batch", String(card.batch_id || ""));
      row.setAttribute("data-done", done ? "true" : "false");
      row.setAttribute("data-page-only", pageOnly ? "true" : "false");
      var open = el("button", "ed-batch-open");
      open.type = "button";
      var ledger = batchLedger(card, pending);
      if (done) {
        open.disabled = true;
        open.setAttribute("aria-disabled", "true");
        open.setAttribute("aria-label", "批次 " + card.batch_id + " 已审完，" + ledgerText(ledger) + "，只看不能进");
      } else {
        open.setAttribute("aria-label", "批次 " + card.batch_id + "，" + ledgerText(ledger) + "，点开审核");
        open.addEventListener("click", function () { openBatch(card.batch_id); });
      }
      // 卷名吃掉整行余宽；徽标 / 待审 / 日期 / 三颗图标都由 layout.css 的 order 排在右边。
      var main = el("span", "ed-batch-main");
      main.appendChild(el("span", "ed-batch-name", batchNameOf(card)));
      open.appendChild(main);
      row.appendChild(open);
      // 三颗动作按钮统一放进一个固定宽的槽（见 layout.css 的 .ed-batch-actions）：
      // 有的批次没有【剔除重复】（待审已归零）或没有【重新识别】（没有原卷副本），
      // 位子照样留着——否则日期列会跟着按钮多少左右乱跳，日期就对不成一条竖线。
      var actions = el("span", "ed-batch-actions");
      if (!done && pending >= 1) {
        renderBatchDedupe(card, row);
        var purge = el("button", "ed-batch-purge");
        purge.type = "button";
        purge.title = "剔除重复：批内重复默认勾选，主库重复另列";
        purge.setAttribute("aria-label", "批次 " + card.batch_id + " 一键剔除重复题");
        purge.setAttribute("data-icon", "dedupe");
        purge.appendChild(batchIcon("dedupe"));
        purge.addEventListener("click", function () { openPurge(card); });
        actions.appendChild(purge);
      }
      // 删除整批 / 重新识别：兄弟模块各自渲染（它们只往传进来的容器里 append），
      // 这里把容器换成动作槽，按钮数随批次变、槽宽不变。
      renderDeleteBatchButton(card, actions);
      // 失败徽标与清单：独立渲染，下架与否只动这一行。
      renderBatchFailure(card, row);
      // 预填降级：还在后台补学校 / 地区 / 考试层级的那一批，挂一个小徽标。
      renderBatchAutofill(card, row);
      row.appendChild(actions);
      iconizeBatchButton(row.querySelector(".btn-delete-batch"), "trash");
      iconizeBatchButton(row.querySelector(".btn-return-batch"), "return");
      // 右端那一列：徽标（order 2）→ 待审 N/M（3）→ 日期（4）→ 三颗图标（5）。
      // 待审贴着日期，老师最关心的数字和「哪一天解析的」一眼同框。
      var right = el("span", "ed-batch-right");
      if (pageOnly) {
        // 纯图片卷：还没有题，右侧说的是「原卷几页、等你框选」，不是 0/0。
        right.appendChild(el("span", "ed-batch-label", "原卷 "));
        right.appendChild(el("span", "ed-batch-num", String(Number(card.page_count) || 0)));
        right.appendChild(el("span", "ed-batch-sep", " 页 · "));
        right.appendChild(el("span", "ed-batch-label", "待框选"));
      } else {
        right.appendChild(el("span", "ed-batch-label", "待审 "));
        right.appendChild(el("span", "ed-batch-num", String(pending)));
        right.appendChild(el("span", "ed-batch-sep", " / "));
        right.appendChild(el("span", "ed-batch-num ed-batch-total", String(total)));
        if (done && !ledger.pooled) right.appendChild(el("span", "ed-batch-check", "✅"));
      }
      row.appendChild(right);
      // 日期只画到「日」（跨年才带年份）；完整时刻留给 title 与读屏标签。
      var startedAt = String(card.parse_started_at || card.created_at || "");
      var stamp = el("span", "ed-batch-time", batchDateLabel(startedAt));
      stamp.title = "开始解析：" + batchStamp(startedAt);
      stamp.setAttribute("aria-label", stamp.title);
      row.appendChild(stamp);
      // 行改成了 div（多颗按钮后按钮不能再套按钮），整行的内边距与缝隙就没人接了：
      // hover 还亮着、点下去却不动，老师只当卡了。这里补一层行级点击，
      // 按钮与徽标已经各自绑好动作，只收它们没吃到的那部分。
      row.addEventListener("click", function (event) {
        if (done) return;
        var hit = event.target && event.target.closest
          ? event.target.closest(".ed-batch-open, .ed-batch-purge, .btn-delete-batch,"
            + " .btn-return-batch, .ed-batch-failbadge") : null;
        if (hit) return;
        openBatch(card.batch_id);
      });
      batchListEl.appendChild(row);
    });
    if (batchesEmptyEl) {
      batchesEmptyEl.hidden = cards.length > 0;
      batchesEmptyEl.textContent = cards.length === 0 && all.length
        ? "没有未审完的批次——点上方「只看未完成」恢复全部。"
        : "中转站里还没有批次。";
    }
    paintBatchView();
  }

  // ---------- 一键剔除本批次重复题（军令 #31 · 3.5） ----------
  // 清单由底座 dry-run 给出：batch 组默认勾、bank 组默认不勾，勾选粒度落在每条 drop 上。
  var purgePlan = null;
  var purgeSelected = {};
  var purgeBatchId = "";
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
    if (!groups.length) {
      if (batchPurgeSummaryEl) {
        batchPurgeSummaryEl.textContent = "本批没有重复题（本批实读 " + scanned + " 道，主库 " + mainScanned + " 道已扫描）。";
      }
      batchPurgeGroupsEl.appendChild(el("p", "ep-purge-empty", "没有可剔除的条目。"));
      if (batchPurgeOkEl) batchPurgeOkEl.hidden = true;
      if (batchPurgeCancelEl) batchPurgeCancelEl.textContent = "关闭";
      return;
    }
    if (batchPurgeSummaryEl) {
      batchPurgeSummaryEl.textContent = "本批实读 " + scanned + " 道，主库 " + mainScanned
        + " 道已扫描；共 " + (Number(purgePlan.redundant) || 0) + " 道重复，已默认勾选 "
        + purgeCheckedIds().length + " 道。";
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
  }

  function anyAutofillDegraded(cards) {
    return (cards || []).some(autofillPending);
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

  /** 重新拉一遍批次卡片：未审数、总数与「审完变灰」都以底座那边的账为准。 */
  function refreshBatches() {
    return hostCall("pending.batch_list", {}).then(function (result) {
      var cards = (result && Array.isArray(result.batches)) ? result.batches : [];
      state.batches = cards;
      renderBatchList();
      renderBatchBar();
      var card = currentBatch();
      if (state.mode === "review" && card && !card.page_only
          && Number(card.pending_count) === 0 && !state.items.length) {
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

  /** 点开一个批次：中转站里那一批的待审题直接铺进三栏。 */
  function openBatch(batchId) {
    var id = String(batchId || "");
    if (!id) return Promise.resolve(null);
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
      if (state.route.done === false && typeof deps.watchRoute === "function") {
        deps.watchRoute([id]);
      }
      state.items = rows.map(function (row, index) {
        var doc = (row && row.question) || {};
        var item = makeItem(doc, buildExamSource(doc), index);
        item.pendingId = String((row && row.id) || "");
        item.batchId = String((row && row.batch_id) || id);
        item.assets = Array.isArray(row.assets) ? row.assets : [];
        // 原卷页属批次层：按条目的页号取那一页，没页号就退到第 1 页。
        var pageNo = Number(row && row.page_no) || 1;
        var page = pages[pageNo - 1] || pages[0] || null;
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
      renderAll();
      publishSelection();
      noteActivity();
      // PDF 原卷批次：左栏整卷页图就是老师的唯一入口，必须当场指路。
      if (state.scanBatch) {
        var autoCount = state.items.filter(function (item) {
          return String(item.pendingId || "").indexOf("p_") === 0;
        }).length;
        dock("这一批按原卷大图导入：左侧已铺开 " + pages.length + " 页原卷，"
          + (autoCount
            ? "已自动切出 " + autoCount + " 道题排进中间；点顶部【重新切题】微调，缺题直接框选。"
            : "直接【框选切题】——松开鼠标就生成一道新题。"));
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
    }).catch(function (error) {
      dockWarn("批次 " + id + " 切不进来：" + ((error && error.message) || "未知原因"), errorDetail(error));
      return null;
    });
  }

  /** 回批次列表。走之前把改过的题静默存回中转池，别让老师的改动随界面一起没了。 */
  function backToList(note, fromHost) {
    var leaving = state.mode === "review";
    setMode("list");
    if (leaving) stashBeforeLeave();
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
  function stashOne(item, meta, silent, skipValidation) {
    var parsed = parseExamSource(item.source);
    var doc = mergeStashDoc(item.question, questionFromParsed(item, parsed, meta || {}));
    var problems = skipValidation ? [] : validateForSave(doc, parsed, meta || {});
    if (problems.length) {
      var reason = problems.slice(0, 3).join("；");
      if (!silent) panelSay("这一题还存不进去：" + reason, "warn", "invalid");
      return Promise.resolve({ ok: false, message: reason });
    }
    var payload = { questions: [{ pending_id: item.pendingId || "", question: doc }] };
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

  /** 离开审核界面之前，把改过的题静默存回中转池。 */
  function stashBeforeLeave() {
    var targets = state.items.filter(function (item) { return item.pendingId && item.dirty; });
    if (!targets.length) return Promise.resolve(null);
    return loadMetaDraft().then(function () {
      return targets.reduce(function (chain, target) {
        return chain.then(function () {
          return stashOne(target, metaFor(target, {}), true);
        });
      }, Promise.resolve(null));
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

  // 开机：先撤掉标题下那行说明，再把三颗排序/筛选钮钉上，最后取回上次的选择。
  // 草稿晚到也不闪：默认值（时间 ▼ / 全部）本来就是老师最熟的旧顺序。
  removeBatchHint();
  installBatchView();
  hostCall("draft.load", { key: BATCH_VIEW_DRAFT_KEY }).then(function (result) {
    batchView = sanitizeBatchView(result && result.value);
    paintBatchView();
    if (state.batches.length) renderBatchList();
  }).catch(function () { /* 取不到就按默认视图跑，不挡任何录题动作 */ });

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
      WEEKDAYS: WEEKDAYS,
      backToList: backToList,
      batchStamp: batchStamp,
      currentBatch: currentBatch,
      loadForEdit: loadForEdit,
      openBatch: openBatch,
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
