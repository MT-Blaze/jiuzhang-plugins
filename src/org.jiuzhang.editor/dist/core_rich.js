/**
 * core_rich.js —— plugin.js 的「富文本」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) { "use strict"; function create(deps) {
  // ---------- 富文本（文字 + LaTeX + 底座托管配图） ----------
var mathCache = new Map(); var mathCount = 0; function el(tag, className, text) { var node = document.createElement(tag); if (className) node.className = className; if (text != null) node.textContent = text; return node; } function clampValue(value, min, max) { if (max < min) return min; if (value < min) return min; if (value > max) return max; return value; }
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
function delimiterAfter(text, start) { var cursor = start; while (cursor < text.length && /\s/.test(text.charAt(cursor))) cursor += 1; if (text.slice(cursor, cursor + 2) === "\\{") return { delim: "{", end: cursor + 2 }; if (text.slice(cursor, cursor + 2) === "\\}") return { delim: "}", end: cursor + 2 }; var command = /^\\([A-Za-z]+)/.exec(text.slice(cursor)); if (command) { var name = command[1]; if (name === "lbrace") return { delim: "{", end: cursor + command[0].length }; if (name === "rbrace") return { delim: "}", end: cursor + command[0].length }; if (name === "vert" || name === "lvert" || name === "rvert") { return { delim: "|", end: cursor + command[0].length }; } return { delim: command[0], end: cursor + command[0].length }; } var ch = text.charAt(cursor); return { delim: ch, end: ch ? cursor + 1 : cursor }; } function delimiterTokens(text) { var tokens = []; var pattern = new RegExp(DELIM_CMD_RE.source, "g"); var match; while ((match = pattern.exec(text)) !== null) { var info = delimiterAfter(text, pattern.lastIndex); tokens.push({ kind: match[0] === "\\left" ? "left" : "right", start: match.index, end: info.end, delim: info.delim, }); if (info.end > pattern.lastIndex) pattern.lastIndex = info.end; } return tokens; } function pairDelimiters(tokens) { var open = []; var pairs = []; var orphans = []; tokens.forEach(function (token, index) { if (token.kind === "left") { open.push(index); return; } if (open.length) pairs.push([open.pop(), index]); else orphans.push(index); }); return { pairs: pairs, unclosed: open, orphans: orphans }; }
  /**
   * 成对修复 \left / \right 失配（OCR 残渣）：
   *   · 集合建构式 `\{x|…\}` 被写成 `\left\{x\left|…\right\}` 时，内层 \left|
   *     跟 `\right\}` 配成一对、外层 \left\{ 落单；整体不平衡时把这类 \left|
   *     降回普通 |，让外层 \left 收回自己的 \right；
   *   · 多出来的孤立 \right / \right. 直接摘掉（可见定界符保留字符本体）；
   *   · 仍落单的 \left 在末尾补空右定界符 \right.，至少能渲染而不是外露源码。
   * 全部只作用于送渲染的副本，绝不回写源码。
   */
