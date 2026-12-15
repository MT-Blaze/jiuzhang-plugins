/**
 * ui_intake_route.js —— ui_intake.js 的「后台解析进度轮询」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：单文件不超 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var applyWorkersStatus = deps.applyWorkersStatus;
    var dock = deps.dock;
    var dockWarn = deps.dockWarn;
    var errorDetail = deps.errorDetail;
    var hostCall = deps.hostCall;
    var refreshBatches = deps.refreshBatches;
    var surfaceReport = deps.surfaceReport || null;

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

    return {
      ROUTE_STALL_MS: ROUTE_STALL_MS,
      ROUTE_POLL_MS: ROUTE_POLL_MS,
      ROUTE_RETRY_MS: ROUTE_RETRY_MS,
      routeWatch: routeWatch,
      watchRoute: watchRoute,
    };
  }

  global.JzoEditorIntakeRoute = { create: create };
})(window);
