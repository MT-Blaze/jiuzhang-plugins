/**
 * 讲题台插件（org.jiuzhang.lecture）装配层：宿主协议、题库取题、持久化与命令。
 *
 * 数据来源全部经宿主 Host API：bank.get 取单题、bank.list / bank.search 选题、
 * lecture.sessions_load / lecture.sessions_save 读写最近会话与批注。插件不碰
 * 数据库、文件系统与写令牌，也不发任何网络请求。
 *
 * 被外部调起的契约：清单声明 org.jiuzhang.action.view.start_lecture，宿主转发
 * command.execute 时本文件把 context 归一成交互会话并立即切换；页签已打开时
 * 再次收到命令直接替换当前会话，不重复开页。
 */
(function () {
  "use strict";

  var PROTOCOL = "jzo-plugin/1";
  var PLUGIN_ID = "org.jiuzhang.lecture";
  var REQUEST_TIMEOUT_MS = 20000;
  var SAVE_DEBOUNCE_MS = 350;

  var root = document.getElementById("root");
  var homeEl = document.getElementById("lcHome");
  var lectureEl = document.getElementById("lcLecture");
  var toastEl = document.getElementById("lcToast");

  var core = window.JzoLectureCore;
  var rich = window.JzoLectureRich;
  var annotate = window.JzoLectureAnnotate;
  var store = annotate.createStore();

  var stageMode = false;
  var requestSeq = 0;
  var pending = new Map();
  var toastTimer = 0;
  var saveTimer = 0;
  var loadPromise = null;
  var resolveStorageReady = null;
  var storageReady = new Promise(function (resolve) { resolveStorageReady = resolve; });

  var state = {
    view: "home",
    session: null,
    activeIndex: 0,
    example: null,
    sessions: [],
    annotations: [],
    activeKey: "",
    questions: Object.create(null),
    storageAvailable: true,
    storageUnsupported: false,
    saveInFlight: false,
    saveAgain: false,
    home: {
      idsText: "",
      idsError: "",
      query: "",
      results: [],
      selected: Object.create(null),
      searching: false,
      searchTried: false,
      searchError: ""
    }
  };

  // ---------- 宿主通信 ----------
  function hostCall(method, payload) {
    return new Promise(function (resolve, reject) {
      requestSeq += 1;
      var id = "l" + requestSeq + "_" + Date.now().toString(36);
      var timer = window.setTimeout(function () {
        pending.delete(id);
        var timeout = new Error("宿主响应超时（" + Math.round(REQUEST_TIMEOUT_MS / 1000) + "s）");
        timeout.code = "TIMEOUT";
        reject(timeout);
      }, REQUEST_TIMEOUT_MS);
      pending.set(id, {
        resolve: function (result) { window.clearTimeout(timer); resolve(result); },
        reject: function (error) { window.clearTimeout(timer); reject(error); }
      });
      try {
        window.parent.postMessage({
          protocol: PROTOCOL, id: id, kind: "request", method: method, payload: payload || {}
        }, "*");
      } catch (error) {
        pending.delete(id);
        window.clearTimeout(timer);
        reject(error);
      }
    });
  }

  function dock(text, level) {
    try {
      window.parent.postMessage({
        protocol: PROTOCOL, kind: "notification", event: "region.dock",
        payload: { text: String(text).slice(0, 200), level: level || "info" }
      }, "*");
    } catch (error) { /* 通知丢一帧不致命 */ }
  }

  function toast(text) {
    if (!toastEl) return;
    toastEl.textContent = String(text || "");
    toastEl.setAttribute("data-show", "true");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      toastEl.setAttribute("data-show", "false");
    }, 2400);
  }

  function respond(target, id, ok, result, code, message) {
    var packet = { protocol: PROTOCOL, id: id, kind: "response", ok: ok };
    if (ok) packet.result = result || {};
    else packet.error = { code: code || "ERROR", message: message || "失败", retryable: false };
    try { target.postMessage(packet, "*"); } catch (error) { /* 宿主已走 */ }
  }

  // ---------- 界面部件 ----------
  var uiHome = window.JzoLectureHome.create({
    container: homeEl,
    onSearch: searchBank,
    onLoadIds: loadIds,
    onContinue: continueSession,
    onToggleSelect: function (id, checked) {
      if (checked) state.home.selected[id] = true;
      else delete state.home.selected[id];
      renderAll();
    },
    onStartSelected: startSelected,
    onStartQuestion: startSingleQuestion
  });

  var uiLecture = window.JzoLectureLecture.create({
    container: lectureEl,
    annotateStore: store,
    onHome: goHome,
    onPrev: function () { switchIndex(state.activeIndex - 1); },
    onNext: function () { switchIndex(state.activeIndex + 1); },
    onSelectIndex: switchIndex,
    onOpenExample: openExample,
    onBackToExample: backToKnowledge,
    onRetryQuestion: retryQuestion,
    onAnnotationChange: function () { scheduleSave(false); }
  });

  // ---------- 状态与渲染 ----------
  function findSession(key) {
    for (var index = 0; index < state.sessions.length; index += 1) {
      if (state.sessions[index].key === key) return state.sessions[index];
    }
    return null;
  }

  function questionStateFor(id) {
    var entry = id ? state.questions[id] : null;
    if (entry) return entry;
    return { status: "loading", questionId: id || "" };
  }

  function visibleQuestionId() {
    if (state.view !== "lecture" || !state.session) return "";
    if (state.example) return state.example.questionId;
    var item = state.session.items[state.activeIndex];
    return item && item.kind === "question" ? item.question_id : "";
  }

  function ensureVisibleQuestion() {
    var id = visibleQuestionId();
    if (!id || state.questions[id]) return;
    state.questions[id] = { status: "loading", questionId: id };
    hostCall("bank.get", { id: id }).then(function (doc) {
      state.questions[id] = { status: "ok", questionId: id, doc: doc || {} };
      if (visibleQuestionId() === id) renderAll();
    }, function (error) {
      state.questions[id] = {
        status: "error", questionId: id,
        message: "题目加载失败：" + ((error && error.message) || "未知原因")
      };
      if (visibleQuestionId() === id) renderAll();
    });
  }

  function homeViewModel() {
    return {
      storageAvailable: state.storageAvailable,
      idsText: state.home.idsText,
      idsError: state.home.idsError,
      searchQuery: state.home.query,
      searching: state.home.searching,
      searchTried: state.home.searchTried,
      searchError: state.home.searchError,
      searchResults: state.home.results,
      selected: state.home.selected,
      sessions: state.sessions
    };
  }

  function lectureViewModel() {
    if (!state.session) return {};
    var item = state.session.items[state.activeIndex];
    var vm = {
      session: state.session,
      activeIndex: state.activeIndex,
      itemNote: item ? item.note : "",
      question: item && item.kind === "question"
        ? questionStateFor(item.question_id) : null,
      example: null
    };
    if (state.example) {
      vm.example = {
        questionId: state.example.questionId,
        question: questionStateFor(state.example.questionId)
      };
    }
    return vm;
  }

  function renderAll() {
    if (!root) return;
    ensureVisibleQuestion();
    if (state.view === "lecture" && state.session) {
      homeEl.hidden = true;
      lectureEl.hidden = false;
      uiLecture.render(lectureViewModel());
    } else {
      lectureEl.hidden = true;
      homeEl.hidden = false;
      uiHome.render(homeViewModel());
    }
  }

  function startSession(session, options) {
    state.session = session;
    state.activeIndex = 0;
    state.example = null;
    state.view = "lecture";
    state.activeKey = session.key;
    state.home.idsError = "";
    state.sessions = core.mergeSessions(state.sessions, session, core.MAX_RECENT);
    renderAll();
    scheduleSave(true);
    if (!(options && options.silent)) {
      dock("已开始讲题：" + session.title + "（" + session.items.length + " 项）", "info");
    }
  }

  function goHome() {
    state.view = "home";
    state.session = null;
    state.example = null;
    state.activeIndex = 0;
    state.activeKey = "";
    renderAll();
    scheduleSave(true);
  }

  function continueSession(key) {
    var found = findSession(key);
    if (!found) return;
    var copy = {};
    Object.keys(found).forEach(function (name) { copy[name] = found[name]; });
    copy.updated_at = new Date().toISOString();
    startSession(copy);
  }

  function switchIndex(index) {
    if (!state.session) return;
    if (index < 0 || index >= state.session.items.length) return;
    state.activeIndex = index;
    state.example = null;
    renderAll();
  }

  function openExample(questionId) {
    if (!state.session || typeof questionId !== "string" || !questionId) return;
    var item = state.session.items[state.activeIndex];
    if (!item || item.kind !== "knowledge") return;
    if ((item.example_ids || []).indexOf(questionId) < 0) return;
    state.example = { questionId: questionId };
    renderAll();
  }

  function backToKnowledge() {
    state.example = null;
    renderAll();
  }

  function retryQuestion(id) {
    if (!id) return;
    state.questions[id] = null;
    renderAll();
  }

  // ---------- 首页入口 ----------
  function startSingleQuestion(id) {
    var session;
    try {
      session = core.normalizeSession({
        title: "讲题 · " + id,
        source: "bank",
        source_id: "q-" + id,
        items: [{ kind: "question", question_id: id, number: 1, section: "", score: 0, note: "" }]
      });
    } catch (error) {
      toast(error.message);
      return;
    }
    startSession(session);
  }

  function startSelected() {
    var ids = state.home.results.map(function (item) { return item.id; }).filter(function (id) {
      return state.home.selected[id];
    });
    if (!ids.length) return;
    var items = ids.map(function (id, index) {
      return { kind: "question", question_id: id, number: index + 1, section: "", score: 0, note: "" };
    });
    var session;
    try {
      session = core.normalizeSession({
        title: "题库选题 · " + ids.length + " 题",
        source: "bank",
        source_id: "search-" + core.stableHash(state.home.query + "|" + ids.join(",")),
        items: items
      });
    } catch (error) {
      state.home.searchError = error.message;
      renderAll();
      return;
    }
    state.home.selected = Object.create(null);
    startSession(session);
  }

  function loadIds(rawText) {
    state.home.idsText = String(rawText == null ? "" : rawText);
    var ids = core.parseQuestionIds(state.home.idsText);
    if (!ids.length) {
      state.home.idsError = "没有识别到 q_ 开头的题目 id，请检查输入（空格、逗号或换行分隔）。";
      renderAll();
      return;
    }
    state.home.idsError = "";
    var items = ids.map(function (id, index) {
      return { kind: "question", question_id: id, number: index + 1, section: "", score: 0, note: "" };
    });
    var session;
    try {
      session = core.normalizeSession({
        title: "自由讲题 · " + ids.length + " 题",
        source: "bank",
        source_id: "ids-" + core.stableHash(ids.join(",")),
        items: items
      });
    } catch (error) {
      state.home.idsError = error.message;
      renderAll();
      return;
    }
    startSession(session);
  }

  function searchFallbackAllowed(error) {
    var code = error && error.code;
    return code === "UNSUPPORTED_METHOD"
      || (typeof code === "string" && code.indexOf("HOST_") === 0);
  }

  function searchBank(rawQuery) {
    var query = String(rawQuery == null ? "" : rawQuery).trim().slice(0, 100);
    state.home.query = query;
    state.home.searchError = "";
    state.home.searchTried = true;
    state.home.searching = true;
    state.home.results = [];
    state.home.selected = Object.create(null);
    renderAll();
    var payload = { q: query, page: 1, page_size: 12 };
    hostCall("bank.list", payload).catch(function (error) {
      if (searchFallbackAllowed(error)) return hostCall("bank.search", payload);
      throw error;
    }).then(function (result) {
      var items = result && Array.isArray(result.items) ? result.items : [];
      state.home.results = items.map(function (item) {
        return {
          id: item && (item.id || item.question_id),
          type: item && item.type,
          difficulty: item && item.difficulty,
          stem: item && (item.stem || item.stem_preview || "")
        };
      }).filter(function (item) { return item.id; });
      state.home.searching = false;
      renderAll();
    }).catch(function (error) {
      state.home.searching = false;
      state.home.searchError = "搜索失败：" + ((error && error.message) || "未知原因")
        + "。可改用题目 ID 开始讲。";
      renderAll();
    });
  }

  // ---------- 持久化 ----------
  function looksUnsupported(error) {
    var code = error && error.code;
    var message = String((error && error.message) || "");
    return code === "UNSUPPORTED_METHOD" || code === "HOST_404"
      || message.indexOf("未开放方法") >= 0 || message.indexOf("未实现方法") >= 0
      || message.indexOf("Not Found") >= 0;
  }

  function loadPersistence() {
    if (loadPromise) return loadPromise;
    loadPromise = new Promise(function (resolve) {
      if (window.parent === window) {
        state.storageAvailable = false;
        state.storageUnsupported = true;
        resolve();
        return;
      }
      hostCall("lecture.sessions_load", {}).then(function (doc) {
        var normalized = core.normalizeSavedDocument(doc);
        var localSession = state.session;
        state.sessions = normalized.sessions;
        state.annotations = normalized.annotations;
        state.activeKey = normalized.active_key;
        state.storageAvailable = true;
        annotate.loadAnnotations(store, normalized.annotations);
        if (localSession) {
          // 读盘期间老师已经先开讲了：保留这条新会话，不能被随后返回的旧清单覆盖。
          state.sessions = core.mergeSessions(state.sessions, localSession, core.MAX_RECENT);
          state.session = localSession;
          state.activeKey = localSession.key;
          state.view = "lecture";
          renderAll();
        } else {
          var existing = state.activeKey ? findSession(state.activeKey) : null;
          if (existing) {
            state.session = existing;
            state.activeIndex = 0;
            state.example = null;
            state.view = "lecture";
            renderAll();
          } else {
            renderAll();
          }
        }
        resolve();
      }, function (error) {
        state.storageAvailable = false;
        if (looksUnsupported(error)) {
          state.storageUnsupported = true;
          dock("讲题台存储后端不可用（宿主可能需重启以加载新路由），本次会话与批注只保留在页面内。", "warn");
        } else {
          dock("读取讲题记录失败：" + ((error && error.message) || "未知原因") + "，本页仍可继续讲题。", "warn");
        }
        renderAll();
        resolve();
      });
    }).then(function () { resolveStorageReady(); }, function () { resolveStorageReady(); });
    return loadPromise;
  }

  function scheduleSave(immediate) {
    if (!stageMode) return;
    if (saveTimer) {
      window.clearTimeout(saveTimer);
      saveTimer = 0;
    }
    if (immediate) {
      flushSave();
      return;
    }
    saveTimer = window.setTimeout(function () {
      saveTimer = 0;
      flushSave();
    }, SAVE_DEBOUNCE_MS);
  }

  function flushSave() {
    if (!stageMode || state.storageUnsupported) return;
    if (state.saveInFlight) {
      state.saveAgain = true;
      return;
    }
    state.saveInFlight = true;
    var annotations = annotate.toAnnotationList(store, core.MAX_ANNOTATIONS);
    var payload = core.buildSavePayload(state.sessions, annotations, state.activeKey || "");
    hostCall("lecture.sessions_save", payload).then(function () {
      state.storageAvailable = true;
      state.saveInFlight = false;
      if (state.saveAgain) {
        state.saveAgain = false;
        flushSave();
      }
    }, function (error) {
      state.saveInFlight = false;
      state.saveAgain = false;
      if (looksUnsupported(error)) {
        state.storageUnsupported = true;
        state.storageAvailable = false;
        dock("宿主未开放讲题记录存储（需重启底座加载新路由），本次会话与批注只保留在页面内。", "warn");
      } else {
        dock("讲题记录保存失败：" + ((error && error.message) || "未知原因"), "warn");
      }
    });
  }

  // ---------- 命令与协议 ----------
  function handleCommandExecute(source, message) {
    var payload = message.payload || {};
    var commandId = typeof payload.command_id === "string" ? payload.command_id : "";
    var outcome = core.handleCommand(commandId, payload.context);
    if (!outcome.ok) {
      respond(source, message.id, false, null, outcome.code, outcome.message);
      return;
    }
    storageReady.then(function () {
      startSession(outcome.session, { silent: true });
      respond(source, message.id, true, outcome.result);
      dock("命令已切换讲题会话：" + outcome.session.title
        + "（" + outcome.session.items.length + " 项）。", "info");
    });
  }

  function escapeHtml(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  window.addEventListener("message", function (event) {
    var message = event.data;
    if (!message || message.protocol !== PROTOCOL) return;

    if (message.kind === "response" && pending.has(message.id)) {
      var waiter = pending.get(message.id);
      pending.delete(message.id);
      if (message.ok) {
        waiter.resolve(message.result || {});
      } else {
        var detail = message.error || {};
        var error = new Error(detail.message || detail.code || "宿主返回失败");
        error.code = detail.code || "HOST_ERROR";
        waiter.reject(error);
      }
      return;
    }

    if (message.kind === "notification") {
      var eventName = String(message.event || "");
      if (eventName === "plugin.deactivate") flushSave();
      return;
    }

    if (message.kind !== "request") return;

    if (message.method === "plugin.activate") {
      stageMode = true;
      if (root) root.hidden = false;
      loadPersistence();
      renderAll();
      if (window.JzoMath && typeof window.JzoMath.onReady === "function") {
        window.JzoMath.onReady(function () { renderAll(); });
      }
      respond(event.source, message.id, true, { ready: true, plugin_id: PLUGIN_ID, api_version: "1.0" });
      return;
    }
    if (message.method === "plugin.deactivate") {
      flushSave();
      stageMode = false;
      if (root) root.hidden = true;
      respond(event.source, message.id, true, { ready: false });
      return;
    }
    if (message.method === "command.execute") {
      handleCommandExecute(event.source, message);
      return;
    }
    if (message.method === "question.render") {
      var question = (message.payload && message.payload.question) || {};
      if (typeof question.stem !== "string") {
        respond(event.source, message.id, false, null, "INVALID_PAYLOAD", "题目缺少 stem。");
        return;
      }
      respond(event.source, message.id, true, {
        html: '<article class="lc-question">' + escapeHtml(question.stem) + "</article>",
        height: 120
      });
      return;
    }
    respond(event.source, message.id, false, null, "UNSUPPORTED_METHOD",
      "未实现的方法：" + String(message.method));
  });

  if (window.parent === window && root) {
    root.hidden = false;
    state.storageAvailable = false;
    state.storageUnsupported = true;
    renderAll();
  }
})();
