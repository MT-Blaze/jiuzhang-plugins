/**
 * ui_origin_viewer_support.js —— 原卷浮窗的纯几何、页图 DOM 与坐标换算。
 * 不碰网络、不碰 AI；只给 ui_origin_viewer.js 提供可测的底层。
 */
(function (global) {
  "use strict";

  var DEFAULT_PAGE_W = 1000;
  var DEFAULT_PAGE_H = 1400;
  var PAGE_GAP = 0;
  var MIN_W = 220;
  var MIN_H = 180;
  var MIN_BOX = 6;
  var MIN_ZOOM = 0.2;
  var MAX_ZOOM = 6;
  var ACTION_LABELS = {
    split: "新增切题",
    split_manual: "手动新增",
    ai_ocr: "AI识题",
    solution_ocr: "截图解析",
    illustration: "添加配图",
    recrop: "重新切图"
  };
  var ACTION_HINTS = {
    split: "在原卷上拖框框住要新增的题目（按住 Ctrl 可再追加一块）：送 AI 识别，或手动新建空题位自己输代码；Esc 取消。",
    split_manual: "在原卷上拖框框住位置（按住 Ctrl 可再追加一块），不送 AI，只新增一个空题位，随后自己手输代码；Esc 取消。",
    ai_ocr: "框住整道题（按住 Ctrl 可再追加一块），双击或点【确认框选】后 AI 识别题干与选项；Esc 取消。",
    solution_ocr: "框住原卷解析区域（按住 Ctrl 可再追加一块），双击或点【确认框选】后回填答案与解析；Esc 取消。",
    illustration: "框住要插入的配图区域（按住 Ctrl 可再截一块拼成一张图），双击或点【确认框选】插入；Esc 取消。",
    recrop: "框住新的配图区域（按住 Ctrl 可再截一块拼成一张图），双击或点【确认框选】原地替换这张配图；Esc 取消。"
  };

  function clamp(value, min, max) {
    if (max < min) return min;
    return Math.min(max, Math.max(min, value));
  }

  function num(value, fallback) {
    var parsed = Number(value);
    return isFinite(parsed) ? parsed : fallback;
  }

  function dimsOf(page) {
    var width = Number(page && page.naturalWidth) || Number(page && page.width) || DEFAULT_PAGE_W;
    var height = Number(page && page.naturalHeight) || Number(page && page.height) || DEFAULT_PAGE_H;
    return { w: width > 0 ? width : DEFAULT_PAGE_W, h: height > 0 ? height : DEFAULT_PAGE_H };
  }

  function sourceRect(sourcePaneEl, doc, win) {
    var pane = sourcePaneEl || (doc && doc.getElementById && doc.getElementById("edPaneSource"));
    if (pane && pane.getBoundingClientRect) {
      var rect = pane.getBoundingClientRect();
      if (rect && Number(rect.width) > 0 && Number(rect.height) > 0) return rect;
    }
    var vw = num(win.innerWidth, 1200);
    var vh = num(win.innerHeight, 800);
    return { left: 0, top: 0, width: Math.round(vw * 0.34), height: vh };
  }

  function defaultGeometry(sourcePaneEl, doc, win) {
    var rect = sourceRect(sourcePaneEl, doc, win);
    return {
      left: Math.round(Number(rect.left || 0) + 12),
      top: Math.round(Number(rect.top || 0) + 12),
      width: Math.max(MIN_W, Math.min(640, Math.round(Number(rect.width) * 0.5))),
      height: Math.max(MIN_H, Math.min(640, Math.round(Number(rect.height) * 0.5)))
    };
  }

  function clampGeometry(geom, win) {
    var vw = num(win.innerWidth, 1200);
    var vh = num(win.innerHeight, 800);
    var width = clamp(Math.round(num(geom.width, MIN_W)), MIN_W, Math.max(MIN_W, vw - 8));
    var height = clamp(Math.round(num(geom.height, MIN_H)), MIN_H, Math.max(MIN_H, vh - 8));
    var left = clamp(Math.round(num(geom.left, 12)), 8 - width + 60, Math.max(8, vw - 60));
    var top = clamp(Math.round(num(geom.top, 12)), 0, Math.max(0, vh - 40));
    return { left: left, top: top, width: width, height: height };
  }

  function viewportWidth(viewport) {
    if (!viewport) return 360;
    var width = Number(viewport.clientWidth) || 0;
    if (width <= 0 && viewport.getBoundingClientRect) {
      var rect = viewport.getBoundingClientRect();
      width = Number(rect && rect.width) || 0;
    }
    return width > 0 ? width : 360;
  }

  function pageRectOf(page) {
    var rect = null;
    if (page.pageEl && page.pageEl.getBoundingClientRect) {
      var candidate = page.pageEl.getBoundingClientRect();
      if (candidate && Number(candidate.width) > 0 && Number(candidate.height) > 0) rect = candidate;
    }
    if (!rect && page.layerEl && page.layerEl.getBoundingClientRect) {
      var layerRect = page.layerEl.getBoundingClientRect();
      if (layerRect && Number(layerRect.width) > 0) rect = layerRect;
    }
    if (!rect) {
      rect = { left: 0, top: 0, width: page.displayWidth || DEFAULT_PAGE_W, height: page.displayHeight || DEFAULT_PAGE_H };
    }
    return rect;
  }

  function pagePoint(page, event) {
    var rect = pageRectOf(page);
    return {
      x: clamp(Number(event.clientX) - Number(rect.left || 0), 0, rect.width),
      y: clamp(Number(event.clientY) - Number(rect.top || 0), 0, rect.height),
      rect: rect
    };
  }

  /** 整条纸带的坐标：每页的 display 尺寸累积；横向按最宽页居中。 */
  function stripMetrics(pages) {
    var list = Array.isArray(pages) ? pages : [];
    var maxW = 0;
    var totalH = 0;
    list.forEach(function (page) {
      var width = Number(page && page.displayWidth) || 0;
      if (width > maxW) maxW = width;
    });
    if (!(maxW > 0)) maxW = DEFAULT_PAGE_W;
    var items = [];
    list.forEach(function (page) {
      var width = Number(page && page.displayWidth) || 0;
      var height = Number(page && page.displayHeight) || 0;
      if (!(width > 0)) width = maxW;
      items.push({
        page: page,
        left: Math.max(0, Math.round((maxW - width) / 2)),
        top: totalH,
        width: width,
        height: height
      });
      totalH += height;
    });
    return { maxW: maxW, totalH: totalH, items: items };
  }

  function metricItemFor(metrics, page) {
    if (!metrics || !metrics.items || !page) return null;
    for (var i = 0; i < metrics.items.length; i += 1) {
      var item = metrics.items[i];
      if (item.page === page || (item.page && item.page.index === page.index)) return item;
    }
    return null;
  }

  /** 鼠标事件 → 整条纸带坐标；不再 clamp 在单页内（可拖过页边界）。 */
  function stripPoint(page, event, pages, options) {
    var list = Array.isArray(pages) && pages.length ? pages : [page];
    var metrics = stripMetrics(list);
    var rect = pageRectOf(page);
    var item = metricItemFor(metrics, page);
    var offLeft = item ? item.left : 0;
    var offTop = item ? item.top : 0;
    var x = offLeft + (Number(event && event.clientX) - Number(rect.left || 0));
    var y = offTop + (Number(event && event.clientY) - Number(rect.top || 0));
    if (!options || options.clamp !== false) {
      x = clamp(x, 0, metrics.maxW);
      y = clamp(y, 0, metrics.totalH);
    }
    return {
      x: x, y: y, rect: rect,
      pageOffsetLeft: offLeft, pageOffsetTop: offTop,
      metrics: metrics
    };
  }

  function renderPages(opts) {
    var pages = Array.isArray(opts.pages) ? opts.pages : [];
    var container = opts.container;
    var keep = opts.keep || null;
    if (keep && container.childNodes && container.removeChild) {
      Array.prototype.slice.call(container.childNodes).forEach(function (node) {
        if (node !== keep) container.removeChild(node);
      });
    } else {
      container.textContent = "";
      if (keep && container.appendChild) container.appendChild(keep);
    }
    var built = [];
    if (!pages.length) {
      if (opts.emptyEl) opts.emptyEl.hidden = false;
      return built;
    }
    if (opts.emptyEl) opts.emptyEl.hidden = true;
    pages.forEach(function (raw, index) {
      var uri = opts.safeAssetUri(raw && raw.uri);
      if (!uri) return;
      var pageNo = Number(raw && raw.page) || index + 1;
      var page = {
        index: index,
        pageNo: pageNo,
        uri: uri,
        naturalWidth: Number(raw && raw.width) || 0,
        naturalHeight: Number(raw && raw.height) || 0,
        displayWidth: 0,
        displayHeight: 0,
        pageEl: null,
        imgEl: null,
        layerEl: null,
        selLayer: null,
        selEl: null,
        doc: opts.doc || (global.document || null),
        _makeEl: opts.el || null
      };
      var pageEl = opts.el("div", "ed-origin-page");
      pageEl.setAttribute("data-page-index", String(index));
      pageEl.setAttribute("data-page-no", String(pageNo));
      var img = opts.doc.createElement("img");
      img.className = "ed-origin-img";
      img.src = uri;
      img.alt = "原卷第 " + pageNo + " 页";
      img.draggable = false;
      if (img.addEventListener) {
        img.addEventListener("load", function () {
          if (Number(img.naturalWidth) > 0 && Number(img.naturalHeight) > 0) {
            page.naturalWidth = Number(img.naturalWidth);
            page.naturalHeight = Number(img.naturalHeight);
            if (opts.onLoad) opts.onLoad(page);
          }
        });
        img.addEventListener("error", function () {
          if (img.parentNode && pageEl.classList) pageEl.classList.add("is-error");
        });
      }
      var layer = opts.el("div", "ed-origin-box-layer");
      layer.setAttribute("data-page-index", String(index));
      var selLayer = opts.el("div", "ed-origin-sel-layer");
      selLayer.setAttribute("data-page-index", String(index));
      selLayer.hidden = true;
      pageEl.appendChild(img);
      pageEl.appendChild(layer);
      pageEl.appendChild(selLayer);
      page.pageEl = pageEl;
      page.imgEl = img;
      page.layerEl = layer;
      page.selLayer = selLayer;
      page.selEl = selLayer;
      built.push(page);
      container.appendChild(pageEl);
      if (layer.addEventListener) {
        layer.addEventListener("pointerdown", function (event) { if (opts.onBoxDown) opts.onBoxDown(event, page); });
        layer.addEventListener("mousedown", function (event) { if (opts.onBoxDown) opts.onBoxDown(event, page); });
        layer.addEventListener("dblclick", function (event) { if (opts.onBoxDblClick) opts.onBoxDblClick(event, page); });
      }
    });
    if (!built.length && opts.emptyEl) opts.emptyEl.hidden = false;
    return built;
  }

  function layoutPages(pages, viewWidth, zoom) {
    if (!pages.length) return 0;
    var maxW = 0;
    pages.forEach(function (page) {
      var dim = dimsOf(page);
      if (dim.w > maxW) maxW = dim.w;
    });
    if (!(maxW > 0)) maxW = DEFAULT_PAGE_W;
    var available = Math.max(100, viewWidth - 16);
    var fitScale = available / maxW;
    pages.forEach(function (page) {
      var dim = dimsOf(page);
      var width = Math.max(1, Math.round(dim.w * fitScale * zoom));
      var height = Math.max(1, Math.round(dim.h * fitScale * zoom));
      page.displayWidth = width;
      page.displayHeight = height;
      if (page.pageEl && page.pageEl.style) {
        page.pageEl.style.width = width + "px";
        page.pageEl.style.height = height + "px";
        page.pageEl.style.marginBottom = PAGE_GAP + "px";
      }
      if (page.imgEl && page.imgEl.style) {
        page.imgEl.style.width = width + "px";
        page.imgEl.style.height = height + "px";
      }
    });
    return fitScale;
  }

  function selectionHost(page) {
    return page && (page.selLayer || page.selEl) || null;
  }

  function clearSelectionEl(page) {
    var host = selectionHost(page);
    if (!host) return;
    host.hidden = true;
    if (host.childNodes && host.removeChild) {
      while (host.childNodes.length) host.removeChild(host.childNodes[0]);
    } else {
      host.textContent = "";
    }
  }

  function makeNode(page, tag, className) {
    if (typeof page._makeEl === "function") return page._makeEl(tag, className);
    var doc = page.doc || global.document;
    var node = doc.createElement(tag);
    if (className) node.className = className;
    return node;
  }

  function paintSelection(page, value) {
    var host = selectionHost(page);
    if (!host) return;
    if (!Array.isArray(value) && value && value.pageIndex != null && value.pageIndex !== page.index) {
      clearSelectionEl(page);
      return;
    }
    var list = Array.isArray(value) ? value : (value ? [value] : []);
    if (host.childNodes && host.removeChild) {
      while (host.childNodes.length) host.removeChild(host.childNodes[0]);
    } else {
      host.textContent = "";
    }
    if (!list.length) { host.hidden = true; return; }
    host.hidden = false;
    list.forEach(function (seg, at) {
      var box = makeNode(page, "div", "ed-origin-selection ed-origin-sel-seg");
      var index = seg.index != null ? Number(seg.index) : at;
      box.setAttribute("data-piece-index", String(index));
      box.setAttribute("data-sel-index", String(index + 1));
      if (box.style) {
        box.style.left = Math.round(seg.x) + "px";
        box.style.top = Math.round(seg.y) + "px";
        box.style.width = Math.max(0, Math.round(seg.w)) + "px";
        box.style.height = Math.max(0, Math.round(seg.h)) + "px";
      }
      var label = makeNode(page, "span", "ed-origin-sel-label");
      label.textContent = String(index + 1);
      box.appendChild(label);
      host.appendChild(box);
    });
  }

  /** 多块选区按页裁剪后分别画在每页的选区层里；序号＝选取顺序（1 起）。 */
  function paintSelections(pages, pieces, draft) {
    var metrics = stripMetrics(pages);
    var list = Array.isArray(pieces) ? pieces.slice() : [];
    if (draft) list.push(draft);
    (pages || []).forEach(function (page) {
      var item = metricItemFor(metrics, page);
      if (!item) { clearSelectionEl(page); return; }
      var segs = [];
      list.forEach(function (piece, index) {
        if (!piece) return;
        var ix0 = Math.max(piece.x, item.left);
        var ix1 = Math.min(piece.x + piece.w, item.left + item.width);
        var iy0 = Math.max(piece.y, item.top);
        var iy1 = Math.min(piece.y + piece.h, item.top + item.height);
        if (!(ix1 - ix0 > 0.01) || !(iy1 - iy0 > 0.01)) return;
        segs.push({ x: ix0 - item.left, y: iy0 - item.top, w: ix1 - ix0, h: iy1 - iy0, index: index });
      });
      paintSelection(page, segs);
    });
  }

  /** 一块选区（纸带坐标）按页边界拆成像素切片；顺序：页从上到下。 */
  function pieceSegments(piece, pages) {
    if (!piece) return [];
    var metrics = stripMetrics(pages);
    var out = [];
    metrics.items.forEach(function (item) {
      var page = item.page;
      var ix0 = Math.max(piece.x, item.left);
      var ix1 = Math.min(piece.x + piece.w, item.left + item.width);
      var iy0 = Math.max(piece.y, item.top);
      var iy1 = Math.min(piece.y + piece.h, item.top + item.height);
      if (!(ix1 - ix0 > 0.01) || !(iy1 - iy0 > 0.01)) return;
      var dim = dimsOf(page);
      var displayW = Number(page.displayWidth) || item.width || dim.w;
      var displayH = Number(page.displayHeight) || item.height || dim.h;
      var lx = ix0 - item.left;
      var ly = iy0 - item.top;
      var lw = ix1 - ix0;
      var lh = iy1 - iy0;
      var sx = dim.w / Math.max(1, displayW);
      var sy = dim.h / Math.max(1, displayH);
      var rx = clamp(Math.round(lx * sx), 0, Math.max(0, dim.w - 1));
      var ry = clamp(Math.round(ly * sy), 0, Math.max(0, dim.h - 1));
      var rw = clamp(Math.round(lw * sx), 1, Math.max(1, dim.w - rx));
      var rh = clamp(Math.round(lh * sy), 1, Math.max(1, dim.h - ry));
      out.push({
        pageIndex: page.index,
        pageNo: page.pageNo,
        pageUri: page.uri,
        page: page,
        uri: page.uri,
        region: { x: rx, y: ry, w: rw, h: rh },
        naturalWidth: dim.w,
        naturalHeight: dim.h,
        displayWidth: displayW,
        displayHeight: displayH,
        display: { x: lx, y: ly, w: lw, h: lh }
      });
    });
    return out;
  }

  /** 按选取顺序把所有选区块拆成切片（每块内部按页从上到下）。 */
  function regionsForPieces(pieces, pages) {
    var out = [];
    (Array.isArray(pieces) ? pieces : []).forEach(function (piece) {
      pieceSegments(piece, pages).forEach(function (seg) { out.push(seg); });
    });
    return out;
  }

  function regionForSelection(sel, pages) {
    if (!sel) return null;
    if (sel.x != null && sel.y != null && sel.w != null && sel.h != null && sel.pageIndex == null) {
      var stripList = regionsForPieces([sel], pages);
      return stripList.length ? stripList[0] : null;
    }
    var page = (pages || []).filter(function (each) { return each.index === sel.pageIndex; })[0];
    if (!page) return null;
    var dim = dimsOf(page);
    var displayW = Number(sel.boxWidth) || page.displayWidth || dim.w;
    var displayH = Number(sel.boxHeight) || page.displayHeight || dim.h;
    var sx = dim.w / Math.max(1, displayW);
    var sy = dim.h / Math.max(1, displayH);
    var x = clamp(Math.round(sel.x * sx), 0, Math.max(0, dim.w - 1));
    var y = clamp(Math.round(sel.y * sy), 0, Math.max(0, dim.h - 1));
    var w = clamp(Math.round(sel.w * sx), 1, dim.w - x);
    var h = clamp(Math.round(sel.h * sy), 1, dim.h - y);
    return {
      pageIndex: page.index,
      pageNo: page.pageNo,
      pageUri: page.uri,
      page: page,
      uri: page.uri,
      region: { x: x, y: y, w: w, h: h },
      naturalWidth: dim.w,
      naturalHeight: dim.h,
      displayWidth: displayW,
      displayHeight: displayH
    };
  }

  function pointInsideSelection(sel, pageIndex, point) {
    return Boolean(sel && sel.pageIndex === pageIndex
      && point.x >= sel.x && point.x <= sel.x + sel.w
      && point.y >= sel.y && point.y <= sel.y + sel.h);
  }

  function pointInsidePieces(pieces, point) {
    if (!point) return false;
    return (Array.isArray(pieces) ? pieces : []).some(function (piece) {
      return Boolean(piece) && point.x >= piece.x && point.x <= piece.x + piece.w
        && point.y >= piece.y && point.y <= piece.y + piece.h;
    });
  }

  function geometryFromRecord(rec, sourcePaneEl, doc, win) {
    if (rec && rec.left != null && rec.top != null && rec.width != null && rec.height != null) {
      return { left: rec.left, top: rec.top, width: rec.width, height: rec.height };
    }
    return defaultGeometry(sourcePaneEl, doc, win);
  }

  function cropPage(page, region, meta, crop, fallback) {
    if (crop && typeof crop.loadPageBitmap === "function"
        && typeof crop.cropRegionToDataUrl === "function") {
      return Promise.resolve(crop.loadPageBitmap(page.uri)).then(function (bitmap) {
        if (!bitmap || !(Number(bitmap.width) > 0) || !(Number(bitmap.height) > 0)) {
          throw new Error("原卷页图取不出来");
        }
        var bw = Number(bitmap.width);
        var bh = Number(bitmap.height);
        var adjust = region;
        if (bw !== meta.naturalWidth || bh !== meta.naturalHeight) {
          var rx = bw / Math.max(1, meta.naturalWidth);
          var ry = bh / Math.max(1, meta.naturalHeight);
          adjust = { x: region.x * rx, y: region.y * ry, w: region.w * rx, h: region.h * ry };
        }
        var cropped = crop.cropRegionToDataUrl(bitmap, adjust);
        if (!cropped || !cropped.dataUrl) throw new Error("框选区域没有像素");
        return cropped;
      });
    }
    if (typeof fallback === "function") return Promise.resolve(fallback(page.uri, region, meta));
    return Promise.reject(new Error("裁图通道没有接上"));
  }

  function adjustRegionForBitmap(region, meta, bitmap) {
    var bw = Number(bitmap && bitmap.width);
    var bh = Number(bitmap && bitmap.height);
    if (!(bw > 0) || !(bh > 0)) return region;
    var metaW = Number(meta && meta.naturalWidth) || bw;
    var metaH = Number(meta && meta.naturalHeight) || bh;
    if (bw === metaW && bh === metaH) return region;
    var rx = bw / Math.max(1, metaW);
    var ry = bh / Math.max(1, metaH);
    return { x: region.x * rx, y: region.y * ry, w: region.w * rx, h: region.h * ry };
  }

  function canvasStitchPieces(slices, crop, doc) {
    if (!crop || typeof crop.loadPageBitmap !== "function" || !doc || typeof doc.createElement !== "function") {
      return Promise.reject(new Error("跨页拼接通道没有接上"));
    }
    return Promise.all(slices.map(function (slice) {
      return Promise.resolve(crop.loadPageBitmap(slice.uri)).then(function (bitmap) {
        if (!bitmap || !(Number(bitmap.width) > 0) || !(Number(bitmap.height) > 0)) {
          throw new Error("原卷页图取不出来");
        }
        var region = adjustRegionForBitmap(slice.region, slice, bitmap);
        var sx = Math.round(Number(region.x) || 0);
        var sy = Math.round(Number(region.y) || 0);
        var sw = Math.round(Number(region.w) || 0);
        var sh = Math.round(Number(region.h) || 0);
        if (!(sw > 0 && sh > 0)) throw new Error("跨页框有一段没有像素");
        sx = clamp(sx, 0, Math.max(0, bitmap.width - 1));
        sy = clamp(sy, 0, Math.max(0, bitmap.height - 1));
        sw = clamp(sw, 1, Math.max(1, bitmap.width - sx));
        sh = clamp(sh, 1, Math.max(1, bitmap.height - sy));
        return { bitmap: bitmap, sx: sx, sy: sy, sw: sw, sh: sh };
      });
    })).then(function (loaded) {
      var width = 0;
      loaded.forEach(function (each) { if (each.sw > width) width = each.sw; });
      if (!(width > 0)) throw new Error("跨页框没有可拼的像素");
      var heights = loaded.map(function (each) {
        return Math.max(1, Math.round(each.sh * width / each.sw));
      });
      var total = 0;
      heights.forEach(function (height) { total += height; });
      var out = doc.createElement("canvas");
      out.width = width;
      out.height = total;
      var octx = out.getContext && out.getContext("2d");
      if (!octx) throw new Error("当前环境不支持拼接画布");
      if ("imageSmoothingEnabled" in octx) octx.imageSmoothingEnabled = false;
      var top = 0;
      loaded.forEach(function (each, index) {
        octx.drawImage(each.bitmap, each.sx, each.sy, each.sw, each.sh, 0, top, width, heights[index]);
        top += heights[index];
      });
      return { dataUrl: out.toDataURL("image/png"), width: width, height: total };
    });
  }

  /**
   * 裁一张或按顺序无缝拼接多块切片：
   * - 单块走与旧版完全一致的 cropPage；
   * - 多块优先用 ui_crop 导出的 stitchRegionsToDataUrl（JzoCropIo 同口径），
   *   没有就按 loadPageBitmap + canvas 同一算法兜底。
   */
  function cropPieces(slices, crop, fallback, doc) {
    var list = Array.isArray(slices) ? slices : [];
    if (!list.length) return Promise.reject(new Error("框选区域没有像素"));
    if (list.length === 1) {
      var slice = list[0];
      return Promise.resolve(cropPage(slice.page, slice.region, slice, crop, fallback)).then(function (cropped) {
        return Object.assign({}, cropped, { pieces: list.slice() });
      });
    }
    var payload = list.map(function (slice) {
      return {
        uri: slice.uri,
        region: { x: slice.region.x, y: slice.region.y, w: slice.region.w, h: slice.region.h },
        pageIndex: slice.pageIndex,
        pageNo: slice.pageNo
      };
    });
    if (crop && typeof crop.stitchRegionsToDataUrl === "function") {
      return Promise.resolve(crop.stitchRegionsToDataUrl(payload)).then(function (stitched) {
        if (!stitched || !stitched.dataUrl) throw new Error("拼接图没有像素");
        return {
          dataUrl: stitched.dataUrl,
          width: Number(stitched.width) || 0,
          height: Number(stitched.height) || 0,
          pieces: list.slice()
        };
      });
    }
    return canvasStitchPieces(list, crop, doc).then(function (stitched) {
      return Object.assign({}, stitched, { pieces: list.slice() });
    });
  }

  global.JzoEditorOriginViewerSupport = {
    DEFAULT_PAGE_W: DEFAULT_PAGE_W,
    DEFAULT_PAGE_H: DEFAULT_PAGE_H,
    PAGE_GAP: PAGE_GAP,
    MIN_W: MIN_W,
    MIN_H: MIN_H,
    MIN_BOX: MIN_BOX,
    MIN_ZOOM: MIN_ZOOM,
    MAX_ZOOM: MAX_ZOOM,
    ACTION_LABELS: ACTION_LABELS,
    ACTION_HINTS: ACTION_HINTS,
    clamp: clamp,
    num: num,
    dimsOf: dimsOf,
    sourceRect: sourceRect,
    defaultGeometry: defaultGeometry,
    clampGeometry: clampGeometry,
    viewportWidth: viewportWidth,
    pagePoint: pagePoint,
    stripMetrics: stripMetrics,
    stripPoint: stripPoint,
    renderPages: renderPages,
    layoutPages: layoutPages,
    clearSelectionEl: clearSelectionEl,
    paintSelection: paintSelection,
    paintSelections: paintSelections,
    pieceSegments: pieceSegments,
    regionsForPieces: regionsForPieces,
    regionForSelection: regionForSelection,
    pointInsideSelection: pointInsideSelection,
    pointInsidePieces: pointInsidePieces,
    geometryFromRecord: geometryFromRecord,
    cropPage: cropPage,
    cropPieces: cropPieces
  };
})(window);
/**
 * 原卷浮层外壳与宿主 portal：全屏透明无边画布。
 * 原卷查看层铺满整个界面（盖在标签栏/侧栏/辅助栏之上），无边框、无矩形浮板、
 * 不裁剪内容；页面图像由 viewer 在整个界面上任意平移/缩放，这里只负责根节点、
 * 宿主顶层 portal（full:false：宿主只露出「原舞台 + 原卷纸带矩形」，插件栏/辅助栏照常可见可点）
 * 与窗口 resize 通知。
 * 单文件不超过 1000 行。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var doc = deps.document || global.document;
    var win = deps.window || global;
    var hostCall = deps.hostCall || function () { return Promise.resolve({}); };
    var rootEl = deps.rootEl || null;
    var onResize = deps.onResize || function () {};
    var boardRect = typeof deps.boardRect === "function" ? deps.boardRect : null;
    var portal = global.JzoEditorSplitBoardPortal
      ? global.JzoEditorSplitBoardPortal.create({
          hostCall: hostCall, root: rootEl, group: "origin", boardPad: 0
        })
      : null;
    var ui = {
      root: null, board: null, head: null,
      zoom: 1, portalOpen: false, bound: false, listeners: [],
      stage: null
    };

    function vw() {
      return Math.max(1, Number(win.innerWidth) || 1200);
    }

    function vh() {
      return Math.max(1, Number(win.innerHeight) || 800);
    }

    function rect() {
      return { left: 0, top: 0, width: vw(), height: vh() };
    }

    /** 上报给宿主 portal 的浮层矩形＝原卷纸带（蒙版）外接框；不是整个视口。 */
    function portalRect() {
      if (boardRect) {
        try {
          var found = boardRect();
          if (found && Number(found.width) > 0 && Number(found.height) > 0) {
            return {
              left: Number(found.left) || 0,
              top: Number(found.top) || 0,
              width: Number(found.width) || 0,
              height: Number(found.height) || 0
            };
          }
        } catch (error) { /* 取不到退回整视口 */ }
      }
      return rect();
    }

    function onWindowResize() {
      if (!ui.root || ui.root.hidden) return;
      try { onResize({ widthChanged: true }); } catch (error) { /* 重排失败不影响浮窗 */ }
    }

    function build() {
      if (ui.root) return shell();
      var root = el("section", "ed-origin-viewer ed-origin-mask");
      root.setAttribute("data-open", "false");
      root.setAttribute("data-box-mode", "false");
      root.hidden = true;
      var board = el("div", "ed-origin-board");
      board.setAttribute("role", "dialog");
      board.setAttribute("aria-label", "原卷画布");
      board.tabIndex = -1;
      root.appendChild(board);
      ((doc && doc.body) || doc).appendChild(root);
      ui.root = root;
      ui.board = board;
      return shell();
    }

    function shell() {
      return { root: ui.root, board: ui.board, resizeTop: null, resizeBottom: null };
    }

    function addWindowListener(type, handler, options) {
      if (!win || !win.addEventListener) return;
      win.addEventListener(type, handler, options);
      ui.listeners.push({ target: win, type: type, handler: handler, options: options });
    }

    function bind() {
      if (ui.bound) return;
      ui.bound = true;
      addWindowListener("resize", onWindowResize);
    }

    function bindHead(head) {
      ui.head = head || null;
    }

    function restore(record, zoom) {
      var rec = record || {};
      ui.zoom = Number(zoom != null ? zoom : rec.zoom) || 1;
      return geometry();
    }

    function applyZoom(zoom) {
      ui.zoom = Number(zoom) || 1;
      return geometry();
    }

    function geometry() {
      return rect();
    }

    function recordFields() {
      return {};
    }

    function baseWidth() {
      return vw();
    }

    function openPortal() {
      var board = portalRect();
      if (!portal) {
        try {
          return Promise.resolve(hostCall("stage.portal", {
            on: true, full: false, board: board
          })).then(function (result) {
            if (!result || result.on !== true) {
              ui.portalOpen = false;
              return { changed: false, stage: null };
            }
            ui.portalOpen = true;
            ui.stage = result.stage || null;
            return { changed: false, stage: result.stage || null };
          }, function () {
            ui.portalOpen = false;
            return { changed: false, stage: null };
          });
        } catch (error) {
          ui.portalOpen = false;
          return Promise.resolve({ changed: false, stage: null });
        }
      }
      return Promise.resolve(portal.open(board)).then(function (result) {
        ui.portalOpen = true;
        // full:false：宿主 clip-path 只露出原舞台 + 原卷纸带矩形，插件栏/辅助栏不被挡住。
        try { portal.update(board, false, true); } catch (error) { /* 忽略 */ }
        ui.stage = result && result.stage ? result.stage : (portal.stage ? portal.stage() : null);
        return { changed: false, stage: ui.stage };
      }, function () {
        // 旧宿主/测试替身没有 preflight 契约时退回直接顶层透明请求（同样只露舞台+纸带）。
        try {
          return Promise.resolve(hostCall("stage.portal", {
            on: true, full: false, board: board
          })).then(function (result) {
            if (!result || result.on !== true) {
              ui.portalOpen = false;
              return { changed: false, stage: null };
            }
            ui.portalOpen = true;
            return { changed: false, stage: result.stage || null };
          }, function () {
            ui.portalOpen = false;
            return { changed: false, stage: null };
          });
        } catch (error) {
          ui.portalOpen = false;
          return Promise.resolve({ changed: false, stage: null });
        }
      });
    }

    function updatePortal(full, immediate) {
      if (!portal || !ui.portalOpen) return Promise.resolve(null);
      try { return Promise.resolve(portal.update(portalRect(), false, immediate)); }
      catch (error) { return Promise.resolve(null); }
    }

    function closePortal() {
      ui.portalOpen = false;
      ui.stage = null;
      if (!portal) {
        try { Promise.resolve(hostCall("stage.portal", { on: false })).catch(function () {}); } catch (error) { /* 忽略 */ }
        return Promise.resolve(null);
      }
      try { return Promise.resolve(portal.close()).catch(function () { return null; }); }
      catch (error) { return Promise.resolve(null); }
    }

    function resetPortal() {
      ui.portalOpen = false;
      ui.stage = null;
      if (portal && typeof portal.reset === "function") {
        try { portal.reset(); } catch (error) { /* 忽略 */ }
      }
    }

    function destroy() {
      ui.listeners.forEach(function (entry) {
        if (entry.target && entry.target.removeEventListener) {
          entry.target.removeEventListener(entry.type, entry.handler, entry.options);
        }
      });
      ui.listeners = [];
      ui.bound = false;
      if (portal && typeof portal.reset === "function") {
        try { portal.reset(); } catch (error) { /* 忽略 */ }
      }
    }

    return {
      bind: bind,
      bindHead: bindHead,
      build: build,
      closePortal: closePortal,
      destroy: destroy,
      geometry: geometry,
      openPortal: openPortal,
      recordFields: recordFields,
      resetPortal: resetPortal,
      restore: restore,
      applyZoom: applyZoom,
      baseWidth: baseWidth,
      isMoved: function () { return false; },
      isPortalOpen: function () { return ui.portalOpen; },
      rect: rect,
      stage: function () { return ui.stage; },
      updatePortal: updatePortal
    };
  }

  global.JzoEditorOriginBoard = { create: create };
})(window);
