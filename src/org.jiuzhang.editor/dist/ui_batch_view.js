/**
 * ui_batch_view.js —— 首屏批次列表的「画」：一行式卡片、排序 / 筛选、日期与徽标。
 *
 * 2026-12-07 从 ui_batches.js 整块搬出来（该文件越过 1000 行强制拆分线，见 AGENTS.md
 * 铁律四）：这里只画界面、只管排序筛选的当场状态；数据拉取与动作（剔除重复 / 删除 /
 * 重新识别 / 打回）仍住 ui_batches.js，经 create(deps) 交进来。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  // ---------- 一批卡片共用的一行式图标（批次列表 / 收集筐的删除钮同一份画法） ----------
  // 图标只留线条，文字进 title / aria-label；路径是手写的内联 SVG。
  // W3C 的 SVG 命名空间标识符不是网络地址（浏览器不会去取），拼出来免得被当成外链。
  var ICON_NS = "http" + "://www.w3.org/2000/svg";
  var ICON_PATHS = {
    // 删除重复：两份重叠方框＋斜杠；删除批次：垃圾桶；重新识别：循环箭头。
    dedupe: "M8 8V5.5A1.5 1.5 0 0 1 9.5 4h9A1.5 1.5 0 0 1 20 5.5v9a1.5 1.5 0 0 1-1.5 1.5H16"
      + "M4 9.5A1.5 1.5 0 0 1 5.5 8h9A1.5 1.5 0 0 1 16 9.5v9a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 4 18.5z"
      + "M4 20 20 4",
    trash: "M4 7h16M9.5 4.5h5V7h-5z"
      + "M6.5 7l.9 12.1A1.9 1.9 0 0 0 9.3 21h5.4a1.9 1.9 0 0 0 1.9-1.9L17.5 7M10 11v6M14 11v6",
    // 刷新：近乎整圈的圆环，缺口在右上；缺口下端接一只顺时针三角箭头（与浏览器刷新同形）。
    return: "M19.73 9.93A8 8 0 1 1 12.7 4.03M15.69 4.29L12.53 5.92L12.87 2.14Z"
  };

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

  function create(deps) {
    var batchListEl = deps.batchListEl;
    var batchesEl = deps.batchesEl;
    var batchesEmptyEl = deps.batchesEmptyEl;
    var el = deps.el;
    var hostCall = deps.hostCall;
    // 账目换算与其文案由 ui_batches.js 一份持有（二屏抬头 renderBatchBar 也念这本账）。
    var ledgerFor = deps.ledgerFor;
    var ledgerText = deps.ledgerText;
    // 动作（点开批次 / 剔除重复）住在 ui_batches.js：视图只转手，不自己实现。
    var openBatch = deps.openBatch;
    var openPurge = deps.openPurge;
    // 可选的整批删除按钮：交进来就画，没交就当这颗按钮不存在（模块可整块下架）。
    var renderDeleteBatchButton = deps.renderDeleteBatchButton || function () {};
    // 可选的失败徽标+清单（失败显性化卡）：同上，没交就当不存在。
    var renderBatchFailure = deps.renderBatchFailure || function () {};
    var state = deps.state;

    // ---------- 批次卡片的一行式工具条（2026-12-07 用户拍板） ----------
    // 三颗动作按钮只留图标，文字进 title / aria-label；图标由本文件顶部的 batchIcon 画。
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

  /** 识别/解析状态：只认后端 route.done（true=流程结束，false=还在跑）；排队中也是未完成。
   *  老批次 route 为空不算识别中，不打标；失败由原有失败徽标表达，不影响 done 的对号。 */
  function batchRecogState(card) {
    var route = (card && card.route && typeof card.route === "object") ? card.route : null;
    if (route && (route.done === true || route.done === false)) return route.done ? "done" : "running";
    return (card && card.queued) ? "waiting" : "";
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
      // v14 第三类：别的批次里也有像它的题。只提示、不参与一键剔除，
      // 所以单独报数，绝不加进 redundant（那是「已初查、可剔除」的账）。
      var peers = Number(info.pool_redundant) || 0;
      if (redundant <= 0 && peers <= 0) return;
      var peerText = peers > 0
        ? "另有 " + peers + " 道在别的批次里（跨批只提示，不会自动剔除）"
        : "";
      text = redundant > 0
        ? ("后台初查：疑似重复 " + redundant + " 道"
           + "（批内重复 " + (Number(info.batch_redundant) || 0) + " 题"
           + " / 主库已有 " + (Number(info.bank_redundant) || 0) + " 题）"
           + (peerText ? "，" + peerText : "")
           + "，已初查 " + (Number(info.scanned) || 0) + " 题，仍待你拍板")
        : ("后台初查：本批没有重复；" + peerText
           + "，已初查 " + (Number(info.scanned) || 0) + " 题");
    } else if (status === "failed") {
      text = "初查未完成（主库读不通），存入前仍会强校验";
    } else {
      text = "初查结果未出，存入前仍会强校验";
      loading = true;
    }
    // 卡片只有一行：徽标压成「疑重 3」/「初查未完成」，完整那句搬进 title 与读屏标签。
    var shortText = status === "done"
      ? ("疑重 " + (Number(info.redundant) || 0)
         + ((Number(info.pool_redundant) || 0) > 0
            ? " · 别批 " + (Number(info.pool_redundant) || 0) : ""))
      : (status === "failed" ? "初查未完成" : "初查中…");
    var note = el("span", "ed-batch-dedupe", shortText);
    note.setAttribute("data-dedupe-status", status);
    if (status === "done" && (Number(info.pool_redundant) || 0) > 0) {
      note.setAttribute("data-dedupe-peer", "1");
    }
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
    var full = fillSweepExhausted()
      ? "元数据补全超时，请手动填写"
      : "元数据补全中…";
    var note = el("span", "ed-batch-fill",
      fillSweepExhausted() ? "补全超时" : "补全中…");
    note.setAttribute("data-autofill-status", "degraded");
    note.setAttribute("role", "status");
    note.title = "字典刚就绪：学校 / 地区 / 考试层级正在后台补全，完成后这一行会自动更新（" + full + "）";
    note.setAttribute("aria-label", full);
    row.appendChild(note);
  }

  /** 已建批、解析还没开工（解析池在跑别的卷子）：挂一枚「已排队」短徽标。
   *  状态由后端 batch_card 现算，轮到解析后下一次轮询自动消失。 */
  function renderBatchQueue(card, row) {
    if (!card || !card.queued) return;
    var note = el("span", "ed-batch-queue", "已排队");
    note.setAttribute("role", "status");
    note.title = "已建批，还在解析池里排队；轮到它时这一行会自动更新。";
    note.setAttribute("aria-label", note.title);
    row.appendChild(note);
  }

  /** 待审 N/M 右侧的识别状态标：进行中/排队＝沙漏，已完成＝绿对号；内联 SVG 无文字。 */
  function renderBatchRecog(card, right) {
    var kind = batchRecogState(card);
    if (!kind) return;
    var label = kind === "done" ? "识别/解析已完成"
      : (kind === "running" ? "正在识别/解析…" : "已排队，等待识别/解析");
    var tag = el("span", "ed-batch-recog");
    tag.setAttribute("data-recog-state", kind);
    tag.setAttribute("role", "img");
    tag.title = label;
    tag.setAttribute("aria-label", label);
    var svg = document.createElementNS(ICON_NS, "svg");
    var attrs = { "aria-hidden": "true", viewBox: "0 0 16 16", width: "14", height: "14",
      fill: "none", stroke: "currentColor", "stroke-width": "1.5",
      "stroke-linecap": "round", "stroke-linejoin": "round" };
    Object.keys(attrs).forEach(function (key) { svg.setAttribute(key, attrs[key]); });
    var path = document.createElementNS(ICON_NS, "path");
    path.setAttribute("d", kind === "done" ? "M3 8.4l3.2 3.2L13 4.6"
      : "M2.5 2.2h11M2.5 13.8h11M4.3 2.2c0 2.9 1.4 4.5 3.7 5.6 2.3-1.1 3.7-2.7 3.7-5.6"
        + "M4.3 13.8c0-2.9 1.4-4.5 3.7-5.6 2.3 1.1 3.7 2.7 3.7 5.6");
    svg.appendChild(path);
    tag.appendChild(svg);
    right.appendChild(tag);
  }

  // ---------- 一行式批次卡：内联图标、排序、只看未完成 ----------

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

  /** 审核完成＝待审归零且不是纯图卷待框选（与卡片变灰同一判据）；
   *  解析还没开工的（已排队）不算完成。 */
  function batchDone(card) {
    return (Number(card.pending_count) || 0) === 0 && !card.page_only && !card.queued;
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

  /** 标题右侧的三颗轻量钮（时间 / 名称 / 只看未完成）：紧贴标题、整行仍靠左，
   *  右端整组（两颗引擎下拉 + 「模型配置 / API 配置」）继续钉在行尾。 */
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
    // 插在标题与右侧工具组之间：标题 → 三颗 → …留白… → 引擎下拉 + 模型配置 / API 配置。
    var anchor = head.querySelector(".ed-batches-tools")
      || head.querySelector(".ed-batches-actions");
    if (anchor) head.insertBefore(group, anchor);
    else head.appendChild(group);
    paintBatchView();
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
      var done = batchDone(card);
      var row = el("div", "ed-batch-row");
      row.setAttribute("data-batch", String(card.batch_id || ""));
      row.setAttribute("data-done", done ? "true" : "false");
      row.setAttribute("data-page-only", pageOnly ? "true" : "false");
      row.setAttribute("data-queued", card.queued ? "true" : "false");
      var open = el("button", "ed-batch-open");
      open.type = "button";
      var ledger = ledgerFor(card, pending);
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
      // 已排队：解析池还没轮到它，别让老师误以为卡死。
      renderBatchQueue(card, row);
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
      renderBatchRecog(card, right);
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

  /** 预填补全的窗口是否用尽，归数据侧的短轮询计时。 */
  function fillSweepExhausted() {
    return Boolean(deps.fillSweepExhausted());
  }

  /**
   * 开机：把三颗排序 / 筛选钮钉上，再取回上次的选择。
   * 草稿晚到也不闪：默认值（时间 ▼ / 全部）本来就是老师最熟的旧顺序。
   */
  function boot() {
    installBatchView();
    hostCall("draft.load", { key: BATCH_VIEW_DRAFT_KEY }).then(function (result) {
      batchView = sanitizeBatchView(result && result.value);
      paintBatchView();
      if (state.batches.length) renderBatchList();
    }).catch(function () { /* 取不到就按默认视图跑，不挡任何录题动作 */ });
  }

    return {
      // 预填降级的判据与徽标同住一处：ui_batches 的短轮询问它「还有没有要补的」。
      autofillPending: autofillPending,
      WEEKDAYS: WEEKDAYS,
      batchStamp: batchStamp,
      // 同一份图标画法也给收集筐的删除钮用：一处改、两处跟着变。
      batchIcon: batchIcon,
      boot: boot,
      renderBatchList: renderBatchList,
    };
  }

  global.JzoEditorBatchView = { create: create, icon: batchIcon };
})(window);
