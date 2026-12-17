/**
 * ui_tex_complete.js —— 源码栏 / 卡片框的 LaTeX 命令自动补全（2026-12-17）。
 *
 * 输入 `\al`、`\be`、`\de` 或公式里的 `al`、`be`、`de` 时，在光标旁弹出候选：
 * `\alpha`（α 阿尔法）、`\beta`（β 贝塔）、`\delta`（δ 德尔塔）等。
 * ↑/↓ 选择，Enter/Tab 接受，Esc 关闭；鼠标点选同样生效。
 * 只替换当前正在输入的 token，其余源码一字不动；接受后派发 input 事件走原有落库链路。
 *
 * 独立模块：删掉本文件、tex_complete.css 与 index.html 的引用及脚本标签即可整块下架。
 */
(function (global) {
  "use strict";

  var FIELD_SELECTOR = "textarea.ed-src-area, textarea.ed-box-area, input.ed-box-area, .ed-math-editor";
  var MAX_ITEMS = 8;
  var USAGE_KEY = "editor:v2:tex_usage";
  var POPUP_CLASS = "tex-ac";
  var MIRROR_CLASS = "tex-ac-mirror";

  // cmd 是补全命令；preview 给眼睛看的符号；names 供中文/拼音检索；insert/caret 供带占位符的模板。
  var COMMANDS = [
    { cmd: "\\alpha", preview: "α", names: "阿尔法 a er fa alpha" },
    { cmd: "\\beta", preview: "β", names: "贝塔 bei ta beta" },
    { cmd: "\\gamma", preview: "γ", names: "伽马 jia ma gamma" },
    { cmd: "\\delta", preview: "δ", names: "德尔塔 de er ta delta" },
    { cmd: "\\epsilon", preview: "ε", names: "艾普西龙 ai pu xi long epsilon" },
    { cmd: "\\varepsilon", preview: "ε", names: "艾普西龙 varepsilon" },
    { cmd: "\\zeta", preview: "ζ", names: "泽塔 ze ta zeta" },
    { cmd: "\\eta", preview: "η", names: "艾塔 ai ta eta" },
    { cmd: "\\theta", preview: "θ", names: "西塔 xi ta theta" },
    { cmd: "\\vartheta", preview: "ϑ", names: "西塔 vartheta" },
    { cmd: "\\iota", preview: "ι", names: "约塔 yue ta iota" },
    { cmd: "\\kappa", preview: "κ", names: "卡帕 ka pa kappa" },
    { cmd: "\\lambda", preview: "λ", names: "兰姆达 lan mu da lambda" },
    { cmd: "\\mu", preview: "μ", names: "缪 miu mu" },
    { cmd: "\\nu", preview: "ν", names: "纽 niu nu" },
    { cmd: "\\xi", preview: "ξ", names: "克西 ke xi xi" },
    { cmd: "\\pi", preview: "π", names: "派 pai pi" },
    { cmd: "\\rho", preview: "ρ", names: "柔 rou rho" },
    { cmd: "\\sigma", preview: "σ", names: "西格玛 xi ge ma sigma" },
    { cmd: "\\tau", preview: "τ", names: "陶 tao tau" },
    { cmd: "\\upsilon", preview: "υ", names: "宇普西龙 yu pu xi long upsilon" },
    { cmd: "\\phi", preview: "φ", names: "斐 fei phi" },
    { cmd: "\\varphi", preview: "φ", names: "斐 varphi" },
    { cmd: "\\chi", preview: "χ", names: "卡伊 ka yi chi" },
    { cmd: "\\psi", preview: "ψ", names: "普西 pu xi psi" },
    { cmd: "\\omega", preview: "ω", names: "欧米伽 ou mi ga omega" },
    { cmd: "\\Gamma", preview: "Γ", names: "伽马 Gamma" },
    { cmd: "\\Delta", preview: "Δ", names: "德尔塔 Delta" },
    { cmd: "\\Theta", preview: "Θ", names: "西塔 Theta" },
    { cmd: "\\Lambda", preview: "Λ", names: "兰姆达 Lambda" },
    { cmd: "\\Pi", preview: "Π", names: "派 Pi" },
    { cmd: "\\Sigma", preview: "Σ", names: "西格玛 Sigma" },
    { cmd: "\\Phi", preview: "Φ", names: "斐 Phi" },
    { cmd: "\\Psi", preview: "Ψ", names: "普西 Psi" },
    { cmd: "\\Omega", preview: "Ω", names: "欧米伽 Omega" },
    { cmd: "\\angle", preview: "∠", names: "角 jiao angle" },
    { cmd: "\\approx", preview: "≈", names: "约等于 yue deng yu approx" },
    { cmd: "\\pm", preview: "±", names: "正负 zheng fu pm" },
    { cmd: "\\mp", preview: "∓", names: "负正 fu zheng mp" },
    { cmd: "\\times", preview: "×", names: "乘 cheng times" },
    { cmd: "\\div", preview: "÷", names: "除 chu div" },
    { cmd: "\\cdot", preview: "·", names: "点乘 dian cheng cdot" },
    { cmd: "\\le", preview: "≤", names: "小于等于 xiao yu deng yu le" },
    { cmd: "\\ge", preview: "≥", names: "大于等于 da yu deng yu ge" },
    { cmd: "\\leqslant", preview: "≤", names: "小于等于 leqslant" },
    { cmd: "\\geqslant", preview: "≥", names: "大于等于 geqslant" },
    { cmd: "\\ne", preview: "≠", names: "不等于 bu deng yu ne" },
    { cmd: "\\lt", preview: "<", names: "小于 xiao yu lt" },
    { cmd: "\\gt", preview: ">", names: "大于 da yu gt" },
    { cmd: "\\in", preview: "∈", names: "属于 shu yu in" },
    { cmd: "\\notin", preview: "∉", names: "不属于 bu shu yu notin" },
    { cmd: "\\subset", preview: "⊂", names: "子集 zi ji subset" },
    { cmd: "\\subseteq", preview: "⊆", names: "子集 zi ji subseteq" },
    { cmd: "\\supset", preview: "⊃", names: "超集 chao ji supset" },
    { cmd: "\\supseteq", preview: "⊇", names: "超集 chao ji supseteq" },
    { cmd: "\\cup", preview: "∪", names: "并集 bing ji cup" },
    { cmd: "\\cap", preview: "∩", names: "交集 jiao ji cap" },
    { cmd: "\\complement", preview: "∁", names: "补集 bu ji complement" },
    { cmd: "\\varnothing", preview: "∅", names: "空集 kong ji varnothing" },
    { cmd: "\\emptyset", preview: "∅", names: "空集 kong ji emptyset" },
    { cmd: "\\infty", preview: "∞", names: "无穷 wu qiong infty" },
    { cmd: "\\forall", preview: "∀", names: "任意 ren yi forall" },
    { cmd: "\\exists", preview: "∃", names: "存在 cun zai exists" },
    { cmd: "\\neg", preview: "¬", names: "否定 fou ding neg" },
    { cmd: "\\land", preview: "∧", names: "且 qie land" },
    { cmd: "\\lor", preview: "∨", names: "或 huo lor" },
    { cmd: "\\to", preview: "→", names: "箭头 jian tou to" },
    { cmd: "\\rightarrow", preview: "→", names: "箭头 jian tou rightarrow" },
    { cmd: "\\Rightarrow", preview: "⇒", names: "推出 tui chu Rightarrow" },
    { cmd: "\\leftrightarrow", preview: "↔", names: "双向箭头 leftrightarrow" },
    { cmd: "\\Leftrightarrow", preview: "⇔", names: "等价 deng jia Leftrightarrow" },
    { cmd: "\\because", preview: "∵", names: "因为 yin wei because" },
    { cmd: "\\therefore", preview: "∴", names: "所以 suo yi therefore" },
    { cmd: "\\triangle", preview: "△", names: "三角形 san jiao xing triangle" },
    { cmd: "\\sim", preview: "∼", names: "相似 xiang si sim" },
    { cmd: "\\cong", preview: "≅", names: "全等 quan deng cong" },
    { cmd: "\\equiv", preview: "≡", names: "恒等 heng deng equiv" },
    { cmd: "\\parallel", preview: "∥", names: "平行 ping xing parallel" },
    { cmd: "\\perp", preview: "⊥", names: "垂直 chui zhi perp" },
    { cmd: "\\mid", preview: "|", names: "整除 zheng chu mid" },
    { cmd: "\\sum", preview: "∑", names: "求和 qiu he sum" },
    { cmd: "\\prod", preview: "∏", names: "连乘 lian cheng prod" },
    { cmd: "\\int", preview: "∫", names: "积分 ji fen int" },
    { cmd: "\\lim", preview: "", names: "极限 ji xian lim" },
    { cmd: "\\log", preview: "", names: "对数 dui shu log" },
    { cmd: "\\ln", preview: "", names: "自然对数 ln" },
    { cmd: "\\lg", preview: "", names: "常用对数 lg" },
    { cmd: "\\sin", preview: "", names: "正弦 zheng xian sin" },
    { cmd: "\\cos", preview: "", names: "余弦 yu xian cos" },
    { cmd: "\\tan", preview: "", names: "正切 zheng qie tan" },
    { cmd: "\\max", preview: "", names: "最大 zui da max" },
    { cmd: "\\min", preview: "", names: "最小 zui xiao min" },
    { cmd: "\\frac", preview: "", names: "分数 fen shu frac", insert: "\\frac{}{}", caret: 6 },
    { cmd: "\\dfrac", preview: "", names: "大分数 fen shu dfrac", insert: "\\dfrac{}{}", caret: 7 },
    { cmd: "\\sqrt", preview: "√", names: "根号 gen hao sqrt", insert: "\\sqrt{}", caret: 6 },
    { cmd: "\\overline", preview: "", names: "上面线 shang mian xian overline", insert: "\\overline{}", caret: 10 },
    { cmd: "\\underline", preview: "", names: "下面线 xia mian xian underline", insert: "\\underline{}", caret: 11 },
    { cmd: "\\vec", preview: "→", names: "向量 xiang liang vec", insert: "\\vec{}", caret: 5 },
    { cmd: "\\hat", preview: "^", names: "帽 mao hat", insert: "\\hat{}", caret: 5 },
    { cmd: "\\bar", preview: "ˉ", names: "横线 heng xian bar", insert: "\\bar{}", caret: 5 },
    { cmd: "\\boxed", preview: "□", names: "框 kuang boxed", insert: "\\boxed{}", caret: 7 },
    { cmd: "\\text", preview: "", names: "文字 wen zi text", insert: "\\text{}", caret: 6 },
    { cmd: "\\mathbf", preview: "", names: "粗体 cu ti mathbf", insert: "\\mathbf{}", caret: 8 },
    { cmd: "\\mathbb", preview: "", names: "数集 shu ji mathbb", insert: "\\mathbb{R}", caret: 9 },
    { cmd: "\\mathrm", preview: "", names: "正体 zheng ti mathrm", insert: "\\mathrm{}", caret: 8 },
    { cmd: "\\left(", preview: "(", names: "左括号 zuo kuo hao left" },
    { cmd: "\\right)", preview: ")", names: "右括号 you kuo hao right" },
    { cmd: "\\left[", preview: "[", names: "左中括号 left" },
    { cmd: "\\right]", preview: "]", names: "右中括号 right" },
    { cmd: "\\left\\{", preview: "{", names: "左花括号 left" },
    { cmd: "\\right\\}", preview: "}", names: "右花括号 right" },
    { cmd: "\\quad", preview: "□", names: "空格 kong ge quad" },
    { cmd: "\\qquad", preview: "□□", names: "双空格 kong ge qquad" },
    { cmd: "\\cdots", preview: "⋯", names: "省略号 sheng lue hao cdots" },
    { cmd: "\\ldots", preview: "…", names: "省略号 sheng lue hao ldots" },
    { cmd: "\\begin{cases}", preview: "{", names: "分段函数 fen duan han shu cases", insert: "\\begin{cases}\n  \n\\end{cases}", caret: 15 },
    { cmd: "\\begin{aligned}", preview: "", names: "对齐 dui qi aligned", insert: "\\begin{aligned}\n  \n\\end{aligned}", caret: 18 }
  ];

  // 使用频次/最近使用记录：常用命令在相同前缀下排到第一项（\delta 用得多，打 \D/\d 就先出它）。
  // 持久化经宿主 draft.save / draft.load（键 editor:v2:tex_usage），插件不碰浏览器本地存储。
  var usageMap = {};
  var usageSeq = 0;
  var usageHostCall = null;
  var usageLoadStarted = false;
  var usageSaveTimer = 0;
  var knownCommands = {};
  COMMANDS.forEach(function (entry) { knownCommands[entry.cmd] = true; });

  function applyStoredUsage(raw) {
    var payload = raw && typeof raw === "object" ? raw : {};
    var items = payload.items && typeof payload.items === "object" ? payload.items : payload;
    if (!items || typeof items !== "object") return;
    Object.keys(items).forEach(function (cmd) {
      if (!knownCommands[cmd]) return;
      var entry = items[cmd] && typeof items[cmd] === "object" ? items[cmd] : {};
      var count = Math.max(0, Number(entry.count) || 0);
      var last = Math.max(0, Number(entry.last) || 0);
      if (!count) return;
      var current = usageMap[cmd];
      if (!current || count > current.count
          || (count === current.count && last > current.last)) {
        usageMap[cmd] = { count: count, last: last };
      }
      if (last > usageSeq) usageSeq = last;
    });
    var savedSeq = Math.max(0, Number(payload.seq) || 0);
    if (savedSeq > usageSeq) usageSeq = savedSeq;
  }

  function flushUsage() {
    if (usageSaveTimer) {
      global.clearTimeout(usageSaveTimer);
      usageSaveTimer = 0;
    }
    if (!usageHostCall) return Promise.resolve(false);
    var payload = { version: 1, seq: usageSeq, items: usageMap };
    try {
      return Promise.resolve(usageHostCall("draft.save", {
        key: USAGE_KEY, value: payload
      })).then(function () { return true; }, function () { return false; });
    } catch (error) {
      return Promise.resolve(false);
    }
  }

  function scheduleUsageSave() {
    if (!usageHostCall) return;
    if (usageSaveTimer) global.clearTimeout(usageSaveTimer);
    usageSaveTimer = global.setTimeout(flushUsage, 300);
  }

  function recordUsage(cmd) {
    var key = String(cmd || "");
    if (!knownCommands[key]) return;
    var entry = usageMap[key] || { count: 0, last: 0 };
    usageSeq = Math.max(usageSeq, Number(entry.last) || 0) + 1;
    usageMap[key] = { count: (Number(entry.count) || 0) + 1, last: usageSeq };
    scheduleUsageSave();
  }

  function resetUsage() {
    usageMap = {};
    usageSeq = 0;
    if (usageSaveTimer) {
      global.clearTimeout(usageSaveTimer);
      usageSaveTimer = 0;
    }
  }

  function configureHost(hostCall) {
    if (typeof hostCall !== "function" || usageHostCall === hostCall) return;
    usageHostCall = hostCall;
    if (usageLoadStarted) return;
    usageLoadStarted = true;
    try {
      Promise.resolve(hostCall("draft.load", { key: USAGE_KEY })).then(function (result) {
        applyStoredUsage(result && result.value);
      }, function () { /* 草稿读不到就用本页内存里的使用顺序 */ });
    } catch (error) { /* 同上：不挡补全 */ }
    if (global.addEventListener) {
      global.addEventListener("pagehide", function () { flushUsage(); });
    }
  }

  function exactCommandFor(query) {
    var q = String(query || "");
    if (!q) return "";
    for (var i = 0; i < COMMANDS.length; i += 1) {
      var bare = COMMANDS[i].cmd.replace(/^\\/, "");
      if (bare === q) return COMMANDS[i].cmd;
    }
    var lower = q.toLowerCase();
    for (var j = 0; j < COMMANDS.length; j += 1) {
      var name = COMMANDS[j].cmd.replace(/^\\/, "");
      if (name.toLowerCase() === lower) return COMMANDS[j].cmd;
    }
    return "";
  }

  function entryScore(entry, query) {
    if (!query) return 1;
    var bare = entry.cmd.replace(/^\\/, "").toLowerCase();
    var full = entry.cmd.toLowerCase();
    var q = String(query).toLowerCase();
    if (bare === q || full === q) return 0;
    // 前缀匹配同分，按 COMMANDS 原顺序排：希腊字母在前，所以 \d 首项是 \delta 而不是 \div。
    if (bare.indexOf(q) === 0) return 10;
    if (full.indexOf(q) === 0) return 11;
    var names = String(entry.names || "").toLowerCase();
    var words = names.split(/\s+/);
    for (var i = 0; i < words.length; i += 1) {
      if (!words[i]) continue;
      if (words[i].indexOf(q) === 0) return 20 + i;
    }
    if (names.indexOf(q) >= 0) return 30 + names.length;
    return -1;
  }

  function isMathPrefix(text) {
    var inline = false;
    var display = false;
    for (var i = 0; i < text.length; i += 1) {
      var ch = text.charAt(i);
      if (ch === "\\") {
        var next = text.charAt(i + 1);
        if (next === "(" || next === ")") inline = !inline;
        else if (next === "[" || next === "]") display = !display;
        i += 1;
        continue;
      }
      if (text.slice(i, i + 2) === "$$") { display = !display; i += 1; continue; }
      if (ch === "$") inline = !inline;
    }
    return inline || display;
  }

  /** 光标前正在输入的 token：`\al` / `\阿尔法` 或公式里的 `al`（长度 ≥2）。 */
  function tokenAt(value, caret, assumeMath) {
    var text = String(value == null ? "" : value);
    var at = typeof caret === "number" ? caret : text.length;
    var before = text.slice(0, at);
    var match = before.match(/(\\[\u4e00-\u9fffA-Za-z]*|[A-Za-z]+)$/);
    if (!match) return null;
    var token = match[1];
    var start = at - token.length;
    if (token.charAt(0) === "\\") {
      return { start: start, end: at, token: token, query: token.slice(1), slash: true };
    }
    if (token.length < 2 || (!assumeMath && !isMathPrefix(before.slice(0, start)))) return null;
    return { start: start, end: at, token: token, query: token, slash: false };
  }

  function listFor(value, caret, assumeMath) {
    var ctx = tokenAt(value, caret, assumeMath);
    if (!ctx) return { ctx: null, items: [] };
    var rows = [];
    for (var i = 0; i < COMMANDS.length; i += 1) {
      var score = entryScore(COMMANDS[i], ctx.query);
      if (score >= 0) rows.push({ item: COMMANDS[i], score: score, order: i });
    }
    rows.sort(function (a, b) {
      if (a.score !== b.score) return a.score - b.score;
      var usedA = usageMap[a.item.cmd] || null;
      var usedB = usageMap[b.item.cmd] || null;
      if (usedA && usedB) {
        if (usedA.count !== usedB.count) return usedB.count - usedA.count;
        if (usedA.last !== usedB.last) return usedB.last - usedA.last;
      } else if (usedA) return -1;
      else if (usedB) return 1;
      return a.order - b.order;
    });
    return { ctx: ctx, items: rows.slice(0, MAX_ITEMS).map(function (row) { return row.item; }) };
  }

  /** 接受补全后替换的文本与光标位置：不在公式环境时自动包一层 `$...$`。 */
  function insertionFor(value, ctx, item, assumeMath) {
    var base = String(item.insert || item.cmd || "");
    var before = String(value == null ? "" : value).slice(0, ctx.start);
    var inside = Boolean(assumeMath) || isMathPrefix(before);
    if (!inside) {
      var wrapped = "$" + base + "$";
      var insideAt = item.caret != null ? 1 + Number(item.caret) : wrapped.length;
      return { text: wrapped, caret: ctx.start + insideAt, wrapped: true };
    }
    var caretAt = item.caret != null ? Number(item.caret) : base.length;
    return { text: base, caret: ctx.start + caretAt, wrapped: false };
  }

  function create(options) {
    var opts = options || {};
    var doc = opts.document || global.document;
    var win = opts.window || global;
    var popup = null;
    var active = null;
    var bound = false;
    var suppressInput = false;
    var lastExact = null;

    function matchesField(target) {
      if (!target || target.nodeType !== 1) return false;
      if (target.matches) {
        try { return target.matches(FIELD_SELECTOR); } catch (error) { /* 走下面的类名判断 */ }
      }
      var cls = (" " + String(target.className || "") + " ");
      if (cls.indexOf(" ed-math-editor ") >= 0) return true;
      return target.tagName === "TEXTAREA" && (cls.indexOf(" ed-src-area ") >= 0
        || cls.indexOf(" ed-box-area ") >= 0)
        || target.tagName === "INPUT" && cls.indexOf(" ed-box-area ") >= 0;
    }

    function isMathEditor(el) {
      if (!el) return false;
      if (el.getAttribute && el.getAttribute("data-math-editor") === "true") return true;
      return (" " + String(el.className || "") + " ").indexOf(" ed-math-editor ") >= 0;
    }

    function close() {
      if (popup && popup.parentNode) popup.parentNode.removeChild(popup);
      popup = null;
      active = null;
    }

    function ensurePopup() {
      if (popup) return popup;
      popup = doc.createElement("div");
      popup.className = POPUP_CLASS;
      popup.setAttribute("role", "listbox");
      popup.setAttribute("aria-label", "LaTeX 命令补全");
      popup.addEventListener("mousedown", function (event) {
        if (event.preventDefault) event.preventDefault(); // 不让 textarea 失焦
      });
      popup.addEventListener("click", function (event) {
        if (!active) return;
        var node = event.target;
        while (node && node !== popup && !(node.getAttribute && node.getAttribute("data-index") != null)) {
          node = node.parentNode;
        }
        if (!node || node === popup) return;
        var index = Number(node.getAttribute("data-index"));
        if (!isNaN(index)) accept(index);
      });
      if (doc.body) doc.body.appendChild(popup);
      return popup;
    }

    function render(items, cursor) {
      var box = ensurePopup();
      box.textContent = "";
      items.forEach(function (item, index) {
        var row = doc.createElement("div");
        row.className = "tex-ac-item" + (index === cursor ? " is-active" : "");
        row.setAttribute("data-index", String(index));
        row.setAttribute("role", "option");
        row.setAttribute("aria-selected", index === cursor ? "true" : "false");
        var cmd = doc.createElement("span");
        cmd.className = "tex-ac-cmd";
        cmd.textContent = item.cmd;
        row.appendChild(cmd);
        if (item.preview) {
          var preview = doc.createElement("span");
          preview.className = "tex-ac-preview";
          preview.textContent = item.preview;
          row.appendChild(preview);
        }
        var hint = doc.createElement("span");
        hint.className = "tex-ac-hint";
        var words = String(item.names || "").split(/\s+/).filter(Boolean);
        var chinese = words.filter(function (word) { return /[\u4e00-\u9fff]/.test(word); });
        hint.textContent = chinese.length ? chinese.join("") : words.slice(0, 1).join("");
        row.appendChild(hint);
        box.appendChild(row);
      });
    }

    function caretPoint(el, pos) {
      var rect = el.getBoundingClientRect ? el.getBoundingClientRect() : { left: 20, top: 20, bottom: 44, width: 200 };
      var fallback = { left: rect.left + 8, top: rect.bottom + 4, bottom: rect.bottom + 4 };
      if (!doc.body || !doc.createElement || !win.getComputedStyle) return fallback;
      var style;
      try { style = win.getComputedStyle(el); } catch (error) { return fallback; }
      if (!style) return fallback;
      var mirror = doc.createElement("div");
      mirror.className = MIRROR_CLASS;
      var keys = ["boxSizing", "width", "height", "overflowX", "overflowY",
        "borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth",
        "paddingTop", "paddingRight", "paddingBottom", "paddingLeft",
        "fontStyle", "fontVariant", "fontWeight", "fontStretch", "fontSize",
        "lineHeight", "fontFamily", "letterSpacing", "wordSpacing", "textAlign",
        "textTransform", "textIndent", "whiteSpace", "wordBreak", "overflowWrap"];
      for (var i = 0; i < keys.length; i += 1) mirror.style[keys[i]] = style[keys[i]];
      mirror.style.position = "fixed";
      mirror.style.left = rect.left + "px";
      mirror.style.top = rect.top + "px";
      mirror.style.width = rect.width + "px";
      mirror.style.height = rect.height + "px";
      mirror.style.visibility = "hidden";
      mirror.style.pointerEvents = "none";
      mirror.style.overflow = "hidden";
      mirror.textContent = String(el.value || "").slice(0, pos);
      var marker = doc.createElement("span");
      marker.textContent = "\u200b";
      mirror.appendChild(marker);
      doc.body.appendChild(mirror);
      mirror.scrollTop = el.scrollTop || 0;
      mirror.scrollLeft = el.scrollLeft || 0;
      var markerRect = marker.getBoundingClientRect ? marker.getBoundingClientRect() : null;
      doc.body.removeChild(mirror);
      if (!markerRect) return fallback;
      return { left: markerRect.left, top: markerRect.bottom, bottom: markerRect.bottom };
    }

    function place(el, pos) {
      if (!popup) return;
      var point = caretPoint(el, pos);
      var width = popup.offsetWidth || 260;
      var height = popup.offsetHeight || 260;
      var viewW = win.innerWidth || 1000;
      var viewH = win.innerHeight || 800;
      var left = Math.max(4, Math.min(point.left, viewW - width - 8));
      var top = point.bottom + 4;
      if (top + height > viewH - 8) top = Math.max(4, (point.top != null ? point.top : point.bottom) - height - 4);
      popup.style.left = Math.round(left) + "px";
      popup.style.top = Math.round(top) + "px";
    }

    function update(el) {
      if (!matchesField(el) || !el.value) { close(); return; }
      var start = el.selectionStart;
      var end = el.selectionEnd;
      if (typeof start !== "number" || start !== end) { close(); return; }
      var mathEditor = isMathEditor(el);
      var found = listFor(el.value, start, mathEditor);
      if (!found.ctx || !found.items.length) {
        if (lastExact && lastExact.el === el) lastExact = null;
        close();
        return;
      }
      // 老师自己把命令打全（不点候选直接空格/继续）也计入使用顺序。
      var exact = exactCommandFor(found.ctx.query);
      if (exact) {
        var exactKey = found.ctx.start + ":" + found.ctx.token + ":" + el.value.length;
        if (!lastExact || lastExact.el !== el || lastExact.key !== exactKey) {
          recordUsage(exact);
          lastExact = { el: el, key: exactKey, cmd: exact };
        }
      } else if (lastExact && lastExact.el === el) {
        lastExact = null;
      }
      active = { el: el, ctx: found.ctx, items: found.items, index: 0 };
      render(found.items, 0);
      place(el, start);
    }

    function move(delta) {
      if (!active) return;
      var size = active.items.length;
      active.index = (active.index + delta + size) % size;
      render(active.items, active.index);
      place(active.el, active.el.selectionStart);
    }

    function accept(index) {
      if (!active) return false;
      var el = active.el;
      var ctx = active.ctx;
      var item = active.items[index];
      if (!item) return false;
      var value = String(el.value || "");
      // 完整命令已经由输入过程记过一次的，不重复累计；部分输入接受候选则记这一条。
      var already = exactCommandFor(ctx.query) === item.cmd
        && lastExact && lastExact.el === el && lastExact.cmd === item.cmd;
      if (!already) recordUsage(item.cmd);
      lastExact = null;
      var plan = insertionFor(value, ctx, item, isMathEditor(el));
      var next = value.slice(0, ctx.start) + plan.text + value.slice(ctx.end);
      var pos = plan.caret;
      el.value = next;
      try { if (el.setSelectionRange) el.setSelectionRange(pos, pos); } catch (error) { /* 忽略 */ }
      close();
      suppressInput = true;
      try {
        var event = doc.createEvent ? doc.createEvent("Event") : null;
        if (event) {
          event.initEvent("input", true, true);
          el.dispatchEvent(event);
        } else if (typeof win.Event === "function") {
          el.dispatchEvent(new win.Event("input", { bubbles: true }));
        }
      } catch (error) { /* 输入同步失败时文本仍已替换，老师可继续编辑 */ }
      suppressInput = false;
      return true;
    }

    function onInput(event) {
      if (suppressInput) return;
      var target = event && event.target;
      if (matchesField(target)) update(target);
      else if (active) close();
    }

    function onKeyDown(event) {
      if (!active || !event || event.target !== active.el) return;
      var key = event.key;
      if (key === "ArrowDown" || key === "ArrowUp") {
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
        move(key === "ArrowDown" ? 1 : -1);
        return;
      }
      if (key === "Enter" || key === "Tab") {
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
        if (event.stopImmediatePropagation) event.stopImmediatePropagation();
        accept(active.index);
        return;
      }
      if (key === "Escape") {
        if (event.preventDefault) event.preventDefault();
        if (event.stopPropagation) event.stopPropagation();
        close();
        return;
      }
      if (key === "ArrowLeft" || key === "ArrowRight" || key === "Home" || key === "End") {
        close();
      }
    }

    function onPointer(event) {
      if (!active) return;
      var target = event && event.target;
      if (target === active.el) return;
      if (popup && popup.contains && popup.contains(target)) return;
      close();
    }

    function onScroll() {
      if (active) close();
    }

    function bind() {
      if (bound || !doc || !doc.addEventListener) return;
      bound = true;
      doc.addEventListener("input", onInput);
      doc.addEventListener("keydown", onKeyDown, true);
      doc.addEventListener("mousedown", onPointer, true);
      if (win && win.addEventListener) win.addEventListener("scroll", onScroll, true);
    }

    return {
      bind: bind,
      close: close,
      update: update,
      accept: accept,
      move: move,
      isOpen: function () { return Boolean(active); }
    };
  }

  global.JzoEditorTexComplete = {
    create: create,
    tokenAt: tokenAt,
    listFor: listFor,
    insertionFor: insertionFor,
    recordUsage: recordUsage,
    resetUsage: resetUsage,
    applyStoredUsage: applyStoredUsage,
    configureHost: configureHost,
    flushUsage: flushUsage,
    usageKey: USAGE_KEY,
    COMMANDS: COMMANDS,
    createInstance: function () {
      var instance = create({ document: global.document, window: global });
      instance.bind();
      return instance;
    }
  };

  if (global.document && global.document.readyState !== undefined) {
    if (global.document.readyState === "loading") {
      global.document.addEventListener("DOMContentLoaded", function () {
        if (!global.JzoEditorTexCompleteInstance) {
          global.JzoEditorTexCompleteInstance = global.JzoEditorTexComplete.createInstance();
        }
      });
    } else if (!global.JzoEditorTexCompleteInstance) {
      global.JzoEditorTexCompleteInstance = global.JzoEditorTexComplete.createInstance();
    }
  }
})(window);
