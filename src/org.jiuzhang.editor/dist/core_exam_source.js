/**
 * core_exam_source.js —— plugin.js 的「exam-zh 源码」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
  // ---------- exam-zh 源码：解析（渲染与回填共用）+ 重组（阶段 2 直接复用这一份） ----------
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

  // ---------- 一题多解：源码里多条 \begin{analysis} + 可选标题注释 ----------
  // 标题用 TeX 注释行 `% jzo-solution-title: 解法一` 存在 analysis 正文首行，
  // 不进排版、不污染正文；没有标题时与旧单解源码逐字一致。
  var SOLUTION_TITLE_RE = /^[ \t]*(?:\r?\n)?[ \t]*%[ \t]*jzo-solution-title[ \t]*:[ \t]*([^\r\n]*)(?:\r?\n)?/;
  var SOLUTION_TITLE_PREFIX = "% jzo-solution-title: ";

  function analysisSpans(text) {
    var src = String(text == null ? "" : text).replace(/\r\n/g, "\n");
    var out = [];
    var from = 0;
    var beginTag = "\\begin{analysis}";
    var endTag = "\\end{analysis}";
    while (from < src.length) {
      var start = src.indexOf(beginTag, from);
      if (start < 0) break;
      var bodyStart = start + beginTag.length;
      var stop = src.indexOf(endTag, bodyStart);
      if (stop < 0) break;
      var end = stop + endTag.length;
      var body = src.slice(bodyStart, stop);
      var title = "";
      var contentStart = bodyStart;
      var head = SOLUTION_TITLE_RE.exec(body);
      if (head) {
        title = String(head[1] || "").trim();
        contentStart = bodyStart + head[0].length;
      }
      var content = src.slice(contentStart, stop)
        .replace(/^\r?\n/, "").replace(/\r?\n[ \t]*$/, "").trim();
      out.push({
        start: start, end: end, bodyStart: bodyStart, bodyEnd: stop,
        contentStart: contentStart, title: title, content: content
      });
      from = end;
    }
    return out;
  }

  function buildAnalysisBlock(title, content) {
    var cleanTitle = String(title == null ? "" : title).replace(/[\r\n]+/g, " ").trim();
    var cleanContent = String(content == null ? "" : content).trim();
    return "\\begin{analysis}\n"
      + (cleanTitle ? SOLUTION_TITLE_PREFIX + cleanTitle + "\n" : "")
      + cleanContent + "\n\\end{analysis}";
  }

  function legacyAnswerFor(parsed) {
    return String((parsed && parsed.answer) || "").trim();
  }

  function replaceSpanText(text, spans, index, replacement) {
    if (!spans.length || index < 0 || index >= spans.length) return text;
    var span = spans[index];
    return text.slice(0, span.start) + replacement + text.slice(span.end);
  }

  function replaceAnalysisContent(text, index, value) {
    var spans = analysisSpans(text);
    if (!spans.length || index < 0 || index >= spans.length) return text;
    var span = spans[index];
    return replaceSpanText(text, spans, index,
      buildAnalysisBlock(span.title, value));
  }

  function replaceSolutionTitle(text, index, title) {
    var spans = analysisSpans(text);
    if (!spans.length || index < 0 || index >= spans.length) return text;
    var span = spans[index];
    return replaceSpanText(text, spans, index,
      buildAnalysisBlock(title, span.content));
  }

  function rewriteBlocks(text, spans, blocks) {
    if (!spans.length) return text;
    var start = spans[0].start;
    var end = spans[spans.length - 1].end;
    return normalizeEnvSpacing(text.slice(0, start) + blocks.join("\n") + text.slice(end));
  }

  function solutionBlocksOf(text) {
    return analysisSpans(text).map(function (span) {
      return text.slice(span.start, span.end);
    });
  }

  function convertLegacySolutionForAdd(text) {
    var legacy = matchEnv(text, "solution");
    if (!legacy) return text;
    var parsed = parseExamSource(text);
    var answerEnv = "\\begin{answer}\n" + legacyAnswerFor(parsed) + "\n\\end{answer}";
    var primary = buildAnalysisBlock("", parsed.analysis || "");
    return normalizeEnvSpacing(
      text.slice(0, legacy.start) + answerEnv + "\n" + primary
      + text.slice(legacy.end));
  }

  function addSolutionAtEnd(text) {
    var spans = analysisSpans(text);
    if (!spans.length) {
      if (matchEnv(text, "solution")) return addSolutionAtEnd(convertLegacySolutionForAdd(text));
      var answerEnv = matchEnv(text, "answer")
        ? "" : "\\begin{answer}\n\n\\end{answer}\n";
      var tail = answerEnv + buildAnalysisBlock("", "") + "\n" + buildAnalysisBlock("", "");
      return normalizeEnvSpacing(text.trim()
        ? text.replace(/\s+$/, "") + "\n\n" + tail + "\n"
        : tail + "\n");
    }
    var last = spans[spans.length - 1];
    var before = text.slice(0, last.end).replace(/[ \t\r\n]+$/, "");
    var after = text.slice(last.end).replace(/^[ \t\r\n]+/, "");
    return normalizeEnvSpacing(
      before + "\n" + buildAnalysisBlock("", "") + (after ? "\n" + after : "\n"));
  }

  function removeSolutionAt(text, index) {
    var spans = analysisSpans(text);
    if (spans.length <= 1 || index < 0 || index >= spans.length) return text;
    var span = spans[index];
    var start = span.start;
    var end = span.end;
    if (start > 0 && text.charAt(start - 1) === "\n") start -= 1;
    else if (end < text.length && text.charAt(end) === "\n") end += 1;
    return normalizeEnvSpacing(text.slice(0, start) + text.slice(end));
  }

  function moveSolutionAt(text, index, delta) {
    var spans = analysisSpans(text);
    var target = index + delta;
    if (spans.length < 2 || index < 0 || index >= spans.length
        || target < 0 || target >= spans.length) return text;
    var blocks = solutionBlocksOf(text);
    var moved = blocks.splice(index, 1)[0];
    blocks.splice(target, 0, moved);
    return rewriteBlocks(text, spans, blocks);
  }

  function promoteSolutionAt(text, index) {
    var spans = analysisSpans(text);
    if (spans.length < 2 || index <= 0 || index >= spans.length) return text;
    var blocks = solutionBlocksOf(text);
    var moved = blocks.splice(index, 1)[0];
    blocks.unshift(moved);
    return rewriteBlocks(text, spans, blocks);
  }

  function setSolutionEntries(text, entries) {
    var clean = [];
    (Array.isArray(entries) ? entries : []).forEach(function (entry) {
      if (!entry || typeof entry !== "object") return;
      var content = String(entry.content == null ? "" : entry.content).trim();
      if (!content) return;
      clean.push({
        title: String(entry.title == null ? "" : entry.title).trim(),
        content: content,
        is_primary: entry.is_primary === true
      });
    });
    if (!clean.length) return text;
    var primary = 0;
    for (var i = 0; i < clean.length; i += 1) {
      if (clean[i].is_primary) { primary = i; break; }
    }
    if (primary > 0) clean.unshift(clean.splice(primary, 1)[0]);
    var blocks = clean.map(function (entry) {
      return buildAnalysisBlock(entry.title, entry.content);
    });
    var source = String(text == null ? "" : text);
    var spans = analysisSpans(source);
    if (!spans.length && matchEnv(source, "solution")) {
      source = convertLegacySolutionForAdd(source);
      spans = analysisSpans(source);
    }
    if (spans.length) {
      return normalizeEnvSpacing(
        source.slice(0, spans[0].start) + blocks.join("\n")
        + source.slice(spans[spans.length - 1].end));
    }
    return normalizeEnvSpacing(
      source.replace(/\s+$/, "") + (source.trim() ? "\n" : "") + blocks.join("\n") + "\n");
  }

  function solutionEntries(question) {
    var q = question || {};
    var raw = Array.isArray(q.solutions) ? q.solutions : [];
    var entries = [];
    raw.forEach(function (item) {
      if (!item || typeof item !== "object") return;
      var content = String(item.content == null ? "" : item.content).trim();
      if (!content) return;
      entries.push({
        title: String(item.title == null ? "" : item.title).trim(),
        content: content,
        is_primary: item.is_primary === true
      });
    });
    if (!entries.length) {
      var single = String(q.solution == null ? "" : q.solution).trim();
      return [{ title: "", content: single, is_primary: true }];
    }
    var primary = 0;
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i].is_primary) { primary = i; break; }
    }
    if (primary > 0) entries.unshift(entries.splice(primary, 1)[0]);
    entries.forEach(function (entry, pos) { entry.is_primary = pos === 0; });
    return entries;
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
      solution_title: "", solutions: [],
      hasChoices: false, hasFillin: false, hasSolution: false, multi: false, type: "", errors: []
    };
    var question = matchEnv(src, "question");
    var problem = matchEnv(src, "problem");
    var solution = matchEnv(src, "solution");
    var answerEnv = matchEnv(src, "answer");
    var analysisEnv = matchEnv(src, "analysis");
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
    var innerAnswer = matchEnv(rest, "answer");
    if (innerAnswer) {
      answerEnv = innerAnswer;
      rest = rest.slice(0, innerAnswer.start) + rest.slice(innerAnswer.end);
    }
    var innerAnalysis = matchEnv(rest, "analysis");
    if (innerAnalysis) {
      analysisEnv = innerAnalysis;
      rest = rest.slice(0, innerAnalysis.start) + rest.slice(innerAnalysis.end);
    }
    var choices = splitChoices(rest);
    result.hasChoices = choices.found;
    result.choices = choices.items;
    result.stem = (choices.rest || "").trim();
    result.hasFillin = /\\fillin\b/.test(result.stem);
    if (!result.stem) result.errors.push("题干为空");
    if (choices.found && choices.items.length < 2) result.errors.push("选项不足两项");
    result.multi = stemSaysMulti(result.stem);

    result.stray = src.replace(
      /\\begin\{(question|problem|solution|answer|analysis)\}[\s\S]*?\\end\{\1\}/g, "").trim();

    // 新格式：答案与解析各自独立环境 \begin{answer} / \begin{analysis}；
    // 旧格式：\begin{solution}\n答案：…\n解析…\n\end{solution} 继续兼容读入。
    var hasStructured = Boolean(answerEnv || analysisEnv);
    result.hasSolution = Boolean(solution || hasStructured);
    if (hasStructured) {
      var newAnswer = answerEnv
        ? String(answerEnv.body || "").trim().replace(/^答案[ \t]*[:：][ \t]*/, "") : "";
      var newAnalysis = analysisEnv ? String(analysisEnv.body || "").trim() : "";
      if (!analysisEnv && solution) {
        // 兼容 answer 环境 + 旧 solution 环境里只写解析的过渡写法。
        var transitional = String(solution.body || "").trim();
        var transitionalHead = /^答案[ \t]*[:：][ \t]*([^\n]*)([\s\S]*)$/.exec(transitional);
        if (transitionalHead) {
          var headAnswer = (transitionalHead[1] || "").trim();
          if (!newAnswer && headAnswer) newAnswer = headAnswer;
          newAnalysis = (transitionalHead[2] || "").trim();
        } else {
          newAnalysis = transitional;
        }
      }
      result.answer = newAnswer;
      result.analysis = newAnalysis;
      if (/\\fillin\s*\[[^\]]*\]/.test(result.stem)) {
        result.errors.push("填空的 \\fillin 方括号内容按提示处理，答案仍取 solution");
      }
    } else if (solution) {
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
      result.errors.push("缺少 \\begin{solution} 或 \\begin{answer} / \\begin{analysis}");
    }

    var allSpans = analysisSpans(src);
    if (allSpans.length) {
      result.analysis = allSpans[0].content;
      result.solution_title = allSpans[0].title;
      result.solutions = allSpans.map(function (span, position) {
        return { title: span.title, content: span.content, is_primary: position === 0 };
      });
    } else if (result.analysis) {
      result.solutions = [{ title: "", content: result.analysis, is_primary: true }];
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
  // ② 手绘空括号（(\quad)、(\qquad)、\hspace{2em} …）与 \paren 是同一个作答位：
  //    归一化统一落成 \paren，只替换括号本体（保留后面的 $ 与句读），不重复补；
  // ③ 已有 \paren 只留一个；重复写出的手绘空括号 / \paren 收敛成一个。
  var EMPTY_BRACKET = /[（(][ \t\u3000]*[）)]/g;
  var PAREN_SRC = "\\\\paren\\*?(?:\\[[^\\]]*\\])?";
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
  // 末尾一个作答位（手绘空括号或 \paren），后面只允许句读/公式定界符；用于把
  // 手绘空括号统一换成 \paren、并把重复写出的作答位收敛成一个。
  var TAIL_ONE_SLOT = new RegExp("(?:(" + TAIL_HAND_BODY.source + ")|("
    + PAREN_SRC + "))(?=[$ \t\u3000\u00a0。．.；;：:！!？?…，,、]*$)");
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
    // 手绘空括号（(\quad) 一族）与 \paren 是同一个作答位：归一化统一落成
    // \paren，只替换括号本体，保留后面的 $ 与句读；重复写出的只留一个。
    var scan = text;
    var handTail = false;
    while (true) {
      var probe = TAIL_ONE_SLOT.exec(scan);
      if (!probe) break;
      if (probe[1]) { handTail = true; break; }
      scan = scan.slice(0, probe.index) + scan.slice(probe.index + probe[2].length);
    }
    if (handTail) {
      var insertAt = -1;
      while (true) {
        var slot = TAIL_ONE_SLOT.exec(text);
        if (!slot) break;
        var body = slot[1] || slot[2];
        insertAt = slot.index;
        text = text.slice(0, slot.index) + text.slice(slot.index + body.length);
      }
      return text.slice(0, insertAt) + "\\paren" + text.slice(insertAt);
    }
    var kept = false;
    text = text.replace(PAREN_TOKEN, function (token) {
      if (kept) return "";
      kept = true;
      return token;
    });
    if (!kept) text += "\\paren";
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

  function answerBlock(question) {
    var raw = String(answerLetters(question) == null ? "" : answerLetters(question)).trim();
    if (!raw) return "";
    var item = question || {};
    var answer = item.answer || {};
    var choice = item.type === "single_choice" || item.type === "multiple_choice"
      || (answer && answer.kind === "choice")
      || (answer && Array.isArray(answer.choice_keys) && answer.choice_keys.length > 0);
    if (choice) {
      var letters = raw.replace(/\$/g, "").trim().toUpperCase();
      if (/^[A-H]+$/.test(letters)) return "$" + letters + "$";
    }
    return raw;
  }

  function analysisBlock(question) {
    return String((question && question.solution) == null ? "" : question.solution).trim();
  }

  function solutionBlock(question) {
    var head = "答案：" + answerLetters(question);
    var body = String((question && question.solution) == null ? "" : question.solution).trim();
    return body ? head + "\n" + body : head;
  }

  /** 环境之间不留空行；同一环境没有内容时 begin/end 之间留一个空行。 */
  function normalizeEnvSpacing(text) {
    var out = String(text == null ? "" : text);
    out = out.replace(/(\\end\{[A-Za-z]+\})[ \t\r\n]*(?=\\begin\{)/g, "$1\n");
    out = out.replace(/(\\begin\{([A-Za-z]+)\})[ \t\r\n]*(?=\\end\{\2\})/g, "$1\n\n");
    return out;
  }

  /** 结构化题目 → 源码（军令 #23 的格式宪法；阶段 2 的自动重组复用这一个函数）。 */
  function buildExamSource(question) {
    var item = question || {};
    var type = String(item.type || "solution");
    var stem = String(item.stem == null ? "" : item.stem).trim();
    var out = "";
    if (type === "single_choice" || type === "multiple_choice") {
      var images = Array.isArray(item.images) ? item.images : [];
      var imageById = {};
      images.forEach(function (image) {
        if (image && image.id) imageById[String(image.id)] = image;
      });
      var safeOptionUri = function (image) {
        if (!image || typeof image !== "object") return "";
        var candidates = [image.tikz_uri, image.uri, image.path];
        for (var i = 0; i < candidates.length; i++) {
          var uri = String(candidates[i] == null ? "" : candidates[i]).trim();
          if (!uri) continue;
          if (uri.indexOf("/static/uploads/") === 0 || uri.indexOf("/static/pending/") === 0
              || uri.indexOf("/static/pool/") === 0 || uri.indexOf("/static/icons/") === 0
              || uri.indexOf("/static/assets/") === 0
              || (uri.indexOf("asset://") === 0 && uri.length > 8)) return uri;
        }
        return "";
      };
      var lines = (item.options || []).map(function (option) {
        var content = String(option && option.content != null ? option.content : "").trim();
        var ids = option && Array.isArray(option.image_ids) ? option.image_ids : [];
        var existing = [];
        content.replace(/!\[[^\]]*\]\(\s*([^)]*?)\s*\)/g, function (whole, uri) {
          existing.push(uri);
          return whole;
        });
        var refs = [];
        ids.forEach(function (id) {
          var uri = safeOptionUri(imageById[String(id)]);
          if (!uri || existing.indexOf(uri) >= 0) return;
          existing.push(uri);
          refs.push("![](" + uri + ")");
        });
        var text = content;
        if (refs.length) {
          text = text ? text + "\n" + refs.join("\n") : refs.join("\n");
        }
        return "  \\item " + text;
      });
      out += "\\begin{question}\n" + ensureChoiceBracket(stem, type === "multiple_choice") + "\n"
        + "\\begin{choices}\n" + lines.join("\n") + "\n\\end{choices}\n\\end{question}\n";
    } else if (type === "fill_blank") {
      out += "\\begin{question}\n" + stem + "\n\\end{question}\n";
    } else {
      out += "\\begin{problem}\n" + stem + "\n\\end{problem}\n";
    }
    var entries = solutionEntries(item);
    var answerEnv = "\\begin{answer}\n" + answerBlock(item) + "\n\\end{answer}\n";
    if (entries.length === 1 && !entries[0].title) {
      return normalizeEnvSpacing(out + answerEnv
        + "\\begin{analysis}\n" + entries[0].content + "\n\\end{analysis}\n");
    }
    var blocks = entries.map(function (entry) {
      return buildAnalysisBlock(entry.title, entry.content);
    });
    return normalizeEnvSpacing(out + answerEnv + blocks.join("\n") + "\n");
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
    var entries = (parsed.solutions || []).filter(function (entry) {
      return entry && String(entry.content || "").trim();
    });
    if (entries.length > 1 || (entries.length === 1 && entries[0].title)) {
      patch.solutions = entries.map(function (entry, index) {
        var out = { content: entry.content, is_primary: index === 0 };
        if (entry.title) out.title = entry.title;
        return out;
      });
      patch.solution = entries[0].content;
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
      return normalizeEnvSpacing(oldText.slice(0, existing.start) + block + kept + oldText.slice(existing.end));
    }
    return normalizeEnvSpacing(oldText.trim()
      ? block + kept + "\n\n" + oldText.replace(/^\s+/, "")
      : block + kept + "\n");
  }

  /** 答案/解析尾段（新格式 answer+analysis，旧格式 solution）在源码里的覆盖区间。 */
  function solutionTailSpan(text) {
    var spans = [matchEnv(text, "answer"), matchEnv(text, "solution")]
      .concat(analysisSpans(text)).filter(Boolean);
    if (!spans.length) return null;
    var start = spans[0].start;
    var end = spans[0].end;
    spans.forEach(function (span) {
      if (span.start < start) start = span.start;
      if (span.end > end) end = span.end;
    });
    return { start: start, end: end };
  }

  /**
   * 「AI 解析」只换答案与解析：题干 / 选项 / 环境外的内容原样保留。
   * current 本来没有答案/解析环境时才在末尾补一段——补解析正是这个按钮的本职。
   */
  function mergeSolutionSource(current, incoming) {
    var oldText = String(current == null ? "" : current);
    var newText = String(incoming == null ? "" : incoming);
    var coming = solutionTailSpan(newText);
    if (!coming) return "";
    var block = newText.slice(coming.start, coming.end);
    var existing = solutionTailSpan(oldText);
    if (existing) return normalizeEnvSpacing(oldText.slice(0, existing.start) + block + oldText.slice(existing.end));
    return normalizeEnvSpacing(oldText.replace(/\s+$/, "") + (oldText.trim() ? "\n" : "") + block + "\n");
  }

  /**
   * 这里曾经有一份本地清洗规则（定界符归一 + CRLF），判据 1.6 把它收走了：
   * 规则表只准有一处，就是底座的 app/core/latex_style_dict.py。
   * 要洗源码一律发 hostCall("text.clean_latex", {mode: "exam_source"})：
   * 辅助栏单题清洗按钮已随「AI 帮改」整块下架（2026-12-04 用户拍板），
   * 现在只剩 core_commands.js 的整批内部命令这一条入口。
   */

    return {
      addSolution: addSolutionAtEnd,
      analysisBlock: analysisBlock,
      analysisSpans: analysisSpans,
      answerLetters: answerLetters,
      answerBlock: answerBlock,
      buildAnalysisBlock: buildAnalysisBlock,
      buildExamSource: buildExamSource,
      convertLegacySolutionForAdd: convertLegacySolutionForAdd,
      moveSolution: moveSolutionAt,
      promoteSolution: promoteSolutionAt,
      removeSolution: removeSolutionAt,
      replaceAnalysis: replaceAnalysisContent,
      replaceSolutionTitle: replaceSolutionTitle,
      setSolutionEntries: setSolutionEntries,
      solutionEntries: solutionEntries,
      detectType: detectType,
      displayStem: displayStem,
      ensureChoiceBracket: ensureChoiceBracket,
      matchEnv: matchEnv,
      mergeSolutionSource: mergeSolutionSource,
      mergeStemSource: mergeStemSource,
      normalizeEnvSpacing: normalizeEnvSpacing,
      parseExamSource: parseExamSource,
      solutionTailSpan: solutionTailSpan,
      solutionBlock: solutionBlock,
      sourceToPatch: sourceToPatch,
      splitChoices: splitChoices,
      stemEnvSpan: stemEnvSpan,
      stemSaysMulti: stemSaysMulti,
    };
  }

  global.JzoEditorExamSource = { create: create };
})(window);
