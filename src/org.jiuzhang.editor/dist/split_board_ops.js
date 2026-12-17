/**
 * split_board_ops.js —— 切题画板的「框操作 + 落库」从 ui_split_board.js 拆出的兄弟模块
 * （PLUGIN_SPEC §2.8.1：单文件不超 1000 行）。必须排在 ui_split_board.js 之前加载。
 */
(function (global) {
  "use strict";

  function create(ctx) {
    var state = ctx.state;
    var geom = ctx.geom;
    var boardDom = ctx.boardDom;
    var round1 = ctx.round1;
    var clamp = ctx.clamp;
    var copyRegion = ctx.copyRegion;
    var copyRect = ctx.copyRect;
    var itemOf = ctx.itemOf;
    var hostCall = ctx.hostCall;
    var dock = ctx.dock;
    var dockWarn = ctx.dockWarn;
    var errorDetail = ctx.errorDetail;
    var toast = ctx.toast;
    var renderAll = ctx.renderAll;
    var refreshBatches = ctx.refreshBatches;
    var splitPageRegion = ctx.splitPageRegion;
    var updatePageRegion = ctx.updatePageRegion;
    var splitSpanRegion = ctx.splitSpanRegion;
    var updateSpanRegion = ctx.updateSpanRegion;
    var close = ctx.close;

    /**
     * 首帧防闪：画板先以 visibility:hidden 挂进 DOM 完成量宽与布局，
     * 等所有页图解码完（最多等 700ms，坏图也不卡死）再一次性亮出来。
     */
    function revealWhenReady(boardSession, extra) {
      var shell = boardSession.shell;
      var nodes = shell.pagesEl.querySelectorAll("img");
      var waits = [];
      if (extra && typeof extra.then === "function") {
        waits.push(extra.then(function () {}, function () {}));
      }
      for (var index = 0; index < nodes.length; index += 1) {
        (function (img) {
          if (img.decode) {
            waits.push(img.decode().catch(function () { /* 解码失败也继续亮板 */ }));
          } else if (!(img.complete && img.naturalWidth > 0)) {
            waits.push(new Promise(function (resolve) {
              img.addEventListener("load", resolve, { once: true });
              img.addEventListener("error", resolve, { once: true });
            }));
          }
        })(nodes[index]);
      }
      var timeout = new Promise(function (resolve) {
        window.setTimeout(resolve, 700);
      });
      Promise.race([Promise.all(waits), timeout]).then(function () {
        if (ctx.getSession() !== boardSession) return;
        shell.mask.classList.remove("is-loading");
        if (!boardSession.active) return;
        try { shell.board.focus(); } catch (error) { /* 焦点尽力而为 */ }
      });
    }

    // ---------- 框 ----------

    /** 框按「纸带基准像素 × 当前缩放」落位；跨页框就是一条长矩形，没有页缝。 */
    function paintBox(boardSession, rec) {
      var scale = boardSession.scale;
      rec.el.style.left = (rec.rect.x * scale) + "px";
      rec.el.style.top = (rec.rect.y * scale) + "px";
      rec.el.style.width = (rec.rect.w * scale) + "px";
      rec.el.style.height = (rec.rect.h * scale) + "px";
    }

    function addBox(boardSession, rect, meta, isNew) {
      var pieces = geom.piecesOf(rect, boardSession.pages, boardSession.rows,
        boardSession.baseWidth);
      var rec = {
        rect: copyRect(rect),
        pending_id: String((meta && meta.pending_id) || ""),
        no: Number(meta && meta.no) || 0,
        label: String((meta && meta.label) || ""),
        text: String((meta && meta.text) || ""),
        crossPage: pieces.length > 1,
        isNew: Boolean(isNew), modified: Boolean(isNew), deleted: false, el: null
      };
      rec.el = boardDom.buildBox(boardSession.shell, rec, function (target) {
        removeBox(ctx.getSession(), target);
      });
      paintBox(boardSession, rec);
      boardSession.live.push(rec);
      return rec;
    }

    function loadRegions(boardSession) {
      var groups = [], byPending = {};
      var staleCount = 0;
      // 旧题图是否还停在旧框上：自动切出的题图按框裁，图宽高比应与框一致；
      // 老师手工裁的图与跨页拼接图不参与（见 cropIsStale）。
      var sizes = renderedSizes();
      boardSession.pages.forEach(function (pageRec, pageIndex) {
        var regions = Array.isArray(pageRec.page.regions) ? pageRec.page.regions : [];
        regions.forEach(function (region) {
          var copy = copyRegion(region);
          if (!(copy.w > 0 && copy.h > 0)) return;
          var rect = geom.rectOfRegion(pageIndex, copy, boardSession.pages,
            boardSession.rows, boardSession.baseWidth);
          if (!rect) return;
          if (!copy.pending_id) {
            addBox(boardSession, rect, {
              no: copy.no, label: copy.label, text: copy.text, pending_id: ""
            }, false);
            return;
          }
          // 同一个待审题被跨页拆成几块时，重开画板要还原成一只整框。
          var group = byPending[copy.pending_id];
          if (!group) {
            group = { pending_id: copy.pending_id, pieces: [], no: copy.no,
              label: copy.label, text: copy.text, cross: false };
            byPending[copy.pending_id] = group;
            groups.push(group);
          }
          group.pieces.push({ pageIndex: pageIndex, region: copy });
          if (region.cross_page) group.cross = true;
          if (!group.no && copy.no) group.no = copy.no;
          if (!group.label && copy.label) group.label = copy.label;
          if (!group.text && copy.text) group.text = copy.text;
        });
      });
      groups.forEach(function (group) {
        group.pieces.sort(function (a, b) { return a.pageIndex - b.pageIndex; });
        var rect = geom.rectOfPieces(group.pieces, boardSession.pages,
          boardSession.rows, boardSession.baseWidth);
        if (!rect) return;
        var box = addBox(boardSession, rect, {
          no: group.no, label: group.label, text: group.text,
          pending_id: group.pending_id
        }, false);
        // 旧账自愈：框已入池但题图还是旧框裁的（如老师早先拖过框、当年没绑上题），
        // 开板即标成「微调」，按确认就按最新框重切，不用老师从头再拖一遍。
        if (cropIsStale(itemOf(group.pending_id), group, sizes)) {
          box.modified = true;
          staleCount += 1;
        }
      });
      return staleCount;
    }

    var CROP_ASPECT_TOLERANCE = 0.05;

    function stemImageOf(item) {
      var images = (item && item.question && Array.isArray(item.question.images))
        ? item.question.images : [];
      for (var index = 0; index < images.length; index += 1) {
        var image = images[index];
        if (!image || String(image.role || "") !== "stem") continue;
        var uri = String(image.uri || "");
        if (uri.indexOf("/static/") === 0) return { id: String(image.id || ""), uri: uri };
      }
      return null;
    }

    /** 左/右栏已落地的题图尺寸：按 src 收，没加载完的自然不在表里（宁可不判）。 */
    function renderedSizes() {
      var sizes = {};
      var nodes = document.querySelectorAll("#edRenderBody .ed-q-image img");
      for (var index = 0; index < nodes.length; index += 1) {
        var node = nodes[index];
        var src = String(node.getAttribute("src") || "");
        if (!src || !(node.naturalWidth > 0) || !(node.naturalHeight > 0)) continue;
        sizes[src] = { w: node.naturalWidth, h: node.naturalHeight };
      }
      return sizes;
    }

    function cropIsStale(item, group, sizes) {
      if (!item || group.cross || group.pieces.length !== 1) return false;
      // 跨页题的主图是两段纵拼出来的，天然比页框高：多出来的 _seg 资产就是证据。
      if (Array.isArray(item.assets) && item.assets.length > 1) return false;
      var image = stemImageOf(item);
      // 只认自动切图的原生题图：老师手工裁的（img_crop_）宽高比本来就可以与框不同，
      // 一律不碰，免得一次「确认」把人工选的图盖掉。
      if (!image || !/^img_auto_/.test(image.id)) return false;
      var size = sizes[image.uri];
      if (!size) return false;
      var region = group.pieces[0].region;
      if (!(Number(region.w) > 0 && Number(region.h) > 0)) return false;
      var regionAspect = Number(region.w) / Number(region.h);
      var imageAspect = size.w / size.h;
      return Math.abs(imageAspect / regionAspect - 1) > CROP_ASPECT_TOLERANCE;
    }

    function removeBox(boardSession, rec) {
      if (!boardSession || !rec || rec.deleted) return;
      rec.deleted = true;
      if (rec.el && rec.el.parentNode) rec.el.parentNode.removeChild(rec.el);
      boardSession.live = boardSession.live.filter(function (item) { return item !== rec; });
      if (!rec.isNew) boardSession.removed.push(rec);
      if (boardSession.selected === rec) boardSession.selected = null;
      refreshState(boardSession);
    }

    function selectBox(boardSession, rec) {
      var previous = boardSession.selected;
      if (previous && previous.el) previous.el.classList.remove("is-selected");
      boardSession.selected = rec || null;
      if (rec && rec.el) rec.el.classList.add("is-selected");
    }

    function refreshState(boardSession) {
      var added = 0, adjusted = 0;
      boardSession.live.forEach(function (rec) {
        if (rec.isNew) added += 1;
        else if (rec.modified) adjusted += 1;
      });
      var removed = boardSession.removed.length;
      var shell = boardSession.shell;
      shell.count.textContent = (added || adjusted || removed)
        ? ("新增 " + added + " · 删除 " + removed + " · 微调 " + adjusted)
        : "没有改动";
      shell.count.setAttribute("data-added", String(added));
      shell.count.setAttribute("data-removed", String(removed));
      shell.count.setAttribute("data-adjusted", String(adjusted));
      if (!boardSession.busy) shell.ok.disabled = false;
    }

    function hasChanges(boardSession) {
      if (boardSession.removed.length) return true;
      return boardSession.live.some(function (rec) { return rec.isNew || rec.modified; });
    }
    // ---------- 坐标换算 ----------

    /** 鼠标位置 → 纸带基准坐标；整条纸带只有一个坐标系，无论落在哪一页。 */
    function pointOf(boardSession, clientX, clientY) {
      var rect = boardSession.shell.pagesEl.getBoundingClientRect();
      return geom.point(rect, boardSession.scale, clientX, clientY,
        boardSession.baseWidth, boardSession.stripHeight);
    }

    function recOfNode(node) {
      var active = ctx.getSession();
      if (!active || !node || !node.closest) return null;
      var box = node.closest(".ed-sb-box");
      if (!box) return null;
      for (var index = 0; index < active.live.length; index += 1) {
        if (active.live[index].el === box) return active.live[index];
      }
      return null;
    }

    function setBusy(boardSession, busy, text) {
      boardSession.busy = busy;
      boardSession.shell.board.classList.toggle("is-busy", busy);
      boardSession.shell.ok.disabled = busy;
      boardSession.shell.cancel.disabled = busy;
      boardSession.shell.close.disabled = busy;
      boardSession.shell.zoomIn.disabled = busy;
      boardSession.shell.zoomOut.disabled = busy;
      if (busy && text) boardSession.shell.count.textContent = text;
      if (!busy && !text) refreshState(boardSession);
    }

    // ---------- 落库 ----------

    function pagePieces(boardSession, rec) {
      var out = [];
      geom.piecesOf(rec.rect, boardSession.pages, boardSession.rows,
        boardSession.baseWidth).forEach(function (piece) {
        var pageRec = boardSession.pages[piece.pageIndex];
        var source = state.pageImages[piece.pageIndex] || {};
        out.push({
          pageIndex: piece.pageIndex,
          pageNo: pageRec.pageNo,
          uri: String(source.uri || ""),
          region: {
            no: 0,
            x: round1(piece.region.x),
            y: round1(piece.region.y),
            w: round1(piece.region.w),
            h: round1(piece.region.h),
            label: rec.label,
            text: rec.text
          }
        });
      });
      return out;
    }

    /** 最终页图清单：跨页框按页界线拆块，同一 pending_id 的块仍是同一道题。 */
    function collectPages(boardSession) {
      var source = Array.isArray(state.pageImages) ? state.pageImages : [];
      var buckets = boardSession.pages.map(function () { return []; });
      boardSession.live.forEach(function (rec) {
        if (rec.deleted) return;
        geom.piecesOf(rec.rect, boardSession.pages, boardSession.rows,
          boardSession.baseWidth).forEach(function (piece) {
          var pageRec = boardSession.pages[piece.pageIndex];
          var width = pageRec.width, height = pageRec.height;
          var w = round1(clamp(piece.region.w, 0, width));
          var h = round1(clamp(piece.region.h, 0, height));
          if (w < 4 || h < 4) return;   // 页缝上蹭出来的碎条不值得落库
          var region = {
            no: 0,
            x: round1(clamp(piece.region.x, 0, Math.max(0, width - w))),
            y: round1(clamp(piece.region.y, 0, Math.max(0, height - h))),
            w: w,
            h: h,
            label: rec.label,
            text: rec.text
          };
          if (rec.pending_id) region.pending_id = rec.pending_id;
          buckets[piece.pageIndex].push(region);
        });
      });
      return boardSession.pages.map(function (pageRec, index) {
        var original = source[index] || {};
        var regions = buckets[index];
        regions.sort(function (a, b) {
          return a.y !== b.y ? a.y - b.y : a.x - b.x;
        });
        regions.forEach(function (region, order) { region.no = order + 1; });
        return {
          name: String(original.name || ""), uri: String(original.uri || ""),
          page: Number(original.page) || pageRec.pageNo,
          width: pageRec.width, height: pageRec.height, regions: regions
        };
      });
    }

    function save(boardSession) {
      if (!boardSession || boardSession !== ctx.getSession() || boardSession.busy) return;
      if (!hasChanges(boardSession)) {
        close();
        dock("切题画板没有改动，已关闭。");
        return;
      }
      var added = 0;
      var adjusted = 0;
      boardSession.live.forEach(function (rec) {
        if (rec.isNew) added += 1;
        else if (rec.modified) adjusted += 1;
      });
      var removed = boardSession.removed.length;
      setBusy(boardSession, true, "正在提交…");

      var chain = Promise.resolve();
      // 先补新框：新题一旦建成，后面就算某一步失败，重试也不会重复建题。
      boardSession.live.forEach(function (rec) {
        if (!rec.isNew || rec.pending_id) return;
        chain = chain.then(function () { return createFromBox(boardSession, rec); });
      });
      // 再按新坐标重切已入池的题图。
      boardSession.live.forEach(function (rec) {
        if (rec.isNew || !rec.modified || rec.updated || !rec.pending_id) return;
        chain = chain.then(function () { return updateBox(boardSession, rec); });
      });
      // 最后删题：删除不可逆，放在所有新增/重切之后。
      boardSession.removed.forEach(function (rec) {
        if (rec.deletedOnServer) return;
        var item = itemOf(rec.pending_id);
        if (!item || !item.pendingId) return;
        chain = chain.then(function () {
          return hostCall("pending.delete", { pending_id: item.pendingId })
            .then(function () {
              rec.deletedOnServer = true;
              boardSession.partial = true;
              state.items = state.items.filter(function (entry) { return entry !== item; });
            });
        });
      });

      chain.then(function () {
        var pages = collectPages(boardSession);
        for (var index = 0; index < pages.length; index += 1) {
          if (!pages[index].name) throw new Error("原卷页图缺少文件名，坐标写不回去");
        }
        return hostCall("pending.set_pages", {
          batch_id: String(state.batchId || ""),
          page_images: pages
        }).then(function (result) {
          var saved = (result && Array.isArray(result.page_images)) ? result.page_images : [];
          state.pageImages = saved.length ? saved : pages;
          if (state.active >= state.items.length) {
            state.active = Math.max(0, state.items.length - 1);
          }
          close();
          renderAll();
          refreshBatches();
          dock("切题画板已提交：新增 " + added + " 框、删除 " + removed
            + " 框、微调 " + adjusted + " 框。");
        });
      }).catch(function (error) {
        setBusy(boardSession, false);
        dockWarn("切题画板的改动没存住：" + ((error && error.message) || "未知原因"),
          errorDetail(error));
        toast("切题改动没存住，画板还开着，可以再按一次确认。", "error");
      });
    }

    function createFromBox(boardSession, rec) {
      var pieces = pagePieces(boardSession, rec);
      if (!pieces.length) return Promise.reject(new Error("这个框没有落到任何一页上"));
      var first = pieces[0];
      var page = state.pageImages[first.pageIndex] || {};
      var pseudo = {
        batchId: String(state.batchId || ""), question: {},
        pageImage: { uri: String(page.uri || ""), page: first.pageNo }
      };
      var task = pieces.length > 1
        ? splitSpanRegion(pseudo, pieces)
        : splitPageRegion(pseudo, pieces[0].region, { page: first.pageNo });
      return task.then(function (created) {
        if (!created || !created.pendingId) throw new Error("新框没能生成待审题");
        rec.pending_id = created.pendingId;
        boardSession.partial = true;
        return created;
      });
    }

    function updateBox(boardSession, rec) {
      var item = itemOf(rec.pending_id);
      if (!item) return Promise.resolve();
      var pieces = pagePieces(boardSession, rec);
      if (!pieces.length) return Promise.resolve();
      var task = pieces.length > 1
        ? updateSpanRegion(item, pieces)
        : updatePageRegion(item, pieces[0].region, { page: pieces[0].pageNo });
      return task.then(function () {
        rec.updated = true;
        boardSession.partial = true;
      });
    }


    return {
      addBox: addBox,
      collectPages: collectPages,
      createFromBox: createFromBox,
      cropIsStale: cropIsStale,
      hasChanges: hasChanges,
      loadRegions: loadRegions,
      pagePieces: pagePieces,
      paintBox: paintBox,
      pointOf: pointOf,
      recOfNode: recOfNode,
      refreshState: refreshState,
      removeBox: removeBox,
      revealWhenReady: revealWhenReady,
      save: save,
      selectBox: selectBox,
      setBusy: setBusy,
      stemImageOf: stemImageOf,
      updateBox: updateBox,
    };
  }

  global.JzoEditorSplitBoardOps = { create: create };
})(window);