function repairBalance(source) { var text = source; for (var pass = 0; pass < 3; pass += 1) { var tokens = delimiterTokens(text); var state = pairDelimiters(tokens); if (!state.unclosed.length && !state.orphans.length) break; var downgrade = state.pairs.filter(function (pair) { var left = tokens[pair[0]], right = tokens[pair[1]]; return left.delim === "|" && right.delim !== "|"; }).map(function (pair) { return tokens[pair[0]]; }); if (!downgrade.length) break; downgrade.sort(function (a, b) { return b.start - a.start; }); downgrade.forEach(function (token) { text = text.slice(0, token.start) + "|" + text.slice(token.end); }); } var finalTokens = delimiterTokens(text); var finalState = pairDelimiters(finalTokens); finalState.orphans.map(function (index) { return finalTokens[index]; }) .sort(function (a, b) { return b.start - a.start; }) .forEach(function (token) { var raw = text.slice(token.start, token.end); var kept = token.delim === "." ? "" : raw.replace(/^\\right\s*/, ""); text = text.slice(0, token.start) + kept + text.slice(token.end); }); if (finalState.unclosed.length) { for (var count = 0; count < finalState.unclosed.length; count += 1) { text += "\\right."; } } return text; } function repairTex(tex) { var source = String(tex == null ? "" : tex); if (source.indexOf("\\right") < 0 && source.indexOf("\\left") < 0) return source; source = source.replace(HANGING_RIGHT_RE, "\\right."); return repairBalance(source); }   // ---------- 超长行内公式折行 ----------
  // MathJax 一次 tex2svg 只吐一整枚 SVG，SVG 内部没有软换行点；行内公式放在
  // .ed-math（inline-block）里，一旦自然宽度超过渲染栏，只能横向溢出去。
  // 这里只在「按当前栏宽确实放不下」时才动手：先按 TeX 顶层关系符/运算符把公式
  // 切成若干语义完整的段，每段单独渲染成 SVG，段间插零宽断点，让浏览器按栏宽折行；
  // 栏宽变宽后再还原成一枚完整 SVG。短公式、带结构的环境/括号组默认原样不动，
  // 也不改任何源码（data-ed-raw 始终是原始记号，点击/编辑仍按整条公式定位）。
  var MATH_LAYOUT_STATES = typeof WeakMap === "function" ? new WeakMap() : null;
  var MATH_FIT_TOLERANCE = 0.5;
  // 顶层可断的关系命令：断在命令前，下一行以关系符起头。
  var MATH_BREAK_REL = {
    le: 1, leq: 1, ge: 1, geq: 1, ne: 1, neq: 1, lt: 1, gt: 1,
    leqslant: 1, geqslant: 1, approx: 1, equiv: 1, sim: 1, simeq: 1, cong: 1,
    propto: 1, to: 1, rightarrow: 1, leftarrow: 1, Rightarrow: 1, Leftarrow: 1,
    Leftrightarrow: 1, leftrightarrow: 1, iff: 1, implies: 1, impliedby: 1,
    in: 1, notin: 1, ni: 1, subseteq: 1, subset: 1, supseteq: 1, supset: 1,
    perp: 1, parallel: 1, mid: 1, nmid: 1, because: 1, therefore: 1,
    triangleq: 1, mapsto: 1, longrightarrow: 1, longleftarrow: 1,
    Longrightarrow: 1, Longleftrightarrow: 1
  };
  // 顶层可断的二元运算符命令：同样断在命令前，段首补 {} 保住二元间距。
  var MATH_BREAK_BIN = {
    pm: 1, mp: 1, times: 1, cdot: 1, div: 1, ast: 1, star: 1, circ: 1,
    bullet: 1, cup: 1, cap: 1, setminus: 1, oplus: 1, otimes: 1, odot: 1,
    vee: 1, wedge: 1, lor: 1, land: 1, sqcup: 1, sqcap: 1, uplus: 1,
    triangleleft: 1, triangleright: 1
  };
  function mathStateOf(node) {
    if (!node) return null;
    return MATH_LAYOUT_STATES ? MATH_LAYOUT_STATES.get(node) : node.__jzoMathState;
  }
  function setMathState(node, state) {
    if (!node) return state;
    if (MATH_LAYOUT_STATES) MATH_LAYOUT_STATES.set(node, state);
    else node.__jzoMathState = state;
    return state;
  }
  function addMathClass(node, name) {
    if (!node) return;
    if (node.classList && typeof node.classList.add === "function") { node.classList.add(name); return; }
    var parts = String(node.className || "").split(/\s+/).filter(Boolean);
    if (parts.indexOf(name) < 0) parts.push(name);
    node.className = parts.join(" ");
  }
  function removeMathClass(node, name) {
    if (!node) return;
    if (node.classList && typeof node.classList.remove === "function") { node.classList.remove(name); return; }
    node.className = String(node.className || "").split(/\s+/).filter(function (part) { return part && part !== name; }).join(" ");
  }
  function clearMathChildren(node) {
    if (!node) return;
    try { while (node.firstChild && node.removeChild) node.removeChild(node.firstChild); } catch (error) {   }
    try { node.innerHTML = ""; } catch (error) {   }
  }
  /**
   * 把行内公式按顶层断点切成语义完整的 TeX 段；切不开返回单段原串。
   * 只认花括号/圆括号/方括号/转义花括号、\left…\right、\begin…\end 都闭合处的
   * 关系符、二元运算符和逗号/分号；结构内部（分式、根式、上下标、矩阵、aligned、
   * 集合建构式、区间等）一律不断。不修改源码，只作为渲染副本使用。
   */
  function splitInlineMath(tex) {
    var source = String(tex == null ? "" : tex);
    var n = source.length;
    if (n < 2) return [source];
    var cuts = [];
    var brace = 0, paren = 0, bracket = 0, escBrace = 0, leftDepth = 0, envDepth = 0;
    var lastValue = false;
    function atTop() { return brace === 0 && paren === 0 && bracket === 0 && escBrace === 0 && leftDepth === 0 && envDepth === 0; }
    function addCut(index) {
      if (!(index > 0 && index < n)) return;
      if (cuts.length && cuts[cuts.length - 1] === index) return;
      cuts.push(index);
    }
    var i = 0;
    while (i < n) {
      var ch = source.charAt(i);
      if (ch === "\\") {
        var next = source.charAt(i + 1);
        if (/[A-Za-z]/.test(next)) {
          var j = i + 1;
          while (j < n && /[A-Za-z]/.test(source.charAt(j))) j += 1;
          var name = source.slice(i + 1, j);
          if (name === "left" || name === "right") {
            // \left / \right 自带定界符：跳过定界符，避免和普通括号深度重复计数。
            var k = j;
            while (k < n && /\s/.test(source.charAt(k))) k += 1;
            if (source.charAt(k) === "\\") k += 2;
            else if (k < n) k += 1;
            if (name === "left") { leftDepth += 1; lastValue = false; }
            else { if (leftDepth > 0) leftDepth -= 1; lastValue = true; }
            i = k;
            continue;
          }
          if (name === "begin") { envDepth += 1; lastValue = false; i = j; continue; }
          if (name === "end") { if (envDepth > 0) envDepth -= 1; lastValue = true; i = j; continue; }
          if (MATH_BREAK_REL[name]) {
            if (atTop() && lastValue) addCut(i);
            lastValue = false;
            i = j;
            continue;
          }
          if (MATH_BREAK_BIN[name]) {
            if (atTop() && lastValue) addCut(i);
            lastValue = false;
            i = j;
            continue;
          }
          // \quad / \qquad / 其他命令都当值或间隔，不断行；间隔不改变 lastValue。
          if (name === "quad" || name === "qquad" || name === " " || name === "," || name === ";" || name === ":" || name === "!") {
            i = j;
            continue;
          }
          lastValue = true;
          i = j;
          continue;
        }
        if (next === "{") { escBrace += 1; lastValue = false; i += 2; continue; }
        if (next === "}") { if (escBrace > 0) escBrace -= 1; lastValue = true; i += 2; continue; }
        if (next === "\\") {
          if (atTop()) addCut(i + 2);
          lastValue = false;
          i += 2;
          continue;
        }
        if (next === "," || next === ";" || next === ":" || next === " " || next === "!") {
          i += 2;
          continue;
        }
        // \% \$ \& \_ 等转义字符按普通值处理。
        lastValue = true;
        i += 2;
        continue;
      }
      if (/\s/.test(ch)) { i += 1; continue; }
      if (ch === "%") { // TeX 注释到行尾
        while (i < n && source.charAt(i) !== "\n") i += 1;
        continue;
      }
      if (ch === "{") { brace += 1; lastValue = false; i += 1; continue; }
      if (ch === "}") { if (brace > 0) brace -= 1; lastValue = true; i += 1; continue; }
      if (ch === "(") { paren += 1; lastValue = false; i += 1; continue; }
      if (ch === ")") { if (paren > 0) paren -= 1; lastValue = true; i += 1; continue; }
      if (ch === "[") { bracket += 1; lastValue = false; i += 1; continue; }
      if (ch === "]") { if (bracket > 0) bracket -= 1; lastValue = true; i += 1; continue; }
      if (ch === "=" || ch === "<" || ch === ">") {
        if (atTop() && lastValue) addCut(i);
        lastValue = false;
        i += 1;
        continue;
      }
      if (ch === "+" || ch === "-") {
        if (atTop() && lastValue) addCut(i);
        lastValue = false;
        i += 1;
        continue;
      }
      if (ch === "," || ch === ";") {
        if (atTop()) addCut(i + 1);
        lastValue = false;
        i += 1;
        continue;
      }
      if (ch === "^" || ch === "_") { lastValue = false; i += 1; continue; }
      if (ch === "&" || ch === "~") { i += 1; continue; }
      if (ch === "'") { lastValue = true; i += 1; continue; }
      if (ch === "/") { lastValue = false; i += 1; continue; }
      lastValue = true;
      i += 1;
    }
    if (!cuts.length) return [source.trim()];
    var parts = [];
    var start = 0;
    cuts.forEach(function (cut) {
      if (cut <= start) return;
      var piece = source.slice(start, cut).trim();
      if (piece) parts.push(piece);
      start = cut;
    });
    var tail = source.slice(start).trim();
    if (tail) parts.push(tail);
    if (!parts.length) return [source.trim()];
    return parts;
  }
  function startsWithMathBreakOp(segment) {
    var first = String(segment || "").charAt(0);
    if (first === "=" || first === "<" || first === ">" || first === "+" || first === "-") return true;
    if (first !== "\\") return false;
    var match = /^\\([A-Za-z]+)/.exec(segment);
    return Boolean(match && (MATH_BREAK_REL[match[1]] || MATH_BREAK_BIN[match[1]]));
  }
  /** 给续段补回断点处 TeX 原本自带的间距：二元/关系符前补 {}，逗号后补 \,。 */
  function segmentRenderTex(parts, index) {
    var segment = parts[index];
    if (index <= 0) return segment;
    if (/[,;]\s*$/.test(String(parts[index - 1] || ""))) return "\\, " + segment;
    if (startsWithMathBreakOp(segment)) return "{} " + segment;
    return segment;
  }
  function renderMathTex(tex, display) {
    var key = (display ? "D:" : "I:") + tex;
    var html = mathCache.get(key);
    if (html === undefined) {
      html = window.JzoMath ? window.JzoMath.render(tex, display) : "";
      if (html) mathCache.set(key, html);
    }
    return html || "";
  }
  function mathNaturalWidth(span, state) {
    if (state && state.singleWidth > 0) return state.singleWidth;
    var inner = null;
    if (span && span.querySelector) {
      try { inner = span.querySelector("svg") || span.querySelector("mjx-container"); } catch (error) { inner = null; }
    }
    var width = 0;
    if (inner && inner.getBoundingClientRect) {
      try { width = inner.getBoundingClientRect().width || 0; } catch (error) { width = 0; }
    }
    if (!(width > 0) && span && span.scrollWidth) width = span.scrollWidth;
    if (!(width > 0) && span && span.getBoundingClientRect) {
      try { width = span.getBoundingClientRect().width || 0; } catch (error) { width = 0; }
    }
    if (state && width > 0) state.singleWidth = width;
    return width;
  }
  function contentBoxWidth(node) {
    if (!node || node.nodeType !== 1) return 0;
    var width = 0;
    try {
      if (node.getBoundingClientRect) width = node.getBoundingClientRect().width || 0;
    } catch (error) { width = 0; }
    if (!(width > 0) && node.clientWidth) width = node.clientWidth;
    if (!(width > 0)) return 0;
    var pad = 0;
    try {
      var cs = window.getComputedStyle ? window.getComputedStyle(node) : null;
      if (cs) {
        pad += parseFloat(cs.paddingLeft) || 0;
        pad += parseFloat(cs.paddingRight) || 0;
        pad += parseFloat(cs.borderLeftWidth) || 0;
        pad += parseFloat(cs.borderRightWidth) || 0;
      }
    } catch (error) { pad = 0; }
    return Math.max(0, width - pad);
  }
  function availableWidthFor(span, container) {
    var node = span && span.parentNode;
    while (node && node.nodeType === 1 && node !== container) {
      var display = "";
      try {
        var cs = window.getComputedStyle ? window.getComputedStyle(node) : null;
        if (cs) display = String(cs.display || "");
      } catch (error) { display = ""; }
      if (display !== "inline" && display !== "contents") {
        var width = contentBoxWidth(node);
        if (width > 0) return width;
      }
      node = node.parentNode;
    }
    return contentBoxWidth(container);
  }
  function restoreSingleMath(span, state) {
    removeMathClass(span, "ed-math-wrapped");
    removeMathClass(span, "ed-math-oversize");
    if (state.wrapped || state.oversize) {
      clearMathChildren(span);
      span.innerHTML = state.html;
      state.wrapped = false;
      state.oversize = false;
    }
  }
  function markOversizeMath(span, state) {
    if (state.wrapped) {
      removeMathClass(span, "ed-math-wrapped");
      clearMathChildren(span);
      span.innerHTML = state.html;
      state.wrapped = false;
    }
    addMathClass(span, "ed-math-oversize");
    state.oversize = true;
  }
  function wrapMathSpan(span, state) {
    if (state.wrapped) return true;
    var fixed = state.fixed != null ? state.fixed : repairTex(state.raw || "");
    if (!state.segments) state.segments = splitInlineMath(fixed);
    var parts = state.segments || [];
    if (parts.length < 2) return false;
    var rendered = [];
    for (var index = 0; index < parts.length; index += 1) {
      var html = renderMathTex(segmentRenderTex(parts, index), false);
      if (!html) return false;
      rendered.push(html);
    }
    clearMathChildren(span);
    removeMathClass(span, "ed-math-oversize");
    addMathClass(span, "ed-math-wrapped");
    rendered.forEach(function (html, index) {
      if (index) span.appendChild(document.createTextNode("\u200b"));
      var segment = el("span", "ed-math-seg");
      segment.setAttribute("contenteditable", "false");
      segment.innerHTML = html;
      span.appendChild(segment);
    });
    state.wrapped = true;
    state.oversize = false;
    return true;
  }
  /**
   * 按当前渲染栏宽，把放不下的行内公式折成多段（可随容器宽度自动折行）；
   * 放得下就还原成单枚 SVG。返回本次处于折行状态的公式数。
   */
  function layoutMath(container) {
    if (!container || !container.querySelectorAll) return 0;
    var spans = Array.prototype.slice.call(container.querySelectorAll(".ed-math, .ed-math-block"));
    var wrapped = 0;
    spans.forEach(function (span) {
      var state = mathStateOf(span);
      if (!state || !state.html) return;
      var available = availableWidthFor(span, container);
      if (!(available > 0)) return;
      var width = mathNaturalWidth(span, state);
      if (!(width > 0)) return;
      if (width <= available + MATH_FIT_TOLERANCE) {
        restoreSingleMath(span, state);
        return;
      }
      if (!wrapMathSpan(span, state)) markOversizeMath(span, state);
      if (state.wrapped) wrapped += 1;
    });
    return wrapped;
  }

