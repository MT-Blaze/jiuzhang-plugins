/**
 * split_board_dom.js —— 切题画板的骨架 DOM：遮罩、纸带页、总框层。
 *
 * 只造节点不记状态。跨页框选的前提在这里：所有页只是纸带上的竖段，
 * 所有框统一挂到覆盖整条纸带的 .ed-sb-layer，没有任何单页图层去裁剪它们。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];

    function buildShell(pages) {
      var mask = el("div", "ed-sb-mask");
      mask.id = "edSbMask";
      var board = el("div", "ed-sb-board");
      board.id = "edSbBoard";
      board.setAttribute("role", "dialog");
      board.setAttribute("aria-modal", "true");
      board.setAttribute("aria-labelledby", "edSbTitle");
      board.tabIndex = -1;

      var head = el("header", "ed-sb-head");
      var title = el("h2", "ed-sb-title", "重新切题");
      title.id = "edSbTitle";
      title.title = "按住此处拖动整卷（可拖到浏览器窗口任意位置）";
      // 缩放控件收在一只胶囊里：− / 当前比例 / ＋，与关闭按钮并排悬浮在纸面右上。
      var zoombox = el("div", "ed-sb-zoombox");
      var zoomOut = el("button", "ed-sb-zoom-btn", "−");
      zoomOut.type = "button";
      zoomOut.title = "缩小原卷（也可 Ctrl+滚轮）";
      zoomOut.setAttribute("aria-label", "缩小原卷");
      var zoom = el("span", "ed-sb-zoom", "100%");
      zoom.title = "Ctrl+滚轮可缩放";
      var zoomIn = el("button", "ed-sb-zoom-btn", "+");
      zoomIn.type = "button";
      zoomIn.title = "放大原卷（也可 Ctrl+滚轮）";
      zoomIn.setAttribute("aria-label", "放大原卷");
      zoombox.appendChild(zoomOut);
      zoombox.appendChild(zoom);
      zoombox.appendChild(zoomIn);
      var closeBtn = el("button", "ed-sb-close", "×");
      closeBtn.type = "button";
      closeBtn.title = "放弃修改并关闭（Esc）";
      closeBtn.setAttribute("aria-label", "放弃修改并关闭");
      head.appendChild(title);
      head.appendChild(el("span", "ed-sb-head-note", pages.length + " 页原卷"));
      head.appendChild(zoombox);
      head.appendChild(closeBtn);
      var scroll = el("div", "ed-sb-scroll");
      scroll.id = "edSbScroll";
      scroll.tabIndex = 0;
      scroll.setAttribute("aria-label", "原卷长图：滚轮滚动，Ctrl+滚轮缩放");
      var pagesEl = el("div", "ed-sb-pages");
      pagesEl.id = "edSbPages";
      scroll.appendChild(pagesEl);

      var foot = el("footer", "ed-sb-foot");
      var count = el("p", "ed-sb-count", "没有改动");
      var actions = el("div", "ed-sb-actions");
      var cancel = el("button", "ed-sb-cancel", "放弃");
      cancel.type = "button";
      cancel.title = "放弃本次所有改动（Esc）";
      var ok = el("button", "ed-sb-ok", "⏎ 确认切分");
      ok.type = "button";
      ok.setAttribute("aria-label", "确认切分并提交");
      actions.appendChild(cancel);
      actions.appendChild(ok);
      foot.appendChild(el("p", "ed-sb-hint",
        "拖标题移板 · 拖上/下边调高度 · 空白处拉框（可跨页） · 拖框移动 · 角上缩放 · Delete 删框 · Ctrl+滚轮缩放"));
      foot.appendChild(count);
      foot.appendChild(actions);
      // 上/下边缘高度手柄：宽度由缩放内容撑开，只给纵向改高度。
      var resizeTop = el("div", "ed-sb-resize ed-sb-resize-top");
      resizeTop.setAttribute("data-resize", "top");
      resizeTop.setAttribute("role", "separator");
      resizeTop.setAttribute("aria-orientation", "horizontal");
      resizeTop.setAttribute("aria-label", "拖动上边缘调整浮层高度");
      resizeTop.title = "拖动上边缘调整高度";
      var resizeBottom = el("div", "ed-sb-resize ed-sb-resize-bottom");
      resizeBottom.setAttribute("data-resize", "bottom");
      resizeBottom.setAttribute("role", "separator");
      resizeBottom.setAttribute("aria-orientation", "horizontal");
      resizeBottom.setAttribute("aria-label", "拖动下边缘调整浮层高度");
      resizeBottom.title = "拖动下边缘调整高度";
      board.appendChild(head);
      board.appendChild(scroll);
      board.appendChild(foot);
      board.appendChild(resizeTop);
      board.appendChild(resizeBottom);
      mask.appendChild(board);
      return {
        mask: mask, board: board, head: head, scroll: scroll, pagesEl: pagesEl,
        title: title,
        zoombox: zoombox, zoom: zoom, zoomOut: zoomOut, zoomIn: zoomIn,
        close: closeBtn, cancel: cancel, ok: ok, count: count, layer: null,
        resizeTop: resizeTop, resizeBottom: resizeBottom
      };
    }

    /** 每页只负责撑出自己那段高度；框层之后统一铺满整条纸带。 */
    function buildPages(shell, pages) {
      var out = [];
      pages.forEach(function (page, index) {
        var pageRec = {
          index: index, page: page, pageNo: Number(page.page) || index + 1,
          width: Number(page.width), height: Number(page.height)
        };
        pageRec.wrap = el("div", "ed-sb-page");
        pageRec.wrap.setAttribute("data-page", String(pageRec.pageNo));
        pageRec.wrap.setAttribute("data-page-index", String(index));
        pageRec.wrap.style.aspectRatio = pageRec.width + " / " + pageRec.height;
        pageRec.img = el("img", "ed-sb-img");
        pageRec.img.src = String(page.uri || "");
        pageRec.img.alt = "原卷第 " + pageRec.pageNo + " 页";
        pageRec.img.draggable = false;
        pageRec.wrap.appendChild(pageRec.img);
        // 页码徽标：原图栏下架后，整卷浏览仍要认得出这是第几页。
        var pageNoBadge = el("span", "ed-sb-page-no", "第 " + pageRec.pageNo + " 页");
        pageNoBadge.setAttribute("aria-hidden", "true");
        pageRec.wrap.appendChild(pageNoBadge);
        shell.pagesEl.appendChild(pageRec.wrap);
        out.push(pageRec);
      });
      var layer = el("div", "ed-sb-layer");
      layer.id = "edSbLayer";
      shell.pagesEl.appendChild(layer);
      shell.layer = layer;
      return out;
    }

    function boxTag(rec) {
      if (rec.isNew) return rec.crossPage ? "跨页待切" : "待切";
      if (rec.pending_id) return rec.crossPage ? "跨页题" : "已入池";
      return "仅坐标";
    }

    function buildBox(shell, rec, onRemove) {
      var box = el("div", "ed-sb-box");
      box.setAttribute("data-no", String(rec.no || ""));
      box.setAttribute("data-pending", rec.pending_id ? "on" : "off");
      box.setAttribute("data-new", rec.isNew ? "on" : "off");
      box.setAttribute("data-cross", rec.crossPage ? "on" : "off");
      if (rec.isNew) box.classList.add("is-new");
      var chip = el("span", "ed-sb-box-no", rec.isNew ? "新" : String(rec.no || "?"));
      var tag = el("span", "ed-sb-box-tag", boxTag(rec));
      var remove = el("button", "ed-sb-box-x", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", "删除这个框（Delete）");
      remove.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        onRemove(rec);
      });
      box.appendChild(chip);
      box.appendChild(tag);
      box.appendChild(remove);
      HANDLES.forEach(function (key) {
        var handle = el("span", "ed-sb-handle");
        handle.setAttribute("data-handle", key);
        box.appendChild(handle);
      });
      shell.layer.appendChild(box);
      return box;
    }

    return {
      buildBox: buildBox,
      buildPages: buildPages,
      buildShell: buildShell,
      boxTag: boxTag
    };
  }

  global.JzoEditorSplitBoardDom = { create: create };
})(window);
