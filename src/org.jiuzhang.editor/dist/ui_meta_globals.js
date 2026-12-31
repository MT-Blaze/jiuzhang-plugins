/**
 * ui_meta_globals.js —— 工作区全局设置：学段收年级候选、学科统一继承、教材版本。
 *
 * 全局设置住在宿主本机存储里（``jzo.dictConsole.globals.v1``），插件沙箱读不到，
 * 只能经 dict.globals_get 取一次；取不到就当没设置过，面板照常工作。
 *
 * 学科不再是批次公共元数据：这里只读取全局学科供知识点/入库继承，**绝不**把它
 * 写回批次面板，也绝不触发 onChange → queueMetaSync 自动 PATCH。取到后顺手镜像
 * 一份到插件后端（pending.workspace_globals），供批次/题目/试卷统一继承 subject_id。
 */
(function (global) { "use strict"; function text(value) { return String(value == null ? "" : value).trim(); } function create(deps) { var hostCall = deps.hostCall; var panel = deps.panel; var refresh = deps.refresh || function () {}; var mirrored = false;
    /** 取一次就记住：面板整场只问一次宿主，切批次不重问。 */
function mirror(globals) { if (mirrored) return; mirrored = true; try { Promise.resolve(hostCall("pending.workspace_globals", { stage: text(globals && globals.stage), subject_id: text(globals && globals.subject_id), version_id: text(globals && globals.version_id) })).catch(function () { mirrored = false; }); } catch (error) { mirrored = false; } }
function load() { if (panel.editorGlobals) { if (!mirrored) mirror(panel.editorGlobals); return Promise.resolve(panel.editorGlobals); } return hostCall("dict.globals_get", {}).then(function (result) { var current = (result && result.current) || {}; panel.editorGlobals = { stage: text(current.stage), subject_id: text(current.subject_id), version_id: text(current.version_id) }; panel.editorStage = panel.editorGlobals.stage; mirror(panel.editorGlobals); refresh(); return panel.editorGlobals; }, function () { return {}; }); }
    /** 只加载全局设置，不做任何批次字段回填，更不触发批次同步。 */
function apply() { return load().then(function () { return null; }, function () { return null; }); } return { apply: apply, load: load }; } global.JzoEditorMetaGlobals = { create: create }; })(window);
