/**
 * 讲题台 · 批注状态核心（org.jiuzhang.lecture / core_annotate.js）。
 *
 * 每题（按 source + source_id + item_key）独立一份笔迹；笔迹点使用 0–1 归一化坐标，
 * 画布缩放或窗口变化后仍对齐题目。撤销/重做用快照栈，橡皮按命中删除整笔，
 * 一次擦除手势只产生一步撤销。不带 DOM，Node 单测可直接跑。
 */
(function (global) {
  "use strict";

  var MAX_UNDO = 60;
  var MAX_POINTS = 2000;
  var MAX_STROKES = 300;
  var COLOR_RE = /^#[0-9a-fA-F]{3,8}$/;
  var SOURCES = ["paper", "handout", "bank", "pending", "demo"];

  function clamp(value, minimum, maximum) {
    return Math.min(maximum, Math.max(minimum, value));
  }

  function round(value) {
    return Math.round(value * 10000) / 10000;
  }

  function normalizeStroke(raw) {
    if (!raw || typeof raw !== "object") return null;
    var color = typeof raw.color === "string" && COLOR_RE.test(raw.color) ? raw.color : "#a63b2b";
    var width = typeof raw.width === "number" && isFinite(raw.width)
      ? clamp(raw.width, 0.5, 24) : 3;
    var points = [];
    (Array.isArray(raw.points) ? raw.points : []).slice(0, MAX_POINTS).forEach(function (point) {
      if (!Array.isArray(point) || point.length !== 2) return;
      if (typeof point[0] !== "number" || typeof point[1] !== "number") return;
      if (!isFinite(point[0]) || !isFinite(point[1])) return;
      points.push([round(clamp(point[0], 0, 1)), round(clamp(point[1], 0, 1))]);
    });
    if (!points.length) return null;
    return { color: color, width: width, erase: raw.erase === true, points: points };
  }

  function cloneStrokes(strokes) {
    return (strokes || []).map(function (stroke) {
      return {
        color: stroke.color,
        width: stroke.width,
        erase: stroke.erase === true,
        points: stroke.points.map(function (point) { return [point[0], point[1]]; })
      };
    });
  }

  function createStore() {
    return { entries: Object.create(null) };
  }

  function metaOf(meta) {
    var input = meta || {};
    var source = String(input.source || "demo");
    if (SOURCES.indexOf(source) < 0) source = "demo";
    return {
      source: source,
      source_id: String(input.source_id || "").slice(0, 80),
      item_key: String(input.item_key || "").slice(0, 160)
    };
  }

  function ensure(store, key, meta) {
    if (!store || !store.entries) return null;
    if (!store.entries[key]) {
      store.entries[key] = {
        meta: metaOf(meta),
        strokes: [],
        undo: [],
        redo: [],
        touchedAt: 0
      };
    } else if (meta) {
      store.entries[key].meta = metaOf(meta);
    }
    return store.entries[key];
  }

  function get(store, key) {
    return store && store.entries && store.entries[key] ? store.entries[key] : null;
  }

  function pushUndo(entry) {
    entry.undo.push(cloneStrokes(entry.strokes));
    if (entry.undo.length > MAX_UNDO) entry.undo.shift();
    entry.redo = [];
  }

  function addStroke(store, key, rawStroke, meta) {
    var entry = ensure(store, key, meta);
    if (!entry) return false;
    var stroke = normalizeStroke(rawStroke);
    if (!stroke) return false;
    if (entry.strokes.length >= MAX_STROKES) return false;
    pushUndo(entry);
    entry.strokes.push(stroke);
    entry.touchedAt = Date.now();
    return true;
  }

  function within(point, target, rx, ry) {
    var dx = (point[0] - target[0]) / rx;
    var dy = (point[1] - target[1]) / ry;
    return dx * dx + dy * dy <= 1;
  }

  function segmentHit(a, b, target, rx, ry) {
    for (var step = 0; step <= 4; step += 1) {
      var ratio = step / 4;
      var point = [a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio];
      if (within(point, target, rx, ry)) return true;
    }
    return false;
  }

  function strokeHit(stroke, target, rx, ry) {
    var points = stroke.points || [];
    if (!points.length) return false;
    if (points.length === 1) return within(points[0], target, rx, ry);
    for (var index = 0; index < points.length; index += 1) {
      if (within(points[index], target, rx, ry)) return true;
      if (index > 0 && segmentHit(points[index - 1], points[index], target, rx, ry)) return true;
    }
    return false;
  }

  function eraseMany(store, key, points, rx, ry) {
    var entry = get(store, key);
    if (!entry || !Array.isArray(points) || !points.length) return 0;
    var radiusX = Number(rx);
    var radiusY = Number(ry);
    if (!(radiusX > 0)) radiusX = 0.02;
    if (!(radiusY > 0)) radiusY = 0.02;
    var targets = [];
    points.forEach(function (point) {
      if (Array.isArray(point) && point.length === 2
          && isFinite(point[0]) && isFinite(point[1])) {
        targets.push([Number(point[0]), Number(point[1])]);
      }
    });
    if (!targets.length) return 0;
    var kept = [];
    var removed = 0;
    entry.strokes.forEach(function (stroke) {
      var hit = targets.some(function (target) {
        return strokeHit(stroke, target, radiusX, radiusY);
      });
      if (hit) removed += 1;
      else kept.push(stroke);
    });
    if (!removed) return 0;
    pushUndo(entry);
    entry.strokes = kept;
    entry.touchedAt = Date.now();
    return removed;
  }

  function eraseAt(store, key, point, rx, ry) {
    return eraseMany(store, key, point ? [point] : [], rx, ry);
  }

  function clear(store, key) {
    var entry = get(store, key);
    if (!entry || !entry.strokes.length) return false;
    pushUndo(entry);
    entry.strokes = [];
    entry.touchedAt = Date.now();
    return true;
  }

  function undo(store, key) {
    var entry = get(store, key);
    if (!entry || !entry.undo.length) return false;
    entry.redo.push(cloneStrokes(entry.strokes));
    entry.strokes = entry.undo.pop();
    entry.touchedAt = Date.now();
    return true;
  }

  function redo(store, key) {
    var entry = get(store, key);
    if (!entry || !entry.redo.length) return false;
    entry.undo.push(cloneStrokes(entry.strokes));
    entry.strokes = entry.redo.pop();
    entry.touchedAt = Date.now();
    return true;
  }

  function canUndo(store, key) {
    var entry = get(store, key);
    return Boolean(entry && entry.undo.length);
  }

  function canRedo(store, key) {
    var entry = get(store, key);
    return Boolean(entry && entry.redo.length);
  }

  /** 用后端读回的批注行灌入 store；重入同一标题不会留下旧的重做栈。 */
  function loadAnnotations(store, rows) {
    (Array.isArray(rows) ? rows : []).forEach(function (row) {
      if (!row || !row.item_key) return;
      var meta = metaOf(row);
      var key = [meta.source, meta.source_id, meta.item_key].join("|");
      var entry = ensure(store, key, meta);
      entry.strokes = [];
      entry.undo = [];
      entry.redo = [];
      (Array.isArray(row.strokes) ? row.strokes : []).slice(0, MAX_STROKES).forEach(function (raw) {
        var stroke = normalizeStroke(raw);
        if (stroke) entry.strokes.push(stroke);
      });
      entry.touchedAt = 0;
    });
  }

  /** 导出可落盘的行；空笔迹不落盘，超上限只留最近触碰的那些。 */
  function toAnnotationList(store, limit) {
    var rows = [];
    if (!store || !store.entries) return rows;
    Object.keys(store.entries).forEach(function (key) {
      var entry = store.entries[key];
      if (!entry || !entry.strokes.length) return;
      var meta = metaOf(entry.meta);
      rows.push({
        key: key,
        source: meta.source,
        source_id: meta.source_id,
        item_key: meta.item_key,
        stroked: entry.strokes.length,
        touchedAt: entry.touchedAt || 0,
        strokes: cloneStrokes(entry.strokes)
      });
    });
    rows.sort(function (left, right) {
      if (left.touchedAt !== right.touchedAt) return left.touchedAt - right.touchedAt;
      return left.key < right.key ? -1 : (left.key > right.key ? 1 : 0);
    });
    var max = limit || 300;
    if (rows.length > max) rows = rows.slice(rows.length - max);
    return rows.map(function (row) {
      return {
        key: row.key,
        source: row.source,
        source_id: row.source_id,
        item_key: row.item_key,
        strokes: row.strokes
      };
    });
  }

  global.JzoLectureAnnotate = {
    addStroke: addStroke,
    canRedo: canRedo,
    canUndo: canUndo,
    clear: clear,
    createStore: createStore,
    ensure: ensure,
    eraseAt: eraseAt,
    eraseMany: eraseMany,
    get: get,
    loadAnnotations: loadAnnotations,
    normalizeStroke: normalizeStroke,
    redo: redo,
    toAnnotationList: toAnnotationList,
    undo: undo
  };
})(window);
