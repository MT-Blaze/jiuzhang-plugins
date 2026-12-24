/**
 * 讲题台 · 纯逻辑核心（org.jiuzhang.lecture / core_session.js）。
 *
 * 不带 DOM、不碰宿主：讲题清单归一、命令处理、一题多解排序、最近会话合并、
 * 批注键与落盘文档整形都在这里，Node 单测可以直接加载。
 *
 * 题目字段以底座 Question 3.2 为准：方案/答案/解析/配图由 ui_rich.js 安全渲染。
 * 一题多解口径：有 solutions 数组就逐条展示、主解在前并带标题；
 * 没有 solutions（或为空）时退回单值 solution。
 */
(function (global) {
  "use strict";

  var START_LECTURE_COMMAND = "org.jiuzhang.action.view.start_lecture";
  var SOURCES = ["paper", "handout", "bank", "pending", "demo"];
  var KINDS = ["question", "knowledge"];
  var QUESTION_ID_RE = /^q_[A-Za-z0-9_-]{1,78}$/;
  var MAX_ITEMS = 200;
  var MAX_RECENT = 20;
  var MAX_ANNOTATIONS = 300;
  var MAX_EXAMPLES = 20;
  var MAX_STROKES = 300;
  var MAX_POINTS = 2000;

  var SOURCE_LABELS = {
    paper: "试卷", handout: "讲义", bank: "题库", pending: "待审", demo: "示例"
  };
  var QUESTION_TYPES = {
    single_choice: "单选题", multiple_choice: "多选题", fill_blank: "填空题",
    solution: "解答题", proof: "证明题"
  };
  var DIFFICULTY_LABELS = { L1: "基础", L2: "中档", L3: "较难", L4: "难", L5: "融合创新" };

  function invalid(message) {
    var error = new Error(message);
    error.code = "BAD_PARAMS";
    return error;
  }

  function text(value, max) {
    if (value === undefined || value === null) return "";
    return String(value).trim().slice(0, max || 4000);
  }

  function finiteNumber(value) {
    return typeof value === "number" && isFinite(value);
  }

  function stableHash(value) {
    var source = String(value == null ? "" : value);
    var hash = 5381;
    for (var index = 0; index < source.length; index += 1) {
      hash = ((hash << 5) + hash + source.charCodeAt(index)) >>> 0;
    }
    return hash.toString(36);
  }

  function sourceLabel(source) {
    return SOURCE_LABELS[source] || text(source, 20) || "讲题";
  }

  function typeLabel(type) {
    return QUESTION_TYPES[type] || text(type, 20);
  }

  function difficultyLabel(level) {
    return DIFFICULTY_LABELS[level] || text(level, 20);
  }

  function formatTime(value) {
    var raw = text(value, 40);
    if (!raw) return "";
    var date = new Date(raw);
    if (isNaN(date.getTime())) return raw;
    function pad(number) { return number < 10 ? "0" + number : String(number); }
    return (date.getMonth() + 1) + "月" + date.getDate() + "日 "
      + pad(date.getHours()) + ":" + pad(date.getMinutes());
  }

  /** 讲题清单的单项归一；未知键当场拒绝，避免把契约外的字段带进会话。 */
  function normalizeItem(raw, index) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      throw invalid("第 " + (index + 1) + " 个清单项必须是对象");
    }
    var allowed = ["kind", "question_id", "number", "section", "score", "note",
      "point_id", "title", "example_ids"];
    var keys = Object.keys(raw);
    for (var k = 0; k < keys.length; k += 1) {
      if (allowed.indexOf(keys[k]) < 0) {
        throw invalid("第 " + (index + 1) + " 项含未知字段：" + keys[k]);
      }
    }
    var kind = raw.kind;
    if (kind === undefined || kind === null || kind === "") {
      kind = raw.question_id ? "question" : "knowledge";
    }
    if (KINDS.indexOf(kind) < 0) {
      throw invalid("第 " + (index + 1) + " 项的 kind 只接受 question/knowledge");
    }
    var note = text(raw.note, 500);
    if (raw.note !== undefined && raw.note !== null && typeof raw.note !== "string") {
      throw invalid("第 " + (index + 1) + " 项 note 必须是字符串");
    }
    if (kind === "question") {
      if (typeof raw.question_id !== "string" || !QUESTION_ID_RE.test(raw.question_id)) {
        throw invalid("第 " + (index + 1) + " 项 question_id 必须是 q_ 开头的公开 id");
      }
      var number = raw.number === undefined || raw.number === null ? index + 1 : raw.number;
      if (typeof number !== "number" || !isFinite(number) || Math.floor(number) !== number
          || number < 1 || number > 999) {
        throw invalid("第 " + (index + 1) + " 项 number 必须是 1–999 的整数");
      }
      var score = raw.score === undefined || raw.score === null ? 0 : raw.score;
      if (!finiteNumber(score) || score < 0 || score > 999) {
        throw invalid("第 " + (index + 1) + " 项 score 必须是 0–999 的数字");
      }
      if (raw.section !== undefined && raw.section !== null && typeof raw.section !== "string") {
        throw invalid("第 " + (index + 1) + " 项 section 必须是字符串");
      }
      return {
        kind: "question",
        question_id: raw.question_id,
        number: number,
        section: text(raw.section, 40),
        score: score,
        note: note
      };
    }
    if (typeof raw.title !== "string" || !raw.title.trim()) {
      throw invalid("第 " + (index + 1) + " 个知识点项缺少 title");
    }
    if (raw.title.length > 120) {
      throw invalid("第 " + (index + 1) + " 项 title 超过 120 字上限");
    }
    if (raw.point_id !== undefined && raw.point_id !== null && typeof raw.point_id !== "string") {
      throw invalid("第 " + (index + 1) + " 项 point_id 必须是字符串");
    }
    var rawExamples = raw.example_ids === undefined || raw.example_ids === null
      ? [] : raw.example_ids;
    if (!Array.isArray(rawExamples) || rawExamples.length > MAX_EXAMPLES) {
      throw invalid("第 " + (index + 1) + " 项 example_ids 必须是不超过 "
        + MAX_EXAMPLES + " 项的数组");
    }
    var examples = [];
    rawExamples.forEach(function (value, position) {
      if (typeof value !== "string" || !QUESTION_ID_RE.test(value)) {
        throw invalid("第 " + (index + 1) + " 项 example_ids[" + position
          + "] 必须是 q_ 开头的公开 id");
      }
      if (examples.indexOf(value) < 0) examples.push(value);
    });
    return {
      kind: "knowledge",
      point_id: text(raw.point_id, 80),
      title: raw.title.trim(),
      example_ids: examples,
      note: note
    };
  }

  /** 讲题清单归一；返回带稳定 key 的会话对象（source+source_id 决定会话归属）。 */
  function normalizeSession(input, options) {
    var opts = options || {};
    if (!input || typeof input !== "object" || Array.isArray(input)) {
      throw invalid("讲题清单必须是对象");
    }
    var allowed = ["title", "source", "source_id", "items"];
    var keys = Object.keys(input);
    for (var k = 0; k < keys.length; k += 1) {
      if (allowed.indexOf(keys[k]) < 0) {
        throw invalid("讲题清单含未知字段：" + keys[k]);
      }
    }
    if (input.title !== undefined && input.title !== null && typeof input.title !== "string") {
      throw invalid("title 必须是字符串");
    }
    if (input.title && input.title.length > 80) {
      throw invalid("title 超过 80 字上限");
    }
    var title = text(input.title, 80) || "讲题";
    var source = input.source === undefined || input.source === null || input.source === ""
      ? "demo" : input.source;
    if (SOURCES.indexOf(source) < 0) {
      throw invalid("source 只接受 " + SOURCES.join("/"));
    }
    if (input.source_id !== undefined && input.source_id !== null
        && typeof input.source_id !== "string") {
      throw invalid("source_id 必须是字符串");
    }
    if (input.source_id && input.source_id.length > 80) {
      throw invalid("source_id 超过 80 字上限");
    }
    var sourceId = text(input.source_id, 80);
    if (!Array.isArray(input.items) || input.items.length < 1) {
      throw invalid("items 必须是非空数组");
    }
    if (input.items.length > MAX_ITEMS) {
      throw invalid("items 最多 " + MAX_ITEMS + " 项");
    }
    var items = input.items.map(function (item, index) {
      return normalizeItem(item, index);
    });
    var key = opts.key || (source + ":" + (sourceId
      || ("adhoc-" + stableHash(JSON.stringify({ title: title, items: items })))));
    return {
      key: key.slice(0, 120),
      title: title,
      source: source,
      source_id: sourceId,
      updated_at: opts.updated_at || opts.now || new Date().toISOString(),
      items: items
    };
  }

  function handleCommand(commandId, context) {
    if (commandId === "org.jiuzhang.action.view.start_lecture") {
      try {
        var session = normalizeSession(context);
        return {
          ok: true,
          session: session,
          result: {
            session_key: session.key,
            title: session.title,
            source: session.source,
            item_count: session.items.length
          }
        };
      } catch (error) {
        return { ok: false, code: error.code || "BAD_PARAMS", message: error.message };
      }
    }
    return {
      ok: false,
      code: "UNKNOWN_COMMAND",
      message: "未声明的命令：" + String(commandId || "")
    };
  }

  /**
   * 一题多解：主解在前、其余保持原顺序；每条都带标题。
   * 没有 solutions（或为空）时退回单值 solution；两者皆无返回空数组。
   */
  function buildSolutions(question) {
    var doc = question && typeof question === "object" ? question : {};
    var rawList = Array.isArray(doc.solutions) ? doc.solutions : [];
    var parsed = [];
    rawList.forEach(function (item, index) {
      if (!item || typeof item !== "object") return;
      var content = typeof item.content === "string" ? item.content : "";
      if (!content.trim()) return;
      parsed.push({
        rawTitle: typeof item.title === "string" ? item.title.trim() : "",
        content: content,
        is_primary: item.is_primary === true,
        originalIndex: index
      });
    });
    if (parsed.length) {
      var primaryAt = -1;
      for (var i = 0; i < parsed.length; i += 1) {
        if (parsed[i].is_primary) { primaryAt = i; break; }
      }
      if (primaryAt < 0 && typeof doc.solution === "string" && doc.solution.trim()) {
        for (var j = 0; j < parsed.length; j += 1) {
          if (parsed[j].content === doc.solution) { primaryAt = j; break; }
        }
      }
      if (primaryAt < 0) primaryAt = 0;
      var ordered = [parsed[primaryAt]];
      parsed.forEach(function (item, index) {
        if (index !== primaryAt) ordered.push(item);
      });
      return ordered.map(function (item) {
        var primary = item.originalIndex === parsed[primaryAt].originalIndex;
        return {
          title: item.rawTitle || (primary ? "主解" : "解法 " + (item.originalIndex + 1)),
          content: item.content,
          is_primary: primary
        };
      });
    }
    if (typeof doc.solution === "string" && doc.solution.trim()) {
      return [{ title: "解析", content: doc.solution, is_primary: true }];
    }
    return [];
  }

  function answerText(question) {
    var answer = question && question.answer;
    if (!answer || typeof answer !== "object") return "";
    if (answer.kind === "choice" && Array.isArray(answer.choice_keys) && answer.choice_keys.length) {
      return answer.choice_keys.map(function (key) { return String(key); }).join("、");
    }
    if (typeof answer.content === "string" && answer.content.trim()) return answer.content;
    if (typeof answer.final === "string" && answer.final.trim()) return answer.final;
    return "";
  }

  function answerFinal(question) {
    var answer = question && question.answer;
    if (!answer || typeof answer !== "object") return "";
    return typeof answer.final === "string" ? answer.final.trim() : "";
  }

  function itemKeyFor(item) {
    if (!item) return "item";
    if (item.kind === "knowledge") {
      return "k:" + (item.point_id || ("title-" + stableHash(item.title || "")));
    }
    return "q:" + (item.question_id || "unknown");
  }

  function annotationKey(source, sourceId, itemKey) {
    return [text(source, 20), text(sourceId, 80), text(itemKey, 160)].join("|");
  }

  function mergeSessions(sessions, session, max) {
    var limit = max || MAX_RECENT;
    var list = Array.isArray(sessions) ? sessions.slice() : [];
    var next = [session];
    list.forEach(function (item) {
      if (item && item.key !== session.key) next.push(item);
    });
    return next.slice(0, limit);
  }

  function clamp(value, minimum, maximum) {
    return Math.min(maximum, Math.max(minimum, value));
  }

  function cleanStroke(raw, fallbackColor, fallbackWidth) {
    if (!raw || typeof raw !== "object") return null;
    var color = typeof raw.color === "string" && /^#[0-9a-fA-F]{3,8}$/.test(raw.color)
      ? raw.color : fallbackColor;
    var width = finiteNumber(raw.width) ? clamp(raw.width, 0.5, 24) : fallbackWidth;
    var points = [];
    (Array.isArray(raw.points) ? raw.points : []).slice(0, MAX_POINTS).forEach(function (point) {
      if (!Array.isArray(point) || point.length !== 2) return;
      if (!finiteNumber(point[0]) || !finiteNumber(point[1])) return;
      points.push([Math.round(clamp(point[0], 0, 1) * 10000) / 10000,
        Math.round(clamp(point[1], 0, 1) * 10000) / 10000]);
    });
    if (!points.length) return null;
    return { color: color, width: width, erase: raw.erase === true, points: points };
  }

  function cleanAnnotationRow(raw, index) {
    if (!raw || typeof raw !== "object") return null;
    var source = String(raw.source || "");
    var sourceId = text(raw.source_id, 80);
    var itemKey = text(raw.item_key, 160);
    if (SOURCES.indexOf(source) < 0 || !itemKey) return null;
    var strokes = [];
    (Array.isArray(raw.strokes) ? raw.strokes : []).slice(0, MAX_STROKES).forEach(function (stroke) {
      var cleaned = cleanStroke(stroke, "#a63b2b", 3);
      if (cleaned) strokes.push(cleaned);
    });
    return {
      key: annotationKey(source, sourceId, itemKey),
      source: source,
      source_id: sourceId,
      item_key: itemKey,
      strokes: strokes
    };
  }

  /** 把后端读回的嵌套文档整形成稳定形状；坏条目跳过，不拖垮整份记录。 */
  function normalizeSavedDocument(raw) {
    var doc = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    var sessions = [];
    var seen = {};
    (Array.isArray(doc.sessions) ? doc.sessions : []).forEach(function (row) {
      if (!row || typeof row !== "object" || !row.key || seen[row.key]) return;
      if (sessions.length >= MAX_RECENT) return;
      try {
        var session = normalizeSession({
          title: row.title,
          source: row.source,
          source_id: row.source_id,
          items: row.items
        }, { key: row.key, updated_at: row.updated_at });
        seen[session.key] = true;
        sessions.push(session);
      } catch (error) {
        /* 坏会话跳过，保留其余记录 */
      }
    });
    var annotations = [];
    var seenAnnotations = {};
    (Array.isArray(doc.annotations) ? doc.annotations : []).forEach(function (row, index) {
      if (annotations.length >= MAX_ANNOTATIONS) return;
      var cleaned = cleanAnnotationRow(row, index);
      if (!cleaned || seenAnnotations[cleaned.key]) return;
      seenAnnotations[cleaned.key] = true;
      annotations.push(cleaned);
    });
    return {
      version: 1,
      active_key: text(doc.active_key, 120),
      sessions: sessions,
      annotations: annotations
    };
  }

  /** 落盘载荷：批注按 source|source_id|item_key 去空、裁到上限，会话裁到最近 20 条。 */
  function buildSavePayload(sessions, annotations, activeKey) {
    var rows = [];
    var seen = {};
    (Array.isArray(annotations) ? annotations : []).forEach(function (row, index) {
      var cleaned = cleanAnnotationRow(row, index);
      if (!cleaned || !cleaned.strokes.length || seen[cleaned.key]) return;
      seen[cleaned.key] = true;
      rows.push(cleaned);
    });
    if (rows.length > MAX_ANNOTATIONS) rows = rows.slice(rows.length - MAX_ANNOTATIONS);
    return {
      active_key: text(activeKey, 120),
      sessions: (Array.isArray(sessions) ? sessions : []).slice(0, MAX_RECENT),
      annotations: rows
    };
  }

  /** 把题干/解析压成一行摘要（首页结果与导航用），绝不当作渲染结果。 */
  function plainPreview(value, limit) {
    var max = limit || 80;
    var cleaned = String(value == null ? "" : value)
      .replace(/!\[[^\]]*\]\([^)]*\)/g, "［图］")
      .replace(/\$\$?[^$]*\$\$?/g, "…")
      .replace(/\\\[[\s\S]*?\\\]|\\\([^\n]*?\\\)/g, "…")
      .replace(/\\[a-zA-Z]+\*?(?:\[[^\]]*\])?/g, "")
      .replace(/[{}$^_]/g, "")
      .replace(/\s+/g, " ")
      .trim();
    if (cleaned.length > max) return cleaned.slice(0, max - 1) + "…";
    return cleaned;
  }

  function parseQuestionIds(value) {
    var matches = String(value == null ? "" : value).match(/q_[A-Za-z0-9_-]{1,78}/g) || [];
    var out = [];
    matches.forEach(function (id) {
      if (out.indexOf(id) < 0 && out.length < MAX_ITEMS) out.push(id);
    });
    return out;
  }

  function itemSummary(item) {
    if (!item) return "";
    if (item.kind === "knowledge") return item.title || "知识点";
    return "第 " + item.number + " 题" + (item.section ? " · " + item.section : "");
  }

  global.JzoLectureCore = {
    START_LECTURE_COMMAND: START_LECTURE_COMMAND,
    SOURCES: SOURCES,
    MAX_ITEMS: MAX_ITEMS,
    MAX_RECENT: MAX_RECENT,
    MAX_ANNOTATIONS: MAX_ANNOTATIONS,
    answerFinal: answerFinal,
    answerText: answerText,
    annotationKey: annotationKey,
    buildSavePayload: buildSavePayload,
    buildSolutions: buildSolutions,
    difficultyLabel: difficultyLabel,
    formatTime: formatTime,
    handleCommand: handleCommand,
    itemKeyFor: itemKeyFor,
    itemSummary: itemSummary,
    mergeSessions: mergeSessions,
    normalizeSavedDocument: normalizeSavedDocument,
    normalizeSession: normalizeSession,
    parseQuestionIds: parseQuestionIds,
    plainPreview: plainPreview,
    sourceLabel: sourceLabel,
    stableHash: stableHash,
    typeLabel: typeLabel
  };
})(window);