function mathNode(tex, display, rawToken) { var span = el("span", display ? "ed-math-block" : "ed-math"); var raw = String(tex == null ? "" : tex);
    // 渲染栏原地编辑按点击的公式定位源码选区：把对应的完整源码记号挂在节点上。
span.setAttribute("data-ed-raw", rawToken != null ? String(rawToken) : ((display ? "$$" : "$") + raw + (display ? "$$" : "$"))); span.setAttribute("contenteditable", "false");
    // 缓存键与送渲染都用修好的 tex：同一条公式的「有缺陷版」不再污染缓存。
var fixed = repairTex(raw); var html = renderMathTex(fixed, display); setMathState(span, { raw: raw, fixed: fixed, html: html, singleWidth: 0, wrapped: false, oversize: false, segments: null }); if (html) { mathCount += 1; span.innerHTML = html; } else {
      // 修完仍渲染不了：退回原始源码，一眼能看出是数据问题（源码一字不动）。
span.textContent = (display ? "$$" : "$") + raw + (display ? "$$" : "$"); } return span; }
  // 表格：与 paper-gen 的 ui_rich.js 同一口径——裸 tabular 直接画成表格，
  // 单元格里的 $...$ 仍走 appendRich 正常渲染。入库时 HTML 表格已换成 tabular。
