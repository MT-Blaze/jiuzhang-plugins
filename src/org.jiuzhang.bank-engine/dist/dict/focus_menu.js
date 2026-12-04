/**
 * 考点树的浮动操作菜单：节点行内 ⋯ 按钮与树空白处右键共用一套。
 *
 * 只负责菜单的创建、定位、关闭（点外部 / Esc / 窗口缩放），
 * 点了哪一项由调用方在 items.run 里决定，本模块不碰数据。
 */
(function () {
  "use strict";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function create() {
    var menu = null;

    function close() {
      if (menu && menu.parentNode) menu.parentNode.removeChild(menu);
      menu = null;
      document.removeEventListener("pointerdown", onOutside, true);
      document.removeEventListener("keydown", onMenuKey, true);
      window.removeEventListener("resize", close);
    }

    function onOutside(event) {
      if (menu && menu.contains(event.target)) return;
      close();
    }

    function onMenuKey(event) {
      if (event.key !== "Escape") return;
      event.preventDefault();
      close();
    }

    /** 弹出菜单：place 传 {x,y} 定位，或 {anchor} 贴按钮下方；菜单自适应视口。 */
    function show(items, place) {
      close();
      menu = el("div", "dc-focus-menu");
      menu.setAttribute("role", "menu");
      menu.setAttribute("aria-label", "考点树操作");
      items.forEach(function (spec) {
        var item = el("button", "dc-focus-menu-item", spec.label);
        item.type = "button";
        item.setAttribute("role", "menuitem");
        item.addEventListener("click", function () {
          close();
          spec.run();
        });
        menu.appendChild(item);
      });
      document.body.appendChild(menu);
      var rect = menu.getBoundingClientRect();
      var left = place.x;
      var top = place.y;
      if (place.anchor) {
        var anchorRect = place.anchor.getBoundingClientRect();
        left = anchorRect.right - rect.width;
        top = anchorRect.bottom + 4;
        if (top + rect.height > window.innerHeight - 8) {
          top = anchorRect.top - rect.height - 4;
        }
      }
      menu.style.left = Math.max(8, Math.min(left, window.innerWidth - rect.width - 8)) + "px";
      menu.style.top = Math.max(8, Math.min(top, window.innerHeight - rect.height - 8)) + "px";
      var first = menu.querySelector(".dc-focus-menu-item");
      if (first) first.focus();
      document.addEventListener("pointerdown", onOutside, true);
      document.addEventListener("keydown", onMenuKey, true);
      window.addEventListener("resize", close);
    }

    return { show: show, close: close };
  }

  window.DcFocusMenu = { create: create };
})();
