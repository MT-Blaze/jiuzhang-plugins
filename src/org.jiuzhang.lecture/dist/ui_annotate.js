/**
 * 讲题台 · SVG 手写批注层（org.jiuzhang.lecture / ui_annotate.js）。
 *
 * 只负责「指针 → 归一化坐标 → 笔迹」与 SVG 重绘；撤销/重做/擦除的账本在
 * core_annotate.js。每题独立：setItem(meta) 切到哪一题就只显示哪一题的笔迹。
 * 批注层用 viewBox 0 0 1000 1000 + preserveAspectRatio=none 铺满题干区，
 * 非缩放描边让缩放窗口时线宽保持不变；笔迹点本身是 0–1 坐标，持久化后仍对齐。
 */
(function (global) {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var ERASER_RADIUS_PX = 16;

  function clamp(value, minimum, maximum) {
    return Math.min(maximum, Math.max(minimum, value));
  }

  function round(value) {
    return Math.round(value * 10000) / 10000;
  }

  function svgEl(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    var keys = Object.keys(attrs || {});
    keys.forEach(function (key) { node.setAttribute(key, String(attrs[key])); });
    return node;
  }

  function create(ctx) {
    var svg = ctx.svg;
    var board = ctx.board;
    var store = ctx.store;
    var api = ctx.api || global.JzoLectureAnnotate;
    var onChange = typeof ctx.onChange === "function" ? ctx.onChange : function () {};
    var onState = typeof ctx.onState === "function" ? ctx.onState : function () {};
    var meta = null;
    var tool = "pen";
    var color = "#a63b2b";
    var width = 3;
    var drawing = null;
    var erasing = null;
    var eraserDot = null;

    function currentEntry() {
      if (!meta) return null;
      return api.get(store, meta.key);
    }

    function pointFromEvent(event) {
      if (!board || typeof board.getBoundingClientRect !== "function") return null;
      var rect = board.getBoundingClientRect();
      if (!rect || !(rect.width > 0) || !(rect.height > 0)) return null;
      var x = (event.clientX - rect.left) / rect.width;
      var y = (event.clientY - rect.top) / rect.height;
      return [round(clamp(x, 0, 1)), round(clamp(y, 0, 1))];
    }

    function strokePath(stroke) {
      var points = stroke.points || [];
      if (!points.length) return "";
      var commands = [];
      points.forEach(function (point, index) {
        commands.push((index ? "L " : "M ") + (point[0] * 1000).toFixed(2)
          + " " + (point[1] * 1000).toFixed(2));
      });
      if (points.length === 1) {
        var x = points[0][0] * 1000;
        var y = points[0][1] * 1000;
        commands.push("L " + (x < 999 ? x + 0.6 : x - 0.6).toFixed(2) + " " + y.toFixed(2));
      }
      return commands.join(" ");
    }

    function strokeNode(stroke) {
      var path = svgEl("path", {
        d: strokePath(stroke),
        fill: "none",
        stroke: stroke.color || "#a63b2b",
        "stroke-width": stroke.width || 3,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
        "vector-effect": "non-scaling-stroke",
        "pointer-events": "none"
      });
      return path;
    }

    function clearSvg() {
      while (svg.firstChild) svg.removeChild(svg.firstChild);
    }

    function render() {
      clearSvg();
      if (!meta) return;
      var entry = currentEntry();
      if (entry) {
        entry.strokes.forEach(function (stroke) { svg.appendChild(strokeNode(stroke)); });
      }
      if (drawing && drawing.stroke) svg.appendChild(strokeNode(drawing.stroke));
      if (eraserDot) svg.appendChild(eraserDot);
    }

    function placeEraserDot(event) {
      if (!eraserDot || !board) return;
      var rect = board.getBoundingClientRect();
      if (!rect || !(rect.width > 0) || !(rect.height > 0)) return;
      var x = clamp((event.clientX - rect.left) / rect.width, 0, 1) * 1000;
      var y = clamp((event.clientY - rect.top) / rect.height, 0, 1) * 1000;
      eraserDot.setAttribute("cx", x.toFixed(2));
      eraserDot.setAttribute("cy", y.toFixed(2));
      eraserDot.setAttribute("rx", (ERASER_RADIUS_PX / rect.width * 1000).toFixed(2));
      eraserDot.setAttribute("ry", (ERASER_RADIUS_PX / rect.height * 1000).toFixed(2));
    }

    function ensureEraserDot() {
      if (!eraserDot) {
        eraserDot = svgEl("ellipse", {
          cx: "0", cy: "0", rx: "20", ry: "20", fill: "none",
          stroke: "#a63b2b", "stroke-width": "1", "stroke-dasharray": "4 4",
          "vector-effect": "non-scaling-stroke", "pointer-events": "none"
        });
      }
    }

    function notifyChange() {
      onChange();
      emitState();
    }

    function emitState() {
      onState(state());
    }

    function state() {
      var entry = currentEntry();
      return {
        hasMeta: Boolean(meta),
        tool: tool,
        color: color,
        width: width,
        canUndo: api.canUndo(store, meta ? meta.key : ""),
        canRedo: api.canRedo(store, meta ? meta.key : ""),
        strokeCount: entry ? entry.strokes.length : 0
      };
    }

    function pointerDown(event) {
      if (!meta || !pointFromEvent(event)) return;
      if (event.button !== undefined && event.button !== 0 && event.pointerType === "mouse") return;
      event.preventDefault();
      var point = pointFromEvent(event);
      if (!point) return;
      if (tool === "eraser") {
        erasing = { pointerId: event.pointerId, points: [point] };
        ensureEraserDot();
        placeEraserDot(event);
        render();
      } else {
        drawing = {
          pointerId: event.pointerId,
          stroke: { color: color, width: width, erase: false, points: [point] }
        };
        render();
      }
      try { svg.setPointerCapture(event.pointerId); } catch (error) { /* 旧浏览器无捕获 */ }
    }

    function pointerMove(event) {
      if (drawing && drawing.pointerId === event.pointerId) {
        event.preventDefault();
        var next = pointFromEvent(event);
        if (!next) return;
        var points = drawing.stroke.points;
        var last = points[points.length - 1];
        if (!last || Math.abs(next[0] - last[0]) > 0.0008 || Math.abs(next[1] - last[1]) > 0.0008) {
          points.push(next);
          render();
        }
      } else if (erasing && erasing.pointerId === event.pointerId) {
        event.preventDefault();
        var erasePoint = pointFromEvent(event);
        if (!erasePoint) return;
        erasing.points.push(erasePoint);
        placeEraserDot(event);
        render();
      }
    }

    function finishPointer(event) {
      if (drawing && drawing.pointerId === event.pointerId) {
        var stroke = drawing.stroke;
        var key = meta ? meta.key : "";
        drawing = null;
        if (key && stroke && stroke.points.length) {
          api.addStroke(store, key, stroke, meta.info);
        }
        render();
        notifyChange();
      } else if (erasing && erasing.pointerId === event.pointerId) {
        var points = erasing.points;
        var eraseKey = meta ? meta.key : "";
        erasing = null;
        eraserDot = null;
        var removed = 0;
        if (eraseKey && points.length) {
          var rect = board.getBoundingClientRect();
          var rx = rect && rect.width > 0 ? ERASER_RADIUS_PX / rect.width : 0.03;
          var ry = rect && rect.height > 0 ? ERASER_RADIUS_PX / rect.height : 0.03;
          removed = api.eraseMany(store, eraseKey, points, rx, ry);
        }
        render();
        if (removed) notifyChange();
        else emitState();
      }
      try { svg.releasePointerCapture(event.pointerId); } catch (error) { /* 忽略 */ }
    }

    svg.addEventListener("pointerdown", pointerDown);
    svg.addEventListener("pointermove", pointerMove);
    svg.addEventListener("pointerup", finishPointer);
    svg.addEventListener("pointercancel", finishPointer);

    function commitLive() {
      drawing = null;
      erasing = null;
      eraserDot = null;
    }

    function setItem(nextMeta) {
      commitLive();
      meta = nextMeta ? {
        key: nextMeta.key,
        info: {
          source: nextMeta.source,
          source_id: nextMeta.source_id,
          item_key: nextMeta.item_key
        }
      } : null;
      if (meta) api.ensure(store, meta.key, meta.info);
      render();
      emitState();
    }

    function setTool(name) {
      tool = name === "eraser" ? "eraser" : "pen";
      svg.style.cursor = tool === "eraser" ? "cell" : "crosshair";
      emitState();
    }

    function setColor(value) {
      if (typeof value !== "string" || !/^#[0-9a-fA-F]{3,8}$/.test(value)) return;
      color = value;
      emitState();
    }

    function setWidth(value) {
      var numeric = Number(value);
      if (!isFinite(numeric)) return;
      width = clamp(numeric, 1, 24);
      emitState();
    }

    function undo() {
      if (!meta) return;
      if (api.undo(store, meta.key)) { render(); notifyChange(); }
    }

    function redo() {
      if (!meta) return;
      if (api.redo(store, meta.key)) { render(); notifyChange(); }
    }

    function clear() {
      if (!meta) return;
      if (api.clear(store, meta.key)) { render(); notifyChange(); }
    }

    function refresh() {
      render();
      emitState();
    }

    return {
      clear: clear,
      getState: state,
      redo: redo,
      refresh: refresh,
      setColor: setColor,
      setItem: setItem,
      setTool: setTool,
      setWidth: setWidth,
      undo: undo
    };
  }

  global.JzoLectureDraw = { create: create };
})(window);