var TABLE_RE = /\\begin\{tabular\}\{[^}]*\}([\s\S]*?)\\end\{tabular\}/g;
  // 单 token 的 tabular：环境名后面还有一段列定义 `{|c|c|}`，必须连它一起剥掉。
  // 只找 `\begin{tabular}` 之后的第一个 `}`（那是列定义的收尾），
  // 绝不拿第一个 `}` 当界——那是环境名自己的闭合括号，会把 `{|c|c|}` 漏进首格。
var TABLE_TOKEN_RE = /^\\begin\{tabular\}\{[^}]*\}([\s\S]*?)\\end\{tabular\}$/; var TABLE_MARK_RE = /\u0000TAB(\d+)\u0000/g; var INLINE_RE = /(\\begin\{tabular\}\{[^}]*\}[\s\S]*?\\end\{tabular\}|\\fillin(?:\[[^\]]*\])?|\\paren\*?(?:\[[^\]]*\])?|!\[[^\]]*\]\([^)]*\)|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\$[^$\n]*?\$|\\\([\s\S]*?\\\)|\*\*[^*]+\*\*|\\(?:text(?:rm|bf|it|sf|tt|normal)?|emph)\*?\{[^{}]*\})/g;
  // 旧识别链把图片误包成 `$![](path)$`：公式定界符会抢在 Markdown 图片前匹配，
  // 图片只能按公式源码原样露出。渲染前先剥掉这层定界符，源码一字不动。
var IMAGE_MATH_RE = /\$[ \t]*(!\[[^\]]*\]\([^)]*\))[ \t]*\$/g; function unwrapImageMath(text) { return String(text == null ? "" : text).replace(IMAGE_MATH_RE, "$1"); }
  // 行内公式与相邻文字/字母/数字之间始终留 0.3em 间距（2026-12-19 口径）：
  // 不管源码里 $ 两侧有没有空格，渲染结果统一都留间距；源码空格只在渲染副本里
  // 吃掉，绝不回写 item.source：
  //   · 相邻字符是汉字/英文字母/数字/希腊字母 —— 挂 .ed-math-gap-l / .ed-math-gap-r（0.3em）；
  //   · 公式后紧跟中文/英文标点（，。、；：！？等）—— 挂 .ed-math-gap-p（0.15em，略收一点，
  //     避免公式框与标点墨迹贴死；只在渲染副本上加留白，源码与入库数据一字不动）；
  //   · 行首行尾或公式前是标点 —— 不挂；
  //   · 源码公式两侧的空格/制表符统一去掉，避免「有空格 + 补间距」变成双倍留白。
  // 题干、选项、答案解析、查重对比都走 appendRich，这一处口径全站生效。
