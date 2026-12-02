/**
 * 源码栏公式高亮：在 textarea 背后铺一层同字体同排版的 ``pre``，
 * 只给 ``$…$`` / ``$$…$$`` / ``\\(…\\)`` / ``\\[…\\]`` 画背景色。
 *
 * textarea 始终在最上层且文字保持不透明——输入、选区、光标、滚动全归它；
 * 覆盖层只画底色，文字透明，不改任何编辑行为。
 */
(function (global) {
  "use strict";

  var AREA_SELECTOR = ".ed-src-area";
  var TOKEN_RE = /\\\[[\s\S]*?\\\]|\$\$[\s\S]*?\$\$|\$[^$\n]*?\$|\\\([\s\S]*?\\\)/g;

  function create(tag, className) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    return node;
  }

  function isBlock(token) {
    return token.slice(0, 2) === "$$" || token.slice(0, 2) === "\\[";
  }

  function paint(pre, text) {
    pre.textContent = "";
    var fragment = document.createDocumentFragment();
    var cursor = 0;
    var match;
    TOKEN_RE.lastIndex = 0;
    while ((match = TOKEN_RE.exec(text)) !== null) {
      // \$5 里的美元是正文，不是公式起点。
      if (match.index > 0 && text.charAt(match.index - 1) === "\\") {
        TOKEN_RE.lastIndex = match.index + 1;
        continue;
      }
      if (match.index > cursor) {
        fragment.appendChild(document.createTextNode(text.slice(cursor, match.index)));
      }
      var span = create("span", isBlock(match[0])
        ? "ed-src-math ed-src-math-block" : "ed-src-math");
      span.textContent = match[0];
      fragment.appendChild(span);
      cursor = match.index + match[0].length;
    }
    if (cursor < text.length) {
      fragment.appendChild(document.createTextNode(text.slice(cursor)));
    }
    pre.appendChild(fragment);
  }

  function refresh(area) {
    if (!area || !area.parentNode) return;
    var pre = area.parentNode.querySelector(".ed-src-highlight");
    if (!pre) return;
    paint(pre, area.value);
    pre.scrollTop = area.scrollTop;
    pre.scrollLeft = area.scrollLeft;
  }

  function mount(area) {
    if (!area || area.closest(".ed-src-wrap")) return;
    var wrap = create("div", "ed-src-wrap");
    var pre = create("pre", "ed-src-highlight");
    pre.setAttribute("aria-hidden", "true");
    area.parentNode.insertBefore(wrap, area);
    wrap.appendChild(pre);
    wrap.appendChild(area);
    paint(pre, area.value);
    area.addEventListener("input", function () { refresh(area); });
    area.addEventListener("scroll", function () { refresh(area); });
  }

  function scan(root) {
    if (!root || !root.querySelectorAll) return;
    if (root.matches && root.matches(AREA_SELECTOR)) mount(root);
    var areas = root.querySelectorAll(AREA_SELECTOR);
    for (var index = 0; index < areas.length; index += 1) mount(areas[index]);
  }

  function boot() {
    scan(document);
    if (!global.MutationObserver) return;
    var observer = new MutationObserver(function (records) {
      records.forEach(function (record) {
        record.addedNodes.forEach(function (node) {
          if (node.nodeType === 1) scan(node);
        });
      });
    });
    observer.observe(document.body, { childList: true, subtree: true });
  }

  global.JzoSrcHighlight = { refresh: refresh, scan: scan };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})(window);
