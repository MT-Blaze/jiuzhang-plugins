/**
 * ui_ai_copilot_meta.js —— AI 识别/解析的候选上下文与元数据写回（ui_ai_copilot.js 的兄弟文件）。
 *
 * 只做三件纯事：按题干挑少量知识点候选（控制 token，不把整本字典塞给模型）、
 * 把模型返回的 difficulty / type / 模块 / 知识点整理成元数据补丁、把待人工复核
 * 的失败码翻成人话。旧测试只加载 ui_ai_copilot.js 时不依赖本文件。
 */
(function (global) {
  "use strict";

  var DIFFICULTIES = ["L1", "L2", "L3", "L4", "L5"];
  var TYPE_VALUES = ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"];
  var KNOWLEDGE_SEND_LIMIT = 30;
  var EDITOR_NS = "org.jiuzhang.editor";

  function text(value) {
    return value == null ? "" : String(value);
  }

  function trim(value, limit) {
    return text(value).trim().slice(0, limit || 200);
  }

  function matchText(value) {
    return text(value).toLowerCase().replace(/\\[a-z]+/g, " ").replace(/[^a-z0-9一-鿿]+/g, "");
  }

  function isCJK(ch) {
    return ch >= "一" && ch <= "鿿";
  }

  function grams(value, size) {
    var clean = matchText(value);
    var out = [];
    for (var index = 0; index <= clean.length - size; index += 1) {
      out.push(clean.slice(index, index + size));
    }
    return out;
  }

  /** 模块候选只留 code/name；坏行直接跳过。 */
  function normalizeModules(rows) {
    var seen = Object.create(null);
    var out = [];
    (Array.isArray(rows) ? rows : []).forEach(function (row) {
      if (!row || typeof row !== "object") return;
      var code = trim(row.code || row.module_code || row.id, 64);
      if (!code || seen[code.toLowerCase()]) return;
      seen[code.toLowerCase()] = true;
      out.push({ code: code, name: trim(row.name || code, 80) });
    });
    return out.slice(0, 60);
  }

  /** 知识点候选保留 id/code/name/module_codes：module_codes 只给本地归一，不发给模型。 */
  function normalizeKnowledge(rows) {
    var seen = Object.create(null);
    var out = [];
    (Array.isArray(rows) ? rows : []).forEach(function (row) {
      if (!row || typeof row !== "object") return;
      var id = trim(row.id || row.point_id || row.code, 64);
      var code = trim(row.code || row.id || row.point_id, 64);
      var name = trim(row.name, 80);
      if (!id || !(code || name) || seen[id.toLowerCase()]) return;
      seen[id.toLowerCase()] = true;
      var modules = Array.isArray(row.module_codes) ? row.module_codes : [];
      out.push({
        id: id,
        code: code,
        name: name || code || id,
        module_codes: modules.map(function (each) { return trim(each, 64); }).filter(Boolean)
      });
    });
    return out;
  }

  /** 按题干（可附解析）与知识点名称的汉字片段重合度挑候选，口径与后端 catalog 一致。 */
  function selectKnowledge(stem, rows, limit) {
    // AI 打标签只发末级知识点：一级章节（math.M01）与二级标签（math.M01.S01）
    // 只是展示用分组胶囊，发给模型会让它图省事只选大标签，末级知识点就空了。
    var allRows = normalizeKnowledge(rows);
    var nonChapter = allRows.filter(function (row) {
      return !/\.M\d+$/i.test(row.code || row.id);
    });
    var base = nonChapter.length ? nonChapter : allRows;
    var codes = base.map(function (row) {
      return String(row.code || row.id || "").toLowerCase();
    }).filter(Boolean);
    var leaves = base.filter(function (row) {
      var code = String(row.code || row.id || "").toLowerCase();
      if (!code) return true;
      return !codes.some(function (other) {
        return other !== code && other.indexOf(code + ".") === 0;
      });
    });
    var pool = leaves.length ? leaves : base;
    if (!pool.length) return [];
    var haystack = matchText(stem);
    var stop = "的与和及其中之或为是对把";
    var scored = pool.map(function (row, order) {
      var name = matchText(row.name);
      var score = 0;
      if (name && name.length >= 2 && haystack.indexOf(name) >= 0) score += 100;
      function unique(matches) {
        var seen = Object.create(null);
        var count = 0;
        matches.forEach(function (gram) {
          if (!gram || seen[gram]) return;
          seen[gram] = true;
          if (haystack.indexOf(gram) >= 0) count += 1;
        });
        return count;
      }
      score += 4 * unique(grams(row.name, 3));
      score += unique(grams(row.name, 2));
      var seenChars = Object.create(null);
      for (var pos = 0; pos < name.length; pos += 1) {
        var ch = name[pos];
        if (seenChars[ch] || !isCJK(ch) || stop.indexOf(ch) >= 0) continue;
        seenChars[ch] = true;
        if (haystack.indexOf(ch) >= 0) score += 1;
      }
      return { row: row, score: score, order: order };
    });
    scored.sort(function (left, right) {
      if (right.score !== left.score) return right.score - left.score;
      return left.order - right.order;
    });
    return scored.slice(0, limit || KNOWLEDGE_SEND_LIMIT).map(function (item) {
      return item.row;
    });
  }

  /** 发给模型的候选只留必要字段，避免 module_codes 等本地信息白占 token。 */
  function modelCandidates(modules, knowledgePoints) {
    var out = [];
    normalizeModules(modules).forEach(function (row) {
      if (row.name) out.push(row.code + " " + row.name);
      else out.push(row.code);
    });
    return {
      modules: normalizeModules(modules).map(function (row) {
        return row.name ? { code: row.code, name: row.name } : { code: row.code };
      }),
      knowledge_points: normalizeKnowledge(knowledgePoints).map(function (row) {
        return { id: row.id, code: row.code, name: row.name };
      })
    };
  }

  /**
   * 当前题 → 识别上下文：旧题干/选项/题型/答案照旧保留，追加难度与候选字典。
   * context 是后端字段归一的唯一候选来源，模型拿不到候选外值。
   */
  function buildContext(base, item, modules, knowledgePoints) {
    var context = Object.assign({}, base || {});
    var meta = typeof arguments[4] === "function" ? arguments[4](item) : {};
    var difficulty = trim(meta && meta.difficulty, 8).toUpperCase();
    if (DIFFICULTIES.indexOf(difficulty) >= 0) context.difficulty = difficulty;
    var candidates = modelCandidates(modules, knowledgePoints);
    if (candidates.modules.length) context.modules = candidates.modules;
    if (candidates.knowledge_points.length) {
      context.knowledge_points = candidates.knowledge_points;
    }
    return context;
  }

  function knowledgePatch(question, pointLimit) {
    var rawIds = question && Array.isArray(question.knowledge_point_ids)
      ? question.knowledge_point_ids : [];
    var names = question && question.knowledge_names && typeof question.knowledge_names === "object"
      ? question.knowledge_names : {};
    var ids = [];
    rawIds.forEach(function (value) {
      var id = trim(value, 64);
      if (id && ids.indexOf(id) < 0 && ids.length < (pointLimit || 4)) ids.push(id);
    });
    if (!ids.length) return null;
    var kept = {};
    ids.forEach(function (id) {
      kept[id] = trim(names[id] || id, 120);
    });
    return { knowledge_point_ids: ids, knowledge_names: kept };
  }

  /** 模型回传字段 → 元数据补丁；只有合法非空值才覆盖，模型没给就不动旧值。 */
  function patchFromQuestion(question, pointLimit) {
    var patch = {};
    if (!question || typeof question !== "object") return patch;
    if (TYPE_VALUES.indexOf(question.type) >= 0) patch.type = question.type;
    var difficulty = trim(question.difficulty, 8).toUpperCase();
    if (DIFFICULTIES.indexOf(difficulty) >= 0) patch.difficulty = difficulty;
    var moduleCode = trim(question.module_code, 64);
    if (moduleCode) {
      patch.module_code = moduleCode;
      patch.module_source = "ai";
    }
    var points = knowledgePatch(question, pointLimit);
    if (points) {
      patch.knowledge_point_ids = points.knowledge_point_ids;
      patch.knowledge_names = points.knowledge_names;
    }
    return patch;
  }

  /** 同步写到 item.question 上，供保存与刷新前兜底读取。 */
  function applyToItemQuestion(item, patch) {
    if (!item || !patch || !Object.keys(patch).length) return;
    var current = item.question && typeof item.question === "object" ? item.question : {};
    var next = Object.assign({}, current);
    if (patch.type) next.type = patch.type;
    if (patch.difficulty) next.difficulty = patch.difficulty;
    // 模块住在 extensions.org.jiuzhang.editor：3.1 契约根上没有 module_code，
    // 写到根上会被后端 Schema 以「不允许的字段」整单拒收（422）。
    if (patch.module_code) {
      var extensions = current.extensions && typeof current.extensions === "object"
        ? Object.assign({}, current.extensions) : {};
      var editor = extensions[EDITOR_NS] && typeof extensions[EDITOR_NS] === "object"
        ? Object.assign({}, extensions[EDITOR_NS]) : {};
      editor.module_code = patch.module_code;
      if (patch.module_source) editor.module_source = patch.module_source;
      extensions[EDITOR_NS] = editor;
      next.extensions = extensions;
    }
    if (Object.prototype.hasOwnProperty.call(next, "module_code")) delete next.module_code;
    if (Array.isArray(patch.knowledge_point_ids)) {
      var taxonomy = next.taxonomy && typeof next.taxonomy === "object"
        ? Object.assign({}, next.taxonomy) : {};
      taxonomy.knowledge_point_ids = patch.knowledge_point_ids.slice();
      taxonomy.knowledge_names = Object.assign({}, patch.knowledge_names || {});
      next.taxonomy = taxonomy;
    }
    // 契约 3.1 根上只收白名单字段：旧 AI 形状留在根上的题号 / 知识点字段一律摘掉，
    // 否则 pending.save_draft 整单 422。题号若 source 里还没有，先搬回 source.question_no。
    if (Object.prototype.hasOwnProperty.call(next, "question_no")) {
      var legacyNo = trim(next.question_no, 20);
      delete next.question_no;
      if (legacyNo) {
        var source = next.source && typeof next.source === "object" && !Array.isArray(next.source)
          ? Object.assign({}, next.source) : {};
        if (!source.question_no) source.question_no = legacyNo;
        next.source = source;
      }
    }
    if (Object.prototype.hasOwnProperty.call(next, "knowledge_point_ids")) {
      delete next.knowledge_point_ids;
    }
    if (Object.prototype.hasOwnProperty.call(next, "knowledge_names")) {
      delete next.knowledge_names;
    }
    item.question = next;
  }

  /**
   * 把 AI 字段写回草稿元数据；没有 writeMeta 的旧接线直接跳过，不额外发 hostCall。
   * 返回 Promise，stashQuietly 会等它完成后再组装保存文档。
   */
  function writeBack(item, question, deps, pointLimit, index) {
    var patch = patchFromQuestion(question, pointLimit);
    if (!Object.keys(patch).length) return Promise.resolve(null);
    applyToItemQuestion(item, patch);
    if (!deps || typeof deps.writeMeta !== "function") return Promise.resolve(patch);
    var pending;
    try {
      pending = deps.writeMeta(item, patch);
    } catch (error) {
      return Promise.resolve(patch);
    }
    return Promise.resolve(pending).then(function (merged) {
      if (typeof deps.refreshQMeta === "function") {
        try {
          var meta = typeof deps.metaFor === "function" ? deps.metaFor(item, {}) : merged;
          deps.refreshQMeta(index, meta);
        } catch (error) { /* 画布还没挂出这一题时忽略 */ }
      }
      return patch;
    }, function () {
      return patch;
    });
  }

  /** 待人工复核的失败码 → 老师能看懂的两句提示。 */
  function reviewCopy(index, verb, error) {
    var code = String((error && error.code) || "");
    var number = index + 1;
    if (code === "ANSWER_NEEDS_REVIEW") {
      return {
        toast: "第 " + number + " 题答案待人工复核，已保留在待审",
        dock: "第 " + number + " 题 AI " + verb + "未写库：答案与逐项复核不一致，"
          + "请在待审里逐项核对后再存。"
      };
    }
    if (code === "TYPE_NEEDS_REVIEW") {
      return {
        toast: "第 " + number + " 题题型待人工确认，已保留在待审",
        dock: "第 " + number + " 题 AI " + verb + "未写库：题型无法确认，"
          + "请在待审里手动选择题型后再存。"
      };
    }
    return {
      toast: "第 " + number + " 题待人工复核，已保留在待审",
      dock: "第 " + number + " 题 AI " + verb + "未写库：结果未通过复核，"
        + "请在待审里人工确认后再存。"
    };
  }

  global.JzoEditorAiMeta = {
    DIFFICULTIES: DIFFICULTIES,
    TYPE_VALUES: TYPE_VALUES,
    buildContext: buildContext,
    modelCandidates: modelCandidates,
    normalizeKnowledge: normalizeKnowledge,
    normalizeModules: normalizeModules,
    patchFromQuestion: patchFromQuestion,
    reviewCopy: reviewCopy,
    selectKnowledge: selectKnowledge,
    writeBack: writeBack
  };
})(window);