var WORD_GAP_RE = /[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaffA-Za-z0-9\u00c0-\u024f\u0370-\u03ff\uff10-\uff19\uff21-\uff3a\uff41-\uff5a]/; function isGapWordChar(char) { return Boolean(char) && WORD_GAP_RE.test(char); } var PUNCT_GAP_RE = /[，。、；：！？,.;:!?）\]】》」』”’]/; function isGapPunctChar(char) { return Boolean(char) && PUNCT_GAP_RE.test(char); } function trimTrailingEdgeSpace(node) { if (!node || node.nodeType !== 3) return; var value = String(node.nodeValue == null ? "" : node.nodeValue); var next = value.replace(/[ \t\u00a0\u3000]+$/, ""); if (next !== value) node.nodeValue = next; } function trimLeadingEdgeSpace(node) { if (!node || node.nodeType !== 3) return; var value = String(node.nodeValue == null ? "" : node.nodeValue); var next = value.replace(/^[ \t\u00a0\u3000]+/, ""); if (next !== value) node.nodeValue = next; } function markMathGaps(parent) { var nodes = Array.prototype.slice.call(parent.childNodes || []); for (var i = 0; i < nodes.length; i++) { var node = nodes[i]; if (!node || node.nodeType !== 1 || !node.classList || !node.classList.contains("ed-math")) continue; if (typeof node.classList.remove === "function") { node.classList.remove("ed-math-gap-l"); node.classList.remove("ed-math-gap-r"); node.classList.remove("ed-math-gap-p"); } var prev = node.previousSibling; if (prev && prev.nodeType === 3) { trimTrailingEdgeSpace(prev); var prevText = String(prev.nodeValue == null ? "" : prev.nodeValue); if (isGapWordChar(prevText.charAt(prevText.length - 1))) { node.classList.add("ed-math-gap-l"); } } var next = node.nextSibling; if (next && next.nodeType === 3) { trimLeadingEdgeSpace(next); var nextText = String(next.nodeValue == null ? "" : next.nodeValue); var nextChar = nextText.charAt(0); if (isGapWordChar(nextChar)) { node.classList.add("ed-math-gap-r"); } else if (isGapPunctChar(nextChar)) { node.classList.add("ed-math-gap-p"); } } } }
  /** 只认底座托管路径与 asset:// 逻辑地址；远程 URL / data: / file: 一律当普通文本。 */
function safeAssetUri(value) { var uri = String(value == null ? "" : value).trim(); if (uri.indexOf("/static/uploads/") === 0) return uri;
    // 中转站里的配图挂在 pending_assets/，审核台看的就是它。
if (uri.indexOf("/static/pending/") === 0) return uri; if (uri.indexOf("/static/icons/") === 0) return uri; if (uri.indexOf("/static/assets/") === 0) return uri; if (uri.indexOf("asset://") === 0 && uri.length > 8) return uri; return ""; }
  /** 图片优先级：tikz_code 渲染出的 tikz_uri 优先，失败或为空回退原图 uri / path。 */
function imageUri(image) { return safeAssetUri(image && image.tikz_uri) || safeAssetUri(image && image.uri) || safeAssetUri(image && image.path); } function appendImageRef(parent, uri, alt, raw) { var path = safeAssetUri(uri); if (!path) {
      // 未落盘 / 相对路径的图片引用只给占位，绝不把 images/xxx.jpg 裸地址漏到界面。
var missing = el("span", "ed-opt-img", "（配图未落盘）"); if (raw) missing.setAttribute("data-ed-raw", String(raw)); parent.appendChild(missing); return; } if (path.indexOf("asset://") === 0) { var logical = el("span", "ed-opt-img", "（配图 " + path.slice(8) + "）"); if (raw) logical.setAttribute("data-ed-raw", String(raw)); parent.appendChild(logical); return; } var img = document.createElement("img"); img.className = "ed-inline-img"; img.setAttribute("alt", alt || "题目配图"); if (raw) img.setAttribute("data-ed-raw", String(raw)); img.setAttribute("contenteditable", "false");
    // 渲染栏单击图片浮出工具条：路径必须随图片节点走，删除/拉黑都按这个地址定位。
img.setAttribute("data-img-uri", path); img.src = path; img.addEventListener("error", function () { if (img.parentNode) { var failed = el("span", "ed-opt-img", "（配图读取失败）"); if (raw) failed.setAttribute("data-ed-raw", String(raw)); img.parentNode.replaceChild(failed, img); } }); parent.appendChild(img); return img; }
  /** 「\fillin 不带答案」是格式宪法：方括号里的内容只当老师留下的提示，绝不当答案渲染。 */
function appendFillin(parent, token) { var hint = /\[([^\]]*)\]$/.exec(token); var span = el("span", "ed-fillin", hint ? hint[1] : ""); span.setAttribute("data-ed-raw", String(token)); span.setAttribute("contenteditable", "false"); parent.appendChild(span); }
  /** 从 start 处读一段平衡 `{...}`；返回 {inner, end}，认不出返回 null。 */
function readBraceGroup(text, start) { var i = start; while (i < text.length && /\s/.test(text.charAt(i))) i += 1; if (text.charAt(i) !== "{") return null; var depth = 0; var begin = i + 1; for (; i < text.length; i += 1) { var ch = text.charAt(i); if (ch === "\\" && i + 1 < text.length) { i += 1; continue; } if (ch === "{") depth += 1; else if (ch === "}") { depth -= 1; if (depth === 0) return { inner: text.slice(begin, i), end: i + 1 }; } } return null; }
  /** 跳过可选的 `[...]` 参数（multirow 的 vpos/bigstruts/vmove）。 */
function skipBracketArg(text, start) { var i = start; while (i < text.length && /\s/.test(text.charAt(i))) i += 1; if (text.charAt(i) !== "[") return i; var close = text.indexOf("]", i + 1); return close >= 0 ? close + 1 : i; }
  /** 单元格 → {text, rowspan, colspan}；识别入库保留的 \multicolumn / \multirow。 */
function parseTableCell(raw) { var text = String(raw == null ? "" : raw).trim(); var rowspan = 1; var colspan = 1; for (;;) { var multi = /^\\multicolumn\b/.exec(text); if (multi) { var countGroup = readBraceGroup(text, multi[0].length); var specGroup = countGroup ? readBraceGroup(text, countGroup.end) : null; var bodyGroup = specGroup ? readBraceGroup(text, specGroup.end) : null; if (bodyGroup) { var span = parseInt(countGroup.inner, 10); if (span > 1) colspan = Math.max(colspan, Math.min(span, 1000)); text = bodyGroup.inner.trim(); continue; } } var row = /^\\multirow\b/.exec(text); if (row) { var afterPos = skipBracketArg(text, row[0].length); var rowsGroup = readBraceGroup(text, afterPos); if (rowsGroup) { var afterWidth = skipBracketArg(text, rowsGroup.end); var widthGroup = readBraceGroup(text, afterWidth); if (widthGroup) { var bodyStart = skipBracketArg(text, widthGroup.end); var spanBody = readBraceGroup(text, bodyStart); if (spanBody) { var spanRows = parseInt(rowsGroup.inner, 10); if (spanRows > 1) rowspan = Math.max(rowspan, Math.min(spanRows, 1000)); text = spanBody.inner.trim(); continue; } } } } break; } return { text: text, rowspan: rowspan, colspan: colspan }; }
  /** tabular 正文 → 行文本；`\\` 只在花括号与公式外当行分隔。 */
