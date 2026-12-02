/**
 * ui_exam_points.js —— 考点挂载的唯一动作（PLUGIN_SPEC §2.8.1：单文件不超 800 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 * 考点大纲树已随「UI 极致瘦身令」下线（2026-11-02）：挂载只走段一的幽灵胶囊，
 * 本模块只留下胶囊串与画布共用的那一个开关动作。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var EXAM_POINT_LIMIT = coreState.EXAM_POINT_LIMIT;
    var panel = coreState.panel;
    var panelSay = deps.panelSay;
    var queueMetaSave = deps.queueMetaSave;
    var renderMounted = deps.renderMounted;
    var renderPanelMetrics = deps.renderPanelMetrics;

  // ---------- 考点挂载 / 摘除（可挂多个，上限 EXAM_POINT_LIMIT） ----------
  function toggleExamPoint(node) {
    var entry = panel.currentEntry || (panel.currentEntry = {});
    var ids = (entry.exam_point_ids || []).slice();
    var names = entry.exam_point_names || {};
    var position = ids.indexOf(node.id);
    if (position >= 0) {
      ids.splice(position, 1);
      delete names[node.id];
    } else if (ids.length >= EXAM_POINT_LIMIT) {
      panelSay("考点最多挂 " + EXAM_POINT_LIMIT + " 个，先摘掉一个。", "warn", "idle");
      return;
    } else {
      ids.push(node.id);
      names[node.id] = node.name;
    }
    entry.exam_point_ids = ids;
    entry.exam_point_names = names;
    panel.currentEntry = entry;
    if (panel.selection) {
      panel.meta[panel.selection.key] = entry;
      panel.selection.dirty = true;
    }
    queueMetaSave();
    renderMounted();
    renderPanelMetrics();
  }

  /** 知识点与考点同一套开关：只是落在不同的关系表（question_knowledge_map）。 */
  function toggleKnowledge(node) {
    var entry = panel.currentEntry || (panel.currentEntry = {});
    var ids = (entry.knowledge_point_ids || []).slice();
    var names = entry.knowledge_names || {};
    var position = ids.indexOf(node.id);
    if (position >= 0) {
      ids.splice(position, 1);
      delete names[node.id];
    } else if (ids.length >= EXAM_POINT_LIMIT) {
      panelSay("知识点最多挂 " + EXAM_POINT_LIMIT + " 个，先摘掉一个。", "warn", "idle");
      return;
    } else {
      ids.push(node.id);
      names[node.id] = node.name;
    }
    entry.knowledge_point_ids = ids;
    entry.knowledge_names = names;
    panel.currentEntry = entry;
    if (panel.selection) {
      panel.meta[panel.selection.key] = entry;
      panel.selection.dirty = true;
    }
    queueMetaSave();
    renderMounted();
    renderPanelMetrics();
  }

    return {
      toggleExamPoint: toggleExamPoint,
      toggleKnowledge: toggleKnowledge,
    };
  }

  global.JzoEditorExamPoints = { create: create };
})(window);
