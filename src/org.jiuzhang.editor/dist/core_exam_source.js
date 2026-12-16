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

  // 答案多行（2026-12-13）：小问答案之间是空行，最后一个答案行与解析之间只有一个换行。
  // 只认「空行 + 行首小问标记」的续行，且首行本身必须是小问；这样「答案：C」后面
  // 空行开头的解析首行（1）不会被吞进答案，单行答案/无答案也维持原样。
  var ANSWER_SUBITEM_RE = /^[（(]\s*\d{1,2}\s*[）)]/;
  var ANSWER_CONTINUATION_RE = /^\n(?:[ \t]*\n)+([ \t]*[（(]\s*\d{1,2}\s*[）)][^\n]*)/;
  var ANSWER_LINE_END_RE = /[。；;！？!?，,]\s*$/;
  var ANALYSIS_LEAD_RE = /^(?:由|根据|利用|结合|应用|直接|已知|因为|所以|从而|即可|可得|设|令|依题意|由题|赋值|代入|求解)/;

  /**
   * 答案行的可见长度：LaTeX 命令名、反斜杠转义、花括号、$ 与空白不占版面。
   * 旧口径直接数源码字符，B-009 第 17 题答案第 (2) 问只有二十来个可见字，
   * 却因 \complement / \left / \leqslant 等命令把源码撑到 99 字符，被误判进解析。
   */
  function visibleLength(text) {
    return String(text || "")
      .replace(/\\[A-Za-z]+\*?/g, "")
      .replace(/\\(.)/g, "$1")
      .replace(/[{}$\s]+/g, "")
      .length;
  }

  /** 空行后面的小问行是否还属于答案：明显是整句解析/解释口吻的，宁可留给解析。 */
  function looksLikeAnswerLine(line) {
    var text = String(line || "").trim();
    if (!text || !ANSWER_SUBITEM_RE.test(text)) return false;
    if (visibleLength(text) > 80 || ANSWER_LINE_END_RE.test(text)) return false;
    if (/【(?:小问|详解|分析|点评)/.test(text)) return false;
    var tail = text.replace(ANSWER_SUBITEM_RE, "").trim();
    return !ANALYSIS_LEAD_RE.test(tail);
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
        var answerText = answerMatch[1] || "";
        var remainder = answerMatch[2] || "";
        // 首行就是小问答案时，才继续吃「空行 + 小问行」的续行；否则解析首行不动。
        if (ANSWER_SUBITEM_RE.test(answerText.trim())) {
          var consumed = 0;
          var next;
          while ((next = ANSWER_CONTINUATION_RE.exec(remainder.slice(consumed)))) {
            if (!looksLikeAnswerLine(next[1])) break;
            consumed += next[0].length;
          }
          if (consumed > 0) {
            answerText += remainder.slice(0, consumed);
            remainder = remainder.slice(consumed);
          }
        }
        result.answer = answerText.trim();
        result.analysis = remainder.trim();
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
  // 摘末尾手绘空括号时只吃括号本体，后面的公式定界符 $ 留给正文
  // （同底座 blank_slots.strip_trailing_hand_slots：删空位，不删 $）。
  var TAIL_HAND_BODY = /(?:\\left[ \t]*\(|[（(])(?:[ \t\u3000]+|~|\\[,;:! ]|\\q?quad(?![A-Za-z])|\\hspace\*?[ \t\u3000]*\{[^{}]*\}|\\phantom[ \t\u3000]*\{[^{}]*\}|\\text[ \t\u3000]*\{[ \t\u3000~]*\})*(?:\\right[ \t]*\)|[）)])/;
  var TAIL_HAND_SLOT_STRIP = new RegExp(TAIL_HAND_BODY.source
    + "(?=[$ \t\u3000\u00a0。．.；;：:！!？?…，,、]*$)");
  // 旧识别链把图片误包成 `$![](path)$`：公式定界符会抢在 Markdown 图片前匹配，
  // 图片只能按源码原样露出。渲染/存盘前先剥掉这层定界符，源码一字不动。
  var IMAGE_MATH_RE = /\$[ \t]*(!\[[^\]]*\]\([^)]*\))[ \t]*\$/g;
  // 题干末尾的图片块：Markdown 图片 / HTML img / 识别占位。前面至少一个换行，
  // 后面允许紧跟一个 \paren 与句读 —— 它们是「图块」，不是行内文字。
  var TAIL_IMAGE = /(?:[ \t]*\n)*[ \t]*(?:\$[ \t]*(!\[[^\]]*\]\(\s*[^)\s][^)]*\))[ \t]*\$|(!\[[^\]]*\]\(\s*[^)\s][^)]*\)|<img\b[^>]*>|@@JZOIMG\d+@@))[ \t]*(?:\\paren\*?(?:\[[^\]]*\])?)?[$ \t\u3000\u00a0。．.；;：:！!？?…，,、]*$/;

  /** 把末尾图片块从题干正文里切出来：返回 `{ core, images }`，图片保持原顺序。 */
  function splitTailImages(text) {
    var core = String(text == null ? "" : text).replace(/\s+$/, "");
    var images = [];
    var match;
    while ((match = TAIL_IMAGE.exec(core)) !== null) {
      images.unshift(match[1] || match[2]);
      core = core.slice(0, match.index).replace(/\s+$/, "");
    }
    return { core: core, images: images };
  }

  function ensureChoiceBracket(stem, multi) {
    // 题干不再显示「（多选）」：题型标签已写明多选题，存量标记一并删掉。
    var text = String(stem == null ? "" : stem)
      .replace(/[（(]\s*多选\s*[）)]/g, "")
      .replace(/\s+$/, "")
      .replace(IMAGE_MATH_RE, "$1");
    // 末尾带图块：作答位统一收口到图块之前 —— 手绘空括号与多余 \paren 一律让位，
    // 只保留一个 \paren；图片独占一行排在作答位之后（块级，不与文字挤一行）。
    var tail = splitTailImages(text);
    if (tail.images.length) {
      var core = tail.core
        .replace(PAREN_TOKEN, "")
        .replace(EMPTY_BRACKET, "");
      // 末尾可能叠了不止一个手绘空括号（(\quad)(\quad)），逐个摘到摘不动为止。
      var previous;
      do {
        previous = core;
        core = core.replace(TAIL_HAND_SLOT_STRIP, "").replace(/\s+$/, "");
      } while (core !== previous);
      return core + "\\paren" + "\n\n" + tail.images.join("\n\n");
    }
    text = text.replace(EMPTY_BRACKET, "");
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
    if (!kept && !hand) text += "\\paren";
    return text;
  }

  /**
   * 渲染栏专用：只把存量题干显示成「该有的样子」，不回写源码。
   * ``(\quad)$\n\n$![](path)$\paren`` 这种旧拼法，显示时按落库口径收口成
   * ``$\paren\n\n![](path)``；非选择题只保证图块独占一行，不补作答位。
   */
  function displayStem(stem, type) {
    var text = String(stem == null ? "" : stem).replace(IMAGE_MATH_RE, "$1");
    var tail = splitTailImages(text);
    if (!tail.images.length) return text;
    var core = tail.core;
    if (type === "single_choice" || type === "multiple_choice") {
      core = core.replace(PAREN_TOKEN, "").replace(EMPTY_BRACKET, "");
      var previous;
      do {
        previous = core;
        core = core.replace(TAIL_HAND_SLOT_STRIP, "").replace(/\s+$/, "");
      } while (core !== previous);
      core += "\\paren";
    } else {
      core = core.replace(/\s+$/, "");
    }
    return (core ? core + "\n\n" : "") + tail.images.join("\n\n");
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

  /** 题干环境（question / problem 二选一）：取靠前的那个，整段含 choices。 */
  function stemEnvSpan(text) {
    var source = String(text == null ? "" : text);
    var question = matchEnv(source, "question");
    var problem = matchEnv(source, "problem");
    if (!question) return problem;
    if (!problem) return question;
    return question.start <= problem.start ? question : problem;
  }

  /**
   * 「AI 识题」只换题干与选项：把 incoming 的题干环境整段盖到 current 的同位置。
   * solution / 答案行 / 环境外的老师自定义内容一律逐字保留；current 本来没有
   * solution 时也不补空壳。current 没有题干环境时才把新段放最前，旧内容不丢。
   */
  function mergeStemSource(current, incoming) {
    var oldText = String(current == null ? "" : current);
    var newText = String(incoming == null ? "" : incoming);
    var coming = stemEnvSpan(newText);
    if (!coming) return "";
    var block = newText.slice(coming.start, coming.end);
    var existing = stemEnvSpan(oldText);
    // 坏数据里 solution 被套进题干环境：换题干时把这一条照原样接回新段后面。
    var solution = matchEnv(oldText, "solution");
    var nested = existing && solution
      && solution.start >= existing.start && solution.end <= existing.end
      ? oldText.slice(solution.start, solution.end) : "";
    var kept = nested ? "\n\n" + nested : "";
    if (existing) {
      return oldText.slice(0, existing.start) + block + kept + oldText.slice(existing.end);
    }
    return oldText.trim()
      ? block + kept + "\n\n" + oldText.replace(/^\s+/, "")
      : block + kept + "\n";
  }

  /**
   * 「AI 解析」只换答案与解析：题干 / 选项 / 环境外的内容原样保留。
   * current 本来没有 solution 时才在末尾补一段——补解析正是这个按钮的本职。
   */
  function mergeSolutionSource(current, incoming) {
    var oldText = String(current == null ? "" : current);
    var newText = String(incoming == null ? "" : incoming);
    var coming = matchEnv(newText, "solution");
    if (!coming) return "";
    var block = newText.slice(coming.start, coming.end);
    var existing = matchEnv(oldText, "solution");
    if (existing) return oldText.slice(0, existing.start) + block + oldText.slice(existing.end);
    return oldText.replace(/\s+$/, "") + (oldText.trim() ? "\n\n" : "") + block + "\n";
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
      displayStem: displayStem,
      ensureChoiceBracket: ensureChoiceBracket,
      matchEnv: matchEnv,
      mergeSolutionSource: mergeSolutionSource,
      mergeStemSource: mergeStemSource,
      parseExamSource: parseExamSource,
      solutionBlock: solutionBlock,
      sourceToPatch: sourceToPatch,
      splitChoices: splitChoices,
      stemEnvSpan: stemEnvSpan,
      stemSaysMulti: stemSaysMulti,
    };
  }

  global.JzoEditorExamSource = { create: create };
})(window);
