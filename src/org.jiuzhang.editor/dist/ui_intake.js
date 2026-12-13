/**
 * ui_intake.js —— plugin.js 的「接收区」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var cropOpen = deps.cropOpen;
    var dock = deps.dock;
    var dockWarn = deps.dockWarn;
    var el = deps.el;
    var errorDetail = deps.errorDetail;
    var hostCall = deps.hostCall;
    // 本地 YOLO 模型闸门：返回 false 表示已弹下载窗、本次解析先别开工。
    var modelGate = deps.modelGate;
    var panelSay = deps.panelSay;
    var publish = deps.publish;
    var refreshBatches = deps.refreshBatches;
    // 失败显性化（可整块下架）：交进来就把 progress/failures 增量播进底栏。
    var surfaceReport = deps.surfaceReport || null;
    var state = coreState.state;
    var basketEl = deps.dom.basketEl;
    var basketEmptyEl = deps.dom.basketEmptyEl;
    var basketFileEl = deps.dom.basketFileEl;
    var basketFootEl = deps.dom.basketFootEl;
    var basketGoEl = deps.dom.basketGoEl;
    var basketListEl = deps.dom.basketListEl;
    var root = deps.dom.root;
    // 收集筐的删除钮复用批次列表同一只垃圾桶图标（由 ui_batch_view.js 顶层画）。
    var batchIcon = deps.batchIcon || null;
    // 文件级查重（v14）的收集筐那一块：拆在 ui_intake_dup.js，守住本文件 1000 行线。
    // 画与转交都在那边，判据在底座；这里只把同一套依赖交过去。
    var basketDup = (global.JzoEditorIntakeDup
        && typeof global.JzoEditorIntakeDup.create === "function")
      ? global.JzoEditorIntakeDup.create({
          el: el,
          dock: dock,
          dockWarn: dockWarn,
          errorDetail: errorDetail,
          fileEntry: fileEntry,
          ingestEntries: ingestEntries,
          currentLayoutEngine: currentLayoutEngine,
          currentRecognizeEngine: currentRecognizeEngine,
          refreshBatches: refreshBatches,
          basketRemove: basketRemove,
          renderBasket: renderBasket,
          state: state,
          isBusy: function () { return basketBusy; },
          setBusy: function (on) { basketBusy = Boolean(on); setBasketBusy(Boolean(on)); },
          basketClear: basketClear,
        })
      : null;
    // 文件名就地改名拆在 ui_basket_rename.js：单击进编辑，Enter / 失焦提交，Esc 取消。
    var basketRename = (global.JzoEditorBasketRename
        && typeof global.JzoEditorBasketRename.create === "function")
      ? global.JzoEditorBasketRename.create({
          el: el,
          isBusy: function () { return basketBusy; },
          rerender: renderBasket,
        })
      : null;

  // ---------- 接收区：拖入 / 粘贴 / 截屏 ----------

  // OCR 可能跑很久：宿主那条 HTTP 默认 20 秒就超时，这里给足时间。
  var INGEST_TIMEOUT_MS = 180000;
  // 双引擎只影响**下一次**开始解析；已立起来的批次绝不重跑。
  // 版面管「框在哪」，识别管「字是什么」，各选各的，互不替代。
  // 就绪清单与名字单源宿主 registry（models.registry_status），由模型配置页注入；
  // 静态只留「自动」——配置页整块下架后，解析照走自动分流。
  var layoutAllowed = ["auto"];
  var recognizeAllowed = ["auto"];
  // 解析池并发档：只认 1/2/4/8，默认 1（改动前单槽行为不变）。
  // 本地引擎也认档；过载时后端只降运行时有效值，不覆盖这里保存的偏好。
  // 选择存宿主草稿（刷新后保持）；真正生效的是下一次【开始解析】。
  var WORKERS_ALLOWED = [1, 2, 4, 8];
  var WORKERS_DEFAULT = 1;
  var WORKERS_DRAFT_KEY = "editor:v2:parse_workers";
  // 与后端 ingest/parallel.py 同一口径：计划里任一步骤不在云端名单，就算本地引擎；
  // 空计划与「自动」一律保守按本地（自动先走本机 OCR / YOLO）。
  var CLOUD_LAYOUT_STEPS = ["cloud"];
  var CLOUD_RECOGNIZE_STEPS = ["ai", "mineru"];
  var localLayoutIds = [];
  var localRecognizeIds = [];
  var engineNames = { auto: "自动" };
  var engineTitles = {}; var comboIds = [];
  var AUTO_TITLES = {
    edLayoutEngine: "自动：图片卷先本地 OCR 切题，不达标退回文本层 → 本机 YOLO → 云端。",
    edRecognizeEngine: "自动：PDF 一律按原卷扫描，整页交默认整题座转写；未就绪显性报错不偷换。"
  };

  function currentLayoutEngine() {
    var picked = String(state.ingestLayoutEngine || "auto");
    return layoutAllowed.indexOf(picked) < 0 ? "auto" : picked;
  }

  function currentRecognizeEngine() {
    var picked = String(state.ingestRecognizeEngine || "auto");
    return recognizeAllowed.indexOf(picked) < 0 ? "auto" : picked;
  }

  // ---------- 解析池并发档（1/2/4/8）----------

  function normalizeWorkers(value) {
    if (typeof value === "boolean") return WORKERS_DEFAULT;
    var workers = Number(value);
    return WORKERS_ALLOWED.indexOf(workers) >= 0 ? workers : WORKERS_DEFAULT;
  }

  /** 老师存的偏好；这才是下拉显示、刷新后保持的档位。 */
  function currentParseWorkers() {
    return normalizeWorkers(state.parseWorkers);
  }

  // 后端自适应降档只动运行时有效档：{requested, effective, auto_limited, note}
  var runtimeWorkers = null;
  var lastWorkersNotice = null;

  function planLocal(plan, cloudSteps) {
    var steps = Array.isArray(plan) ? plan.map(String) : [];
    if (!steps.length) return true;
    return steps.some(function (step) { return cloudSteps.indexOf(step) < 0; });
  }

  function engineUseLocal(kind, id) {
    if (String(id || "auto") === "auto") return true; // 自动先走本地座，保守按本地
    var list = kind === "layout" ? localLayoutIds : localRecognizeIds;
    return list.indexOf(String(id)) >= 0;
  }

  function enginesUseLocal(layoutEngine, recognizeEngine) {
    return engineUseLocal("layout", layoutEngine == null ? currentLayoutEngine() : layoutEngine)
      || engineUseLocal("recognize", recognizeEngine == null ? currentRecognizeEngine() : recognizeEngine);
  }

  /** 真正发给解析池的档位：本地引擎也认档，过载由后端自动降运行时有效值。 */
  function effectiveParseWorkers() {
    return currentParseWorkers();
  }

  function autoLimited() {
    return Boolean(runtimeWorkers && runtimeWorkers.auto_limited
      && runtimeWorkers.effective < currentParseWorkers());
  }

  /** 下拉永远显示并保存老师偏好；自动降档只改标签上的「现 X」，不覆盖偏好。 */
  function paintWorkersState() {
    var select = document.getElementById("edParseWorkers");
    if (!select) return;
    var prefer = currentParseWorkers();
    var limited = autoLimited();
    select.value = String(prefer);
    select.disabled = false;
    var box = document.getElementById("edWorkersBox");
    if (box) box.classList.remove("is-locked");
    var labelEl = box && box.querySelector ? box.querySelector(".ed-engine-label") : null;
    if (labelEl) labelEl.textContent = limited ? "并发·现" + runtimeWorkers.effective : "并发";
    var why = limited
      ? "系统负载过高，解析并发已临时降为 " + runtimeWorkers.effective
        + "；偏好 " + prefer + " 不变，空闲后或下次开始解析恢复。"
      : "解析池并发：同时解析几份卷子；本机持续过载时会自动降档，只对下一次【开始解析】生效。";
    select.title = why;
    select.setAttribute("aria-label", "解析池并发，偏好 " + prefer
      + (limited ? "，当前有效 " + runtimeWorkers.effective : "") + "。" + why);
  }

  /** 批次轮询带回的运行时档位：降档时弹一次提示，并刷新标签。 */
  function applyWorkersStatus(status) {
    if (!status || typeof status !== "object") return;
    var requested = normalizeWorkers(status.requested);
    var effective = normalizeWorkers(status.effective);
    var limited = status.auto_limited === true || effective < requested;
    runtimeWorkers = {
      requested: requested,
      effective: effective,
      auto_limited: limited,
      note: String(status.note || "")
    };
    paintWorkersState();
    if (limited && lastWorkersNotice !== effective) {
      lastWorkersNotice = effective;
      dockWarn(runtimeWorkers.note || ("系统负载过高，解析并发已临时降为 " + effective
        + "（偏好 " + currentParseWorkers() + " 不变，空闲后或下次开始解析恢复）。"));
    } else if (!limited) {
      lastWorkersNotice = null;
    }
  }

  function engineLabel(kind, key) {
    return engineNames[key] || "自动";
  }

  function engineOption(id, selectId) {
    var option = document.createElement("option");
    option.value = id;
    option.textContent = engineNames[id] || id;
    option.title = id === "auto" ? AUTO_TITLES[selectId] : (engineTitles[id] || "");
    if (selectId === "edRecognizeEngine" && comboIds.indexOf(id) >= 0 && state.basket.length > 0 && state.basket.every(function (e) { return e.type.indexOf("image/") === 0 || (e.file && e.file.jzoPureImage === true); })) { option.disabled = true; option.title = "只支持文字卷：筐里这份是纯图卷，文字直取无从谈起，请选整题直转座（MinerU/本地VLM/云端 AI OCR）。"; } // §2 纯图卷置灰＋人话（筐里全纯图才灰）
    return option;
  }

  // 识别下拉：自动置顶，其余平铺。版面下拉保持扁平。
  function paintEngineOptions() {
    [["edLayoutEngine", layoutAllowed, currentLayoutEngine],
     ["edRecognizeEngine", recognizeAllowed, currentRecognizeEngine]].forEach(function (spec) {
      var select = document.getElementById(spec[0]);
      if (!select) return;
      var current = spec[2]();
      select.textContent = "";
      if (spec[0] === "edRecognizeEngine") {
        var rest = spec[1].filter(function (id) { return id !== "auto"; });
        var whole = rest.filter(function (id) { return comboIds.indexOf(id) < 0; });
        var combos = rest.filter(function (id) { return comboIds.indexOf(id) >= 0; });
        if (spec[1].indexOf("auto") >= 0) select.appendChild(engineOption("auto", spec[0]));
        if (whole.length) {
          whole.forEach(function (id) { select.appendChild(engineOption(id, spec[0])); });
        }
        if (combos.length) {
          combos.forEach(function (id) { select.appendChild(engineOption(id, spec[0])); });
        }
      } else {
        spec[1].forEach(function (id) { select.appendChild(engineOption(id, spec[0])); });
      }
      select.value = current; if (select.selectedIndex >= 0 && select.options[select.selectedIndex].disabled) { state.ingestRecognizeEngine = "auto"; select.value = "auto"; dock("只支持文字卷：筐里是纯图卷，识别已回到自动分流。"); } // §2 选中项被灰＝明示归自动，不静默
    });
  }

  /** registry 单源：就绪且启用的条目才进下拉（停用＝不显示＋自动跳过，不卸载）；
   * 默认选择（插件目录 model_prefs.toml）只在新批次状态为空时注入初值；
   * 残留的未就绪值当场归一回 auto（原因由宿主闸口进批次 note）。 */
  function applyRegistry(entries, defaults) {
    layoutAllowed = ["auto"];
    recognizeAllowed = ["auto"];
    localLayoutIds = [];
    localRecognizeIds = [];
    engineNames = { auto: "自动" };
    engineTitles = {}; comboIds = [];
    (entries || []).forEach(function (entry) {
      var id = String((entry && entry.id) || "");
      if (!id || id === "auto" || entry.state !== "ready" || entry.enabled === false) return;
      var capability = String(entry.capability || "");
      engineNames[id] = String(entry.name || id);
      engineTitles[id] = String(entry.summary || ""); if ((entry.plan_recognize || []).indexOf("combo") >= 0) comboIds.push(id);
      if (capability === "layout" || capability === "both") {
        layoutAllowed.push(id);
        if (planLocal(entry.plan_layout, CLOUD_LAYOUT_STEPS)) localLayoutIds.push(id);
      }
      if (capability === "recognize" || capability === "both") {
        recognizeAllowed.push(id);
        if (planLocal(entry.plan_recognize, CLOUD_RECOGNIZE_STEPS)) localRecognizeIds.push(id);
      }
    });
    var defs = defaults || {};
    if (!state.ingestLayoutEngine && layoutAllowed.indexOf(String(defs.layout || "")) > 0) {
      state.ingestLayoutEngine = String(defs.layout);
    }
    if (!state.ingestRecognizeEngine && recognizeAllowed.indexOf(String(defs.recognize || "")) > 0) {
      state.ingestRecognizeEngine = String(defs.recognize);
    }
    if (layoutAllowed.indexOf(String(state.ingestLayoutEngine || "")) < 0) {
      state.ingestLayoutEngine = "auto";
    }
    if (recognizeAllowed.indexOf(String(state.ingestRecognizeEngine || "")) < 0) {
      state.ingestRecognizeEngine = "auto";
    }
    paintEngineOptions();
    paintWorkersState();
  }

  function fileEntry(file, fallbackName) {
    return new Promise(function (resolve) {
      // 显式名字优先：筐里改名后 File.name 可能还是旧的（老环境包不出新 File），
      // ingest.files 的 name 才是后端 source_name / 批次名的来源。
      var name = String(fallbackName || "") || String((file && file.name) || "");
      if (!name) { resolve(null); return; }
      var reader = new FileReader();
      reader.onerror = function () { resolve(null); };
      reader.onload = function () {
        resolve({ name: name, data_url: String(reader.result || ""), meta: (file && file.jzoMeta) || {} });
      };
      reader.readAsDataURL(file);
    });
  }


  /** 文件交给宿主建批次：识别与题库都在宿主那边，插件只递字节与两个引擎名。 */
  function ingestEntries(entries, layoutEngine, recognizeEngine, options) {
    var files = (entries || []).filter(function (entry) { return entry && entry.data_url; });
    if (!files.length) return Promise.resolve(null);
    var opts = options || {};
    var pickedLayout = layoutAllowed.indexOf(String(layoutEngine || "")) < 0
      ? currentLayoutEngine() : String(layoutEngine);
    var pickedRecognize = recognizeAllowed.indexOf(String(recognizeEngine || "")) < 0
      ? currentRecognizeEngine() : String(recognizeEngine);
    return hostCall("ingest.files", {
      files: files,
      layout_engine: pickedLayout,
      recognize_engine: pickedRecognize,
      // 解析池并发档：本地引擎也认档；过载时后端只降运行时有效值。
      parse_workers: effectiveParseWorkers()
    }, INGEST_TIMEOUT_MS).then(function (result) {
      // 提交后的运行时档位（正常此时等于偏好；若已在降档态会带 note）。
      if (result && result.parse_workers != null) {
        var submitted = normalizeWorkers(result.parse_workers);
        var running = result.parse_workers_effective == null
          ? submitted : normalizeWorkers(result.parse_workers_effective);
        applyWorkersStatus({
          requested: submitted,
          effective: running,
          auto_limited: running < submitted,
          note: result.parse_workers_note
        });
      }
      var saved = Array.isArray(result && result.saved_ids) ? result.saved_ids.length : 0;
      var ids = Array.isArray(result && result.batch_ids)
        ? result.batch_ids
        : (result && result.batch_id ? [result.batch_id] : []);
      var warnings = Array.isArray(result && result.warnings) ? result.warnings : [];
      var skipped = Array.isArray(result && result.skipped) ? result.skipped : [];
      // 文件级查重挡下的那几份：底座给了逐条人话，直接播进【运行日志】；
      // 收集筐里那几行会留「已导入过（批次 B-0xx）」标记，不静默吞掉。
      if (skipped.length) {
        warnings.slice(0, 3).forEach(function (text) { dockWarn(String(text)); });
      }
      // 一个文件一个批次：拖 9 份就是 9 个批次，各认各的。
      var label = ids.length > 1
        ? ids.length + " 个批次（" + ids.join("、") + "）"
        : (ids.length ? "批次 " + ids[0] : "没有新建批次");
      if (!ids.length && skipped.length) {
        dock("这一批文件都已导入过，没有新建批次：" + skipped.length + " 份留在收集筐里。", "warn");
        return result;
      }
      // parsing=true：批次已经立起来了，识别在后台跑。
      if (result && result.parsing) {
        dock("已收下 " + files.length + " 份，分成 " + label + "，正在后台解析。");
        return result;
      }
      dock("已收下 " + files.length + " 个文件，认出 " + saved + " 道题，" + label + "。");
      return result;
    }).catch(function (error) {
      var text = (error && error.message) || "未知原因";
      panelSay("文件没收进来：" + text, "error", "failed");
      dockWarn("文件没收进来：" + text, errorDetail(error));
      return null;
    });
  }

  // 引擎只记在这一次点击上：拖入与粘贴都只往筐里放，开始解析才带上它。
  // 后台跑多久就听多久：云端/本地识别上限 900 秒（15 分钟），停表线必须比它长。
  // 30 分钟没有新流水只告警、绝不停表；收摊只认 route.done。
  var ROUTE_STALL_MS = 1800000;
  var ROUTE_POLL_MS = 5000;
  // 断线后按 1/2/4/8/15 秒退避重试：一次失败不清盘，递归链永不断。
  var ROUTE_RETRY_MS = [1000, 2000, 4000, 8000, 15000];
  var ROUTE_LINK_LOST_AFTER = 2;
  var LINK_LOST_TEXT = "与服务端的连接断了，正在重试…";
  var LINK_BACK_TEXT = "与服务端的连接已恢复，已自动追平最新进度。";

  // 一次只跑一条轮询链，盯的是「批次号并集」：后开的批次绝不许把先开的踢掉。
  var routeWatch = {
    ids: [],
    perId: {},
    timer: null,
    polling: false,
    linkDown: false,
    failStreak: 0,
    retryIndex: 0,
    lastMoveAt: 0,
    stalled: false,
    missingWarned: false,
    businessWarned: false,
    lastSig: null
  };
  var routeWatchTimer = null;
  var linkBannerEl = null;

  /** 轮询失败归类：宿主没回包（本地超时/断网）与 5xx 都是链路问题；
   *  4xx 是业务错误——服务端还活着，不能冒充「连接断了」。 */
  function routeLinkError(error) {
    var code = String((error && error.code) || "");
    var status = Number(error && error.status) || 0;
    if (status >= 500) return true;
    if (!code) return true;
    if (code === "HOST_0" || code === "HOST_ERROR" || code === "NETWORK_ERROR"
        || code === "TIMEOUT") return true;
    if (code.indexOf("HOST_") === 0) {
      var httpStatus = Number(code.slice(5)) || 0;
      return !httpStatus || httpStatus >= 500;
    }
    return false;
  }

  /** 断线横幅：文字是主判据（不只靠颜色），并带 aria-live 让读屏也听得到。 */
  function linkBannerNode() {
    if (linkBannerEl && linkBannerEl.parentNode) return linkBannerEl;
    if (typeof document === "undefined" || !document.body) return null;
    var node = document.createElement("div");
    node.className = "ed-link-status";
    node.setAttribute("role", "status");
    node.setAttribute("aria-live", "polite");
    node.setAttribute("data-link", "down");
    node.style.cssText = "position:fixed;top:12px;left:50%;transform:translateX(-50%);"
      + "z-index:2147483000;max-width:calc(100% - 32px);padding:10px 16px;"
      + "border:1px solid #d9a53a;border-radius:8px;background:#fff6dd;"
      + "color:#6b4a00;font-size:14px;line-height:1.5;"
      + "box-shadow:0 4px 14px rgba(0,0,0,.16);";
    node.textContent = LINK_LOST_TEXT;
    document.body.appendChild(node);
    linkBannerEl = node;
    return node;
  }

  function paintLinkBanner(on, attempt) {
    var node = on ? linkBannerNode() : linkBannerEl;
    if (!node) return;
    node.hidden = !on;
    node.setAttribute("data-link", on ? "down" : "ok");
    node.setAttribute("data-attempt", String(on ? (Number(attempt) || 0) : 0));
    if (on) node.textContent = LINK_LOST_TEXT;
  }

  function showLinkLost(attempt) {
    paintLinkBanner(true, attempt);
    dockWarn(LINK_LOST_TEXT,
             "最近 " + attempt + " 次轮询都没收到服务端回应；界面按 1/2/4/8/15 秒自动重试，不用刷新页面。");
  }

  function removeWatchedId(id) {
    var at = routeWatch.ids.indexOf(id);
    if (at >= 0) routeWatch.ids.splice(at, 1);
    delete routeWatch.perId[id];
  }

  function stopRouteWatch() {
    if (routeWatch.timer) window.clearTimeout(routeWatch.timer);
    routeWatch.timer = null;
    routeWatchTimer = null;
    routeWatch.polling = false;
    routeWatch.ids = [];
    routeWatch.perId = {};
    routeWatch.lastSig = null;
    routeWatch.stalled = false;
    routeWatch.missingWarned = false;
    routeWatch.businessWarned = false;
    routeWatch.failStreak = 0;
    routeWatch.retryIndex = 0;
    if (routeWatch.linkDown) {
      routeWatch.linkDown = false;
      paintLinkBanner(false, 0);
    }
  }

  function scheduleRoutePoll(delay) {
    if (!routeWatch.ids.length) {
      stopRouteWatch();
      return;
    }
    if (routeWatch.timer) window.clearTimeout(routeWatch.timer);
    routeWatch.polling = true;
    routeWatch.timer = window.setTimeout(routePoll, Math.max(0, Number(delay) || 0));
    routeWatchTimer = routeWatch.timer;
  }

  /** 停表只认 route.done；30 分钟无进度只告警一次，绝不自己收摊。 */
  function checkRouteStall(pending) {
    if (routeWatch.stalled || !routeWatch.ids.length) return;
    if (Date.now() - routeWatch.lastMoveAt < ROUTE_STALL_MS) return;
    routeWatch.stalled = true;
    dockWarn("后台任务 30 分钟无新进度，仍在等（不会停表，收口后自动收摊）",
             pending.length ? "仍在等：" + pending.join("、") : "");
  }

  function handleBatchCards(result, watched) {
    // 解析池运行时档位（后端自适应降档）：降档弹一次提示，标签标「现 X」。
    applyWorkersStatus(result && result.parse_workers);
    var cards = (result && Array.isArray(result.batches)) ? result.batches : [];
    var byId = {};
    cards.forEach(function (card) {
      byId[String((card && card.batch_id) || "")] = card;
    });
    var waiting = 0;
    var matched = 0;
    var pending = [];
    var sig = [];
    var moved = false;
    watched.forEach(function (id) {
      var card = byId[id];
      if (!card || routeWatch.ids.indexOf(id) < 0) return;
      matched += 1;
      var state = routeWatch.perId[id]
        || (routeWatch.perId[id] = { note: "", statuses: {}, seq: 0 });
      var route = (card && card.route) || {};
      // 只认计数字段做轻量签名：变化才重画批次卡，进度流水不进签名免得每拍刷。
      // queued 也算：轮到时要让「已排队」自己消失。
      sig.push(id + "|" + (Number(card.pending_count) || 0) + "/"
        + (Number(card.total) || 0) + "|" + (route.done ? 1 : 0)
        + "|" + (card.queued ? "q" : "-"));
      // 过程流水由 surfaceReport 按 seq 增量播报（ui_failure_surface）；
      // note 只给没有任何 progress 条目的旧批次兜底，同一事实不播两遍。
      var progress = Array.isArray(route.progress) ? route.progress : [];
      var hasProgress = progress.length > 0;
      var note = String(route.note || "");
      if (!hasProgress && note && note !== state.note) {
        state.note = note;
        dock(note);
      }
      // YOLO 的版本/硬件播报：正文自带 [INFO]/[WARN] 前缀，一律落【运行日志】；
      // 只有红字 OOM 警示进【报错诊断】。
      var statuses = Array.isArray(route.layout_status) ? route.layout_status : [];
      statuses.forEach(function (item) {
        var text = String((item && item.text) || "");
        if (!text || state.statuses[id + "|" + text]) return;
        state.statuses[id + "|" + text] = true;
        var level = String((item && item.level) || "info");
        dock(text, level === "error" ? "error" : "info", "editor.layout");
      });
      // 断线期间漏掉的失败与流水，恢复后由这里一次性追平。
      if (surfaceReport) surfaceReport(id, route);
      var newest = 0;
      progress.forEach(function (step) {
        var seq = Number(step && step.seq) || 0;
        if (seq > newest) newest = seq;
      });
      if (newest > (state.seq || 0)) {
        state.seq = newest;
        moved = true;
      }
      if (route.done) removeWatchedId(id);
      else {
        waiting += 1;
        pending.push(id);
      }
    });
    if (moved) {
      routeWatch.lastMoveAt = Date.now();
      routeWatch.stalled = false;
    }
    var recovered = routeWatch.linkDown;
    if (recovered) {
      routeWatch.linkDown = false;
      routeWatch.failStreak = 0;
      routeWatch.retryIndex = 0;
      routeWatch.lastMoveAt = Date.now();
      routeWatch.stalled = false;
      paintLinkBanner(false, 0);
      dock(LINK_BACK_TEXT, "ok", "editor.ingest");
    }
    var sigText = sig.join(";");
    if (recovered || sigText !== routeWatch.lastSig) {
      routeWatch.lastSig = sigText;
      refreshBatches();
    }
    if (!waiting) {
      if (!matched) {
        // 一个都没对上：批次可能还没建好。绝不停表，提醒一次继续等。
        if (!routeWatch.missingWarned) {
          routeWatch.missingWarned = true;
          dockWarn("批次列表里暂时找不到正在盯的批次，继续等它出现…",
                   watched.join("、"));
        }
        checkRouteStall(pending);
        scheduleRoutePoll(ROUTE_POLL_MS);
        return;
      }
      // 出现过的批次全部 done 才收摊；空响应（matched=0）不算收口。
      refreshBatches();
      stopRouteWatch();
      return;
    }
    routeWatch.missingWarned = false;
    checkRouteStall(pending);
    scheduleRoutePoll(ROUTE_POLL_MS);
  }

  function routePollOk(result, watched) {
    try {
      handleBatchCards(result, watched);
    } catch (error) {
      dockWarn("批次进度处理出错，仍在轮询：" + ((error && error.message) || "未知原因"));
      if (routeWatch.ids.length) scheduleRoutePoll(ROUTE_POLL_MS);
    }
  }

  function routePollFailed(error) {
    try {
      if (!routeWatch.ids.length) {
        stopRouteWatch();
        return;
      }
      if (!routeLinkError(error)) {
        // 业务错误：服务端还活着，别冒充断线；不静默、不停表。
        if (!routeWatch.businessWarned) {
          routeWatch.businessWarned = true;
          dockWarn("批次进度查询失败：" + ((error && error.message) || "未知原因")
            + "（仍在轮询）", errorDetail(error));
        }
        scheduleRoutePoll(ROUTE_POLL_MS);
        return;
      }
      routeWatch.businessWarned = false;
      routeWatch.failStreak += 1;
      if (routeWatch.failStreak >= ROUTE_LINK_LOST_AFTER) {
        if (!routeWatch.linkDown) {
          routeWatch.linkDown = true;
          showLinkLost(routeWatch.failStreak);
        } else {
          paintLinkBanner(true, routeWatch.failStreak);
        }
      }
      var step = Math.min(routeWatch.retryIndex, ROUTE_RETRY_MS.length - 1);
      routeWatch.retryIndex += 1;
      scheduleRoutePoll(ROUTE_RETRY_MS[step]);
    } catch (bare) {
      if (routeWatch.ids.length) scheduleRoutePoll(ROUTE_POLL_MS);
    }
  }

  function routePoll() {
    routeWatch.timer = null;
    routeWatchTimer = null;
    if (!routeWatch.ids.length) {
      stopRouteWatch();
      return;
    }
    var watched = routeWatch.ids.slice();
    var request;
    try {
      request = hostCall("pending.batch_list", {}, 20000);
    } catch (error) {
      routePollFailed(error);
      return;
    }
    request.then(function (result) {
      routePollOk(result, watched);
    }, function (error) {
      routePollFailed(error);
    });
  }

  /** 开始盯一批批次号：并进正在盯的集合，不覆盖别人正在跑的轮询。 */
  function watchRoute(ids) {
    var fresh = 0;
    (ids || []).forEach(function (id) {
      var key = String(id || "");
      if (!key || routeWatch.ids.indexOf(key) >= 0) return;
      routeWatch.ids.push(key);
      routeWatch.perId[key] = { note: "", statuses: {}, seq: 0 };
      fresh += 1;
    });
    if (!routeWatch.ids.length) return;
    if (fresh) routeWatch.lastMoveAt = Date.now();
    if (!routeWatch.polling) scheduleRoutePoll(0);
  }

  /** 两个下拉框各记各的：改版面不碰识别，改识别不碰版面。 */
  function wireEngineSelects() {
    var layoutSelect = document.getElementById("edLayoutEngine");
    var recognizeSelect = document.getElementById("edRecognizeEngine");

    function paint() {
      if (layoutSelect) layoutSelect.value = currentLayoutEngine();
      if (recognizeSelect) recognizeSelect.value = currentRecognizeEngine();
      paintWorkersState();
    }

    function bindSelect(select, kind, store, current) {
      if (!select) return;
      select.addEventListener("change", function () {
        var allowed = kind === "layout" ? layoutAllowed : recognizeAllowed;
        var key = String(select.value || "auto");
        var picked = allowed.indexOf(key) < 0 ? "auto" : key;
        store(picked);
        // 记上次：显式 change 才回写 prefs（复用 default_* 键语义＝上次选择），
        // 加载期兜底归 auto 不回写（卸座不擦记忆）；失败显性 dock，不阻塞本次解析。
        var patch = {}; patch[kind === "layout" ? "default_layout" : "default_recognize"] = picked;
        hostCall("models.prefs_save", patch, 15000).then(null, function (error) {
          dockWarn("记上次没存住：" + ((error && error.message) || "未知原因")
            + "（本次选择仍生效，下次新批次可能不记得）", errorDetail(error));
        });
        paint();
        dock((kind === "layout" ? "版面引擎：" : "识别引擎：")
          + engineLabel(kind, current()) + "（只对下一次【开始解析】生效）");
        if (enginesUseLocal()) {
          dock("本地引擎已开放并发：本机持续过载时后端会自动降档，不会锁死。");
        }
        // 切到 YOLO 且本机没模型：当场弹窗，可下载满血版或交云端，不让老师带着空库去解析。
        if (kind === "layout" && key === "yolo" && typeof modelGate === "function") {
          modelGate("yolo");
        }
      });
    }

    bindSelect(layoutSelect, "layout",
      function (key) { state.ingestLayoutEngine = key; }, currentLayoutEngine);
    bindSelect(recognizeSelect, "recognize",
      function (key) { state.ingestRecognizeEngine = key; }, currentRecognizeEngine);

    // 并发档：只记偏好，不碰批次；下一次【开始解析】随请求带下去。
    var workersSelect = document.getElementById("edParseWorkers");
    if (workersSelect) {
      workersSelect.addEventListener("change", function () {
        var picked = normalizeWorkers(workersSelect.value);
        state.parseWorkers = picked;
        hostCall("draft.save", { key: WORKERS_DRAFT_KEY, value: { workers: picked } })
          .then(null, function (error) {
            dockWarn("并发档没存住：" + ((error && error.message) || "未知原因")
              + "（本次选择仍生效，下次开机可能回到 1）", errorDetail(error));
          });
        paintWorkersState();
        dock("解析池并发：" + effectiveParseWorkers() + "（只对下一次【开始解析】生效）");
      });
      // 刷新后保持：宿主草稿代持，取不到就按默认 1。
      hostCall("draft.load", { key: WORKERS_DRAFT_KEY }).then(function (result) {
        var saved = result && result.value;
        if (saved && saved.workers != null) {
          state.parseWorkers = normalizeWorkers(saved.workers);
          paintWorkersState();
        }
      }).catch(function () { /* 取不到按默认 1 */ });
    }
    paint();
  }

  function hasFiles(event) {
    var transfer = event && event.dataTransfer;
    if (!transfer) return false;
    if (transfer.items && transfer.items.length) {
      for (var index = 0; index < transfer.items.length; index += 1) {
        if (transfer.items[index].kind === "file") return true;
      }
      return false;
    }
    return Boolean(transfer.files && transfer.files.length);
  }

  function isTypingTarget(target) {
    if (!target || !target.tagName) return false;
    var tag = String(target.tagName).toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return true;
    return Boolean(target.isContentEditable);
  }

  /**
   * 剪贴板里的图片：``items`` 与 ``files`` 两路都取，同一张只留一份。
   *
   * 只认 ``items`` 不够：有些环境贴图时 ``items`` 是空的，只有 ``files`` 里有货；
   * 两路都取，粘贴才不会时灵时不灵。
   */
  function clipboardImageFiles(event) {
    var data = event && event.clipboardData;
    if (!data) return [];
    var files = [];
    var seen = [];
    function push(file) {
      if (!file) return;
      var type = String(file.type || "").toLowerCase();
      if (type.indexOf("image/") !== 0) return;
      var name = String(file.name || "");
      var size = Number(file.size || 0);
      for (var i = 0; i < seen.length; i += 1) {
        if (seen[i].type === type && seen[i].name === name && seen[i].size === size) return;
      }
      seen.push({ type: type, name: name, size: size });
      files.push(file);
    }
    var items = data.items || [];
    for (var index = 0; index < items.length; index += 1) {
      if (items[index].kind !== "file") continue;
      var file = items[index].getAsFile();
      if (file) push(file);
    }
    var listed = data.files || [];
    for (var j = 0; j < listed.length; j += 1) push(listed[j]);
    return files;
  }

  /** 只有画布那只筐会亮收货高亮：辅助栏的虚线接收框已随「UI 极致瘦身令」下线。 */
  function markDrop(on) {
    if (basketEl) basketEl.classList.toggle("is-over", Boolean(on));
  }

  // ---------- 文件收集筐（军令 #27）----------
  // 收集筐是这一屏唯一的收件处：拖入、粘贴、点选都先落筐，
  // 底部的【开始解析】才是唯一的建批次入口——老师点它之前，底座不会多出一个批次。

  var basketSeq = 0;
  var basketBusy = false;
  // 单列列表里的小缩略图：44px 见方，左边一列图标、中间文件名、右边红 ×。
  var THUMB_SIDE = 44;

  /** 剪贴板里的图没有文件名时补一个：分拣只看后缀，名字不能空。 */
  function basketName(file) {
    var name = String((file && file.name) || "");
    if (name) return name;
    var type = String((file && file.type) || "").toLowerCase();
    if (type.indexOf("image/") === 0) {
      if (type.indexOf("jpeg") >= 0 || type.indexOf("jpg") >= 0) return "截图.jpg";
      if (type.indexOf("webp") >= 0) return "截图.webp";
      return "截图.png";
    }
    return "粘贴的文件";
  }

  /** 收一批文件进筐；``.zip`` 是插件包，走安装那条道，静默忽略。 */
  function basketAdd(fileList) {
    var files = Array.prototype.slice.call(fileList || []);
    var added = 0;
    files.forEach(function (file) {
      if (!file) return;
      var name = basketName(file);
      if (name.toLowerCase().slice(-4) === ".zip") return;
      var entry = {
        id: "b" + (basketSeq += 1),
        name: name,
        type: String(file.type || ""),
        size: Number(file.size || 0),
        file: file,
        bitmap: null,
        thumb: null
      };
      state.basket.push(entry);
      if (entry.type.indexOf("image/") === 0) decodeThumb(entry);
      added += 1;
    });
    if (added) {
      renderBasket();
      dock("收集筐里已有 " + state.basket.length + " 份文件，点【开始解析】才建批次。");
    }
    return added;
  }

  /**
   * 缩略图画在 canvas 上，不走 ``<img src=blob:...>``。
   *
   * 插件沙箱的 CSP 是 ``img-src 'self' <底座源>``：blob: 与 data: 的图片全被拦掉，
   * 屏幕上只会剩一只 200×200 的空框——看着像有缩略图，其实什么都没显示。
   * ``createImageBitmap`` 是插件自己把字节解成位图，不发请求、不受 CSP 管，
   * 画布上的像素是货真价实的题面。
   */
  function decodeThumb(entry) {
    if (!entry.file || typeof window.createImageBitmap !== "function") return;
    window.createImageBitmap(entry.file).then(function (bitmap) {
      entry.bitmap = bitmap;
      paintThumb(entry);
    }, function () {
      // 解不开（格式不支持）就只留文件名，不装作有预览
    });
  }

  function paintThumb(entry) {
    var node = entry.thumb;
    if (!node || !entry.bitmap) return;
    var width = entry.bitmap.width || 0;
    var height = entry.bitmap.height || 0;
    if (!width || !height) return;
    var ctx = node.getContext("2d");
    if (!ctx) return;
    var scale = Math.min(THUMB_SIDE / width, THUMB_SIDE / height);
    var drawW = Math.max(1, Math.round(width * scale));
    var drawH = Math.max(1, Math.round(height * scale));
    ctx.clearRect(0, 0, THUMB_SIDE, THUMB_SIDE);
    ctx.drawImage(entry.bitmap, (THUMB_SIDE - drawW) / 2, (THUMB_SIDE - drawH) / 2, drawW, drawH);
  }

  function renderBasket() {
    if (!basketListEl) return;
    basketListEl.textContent = "";
    state.basket.forEach(function (entry) {
      var isImage = entry.type.indexOf("image/") === 0;
      var item = el("li", "ed-basket-item");
      item.setAttribute("data-kind", isImage ? "image" : "file");
      item.setAttribute("data-name", entry.name);
      if (entry.duplicateBatch) item.setAttribute("data-dup", "1");
      if (isImage) {
        // 图就走 44px 缩略图：左边一眼认出是哪道题。
        var thumb = document.createElement("canvas");
        thumb.className = "ed-basket-thumb";
        thumb.width = THUMB_SIDE;
        thumb.height = THUMB_SIDE;
        thumb.setAttribute("data-thumb", "1");
        thumb.setAttribute("aria-label", "待解析图片预览：" + entry.name);
        item.appendChild(thumb);
        entry.thumb = thumb;
        paintThumb(entry);
      }
      // 文件名 + 后缀装进一只裁切窗口：单行显示，太长就裁掉尾巴（不换行、不省略号）；
      // 删除钮在窗口外面，所以名字被裁时它照样可见可点。
      var dot = entry.name.lastIndexOf(".");
      var hasExt = dot > 0 && dot < entry.name.length - 1;
      var titleEl = el("span", "ed-basket-title");
      titleEl.title = entry.name;
      titleEl.setAttribute("aria-label", "重命名：" + entry.name);
      var nameEl = el("span", "ed-basket-name", hasExt ? entry.name.slice(0, dot) : entry.name);
      titleEl.appendChild(nameEl);
      if (hasExt) titleEl.appendChild(el("span", "ed-basket-ext", entry.name.slice(dot)));
      // 单击文件名就地改名：不是删除钮、不是【仍要导入】，点了就进编辑。
      titleEl.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        if (basketRename) basketRename.start(entry, titleEl);
      });
      item.appendChild(titleEl);
      if (entry.duplicateBatch) {
        // 文件级查重挡下的那一份：状态不只用颜色传达，文字与按钮都在筐里。
        if (basketDup) basketDup.appendNodes(item, entry);
        else item.appendChild(el("span", "ed-basket-dup",
          "已导入过（" + entry.duplicateBatch + "）"));
      }
      // 删除：与批次列表同一只垃圾桶图标，视觉只占两个字符宽；命中区由伪元素撑大。
      var remove = el("button", "ed-basket-x");
      remove.type = "button";
      remove.setAttribute("data-icon", "trash");
      remove.setAttribute("aria-label", "移除 " + entry.name);
      if (batchIcon) remove.appendChild(batchIcon("trash"));
      remove.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        basketRemove(entry.id);
      });
      item.appendChild(remove);
      basketListEl.appendChild(item);
    });
    if (basketEmptyEl) basketEmptyEl.hidden = state.basket.length > 0;
    if (basketFootEl) basketFootEl.hidden = state.basket.length === 0;
    if (basketGoEl && !basketBusy) {
      basketGoEl.textContent = "🚀 开始解析 (" + state.basket.length + " 个文件)";
    }
    if (basketEl) basketEl.setAttribute("data-count", String(state.basket.length)); paintEngineOptions(); // §2 筐变了就重刷下拉灰态
  }

  function basketRemove(id) {
    var index = -1;
    for (var i = 0; i < state.basket.length; i += 1) {
      if (state.basket[i].id === id) { index = i; break; }
    }
    if (index < 0) return;
    var entry = state.basket.splice(index, 1)[0];
    if (entry.bitmap && typeof entry.bitmap.close === "function") entry.bitmap.close();
    renderBasket();
  }

  function basketClear() {
    state.basket.forEach(function (entry) {
      if (entry.bitmap && typeof entry.bitmap.close === "function") entry.bitmap.close();
    });
    state.basket = [];
    renderBasket();
  }

  function setBasketBusy(on) {
    if (!basketGoEl) return;
    basketGoEl.disabled = Boolean(on);
    if (on) {
      basketGoEl.setAttribute("aria-busy", "true");
      basketGoEl.textContent = "🚀 正在解析…";
    } else {
      basketGoEl.removeAttribute("aria-busy");
    }
  }

  /** 【开始解析】：筐里有多少交多少，宿主那边立批次、后台跑识别。 */
  function basketGo() {
    if (!state.basket.length || basketBusy) return Promise.resolve(null);
    var pickedLayout = currentLayoutEngine();
    var pickedRecognize = currentRecognizeEngine();
    // 选 YOLO 但本机没模型：先弹下载窗，老师选完再自己点一次开始。
    return Promise.resolve(typeof modelGate === "function" ? modelGate(pickedLayout) : true)
      .then(function (ready) {
        if (!ready) return null;
        basketBusy = true;
        setBasketBusy(true);
        return Promise.all(state.basket.map(function (entry) {
          // 剪贴板里的图未必带文件名，补上筐里显示的那个，解析才认得出它。
          return fileEntry(entry.file, entry.name);
        })).then(function (payloads) {
          return ingestEntries(payloads.filter(Boolean), pickedLayout, pickedRecognize);
        }).then(function (result) {
          if (result) {
            // 被文件级查重挡下的那几份留在筐里并打标；其余（成功建批的）照旧清掉。
            if (basketDup) basketDup.keepSkippedInBasket(result); else basketClear();
            refreshBatches();
            if (result.parsing) {
              // 页图在后台渲染：隔几拍再刷，纯图片批次的「原卷 N 页」会自己长出来。
              [1500, 4000, 8000, 15000].forEach(function (delay) {
                window.setTimeout(refreshBatches, delay);
              });
              var ids = Array.isArray(result.batch_ids)
                ? result.batch_ids
                : (result.batch_id ? [result.batch_id] : []);
              // 后台解析/识别可能跑很久：持续把路由进度写进底部日志，别让老师干等。
              watchRoute(ids.map(String));
            }
          }
          basketBusy = false;
          setBasketBusy(false);
          renderBasket();
          return result;
        }, function (error) {
          basketBusy = false;
          setBasketBusy(false);
          renderBasket();
          dockWarn("开始解析失败：" + ((error && error.message) || "未知原因"), errorDetail(error));
          return null;
        });
      });
  }

  /** 面板实例（在右栏那张 iframe 里）把文件交给宿主，由宿主转进画布的筐。 */
  function collectToCanvas(files) {
    var list = Array.prototype.slice.call(files || []);
    if (!list.length) return;
    publish("editor.collect_files", { files: list });
  }

  var intakeWired = false;

  /**
   * 接收区接线。
   *
   * 拖放与粘贴事件**不跨 iframe 边界**——宿主壳收不到插件框里发生的拖放，
   * 所以插件这一侧必须自己接住，再把字节转给宿主。
   *
   * 画布实例与辅助栏实例是两张 iframe：筐只住在画布里，
   * 面板那侧收到的文件一律转交宿主，由宿主送进画布的筐（插件两帧不直连）。
   */
  function wireIntake() {
    if (intakeWired) return;
    intakeWired = true;
    var inCanvas = state.slot === "stage.center";

    if (inCanvas && basketEl) {
      ["dragenter", "dragover"].forEach(function (type) {
        basketEl.addEventListener(type, function (event) {
          if (!hasFiles(event)) return;
          event.preventDefault();
          event.stopPropagation();
          if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
          markDrop(true);
        });
      });
      basketEl.addEventListener("dragleave", function (event) {
        event.preventDefault();
        markDrop(false);
      });
      basketEl.addEventListener("drop", function (event) {
        event.preventDefault();
        event.stopPropagation();
        markDrop(false);
        var files = event.dataTransfer && event.dataTransfer.files;
        if (files && files.length) basketAdd(files);
      });
      // 点框选文件：移除钮、【开始解析】、文件名（单击改名）都不触发它
      basketEl.addEventListener("click", function (event) {
        var hit = event.target && event.target.closest
          ? event.target.closest(".ed-basket-x, .ed-basket-go, .ed-basket-title") : null;
        if (hit) return;
        if (basketFileEl) basketFileEl.click();
      });
      basketEl.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" && event.key !== " ") return;
        var onTitle = event.target && event.target.closest
          ? event.target.closest(".ed-basket-title") : null;
        if (onTitle) return;
        event.preventDefault();
        if (basketFileEl) basketFileEl.click();
      });
    }
    if (inCanvas && basketFileEl) {
      basketFileEl.addEventListener("change", function () {
        var files = basketFileEl.files;
        if (files && files.length) basketAdd(files);
        basketFileEl.value = "";
      });
    }
    if (inCanvas && basketGoEl) {
      basketGoEl.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        basketGo();
      });
    }
    // 画布整屏都收：拖到筐旁边的空白处也算落进筐里
    if (inCanvas && root) {
      root.addEventListener("dragover", function (event) {
        if (!hasFiles(event)) return;
        event.preventDefault();
      });
      root.addEventListener("drop", function (event) {
        if (!hasFiles(event)) return;
        if (basketEl && basketEl.contains(event.target)) return;
        if (cropOpen()) return;   // 切图台正在等图，别把它当成新卷子
        event.preventDefault();
        var files = event.dataTransfer && event.dataTransfer.files;
        if (files && files.length) basketAdd(files);
      });
    }
    // Ctrl+V 粘贴截图 → 进筐，不直接建批次
    window.addEventListener("paste", function (event) {
      if (cropOpen()) return;   // 切图台正在等图，别把它当成新卷子
      if (isTypingTarget(event.target)) return;
      var files = clipboardImageFiles(event);
      if (!files.length) return;
      event.preventDefault();
      if (inCanvas) basketAdd(files);
      else collectToCanvas(files);
    });
    if (inCanvas) {
      wireEngineSelects();
      renderBasket();
    }
  }

    return {
      INGEST_TIMEOUT_MS: INGEST_TIMEOUT_MS,
      ROUTE_STALL_MS: ROUTE_STALL_MS,
      THUMB_SIDE: THUMB_SIDE,
      applyRegistry: applyRegistry,
      basketAdd: basketAdd,
      basketBusy: basketBusy,
      basketReingest: function (entry) {
        return basketDup ? basketDup.reingest(entry) : Promise.resolve(null);
      },
      basketClear: basketClear,
      basketGo: basketGo,
      basketName: basketName,
      basketRemove: basketRemove,
      basketSeq: basketSeq,
      clipboardImageFiles: clipboardImageFiles,
      collectToCanvas: collectToCanvas,
      decodeThumb: decodeThumb,
      fileEntry: fileEntry,
      hasFiles: hasFiles,
      ingestEntries: ingestEntries,
      intakeWired: intakeWired,
      keepSkippedInBasket: function (result) {
        return basketDup ? basketDup.keepSkippedInBasket(result) : 0;
      },
      isTypingTarget: isTypingTarget,
      markDrop: markDrop,
      paintThumb: paintThumb,
      renderBasket: renderBasket,
      setBasketBusy: setBasketBusy,
      watchRoute: watchRoute,
      wireIntake: wireIntake,
    };
  }

  global.JzoEditorIntake = { create: create };
})(window);