function splitTabularRows(body) { var rows = []; var buf = ""; var depth = 0; var inMath = false; var text = String(body == null ? "" : body); for (var i = 0; i < text.length; i += 1) { var ch = text.charAt(i); if (ch === "\\" && i + 1 < text.length) { var nxt = text.charAt(i + 1); if (nxt === "\\" && !inMath && depth === 0) { rows.push(buf); buf = ""; i += 1; continue; } buf += ch + nxt; i += 1; continue; } if (ch === "$") { inMath = !inMath; buf += ch; continue; } if (!inMath) { if (ch === "{") depth += 1; else if (ch === "}") depth = Math.max(0, depth - 1); } buf += ch; } rows.push(buf); return rows; }
  /** 一行 tabular → 单元格原文；`\&` 与花括号/公式里的 `&` 不当列分隔。 */
function splitTabularCells(line) { var cells = []; var buf = ""; var depth = 0; var inMath = false; var text = String(line == null ? "" : line); for (var i = 0; i < text.length; i += 1) { var ch = text.charAt(i); if (ch === "\\" && i + 1 < text.length) { buf += ch + text.charAt(i + 1); i += 1; continue; } if (ch === "$") { inMath = !inMath; buf += ch; continue; } if (!inMath) { if (ch === "{") depth += 1; else if (ch === "}") depth = Math.max(0, depth - 1); else if (ch === "&" && depth === 0) { cells.push(buf.trim()); buf = ""; continue; } } buf += ch; } cells.push(buf.trim()); return cells; }
  /** tabular 正文 → 行×单元格（含 rowspan/colspan）；`\\hline` 是装饰。 */
function parseTabular(body) { var rows = []; splitTabularRows(body).forEach(function (raw) { var line = String(raw).replace(/\\hline/g, "") .replace(/\\cline\{[^}]*\}/g, "").trim(); if (!line) return; var cells = splitTabularCells(line).map(parseTableCell); if (cells.length) rows.push(cells); }); return rows; }
  /** 单元格文本先还原入库时为防列分隔而转义的 `\&`，再走富文本。 */
function tableNode(rows) { var table = el("table", "ed-table"); table.setAttribute("contenteditable", "false");
    // LaTeX tabular 没有表头语义：首行也是数据行（x / 1 / 2 …），全部用 td，
    // 不能把首行自动画成 th 加粗。
rows.forEach(function (cells) { var tr = document.createElement("tr"); cells.forEach(function (cellInfo) { var cell = document.createElement("td"); var record = cellInfo && typeof cellInfo === "object" ? cellInfo : { text: cellInfo, rowspan: 1, colspan: 1 }; var rowspan = Number(record.rowspan) > 1 ? Math.min(1000, Math.floor(Number(record.rowspan))) : 1; var colspan = Number(record.colspan) > 1 ? Math.min(1000, Math.floor(Number(record.colspan))) : 1; if (rowspan > 1) cell.setAttribute("rowspan", String(rowspan)); if (colspan > 1) cell.setAttribute("colspan", String(colspan));
        // 居中：CSS 已有同口径，这里再写内联样式，旧样式缓存下也不会左对齐。
if (cell.style) { cell.style.textAlign = "center"; cell.style.verticalAlign = "middle"; } appendRich(cell, String(record.text == null ? "" : record.text) .replace(/\\&/g, "&")); tr.appendChild(cell); }); table.appendChild(tr); }); return table; } function tableFromBody(body) { var rows = parseTabular(body); return rows.length ? tableNode(rows) : null; }
  /** 一行里可能夹着表格占位符：文字段走 appendRich，表格原位画成 table。 */
function appendLine(parent, line, tables) { var last = 0; var match; TABLE_MARK_RE.lastIndex = 0; while ((match = TABLE_MARK_RE.exec(line)) !== null) { if (match.index > last) appendRich(parent, line.slice(last, match.index)); var entry = tables[Number(match[1])]; var table = tableFromBody(entry && entry.body != null ? entry.body : (entry || "")); if (table) { if (entry && entry.raw != null) table.setAttribute("data-ed-raw", String(entry.raw)); parent.appendChild(table); } else appendRich(parent, match[0]); last = TABLE_MARK_RE.lastIndex; } if (last < line.length) appendRich(parent, line.slice(last)); } function appendRich(parent, text) { var source = flattenDisplayMath(unwrapImageMath(text == null ? "" : text)); var last = 0; var match;
    // 每次调用用一份新的正则：表格单元格/加粗会递归 appendRich，
    // 共用一份 /g 正则会被内层 exec 重置 lastIndex，外层就会从头再扫。
var pattern = new RegExp(INLINE_RE.source, "g"); while ((match = pattern.exec(source)) !== null) { if (match.index > last) parent.appendChild(document.createTextNode(source.slice(last, match.index))); var token = match[0]; if (token.indexOf("\\begin{tabular}") === 0) {
        // 剥掉 `\begin{tabular}{列定义}`，只把表体交给 tableFromBody；
        // 否则 `{|c|c|}` 会粘在首格文字前面（选项正文曾经就是这个毛病）。
var tableMatch = TABLE_TOKEN_RE.exec(token); var table = tableMatch ? tableFromBody(tableMatch[1]) : null; if (table) { table.setAttribute("data-ed-raw", token); parent.appendChild(table); } else parent.appendChild(document.createTextNode(token)); } else if (token.slice(0, 7) === "\\fillin") { appendFillin(parent, token); } else if (token.slice(0, 6) === "\\paren") { parent.appendChild(mathNode(token, false, token)); } else if (token.slice(0, 2) === "![") { var markdown = /^!\[([^\]]*)\]\(([^)]*)\)$/.exec(token); appendImageRef(parent, markdown ? markdown[2] : "", markdown ? markdown[1] : "", token); } else if (token.slice(0, 2) === "$$" && token.slice(-2) === "$$") { parent.appendChild(mathNode(token.slice(2, -2), true, token)); } else if (token.slice(0, 2) === "\\[" && token.slice(-2) === "\\]") { parent.appendChild(mathNode(token.slice(2, -2), true, token)); } else if (token.slice(0, 2) === "\\(" && token.slice(-2) === "\\)") { parent.appendChild(mathNode(token.slice(2, -2), false, token)); } else if (token.charAt(0) === "$" && token.charAt(token.length - 1) === "$") { parent.appendChild(mathNode(token.slice(1, -1), false, token)); } else if (token.slice(0, 2) === "**" && token.slice(-2) === "**") { var strong = el("strong"); appendRich(strong, token.slice(2, -2)); parent.appendChild(strong); } else if (/^\\(?:text(?:rm|bf|it|sf|tt|normal)?|emph)\*?\{/.test(token)) { var textCmd = /^\\([A-Za-z]+)\*?\{([\s\S]*)\}$/.exec(token); if (textCmd) { if (textCmd[1] === "textbf") { var strongText = el("strong"); appendRich(strongText, textCmd[2]); parent.appendChild(strongText); } else { parent.appendChild(document.createTextNode(textCmd[2])); } } else { parent.appendChild(document.createTextNode(token)); } } else { parent.appendChild(document.createTextNode(token)); } last = match.index + token.length; } if (last < source.length) parent.appendChild(document.createTextNode(source.slice(last))); markMathGaps(parent); }
  /**
   * 小问起块：只认**行首**的 (1) （1） 一、 (一) ⑴ 1.——「如（1）所示」这种行内括号绝不切。
   * 数字 1–2 位；中文数字一–十也认。题干、解析与查重对比共用这一份口径，别处不许再写第二条。
   */
