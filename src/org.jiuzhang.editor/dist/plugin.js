/**
 * 录题工作台 v3（军令 #24：批次系统与待审核池）。
 *
 * 画布实例（stage.center）有两屏：
 *   首屏是批次列表——一行一个批次，点任意一行进入审核；
 *   二屏是三栏审核界面——左原图 | 中全量 exam-zh 源码 | 右渲染，抬头写着当前批次号。
 * 辅助栏实例（sidebar.right）是审核台：元数据表单 + 审核动作。
 *
 * 题目先落在中转站（待审核池），老师审完才由【存入主库】落进主库。
 * 中转站与主库物理隔离，插件不碰数据库、不碰令牌，写库一律经宿主。
 *
 * 同一个插件的两个沙箱帧拿不到彼此的 DOM，只走底座开好的合法通道：
 *   画布 → 辅助栏：发布 stage.selection（当前题的源码、进度与元数据默认值）；
 *   辅助栏 → 画布：ui.params.set（format / swap / view），由宿主广播 ui.params.changed；
 *   两帧共享：draft.save / draft.load 交宿主代持的工作清单与元数据草稿；
 *   中转站：pending.batch_list / list / save_draft / approve / delete 五条 Host API；
 *   写库：辅助栏经宿主 bank.create / bank.update 落库，成功回音 system.question_updated。
 *
 * 插件住在不透明源沙箱里：不联网、不碰浏览器本地存储、不碰宿主 DOM，令牌永远在宿主手里。
 */
