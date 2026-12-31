/**
 * 源码栏美元符号着色：在 textarea 背后铺一层同字体同排版的 ``pre``，
 * 源码按纯文本呈现，只把每个 ``$`` 字符画成红色（不再做公式/语法高亮）。
 *
 * textarea 始终在最上层且文字透明，光标由 caret-color 保持可见——输入、选区、
 * 复制粘贴、撤销全归 textarea；覆盖层只负责显示「纯文本 + 红色 $」，不改内容。
 * 输入法合成期间（compositionstart → compositionend）临时隐藏覆盖层、恢复
 * textarea 文本可见，避免合成串透明；合成结束立即切回覆盖层。
 */
(function (global) {
  "use strict";

  var AREA_SELECTOR = ".ed-src-area";

  function create(tag, className) {
    var node = global.document.createElement(tag);
    if (className) node.className = className;
    return node;
  }

  function hasClass(node, name) {
    return Boolean(node && String(node.className || "").split(/\s+/).indexOf(name) >= 0);
  }

  function addClass(node, name) {
    if (!node) return;
    var parts = String(node.className || "").split(/\s+/).filter(Boolean);
    if (parts.indexOf(name) < 0) parts.push(name);
    node.className = parts.join(" ");
  }

  function removeClass(node, name) {
    if (!node) return;
    node.className = String(node.className || "").split(/\s+/)
      .filter(function (part) { return part && part !== name; }).join(" ");
  }

  /** 纯文本 + 每个 $ 单独一颗红 span；其它字符一律文本节点，无语法着色类名。 */
  function paint(pre, text) {
    var doc = global.document;
    var value = String(text == null ? "" : text);
    while (pre.firstChild) pre.removeChild(pre.firstChild);
    var fragment = doc.createDocumentFragment ? doc.createDocumentFragment() : null;
    var host = fragment || pre;
    var parts = value.split("$");
    for (var index = 0; index < parts.length; index += 1) {
      if (parts[index]) host.appendChild(doc.createTextNode(parts[index]));
      if (index < parts.length - 1) {
        var span = create("span", "ed-src-dollar");
        span.textContent = "$";
        host.appendChild(span);
      }
    }
    if (fragment) pre.appendChild(fragment);
  }

  function refresh(area) {
    if (!area || !area.parentNode) return;
    var pre = area.parentNode.querySelector ? area.parentNode.querySelector(".ed-src-highlight") : null;
    if (!pre) return;
    paint(pre, area.value);
    pre.scrollTop = area.scrollTop || 0;
    pre.scrollLeft = area.scrollLeft || 0;
  }

  function alreadyMounted(area) {
    if (area.closest) return Boolean(area.closest(".ed-src-wrap"));
    return hasClass(area.parentNode, "ed-src-wrap");
  }

  function mount(area) {
    if (!area || alreadyMounted(area) || !area.parentNode || !area.parentNode.insertBefore) return;
    var wrap = create("div", "ed-src-wrap");
    var pre = create("pre", "ed-src-highlight");
    pre.setAttribute("aria-hidden", "true");
    area.parentNode.insertBefore(wrap, area);
    wrap.appendChild(pre);
    wrap.appendChild(area);
    paint(pre, area.value);
    // 覆盖层就位后才让 textarea 文字透明，JS 出错时仍保留默认可读文本。
    addClass(wrap, "has-overlay");
    if (area.addEventListener) {
      area.addEventListener("input", function () { refresh(area); });
      area.addEventListener("scroll", function () { refresh(area); });
      area.addEventListener("compositionstart", function () { addClass(wrap, "is-composing"); });
      area.addEventListener("compositionend", function () {
        removeClass(wrap, "is-composing");
        refresh(area);
      });
    }
  }

  function scan(root) {
    if (!root) return;
    if (root.matches && root.matches(AREA_SELECTOR)) mount(root);
    if (!root.querySelectorAll) return;
    var areas = root.querySelectorAll(AREA_SELECTOR);
    for (var index = 0; index < areas.length; index += 1) mount(areas[index]);
  }

  function boot() {
    if (global.document) scan(global.document);
    if (!global.MutationObserver || !global.document || !global.document.body) return;
    var observer = new global.MutationObserver(function (records) {
      records.forEach(function (record) {
        record.addedNodes.forEach(function (node) {
          if (node.nodeType === 1) scan(node);
        });
      });
    });
    observer.observe(global.document.body, { childList: true, subtree: true });
  }

  global.JzoSrcHighlight = { refresh: refresh, scan: scan };
  if (global.document && global.document.readyState === "loading") {
    global.document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})(window);
