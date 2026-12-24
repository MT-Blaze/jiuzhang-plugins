/**
 * core_rich.js —— plugin.js 的「富文本」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
  // ---------- 富文本（文字 + LaTeX + 底座托管配图） ----------
  var mathCache = new Map();
  var mathCount = 0;
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function clampValue(value, min, max) {
    if (max < min) return min;
    if (value < min) return min;
    if (value > max) return max;
    return value;
  }

  /**
   * 源数据里偶见 AI/PDF 清洗留下的「悬挂 \right」：`\left\{\begin{aligned}…\end{aligned}\right`
   * 后面直接就是闭合 $ 或中文标点，定界符缺失，MathJax 直接报错、整条公式退回原文外露。
   * 这不是环境不支持 aligned/array，而是源码少了定界符 —— 渲染前补一个空定界符
   * （`\right.` 是合法的空右定界符），只影响这一次显示，绝不回写源码。
   *
   * 只认 \right 之后（可隔空白）紧接着：字符串结束、`\\` 换行、`&` 对齐符、
   * 中英文标点。所以 ——
   *   · `\right.` 不二次改（否则会变 `\right..`）；
   *   · `\rightarrow` / `\rightleftarrows` / `\right)` / `\right\}` / `\right|`
   *     都是合法写法，一次都不碰。
   */
  var HANGING_RIGHT_RE = /\\right(?!\.)(?=\s*(?:$|\\\\|&|[。，、；：！？,.;:!?]))/g;
  // \left / \right 指令（排除 \rightarrow / \leftarrow / \rightleftarrows 等命令名）。
  var DELIM_CMD_RE = /\\left(?![A-Za-z])|\\right(?![A-Za-z])/g;

  /** 读 \left / \right 之后的定界符（\{ \} | ( ) . 等），返回归一化记号与尾后位置。 */
  function delimiterAfter(text, start) {
    var cursor = start;
    while (cursor < text.length && /\s/.test(text.charAt(cursor))) cursor += 1;
    if (text.slice(cursor, cursor + 2) === "\\{") return { delim: "{", end: cursor + 2 };
    if (text.slice(cursor, cursor + 2) === "\\}") return { delim: "}", end: cursor + 2 };
    var command = /^\\([A-Za-z]+)/.exec(text.slice(cursor));
    if (command) {
      var name = command[1];
      if (name === "lbrace") return { delim: "{", end: cursor + command[0].length };
      if (name === "rbrace") return { delim: "}", end: cursor + command[0].length };
      if (name === "vert" || name === "lvert" || name === "rvert") {
        return { delim: "|", end: cursor + command[0].length };
      }
      return { delim: command[0], end: cursor + command[0].length };
    }
    var ch = text.charAt(cursor);
    return { delim: ch, end: ch ? cursor + 1 : cursor };
  }

  function delimiterTokens(text) {
    var tokens = [];
    var pattern = new RegExp(DELIM_CMD_RE.source, "g");
    var match;
    while ((match = pattern.exec(text)) !== null) {
      var info = delimiterAfter(text, pattern.lastIndex);
      tokens.push({
        kind: match[0] === "\\left" ? "left" : "right",
        start: match.index,
        end: info.end,
        delim: info.delim,
      });
      if (info.end > pattern.lastIndex) pattern.lastIndex = info.end;
    }
    return tokens;
  }

  function pairDelimiters(tokens) {
    var open = [];
    var pairs = [];
    var orphans = [];
    tokens.forEach(function (token, index) {
      if (token.kind === "left") { open.push(index); return; }
      if (open.length) pairs.push([open.pop(), index]);
      else orphans.push(index);
    });
    return { pairs: pairs, unclosed: open, orphans: orphans };
  }

  /**
   * 成对修复 \left / \right 失配（OCR 残渣）：
   *   · 集合建构式 `\{x|…\}` 被写成 `\left\{x\left|…\right\}` 时，内层 \left|
   *     跟 `\right\}` 配成一对、外层 \left\{ 落单；整体不平衡时把这类 \left|
   *     降回普通 |，让外层 \left 收回自己的 \right；
   *   · 多出来的孤立 \right / \right. 直接摘掉（可见定界符保留字符本体）；
   *   · 仍落单的 \left 在末尾补空右定界符 \right.，至少能渲染而不是外露源码。
   * 全部只作用于送渲染的副本，绝不回写源码。
   */
  function repairBalance(source) {
    var text = source;
    for (var pass = 0; pass < 3; pass += 1) {
      var tokens = delimiterTokens(text);
      var state = pairDelimiters(tokens);
      if (!state.unclosed.length && !state.orphans.length) break;
      var downgrade = state.pairs.filter(function (pair) {
        var left = tokens[pair[0]], right = tokens[pair[1]];
        return left.delim === "|" && right.delim !== "|";
      }).map(function (pair) { return tokens[pair[0]]; });
      if (!downgrade.length) break;
      downgrade.sort(function (a, b) { return b.start - a.start; });
      downgrade.forEach(function (token) {
        text = text.slice(0, token.start) + "|" + text.slice(token.end);
      });
    }
    var finalTokens = delimiterTokens(text);
    var finalState = pairDelimiters(finalTokens);
    finalState.orphans.map(function (index) { return finalTokens[index]; })
      .sort(function (a, b) { return b.start - a.start; })
      .forEach(function (token) {
        var raw = text.slice(token.start, token.end);
        var kept = token.delim === "." ? "" : raw.replace(/^\\right\s*/, "");
        text = text.slice(0, token.start) + kept + text.slice(token.end);
      });
    if (finalState.unclosed.length) {
      for (var count = 0; count < finalState.unclosed.length; count += 1) {
        text += "\\right.";
      }
    }
    return text;
  }

  function repairTex(tex) {
    var source = String(tex == null ? "" : tex);
    if (source.indexOf("\\right") < 0 && source.indexOf("\\left") < 0) return source;
    source = source.replace(HANGING_RIGHT_RE, "\\right.");
    return repairBalance(source);
  }

  function mathNode(tex, display, rawToken) {
    var span = el("span", display ? "ed-math-block" : "ed-math");
    var raw = String(tex == null ? "" : tex);
    // 渲染栏原地编辑按点击的公式定位源码选区：把对应的完整源码记号挂在节点上。
    span.setAttribute("data-ed-raw", rawToken != null ? String(rawToken)
      : ((display ? "$$" : "$") + raw + (display ? "$$" : "$")));
    span.setAttribute("contenteditable", "false");
    // 缓存键与送渲染都用修好的 tex：同一条公式的「有缺陷版」不再污染缓存。
    var fixed = repairTex(raw);
    var key = (display ? "D:" : "I:") + fixed;
    var html = mathCache.get(key);
    if (html === undefined) {
      html = window.JzoMath ? window.JzoMath.render(fixed, display) : "";
      if (html) mathCache.set(key, html);
    }
    if (html) {
      mathCount += 1;
      span.innerHTML = html;
    } else {
      // 修完仍渲染不了：退回原始源码，一眼能看出是数据问题（源码一字不动）。
      span.textContent = (display ? "$$" : "$") + raw + (display ? "$$" : "$");
    }
    return span;
  }

  // 表格：与 paper-gen 的 ui_rich.js 同一口径——裸 tabular 直接画成表格，
  // 单元格里的 $...$ 仍走 appendRich 正常渲染。入库时 HTML 表格已换成 tabular。
  var TABLE_RE = /\\begin\{tabular\}\{[^}]*\}([\s\S]*?)\\end\{tabular\}/g;
  // 单 token 的 tabular：环境名后面还有一段列定义 `{|c|c|}`，必须连它一起剥掉。
  // 只找 `\begin{tabular}` 之后的第一个 `}`（那是列定义的收尾），
  // 绝不拿第一个 `}` 当界——那是环境名自己的闭合括号，会把 `{|c|c|}` 漏进首格。
  var TABLE_TOKEN_RE = /^\\begin\{tabular\}\{[^}]*\}([\s\S]*?)\\end\{tabular\}$/;
  var TABLE_MARK_RE = /\u0000TAB(\d+)\u0000/g;

  var INLINE_RE = /(\\begin\{tabular\}\{[^}]*\}[\s\S]*?\\end\{tabular\}|\\fillin(?:\[[^\]]*\])?|\\paren\*?(?:\[[^\]]*\])?|!\[[^\]]*\]\([^)]*\)|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\$[^$\n]*?\$|\\\([\s\S]*?\\\)|\*\*[^*]+\*\*)/g;

  // 旧识别链把图片误包成 `$![](path)$`：公式定界符会抢在 Markdown 图片前匹配，
  // 图片只能按公式源码原样露出。渲染前先剥掉这层定界符，源码一字不动。
  var IMAGE_MATH_RE = /\$[ \t]*(!\[[^\]]*\]\([^)]*\))[ \t]*\$/g;
  function unwrapImageMath(text) {
    return String(text == null ? "" : text).replace(IMAGE_MATH_RE, "$1");
  }

  // 行内公式与相邻文字/字母/数字之间始终留 0.3em 间距（2026-12-19 口径）：
  // 不管源码里 $ 两侧有没有空格，渲染结果统一都留间距；源码空格只在渲染副本里
  // 吃掉，绝不回写 item.source：
  //   · 相邻字符是汉字/英文字母/数字/希腊字母 —— 挂 .ed-math-gap-l / .ed-math-gap-r；
  //   · 相邻字符是标点（，。、；：！？括号等）或行首行尾 —— 不挂，标点保持紧贴；
  //   · 源码公式两侧的空格/制表符统一去掉，避免「有空格 + 补间距」变成双倍留白。
  // 题干、选项、答案解析、查重对比都走 appendRich，这一处口径全站生效。
  var WORD_GAP_RE = /[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaffA-Za-z0-9\u00c0-\u024f\u0370-\u03ff\uff10-\uff19\uff21-\uff3a\uff41-\uff5a]/;
  function isGapWordChar(char) {
    return Boolean(char) && WORD_GAP_RE.test(char);
  }
  function trimTrailingEdgeSpace(node) {
    if (!node || node.nodeType !== 3) return;
    var value = String(node.nodeValue == null ? "" : node.nodeValue);
    var next = value.replace(/[ \t\u00a0\u3000]+$/, "");
    if (next !== value) node.nodeValue = next;
  }
  function trimLeadingEdgeSpace(node) {
    if (!node || node.nodeType !== 3) return;
    var value = String(node.nodeValue == null ? "" : node.nodeValue);
    var next = value.replace(/^[ \t\u00a0\u3000]+/, "");
    if (next !== value) node.nodeValue = next;
  }
  function markMathGaps(parent) {
    var nodes = Array.prototype.slice.call(parent.childNodes || []);
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      if (!node || node.nodeType !== 1 || !node.classList ||
          !node.classList.contains("ed-math")) continue;
      if (typeof node.classList.remove === "function") {
        node.classList.remove("ed-math-gap-l");
        node.classList.remove("ed-math-gap-r");
      }
      var prev = node.previousSibling;
      if (prev && prev.nodeType === 3) {
        trimTrailingEdgeSpace(prev);
        var prevText = String(prev.nodeValue == null ? "" : prev.nodeValue);
        if (isGapWordChar(prevText.charAt(prevText.length - 1))) {
          node.classList.add("ed-math-gap-l");
        }
      }
      var next = node.nextSibling;
      if (next && next.nodeType === 3) {
        trimLeadingEdgeSpace(next);
        var nextText = String(next.nodeValue == null ? "" : next.nodeValue);
        if (isGapWordChar(nextText.charAt(0))) {
          node.classList.add("ed-math-gap-r");
        }
      }
    }
  }

  /** 只认底座托管路径与 asset:// 逻辑地址；远程 URL / data: / file: 一律当普通文本。 */
  function safeAssetUri(value) {
    var uri = String(value == null ? "" : value).trim();
    if (uri.indexOf("/static/uploads/") === 0) return uri;
    // 中转站里的配图挂在 pending_assets/，审核台看的就是它。
    if (uri.indexOf("/static/pending/") === 0) return uri;
    if (uri.indexOf("/static/icons/") === 0) return uri;
    if (uri.indexOf("/static/assets/") === 0) return uri;
    if (uri.indexOf("asset://") === 0 && uri.length > 8) return uri;
    return "";
  }

  /** 图片优先级：tikz_code 渲染出的 tikz_uri 优先，失败或为空回退原图 uri / path。 */
  function imageUri(image) {
    return safeAssetUri(image && image.tikz_uri)
      || safeAssetUri(image && image.uri)
      || safeAssetUri(image && image.path);
  }

  function appendImageRef(parent, uri, alt, raw) {
    var path = safeAssetUri(uri);
    if (!path) {
      // 未落盘 / 相对路径的图片引用只给占位，绝不把 images/xxx.jpg 裸地址漏到界面。
      var missing = el("span", "ed-opt-img", "（配图未落盘）");
      if (raw) missing.setAttribute("data-ed-raw", String(raw));
      parent.appendChild(missing);
      return;
    }
    if (path.indexOf("asset://") === 0) {
      var logical = el("span", "ed-opt-img", "（配图 " + path.slice(8) + "）");
      if (raw) logical.setAttribute("data-ed-raw", String(raw));
      parent.appendChild(logical);
      return;
    }
    var img = document.createElement("img");
    img.className = "ed-inline-img";
    img.setAttribute("alt", alt || "题目配图");
    if (raw) img.setAttribute("data-ed-raw", String(raw));
    img.setAttribute("contenteditable", "false");
    // 渲染栏单击图片浮出工具条：路径必须随图片节点走，删除/拉黑都按这个地址定位。
    img.setAttribute("data-img-uri", path);
    img.src = path;
    img.addEventListener("error", function () {
      if (img.parentNode) {
        var failed = el("span", "ed-opt-img", "（配图读取失败）");
        if (raw) failed.setAttribute("data-ed-raw", String(raw));
        img.parentNode.replaceChild(failed, img);
      }
    });
    parent.appendChild(img);
    return img;
  }

  /** 「\fillin 不带答案」是格式宪法：方括号里的内容只当老师留下的提示，绝不当答案渲染。 */
  function appendFillin(parent, token) {
    var hint = /\[([^\]]*)\]$/.exec(token);
    var span = el("span", "ed-fillin", hint ? hint[1] : "");
    span.setAttribute("data-ed-raw", String(token));
    span.setAttribute("contenteditable", "false");
    parent.appendChild(span);
  }

  /** 从 start 处读一段平衡 `{...}`；返回 {inner, end}，认不出返回 null。 */
  function readBraceGroup(text, start) {
    var i = start;
    while (i < text.length && /\s/.test(text.charAt(i))) i += 1;
    if (text.charAt(i) !== "{") return null;
    var depth = 0;
    var begin = i + 1;
    for (; i < text.length; i += 1) {
      var ch = text.charAt(i);
      if (ch === "\\" && i + 1 < text.length) { i += 1; continue; }
      if (ch === "{") depth += 1;
      else if (ch === "}") {
        depth -= 1;
        if (depth === 0) return { inner: text.slice(begin, i), end: i + 1 };
      }
    }
    return null;
  }

  /** 跳过可选的 `[...]` 参数（multirow 的 vpos/bigstruts/vmove）。 */
  function skipBracketArg(text, start) {
    var i = start;
    while (i < text.length && /\s/.test(text.charAt(i))) i += 1;
    if (text.charAt(i) !== "[") return i;
    var close = text.indexOf("]", i + 1);
    return close >= 0 ? close + 1 : i;
  }

  /** 单元格 → {text, rowspan, colspan}；识别入库保留的 \multicolumn / \multirow。 */
  function parseTableCell(raw) {
    var text = String(raw == null ? "" : raw).trim();
    var rowspan = 1;
    var colspan = 1;
    for (;;) {
      var multi = /^\\multicolumn\b/.exec(text);
      if (multi) {
        var countGroup = readBraceGroup(text, multi[0].length);
        var specGroup = countGroup ? readBraceGroup(text, countGroup.end) : null;
        var bodyGroup = specGroup ? readBraceGroup(text, specGroup.end) : null;
        if (bodyGroup) {
          var span = parseInt(countGroup.inner, 10);
          if (span > 1) colspan = Math.max(colspan, Math.min(span, 1000));
          text = bodyGroup.inner.trim();
          continue;
        }
      }
      var row = /^\\multirow\b/.exec(text);
      if (row) {
        var afterPos = skipBracketArg(text, row[0].length);
        var rowsGroup = readBraceGroup(text, afterPos);
        if (rowsGroup) {
          var afterWidth = skipBracketArg(text, rowsGroup.end);
          var widthGroup = readBraceGroup(text, afterWidth);
          if (widthGroup) {
            var bodyStart = skipBracketArg(text, widthGroup.end);
            var spanBody = readBraceGroup(text, bodyStart);
            if (spanBody) {
              var spanRows = parseInt(rowsGroup.inner, 10);
              if (spanRows > 1) rowspan = Math.max(rowspan, Math.min(spanRows, 1000));
              text = spanBody.inner.trim();
              continue;
            }
          }
        }
      }
      break;
    }
    return { text: text, rowspan: rowspan, colspan: colspan };
  }

  /** tabular 正文 → 行文本；`\\` 只在花括号与公式外当行分隔。 */
  function splitTabularRows(body) {
    var rows = [];
    var buf = "";
    var depth = 0;
    var inMath = false;
    var text = String(body == null ? "" : body);
    for (var i = 0; i < text.length; i += 1) {
      var ch = text.charAt(i);
      if (ch === "\\" && i + 1 < text.length) {
        var nxt = text.charAt(i + 1);
        if (nxt === "\\" && !inMath && depth === 0) {
          rows.push(buf);
          buf = "";
          i += 1;
          continue;
        }
        buf += ch + nxt;
        i += 1;
        continue;
      }
      if (ch === "$") { inMath = !inMath; buf += ch; continue; }
      if (!inMath) {
        if (ch === "{") depth += 1;
        else if (ch === "}") depth = Math.max(0, depth - 1);
      }
      buf += ch;
    }
    rows.push(buf);
    return rows;
  }

  /** 一行 tabular → 单元格原文；`\&` 与花括号/公式里的 `&` 不当列分隔。 */
  function splitTabularCells(line) {
    var cells = [];
    var buf = "";
    var depth = 0;
    var inMath = false;
    var text = String(line == null ? "" : line);
    for (var i = 0; i < text.length; i += 1) {
      var ch = text.charAt(i);
      if (ch === "\\" && i + 1 < text.length) {
        buf += ch + text.charAt(i + 1);
        i += 1;
        continue;
      }
      if (ch === "$") { inMath = !inMath; buf += ch; continue; }
      if (!inMath) {
        if (ch === "{") depth += 1;
        else if (ch === "}") depth = Math.max(0, depth - 1);
        else if (ch === "&" && depth === 0) {
          cells.push(buf.trim());
          buf = "";
          continue;
        }
      }
      buf += ch;
    }
    cells.push(buf.trim());
    return cells;
  }

  /** tabular 正文 → 行×单元格（含 rowspan/colspan）；`\\hline` 是装饰。 */
  function parseTabular(body) {
    var rows = [];
    splitTabularRows(body).forEach(function (raw) {
      var line = String(raw).replace(/\\hline/g, "")
        .replace(/\\cline\{[^}]*\}/g, "").trim();
      if (!line) return;
      var cells = splitTabularCells(line).map(parseTableCell);
      if (cells.length) rows.push(cells);
    });
    return rows;
  }

  /** 单元格文本先还原入库时为防列分隔而转义的 `\&`，再走富文本。 */
  function tableNode(rows) {
    var table = el("table", "ed-table");
    table.setAttribute("contenteditable", "false");
    // LaTeX tabular 没有表头语义：首行也是数据行（x / 1 / 2 …），全部用 td，
    // 不能把首行自动画成 th 加粗。
    rows.forEach(function (cells) {
      var tr = document.createElement("tr");
      cells.forEach(function (cellInfo) {
        var cell = document.createElement("td");
        var record = cellInfo && typeof cellInfo === "object" ? cellInfo
          : { text: cellInfo, rowspan: 1, colspan: 1 };
        var rowspan = Number(record.rowspan) > 1
          ? Math.min(1000, Math.floor(Number(record.rowspan))) : 1;
        var colspan = Number(record.colspan) > 1
          ? Math.min(1000, Math.floor(Number(record.colspan))) : 1;
        if (rowspan > 1) cell.setAttribute("rowspan", String(rowspan));
        if (colspan > 1) cell.setAttribute("colspan", String(colspan));
        // 居中：CSS 已有同口径，这里再写内联样式，旧样式缓存下也不会左对齐。
        if (cell.style) {
          cell.style.textAlign = "center";
          cell.style.verticalAlign = "middle";
        }
        appendRich(cell, String(record.text == null ? "" : record.text)
          .replace(/\\&/g, "&"));
        tr.appendChild(cell);
      });
      table.appendChild(tr);
    });
    return table;
  }

  function tableFromBody(body) {
    var rows = parseTabular(body);
    return rows.length ? tableNode(rows) : null;
  }

  /** 一行里可能夹着表格占位符：文字段走 appendRich，表格原位画成 table。 */
  function appendLine(parent, line, tables) {
    var last = 0;
    var match;
    TABLE_MARK_RE.lastIndex = 0;
    while ((match = TABLE_MARK_RE.exec(line)) !== null) {
      if (match.index > last) appendRich(parent, line.slice(last, match.index));
      var entry = tables[Number(match[1])];
      var table = tableFromBody(entry && entry.body != null ? entry.body : (entry || ""));
      if (table) {
        if (entry && entry.raw != null) table.setAttribute("data-ed-raw", String(entry.raw));
        parent.appendChild(table);
      }
      else appendRich(parent, match[0]);
      last = TABLE_MARK_RE.lastIndex;
    }
    if (last < line.length) appendRich(parent, line.slice(last));
  }

  function appendRich(parent, text) {
    var source = flattenDisplayMath(unwrapImageMath(text == null ? "" : text));
    var last = 0;
    var match;
    // 每次调用用一份新的正则：表格单元格/加粗会递归 appendRich，
    // 共用一份 /g 正则会被内层 exec 重置 lastIndex，外层就会从头再扫。
    var pattern = new RegExp(INLINE_RE.source, "g");
    while ((match = pattern.exec(source)) !== null) {
      if (match.index > last) parent.appendChild(document.createTextNode(source.slice(last, match.index)));
      var token = match[0];
      if (token.indexOf("\\begin{tabular}") === 0) {
        // 剥掉 `\begin{tabular}{列定义}`，只把表体交给 tableFromBody；
        // 否则 `{|c|c|}` 会粘在首格文字前面（选项正文曾经就是这个毛病）。
        var tableMatch = TABLE_TOKEN_RE.exec(token);
        var table = tableMatch ? tableFromBody(tableMatch[1]) : null;
        if (table) {
          table.setAttribute("data-ed-raw", token);
          parent.appendChild(table);
        }
        else parent.appendChild(document.createTextNode(token));
      } else if (token.slice(0, 7) === "\\fillin") {
        appendFillin(parent, token);
      } else if (token.slice(0, 6) === "\\paren") {
        parent.appendChild(mathNode(token, false, token));
      } else if (token.slice(0, 2) === "![") {
        var markdown = /^!\[([^\]]*)\]\(([^)]*)\)$/.exec(token);
        appendImageRef(parent, markdown ? markdown[2] : "", markdown ? markdown[1] : "", token);
      } else if (token.slice(0, 2) === "$$" && token.slice(-2) === "$$") {
        parent.appendChild(mathNode(token.slice(2, -2), true, token));
      } else if (token.slice(0, 2) === "\\[" && token.slice(-2) === "\\]") {
        parent.appendChild(mathNode(token.slice(2, -2), true, token));
      } else if (token.slice(0, 2) === "\\(" && token.slice(-2) === "\\)") {
        parent.appendChild(mathNode(token.slice(2, -2), false, token));
      } else if (token.charAt(0) === "$" && token.charAt(token.length - 1) === "$") {
        parent.appendChild(mathNode(token.slice(1, -1), false, token));
      } else if (token.slice(0, 2) === "**" && token.slice(-2) === "**") {
        var strong = el("strong");
        appendRich(strong, token.slice(2, -2));
        parent.appendChild(strong);
      } else {
        parent.appendChild(document.createTextNode(token));
      }
      last = match.index + token.length;
    }
    if (last < source.length) parent.appendChild(document.createTextNode(source.slice(last)));
    markMathGaps(parent);
  }

  /**
   * 小问起块：只认**行首**的 (1) （1） 一、 (一) ⑴ 1.——「如（1）所示」这种行内括号绝不切。
   * 数字 1–2 位；中文数字一–十也认。题干、解析与查重对比共用这一份口径，别处不许再写第二条。
   */
  var SUBITEM_RE = /^(?:\([0-9]{1,2}\)|（[0-9]{1,2}）|\([一二三四五六七八九十]{1,2}\)|（[一二三四五六七八九十]{1,2}）|[\u2474-\u2487]|[0-9]{1,2}\.|[一二三四五六七八九十]{1,2}[.、])/;
  // 二级小问：行首圈数字（①-⑳、⓫-⓾、❶-❿、➀-➓ 等）。只认行首，
  // 句中「见①」和公式里的圈号都不碰；缩进比一级小问再多两个字符。
  var SUBITEM2_RE = /^[\u2460-\u2473\u24EB-\u24FE\u2776-\u2793]/;

  // 内联小问标记：全角「（1）」/半角「(1)」/「（一）」，1–2 位数字或中文数字
  // （与 SUBITEM_RE 同一族但用于句中）。
  var INLINE_SUBITEM_RE = /[（(](?:[0-9]{1,2}|[一二三四五六七八九十]{1,2})[）)]/g;
  // 公式整段跳过：$…$、$$…$$、\(…\)、\[…\]、\left…\right、\paren。
  // 括号里的数字若在这些范围里，一律不当小问切（$(1)$、\left(2\right) 等）。
  var SUBITEM_FENCE_RE = /\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$[^$\n]*?\$|\\left[\s\S]*?\\right|\\paren\*?(?:\[[^\]]*\])?/g;
  // 句末标点：只有这些后面的小问标记才允许断行。
  var SUBITEM_BREAK_AFTER = "。；;！？!?";
  var SUBITEM_SPACES = " \t\u3000";

  /**
   * 内联小问切段（只用于显示，不改源码）：
   * 在小问标记**之前**切开，标记留在下一段开头。只认这些边界——
   *   · 段首（标记本来就在行首）；
   *   · 句号 / 分号 / 叹问号后；
   *   · 「答案：」后；
   *   · answerMode 时再放宽一个空格（答案字段是紧凑小问清单，
   *     现有数据就用空格分隔两个小问，例如「…} （2）当…」）。
   * 公式范围整段跳过，「（1）式」这类引用不切；已在新行开头的不重复切。
   */
  function splitInlineSubitems(text, answerMode) {
    var source = String(text == null ? "" : text);
    if (!source) return [source];
    var mask = [];
    var fence;
    SUBITEM_FENCE_RE.lastIndex = 0;
    while ((fence = SUBITEM_FENCE_RE.exec(source)) !== null) {
      for (var k = fence.index; k < fence.index + fence[0].length; k += 1) mask[k] = true;
      if (SUBITEM_FENCE_RE.lastIndex === fence.index) SUBITEM_FENCE_RE.lastIndex += 1;
    }
    var cuts = [];
    var match;
    INLINE_SUBITEM_RE.lastIndex = 0;
    while ((match = INLINE_SUBITEM_RE.exec(source)) !== null) {
      var at = match.index;
      if (at === 0 || mask[at]) continue;
      var head = source.slice(0, at).replace(/[ \t\u3000]+$/, "");
      var before = head.charAt(head.length - 1);
      if (before === "\n") continue;                 // 已经另起一行，不重复切
      var boundary = SUBITEM_BREAK_AFTER.indexOf(before) >= 0
        || /(?:答案为|答案)[：:]\s*$/.test(head)
        || (answerMode && SUBITEM_SPACES.indexOf(source.charAt(at - 1)) >= 0);
      if (!boundary) continue;
      var after = at + match[0].length;
      while (SUBITEM_SPACES.indexOf(source.charAt(after)) >= 0) after += 1;
      if (source.charAt(after) === "式") continue;    // 「（1）式」是引用，不是小问
      cuts.push(at);
    }
    if (!cuts.length) return [source];
    var parts = [];
    var start = 0;
    cuts.forEach(function (index) {
      parts.push(source.slice(start, index));
      start = index;
    });
    parts.push(source.slice(start));
    return parts.filter(function (part) { return String(part).trim(); });
  }

  /**
   * 禁止 ``$$...$$`` 双美元包裹：块公式一律折成行内 ``$...$``，跨行块内换行折成空格；
   * 紧邻的两个块公式之间只剩空白时用单个空格接起来，不再各自独占一行。
   * 只作用于送渲染的副本，渲染结果不再出现 .ed-math-block 形式的双美元独行公式。
   */
  var DISPLAY_MATH_FLAT_RE = /\$\$([\s\S]*?)\$\$/g;
  function flattenDisplayMath(text) {
    var source = String(text == null ? "" : text);
    if (source.indexOf("$$") < 0) return source;
    var pattern = new RegExp(DISPLAY_MATH_FLAT_RE.source, "g");
    var out = "";
    var last = 0;
    var previousEnd = -1;
    var match;
    while ((match = pattern.exec(source)) !== null) {
      var gap = source.slice(last, match.index);
      if (previousEnd >= 0 && /^\s*$/.test(gap)) gap = " ";
      var inner = String(match[1] || "").replace(/\s*\n\s*/g, " ").trim();
      out += gap;
      if (inner) {
        out += "$" + inner + "$";
        previousEnd = pattern.lastIndex;
      }
      last = pattern.lastIndex;
    }
    var result = out + source.slice(last);
    if (result.indexOf("$$") >= 0) {
      result = result.replace(/(\$[^$\n]+\$)\$(?=[^$\n]*\$)/g, "$1 $");
    }
    if (result.indexOf("$$") >= 0) {
      result = result.replace(/\$\$(?=[^$\n]+\$)/g, "$");
    }
    if (result.indexOf("$$") >= 0) result = result.replace(/\$\$/g, "$ $");
    return result;
  }

  /**
   * 行内夹在句子里的 ``$$…$$``：按行内公式渲染，不把一句话拆成块公式 + 碎片行。
   * 只改送渲染的副本，绝不回写源码；独占一行的 ``$$…$$``（含跨行块）仍走块公式。
   */
  function inlineDisplayMath(text) {
    return String(text == null ? "" : text).replace(/\$\$([\s\S]*?)\$\$/g,
      function (whole, inner, offset, all) {
        if (/\n/.test(inner)) return whole;
        var lineStart = all.lastIndexOf("\n", offset) + 1;
        var lineEnd = all.indexOf("\n", offset + whole.length);
        if (lineEnd < 0) lineEnd = all.length;
        var before = all.slice(lineStart, offset);
        var after = all.slice(offset + whole.length, lineEnd);
        if (!before.trim() && !after.trim()) return whole;
        return "$" + inner + "$";
      });
  }

  /**
   * 把文本按独立公式切成「文字段 / 公式段」；文字段再按换行切块。
   * 小问序号起头的那一块单独成块：一级挂 .ed-subitem（首行 0.5em），
   * 行首圈数字的二级小问挂 .ed-subitem2（首行 0.5em + 2em）；续行都不缩。
   * 题干（ui_columns）与查重对比（ui_dup）都走这一个函数：分段口径只有一份。
   */
  function appendBody(parent, text) {
    var source = flattenDisplayMath(text).trim();
    if (!source) return;
    // 表格先整段抽出来换成占位符：display 公式切分与逐行切块都不许切进表格内部。
    var tables = [];
    TABLE_RE.lastIndex = 0;
    source = source.replace(TABLE_RE, function (whole, body) {
      tables.push({ body: body, raw: whole });
      return "\u0000TAB" + (tables.length - 1) + "\u0000";
    });
    source = inlineDisplayMath(source);
    var displayRe = /(\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\])/g;
    var segments = source.split(displayRe);
    segments.forEach(function (segment, index) {
      if (!segment) return;
      if (index % 2 === 1) {
        parent.appendChild(mathNode(segment.slice(2, -2), true, segment));
        return;
      }
      segment.split(/\r?\n/).forEach(function (line) {
        var clean = line.trim();
        if (!clean) return;
        // 独占一行的表格直接挂在正文容器下：<table> 不能包在 <p> 里。
        var only = /^\u0000TAB(\d+)\u0000$/.exec(clean);
        if (only) {
          var tableEntry = tables[Number(only[1])];
          var table = tableFromBody(tableEntry && tableEntry.body != null ? tableEntry.body : "");
          if (table) {
            if (tableEntry && tableEntry.raw != null) table.setAttribute("data-ed-raw", String(tableEntry.raw));
            parent.appendChild(table);
          }
          return;
        }
        var p = el("p", "ed-line");
        if (SUBITEM_RE.test(clean)) p.className += " ed-subitem";
        else if (SUBITEM2_RE.test(clean)) p.className += " ed-subitem2";
        appendLine(p, clean, tables);
        parent.appendChild(p);
      });
    });
  }

    return {
      INLINE_RE: INLINE_RE,
      appendBody: appendBody,
      appendFillin: appendFillin,
      appendImageRef: appendImageRef,
      appendRich: appendRich,
      clampValue: clampValue,
      el: el,
      // 计数是模块私有的可变标量：外面只能通过这两个口子看与清。
      mathCount: function () { return mathCount; },
      resetMathCount: function () { mathCount = 0; },
      mathNode: mathNode,
      parseTabular: parseTabular,
      repairTex: repairTex,
      flattenDisplayMath: flattenDisplayMath,
      safeAssetUri: safeAssetUri,
      imageUri: imageUri,
      splitInlineSubitems: splitInlineSubitems,
      tableNode: tableNode,
    };
  }

  global.JzoEditorRich = { create: create };
})(window);
