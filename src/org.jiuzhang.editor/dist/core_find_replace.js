/**
 * core_find_replace.js —— 源码栏「查找和替换」的纯文本内核（无 DOM、无状态）。
 *
 * 全部按字面纯文本匹配：不做正则解释、不做 `$1` 反代换，`\left` / `$` / `$1`
 * 都只是普通字符。字段口径与 ui_src_fields 一致（由调用方传 readBlocks 注入）：
 * 题干 / 每个选项 / 答案 / 解析（多解法时含每条解析的标题与正文）。
 */
(function (global) {
  "use strict";

  /** 字面查找：返回 [{start,end}]；空查找串不命中。 */
  function findMatches(text, query, caseSensitive) {
    var source = String(text == null ? "" : text);
    var needle = String(query == null ? "" : query);
    if (!needle) return [];
    var hay = caseSensitive ? source : source.toLowerCase();
    var want = caseSensitive ? needle : needle.toLowerCase();
    var out = [];
    var from = 0;
    while (from <= hay.length - want.length) {
      var at = hay.indexOf(want, from);
      if (at < 0) break;
      out.push({ start: at, end: at + want.length });
      from = at + want.length;
    }
    return out;
  }

  /** 字面全部替换：替换串原样拼接，`$1` / `\` 都只是普通字符。 */
  function replaceLiteral(text, query, replacement, caseSensitive) {
    var source = String(text == null ? "" : text);
    var matches = findMatches(source, query, caseSensitive);
    if (!matches.length) return { text: source, count: 0 };
    var rep = String(replacement == null ? "" : replacement);
    var pieces = [];
    var last = 0;
    for (var index = 0; index < matches.length; index += 1) {
      pieces.push(source.slice(last, matches[index].start), rep);
      last = matches[index].end;
    }
    pieces.push(source.slice(last));
    return { text: pieces.join(""), count: matches.length };
  }

  /** 从 readBlocks 的结果里取某个字段的文本（与源码栏编辑框同口径）。 */
  function fieldValueFromBlocks(blocks, field, pos) {
    if (!blocks) return null;
    var at = Number(pos) || 0;
    if (field === "stem") return String(blocks.stem == null ? "" : blocks.stem);
    if (field === "choice") {
      var choices = Array.isArray(blocks.choices) ? blocks.choices : [];
      if (at < 0 || at >= choices.length) return "";
      return String(choices[at] == null ? "" : choices[at]);
    }
    if (field === "answer") return String(blocks.answer == null ? "" : blocks.answer);
    if (field === "analysis") {
      if (at > 0) {
        var solutions = Array.isArray(blocks.solutions) ? blocks.solutions : [];
        if (!solutions[at]) return null;
        return String(solutions[at].content == null ? "" : solutions[at].content);
      }
      return String(blocks.analysis == null ? "" : blocks.analysis);
    }
    if (field === "solution_title") {
      if (at > 0) {
        var entries = Array.isArray(blocks.solutions) ? blocks.solutions : [];
        if (!entries[at]) return null;
        return String(entries[at].title == null ? "" : entries[at].title);
      }
      return String(blocks.analysisTitle == null ? "" : blocks.analysisTitle);
    }
    return null;
  }

  /** 拆出某一题可查找的字段（按源码栏展示顺序；无 readBlocks 时退回整段 source）。 */
  function fieldsOf(item, readBlocks) {
    if (!item) return [];
    var source = String(item.source == null ? "" : item.source);
    if (typeof readBlocks !== "function") {
      return [{ field: "source", pos: null, value: source }];
    }
    var blocks = readBlocks(source);
    var out = [];
    function push(field, pos, value) {
      out.push({ field: field, pos: pos, value: String(value == null ? "" : value) });
    }
    push("stem", null, blocks.stem || "");
    var choices = Array.isArray(blocks.choices) ? blocks.choices : [];
    if (blocks.hasChoices) {
      for (var c = 0; c < choices.length; c += 1) push("choice", c, choices[c]);
    }
    push("answer", null, blocks.answer || "");
    var solutions = Array.isArray(blocks.solutions) ? blocks.solutions : [];
    if (solutions.length > 1) {
      for (var s = 0; s < solutions.length; s += 1) {
        var entry = solutions[s] || {};
        push("solution_title", s, entry.title || "");
        push("analysis", s, entry.content || "");
      }
    } else {
      var title = blocks.analysisTitle != null ? blocks.analysisTitle : (solutions[0] ? solutions[0].title : "");
      if (title) push("solution_title", 0, title);
      var content = blocks.analysis != null ? blocks.analysis : (solutions[0] ? solutions[0].content : "");
      push("analysis", 0, content);
    }
    return out;
  }

  /** 光标之后（按 题序 → 字段序 → 字段内偏移）的第一处匹配；找不到回绕到第一处。 */
  function nextMatch(list, mark) {
    if (!list || !list.length) return null;
    if (mark) {
      for (var index = 0; index < list.length; index += 1) {
        var match = list[index];
        if (match.itemIndex !== mark.itemIndex) {
          if (match.itemIndex > mark.itemIndex) return match;
          continue;
        }
        if (match.seq !== mark.seq) {
          if (match.seq > mark.seq) return match;
          continue;
        }
        if (match.start >= mark.offset) return match;
      }
    }
    return list[0];
  }

  /** 扫描整批题目，按序返回全部命中（itemIndex / seq / field / pos / start / end）。 */
  function collectMatches(items, query, caseSensitive, readBlocks) {
    var out = [];
    var rows = Array.isArray(items) ? items : [];
    for (var index = 0; index < rows.length; index += 1) {
      var fields = fieldsOf(rows[index], readBlocks);
      for (var seq = 0; seq < fields.length; seq += 1) {
        var rec = fields[seq];
        var found = findMatches(rec.value, query, caseSensitive);
        for (var m = 0; m < found.length; m += 1) {
          out.push({
            itemIndex: index,
            seq: seq,
            field: rec.field,
            pos: rec.pos,
            start: found[m].start,
            end: found[m].end,
          });
        }
      }
    }
    return out;
  }

  global.JzoFindReplaceCore = {
    collectMatches: collectMatches,
    fieldValueFromBlocks: fieldValueFromBlocks,
    fieldsOf: fieldsOf,
    findMatches: findMatches,
    nextMatch: nextMatch,
    replaceLiteral: replaceLiteral,
  };
})(window);