(function () {
  "use strict";

  // ---------- 取节点（dist/ui_dom.js）----------
  var dom = window.JzoEditorDom.create();

  // ---------- 拆出去的模块（PLUGIN_SPEC §2.8.1：单文件不超 1000 行） ----------
  var coreState = window.JzoEditorCoreState.create({});
  var devFixtures = window.JzoEditorFixtures.create({});
  var coreHost = window.JzoEditorHost.create({
    dom: dom,
    coreState: coreState,
  });
  var dock = coreHost.dock, dockWarn = coreHost.dockWarn, errorDetail = coreHost.errorDetail;
  var hostCall = coreHost.hostCall, hostError = coreHost.hostError, nowIso = coreHost.nowIso;
  var panelSay = coreHost.panelSay, publish = coreHost.publish, respond = coreHost.respond;
  var toast = coreHost.toast, trunc = coreHost.trunc;

  // 录题偏好（可整块下架）：预设难度 / 自动暂存。两帧各持一份，
  // 面板改、画布收，跨帧只走宿主总线 editor.settings。
  var uiSettings = window.JzoEditorSettings.create({
    coreState: coreState,
    hostCall: hostCall,
    publish: publish,
  });

  // 题型/难度文案的唯一真源：引擎字典一到就覆盖兜底表并重画（见 ui_engine_meta.js）。
  var uiEngineMeta = window.JzoEditorEngineMeta.create({
    coreState: coreState,
    dom: dom,
    hostCall: hostCall,
    // fillSelect / renderAll 在本文件更靠后赋值：只交惰性入口，调用时再取。
    fillSelect: function () { return fillSelect.apply(null, arguments); },
    renderAll: function () { return renderAll.apply(null, arguments); },
    refreshPreferences: function () { uiSettings.refreshDifficultyOptions(); },
  });

  var coreRich = window.JzoEditorRich.create({});
  var appendBody = coreRich.appendBody, appendRich = coreRich.appendRich;
  var clampValue = coreRich.clampValue, el = coreRich.el, safeAssetUri = coreRich.safeAssetUri, imageUri = coreRich.imageUri;

  var coreExamSource = window.JzoEditorExamSource.create({});
  var buildExamSource = coreExamSource.buildExamSource, parseExamSource = coreExamSource.parseExamSource;

  var coreAiFields = window.JzoEditorAiFields.create({
    coreState: coreState,
  });
  var fieldAtOffset = coreAiFields.fieldAtOffset, fieldLabel = coreAiFields.fieldLabel;
  var fieldRanges = coreAiFields.fieldRanges, keyFromPatchId = coreAiFields.keyFromPatchId;
  var makeItem = coreAiFields.makeItem, patchIdFor = coreAiFields.patchIdFor, replaceField = coreAiFields.replaceField;
  var uiModal = window.JzoEditorModal.create({
    dom: dom, coreState: coreState,
    setMode: function () { return uiBatches.setMode.apply(uiBatches, arguments); },
  });
  var closeModal = uiModal.closeModal, openModal = uiModal.openModal;

  // 查重拦截的画布侧对比浮层（军令 #31）：只画两侧渲染，裁决动作全在辅助栏。
  var uiDup = window.JzoEditorDup.create({
    dom: dom,
    appendBody: appendBody,
    appendRich: appendRich,
    el: el,
    publish: publish,
    coreState: coreState,
  });

  // 琥珀灯（军令 #32 · 判据 5.2/43）：两帧共用的「还有未清项」判定与整批扫灯，只这一份。
  // 它排在最前，是因为画布（uiColumns 的题卡描边）与辅助栏（边缘那一圈）都要用它；
  // 反过来 readForm / parsedOf / metaFor 都还在更下面的块里，只能等就位后再取。
  var uiAmber = window.JzoEditorAmber.create({
    dom: dom,
    hostCall: hostCall,
    loadMetaDraft: function () { return coreSave.loadMetaDraft.apply(coreSave, arguments); },
    jumpTo: function () { return uiColumns.jumpTo.apply(uiColumns, arguments); },
    metaFor: function () { return coreSave.metaFor.apply(coreSave, arguments); },
    panelPoolRefresh: function () {},
    panelSay: panelSay,
    parseExamSource: parseExamSource,
    parsedOf: function () { return uiColumns.parsedOf.apply(uiColumns, arguments); },
    publish: publish,
    readForm: function () { return uiPanel.readForm.apply(uiPanel, arguments); },
    refreshBatches: function () { return uiBatches.refreshBatches.apply(uiBatches, arguments); },
    stashBeforeLeave: function () { return uiBatches.stashBeforeLeave.apply(uiBatches, arguments); },
    backToList: function () { return uiBatches.backToList.apply(uiBatches, arguments); },
    coreState: coreState,
  });

  // 重题池画布那一屏（判据 5.1）：左主库原题、右池内这条，两边都只画渲染，一颗按钮都不放。
  var uiPool = window.JzoEditorPool.create({
    dom: dom,
    publish: publish,
    renderDoc: uiDup.renderDoc,
    setMode: function () { return uiBatches.setMode.apply(uiBatches, arguments); },
    coreState: coreState,
  });

  // 重题池辅助栏那一半（判据 5.3/5.4）：档位、条目、四个动作与删除二次确认。
  var uiPoolPanel = window.JzoEditorPoolPanel.create({
    closeModal: closeModal,
    dock: dock,
    dockWarn: dockWarn,
    dom: dom,
    el: el,
    errorDetail: errorDetail,
    hostCall: hostCall,
    openModal: openModal,
    panelSay: panelSay,
    publish: publish,
    coreState: coreState,
  });

  // 查重三栏（军令·查重三栏）：画布与裁判台的装配都在 ui_dup_wiring.js。
  var uiDupBits = window.JzoEditorDupWiring.create({
    dom: dom, coreState: coreState, el: el, renderDoc: uiDup.renderDoc, buildExamSource: buildExamSource,
    sourceToPatch: coreExamSource.sourceToPatch,
    uiBatches: function () { return uiBatches; }, uiColumns: function () { return uiColumns; },
    publish: publish, hostCall: hostCall, panelSay: panelSay, dock: dock, dockWarn: dockWarn,
    errorDetail: errorDetail, openModal: openModal, closeModal: closeModal,
    poolPanel: function () { return uiPoolPanel; },
  });
  var uiDupCompare = uiDupBits.compare;
  var uiDupJudge = uiDupBits.judge;

  var uiApprove = window.JzoEditorApprove.create({
    dom: dom,
    closeModal: closeModal,
    dock: dock,
    dockWarn: dockWarn,
    errorDetail: errorDetail,
    // 循环引用：explainHostError 归更下面的 uiPanel，本块排得靠前，只能等它就位后再取。
    explainHostError: function () { return uiPanel.explainHostError.apply(uiPanel, arguments); },
    hostCall: hostCall,
    openModal: openModal,
    publish: publish,
    // 循环引用：panelItem 归更下面的 uiPanel，本块排得靠前，只能等它就位后再取。
    panelItem: function () { return uiPanel.panelItem.apply(uiPanel, arguments); },
    panelSay: panelSay,
    parseExamSource: parseExamSource,
    // 循环引用：questionFromParsed 归更下面的 coreSave，本块排得靠前，只能等它就位后再取。
    questionFromParsed: function () { return coreSave.questionFromParsed.apply(coreSave, arguments); },
    // 循环引用：readForm 归更下面的 uiPanel，本块排得靠前，只能等它就位后再取。
    readForm: function () { return uiPanel.readForm.apply(uiPanel, arguments); },
    // 循环引用：saveItem 归更下面的 coreSave，本块排得靠前，只能等它就位后再取。
    saveItem: function () { return coreSave.saveItem.apply(coreSave, arguments); },
    // 循环引用：syncSchoolLock 归更下面的 uiSchoolDict，本块排得靠前，只能等它就位后再取。
    syncSchoolLock: function () { return uiSchoolDict.syncSchoolLock.apply(uiSchoolDict, arguments); },
    // 循环引用：validateForSave 归更下面的 coreSave，本块排得靠前，只能等它就位后再取。
    validateForSave: function () { return coreSave.validateForSave.apply(coreSave, arguments); },
    coreState: coreState,
  });
  var onApprove = uiApprove.onApprove;
  var onDelete = uiApprove.onDelete;
  var onDeleteConfirm = uiApprove.onDeleteConfirm;
  var onStash = uiApprove.onStash;
  var poolCounts = uiApprove.poolCounts;
  var precheckDup = uiApprove.precheck;
  var renderPool = uiApprove.renderPool;

  var coreSelection = window.JzoEditorSelection.create({
    fieldAtOffset: fieldAtOffset,
    hostCall: hostCall,
    // 循环引用：parsedOf 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    parsedOf: function () { return uiColumns.parsedOf.apply(uiColumns, arguments); },
    poolCounts: poolCounts,
    publish: publish,
    // 循环引用：scheduleRender 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    scheduleRender: function () { return uiColumns.scheduleRender.apply(uiColumns, arguments); },
    // 循环引用：批次位置记忆归更下面的 uiBatches，点下去那一刻再取。
    rememberBatchPosition: function () { return uiBatches.rememberBatchPosition.apply(uiBatches, arguments); },
    trunc: trunc,
    coreState: coreState,
  });
  var cancelSelectionPublish = coreSelection.cancelSelectionPublish;
  var defaultsOf = coreSelection.defaultsOf;
  var flushWorklist = coreSelection.flushWorklist;
  var keepExtensions = coreSelection.keepExtensions;
  var publishSelection = coreSelection.publishSelection;
  var publishSelectionSoon = coreSelection.publishSelectionSoon;
  var queueWorklistSave = coreSelection.queueWorklistSave;
  var restoreWorklist = coreSelection.restoreWorklist;
  var saveWorklist = coreSelection.saveWorklist;
  var coreReceipt = window.JzoEditorReceipt.create({
    // 循环引用：alignRows 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    alignRows: function () { return uiColumns.alignRows.apply(uiColumns, arguments); },
    // 循环引用：applySwap 归更下面的 uiFormat，本块排得靠前，只能等它就位后再取。
    applySwap: function () { return uiFormat.applySwap.apply(uiFormat, arguments); },
    // 循环引用：backToList 归更下面的 uiBatches，本块排得靠前，只能等它就位后再取。
    backToList: function () { return uiBatches.backToList.apply(uiBatches, arguments); },
    dock: dock,
    hostCall: hostCall,
    nowIso: nowIso,
    publishSelection: publishSelection,
    // 循环引用：renderAll 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    renderAll: function () { return uiColumns.renderAll.apply(uiColumns, arguments); },
    saveWorklist: saveWorklist,
    // 循环引用：原卷浮窗与显隐按钮归更下面的 uiOriginViewer / uiFormat，调用时再取。
    applyOrigin: function (open) { if (uiOriginViewer) uiOriginViewer.setOpen(open); },
    setOriginButton: function (on) { if (uiFormat) uiFormat.setOriginButton(on); },
    // 循环引用：setSwapButton 归更下面的 uiFormat，本块排得靠前，只能等它就位后再取。
    setSwapButton: function () { return uiFormat.setSwapButton.apply(uiFormat, arguments); },
    // 循环引用：showSaved 归更下面的 coreSave，本块排得靠前，只能等它就位后再取。
    showSaved: function () { return coreSave.showSaved.apply(coreSave, arguments); },
    coreState: coreState,
  });
  var consumeReceipts = coreReceipt.consumeReceipts;
  var onUiParams = coreReceipt.onUiParams;
  var pushReceipt = coreReceipt.pushReceipt;

  var coreSave = window.JzoEditorSave.create({
    dom: dom,
    // 循环引用：defaultEntry 归更下面的 uiPanel，本块排得靠前，只能等它就位后再取。
    defaultEntry: function () { return uiPanel.defaultEntry.apply(uiPanel, arguments); },
    defaultsOf: defaultsOf,
    dock: dock,
    hostCall: hostCall,
    keepExtensions: keepExtensions,
    // 循环引用：markDirty 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    markDirty: function () { return uiColumns.markDirty.apply(uiColumns, arguments); },
    panelSay: panelSay,
    parseExamSource: parseExamSource,
    pushReceipt: pushReceipt,
    queueWorklistSave: queueWorklistSave,
    // 元数据一落草稿就重算琥珀灯。
    repaintPanel: uiAmber.repaintPanel,
    coreState: coreState,
  });
  var flushMetaDraft = coreSave.flushMetaDraft;
  var loadMetaDraft = coreSave.loadMetaDraft;
  var metaFor = coreSave.metaFor;
  var questionFromParsed = coreSave.questionFromParsed;
  var queueMetaSave = coreSave.queueMetaSave;
  var saveViaCommand = coreSave.saveViaCommand;
  var validateForSave = coreSave.validateForSave;

  // 批次卡片的【删除批次】独立成一块：要下架这颗按钮，删 index.html 里那一行
  // 脚本、或给 .btn-delete-batch 加 display:none 即可，核心渲染一处不用改。
  var uiBatchDelete = window.JzoEditorBatchDelete.create({
    coreState: coreState,
    dock: dock,
    dockWarn: dockWarn,
    el: el,
    errorDetail: errorDetail,
    hostCall: hostCall,
    publishSelection: publishSelection,
    // 循环引用：publishView / refreshBatches / setMode 归更下面的 uiBatches。
    publishView: function () { return uiBatches.publishView.apply(uiBatches, arguments); },
    refreshBatches: function () { return uiBatches.refreshBatches.apply(uiBatches, arguments); },
    setMode: function () { return uiBatches.setMode.apply(uiBatches, arguments); },
  }); var uiBatchReturn = window.JzoEditorBatchReturn.create({ coreState: coreState, dock: dock, dockWarn: dockWarn, dom: dom, el: el, errorDetail: errorDetail, hostCall: hostCall, basketAdd: function () { return uiIntake.basketAdd.apply(uiIntake, arguments); }, publishSelection: publishSelection, publishView: function () { return uiBatches.publishView.apply(uiBatches, arguments); }, refreshBatches: function () { return uiBatches.refreshBatches.apply(uiBatches, arguments); }, setMode: function () { return uiBatches.setMode.apply(uiBatches, arguments); } }); // §2 重新识别打回（整块下架：删本行后半＋:291 包裹后半＋index.html 同行 script）

  // 失败显性化（2026-11-18 卡）：批次徽标/页徽标/增量播报，独立整块可下架。
  var uiFailureSurface = window.JzoFailureSurface.create({
    coreState: coreState, dock: dock, dockWarn: dockWarn, dom: dom, el: el, publish: publish,
    // 循环引用：openBatch 归更下面的 uiBatches、jumpTo 归更下面的 uiColumns。
    openBatch: function () { return uiBatches.openBatch.apply(uiBatches, arguments); },
    jumpTo: function () { return uiColumns.jumpTo.apply(uiColumns, arguments); },
    // 原图栏下架后，「定位原卷页」交给浮纸切题画板（更下面的 uiSplitBoard）。
    openSplitBoardAt: function (pageNo) {
      return uiSplitBoard.openAt.apply(uiSplitBoard, arguments);
    },
  });

  var uiBatches = window.JzoEditorBatches.create({
    dom: dom,
    buildExamSource: buildExamSource,
    closeModal: closeModal,
    dock: dock,
    dockWarn: dockWarn,
    el: el,
    errorDetail: errorDetail,
    hostCall: hostCall,
    loadMetaDraft: loadMetaDraft,
    makeItem: makeItem,
    metaFor: metaFor,
    openModal: openModal,
    panelSay: panelSay,
    parseExamSource: parseExamSource,
    // 循环引用：parsedOf 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    parsedOf: function () { return uiColumns.parsedOf.apply(uiColumns, arguments); },
    publishSelection: publishSelection,
    publishSelectionSoon: publishSelectionSoon,
    questionFromParsed: questionFromParsed,
    // 循环引用：renderAll 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    renderAll: function () { return uiColumns.renderAll.apply(uiColumns, arguments); },
    resetScroll: function () { return uiColumns.resetScroll.apply(uiColumns, arguments); },
    jumpTo: function () { return uiColumns.jumpTo.apply(uiColumns, arguments); },
    // 循环引用：watchRoute 归更下面的 uiIntake，组合根执行时它还没建，只能懒取。
    watchRoute: function () { return uiIntake.watchRoute.apply(uiIntake, arguments); },
    // 原卷浮窗随批次页图与审核屏切换显示/收起。
    onModeChange: function (mode) { if (uiOriginViewer) uiOriginViewer.onModeChange(mode); },
    onBatchPages: function (id, pages) {
      if (uiOriginViewer) uiOriginViewer.enterBatch(id, pages);
      publishSelectionSoon();
    },
    // 独立的整批删除按钮模块（可整块下架）。
    renderDeleteBatchButton: function (card, row) { uiBatchDelete.renderDeleteBatchButton(card, row); uiBatchReturn.renderReturnBatchButton(card, row); }, // §2 打回按钮住删除旁（整块下架：还原本行单调用）
    // 失败徽标+清单（可整块下架）。
    renderBatchFailure: uiFailureSurface.renderBatchBadge,
    toast: toast,
    validateForSave: validateForSave,
    settings: uiSettings,
    coreState: coreState,
  });
  var loadForEdit = uiBatches.loadForEdit;
  var refreshBatches = uiBatches.refreshBatches;
  var setMode = uiBatches.setMode;
  var stashOne = uiBatches.stashOne;
  var noteActivity = uiBatches.noteActivity;
  var onPendingUpdated = uiBatches.onPendingUpdated;
  var startIdleWatch = uiBatches.startIdleWatch;
  var stashOnUnload = uiBatches.stashOnUnload;
  var uiFormat = window.JzoEditorFormat.create({
    dom: dom,
    // 循环引用：alignRows 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    alignRows: function () { return uiColumns.alignRows.apply(uiColumns, arguments); },
    hostCall: hostCall,
    publish: publish,
    publishSelection: publishSelection,
    // 循环引用：queueLayoutSave 归更下面的 uiLayout，本块排得靠前，只能等它就位后再取。
    queueLayoutSave: function () { return uiLayout.queueLayoutSave.apply(uiLayout, arguments); },
    // 循环引用：renderAll 归更下面的 uiColumns，本块排得靠前，只能等它就位后再取。
    renderAll: function () { return uiColumns.renderAll.apply(uiColumns, arguments); },
    coreState: coreState,
  });
  var applySwap = uiFormat.applySwap;
  var backToListFromPanel = uiFormat.backToListFromPanel;
  var noteFieldNode = uiFormat.noteFieldNode;
  var setOriginButton = uiFormat.setOriginButton;
  var setSwapButton = uiFormat.setSwapButton;
  var toggleOriginFromPanel = uiFormat.toggleOriginFromPanel;
  var toggleSwapFromPanel = uiFormat.toggleSwapFromPanel;



  // 渲染栏配图工具条（可整块下架）：独立模块，只借三栏的刷新/脏标与宿主写通道。
  // 循环引用：refreshRow / markDirty 归更下面的 uiColumns，调用时它早已就位。
  var imageTools = window.JzoEditorImageTools ? window.JzoEditorImageTools.create({
    el: el,
    coreState: coreState,
    hostCall: hostCall,
    toast: toast,
    renderBodyEl: dom.renderBodyEl,
    refreshRow: function () { return uiColumns.refreshRow.apply(uiColumns, arguments); },
    refreshSourceCell: function () { return uiColumns.refreshSourceCell.apply(uiColumns, arguments); },
    markDirty: function () { return uiColumns.markDirty.apply(uiColumns, arguments); },
    publishSelectionSoon: publishSelectionSoon,
    queueWorklistSave: queueWorklistSave,
    // 循环引用：重新切图画板归更下面的 uiIllustration，点击时才取。
    recropImage: function () { return uiIllustration.openReplaceBoard.apply(uiIllustration, arguments); },
  }) : null;

  // 整题裁图原地裁边已停用：自动切题关闭，渲染栏不再显示整题对照图。
  var uiColumns = window.JzoEditorColumns.create({
    dom: dom,
    // 循环引用：切图台归更下面的 uiCrop，本块排得靠前，只能等它就位后再取。
    // session 不外借，只让 uiCrop 自己把画布搬回当前格子。
    reanchorCrop: function () { return uiCrop.reanchor.apply(uiCrop, arguments); },
    appendBody: appendBody,
    appendRich: appendRich,
    clampValue: clampValue,
    coreRich: coreRich,
    // 显示口径：只收口渲染，不改源码（存量卷题干图块/重复作答位）。
    displayStem: coreExamSource.displayStem,
    el: el,
    imageTools: imageTools,
    fieldLabel: fieldLabel,
    fieldRanges: fieldRanges,
    keyFromPatchId: keyFromPatchId,
    // 循环引用：openCrop 归更下面的 uiCrop，本块排得靠前，只能等它就位后再取。
    openCrop: function () { return uiCrop.openCrop.apply(uiCrop, arguments); },
    parseExamSource: parseExamSource,
    examSource: coreExamSource,
    publishSelection: publishSelection,
    publishSelectionSoon: publishSelectionSoon,
    queueWorklistSave: queueWorklistSave,
    renderPool: renderPool,
    replaceField: replaceField,
    safeAssetUri: safeAssetUri, imageUri: imageUri,
    // 琥珀灯：题卡上的 data-amber 由这一处画，判定口径全在 uiAmber。
    amberReasons: uiAmber.amberReasons,
    metaFor: metaFor,
    // 知识点胶囊需要二级标签名：复用 AI 候选那份整本字典缓存，不另发请求。
    loadKnowledge: function () { return loadKnowledgeCandidates.apply(null, arguments); },
    hostCall: hostCall, publish: publish,
    writeMeta: function () { return coreSave.applyMetaPatch.apply(coreSave, arguments); },
    modules: function () { return engineModules(); },
    onAiIdentify: function () { return uiAiCopilot.runSingle.apply(uiAiCopilot, arguments); },
    // 未入池的新草稿（空题位 / AI 新建未落池）点【保存】：先存进待审池。
    onSaveDraft: function (index) { return saveDraftItem(index); },
    // 原卷页失败徽标（可整块下架）。
    renderPageFailure: uiFailureSurface.renderPageBadge,
    toast: toast,
    coreState: coreState,
  });
  var applyAiPatch = uiColumns.applyAiPatch;
  var itemImage = uiColumns.itemImage;
  var renderAll = uiColumns.renderAll;
  var scheduleRender = uiColumns.scheduleRender;
  var syncScroll = uiColumns.syncScroll;

  // AI 识别用的知识点候选：整本字典按 200 一页拉一次并行缓存（真实字典约 347 条），
  // 真正发给模型的由 ui_ai_copilot_meta.js 按题干只挑最多 12 条，避免白烧 token。
  var knowledgeDictionary = null;
  function loadKnowledgeCandidates() {
    if (knowledgeDictionary) return knowledgeDictionary;
    function loadPage(offset, acc) {
      return hostCall("bank.engine_knowledge", { q: "", limit: 200, offset: offset })
        .then(function (result) {
          var items = result && Array.isArray(result.items) ? result.items : [];
          var merged = acc.concat(items);
          var total = Number(result && result.total) || 0;
          if (items.length && merged.length < total && acc.length < 2000) {
            return loadPage(offset + items.length, merged);
          }
          return merged;
        });
    }
    knowledgeDictionary = loadPage(0, []);
    knowledgeDictionary.catch(function () { knowledgeDictionary = null; });
    return knowledgeDictionary;
  }
  function engineModules() {
    return (coreState.panel.engineMeta && coreState.panel.engineMeta.modules) || coreState.MODULE_FALLBACK;
  }

  // 终极军令 任务一/三：API 配置中心 + 单题/批量识别。独立一整块，可整块下架。
  var uiAiCopilot = window.JzoEditorAiCopilot.create({
    bindSwitcher: uiModal.bindSwitcher, setSwitcher: uiModal.setSwitcher,
    closeModal: closeModal,
    coreState: coreState,
    dock: dock,
    dockWarn: dockWarn,
    documentFor: uiApprove.documentFor,
    dom: dom,
    el: el,
    errorDetail: errorDetail,
    hostCall: hostCall,
    itemImage: itemImage,
    markDirty: uiColumns.markDirty,
    onBoxAction: function (index, action, button) {
      return uiOriginActions.openBox(action, { index: index, button: button });
    },
    mergeSolutionSource: coreExamSource.mergeSolutionSource,
    mergeStemSource: coreExamSource.mergeStemSource,
    metaFor: metaFor,
    loadKnowledgeCandidates: loadKnowledgeCandidates,
    modules: engineModules,
    openModal: openModal,
    openView: uiModal.openView, closeView: uiModal.closeView,
    parsedOf: uiColumns.parsedOf,
    publish: publish,
    refreshQMeta: uiColumns.refreshQMeta,
    refreshRow: uiColumns.refreshRow,
    toast: toast,
    writeBackSourceText: uiColumns.writeBackSourceText,
    writeMeta: function () { return coreSave.applyMetaPatch.apply(coreSave, arguments); },
  });

  // 未入池的新草稿（空题位 / AI 新建未落池）点【保存】：先在画布这一帧静默存进
  // 待审池，拿到 p_ 号后再由下一次【保存】走入库；空题干等校验不过就如实报错。
  function saveDraftItem(index) {
    var item = coreState.state.items[index];
    if (!item) return Promise.resolve(false);
    if (!uiAiCopilot || typeof uiAiCopilot.stashQuietly !== "function") {
      dockWarn("存进待审池失败：暂存通道没有接上。");
      return Promise.resolve(false);
    }
    return Promise.resolve(uiAiCopilot.stashQuietly(index)).then(function (result) {
      if (!result) return false;
      toast("已存进待审池（池子编号 " + (item.pendingId || "—") + "），再点【保存】可存入主库。", "ok");
      dock("一道新题已存进中转站（待审核池）。");
      publishSelectionSoon();
      queueWorklistSave();
      return true;
    }, function (error) {
      var message = (error && error.message) || "未知原因";
      toast("存进待审池失败：" + message, "error");
      dockWarn("存进待审池失败：" + message, errorDetail(error));
      return false;
    });
  }

  // 原卷浮窗框选后的 AI 动作（识题 / 截图解析 / 新增切题）。
  var uiAiBox = window.JzoEditorAiBox.create({
    coreState: coreState, hostCall: hostCall, toast: toast, dock: dock, dockWarn: dockWarn,
    errorDetail: errorDetail, parseExamSource: parseExamSource, examSource: coreExamSource,
    buildExamSource: buildExamSource,
    makeItem: makeItem, replaceField: replaceField, metaFor: metaFor, markDirty: uiColumns.markDirty,
    refreshRow: uiColumns.refreshRow, refreshQMeta: uiColumns.refreshQMeta,
    writeBackSourceText: uiColumns.writeBackSourceText, renderAll: uiColumns.renderAll,
    jumpTo: uiColumns.jumpTo, publishSelection: publishSelection,
    publishSelectionSoon: publishSelectionSoon, queueWorklistSave: queueWorklistSave,
    callRecognize: uiAiCopilot.callRecognize, applyResult: uiAiCopilot.applyResult,
    applyAiMeta: uiAiCopilot.applyAiMeta, stashQuietly: uiAiCopilot.stashQuietly,
    focusStem: function (index) { return uiSplit.focusStem(index); },
    typeValues: coreState.TYPE_VALUES,
  });

  var uiIntake = window.JzoEditorIntake.create({
    dom: dom,
    batchIcon: uiBatches.batchIcon,
    dock: dock,
    dockWarn: dockWarn,
    el: el,
    errorDetail: errorDetail,
    hostCall: hostCall,
    panelSay: panelSay,
    publish: publish,
    refreshBatches: refreshBatches,
    // 失败显性化增量播报（可整块下架）。
    surfaceReport: uiFailureSurface.reportRoute,
    // 循环引用：切图台排在更下面的 uiCrop 块，本块只能等它就位后再问它开没开。
    cropOpen: function () { return uiCrop.isOpen(); },
    coreState: coreState,
  });
  var basketAdd = uiIntake.basketAdd;
  var wireIntake = uiIntake.wireIntake;

  // 模型配置页（可整块下架）：删 ui_model_config.js 与 index.html 的按钮/视图段/引用即可；
  // 模块不在时这里落 null，下拉静态只剩「自动」，解析照走自动分流。
  var uiModelConfig = window.JzoEditorModelConfig ? window.JzoEditorModelConfig.create({
    dom: dom,
    dockWarn: dockWarn,
    el: el,
    hostCall: hostCall,
    coreState: coreState,
    openView: uiModal.openView, closeView: uiModal.closeView,
    openAiConfig: uiAiCopilot.openConfig,
    applyEngines: uiIntake.applyRegistry,
  }) : null;

  var uiMetaHist = window.JzoEditorMetaHist.create({
    dom: dom,
    dockWarn: dockWarn,
    errorDetail: errorDetail,
    hostCall: hostCall,
    // 循环引用：refreshDicts 归更下面的 uiStdName，本块排得靠前，只能等它就位后再取。
    refreshDicts: function () { return uiStdName.refreshDicts.apply(uiStdName, arguments); },
    coreState: coreState,
  });
  var loadMetaHistory = uiMetaHist.loadMetaHistory;

  var uiSchoolDict = window.JzoEditorSchoolDict.create({
    dom: dom,
    dock: dock,
    dockWarn: dockWarn,
    el: el,
    errorDetail: errorDetail,
    hostCall: hostCall,
    panelSay: panelSay,
    // 循环引用：queueMetaSync 归更下面的 uiStdName，本块排得靠前，只能等它就位后再取。
    queueMetaSync: function () { return uiStdName.queueMetaSync.apply(uiStdName, arguments); },
    coreState: coreState,
  });
  var addSchoolRecord = uiSchoolDict.addSchoolRecord;
  var cancelSchoolConfirm = uiSchoolDict.cancelSchoolConfirm;
  var clearSchoolConflict = uiSchoolDict.clearSchoolConflict;
  var confirmSchoolCreate = uiSchoolDict.confirmSchoolCreate;
  var hideSchoolMenu = uiSchoolDict.hideSchoolMenu;
  var onSchoolEnter = uiSchoolDict.onSchoolEnter;
  var renderSchools = uiSchoolDict.renderSchools;
  var scheduleSchoolConflict = uiSchoolDict.scheduleSchoolConflict;
  var searchSchools = uiSchoolDict.searchSchools;
  var setSchoolError = uiSchoolDict.setSchoolError;
  // 「AI 帮改」面板已从前台整块移除（用户拍板）：组合根不再创建 ui_ai.js，
  // 也不再有发送/采用/放弃/清洗入口。ui_panel.js / ui_panel_boot.js 仍会调
  // renderAi，这里只留一个空渲染，拆面板不把整条辅助栏开机链带崩。
  function renderAiRemoved() {}
  var uiPanelGlue = window.JzoEditorPanelGlue.create({
    dom: dom,
    // 循环引用：applySelection 归更下面的 uiPanel，本块排得靠前，只能等它就位后再取。
    applySelection: function () { return uiPanel.applySelection.apply(uiPanel, arguments); },
    // 循环引用：applyMetaSync 归更下面的 uiStdName，本块排得靠前，只能等它就位后再取。
    applyMetaSync: function () { return uiStdName.applyMetaSync.apply(uiStdName, arguments); },
    el: el,
    hostCall: hostCall,
    // 循环引用：loadBatchMeta 归更下面的 uiStdName，本块排得靠前，只能等它就位后再取。
    loadBatchMeta: function () { return uiStdName.loadBatchMeta.apply(uiStdName, arguments); },
    loadMetaHistory: loadMetaHistory,
    // 循环引用：onFormChange 归更下面的 uiPanel，本块排得靠前，只能等它就位后再取。
    onFormChange: function () { return uiPanel.onFormChange.apply(uiPanel, arguments); },
    panelSay: panelSay,
    parseExamSource: parseExamSource,
    publish: publish,
    toggleKnowledge: function () { return uiExamPoints.toggleKnowledge.apply(uiExamPoints, arguments); },
    coreState: coreState,
  });
  var applyDraftSelection = uiPanelGlue.applyDraftSelection;
  var collapseMetaSection = uiPanelGlue.collapseMetaSection, confirmMetaSection = uiPanelGlue.confirmMetaSection;
  var expandMetaSection = uiPanelGlue.expandMetaSection;
  var onCanvasState = uiPanelGlue.onCanvasState;
  var onPanelPendingUpdated = uiPanelGlue.onPanelPendingUpdated;
  var renderFoldSummary = uiPanelGlue.renderFoldSummary;
  var renderMounted = uiPanelGlue.renderMounted;
  var signalCanvasScroll = uiPanelGlue.signalCanvasScroll;
  var wireGhostCell = uiPanelGlue.wireGhostCell, wireLamp = uiPanelGlue.wireLamp;

  var uiPanel = window.JzoEditorPanel.create({
    dom: dom,
    // 循环引用：claimBatchMeta 归更下面的 uiStdName，本块排得靠前，只能等它就位后再取。
    claimBatchMeta: function () { return uiStdName.claimBatchMeta.apply(uiStdName, arguments); },
    clearDup: uiApprove.clearDupWarning,
    collapseMetaSection: collapseMetaSection, panelSay: panelSay,
    precheckDup: precheckDup,
    queueMetaSave: queueMetaSave,
    // 表单一有动静就重算辅助栏那圈琥珀灯（判据 5.2：左侧题卡与右侧辅助栏边缘同时亮）。
    repaintPanel: uiAmber.repaintPanel,
    presetDifficulty: uiSettings.presetDifficulty,
    // 题目级元数据已搬进画布题块：辅助栏不再有题目字段，也就没有回灌题卡这一步。
    // 面板已无 AI 区，空渲染只为兼容 ui_panel.js 的既有调用位。
    renderAi: renderAiRemoved,
    // 循环引用：renderBatchMeta 归更下面的 uiStdName，本块排得靠前，只能等它就位后再取。
    renderBatchMeta: function () { return uiStdName.renderBatchMeta.apply(uiStdName, arguments); },
    renderMounted: renderMounted,
    renderPool: renderPool,
    setOriginButton: setOriginButton,
    setSwapButton: setSwapButton,
    // 循环引用：syncBatchContext 归更下面的 uiStdName，本块排得靠前，只能等它就位后再取。
    syncBatchContext: function () { return uiStdName.syncBatchContext.apply(uiStdName, arguments); },
    // 循环引用：syncSchoolLock 归更下面的 uiSchoolDict，本块排得靠前，只能等它就位后再取。
    syncSchoolLock: function () { return uiSchoolDict.syncSchoolLock.apply(uiSchoolDict, arguments); },
    coreState: coreState,
  });
  var applySelection = uiPanel.applySelection;
  var bindFormChanges = uiPanel.bindFormChanges;
  var explainHostError = uiPanel.explainHostError;
  var fillSelect = uiPanel.fillSelect;
  var renderPanelMetrics = uiPanel.renderPanelMetrics;

  var uiStdName = window.JzoEditorStdName.create({
    dom: dom,
    addSchoolRecord: addSchoolRecord,
    cancelSchoolConfirm: cancelSchoolConfirm,
    dockWarn: dockWarn,
    errorDetail: errorDetail,
    hostCall: hostCall,
    panelSay: panelSay,
    renderFoldSummary: renderFoldSummary,
    renderSchools: renderSchools,
    // 卷名一改，批次列表那一行要立刻换字：列表的刷新入口只有 uiBatches 有。
    refreshBatches: refreshBatches,
    uiSchoolDict: uiSchoolDict,
    coreState: coreState,
  });
  var queueMetaSync = uiStdName.queueMetaSync;
  var renderBatchMeta = uiStdName.renderBatchMeta;

  // 扫描卷手动切题：框选一块 → 新待审题。排在切图台之前，供它的「切分新题」动作调用。
  var uiSplit = window.JzoEditorSplit.create({
    buildExamSource: buildExamSource,
    dock: dock,
    dockWarn: dockWarn,
    errorDetail: errorDetail,
    hostCall: hostCall,
    jumpTo: uiColumns.jumpTo,
    makeItem: makeItem,
    refreshBatches: refreshBatches,
    renderAll: renderAll,
    coreState: coreState,
  });

  var uiCrop = window.JzoEditorCrop.create({
    clampValue: clampValue,
    dock: dock,
    dockWarn: dockWarn,
    el: el,
    errorDetail: errorDetail,
    hostCall: hostCall,
    itemImage: itemImage,
    metaFor: metaFor,
    renderAll: renderAll,
    scheduleRender: scheduleRender,
    refreshRow: function () { return uiColumns.refreshRow.apply(uiColumns, arguments); },
    splitFromCrop: uiSplit.splitFromCrop,
    stashOne: stashOne,
  });
  // 原卷浮窗：进入批次后一直挂载运行，只切显示/隐藏；框选确认交给 uiOriginActions。
  var uiOriginViewer = window.JzoEditorOriginViewer.create({
    coreState: coreState, el: el, document: window.document, window: window,
    root: dom.root,
    hostCall: hostCall, toast: toast, dock: dock, dockWarn: dockWarn,
    safeAssetUri: safeAssetUri, cropApi: function () { return uiCrop; },
    onConfirm: function (action, crop, meta, button) {
      return uiOriginActions.run(action, crop, meta, button);
    },
    onOpenChange: function (open) {
      coreState.state.originOpen = Boolean(open);
      publish("editor.batch_review", {
        pluginId: coreState.PLUGIN_ID, from: "canvas", action: "origin_state", open: Boolean(open)
      });
    },
  });
  // 悬浮切题画板：整页原卷上增删框，Enter 一次提交；独立一整块，可整块下架。
  // 源码卡片【新增切题】已改走原卷浮窗框选；画板仍保留给失败徽标定位/手动兜底。
  var uiSplitBoard = window.JzoEditorSplitBoard.create({
    dom: dom, el: el, coreState: coreState, dock: dock, dockWarn: dockWarn,
    errorDetail: errorDetail, hostCall: hostCall, renderAll: renderAll,
    refreshBatches: refreshBatches, toast: toast,
    openCardSplit: function (index) { return uiOriginActions.openBox("split", { index: index }); },
    closeCrop: function () { return uiCrop.closeCrop.apply(uiCrop, arguments); },
    splitPageRegion: function () { return uiCrop.splitPageRegion.apply(uiCrop, arguments); },
    splitSpanRegion: function () { return uiCrop.splitSpanRegion.apply(uiCrop, arguments); },
    updatePageRegion: function () { return uiCrop.updatePageRegion.apply(uiCrop, arguments); },
    updateSpanRegion: function () { return uiCrop.updateSpanRegion.apply(uiCrop, arguments); },
  });
  // 源码卡片【添加配图】/ 正文配图【重新切图】：改走原卷浮窗框选。
  var uiIllustration = window.JzoEditorIllustration.create({
    coreState: coreState, el: el, document: window.document, window: window,
    hostCall: hostCall, dock: dock, dockWarn: dockWarn, errorDetail: errorDetail,
    fieldRanges: fieldRanges, growTextarea: uiColumns.growTextarea,
    focusSourceAt: function () { return uiColumns.focusSourceAt.apply(uiColumns, arguments); },
    renderBodyEl: dom.renderBodyEl, sourceBodyEl: dom.sourceBodyEl,
    markDirty: function () { return uiColumns.markDirty.apply(uiColumns, arguments); },
    refreshRow: function () { return uiColumns.refreshRow.apply(uiColumns, arguments); },
    refreshSourceCell: function () { return uiColumns.refreshSourceCell.apply(uiColumns, arguments); },
    publishSelectionSoon: publishSelectionSoon, queueWorklistSave: queueWorklistSave,
    originViewer: function () { return uiOriginViewer; },
  });
  var uiOriginActions = window.JzoEditorOriginActions.create({
    coreState: coreState, toast: toast, dockWarn: dockWarn,
    illustration: uiIllustration, aiBox: uiAiBox,
    viewer: function () { return uiOriginViewer; },
  });
  var uiLayout = window.JzoEditorLayout.create({
    dom: dom,
    hostCall: hostCall,
    scheduleRender: scheduleRender,
    coreState: coreState,
  });
  var applyWidths = uiLayout.applyWidths;
  var bindSplit = uiLayout.bindSplit;
  var flushLayout = uiLayout.flushLayout;
  var normalizeWidths = uiLayout.normalizeWidths;
  var coreCommands = window.JzoEditorCommands.create({
    hostCall: hostCall,
    loadForEdit: loadForEdit,
    respond: respond,
    saveViaCommand: saveViaCommand,
    scheduleRender: scheduleRender,
    coreState: coreState,
  });
  var handleCommandExecute = coreCommands.handleCommandExecute;
  var uiExamPoints = window.JzoEditorExamPoints.create({
    dom: dom,
    el: el,
    explainHostError: explainHostError,
    hostCall: hostCall,
    panelSay: panelSay,
    queueMetaSave: queueMetaSave,
    renderMounted: renderMounted,
    renderPanelMetrics: renderPanelMetrics,
    coreState: coreState,
  });
  var uiBoot = window.JzoEditorBoot.create({
    dom: dom,
    applySwap: applySwap,
    applyWidths: applyWidths,
    bindSplit: bindSplit,
    flushLayout: flushLayout,
    flushMetaDraft: flushMetaDraft,
    flushWorklist: flushWorklist,
    noteActivity: noteActivity,
    noteFieldNode: noteFieldNode,
    scheduleRender: scheduleRender,
    signalCanvasScroll: signalCanvasScroll,
    stashOnUnload: stashOnUnload,
    syncScroll: syncScroll,
    wireLamp: wireLamp,
    mountSettings: uiSettings.mount,
    coreState: coreState,
  });
  var bind = uiBoot.bind;
  var wireGhost = uiBoot.wireGhost;

  var uiPanelBoot = window.JzoEditorPanelBoot.create({
    dom: dom,
    applyDraftSelection: applyDraftSelection,
    backToListFromPanel: backToListFromPanel,
    bindFields: uiStdName.bindFields,
    bindFormChanges: bindFormChanges,
    cancelSchoolConfirm: cancelSchoolConfirm,
    clearSchoolConflict: clearSchoolConflict,
    closeModal: closeModal,
    collapseMetaSection: collapseMetaSection, confirmMetaSection: confirmMetaSection,
    confirmSchoolCreate: confirmSchoolCreate,
    expandMetaSection: expandMetaSection,
    fillSelect: fillSelect,
    hideSchoolMenu: hideSchoolMenu,
    hostCall: hostCall,
    loadEngineMeta: uiEngineMeta.load,
    doDupAction: uiApprove.doDupAction,
    inspectDup: uiApprove.inspectDup,
    loadMetaDraft: loadMetaDraft,
    loadMetaHistory: loadMetaHistory,
    // AI 配置入口（终极军令 任务一/三）只在辅助栏这帧接活；回执走协议层。
    wireAiCopilot: uiAiCopilot.wirePanel,
    onApprove: onApprove,
    onDelete: onDelete,
    onDeleteConfirm: onDeleteConfirm,
    onSchoolEnter: onSchoolEnter,
    onStash: onStash,
    // 面板已无 AI 区，空渲染只为兼容既有调用位。
    renderAi: renderAiRemoved,
    renderBatchMeta: renderBatchMeta,
    refreshDicts: uiStdName.refreshDicts,
    renderMounted: renderMounted,
    scheduleSchoolConflict: scheduleSchoolConflict,
    searchSchools: searchSchools,
    setOriginButton: setOriginButton,
    setSchoolError: setSchoolError,
    setSwapButton: setSwapButton,
    toggleOriginFromPanel: toggleOriginFromPanel,
    toggleSwapFromPanel: toggleSwapFromPanel,
    wireGhost: wireGhost,
    wireGhostCell: wireGhostCell,
    wireIntake: wireIntake,
    wireAmber: uiAmber.wireApproveAll,
    coreState: coreState,
  });
  var activatePanel = uiPanelBoot.activatePanel;
  var coreProtocol = window.JzoEditorProtocol.create(Object.assign({
    dom: dom,
    activatePanel: activatePanel,
    applyAiPatch: applyAiPatch,
    applySelection: applySelection,
    applySettings: uiSettings.applyRemote,
    applySwap: applySwap,
    applyWidths: applyWidths,
    basketAdd: basketAdd,
    cancelSelectionPublish: cancelSelectionPublish,
    consumeReceipts: consumeReceipts,
    flushMetaDraft: flushMetaDraft,
    flushWorklist: flushWorklist,
    loadMetaDraft: loadMetaDraft,
    handleCommandExecute: handleCommandExecute,
    hostCall: hostCall,
    hostError: hostError,
    loadForEdit: loadForEdit,
    normalizeWidths: normalizeWidths,
    onCanvasState: onCanvasState,
    onPanelPendingUpdated: onPanelPendingUpdated,
    onPendingUpdated: onPendingUpdated,
    onUiParams: onUiParams,
    showDupReview: uiDup.show,
    noticeDupReview: uiDup.notice,
    clearDupReview: uiDup.clear,
    showCleanReview: uiDup.showClean,
    clearCleanReview: uiDup.clearClean,
    // 单题清洗预览随「AI 帮改」面板一起下架；协议层若仍收到回执，空处理即可。
    onCleanState: function () {},
    // 重题池画布与琥珀灯（判据 5.1/5.2/5.4/43）：两帧都收到 editor.pool_review / editor.batch_review，
    // 各自只认自己那一半——画布负责渲染与执行，辅助栏负责发令与说话。
    showPoolReview: uiPool.show,
    clearPoolReview: uiPool.clear,
    onPoolCanvasClosed: uiPoolPanel.onCanvasClosed,
    paintAmberBlock: uiAmber.paintBlock,
    runApproveAll: uiAmber.runApproveAll,
    onCanvasApproveAll: uiAmber.onCanvasApproveAll,
    // 画布题块上的单题两钮（2026-12-04）：发令在画布，执行与二次确认在辅助栏。
    onCanvasApproveOne: uiApprove.onApproveFromCanvas,
    onCanvasDeleteOne: uiApprove.onDeleteFromCanvas,
    // 未入池的新草稿在辅助栏确认删除后，由画布本地撤题。
    onCanvasRemoveLocal: uiColumns.removeLocalItem,
    // 原卷浮窗显隐双向同步：画布回投辅助栏；辅助栏发令画布显示/隐藏。
    onOriginState: function (open) { uiFormat.setOriginButton(open); },
    applyOrigin: function (open) { if (uiOriginViewer) uiOriginViewer.setOpen(open); },
    // 批量识别回执由画布回投辅助栏：协议层两帧共用，回执只在这边说话。
    onAiBatchReport: uiAiCopilot.onBatchReport,
    publishSelection: publishSelection,
    refreshBatches: refreshBatches,
    renderAll: renderAll,
    respond: respond,
    restoreWorklist: restoreWorklist,
    saveWorklist: saveWorklist,
    setMode: setMode,
    startIdleWatch: startIdleWatch,
    wireIntake: wireIntake,
    // 配置视图与批量识别的画布半边（终极军令 任务一/三）：只在这一帧动手。
    wireAiCopilot: uiAiCopilot.wireCanvas,
    // 模型配置页（可整块下架）：模块不在就是 null，协议层按函数有无决定接不接。
    wireModelConfig: uiModelConfig ? uiModelConfig.wire : null,
    openAiConfig: uiAiCopilot.openConfig,
    runAiBatch: uiAiCopilot.runBatch,
    runAiBatchSolve: uiAiCopilot.runBatchSolve,
    coreState: coreState,
  }, uiDupBits.protocol));

  // ---------- 拆出去的模块：以上每块都只经 deps 拿依赖 ----------

  // ---------- 启动 ----------

  // LaTeX 自动补全的使用顺序经宿主草稿代持（editor:v2:tex_usage），跨刷新保留。
  // 放在协议层就位后再接：draft.load 的响应要经 coreProtocol 的消息监听回来。
  if (window.JzoEditorTexComplete && typeof window.JzoEditorTexComplete.configureHost === "function") {
    window.JzoEditorTexComplete.configureHost(hostCall);
  }

  bind();

  // 两帧各拉一次引擎字典：画布要改 meta strip，辅助栏要改下拉文案。
  uiEngineMeta.load();

  // 真机探针用的调试面：只把解析/重组结果交给 Playwright 复核，不参与业务分支。
  window.__jzoEditorV2 = window.JzoEditorProbeApi.create({
    coreExamSource: coreExamSource,
    coreSave: coreSave,
    coreSelection: coreSelection,
    devFixtures: devFixtures,
    uiAmber: uiAmber,
    uiApprove: uiApprove,
    uiBatches: uiBatches,
    uiDupCompare: uiDupCompare,
    uiDupJudge: uiDupJudge,
    uiColumns: uiColumns,
    uiFormat: uiFormat,
    uiIntake: uiIntake,
    uiMetaHist: uiMetaHist,
    uiPanel: uiPanel,
    uiPool: uiPool,
    uiPoolPanel: uiPoolPanel,
    uiSchoolDict: uiSchoolDict,
    uiStdName: uiStdName,
    coreState: coreState,
  });
})();