// 题头数学包裹的罗马小问：$(i)$ / $(ii)$ …、$(\mathrm{I})$ 正体大写、$(\mathrm{i})$ 正体小写。
  // 公式在渲染时整段跳过，但整行就是这个公式时仍是小问标头，需要在这里白名单放行。
var MATH_ROMAN_SRC = "\\$[ \\t]*[（(][ \\t]*(?:\\\\(?:mathrm|text|mathbf|operatorname)[ \\t]*\\{[ \\t]*)?(?:viii|vii|iii|ii|ix|iv|vi|v|i|x|VIII|VII|III|II|IX|IV|VI|V|I|X)[ \\t]*\\}?[ \\t]*[）)][ \\t]*\\$";
var SUBITEM_RE = new RegExp("^(?:\\([0-9]{1,2}\\)|（[0-9]{1,2}）|\\([一二三四五六七八九十]{1,2}\\)|（[一二三四五六七八九十]{1,2}）|[\\u2474-\\u2487]|[0-9]{1,2}\\.|[一二三四五六七八九十]{1,2}[.、]|" + MATH_ROMAN_SRC + ")");
  // 二级小问：行首圈数字（①-⑳、⓫-⓾、❶-❿、➀-➓ 等）。只认行首，
  // 句中「见①」和公式里的圈号都不碰；缩进比一级小问再多两个字符。
var SUBITEM2_RE = /^[\u2460-\u2473\u24EB-\u24FE\u2776-\u2793]/;
  // 内联小问标记：全角「（1）」/半角「(1)」/「（一）」，1–2 位数字或中文数字
  // （与 SUBITEM_RE 同一族但用于句中）。
var INLINE_SUBITEM_RE = /[（(](?:[0-9]{1,2}|[一二三四五六七八九十]{1,2})[）)]/g; var INLINE_ROMAN_SUBITEM_RE = new RegExp(MATH_ROMAN_SRC, "g");
  // 公式整段跳过：$…$、$$…$$、\(…\)、\[…\]、\left…\right、\paren。
  // 括号里的数字若在这些范围里，一律不当小问切（$(1)$、\left(2\right) 等）。
var SUBITEM_FENCE_RE = /\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$[^$\n]*?\$|\\left[\s\S]*?\\right|\\paren\*?(?:\[[^\]]*\])?/g;
  // 句末标点：只有这些后面的小问标记才允许断行。
var SUBITEM_BREAK_AFTER = "。；;！？!?"; var SUBITEM_SPACES = " \t\u3000";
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
function splitInlineSubitems(text, answerMode) { var source = String(text == null ? "" : text); if (!source) return [source]; var mask = []; var fences = []; var fence; SUBITEM_FENCE_RE.lastIndex = 0; while ((fence = SUBITEM_FENCE_RE.exec(source)) !== null) { fences.push({ start: fence.index, end: fence.index + fence[0].length }); for (var k = fence.index; k < fence.index + fence[0].length; k += 1) mask[k] = true; if (SUBITEM_FENCE_RE.lastIndex === fence.index) SUBITEM_FENCE_RE.lastIndex += 1; } var cuts = []; var match; function addCut(at, end) { if (!at) return; if (cuts.indexOf(at) >= 0) return; var head = source.slice(0, at).replace(/[ \t\u3000]+$/, ""); var before = head.charAt(head.length - 1); if (before === "\n") return; // 已经另起一行，不重复切
var boundary = SUBITEM_BREAK_AFTER.indexOf(before) >= 0 || /(?:答案为|答案)[：:]\s*$/.test(head) || (answerMode && SUBITEM_SPACES.indexOf(source.charAt(at - 1)) >= 0); if (!boundary) return; var after = end; while (after < source.length && SUBITEM_SPACES.indexOf(source.charAt(after)) >= 0) after += 1; if (source.charAt(after) === "式") return; // 「（1）式」是引用，不是小问
cuts.push(at); } INLINE_SUBITEM_RE.lastIndex = 0; while ((match = INLINE_SUBITEM_RE.exec(source)) !== null) { var at = match.index; if (INLINE_SUBITEM_RE.lastIndex === at) INLINE_SUBITEM_RE.lastIndex += 1; if (at === 0 || mask[at]) continue; addCut(at, at + match[0].length); } INLINE_ROMAN_SUBITEM_RE.lastIndex = 0; while ((match = INLINE_ROMAN_SUBITEM_RE.exec(source)) !== null) { var romanAt = match.index; if (INLINE_ROMAN_SUBITEM_RE.lastIndex === romanAt) INLINE_ROMAN_SUBITEM_RE.lastIndex += 1; var romanEnd = romanAt + match[0].length; var wholeFence = false; for (var fi = 0; fi < fences.length; fi += 1) { if (fences[fi].start === romanAt && fences[fi].end === romanEnd) { wholeFence = true; break; } } if (!wholeFence) continue; addCut(romanAt, romanEnd); } if (!cuts.length) return [source]; cuts.sort(function (a, b) { return a - b; }); var parts = []; var start = 0; cuts.forEach(function (index) { if (index > start) { parts.push(source.slice(start, index)); start = index; } }); parts.push(source.slice(start)); return parts.filter(function (part) { return String(part).trim(); }); }
  /**
   * 禁止 ``$$...$$`` 双美元包裹：块公式一律折成行内 ``$...$``，跨行块内换行折成空格；
   * 紧邻的两个块公式之间只剩空白时用单个空格接起来，不再各自独占一行。
   * 只作用于送渲染的副本，渲染结果不再出现 .ed-math-block 形式的双美元独行公式。
   */
