/**
 * core_selection.js —— 筛选条件、分组配题分配与 AI 选题解析（纯逻辑，可 Node 直测）。
 *
 * 分组配题参考 JudgePeach/math-question-bank 的 paper_blueprint.py（AGPL-3.0-only，
 * 已修改）：按组收集候选、组间去重、以最小代价增广路最大化满足各组题量；
 * 字段名按本项目口径把「主要考点」换成「知识点」。
 */
(function (global) {
  "use strict";

  var MAX_GROUPS = 10;
  var MAX_GROUP_COUNT = 30;
  var MAX_TOTAL_COUNT = 30;
  var MAX_CANDIDATES = 120;
  var RULE_FIELDS = [
    { value: "all", label: "全部字段" },
    { value: "stem", label: "题干" },
    { value: "answer", label: "答案" },
    { value: "solution", label: "解析" },
    { value: "source", label: "来源" },
    { value: "tags", label: "标签" }
  ];

  function normalizeRefValue(value) {
    var text = String(value == null ? "" : value).trim();
    return text;
  }

  function normalizeRules(rows) {
    var out = [];
    (Array.isArray(rows) ? rows : []).forEach(function (row) {
      if (!row || out.length >= 8) return;
      var field = ["all", "stem", "answer", "solution", "source", "tags"].indexOf(row.field) >= 0
        ? row.field : "all";
      var operator = row.operator === "exclude" ? "exclude" : "include";
      var keyword = normalizeRefValue(row.keyword).slice(0, 100);
      if (!keyword) return;
      out.push({ field: field, operator: operator, keyword: keyword });
    });
    return out;
  }

  function buildBankPayload(filters, page, pageSize) {
    var f = filters || {};
    var payload = {
      grade: normalizeRefValue(f.grade),
      difficulty: normalizeRefValue(f.difficulty),
      type: normalizeRefValue(f.type),
      module: normalizeRefValue(f.module),
      textbook: normalizeRefValue(f.textbook),
      chapter: normalizeRefValue(f.chapter),
      topic: normalizeRefValue(f.topic),
      q: normalizeRefValue(f.keyword).slice(0, 100),
      rules: normalizeRules(f.rules),
      page: Math.max(1, Number(page) || 1),
      page_size: Math.max(1, Math.min(100, Number(pageSize) || 10))
    };
    return payload;
  }

  function filterSummary(filters, catalog) {
    var f = filters || {};
    var chips = [];
    function add(key, label, value) {
      if (!value) return;
      chips.push({ key: key, label: label, value: String(value) });
    }
    var books = (catalog && catalog.textbooks) || [];
    var book = books.filter(function (item) { return String(item.id) === String(f.textbook); })[0];
    add("textbook", "册次", book ? (book.version_name ? book.version_name + " · " : "") + (book.name || "") : f.textbook);
    var chapters = (catalog && catalog.chapters) || [];
    var chapter = chapters.filter(function (item) { return String(item.id) === String(f.chapter); })[0];
    add("chapter", "章节", chapter ? chapter.name : f.chapter);
    var points = (catalog && catalog.knowledge) || [];
    var point = points.filter(function (item) {
      return item.code === f.topic || String(item.id) === String(f.topic);
    })[0];
    add("topic", "知识点", point ? point.name : f.topic);
    add("type", "题型", f.type);
    add("difficulty", "难度", f.difficulty);
    add("grade", "年级", f.grade);
    normalizeRules(f.rules).forEach(function (rule, index) {
      var field = RULE_FIELDS.filter(function (item) { return item.value === rule.field; })[0];
      add("rule:" + index, (rule.operator === "exclude" ? "不含" : "含") + (field ? field.label : rule.field), rule.keyword);
    });
    if (normalizeRefValue(f.keyword)) add("keyword", "关键词", f.keyword);
    return chips;
  }

  function contentKey(question) {
    var q = question || {};
    var opts = (q.options || []).map(function (item) { return item && item.content || ""; }).join("|");
    return [q.type || "", String(q.stem || "").replace(/\s+/g, " "), opts].join("::");
  }

  function candidateQuestions(groupCandidates, excludedIds, excludedKeys) {
    var excluded = {};
    (excludedIds || []).forEach(function (id) { excluded[id] = true; });
    var excludedKeyMap = {};
    (excludedKeys || []).forEach(function (key) { excludedKeyMap[key] = true; });
    return (groupCandidates || []).map(function (list) {
      var seenKeys = {};
      var out = [];
      (list || []).forEach(function (question) {
        if (!question || !question.id || excluded[question.id]) return;
        var key = contentKey(question);
        if (excludedKeyMap[key] || seenKeys[key]) return;
        seenKeys[key] = key;
        out.push(question);
      });
      return out;
    });
  }

  function fillSlot(start, options, owner) {
    var distance = {};
    var parent = {};
    var queue = [start];
    var pending = {};
    pending[start] = true;
    distance[start] = 0;
    var end = null;
    while (queue.length) {
      var row = queue.shift();
      delete pending[row];
      var choices = options[row] || {};
      Object.keys(choices).forEach(function (stem) {
        var rank = choices[stem].rank;
        var cost = distance[row] + rank;
        var other = owner[stem];
        if (other === undefined) {
          if (end === null || cost < end.cost) end = { cost: cost, row: row, stem: stem };
          return;
        }
        if (other === row) return;
        var otherRank = options[other] && options[other][stem] ? options[other][stem].rank : 0;
        cost -= otherRank;
        if (distance[other] !== undefined && distance[other] <= cost) return;
        distance[other] = cost;
        parent[other] = { row: row, stem: stem };
        if (!pending[other]) {
          pending[other] = true;
          queue.push(other);
        }
      });
    }
    if (end === null) return false;
    var currentRow = end.row;
    var currentStem = end.stem;
    while (currentRow !== start) {
      owner[currentStem] = currentRow;
      var previous = parent[currentRow];
      if (!previous) break;
      currentRow = previous.row;
      currentStem = previous.stem;
    }
    owner[currentStem] = start;
    return true;
  }

  function allocateBlueprint(rows, groupCandidates, excludedIds, excludedKeys) {
    var cleanRows = [];
    var list = Array.isArray(rows) ? rows : [];
    for (var index = 0; index < list.length && index < MAX_GROUPS; index += 1) {
      var row = list[index] || {};
      var count = Math.floor(Number(row.count));
      if (!(count >= 1 && count <= MAX_GROUP_COUNT)) {
        throw new Error("第 " + (index + 1) + " 组题量须为 1–30 的整数");
      }
      cleanRows.push({
        index: index,
        count: count,
        textbook: String(row.textbook || ""),
        chapter: String(row.chapter || ""),
        topic: String(row.topic || ""),
        type: String(row.type || ""),
        difficulty: String(row.difficulty || "")
      });
    }
    if (!cleanRows.length) throw new Error("请先添加至少一组分组配题");
    var total = cleanRows.reduce(function (sum, row) { return sum + row.count; }, 0);
    if (total > MAX_TOTAL_COUNT) throw new Error("分组配题的合计题数不能超过 " + MAX_TOTAL_COUNT);

    var candidatesByGroup = candidateQuestions(groupCandidates, excludedIds, excludedKeys);
    var questions = {};
    var stems = {};
    var options = [];
    candidatesByGroup.forEach(function (listForGroup) {
      var choices = {};
      listForGroup.forEach(function (question, rank) {
        questions[question.id] = question;
        var stem = contentKey(question);
        stems[question.id] = stem;
        if (!choices[stem] || rank < choices[stem].rank) {
          choices[stem] = { rank: rank, qid: question.id };
        }
      });
      options.push(choices);
    });
    var scarceFirst = cleanRows.map(function (row, idx) {
      return {
        idx: idx,
        ratio: Object.keys(options[idx]).length / row.count
      };
    }).sort(function (a, b) { return a.ratio - b.ratio || a.idx - b.idx; });
    var owner = {};
    scarceFirst.forEach(function (entry) {
      var idx = entry.idx;
      for (var slot = 0; slot < cleanRows[idx].count; slot += 1) {
        if (!fillSlot(idx, options, owner)) break;
      }
    });
    var selected = [];
    var reports = [];
    cleanRows.forEach(function (row, idx) {
      var chosen = Object.keys(options[idx] || {}).filter(function (stem) {
        return owner[stem] === idx;
      }).map(function (stem) {
        return options[idx][stem];
      }).sort(function (a, b) { return a.rank - b.rank; });
      var ids = chosen.map(function (item) { return item.qid; });
      ids.forEach(function (id) { if (questions[id]) selected.push(questions[id]); });
      var eligible = {};
      (candidatesByGroup[idx] || []).forEach(function (question) {
        eligible[contentKey(question)] = true;
      });
      var shared = Object.keys(eligible).filter(function (stem) {
        return owner[stem] !== undefined && owner[stem] !== idx;
      }).length;
      reports.push({
        index: idx + 1,
        requested: row.count,
        selected: ids.length,
        shortfall: row.count - ids.length,
        ids: ids,
        candidate_count: Object.keys(eligible).length,
        allocated_to_other_groups: shared
      });
    });
    return { selected: selected, reports: reports, totalRequested: total, totalSelected: selected.length };
  }

  function questionPlain(question, limit) {
    var q = question || {};
    var text = String(q.stem || "")
      .replace(/!\[[^\]]*\]\([^)]*\)/g, "[图]")
      .replace(/\$\$?/g, "")
      .replace(/\\[A-Za-z]+/g, "")
      .replace(/\s+/g, " ").trim();
    var max = limit || 180;
    if (text.length > max) text = text.slice(0, max) + "…";
    return text;
  }

  function buildAiPrompt(requirement, candidates, limit) {
    var count = Math.max(1, Math.min(30, Number(limit) || 10));
    var lines = [];
    (candidates || []).slice(0, MAX_CANDIDATES).forEach(function (question, index) {
      var tags = [];
      var taxonomy = question.taxonomy || {};
      if (taxonomy.knowledge_names && typeof taxonomy.knowledge_names === "object") {
        Object.keys(taxonomy.knowledge_names).forEach(function (code) {
          var value = taxonomy.knowledge_names[code];
          if (value && tags.indexOf(value) < 0) tags.push(value);
        });
      }
      var src = question.source && typeof question.source === "object"
        ? (question.source.paper_title || "") : "";
      lines.push((index + 1) + ". id=" + question.id
        + " | 题型=" + (question.type || "")
        + " | 难度=" + (question.difficulty || "")
        + " | 知识点=" + (tags.slice(0, 4).join("、") || "无")
        + (src ? " | 来源=" + String(src).slice(0, 40) : "")
        + " | 题干=" + questionPlain(question, 160));
    });
    var system = [
      "你是高中数学组卷助教。请严格从给定候选题列表中挑选题目，只能返回候选题的 id，不得编造。",
      "只输出一个 JSON 对象，格式：{\"selected_ids\":[\"q_...\"],\"reason\":\"简要选题说明\"}，不要输出 Markdown 或其它解释。",
      "优先满足老师的考查目标、题型/难度分布与知识点覆盖；题量必须不超过要求；同一 id 不得重复。"
    ].join("\n");
    var prompt = [
      "【老师要求】" + String(requirement || "按常规考试要求选题").slice(0, 1000),
      "【需要选题数量】" + count,
      "【候选题（共 " + lines.length + " 题）】",
      lines.join("\n")
    ].join("\n\n");
    return { system: system, prompt: prompt, limit: count };
  }

  function stripFences(text) {
    var raw = String(text || "").trim();
    raw = raw.replace(/^```[a-zA-Z]*\s*/, "").replace(/\s*```$/, "").trim();
    var start = raw.indexOf("{");
    var end = raw.lastIndexOf("}");
    if (start >= 0 && end > start) return raw.slice(start, end + 1);
    return raw;
  }

  function parseAiSelection(content, validIds) {
    var valid = {};
    (validIds || []).forEach(function (id) { valid[id] = true; });
    var parsed = null;
    var text = stripFences(content);
    try { parsed = JSON.parse(text); } catch (error) { parsed = null; }
    var rawIds = [];
    var reason = "";
    if (parsed && typeof parsed === "object") {
      if (Array.isArray(parsed.selected_ids)) rawIds = parsed.selected_ids;
      else if (Array.isArray(parsed.ids)) rawIds = parsed.ids;
      else if (Array.isArray(parsed.selected)) rawIds = parsed.selected;
      if (typeof parsed.reason === "string") reason = parsed.reason.trim().slice(0, 1000);
    }
    if (!rawIds.length) {
      var matches = String(content || "").match(/q_[A-Za-z0-9_-]{6,64}/g) || [];
      rawIds = matches;
    }
    var accepted = [];
    var invalid = [];
    rawIds.forEach(function (value) {
      var id = String(value || "").trim();
      if (!id) return;
      if (!valid[id]) {
        if (invalid.indexOf(id) < 0) invalid.push(id);
        return;
      }
      if (accepted.indexOf(id) < 0) accepted.push(id);
    });
    return { ids: accepted, invalid: invalid, reason: reason };
  }

  global.JzoPaperSelection = {
    MAX_CANDIDATES: MAX_CANDIDATES,
    MAX_GROUPS: MAX_GROUPS,
    MAX_GROUP_COUNT: MAX_GROUP_COUNT,
    MAX_TOTAL_COUNT: MAX_TOTAL_COUNT,
    RULE_FIELDS: RULE_FIELDS,
    allocateBlueprint: allocateBlueprint,
    buildAiPrompt: buildAiPrompt,
    buildBankPayload: buildBankPayload,
    contentKey: contentKey,
    filterSummary: filterSummary,
    normalizeRules: normalizeRules,
    parseAiSelection: parseAiSelection,
    questionPlain: questionPlain
  };
})(window);
