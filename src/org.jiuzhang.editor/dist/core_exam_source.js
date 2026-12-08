/**
 * core_exam_source.js —— plugin.js 的「exam-zh 源码」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
  // ---------- exam-zh 源码：解析（渲染与卡片共用）+ 重组（阶段 2 直接复用这一份） ----------
  function matchEnv(text, name) {
    var begin = "\\begin{" + name + "}";
    var end = "\\end{" + name + "}";
    var start = text.indexOf(begin);
    if (start < 0) return null;
    var bodyAt = start + begin.length;
    var stop = text.indexOf(end, bodyAt);
    if (stop < 0) return null;
    return { start: start, end: stop + end.length, body: text.slice(bodyAt, stop) };
  }

  function splitChoices(body) {
    var found = matchEnv(body, "choices");
    if (!found) return { rest: body, items: [], found: false };
    var parts = found.body.split(/\\item\b/);
    var lead = parts.shift() || "";
    var items = [];
    if (lead.trim()) items.push(lead.trim());
    parts.forEach(function (part) { items.push(part.trim()); });
    return {
      rest: body.slice(0, found.start) + body.slice(found.end),
      items: items,
      found: true
    };
  }

  // 题型双重判定（与底座 type_guard 同口径）：
  // 判据一——题干标题/正文里明写「多选」，命中就不再降级；
  // 判据二——标题缺失时看解析出的答案字母数，2 个及以上按多选。
  var MULTI_TITLE_RE = /多项选择|多选题|多项符合题目要求|有多项符合|（多选）|\(多选\)/;
  var CHOICE_LETTER_RE = /[A-H]/g;

  function stemSaysMulti(text) {
    return MULTI_TITLE_RE.test(String(text == null ? "" : text));
  }

  function answerLetterCount(answer) {
    var letters = String(answer == null ? "" : answer).toUpperCase().match(CHOICE_LETTER_RE) || [];
    var unique = [];
    letters.forEach(function (letter) {
      if (unique.indexOf(letter) < 0) unique.push(letter);
    });
    return unique.length;
  }

  function detectType(parsed) {
    if (parsed.hasChoices) return parsed.multi ? "multiple_choice" : "single_choice";
    if (parsed.hasFillin) return "fill_blank";
    return "solution";
  }

  /** 一整段 exam-zh 源码 → 结构化（题干/选项/答案/解析）；认不出的逐项进 errors，绝不静默。 */
  function parseExamSource(text) {
    var src = String(text == null ? "" : text).replace(/\r\n/g, "\n");
    var result = {
      env: "", stem: "", choices: [], answer: "", analysis: "", stray: "",
      hasChoices: false, hasFillin: false, hasSolution: false, multi: false, type: "", errors: []
    };
    var question = matchEnv(src, "question");
    var problem = matchEnv(src, "problem");
    var solution = matchEnv(src, "solution");
    if (question && problem) result.errors.push("question 与 problem 环境只能二选一");
    result.env = question ? "question" : (problem ? "problem" : "");
    var stemHost = question || problem;
    if (!stemHost) result.errors.push("缺少 \\begin{question} 或 \\begin{problem}");

    var rest = stemHost ? stemHost.body : "";
    var innerSolution = matchEnv(rest, "solution");
    if (innerSolution) {
      // 有人把 solution 套进了题干环境里：环境不套环境，剥出来照常解析并留话。
      result.errors.push("solution 不应嵌在题干环境内");
      solution = innerSolution;
      rest = rest.slice(0, innerSolution.start) + rest.slice(innerSolution.end);
    }
    var choices = splitChoices(rest);
    result.hasChoices = choices.found;
    result.choices = choices.items;
    result.stem = (choices.rest || "").trim();
    result.hasFillin = /\\fillin\b/.test(result.stem);
    if (!result.stem) result.errors.push("题干为空");
    if (choices.found && choices.items.length < 2) result.errors.push("选项不足两项");
    result.multi = stemSaysMulti(result.stem);

    result.stray = src.replace(/\\begin\{(question|problem|solution)\}[\s\S]*?\\end\{\1\}/g, "").trim();

    result.hasSolution = Boolean(solution);
    if (solution) {
      var body = String(solution.body || "").trim();
      // 「答案：」只吃同一行里的空格：后面直接换行就是空答案，不许把解析首行吞成答案。
      var answerMatch = /^答案[ \t]*[:：][ \t]*([^\n]*)([\s\S]*)$/.exec(body);
      if (answerMatch) {
        result.answer = (answerMatch[1] || "").trim();
        result.analysis = (answerMatch[2] || "").trim();
      } else if (body) {
        result.analysis = body;
        result.errors.push("solution 开头缺「答案：」");
      }
      if (/\\fillin\s*\[[^\]]*\]/.test(result.stem)) {
        result.errors.push("填空的 \\fillin 方括号内容按提示处理，答案仍取 solution");
      }
    } else {
      result.errors.push("缺少 \\begin{solution}");
    }

    // 判据二（标题缺失时）：答案里有 2 个以上选项字母 → 多选。标题命中就不降级。
    if (result.hasChoices && !result.multi && answerLetterCount(result.answer) >= 2) {
      result.multi = true;
    }

    result.type = stemHost ? detectType(result) : "";
    return result;
  }

  // 作答位单源口径（同底座 blank_slots / question_text.clean_answer_slot）：
  // ① 真正空的括号（( )、\left(\right)）删净，末尾落一个 \paren；
  // ② 手绘空括号（(\quad)、(\qquad)、\hspace{2em} …）本身就是作答位：末尾已经
  //    有它就不再补 \paren。旧口径只认「空括号」，于是 (\quad) 后面又被追了
  //    一个 \paren，渲染成「( ) ( )」（2026-12-08 回归）；
  // ③ 已有 \paren 只留一个；手绘空括号与紧挨着它的 \paren 是同一个作答位，留手绘那个。
  var EMPTY_BRACKET = /[（(][ \t\u3000]*[）)]/g;
  var PAREN_TOKEN = /\\paren\*?(?:\[[^\]]*\])?/g;
  // 末尾手绘空括号：括号里只有空白（与 blank_slots._BLANK_UNIT 同一份口径），
  // 允许 \left / \right，允许后面跟句读与公式定界符。
  var TAIL_HAND_SLOT = /(?:\\left[ \t]*\(|[（(])(?:[ \t\u3000]+|~|\\[,;:! ]|\\q?quad(?![A-Za-z])|\\hspace\*?[ \t\u3000]*\{[^{}]*\}|\\phantom[ \t\u3000]*\{[^{}]*\}|\\text[ \t\u3000]*\{[ \t\u3000~]*\})*(?:\\right[ \t]*\)|[）)])[$ \t\u3000\u00a0。．.；;：:！!？?…，,、]*$/;
  // 紧挨着手绘空括号的那个 \paren（(\quad)\paren 里的后者）。
  var TAIL_PAREN_TOKEN = /\\paren\*?(?:\[[^\]]*\])?[$ \t\u3000。．.；;：:！!？?…，,、]*$/;

  function ensureChoiceBracket(stem, multi) {
    var text = String(stem == null ? "" : stem).replace(/\s+$/, "").replace(EMPTY_BRACKET, "");
    var kept = false;
    text = text.replace(PAREN_TOKEN, function (token) {
      if (kept) return "";
      kept = true;
      return token;
    });
    // 手绘空括号与 \paren 是同一个作答位的两种写法：末尾已经有手绘空括号时，
    // 把紧挨着它的 \paren 砍掉并视作已占位，绝不再补一个。
    var withoutToken = text.replace(TAIL_PAREN_TOKEN, "");
    if (withoutToken !== text && TAIL_HAND_SLOT.test(withoutToken)) {
      text = withoutToken;
      kept = true;
    }
    var hand = TAIL_HAND_SLOT.test(text);
    if (multi && text.indexOf("（多选）") < 0) text += "（多选）";
    if (!kept && !hand) text += "\\paren";
    return text;
  }

  function answerLetters(question) {
    var answer = (question && question.answer) || {};
    if (Array.isArray(answer.choice_keys) && answer.choice_keys.length) return answer.choice_keys.join("");
    if (typeof answer.final === "string" && answer.final) return answer.final;
    if (typeof answer.content === "string") return answer.content;
    return "";
  }

  function solutionBlock(question) {
    var head = "答案：" + answerLetters(question);
    var body = String((question && question.solution) == null ? "" : question.solution).trim();
    return body ? head + "\n" + body : head;
  }

  /** 结构化题目 → 源码（军令 #23 的格式宪法；阶段 2 的自动重组复用这一个函数）。 */
  function buildExamSource(question) {
    var item = question || {};
    var type = String(item.type || "solution");
    var stem = String(item.stem == null ? "" : item.stem).trim();
    var out = "";
    if (type === "single_choice" || type === "multiple_choice") {
      var lines = (item.options || []).map(function (option) {
        return "  \\item " + String(option.content == null ? "" : option.content).trim();
      });
      out += "\\begin{question}\n" + ensureChoiceBracket(stem, type === "multiple_choice") + "\n"
        + "\\begin{choices}\n" + lines.join("\n") + "\n\\end{choices}\n\\end{question}\n\n";
    } else if (type === "fill_blank") {
      out += "\\begin{question}\n" + stem + "\n\\end{question}\n\n";
    } else {
      out += "\\begin{problem}\n" + stem + "\n\\end{problem}\n\n";
    }
    return out + "\\begin{solution}\n" + solutionBlock(item) + "\n\\end{solution}\n";
  }

  /**
   * 源码 → 回写池内的补丁：只交出题面四件（题型/题干/选项/答案/解析）。
   * 认不全就 ``ok=false``，由调用方决定「先别存」——绝不拿半截解析结果覆盖旧文档。
   * ``base.type`` 用于保留源码看不出来的证明题形态（problem 环境本身不分证明/解答）。
   */
  function sourceToPatch(text, base) {
    var parsed = parseExamSource(text);
    var blockers = (parsed.errors || []).filter(function (line) {
      return line.indexOf("\\fillin 方括号内容按提示处理") < 0;
    });
    if (blockers.length) return { ok: false, errors: blockers, patch: null };
    var type = parsed.type || String((base && base.type) || "solution");
    if (type === "solution" && base && base.type === "proof") type = "proof";
    var patch = { type: type, stem: parsed.stem, solution: parsed.analysis || "" };
    if (type === "single_choice" || type === "multiple_choice") {
      patch.options = parsed.choices.map(function (content, position) {
        return { key: "ABCDEFGH".charAt(position), content: String(content == null ? "" : content) };
      });
      var letters = String(parsed.answer || "").toUpperCase().replace(/[^A-H]/g, "").split("");
      var unique = [];
      letters.forEach(function (letter) {
        if (unique.indexOf(letter) < 0) unique.push(letter);
      });
      if (!unique.length) {
        return { ok: false, errors: ["答案没写选项字母"], patch: null };
      }
      if (type === "single_choice" && unique.length > 1) {
        return { ok: false, errors: ["单选只能有一个答案字母"], patch: null };
      }
      patch.answer = { kind: "choice", choice_keys: unique, final: unique.join("") };
    } else {
      patch.options = [];
      var value = String(parsed.answer == null ? "" : parsed.answer);
      patch.answer = {
        kind: type === "fill_blank" ? "expression" : "text",
        content: value,
        final: value
      };
    }
    return { ok: true, errors: [], patch: patch };
  }

  /**
   * 这里曾经有一份本地清洗规则（定界符归一 + CRLF），判据 1.6 把它收走了：
   * 规则表只准有一处，就是底座的 app/core/latex_style_dict.py。
   * 要洗源码一律发 hostCall("text.clean_latex", {mode: "exam_source"})：
   * 辅助栏单题清洗按钮已随「AI 帮改」整块下架（2026-12-04 用户拍板），
   * 现在只剩 core_commands.js 的整批内部命令这一条入口。
   */

    return {
      answerLetters: answerLetters,
      buildExamSource: buildExamSource,
      detectType: detectType,
      ensureChoiceBracket: ensureChoiceBracket,
      matchEnv: matchEnv,
      parseExamSource: parseExamSource,
      solutionBlock: solutionBlock,
      sourceToPatch: sourceToPatch,
      splitChoices: splitChoices,
      stemSaysMulti: stemSaysMulti,
    };
  }

  global.JzoEditorExamSource = { create: create };
})(window);
