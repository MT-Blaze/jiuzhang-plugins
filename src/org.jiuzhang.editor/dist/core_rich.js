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
  function repairTex(tex) {
    var source = String(tex == null ? "" : tex);
    if (source.indexOf("\\right") < 0) return source;
    return source.replace(HANGING_RIGHT_RE, "\\right.");
  }

  function mathNode(tex, display) {
    var span = el("span", display ? "ed-math-block" : "ed-math");
    var raw = String(tex == null ? "" : tex);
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

  var INLINE_RE = /(\\includegraphics(?:\[[^\]]*\])?\{[^}]*\}|\\fillin(?:\[[^\]]*\])?|\\paren\*?(?:\[[^\]]*\])?|!\[[^\]]*\]\([^)]*\)|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\$[^$\n]*?\$|\\\([\s\S]*?\\\)|\*\*[^*]+\*\*)/g;

  // 行内公式紧贴汉字时补一个显示间距（2026-12-09 用户指认：选项「$-2$或$3$」
  // 渲染成「−2或3」贴死）。只给公式 span 挂类、由 CSS 留白，源码文本一字不动：
  //   · 汉字直接顶在公式左/右侧 —— 挂 .ed-math-gap-l / .ed-math-gap-r（0.3em）；
  //   · 源码里本来就有空格，或公式紧挨着标点（，。、；：等）—— 不挂，免得双倍
  //     留白或把标点推离公式。
  // 题干、选项、答案解析、查重对比都走 appendRich，这一处口径全站生效。
  var CJK_GAP_RE = /[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/;
  function edgeIsCjk(text, atEnd) {
    if (!text) return false;
    return CJK_GAP_RE.test(text.charAt(atEnd ? text.length - 1 : 0));
  }
  function markMathGaps(parent) {
    var nodes = parent.childNodes || [];
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      if (!node || node.nodeType !== 1 || !node.classList ||
          !node.classList.contains("ed-math")) continue;
      var prev = node.previousSibling;
      var next = node.nextSibling;
      if (prev && prev.nodeType === 3 && edgeIsCjk(prev.nodeValue, true)) {
        node.classList.add("ed-math-gap-l");
      }
      if (next && next.nodeType === 3 && edgeIsCjk(next.nodeValue, false)) {
        node.classList.add("ed-math-gap-r");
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
      parent.appendChild(el("span", "ed-opt-img", "（配图未落盘）"));
      return;
    }
    if (path.indexOf("asset://") === 0) {
      parent.appendChild(el("span", "ed-opt-img", "（配图 " + path.slice(8) + "）"));
      return;
    }
    var img = document.createElement("img");
    img.className = "ed-inline-img";
    img.setAttribute("alt", alt || "题目配图");
    // 渲染栏单击图片浮出工具条：路径必须随图片节点走，删除/拉黑都按这个地址定位。
    img.setAttribute("data-img-uri", path);
    img.src = path;
    img.addEventListener("error", function () {
      if (img.parentNode) img.parentNode.replaceChild(el("span", "ed-opt-img", "（配图读取失败）"), img);
    });
    parent.appendChild(img);
    return img;
  }

  /** 「\fillin 不带答案」是格式宪法：方括号里的内容只当老师留下的提示，绝不当答案渲染。 */
  function appendFillin(parent, token) {
    var hint = /\[([^\]]*)\]$/.exec(token);
    parent.appendChild(el("span", "ed-fillin", hint ? hint[1] : ""));
  }

  function appendRich(parent, text) {
    var source = String(text == null ? "" : text);
    var last = 0;
    var match;
    INLINE_RE.lastIndex = 0;
    while ((match = INLINE_RE.exec(source)) !== null) {
      if (match.index > last) parent.appendChild(document.createTextNode(source.slice(last, match.index)));
      var token = match[0];
      if (token.slice(0, 16) === "\\includegraphics") {
        var graphic = /\{([^}]*)\}$/.exec(token);
        appendImageRef(parent, graphic ? graphic[1] : "", "", token);
      } else if (token.slice(0, 7) === "\\fillin") {
        appendFillin(parent, token);
      } else if (token.slice(0, 6) === "\\paren") {
        parent.appendChild(mathNode(token, false));
      } else if (token.slice(0, 2) === "![") {
        var markdown = /^!\[([^\]]*)\]\(([^)]*)\)$/.exec(token);
        appendImageRef(parent, markdown ? markdown[2] : "", markdown ? markdown[1] : "", token);
      } else if (token.slice(0, 2) === "$$" && token.slice(-2) === "$$") {
        parent.appendChild(mathNode(token.slice(2, -2), true));
      } else if (token.slice(0, 2) === "\\[" && token.slice(-2) === "\\]") {
        parent.appendChild(mathNode(token.slice(2, -2), true));
      } else if (token.slice(0, 2) === "\\(" && token.slice(-2) === "\\)") {
        parent.appendChild(mathNode(token.slice(2, -2), false));
      } else if (token.charAt(0) === "$" && token.charAt(token.length - 1) === "$") {
        parent.appendChild(mathNode(token.slice(1, -1), false));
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
   * 小问起块：只认**行首**的 (1) （1） ⑴ 1.——「如（1）所示」这种行内括号绝不切。
   * 题干、解析与查重对比共用这一份口径，别处不许再写第二条。
   */
  var SUBITEM_RE = /^(?:\([0-9]{1,2}\)|（[0-9]{1,2}）|[\u2474-\u2487]|[0-9]{1,2}\.)/;

  // 内联小问标记：全角「（1）」/半角「(1)」，1–2 位数字（与 SUBITEM_RE 同一族但用于句中）。
  var INLINE_SUBITEM_RE = /[（(][0-9]{1,2}[）)]/g;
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
   * 把文本按独立公式切成「文字段 / 公式段」；文字段再按换行切块。
   * 小问序号起头的那一块单独成块，并加 .ed-subitem 让续行悬挂缩进。
   * 题干（ui_columns）与查重对比（ui_dup）都走这一个函数：分段口径只有一份。
   */
  function appendBody(parent, text) {
    var source = String(text == null ? "" : text).trim();
    if (!source) return;
    var displayRe = /(\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\])/g;
    var segments = source.split(displayRe);
    segments.forEach(function (segment, index) {
      if (!segment) return;
      if (index % 2 === 1) {
        parent.appendChild(mathNode(segment.slice(2, -2), true));
        return;
      }
      segment.split(/\r?\n/).forEach(function (line) {
        var clean = line.trim();
        if (!clean) return;
        var p = el("p", "ed-line");
        if (SUBITEM_RE.test(clean)) p.className += " ed-subitem";
        appendRich(p, clean);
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
      repairTex: repairTex,
      safeAssetUri: safeAssetUri,
      imageUri: imageUri,
      splitInlineSubitems: splitInlineSubitems,
    };
  }

  global.JzoEditorRich = { create: create };
})(window);