var DISPLAY_MATH_FLAT_RE = /\$\$([\s\S]*?)\$\$/g; function flattenDisplayMath(text) { var source = String(text == null ? "" : text); if (source.indexOf("$$") < 0) return source; var pattern = new RegExp(DISPLAY_MATH_FLAT_RE.source, "g"); var out = ""; var last = 0; var previousEnd = -1; var match; while ((match = pattern.exec(source)) !== null) { var gap = source.slice(last, match.index); if (previousEnd >= 0 && /^\s*$/.test(gap)) gap = " "; var inner = String(match[1] || "").replace(/\s*\n\s*/g, " ").trim(); out += gap; if (inner) { out += "$" + inner + "$"; previousEnd = pattern.lastIndex; } last = pattern.lastIndex; } var result = out + source.slice(last); if (result.indexOf("$$") >= 0) { result = result.replace(/(\$[^$\n]+\$)\$(?=[^$\n]*\$)/g, "$1 $"); } if (result.indexOf("$$") >= 0) { result = result.replace(/\$\$(?=[^$\n]+\$)/g, "$"); } if (result.indexOf("$$") >= 0) result = result.replace(/\$\$/g, "$ $"); return result; }
  /**
   * 行内夹在句子里的 ``$$…$$``：按行内公式渲染，不把一句话拆成块公式 + 碎片行。
   * 只改送渲染的副本，绝不回写源码；独占一行的 ``$$…$$``（含跨行块）仍走块公式。
   */
function inlineDisplayMath(text) { return String(text == null ? "" : text).replace(/\$\$([\s\S]*?)\$\$/g, function (whole, inner, offset, all) { if (/\n/.test(inner)) return whole; var lineStart = all.lastIndexOf("\n", offset) + 1; var lineEnd = all.indexOf("\n", offset + whole.length); if (lineEnd < 0) lineEnd = all.length; var before = all.slice(lineStart, offset); var after = all.slice(offset + whole.length, lineEnd); if (!before.trim() && !after.trim()) return whole; return "$" + inner + "$"; }); }
  /**
   * 把文本按独立公式切成「文字段 / 公式段」；文字段再按换行切块。
   * 小问序号起头的那一块单独成块：一级挂 .ed-subitem（首行 0.5em），
   * 行首圈数字的二级小问挂 .ed-subitem2（首行 0.5em + 2em）；续行都不缩。
   * 题干（ui_columns）与查重对比（ui_dup）都走这一个函数：分段口径只有一份。
   */
function appendBody(parent, text) { var source = flattenDisplayMath(text).trim(); if (!source) return;
    // 表格先整段抽出来换成占位符：display 公式切分与逐行切块都不许切进表格内部。
var tables = []; TABLE_RE.lastIndex = 0; source = source.replace(TABLE_RE, function (whole, body) { tables.push({ body: body, raw: whole }); return "\u0000TAB" + (tables.length - 1) + "\u0000"; }); source = inlineDisplayMath(source); var displayRe = /(\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\])/g; var segments = source.split(displayRe); segments.forEach(function (segment, index) { if (!segment) return; if (index % 2 === 1) { parent.appendChild(mathNode(segment.slice(2, -2), true, segment)); return; } segment.split(/\r?\n/).forEach(function (line) { var clean = line.trim(); if (!clean) return;
        // 独占一行的表格直接挂在正文容器下：<table> 不能包在 <p> 里。
var only = /^\u0000TAB(\d+)\u0000$/.exec(clean); if (only) { var tableEntry = tables[Number(only[1])]; var table = tableFromBody(tableEntry && tableEntry.body != null ? tableEntry.body : ""); if (table) { if (tableEntry && tableEntry.raw != null) table.setAttribute("data-ed-raw", String(tableEntry.raw)); parent.appendChild(table); } return; } var imageOnly = /^(?:!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>|@@JZOIMG\d+@@)$/i.test(clean); var p = el("p", imageOnly ? "ed-line ed-figure-line" : "ed-line"); if (SUBITEM_RE.test(clean)) p.className += " ed-subitem"; else if (SUBITEM2_RE.test(clean)) p.className += " ed-subitem2"; appendLine(p, clean, tables); parent.appendChild(p); }); }); } return { INLINE_RE: INLINE_RE, appendBody: appendBody, appendFillin: appendFillin, appendImageRef: appendImageRef, appendRich: appendRich, clampValue: clampValue, el: el,
      // 计数是模块私有的可变标量：外面只能通过这两个口子看与清。
mathCount: function () { return mathCount; }, resetMathCount: function () { mathCount = 0; }, mathNode: mathNode, layoutMath: layoutMath, splitInlineMath: splitInlineMath, parseTabular: parseTabular, repairTex: repairTex, flattenDisplayMath: flattenDisplayMath, safeAssetUri: safeAssetUri, imageUri: imageUri, splitInlineSubitems: splitInlineSubitems, tableNode: tableNode, }; } global.JzoEditorRich = { create: create }; })(window);
